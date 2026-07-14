from __future__ import annotations

from collections import Counter
from collections.abc import Iterable

from kingdee_slide.errors import ContractError
from kingdee_slide.ir import Component, KingdeeDeck, Slide, SourceTrace

from .model import DetailPageRequest, MeetingModel, MeetingTopic


MAX_RECOMMENDATIONS_PER_SLIDE = 6
DETAIL_LABELS = {
    "actions": ("行动项", "待补充：行动项"),
    "metrics": ("指标", "待补充：指标"),
    "risks": ("风险", "待补充：风险"),
    "owners": ("责任人", "待明确：责任人"),
    "decisions": ("决策事项", "待明确：决策事项"),
}


def _chunks(values: tuple[str, ...], size: int) -> Iterable[tuple[str, ...]]:
    for index in range(0, len(values), size):
        yield values[index : index + size]


def _trace_refs(traces: tuple[SourceTrace, ...], *field_paths: str) -> tuple[str, ...]:
    return tuple(
        trace.id
        for trace in traces
        if any(
            trace.field_path == path or trace.field_path.startswith(f"{path}[")
            for path in field_paths
        )
    )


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


def _topic_slides(model: MeetingModel, topic: MeetingTopic, topic_index: int) -> list[Slide]:
    recommendation_values = _topic_recommendations(topic)
    recommendation_chunks = tuple(
        _chunks(recommendation_values, MAX_RECOMMENDATIONS_PER_SLIDE)
    ) or ((),)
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
                notes=f"说明{topic.title}的核心判断和来源支持建议。",
                source_refs=question_refs,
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


def plan_meeting(
    model: MeetingModel,
    options: dict[str, object] | None = None,
) -> KingdeeDeck:
    if options:
        raise ContractError("meeting planner options cannot enable unproven detail pages")
    if not model.normalization_report.ok:
        codes = ", ".join(issue.code for issue in model.normalization_report.fatal)
        raise ContractError(f"meeting normalization failed: {codes}")

    slides: list[Slide] = [
        Slide(
            id="slide-cover",
            role="cover",
            title=model.meeting.title,
            subtitle=model.meeting.subtitle,
            notes=f"{model.meeting.group}进行{model.report.purpose}。",
        )
    ]
    if len(model.topics) >= 2:
        slides.append(
            Slide(
                id="slide-agenda",
                role="agenda",
                title="本次汇报围绕关键议题形成会议结论",
                subtitle="\n".join(topic.title for topic in model.topics),
                notes="说明本次汇报的议题范围。",
            )
        )
    for topic_index, topic in enumerate(model.topics, start=1):
        slides.extend(_topic_slides(model, topic, topic_index))

    ordinals: Counter[str] = Counter()
    for request in model.requested_detail_pages:
        ordinals[request.kind] += 1
        slides.append(_detail_slide(model, request, ordinals[request.kind]))

    closing_summary = (
        model.closing.summary
        or model.report.summary
        or "围绕关键议题形成共识，并明确下一步。"
    )
    slides.append(
        Slide(
            id="slide-closing",
            role="closing",
            title="形成共识，明确方向",
            subtitle=closing_summary,
            notes="结束汇报，提醒听众关注共识和下一步。",
        )
    )
    metadata = {
        "title": model.meeting.title,
        "subtitle": model.meeting.subtitle,
        "speaker": model.meeting.speaker,
        "department": model.meeting.department,
        "meeting_group": model.meeting.group,
        "edition": model.meeting.edition,
        "date_location": model.meeting.date_location,
        "confidentiality": "内部资料",
        "report_summary": model.report.summary,
    }
    return KingdeeDeck(
        deck_id="kingdee-meeting-report",
        scenario="meeting-report",
        metadata=metadata,
        slides=tuple(slides),
        source_trace=model.source_trace,
    )

