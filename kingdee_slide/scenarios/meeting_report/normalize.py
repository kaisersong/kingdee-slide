from __future__ import annotations

import re
from typing import Any, Mapping

from kingdee_slide.errors import ContractError
from kingdee_slide.brand.classification import normalize_classification
from kingdee_slide.brand.contract import resolve_brand
from kingdee_slide.ir import SourceTrace
from kingdee_slide.validation.issues import Issue, ValidationReport

from .model import (
    DetailPageRequest,
    MeetingClosing,
    MeetingInfo,
    MeetingModel,
    MeetingReport,
    MeetingTopic,
)


DETAIL_KINDS = frozenset({"actions", "metrics", "risks", "owners", "decisions"})
DETAIL_TERMS = {
    "actions": ("行动", "action"),
    "metrics": ("指标", "metric", "kpi"),
    "risks": ("风险", "risk"),
    "owners": ("责任人", "owner"),
    "decisions": ("决策", "decision"),
}
PAGE_INTENT_RE = re.compile(r"单独|独立|生成|页面|页|slide|page|separate", re.IGNORECASE)
POSITIVE_INTENT_RE = re.compile(r"请|需要|要求|增加|添加|生成|create|add|generate|please", re.IGNORECASE)
NEGATIVE_INTENT_RE = re.compile(
    r"不要|不需要|无需|禁止|取消|别|not\b|do\s+not|don't|without|cancel",
    re.IGNORECASE,
)
CONDITIONAL_INTENT_RE = re.compile(r"如果|若|除非|视情况|以后再|后续需要|\bif\b|unless|maybe", re.IGNORECASE)
REPORTED_INTENT_RE = re.compile(r"有人说|他人|转述|据说|quoted?|they\s+said", re.IGNORECASE)


def _text(value: Any) -> str:
    return "" if value is None else str(value).strip()


def _list(value: Any) -> tuple[str, ...]:
    if value is None:
        return ()
    if isinstance(value, list):
        result: list[str] = []
        for item in value:
            if isinstance(item, Mapping):
                label = _text(
                    item.get("text")
                    or item.get("label")
                    or item.get("title")
                    or item.get("name")
                )
                detail = _text(
                    item.get("detail") or item.get("description") or item.get("value")
                )
                rendered = "：".join(part for part in (label, detail) if part)
            else:
                rendered = _text(item)
            if rendered:
                result.append(rendered)
        return tuple(result)
    if isinstance(value, Mapping):
        return tuple(
            rendered
            for key, item in value.items()
            for rendered in ["：".join(part for part in (_text(key), _text(item)) if part)]
            if rendered
        )
    return tuple(
        part.strip(" -\t")
        for part in re.split(r"[\n；;]+", _text(value))
        if part.strip(" -\t")
    )


def _mapping(
    value: Any,
    field: str,
    issues: list[Issue],
) -> Mapping[str, Any]:
    if value is None:
        return {}
    if isinstance(value, Mapping):
        return value
    issues.append(Issue(f"meeting_{field}_type", f"{field} must be an object"))
    return {}


def _normalize_traces(raw: Any, issues: list[Issue], strict_trace: bool) -> tuple[SourceTrace, ...]:
    if raw is None:
        values: list[Any] = []
    elif isinstance(raw, list):
        values = raw
    else:
        issues.append(
            Issue("meeting_source_trace_type", "source_trace must be an array when present")
        )
        values = []

    if not values:
        issues.append(
            Issue(
                "meeting_source_trace_missing",
                "source_trace missing; generated facts must be treated as unverified",
                "fatal" if strict_trace else "warning",
            )
        )

    traces: list[SourceTrace] = []
    seen: set[str] = set()
    for index, raw_trace in enumerate(values, start=1):
        if not isinstance(raw_trace, Mapping):
            issues.append(
                Issue("meeting_source_trace_entry", f"source_trace[{index}] must be an object")
            )
            continue
        trace_data = dict(raw_trace)
        trace_data["id"] = _text(trace_data.get("id")) or f"src-{index:03d}"
        transform = _text(trace_data.get("transform")) or "copy"
        if transform == "condense":
            trace_data["transform"] = "summarize"
            trace_data["legacy_transform"] = "condense"
        if trace_data["id"] in seen:
            issues.append(
                Issue(
                    "meeting_source_trace_duplicate",
                    f"duplicate source trace id: {trace_data['id']}",
                )
            )
        seen.add(trace_data["id"])
        qualifiers = trace_data.get("qualifiers", ())
        if isinstance(qualifiers, str):
            trace_data["qualifiers"] = [qualifiers]
        try:
            traces.append(SourceTrace.from_dict(trace_data))
        except (ContractError, KeyError, TypeError, ValueError) as exc:
            issues.append(
                Issue(
                    "meeting_source_trace_invalid",
                    f"invalid source_trace[{index}]: {exc}",
                )
            )
    return tuple(traces)


def _has_explicit_detail_intent(kind: str, trace: SourceTrace) -> bool:
    excerpt = trace.source_excerpt.lower()
    field_path = trace.field_path.lower()
    request_origin = any(term in field_path for term in ("request", "prompt", "user"))
    kind_named = any(term in excerpt for term in DETAIL_TERMS[kind])
    mentioned_kinds = sum(
        any(term in excerpt for term in terms) for terms in DETAIL_TERMS.values()
    )
    return (
        trace.verified
        and not trace.missing
        and request_origin
        and kind_named
        and mentioned_kinds == 1
        and bool(PAGE_INTENT_RE.search(excerpt))
        and bool(POSITIVE_INTENT_RE.search(excerpt))
        and not NEGATIVE_INTENT_RE.search(excerpt)
        and not CONDITIONAL_INTENT_RE.search(excerpt)
        and not REPORTED_INTENT_RE.search(excerpt)
    )


def _fact_paths(raw: Mapping[str, Any]) -> tuple[str, ...]:
    paths: list[str] = []
    for group in ("meeting", "report", "closing"):
        value = raw.get(group)
        if not isinstance(value, Mapping):
            continue
        for field, field_value in value.items():
            values = _list(field_value) if isinstance(field_value, (list, Mapping)) else ()
            if values:
                paths.extend(f"{group}.{field}[{index}]" for index in range(len(values)))
            elif _text(field_value):
                paths.append(f"{group}.{field}")
    topics = raw.get("topics")
    if isinstance(topics, list):
        for topic_index, topic in enumerate(topics):
            if not isinstance(topic, Mapping):
                continue
            for field, field_value in topic.items():
                values = _list(field_value) if isinstance(field_value, (list, Mapping)) else ()
                if values:
                    paths.extend(
                        f"topics[{topic_index}].{field}[{item_index}]"
                        for item_index in range(len(values))
                    )
                elif _text(field_value):
                    paths.append(f"topics[{topic_index}].{field}")
    return tuple(paths)


def _trace_covers(trace: SourceTrace, required_path: str) -> bool:
    declared = re.sub(r"^topics\.(\d+)\.", r"topics[\1].", trace.field_path)
    return required_path == declared or required_path.startswith(f"{declared}[")


def _append_trace_coverage_issues(
    raw: Mapping[str, Any],
    traces: tuple[SourceTrace, ...],
    issues: list[Issue],
    strict_trace: bool,
) -> None:
    usable = tuple(trace for trace in traces if trace.verified and not trace.missing)
    for field_path in _fact_paths(raw):
        if any(_trace_covers(trace, field_path) for trace in usable):
            continue
        issues.append(
            Issue(
                "meeting_source_trace_uncovered",
                f"visible field has no verified source trace: {field_path}",
                "fatal" if strict_trace else "warning",
            )
        )


def _normalize_detail_requests(
    raw: Any,
    topics: tuple[MeetingTopic, ...],
    traces: tuple[SourceTrace, ...],
    issues: list[Issue],
) -> tuple[DetailPageRequest, ...]:
    if raw is None:
        return ()
    if not isinstance(raw, list):
        issues.append(
            Issue("meeting_detail_intent_type", "requested_detail_pages must be an array")
        )
        return ()

    trace_by_id = {trace.id: trace for trace in traces}
    requests: list[DetailPageRequest] = []
    for index, value in enumerate(raw, start=1):
        if not isinstance(value, Mapping):
            issues.append(
                Issue(
                    "meeting_detail_intent_invalid",
                    f"requested_detail_pages[{index}] must be an object",
                )
            )
            continue
        kind = _text(value.get("type"))
        source_ref = _text(value.get("source_ref"))
        try:
            topic_index = int(value.get("topic", 0))
        except (TypeError, ValueError):
            topic_index = 0
        trace = trace_by_id.get(source_ref)
        valid = (
            kind in DETAIL_KINDS
            and 1 <= topic_index <= len(topics)
            and trace is not None
            and _has_explicit_detail_intent(kind, trace)
        )
        if not valid:
            issues.append(
                Issue(
                    "meeting_detail_intent_invalid",
                    f"requested detail page {index} lacks source-backed explicit user intent",
                )
            )
            continue
        requests.append(DetailPageRequest(kind, topic_index, source_ref))
    return tuple(requests)


def normalize_meeting(
    raw: Mapping[str, Any],
    source_context: Mapping[str, Any] | None = None,
    *,
    strict_trace: bool = False,
) -> MeetingModel:
    del source_context
    issues: list[Issue] = []
    meeting_raw = _mapping(raw.get("meeting"), "meeting", issues)
    report_raw = _mapping(raw.get("report"), "report", issues)
    closing_raw = _mapping(raw.get("closing"), "closing", issues)
    metadata, classification_report = normalize_classification(
        {
            key: meeting_raw.get(key)
            for key in ("brand_profile", "classification", "confidentiality")
            if meeting_raw.get(key) is not None
        }
    )
    brand = resolve_brand(str(metadata.get("brand_profile") or "") or None)
    metadata["brand_profile"] = brand.id
    issues.extend(classification_report.issues)

    title = _text(meeting_raw.get("title"))
    group = _text(meeting_raw.get("group"))
    if not title:
        issues.append(
            Issue("meeting_title_defaulted", "meeting.title missing; using default", "warning")
        )
    if not group:
        issues.append(
            Issue("meeting_group_defaulted", "meeting.group missing; using default", "warning")
        )
    meeting = MeetingInfo(
        title=title or "金蝶会议汇报",
        subtitle=_text(meeting_raw.get("subtitle")) or "会议汇报",
        group=group,
        edition=_text(meeting_raw.get("edition")),
        date_location=_text(meeting_raw.get("date_location")),
        speaker=_text(meeting_raw.get("speaker")),
        department=_text(meeting_raw.get("department")),
    )
    report = MeetingReport(
        purpose=_text(report_raw.get("purpose")) or "小组汇报",
        audience=_text(report_raw.get("audience")) or "经营管理团队",
        tone=_text(report_raw.get("tone")) or "正式、聚焦、可执行",
        desired_action=_text(report_raw.get("desired_action")) or "待明确：期望行动",
        summary=_text(report_raw.get("summary")),
    )

    topics_raw = raw.get("topics")
    if topics_raw is None:
        topics_raw = []
    if not isinstance(topics_raw, list):
        issues.append(Issue("meeting_topics_type", "topics must be an array"))
        topics_raw = []
    topics: list[MeetingTopic] = []
    for index, raw_topic in enumerate(topics_raw, start=1):
        if not isinstance(raw_topic, Mapping):
            issues.append(
                Issue("meeting_topic_type", f"topics[{index}] must be an object")
            )
            continue
        topic_title = _text(raw_topic.get("title")) or f"议题{index}"
        question = _text(raw_topic.get("question")) or topic_title
        recommendations = _list(raw_topic.get("recommendations"))
        if not recommendations:
            issues.append(
                Issue(
                    "meeting_recommendations_missing",
                    f"{topic_title}: recommendations missing",
                    "warning",
                )
            )
        topics.append(
            MeetingTopic(
                title=topic_title,
                question=question,
                stance=_text(raw_topic.get("stance")),
                recommendations=recommendations,
                actions=_list(raw_topic.get("actions")),
                metrics=_list(raw_topic.get("metrics")),
                risks=_list(raw_topic.get("risks")),
                owners=_list(raw_topic.get("owners")),
                decisions=_list(raw_topic.get("decisions")),
            )
        )
    if not topics:
        issues.append(
            Issue("meeting_topics_missing", "topics must contain at least one topic")
        )

    traces = _normalize_traces(raw.get("source_trace"), issues, strict_trace)
    _append_trace_coverage_issues(raw, traces, issues, strict_trace)
    topic_tuple = tuple(topics)
    detail_requests = _normalize_detail_requests(
        raw.get("requested_detail_pages"), topic_tuple, traces, issues
    )
    closing = MeetingClosing(
        summary=_text(closing_raw.get("summary")),
        next_steps=_list(closing_raw.get("next_steps")),
    )
    return MeetingModel(
        meeting=meeting,
        report=report,
        topics=topic_tuple,
        closing=closing,
        source_trace=traces,
        requested_detail_pages=detail_requests,
        metadata=metadata,
        normalization_report=ValidationReport(tuple(issues)),
    )
