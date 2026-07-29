from __future__ import annotations

from collections import Counter
import re

from kingdee_slide.errors import ContractError
from kingdee_slide.fragmentation import (
    FragmentPartitions,
    expected_source_fragment_partition_records,
    load_fragmentation_policy,
    replay_fragment_candidate_projection,
)
from kingdee_slide.ir import (
    Component,
    KingdeeDeck,
    Slide,
    SourceTrace,
    validate_structured_identity,
)
from kingdee_slide.validation.density import split_items_by_density

from .model import DetailPageRequest, MeetingModel, MeetingTopic
from .normalize import ITEM_ATTRIBUTES, validate_meeting_identity_v1_model


DETAIL_LABELS = {
    "actions": ("行动项", "待补充：行动项"),
    "metrics": ("指标", "待补充：指标"),
    "risks": ("风险", "待补充：风险"),
    "owners": ("责任人", "待明确：责任人"),
    "decisions": ("决策事项", "待明确：决策事项"),
}


def _trace_refs(traces: tuple[SourceTrace, ...], *field_paths: str) -> tuple[str, ...]:
    return tuple(
        trace.id
        for trace in traces
        if any(
            trace.field_path == path or trace.field_path.startswith(f"{path}[")
            for path in field_paths
        )
    )


def _visible_trace_refs(
    model: MeetingModel,
    *field_paths: str,
) -> tuple[str, ...]:
    accepted_paths: list[str] = []
    for path in field_paths:
        canonical_path = re.sub(r"^topics\.(\d+)\.", r"topics[\1].", path)
        if any(
            visible_path == canonical_path
            or visible_path.startswith(f"{canonical_path}[")
            for visible_path in model.visible_source_paths
        ):
            accepted_paths.append(path)
    usable_traces = tuple(
        trace for trace in model.source_trace if trace.verified and not trace.missing
    )
    return _trace_refs(usable_traces, *accepted_paths)


def _topic_recommendations(topic: MeetingTopic) -> tuple[str, ...]:
    if topic.recommendations:
        return topic.recommendations
    fallback = tuple(
        f"{label}：{item}"
        for label, values in (
            ("行动", topic.actions),
            ("指标", topic.metrics),
            ("风险", topic.risks),
        )
        for item in values
    )
    return fallback + ("待补充：本议题建议",)


def _topic_slides(
    model: MeetingModel, topic: MeetingTopic, topic_index: int
) -> list[Slide]:
    recommendation_values = _topic_recommendations(topic)
    recommendation_chunks = split_items_by_density(
        recommendation_values,
        str,
    ) or ((),)
    title_refs = _trace_refs(
        model.source_trace,
        f"topics[{topic_index - 1}].title",
        f"topics.{topic_index - 1}.title",
    )
    question_refs = _trace_refs(
        model.source_trace,
        f"topics[{topic_index - 1}].question",
        f"topics.{topic_index - 1}.question",
    )
    stance_refs = _trace_refs(
        model.source_trace,
        f"topics[{topic_index - 1}].stance",
        f"topics.{topic_index - 1}.stance",
    )
    recommendation_refs = _trace_refs(
        model.source_trace,
        f"topics[{topic_index - 1}].recommendations",
        f"topics.{topic_index - 1}.recommendations",
    )
    result: list[Slide] = []
    for chunk_index, chunk in enumerate(recommendation_chunks, start=1):
        components: list[Component] = []
        if topic.stance and chunk_index == 1:
            components.append(
                Component(
                    kind="statement",
                    data={"text": topic.stance},
                    source_refs=stance_refs,
                )
            )
        components.append(
            Component(
                kind="bullet-list",
                data={"items": [{"text": item} for item in chunk]},
                source_refs=recommendation_refs,
            )
        )
        title = topic.question if chunk_index == 1 else f"{topic.question}（续）"
        result.append(
            Slide(
                id=(
                    f"slide-topic-{topic_index:02d}"
                    if chunk_index == 1
                    else f"slide-topic-{topic_index:02d}-{chunk_index:02d}"
                ),
                role="content",
                title=title,
                subtitle=topic.title,
                layout="two-column" if len(components) == 2 else "wide",
                components=tuple(components),
                notes=f"说明{topic.title}的议题、判断和材料支持建议。",
                source_refs=tuple(dict.fromkeys((*title_refs, *question_refs))),
            )
        )
    return result


def _detail_slide(
    model: MeetingModel,
    request: DetailPageRequest,
    ordinal: int,
) -> Slide:
    topic = model.topics[request.topic_index - 1]
    label, pending = DETAIL_LABELS[request.kind]
    values = tuple(getattr(topic, request.kind)) or (pending,)
    data_refs = _trace_refs(
        model.source_trace,
        f"topics[{request.topic_index - 1}].{request.kind}",
        f"topics.{request.topic_index - 1}.{request.kind}",
    )
    source_refs = tuple(dict.fromkeys((request.source_ref, *data_refs)))
    return Slide(
        id=f"slide-detail-{request.kind}-{ordinal:02d}",
        role="content",
        title=f"{topic.title}：{label}",
        layout="wide",
        components=(
            Component(
                kind="bullet-list",
                data={"items": [{"text": item} for item in values]},
                source_refs=source_refs,
            ),
        ),
        notes=f"此页由用户明确请求，意图来源为 {request.source_ref}。",
        source_refs=source_refs,
    )


def _structured_detail_slide(
    model: MeetingModel,
    request: DetailPageRequest,
    topic: MeetingTopic,
) -> Slide:
    label, _ = DETAIL_LABELS[request.kind]
    items = getattr(topic, ITEM_ATTRIBUTES[request.kind])
    source_refs = tuple(
        dict.fromkeys(
            (
                request.source_ref,
                *_visible_trace_refs(
                    model,
                    f"topics[{request.topic_index - 1}].{request.kind}",
                    f"topics.{request.topic_index - 1}.{request.kind}",
                ),
            )
        )
    )
    return Slide(
        id=request.id,
        semantic_key=f"sem.{request.id}",
        role="content",
        title=f"{topic.title}：{label}",
        layout="wide",
        components=(
            Component(
                kind="bullet-list",
                id=f"cmp.{request.id}.{request.kind}",
                data={"items": [{"id": item.id, "text": item.text} for item in items]},
                source_refs=source_refs,
            ),
        ),
        notes=f"此页由用户明确请求，意图来源为 {request.source_ref}。",
        source_refs=source_refs,
    )


def _validate_structured_fragment_emission(
    deck: KingdeeDeck,
    records: tuple[object, ...],
) -> None:
    slides_by_id = {slide.id: slide for slide in deck.slides}
    expected_slide_ids = {
        fragment.slide_id for record in records for fragment in record.fragments
    }
    actual_member_ids: list[str] = []
    for record in records:
        for fragment in record.fragments:
            slide = slides_by_id.get(fragment.slide_id)
            if slide is None or slide.semantic_key != fragment.semantic_key:
                raise ContractError("meeting fragment emitted slide mapping drift")
            component = next(
                (
                    candidate
                    for candidate in slide.components
                    if candidate.id == fragment.component_id
                ),
                None,
            )
            if component is None or component.kind != "bullet-list":
                raise ContractError("meeting fragment emitted component mapping drift")
            items = component.data.get("items")
            if not isinstance(items, list):
                raise ContractError("meeting fragment emitted item mapping drift")
            member_ids = tuple(
                item.get("id") for item in items if isinstance(item, dict)
            )
            if member_ids != fragment.member_ids:
                raise ContractError("meeting fragment emitted item mapping drift")
            actual_member_ids.extend(member_ids)
    expected_member_ids = [
        member_id for record in records for member_id in record.input_member_ids
    ]
    if set(slides_by_id) & expected_slide_ids != expected_slide_ids:
        raise ContractError("meeting fragment emitted slide set drift")
    if sorted(actual_member_ids) != sorted(expected_member_ids):
        raise ContractError("meeting fragment emitted member set drift")
    if len(actual_member_ids) != len(set(actual_member_ids)):
        raise ContractError("meeting fragment emitted member single-membership drift")


def _plan_meeting_structured(model: MeetingModel) -> KingdeeDeck:
    if model.fragment_projection is None:
        raise ContractError("structured meeting model requires fragment projection")
    rebuilt_projection = validate_meeting_identity_v1_model(model)
    stored_projection = replay_fragment_candidate_projection(
        model.fragment_projection
    )
    if rebuilt_projection != stored_projection:
        raise ContractError("structured meeting fragment projection drift")
    frozen_policy = load_fragmentation_policy()
    records = expected_source_fragment_partition_records(
        rebuilt_projection,
        frozen_policy,
    )
    envelope = FragmentPartitions(
        version=1,
        policy_ref=frozen_policy.policy_ref,
        families=records,
    )
    records_by_topic = {record.base_slide_id: record for record in records}
    if set(records_by_topic) != {topic.id for topic in model.topics}:
        raise ContractError("structured meeting fragment record set drift")

    slides: list[Slide] = []

    def add(slide_id: str, role: str, title: str, **kwargs: object) -> Slide:
        slide = Slide(
            id=slide_id,
            semantic_key=f"sem.{slide_id}",
            role=role,
            title=title,
            **kwargs,
        )
        slides.append(slide)
        return slide

    add(
        "sys.cover",
        "cover",
        model.meeting.title,
        subtitle=model.meeting.subtitle,
        notes=f"会议场景：{model.report.purpose}。",
        source_refs=_visible_trace_refs(
            model,
            "meeting.title",
            "meeting.subtitle",
            "meeting.group",
            "meeting.edition",
            "meeting.date_location",
            "meeting.speaker",
            "meeting.department",
            "meeting.classification",
            "meeting.confidentiality",
            "report.purpose",
        ),
    )
    if len(model.topics) >= 2:
        add(
            "sys.agenda",
            "agenda",
            "会议议题",
            subtitle="\n".join(topic.title for topic in model.topics),
            notes="说明本次汇报的议题范围。",
            source_refs=_visible_trace_refs(
                model,
                *(f"topics[{index}].title" for index in range(len(model.topics))),
            ),
        )
    for topic_index, topic in enumerate(model.topics, start=1):
        record = records_by_topic[topic.id]
        items_by_id = {item.id: item for item in topic.recommendation_items}
        if tuple(items_by_id) != record.input_member_ids:
            raise ContractError("structured meeting recommendation member drift")
        recommendation_refs = _visible_trace_refs(
            model,
            f"topics[{topic_index - 1}].recommendations",
            f"topics.{topic_index - 1}.recommendations",
        )
        title_refs = _visible_trace_refs(
            model,
            f"topics[{topic_index - 1}].title",
            f"topics.{topic_index - 1}.title",
            f"topics[{topic_index - 1}].question",
            f"topics.{topic_index - 1}.question",
        )
        stance_refs = _visible_trace_refs(
            model,
            f"topics[{topic_index - 1}].stance",
            f"topics.{topic_index - 1}.stance",
        )
        for fragment in record.fragments:
            components: list[Component] = []
            if topic.stance and fragment.ordinal == 1:
                components.append(
                    Component(
                        kind="statement",
                        id=f"cmp.{topic.id}.stance",
                        data={"text": topic.stance},
                        source_refs=stance_refs,
                    )
                )
            components.append(
                Component(
                    kind="bullet-list",
                    id=fragment.component_id or "",
                    data={
                        "items": [
                            {"id": item_id, "text": items_by_id[item_id].text}
                            for item_id in fragment.member_ids
                        ]
                    },
                    source_refs=recommendation_refs,
                )
            )
            add(
                fragment.slide_id,
                "content",
                topic.question if fragment.ordinal == 1 else f"{topic.question}（续）",
                subtitle=topic.title,
                layout="two-column" if len(components) == 2 else "wide",
                components=tuple(components),
                notes=f"说明{topic.title}的议题、判断和材料支持建议。",
                source_refs=title_refs,
            )
    topic_by_id = {topic.id: topic for topic in model.topics}
    for request in model.requested_detail_pages:
        slides.append(
            _structured_detail_slide(model, request, topic_by_id[request.topic_ref])
        )
    closing_summary = (
        model.closing.summary or model.report.summary or "待补充：会议总结"
    )
    if model.closing.summary:
        closing_source_paths = ("closing.summary",)
    elif model.report.summary:
        closing_source_paths = ("report.summary",)
    else:
        closing_source_paths = ()
    add(
        "sys.closing",
        "closing",
        "会议小结",
        subtitle=closing_summary,
        notes="结束汇报，回顾材料中已明确的结论与待补充项。",
        source_refs=_visible_trace_refs(model, *closing_source_paths),
    )
    metadata = {
        **model.metadata,
        "title": model.meeting.title,
        "subtitle": model.meeting.subtitle,
        "speaker": model.meeting.speaker,
        "department": model.meeting.department,
        "meeting_group": model.meeting.group,
        "edition": model.meeting.edition,
        "date_location": model.meeting.date_location,
        "report_summary": model.report.summary,
    }
    deck = KingdeeDeck(
        deck_id=model.deck_id,
        scenario="meeting-report",
        metadata=metadata,
        slides=tuple(slides),
        source_trace=model.source_trace,
        identity_version=1,
        fragment_partitions=envelope,
    )
    _validate_structured_fragment_emission(deck, records)
    validate_structured_identity(deck)
    return deck


def plan_meeting(
    model: MeetingModel,
    options: dict[str, object] | None = None,
) -> KingdeeDeck:
    if options:
        raise ContractError(
            "meeting planner options cannot enable unproven detail pages"
        )
    if not model.normalization_report.ok:
        codes = ", ".join(issue.code for issue in model.normalization_report.fatal)
        raise ContractError(f"meeting normalization failed: {codes}")
    if model.identity_version is not None:
        if type(model.identity_version) is not int or model.identity_version != 1:
            raise ContractError("meeting identity capability must be literal integer 1")
        return _plan_meeting_structured(model)
    if (
        model.deck_id
        or model.metadata.get("deck_id")
        or model.fragment_projection is not None
    ):
        raise ContractError("legacy meeting model contains structured residue")
    if any(
        topic.id
        or any(getattr(topic, attribute) for attribute in ITEM_ATTRIBUTES.values())
        for topic in model.topics
    ) or any(
        request.id or request.topic_ref for request in model.requested_detail_pages
    ):
        raise ContractError("legacy meeting model contains structured residue")

    slides: list[Slide] = [
        Slide(
            id="slide-cover",
            role="cover",
            title=model.meeting.title,
            subtitle=model.meeting.subtitle,
            notes=f"会议场景：{model.report.purpose}。",
            source_refs=_trace_refs(
                model.source_trace,
                "meeting.title",
                "meeting.subtitle",
                "meeting.group",
                "meeting.edition",
                "meeting.date_location",
                "meeting.speaker",
                "meeting.department",
            ),
        )
    ]
    if len(model.topics) >= 2:
        slides.append(
            Slide(
                id="slide-agenda",
                role="agenda",
                title="会议议题",
                subtitle="\n".join(topic.title for topic in model.topics),
                notes="说明本次汇报的议题范围。",
                source_refs=_trace_refs(
                    model.source_trace,
                    *(f"topics[{index}].title" for index in range(len(model.topics))),
                ),
            )
        )
    for topic_index, topic in enumerate(model.topics, start=1):
        slides.extend(_topic_slides(model, topic, topic_index))

    ordinals: Counter[str] = Counter()
    for request in model.requested_detail_pages:
        ordinals[request.kind] += 1
        slides.append(_detail_slide(model, request, ordinals[request.kind]))

    closing_summary = (
        model.closing.summary or model.report.summary or "待补充：会议总结"
    )
    closing_refs = _trace_refs(
        model.source_trace,
        "closing.summary",
        "report.summary",
    )
    slides.append(
        Slide(
            id="slide-closing",
            role="closing",
            title="会议小结",
            subtitle=closing_summary,
            notes="结束汇报，回顾材料中已明确的结论与待补充项。",
            source_refs=closing_refs,
        )
    )
    metadata = {
        **model.metadata,
        "title": model.meeting.title,
        "subtitle": model.meeting.subtitle,
        "speaker": model.meeting.speaker,
        "department": model.meeting.department,
        "meeting_group": model.meeting.group,
        "edition": model.meeting.edition,
        "date_location": model.meeting.date_location,
        "report_summary": model.report.summary,
    }
    return KingdeeDeck(
        deck_id="kingdee-meeting-report",
        scenario="meeting-report",
        metadata=metadata,
        slides=tuple(slides),
        source_trace=model.source_trace,
    )
