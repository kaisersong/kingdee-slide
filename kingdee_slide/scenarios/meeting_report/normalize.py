from __future__ import annotations

import hashlib
import re
import unicodedata
from typing import Any, Mapping

from kingdee_slide.canonical_json import canonical_json_bytes
from kingdee_slide.errors import ContractError
from kingdee_slide.brand.classification import normalize_classification
from kingdee_slide.brand.contract import resolve_brand
from kingdee_slide.fragmentation import (
    FragmentCandidateProjection,
    FragmentFamilyCandidate,
    FragmentMemberCandidate,
    validate_user_identity_seed,
)
from kingdee_slide.ir import SourceTrace, parse_identity_capability
from kingdee_slide.validation.issues import Issue, ValidationReport

from .model import (
    DetailPageRequest,
    MeetingClosing,
    MeetingInfo,
    MeetingListItem,
    MeetingModel,
    MeetingReport,
    MeetingTopic,
)


DETAIL_KINDS = frozenset({"actions", "metrics", "risks", "owners", "decisions"})
VISIBLE_LIST_FIELDS = (
    "recommendations",
    "actions",
    "metrics",
    "risks",
    "owners",
    "decisions",
)
ITEM_ATTRIBUTES = {
    "recommendations": "recommendation_items",
    "actions": "action_items",
    "metrics": "metric_items",
    "risks": "risk_items",
    "owners": "owner_items",
    "decisions": "decision_items",
}
DETAIL_TERMS = {
    "actions": ("行动", "action"),
    "metrics": ("指标", "metric", "kpi"),
    "risks": ("风险", "risk"),
    "owners": ("责任人", "owner"),
    "decisions": ("决策", "decision"),
}
PAGE_INTENT_RE = re.compile(
    r"单独|独立|生成|页面|页|slide|page|separate", re.IGNORECASE
)
POSITIVE_INTENT_RE = re.compile(
    r"请|需要|要求|增加|添加|生成|create|add|generate|please", re.IGNORECASE
)
NEGATIVE_INTENT_RE = re.compile(
    r"不要|不需要|无需|禁止|取消|别|not\b|do\s+not|don't|without|cancel",
    re.IGNORECASE,
)
CONDITIONAL_INTENT_RE = re.compile(
    r"如果|若|除非|视情况|以后再|后续需要|\bif\b|unless|maybe", re.IGNORECASE
)
REPORTED_INTENT_RE = re.compile(
    r"有人说|他人|转述|据说|quoted?|they\s+said", re.IGNORECASE
)
_YEAR_TITLE_RE = re.compile(
    r"^(?P<year>[0-9]{4})(?:年(?!度)|[./·-]|[ \t]+)"
    r"[ \t]*(?P<title>\S(?:.*\S)?)$"
)


def _require_mapping(value: Any, path: str) -> Mapping[str, Any]:
    if not isinstance(value, Mapping):
        raise ContractError(f"{path} must be an object")
    return value


def _require_list(value: Any, path: str) -> list[Any]:
    if not isinstance(value, list):
        raise ContractError(f"{path} must be an array")
    return value


def _validate_identity_items(
    value: Any,
    path: str,
    register: Any,
    *,
    required: bool,
) -> None:
    items = _require_list(value, path)
    if required and not items:
        raise ContractError(f"{path} must be non-empty")
    for index, raw_item in enumerate(items):
        item_path = f"{path}[{index}]"
        item = _require_mapping(raw_item, item_path)
        if set(item) != {"id", "text"}:
            raise ContractError(f"{item_path} must be exactly {{id, text}}")
        register(item.get("id"), f"{item_path}.id")
        if not isinstance(item.get("text"), str) or not item["text"].strip():
            raise ContractError(f"{item_path}.text must be a non-empty string")


def _has_explicit_detail_intent_raw(kind: str, trace: Mapping[str, Any]) -> bool:
    excerpt = trace.get("source_excerpt")
    field_path = trace.get("field_path")
    if not isinstance(excerpt, str) or not isinstance(field_path, str):
        return False
    excerpt = excerpt.lower()
    field_path = field_path.lower()
    request_origin = any(term in field_path for term in ("request", "prompt", "user"))
    kind_named = any(term in excerpt for term in DETAIL_TERMS[kind])
    mentioned_kinds = sum(
        any(term in excerpt for term in terms) for terms in DETAIL_TERMS.values()
    )
    return (
        trace.get("verified") is True
        and trace.get("missing", False) is False
        and request_origin
        and kind_named
        and mentioned_kinds == 1
        and bool(PAGE_INTENT_RE.search(excerpt))
        and bool(POSITIVE_INTENT_RE.search(excerpt))
        and not NEGATIVE_INTENT_RE.search(excerpt)
        and not CONDITIONAL_INTENT_RE.search(excerpt)
        and not REPORTED_INTENT_RE.search(excerpt)
    )


def _validate_meeting_identity_v1_raw(raw: Mapping[str, Any]) -> None:
    allowed_root = {
        "identity",
        "meeting",
        "report",
        "topics",
        "closing",
        "source_trace",
        "requested_detail_pages",
    }
    if set(raw) - allowed_root:
        raise ContractError("$ has unsupported v1 field")

    def require_closed(value: Mapping[str, Any], path: str, allowed: set[str]) -> None:
        if set(value) - allowed:
            raise ContractError(f"{path} has unsupported v1 field")

    identities: dict[str, str] = {}

    def register(value: Any, path: str) -> str:
        seed = validate_user_identity_seed(value, path)
        first_path = identities.get(seed)
        if first_path is not None:
            raise ContractError(
                f"duplicate meeting identity {seed!r}: {path} conflicts with {first_path}"
            )
        identities[seed] = path
        return seed

    meeting = _require_mapping(raw.get("meeting"), "$.meeting")
    require_closed(
        meeting,
        "$.meeting",
        {
            "deck_id",
            "title",
            "subtitle",
            "group",
            "edition",
            "date_location",
            "speaker",
            "department",
            "year",
            "brand_profile",
            "classification",
            "confidentiality",
        },
    )
    if "classification" in meeting and "confidentiality" in meeting:
        raise ContractError(
            "$.meeting identity-v1 cannot contain both classification and confidentiality"
        )
    for field_name in (
        "title",
        "subtitle",
        "group",
        "edition",
        "date_location",
        "speaker",
        "department",
        "confidentiality",
    ):
        if field_name in meeting and not isinstance(meeting[field_name], str):
            raise ContractError(f"$.meeting.{field_name} must be a string")
    if "year" in meeting and (
        type(meeting["year"]) is not int
        or not 1900 <= meeting["year"] <= 2099
    ):
        raise ContractError("$.meeting.year must be an integer from 1900 to 2099")
    if "brand_profile" in meeting:
        brand_profile = meeting["brand_profile"]
        if not isinstance(brand_profile, str):
            raise ContractError("$.meeting.brand_profile must be a string")
        if brand_profile not in {"group-standard-2024", "kingdee-standard-v1"}:
            raise ContractError("$.meeting.brand_profile is invalid")
    if "classification" in meeting:
        classification = meeting["classification"]
        if not isinstance(classification, str):
            raise ContractError("$.meeting.classification must be a string")
        if classification not in {
            "01-top-secret",
            "02-confidential",
            "03-secret",
            "04-internal",
            "public",
        }:
            raise ContractError("$.meeting.classification is invalid")
    register(meeting.get("deck_id"), "$.meeting.deck_id")
    report = _require_mapping(raw.get("report", {}), "$.report")
    require_closed(
        report, "$.report", {"purpose", "audience", "tone", "desired_action", "summary"}
    )
    for field_name in ("purpose", "audience", "tone", "desired_action", "summary"):
        if field_name in report and not isinstance(report[field_name], str):
            raise ContractError(f"$.report.{field_name} must be a string")
    topics = _require_list(raw.get("topics"), "$.topics")
    if not topics:
        raise ContractError("$.topics must be non-empty")
    topic_by_id: dict[str, Mapping[str, Any]] = {}
    for topic_index, raw_topic in enumerate(topics):
        topic_path = f"$.topics[{topic_index}]"
        topic = _require_mapping(raw_topic, topic_path)
        topic_id = register(topic.get("id"), f"{topic_path}.id")
        topic_by_id[topic_id] = topic
        for field_name in ("title", "question", "stance"):
            if field_name in topic and not isinstance(topic[field_name], str):
                raise ContractError(f"{topic_path}.{field_name} must be a string")
        allowed = {"id", "title", "question", "stance", *VISIBLE_LIST_FIELDS}
        unknown = set(topic) - allowed
        if unknown:
            raise ContractError(f"{topic_path} has unsupported v1 field")
        for field_name in VISIBLE_LIST_FIELDS:
            if field_name not in topic and field_name != "recommendations":
                continue
            _validate_identity_items(
                topic.get(field_name),
                f"{topic_path}.{field_name}",
                register,
                required=field_name == "recommendations",
            )

    closing = _require_mapping(raw.get("closing", {}), "$.closing")
    require_closed(closing, "$.closing", {"summary", "next_steps"})
    if "summary" in closing and not isinstance(closing["summary"], str):
        raise ContractError("$.closing.summary must be a string")
    if "next_steps" in closing:
        next_steps = _require_list(closing["next_steps"], "$.closing.next_steps")
        if next_steps:
            raise ContractError("$.closing.next_steps must be absent or empty")

    traces = _require_list(raw.get("source_trace", []), "$.source_trace")
    trace_by_id: dict[str, Mapping[str, Any]] = {}
    for trace_index, raw_trace in enumerate(traces):
        trace_path = f"$.source_trace[{trace_index}]"
        trace = _require_mapping(raw_trace, trace_path)
        require_closed(
            trace,
            trace_path,
            {
                "id",
                "field_path",
                "source_excerpt",
                "transform",
                "legacy_transform",
                "verified",
                "qualifiers",
                "missing",
            },
        )
        if "transform" in trace and not isinstance(trace["transform"], str):
            raise ContractError(f"{trace_path}.transform must be a string")
        if (
            not isinstance(trace.get("field_path"), str)
            or not trace["field_path"].strip()
        ):
            raise ContractError(f"{trace_path}.field_path must be a non-empty string")
        if not isinstance(trace.get("source_excerpt"), str):
            raise ContractError(f"{trace_path}.source_excerpt must be a string")
        if trace.get("transform", "copy") not in {
            "copy",
            "dedupe",
            "merge",
            "summarize",
            "condense",
        }:
            raise ContractError(f"{trace_path}.transform is invalid")
        if (
            "legacy_transform" in trace
            and trace["legacy_transform"] is not None
            and not isinstance(trace["legacy_transform"], str)
        ):
            raise ContractError(
                f"{trace_path}.legacy_transform must be a string or null"
            )
        if "verified" in trace and not isinstance(trace["verified"], bool):
            raise ContractError(f"{trace_path}.verified must be a boolean")
        if "missing" in trace and not isinstance(trace["missing"], bool):
            raise ContractError(f"{trace_path}.missing must be a boolean")
        if "qualifiers" in trace:
            qualifiers = trace["qualifiers"]
            if not isinstance(qualifiers, (str, list)) or (
                isinstance(qualifiers, list)
                and not all(isinstance(item, str) for item in qualifiers)
            ):
                raise ContractError(
                    f"{trace_path}.qualifiers must be a string or string array"
                )
        trace_id = register(trace.get("id"), f"{trace_path}.id")
        trace_by_id[trace_id] = trace

    requests = _require_list(
        raw.get("requested_detail_pages", []), "$.requested_detail_pages"
    )
    detail_pairs: set[tuple[str, str]] = set()
    for request_index, raw_request in enumerate(requests):
        request_path = f"$.requested_detail_pages[{request_index}]"
        request = _require_mapping(raw_request, request_path)
        if set(request) != {"id", "type", "topic_ref", "source_ref"}:
            raise ContractError(
                f"{request_path} must be exactly {{id, type, topic_ref, source_ref}}"
            )
        register(request.get("id"), f"{request_path}.id")
        kind = request.get("type")
        if not isinstance(kind, str) or kind not in DETAIL_KINDS:
            raise ContractError(f"{request_path}.type is invalid")
        topic_ref = request.get("topic_ref")
        if not isinstance(topic_ref, str) or topic_ref not in topic_by_id:
            raise ContractError(f"{request_path}.topic_ref must resolve to a topic id")
        pair = (topic_ref, kind)
        if pair in detail_pairs:
            raise ContractError(f"duplicate detail request for {topic_ref}/{kind}")
        detail_pairs.add(pair)
        source_ref = request.get("source_ref")
        trace = trace_by_id.get(source_ref) if isinstance(source_ref, str) else None
        if trace is None:
            raise ContractError(
                f"{request_path}.source_ref must resolve to a source trace"
            )
        if not _has_explicit_detail_intent_raw(kind, trace):
            raise ContractError(
                f"{request_path}.source_ref lacks verified explicit user intent"
            )
        if not topic_by_id[topic_ref].get(kind):
            raise ContractError(f"{request_path} requires a non-empty {kind} list")


def _normalized_text_chars(value: Any, path: str) -> int:
    if not isinstance(value, str):
        raise ContractError(f"{path} must be a normalized typed string")
    normalized = value.replace("\r\n", "\n").replace("\r", "\n")
    if any(0xD800 <= ord(character) <= 0xDFFF for character in normalized):
        raise ContractError(f"{path} contains a lone surrogate")
    return len(unicodedata.normalize("NFC", normalized))


def _meeting_fragment_projection(
    topics: tuple[MeetingTopic, ...],
) -> FragmentCandidateProjection:
    families: list[FragmentFamilyCandidate] = []
    for topic_index, topic in enumerate(topics):
        members = tuple(
            FragmentMemberCandidate(
                member_id=item.id,
                member_kind="item",
                weight_facts=(
                    ("member_count", 1),
                    (
                        "text_chars",
                        _normalized_text_chars(
                            item.text,
                            f"topics[{topic_index}].recommendations[{item.id}].text",
                        ),
                    ),
                ),
            )
            for item in topic.recommendation_items
        )
        families.append(
            FragmentFamilyCandidate(
                family_key=topic.id,
                family_kind="single-collection",
                base_slide_id=topic.id,
                base_component_id=f"cmp.{topic.id}.recommendations",
                members=members,
            )
        )
    return FragmentCandidateProjection(
        version=1,
        scenario="meeting-report",
        families=tuple(sorted(families, key=lambda family: family.family_key)),
    )


def _text(value: Any) -> str:
    return "" if value is None else str(value).strip()


def _meeting_year_and_title(meeting: Mapping[str, Any]) -> tuple[int | None, str]:
    title = _text(meeting.get("title"))
    explicit = meeting.get("year")
    if explicit is None:
        year = None
    else:
        if type(explicit) is not int or not 1900 <= explicit <= 2099:
            raise ContractError("$.meeting.year must be an integer from 1900 to 2099")
        year = explicit

    prefix = _YEAR_TITLE_RE.fullmatch(title)
    if prefix is not None and prefix.group("title")[0] in "./·-":
        raise ContractError("$.meeting.title has a malformed year prefix")
    if prefix is None and (
        re.match(r"^[0-9]{1,3}年", title)
        or re.match(r"^[0-9]{4}", title)
    ):
        raise ContractError("$.meeting.title has a malformed year prefix")
    if year is None or prefix is None:
        return year, title
    prefix_year = int(prefix.group("year"))
    if prefix_year != year:
        raise ContractError("$.meeting.year conflicts with $.meeting.title")
    return year, prefix.group("title")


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
            for rendered in [
                "：".join(part for part in (_text(key), _text(item)) if part)
            ]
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


def _normalize_traces(
    raw: Any, issues: list[Issue], strict_trace: bool
) -> tuple[SourceTrace, ...]:
    if raw is None:
        values: list[Any] = []
    elif isinstance(raw, list):
        values = raw
    else:
        issues.append(
            Issue(
                "meeting_source_trace_type",
                "source_trace must be an array when present",
            )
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
                Issue(
                    "meeting_source_trace_entry",
                    f"source_trace[{index}] must be an object",
                )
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
            values = (
                _list(field_value) if isinstance(field_value, (list, Mapping)) else ()
            )
            if values:
                paths.extend(
                    f"{group}.{field}[{index}]" for index in range(len(values))
                )
            elif _text(field_value):
                paths.append(f"{group}.{field}")
    topics = raw.get("topics")
    if isinstance(topics, list):
        for topic_index, topic in enumerate(topics):
            if not isinstance(topic, Mapping):
                continue
            for field, field_value in topic.items():
                values = (
                    _list(field_value)
                    if isinstance(field_value, (list, Mapping))
                    else ()
                )
                if values:
                    paths.extend(
                        f"topics[{topic_index}].{field}[{item_index}]"
                        for item_index in range(len(values))
                    )
                elif _text(field_value):
                    paths.append(f"topics[{topic_index}].{field}")
    return tuple(paths)


def _identity_visible_fact_paths(raw: Mapping[str, Any]) -> tuple[str, ...]:
    paths: list[str] = []
    meeting = raw.get("meeting")
    if isinstance(meeting, Mapping):
        for field in (
            "title",
            "subtitle",
            "group",
            "edition",
            "date_location",
            "speaker",
            "department",
            "year",
            "classification",
            "confidentiality",
        ):
            value = meeting.get(field)
            if (
                (isinstance(value, str) and _text(value))
                or (field == "year" and type(value) is int)
            ):
                paths.append(f"meeting.{field}")
    report = raw.get("report")
    if isinstance(report, Mapping):
        purpose = report.get("purpose")
        if isinstance(purpose, str) and _text(purpose):
            paths.append("report.purpose")
    topics = raw.get("topics")
    if not isinstance(topics, list):
        return tuple(paths)
    topic_indexes = {
        topic.get("id"): index
        for index, topic in enumerate(topics)
        if isinstance(topic, Mapping) and isinstance(topic.get("id"), str)
    }
    requested_details = {
        (topic_indexes.get(request.get("topic_ref")), request.get("type"))
        for request in raw.get("requested_detail_pages", [])
        if isinstance(request, Mapping)
    }
    for topic_index, topic in enumerate(topics):
        if not isinstance(topic, Mapping):
            continue
        for field in ("title", "question", "stance"):
            value = topic.get(field)
            if isinstance(value, str) and _text(value):
                paths.append(f"topics[{topic_index}].{field}")
        for field in VISIBLE_LIST_FIELDS:
            if (
                field != "recommendations"
                and (topic_index, field) not in requested_details
            ):
                continue
            items = topic.get(field)
            if isinstance(items, list) and items:
                paths.extend(
                    f"topics[{topic_index}].{field}[{item_index}]"
                    for item_index in range(len(items))
                )
    closing = raw.get("closing")
    closing_summary = closing.get("summary") if isinstance(closing, Mapping) else None
    if isinstance(closing_summary, str) and _text(closing_summary):
        paths.append("closing.summary")
    elif isinstance(raw.get("report"), Mapping):
        report_summary = raw["report"].get("summary")
        if isinstance(report_summary, str) and _text(report_summary):
            paths.append("report.summary")
    return tuple(paths)


def _identity_source_visibility_inputs(
    raw: Mapping[str, Any],
) -> tuple[tuple[str, str], ...]:
    inputs: list[tuple[str, str]] = []
    meeting = raw["meeting"]
    normalized_year, normalized_title = _meeting_year_and_title(meeting)
    for field in (
        "title",
        "subtitle",
        "group",
        "edition",
        "date_location",
        "speaker",
        "department",
        "year",
        "classification",
        "confidentiality",
    ):
        if field == "title":
            value = normalized_title
        elif field == "year":
            value = _text(normalized_year)
        else:
            value = _text(meeting.get(field))
        inputs.append((f"meeting.{field}", value))
    report = raw.get("report", {})
    for field in ("purpose", "summary"):
        inputs.append((f"report.{field}", _text(report.get(field))))
    for topic_index, topic in enumerate(raw["topics"]):
        for field in ("title", "question", "stance"):
            inputs.append((f"topics[{topic_index}].{field}", _text(topic.get(field))))
        for field in VISIBLE_LIST_FIELDS:
            for item_index, item in enumerate(topic.get(field, [])):
                inputs.append(
                    (
                        f"topics[{topic_index}].{field}[{item_index}]",
                        _text(item.get("text")),
                    )
                )
    closing = raw.get("closing", {})
    inputs.append(("closing.summary", _text(closing.get("summary"))))
    return tuple(inputs)


def _source_visibility_digest(
    inputs: tuple[tuple[str, str], ...],
) -> str:
    payload = [[path, value] for path, value in inputs]
    return (
        "sha256:"
        + hashlib.sha256(canonical_json_bytes({"inputs": payload})).hexdigest()
    )


def _source_trace_digest(
    traces: tuple[SourceTrace, ...],
    *,
    strict_trace: bool,
) -> str:
    payload = {
        "strict_trace": strict_trace,
        "source_trace": [trace.to_dict() for trace in traces],
    }
    return "sha256:" + hashlib.sha256(canonical_json_bytes(payload)).hexdigest()


def _expected_visible_source_paths(model: MeetingModel) -> tuple[str, ...]:
    values = dict(model.source_visibility_inputs)
    paths: list[str] = []
    for field in (
        "title",
        "subtitle",
        "group",
        "edition",
        "date_location",
        "speaker",
        "department",
        "year",
        "classification",
        "confidentiality",
    ):
        path = f"meeting.{field}"
        if values[path]:
            paths.append(path)
    if values["report.purpose"]:
        paths.append("report.purpose")
    requested_details = {
        (request.topic_index - 1, request.kind)
        for request in model.requested_detail_pages
    }
    for topic_index, topic in enumerate(model.topics):
        for field in ("title", "question", "stance"):
            path = f"topics[{topic_index}].{field}"
            if values[path]:
                paths.append(path)
        for field in VISIBLE_LIST_FIELDS:
            if (
                field != "recommendations"
                and (topic_index, field) not in requested_details
            ):
                continue
            items = getattr(topic, ITEM_ATTRIBUTES[field])
            paths.extend(
                f"topics[{topic_index}].{field}[{item_index}]"
                for item_index in range(len(items))
            )
    if values["closing.summary"]:
        paths.append("closing.summary")
    elif values["report.summary"]:
        paths.append("report.summary")
    return tuple(paths)


def _validate_source_visibility_projection(model: MeetingModel) -> None:
    inputs = model.source_visibility_inputs
    if not isinstance(inputs, tuple) or any(
        not isinstance(item, tuple)
        or len(item) != 2
        or not isinstance(item[0], str)
        or not isinstance(item[1], str)
        for item in inputs
    ):
        raise ContractError("source_visibility_inputs must be string pairs")
    if not isinstance(
        model.source_visibility_digest, str
    ) or model.source_visibility_digest != _source_visibility_digest(inputs):
        raise ContractError("source_visibility_digest projection drift")

    expected_paths = [
        f"meeting.{field}"
        for field in (
            "title",
            "subtitle",
            "group",
            "edition",
            "date_location",
            "speaker",
            "department",
            "year",
            "classification",
            "confidentiality",
        )
    ]
    expected_paths.extend(("report.purpose", "report.summary"))
    for topic_index, topic in enumerate(model.topics):
        expected_paths.extend(
            f"topics[{topic_index}].{field}"
            for field in ("title", "question", "stance")
        )
        for field in VISIBLE_LIST_FIELDS:
            expected_paths.extend(
                f"topics[{topic_index}].{field}[{item_index}]"
                for item_index in range(len(getattr(topic, ITEM_ATTRIBUTES[field])))
            )
    expected_paths.append("closing.summary")
    if tuple(path for path, _ in inputs) != tuple(expected_paths):
        raise ContractError("source_visibility_inputs path projection drift")
    values = dict(inputs)

    meeting_expectations = {
        "title": values["meeting.title"] or "金蝶会议汇报",
        "subtitle": values["meeting.subtitle"] or "会议汇报",
        "group": values["meeting.group"],
        "edition": values["meeting.edition"],
        "date_location": values["meeting.date_location"],
        "speaker": values["meeting.speaker"],
        "department": values["meeting.department"],
    }
    if any(
        getattr(model.meeting, field) != expected
        for field, expected in meeting_expectations.items()
    ):
        raise ContractError("source_visibility_inputs meeting projection drift")
    expected_year = (
        int(values["meeting.year"])
        if values["meeting.year"]
        else None
    )
    if model.metadata.get("year") != expected_year:
        raise ContractError("source_visibility_inputs meeting year projection drift")
    classification, _ = normalize_classification(
        {
            key: values[f"meeting.{key}"]
            for key in ("classification", "confidentiality")
            if values[f"meeting.{key}"]
        }
    )
    if any(
        model.metadata.get(key) != classification.get(key)
        for key in ("classification", "_classification_source")
    ):
        raise ContractError("source_visibility_inputs classification projection drift")
    if (
        model.report.purpose != (values["report.purpose"] or "小组汇报")
        or model.report.summary != values["report.summary"]
    ):
        raise ContractError("source_visibility_inputs report projection drift")
    for topic_index, topic in enumerate(model.topics, start=1):
        raw_title = values[f"topics[{topic_index - 1}].title"]
        expected_title = raw_title or f"议题{topic_index}"
        expected_question = (
            values[f"topics[{topic_index - 1}].question"] or expected_title
        )
        if (
            topic.title != expected_title
            or topic.question != expected_question
            or topic.stance != values[f"topics[{topic_index - 1}].stance"]
        ):
            raise ContractError("source_visibility_inputs topic projection drift")
        for field in VISIBLE_LIST_FIELDS:
            item_values = tuple(
                values[f"topics[{topic_index - 1}].{field}[{item_index}]"]
                for item_index in range(len(getattr(topic, ITEM_ATTRIBUTES[field])))
            )
            if item_values != tuple(
                item.text for item in getattr(topic, ITEM_ATTRIBUTES[field])
            ):
                raise ContractError("source_visibility_inputs item projection drift")
    if model.closing.summary != values["closing.summary"]:
        raise ContractError("source_visibility_inputs closing projection drift")
    if model.visible_source_paths != _expected_visible_source_paths(model):
        raise ContractError("visible_source_paths projection drift")


def _trace_covers(trace: SourceTrace, required_path: str) -> bool:
    declared = re.sub(r"^topics\.(\d+)\.", r"topics[\1].", trace.field_path)
    return required_path == declared or required_path.startswith(f"{declared}[")


def _append_trace_coverage_issues(
    raw: Mapping[str, Any],
    traces: tuple[SourceTrace, ...],
    issues: list[Issue],
    strict_trace: bool,
    *,
    identity: bool = False,
) -> None:
    usable = tuple(trace for trace in traces if trace.verified and not trace.missing)
    fact_paths = _identity_visible_fact_paths(raw) if identity else _fact_paths(raw)
    for field_path in fact_paths:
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
            Issue(
                "meeting_detail_intent_type", "requested_detail_pages must be an array"
            )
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


def _identity_items(
    raw_topic: Mapping[str, Any], field_name: str
) -> tuple[MeetingListItem, ...]:
    value = raw_topic.get(field_name)
    if value is None:
        return ()
    return tuple(MeetingListItem(id=item["id"], text=item["text"]) for item in value)


def _normalize_meeting_identity_v1(
    raw: Mapping[str, Any],
    *,
    strict_trace: bool,
) -> MeetingModel:
    issues: list[Issue] = []
    meeting_raw = _require_mapping(raw["meeting"], "$.meeting")
    report_raw = _require_mapping(raw.get("report", {}), "$.report")
    closing_raw = _require_mapping(raw.get("closing", {}), "$.closing")
    year, title = _meeting_year_and_title(meeting_raw)
    metadata, classification_report = normalize_classification(
        {
            key: meeting_raw.get(key)
            for key in ("brand_profile", "classification", "confidentiality")
            if meeting_raw.get(key) is not None
        }
    )
    brand = resolve_brand(str(metadata.get("brand_profile") or "") or None)
    metadata["brand_profile"] = brand.id
    metadata["deck_id"] = meeting_raw["deck_id"]
    metadata["year"] = year
    issues.extend(classification_report.issues)
    meeting = MeetingInfo(
        title=title or "金蝶会议汇报",
        subtitle=_text(meeting_raw.get("subtitle")) or "会议汇报",
        group=_text(meeting_raw.get("group")),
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
    topics = tuple(
        MeetingTopic(
            title=(topic_title := _text(raw_topic.get("title")) or f"议题{index}"),
            question=_text(raw_topic.get("question")) or topic_title,
            stance=_text(raw_topic.get("stance")),
            recommendations=tuple(
                item.text for item in _identity_items(raw_topic, "recommendations")
            ),
            actions=tuple(item.text for item in _identity_items(raw_topic, "actions")),
            metrics=tuple(item.text for item in _identity_items(raw_topic, "metrics")),
            risks=tuple(item.text for item in _identity_items(raw_topic, "risks")),
            owners=tuple(item.text for item in _identity_items(raw_topic, "owners")),
            decisions=tuple(
                item.text for item in _identity_items(raw_topic, "decisions")
            ),
            id=raw_topic["id"],
            recommendation_items=_identity_items(raw_topic, "recommendations"),
            action_items=_identity_items(raw_topic, "actions"),
            metric_items=_identity_items(raw_topic, "metrics"),
            risk_items=_identity_items(raw_topic, "risks"),
            owner_items=_identity_items(raw_topic, "owners"),
            decision_items=_identity_items(raw_topic, "decisions"),
        )
        for index, raw_topic in enumerate(raw["topics"], start=1)
    )
    traces = _normalize_traces(raw.get("source_trace"), issues, strict_trace)
    _append_trace_coverage_issues(
        raw,
        traces,
        issues,
        strict_trace,
        identity=True,
    )
    topic_index = {topic.id: index for index, topic in enumerate(topics, start=1)}
    detail_requests = tuple(
        DetailPageRequest(
            kind=request["type"],
            topic_index=topic_index[request["topic_ref"]],
            source_ref=request["source_ref"],
            id=request["id"],
            topic_ref=request["topic_ref"],
        )
        for request in raw.get("requested_detail_pages", [])
    )
    source_visibility_inputs = _identity_source_visibility_inputs(raw)
    model = MeetingModel(
        meeting=meeting,
        report=report,
        topics=topics,
        closing=MeetingClosing(
            summary=_text(closing_raw.get("summary")),
            next_steps=(),
        ),
        source_trace=traces,
        requested_detail_pages=detail_requests,
        metadata=metadata,
        normalization_report=ValidationReport(tuple(issues)),
        identity_version=1,
        deck_id=meeting_raw["deck_id"],
        fragment_projection=_meeting_fragment_projection(topics),
        source_visibility_inputs=source_visibility_inputs,
        visible_source_paths=_identity_visible_fact_paths(raw),
        source_visibility_digest=_source_visibility_digest(source_visibility_inputs),
        strict_trace=strict_trace,
        source_trace_digest=_source_trace_digest(
            traces,
            strict_trace=strict_trace,
        ),
    )
    validate_meeting_identity_v1_model(model)
    return model


def validate_meeting_identity_v1_model(
    model: MeetingModel,
) -> FragmentCandidateProjection:
    identities: dict[str, str] = {}

    def register(value: Any, path: str) -> str:
        seed = validate_user_identity_seed(value, path)
        first_path = identities.get(seed)
        if first_path is not None:
            raise ContractError(
                f"duplicate current meeting identity {seed!r}: {path} conflicts with {first_path}"
            )
        identities[seed] = path
        return seed

    def require_strings(value: Any, path: str, fields: tuple[str, ...]) -> None:
        for field_name in fields:
            if not isinstance(getattr(value, field_name, None), str):
                raise ContractError(f"{path}.{field_name} must be a string")

    if not isinstance(model.meeting, MeetingInfo):
        raise ContractError("meeting must be a MeetingInfo")
    require_strings(
        model.meeting,
        "meeting",
        (
            "title",
            "subtitle",
            "group",
            "edition",
            "date_location",
            "speaker",
            "department",
        ),
    )
    if not isinstance(model.report, MeetingReport):
        raise ContractError("report must be a MeetingReport")
    require_strings(
        model.report,
        "report",
        ("purpose", "audience", "tone", "desired_action", "summary"),
    )
    if not isinstance(model.closing, MeetingClosing):
        raise ContractError("closing must be a MeetingClosing")
    if not isinstance(model.closing.summary, str):
        raise ContractError("closing.summary must be a string")
    if not isinstance(model.closing.next_steps, tuple) or model.closing.next_steps:
        raise ContractError("closing.next_steps must be an empty tuple")
    if (
        not isinstance(model.visible_source_paths, tuple)
        or any(
            not isinstance(path, str) or not path.strip()
            for path in model.visible_source_paths
        )
        or len(model.visible_source_paths) != len(set(model.visible_source_paths))
    ):
        raise ContractError("visible_source_paths must be unique non-empty strings")
    if not isinstance(model.metadata, Mapping):
        raise ContractError("metadata must be an object")
    if model.deck_id != model.metadata.get("deck_id"):
        raise ContractError("model.deck_id must exactly match metadata.deck_id")
    register(model.deck_id, "deck_id")
    if not isinstance(model.topics, tuple) or not model.topics:
        raise ContractError("topics must be a non-empty tuple")
    topic_by_id: dict[str, MeetingTopic] = {}
    for topic_index, topic in enumerate(model.topics):
        topic_path = f"topics[{topic_index}]"
        if not isinstance(topic, MeetingTopic):
            raise ContractError(f"{topic_path} must be a MeetingTopic")
        require_strings(topic, topic_path, ("title", "question", "stance"))
        topic_id = register(topic.id, f"{topic_path}.id")
        topic_by_id[topic_id] = topic
        for field_name in VISIBLE_LIST_FIELDS:
            item_attr = ITEM_ATTRIBUTES[field_name]
            items = getattr(topic, item_attr)
            values = getattr(topic, field_name)
            item_path = f"{topic_path}.{field_name}"
            if not isinstance(items, tuple):
                raise ContractError(f"{item_path} must be a tuple")
            if not isinstance(values, tuple):
                raise ContractError(f"{item_path} text values must be a tuple")
            if field_name == "recommendations" and not items:
                raise ContractError(f"{item_path} must be non-empty")
            texts: list[str] = []
            for item_index, item in enumerate(items):
                current_item_path = f"{item_path}[{item_index}]"
                if not isinstance(item, MeetingListItem):
                    raise ContractError(
                        f"{current_item_path} must be a MeetingListItem"
                    )
                register(item.id, f"{current_item_path}.id")
                _normalized_text_chars(item.text, f"{current_item_path}.text")
                texts.append(item.text)
            if tuple(texts) != values:
                raise ContractError(f"{item_path} text projection drift")

    if not isinstance(model.source_trace, tuple):
        raise ContractError("source_trace must be a tuple")
    traces: dict[str, SourceTrace] = {}
    for trace_index, trace in enumerate(model.source_trace):
        trace_path = f"source_trace[{trace_index}]"
        if not isinstance(trace, SourceTrace):
            raise ContractError(f"{trace_path} must be a SourceTrace")
        try:
            normalized_trace = SourceTrace.from_dict(trace.to_dict())
        except (ContractError, KeyError, TypeError, ValueError, AttributeError) as exc:
            raise ContractError(f"{trace_path} is invalid: {exc}") from exc
        if normalized_trace != trace:
            raise ContractError(f"{trace_path} must exactly match SourceTrace contract")
        trace_id = register(normalized_trace.id, f"{trace_path}.id")
        traces[trace_id] = normalized_trace
    if type(model.strict_trace) is not bool:
        raise ContractError("strict_trace must be a boolean")
    if not isinstance(
        model.source_trace_digest, str
    ) or model.source_trace_digest != _source_trace_digest(
        model.source_trace,
        strict_trace=model.strict_trace,
    ):
        raise ContractError("source_trace_digest projection drift")

    if not isinstance(model.requested_detail_pages, tuple):
        raise ContractError("requested_detail_pages must be a tuple")
    pairs: set[tuple[str, str]] = set()
    for request_index, request in enumerate(model.requested_detail_pages):
        request_path = f"requested_detail_pages[{request_index}]"
        if not isinstance(request, DetailPageRequest):
            raise ContractError(f"{request_path} must be a DetailPageRequest")
        require_strings(
            request, request_path, ("kind", "source_ref", "id", "topic_ref")
        )
        register(request.id, f"{request_path}.id")
        if request.kind not in DETAIL_KINDS:
            raise ContractError(f"{request_path}.type is invalid")
        if request.topic_ref not in topic_by_id:
            raise ContractError(f"{request_path}.topic_ref must resolve to a topic id")
        if (
            type(request.topic_index) is not int
            or request.topic_index != tuple(topic_by_id).index(request.topic_ref) + 1
        ):
            raise ContractError(f"{request_path}.topic_index drift")
        pair = (request.topic_ref, request.kind)
        if pair in pairs:
            raise ContractError(
                f"duplicate detail request for {request.topic_ref}/{request.kind}"
            )
        pairs.add(pair)
        trace = traces.get(request.source_ref)
        if trace is None or not _has_explicit_detail_intent(request.kind, trace):
            raise ContractError(
                f"{request_path}.source_ref lacks verified explicit user intent"
            )
        if not getattr(topic_by_id[request.topic_ref], ITEM_ATTRIBUTES[request.kind]):
            raise ContractError(
                f"{request_path} requires a non-empty {request.kind} list"
            )
    _validate_source_visibility_projection(model)
    if model.strict_trace:
        usable_traces = tuple(
            trace
            for trace in model.source_trace
            if trace.verified and not trace.missing
        )
        uncovered = {
            path
            for path in model.visible_source_paths
            if not any(_trace_covers(trace, path) for trace in usable_traces)
        }
        reported_uncovered = {
            issue.message.rsplit(": ", 1)[-1]
            for issue in model.normalization_report.fatal
            if issue.code == "meeting_source_trace_uncovered"
        }
        drift = uncovered - reported_uncovered
        if drift:
            raise ContractError(
                f"source_trace strict coverage drift at {sorted(drift)[0]}"
            )
    return _meeting_fragment_projection(model.topics)


def normalize_meeting(
    raw: Mapping[str, Any],
    source_context: Mapping[str, Any] | None = None,
    *,
    strict_trace: bool = False,
) -> MeetingModel:
    identity_version = parse_identity_capability(raw, path="$")
    if identity_version == 1:
        _validate_meeting_identity_v1_raw(raw)
        return _normalize_meeting_identity_v1(raw, strict_trace=strict_trace)
    del source_context
    issues: list[Issue] = []
    meeting_raw = _mapping(raw.get("meeting"), "meeting", issues)
    report_raw = _mapping(raw.get("report"), "report", issues)
    closing_raw = _mapping(raw.get("closing"), "closing", issues)
    year, title = _meeting_year_and_title(meeting_raw)
    metadata, classification_report = normalize_classification(
        {
            key: meeting_raw.get(key)
            for key in ("brand_profile", "classification", "confidentiality")
            if meeting_raw.get(key) is not None
        }
    )
    brand = resolve_brand(str(metadata.get("brand_profile") or "") or None)
    metadata["brand_profile"] = brand.id
    metadata["year"] = year
    issues.extend(classification_report.issues)

    group = _text(meeting_raw.get("group"))
    if not title:
        issues.append(
            Issue(
                "meeting_title_defaulted",
                "meeting.title missing; using default",
                "warning",
            )
        )
    if not group:
        issues.append(
            Issue(
                "meeting_group_defaulted",
                "meeting.group missing; using default",
                "warning",
            )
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
