from __future__ import annotations

import hashlib
import json
import math
import os
import stat
from dataclasses import dataclass
from pathlib import Path
from types import MappingProxyType
from typing import Any, Mapping

from kingdee_slide.canonical_json import canonical_json_bytes
from kingdee_slide.errors import ContractError


@dataclass(frozen=True)
class BrandContract:
    id: str
    font_stack: tuple[str, ...]
    colors: Mapping[str, str]
    type_scale: Mapping[str, int]
    allowed_components: Mapping[str, frozenset[str]]
    cover_identity_fields: frozenset[str]
    gradients: Mapping[str, tuple[tuple[float, str], ...]]
    color_sources: Mapping[str, str]
    type_roles: Mapping[str, int]
    geometry: Mapping[str, int]
    role_surfaces: Mapping[str, str]
    assets: Mapping[str, str]
    classification_labels: Mapping[str, str]
    legal_notice: Mapping[str, str]


@dataclass(frozen=True)
class EditorPolicyInput:
    version: int
    brand_profile: str
    brand_contract: Mapping[str, object]
    normative_page_rules: Mapping[str, object]
    media_rules: Mapping[str, object]
    brand_asset_manifest: Mapping[str, object]

    def __post_init__(self) -> None:
        if type(self.version) is not int or self.version != 1:
            raise ContractError("editor policy input version must equal 1")
        if (
            type(self.brand_profile) is not str
            or self.brand_profile not in BRAND_PROFILES
        ):
            raise ContractError(
                "editor policy input brand_profile must equal a registered profile"
            )
        expected_sources = {
            "brand_contract": (
                f"kingdee-brand-contract-v1:{self.brand_profile}"
            ),
            "normative_page_rules": "kingdee-normative-page-rules-v1",
            "media_rules": "kingdee-media-rules-v1",
            "brand_asset_manifest": (
                f"kingdee-brand-assets-v1:{self.brand_profile}"
            ),
        }
        expected_values = {
            "brand_contract": _brand_value(BRAND_PROFILES[self.brand_profile]),
            "normative_page_rules": _PAGE_RULES,
            "media_rules": _media_value(),
            "brand_asset_manifest": _asset_value(self.brand_profile),
        }
        for field_name, source_id in expected_sources.items():
            object.__setattr__(
                self,
                field_name,
                _validated_owner(
                    getattr(self, field_name),
                    field_name=field_name,
                    expected_source_id=source_id,
                    expected_value=expected_values[field_name],
                ),
            )

    def to_dict(self) -> dict[str, object]:
        return {
            "version": self.version,
            "brand_profile": self.brand_profile,
            "brand_contract": _thaw(self.brand_contract),
            "normative_page_rules": _thaw(self.normative_page_rules),
            "media_rules": _thaw(self.media_rules),
            "brand_asset_manifest": _thaw(self.brand_asset_manifest),
        }


_FONT_STACK = (
    "Microsoft YaHei",
    "微软雅黑",
    "PingFang SC",
    "Noto Sans CJK SC",
    "Arial",
    "sans-serif",
)
_CONTENT_COMPONENTS_V1 = frozenset(
    {
        "statement",
        "bullet-list",
        "info-cards",
        "metrics",
        "bar-chart",
        "donut-chart",
        "comparison",
        "process",
        "timeline",
        "matrix",
        "quote",
        "image",
        "video",
        "simple-table",
    }
)
_CONTENT_COMPONENTS_GROUP = _CONTENT_COMPONENTS_V1 | frozenset(
    {"icon-grid", "icon-feature-list"}
)
_CLASSIFICATION_LABELS = MappingProxyType(
    {
        "01-top-secret": "① 绝密信息 严禁泄露",
        "02-confidential": "② 机密信息 严禁泄露",
        "03-secret": "③ 秘密信息 严禁泄露",
        "04-internal": "④ 内部公开 请勿外传",
        "public": "",
    }
)
_LEGAL_NOTICE = MappingProxyType(
    {
        "version": "group-template-2024.1",
        "copyright": "© 1993-2026 金蝶国际软件集团有限公司",
        "confidential_claim": (
            "Claim of Confidential：本文件及其所含信息仅供获授权人员内部使用，"
            "未经金蝶国际软件集团有限公司书面许可，不得复制、披露或向外传播。"
        ),
        "public_notice": (
            "本演示文稿所涉及的金蝶名称、标识及相关商标归其合法权利人所有。"
            "未经许可，不得以任何方式复制或使用。"
        ),
    }
)
_TYPE_ROLES_V1 = MappingProxyType(
    {
        "cover-title": 48,
        "page-title": 30,
        "subtitle": 20,
        "body": 18,
        "heading": 18,
        "label": 18,
        "caption": 16,
        "legal": 13,
        "footer": 12,
    }
)
_TYPE_ROLES_GROUP = MappingProxyType(
    {
        "cover-title": 64,
        "page-title": 32,
        "subtitle": 21,
        "body": 24,
        "heading": 24,
        "label": 18,
        "caption": 16,
        "legal": 13,
        "footer": 12,
    }
)


def _allowed(content_components: frozenset[str]) -> Mapping[str, frozenset[str]]:
    return MappingProxyType(
        {
            "cover": frozenset(),
            "agenda": frozenset(),
            "section": frozenset(),
            "content": content_components,
            "closing": frozenset(),
            "legal": frozenset(),
        }
    )


_V1_COLORS = {
    "blue": "#2A71EC",
    "cyan": "#46CCFE",
    "gold": "#FFC000",
    "navy": "#123B7A",
    "text": "#10223F",
    "muted": "#5B6B82",
    "card": "#F4F8FF",
    "canvas": "#E8EEF7",
    "border": "#DCE7F7",
    "white": "#FFFFFF",
}
_GROUP_COLORS = {
    "blue": "#1771EB",
    "compat_blue": "#2A71EC",
    "blue_mid": "#2372EF",
    "blue_bright": "#238EF7",
    "sky": "#22AAFE",
    "cyan": "#00CBFF",
    "teal": "#00C7C7",
    "purple": "#AF6EFF",
    "gold": "#FFC000",
    "navy": "#123B7A",
    "text": "#10223F",
    "muted": "#5B6B82",
    "card": "#F4F8FF",
    "canvas": "#E8EEF7",
    "border": "#DCE7F7",
    "white": "#FFFFFF",
}


KINGDEE_STANDARD_V1 = BrandContract(
    id="kingdee-standard-v1",
    font_stack=_FONT_STACK,
    colors=MappingProxyType(_V1_COLORS),
    type_scale=MappingProxyType(
        {
            "cover_min": 48,
            "title_min": 30,
            "subtitle_min": 20,
            "body_min": 18,
            "label_min": 18,
            "aux_min": 16,
            "footer_min": 12,
        }
    ),
    allowed_components=_allowed(_CONTENT_COMPONENTS_V1),
    cover_identity_fields=frozenset(
        {
            "title",
            "subtitle",
            "speaker",
            "department",
            "meeting_group",
            "edition",
            "date_location",
            "classification",
            "confidentiality",
        }
    ),
    gradients=MappingProxyType({}),
    color_sources=MappingProxyType(
        {token: "kingdee-standard-v1 compatibility contract" for token in _V1_COLORS}
    ),
    type_roles=_TYPE_ROLES_V1,
    geometry=MappingProxyType(
        {
            "title_left": 68,
            "title_top": 54,
            "content_left": 68,
            "content_right": 68,
            "content_top": 178,
            "content_bottom": 62,
            "footer_bottom": 24,
            "logo_top": 42,
            "logo_right": 58,
        }
    ),
    role_surfaces=MappingProxyType(
        {
            "cover": "dark",
            "agenda": "light",
            "section": "dark",
            "content": "light",
            "closing": "dark",
            "legal": "dark",
        }
    ),
    assets=MappingProxyType(
        {
            "cover": "homepage",
            "agenda": "kingdee-catalogue",
            "section": "kingdee-chapter",
            "closing": "kingdee-endpage",
            "thanks": "kingdee-thanks",
            "logo-light": "kingdee-blue",
            "logo-dark": "kingdee-white",
            "motion": "kingdee-dynamic-white",
        }
    ),
    classification_labels=_CLASSIFICATION_LABELS,
    legal_notice=_LEGAL_NOTICE,
)


GROUP_STANDARD_2024 = BrandContract(
    id="group-standard-2024",
    font_stack=_FONT_STACK,
    colors=MappingProxyType(_GROUP_COLORS),
    type_scale=MappingProxyType(
        {
            "cover_min": 64,
            "title_min": 32,
            "subtitle_min": 21,
            "body_min": 24,
            "label_min": 18,
            "aux_min": 16,
            "footer_min": 12,
        }
    ),
    allowed_components=_allowed(_CONTENT_COMPONENTS_GROUP),
    cover_identity_fields=KINGDEE_STANDARD_V1.cover_identity_fields,
    gradients=MappingProxyType(
        {
            "brand-blue": ((0.0, "#1771EB"), (0.56, "#238EF7"), (1.0, "#22AAFE")),
            "brand-cyan": ((0.0, "#1771EB"), (1.0, "#00CBFF")),
        }
    ),
    color_sources=MappingProxyType(
        {
            "blue": "slideLayout30 background and repeated OOXML solidFill",
            "compat_blue": "existing Kingdee HTML compatibility theme",
            "blue_mid": "source template OOXML solidFill #2372EF",
            "blue_bright": "source template OOXML solidFill #238EF7",
            "sky": "source template OOXML solidFill #22AAFE",
            "cyan": "source template OOXML solidFill #00CBFF",
            "teal": "source template OOXML solidFill #00C7C7",
            "purple": "source template OOXML solidFill #AF6EFF",
            "gold": "source template OOXML solidFill #FFC000",
            "navy": "source template dark text treatment",
            "text": "source template dark body text treatment",
            "muted": "source template secondary text treatment",
            "card": "source template pale blue card treatment",
            "canvas": "source template pale blue-gray canvas treatment",
            "border": "source template pale blue border treatment",
            "white": "source template white surface and reverse text",
        }
    ),
    type_roles=_TYPE_ROLES_GROUP,
    geometry=MappingProxyType(
        {
            "title_left": 42,
            "title_top": 22,
            "content_left": 42,
            "content_right": 42,
            "content_top": 144,
            "content_bottom": 62,
            "footer_bottom": 14,
            "logo_top": 22,
            "logo_right": 42,
        }
    ),
    role_surfaces=KINGDEE_STANDARD_V1.role_surfaces,
    assets=MappingProxyType(
        {
            "cover": "group-cover",
            "agenda": "group-agenda",
            "section": "group-section",
            "closing": "group-closing",
            "thanks": "group-thanks",
            "logo-light": "kingdee-blue",
            "logo-dark": "kingdee-white",
            "motion": "kingdee-dynamic-white",
        }
    ),
    classification_labels=_CLASSIFICATION_LABELS,
    legal_notice=_LEGAL_NOTICE,
)


KINGDEE_BRAND = KINGDEE_STANDARD_V1
DEFAULT_BRAND = GROUP_STANDARD_2024
BRAND_PROFILES: Mapping[str, BrandContract] = MappingProxyType(
    {
        KINGDEE_STANDARD_V1.id: KINGDEE_STANDARD_V1,
        GROUP_STANDARD_2024.id: GROUP_STANDARD_2024,
    }
)


_PAGE_RULES = {
    "version": 1,
    "roles": ["cover", "agenda", "section", "content", "closing", "legal"],
    "coverFields": {
        "title": "constrained",
        "subtitle": "constrained",
        "speaker": "constrained",
        "department": "constrained",
        "meeting_group": "constrained",
        "edition": "constrained",
        "date_location": "constrained",
        "classification": "locked",
    },
    "scenarioCoverFields": {
        "standard": {"year": "absent"},
        "meeting-report": {"year": "constrained"},
    },
    "closingRules": {
        "standard": {
            "mode": "template-only",
            "title": "谢谢",
            "subtitle": "",
            "notes": "",
            "sourceRefs": [],
            "background": "locked",
            "wordmark": "locked",
            "footer": "locked",
            "legal": "locked",
        },
        "meeting-report": {
            "mode": "constrained-copy",
            "title": "constrained",
            "subtitle": "constrained",
            "notes": "locked",
            "sourceRefs": "locked",
            "background": "locked",
            "wordmark": "locked",
            "footer": "locked",
            "legal": "locked",
        },
    },
    "classificationRules": {
        "canonicalField": "classification",
        "legacyAlias": "confidentiality",
        "allowedValues": [
            "01-top-secret",
            "02-confidential",
            "03-secret",
            "04-internal",
            "public",
        ],
        "dualFieldInputs": {
            "identity-v1": "reject",
            "identity-absent-equal": "normalize-canonical",
            "identity-absent-conflict": "reject",
            "structured-dom": "integrity-error",
            "legacy-migration-equal": "normalize-canonical",
            "legacy-migration-conflict": "reject",
        },
    },
    "lockedSurfaces": {
        "cover": ["background", "logo", "footer", "legal", "classification"],
        "agenda": ["background", "logo", "footer", "legal"],
        "section": ["background", "logo", "footer", "legal"],
        "content": ["background", "logo", "footer", "legal"],
        "closing": ["background", "logo", "wordmark", "footer", "legal"],
        "legal": ["background", "logo", "footer", "legal"],
    },
}
_MANIFEST_PATHS = {
    "base": Path("assets/brand/manifest.json"),
    "group": Path("assets/brand/group-standard-2024/manifest.json"),
    "icons": Path("assets/brand/group-standard-2024/icon-manifest.json"),
}


def _utf16_key(value: str) -> bytes:
    return value.encode("utf-16-be")


def _freeze(value: Any) -> Any:
    if isinstance(value, Mapping):
        return MappingProxyType({str(key): _freeze(item) for key, item in value.items()})
    if isinstance(value, (list, tuple)):
        return tuple(_freeze(item) for item in value)
    if value is None or type(value) in {bool, int, float, str}:
        if isinstance(value, float) and not math.isfinite(value):
            raise ContractError("editor policy input number must be finite")
        return value
    raise ContractError(
        f"unsupported editor policy input container: {type(value).__name__}"
    )


def _thaw(value: Any) -> Any:
    if isinstance(value, Mapping):
        return {str(key): _thaw(item) for key, item in value.items()}
    if isinstance(value, tuple):
        return [_thaw(item) for item in value]
    return value


def _exact_json_equal(actual: Any, expected: Any) -> bool:
    if type(actual) is not type(expected):
        return False
    if isinstance(expected, dict):
        return (
            actual.keys() == expected.keys()
            and all(
                _exact_json_equal(actual[key], expected[key])
                for key in expected
            )
        )
    if isinstance(expected, list):
        return len(actual) == len(expected) and all(
            _exact_json_equal(actual_item, expected_item)
            for actual_item, expected_item in zip(actual, expected)
        )
    return actual == expected


def _digest(value: Mapping[str, Any]) -> str:
    return "sha256:" + hashlib.sha256(canonical_json_bytes(value)).hexdigest()


def _owner(source_id: str, value: Mapping[str, Any]) -> Mapping[str, object]:
    return _freeze(
        {
            "source": {"id": source_id, "digest": _digest(value)},
            "value": value,
        }
    )


def _validated_owner(
    owner: object,
    *,
    field_name: str,
    expected_source_id: str,
    expected_value: Mapping[str, Any],
) -> Mapping[str, object]:
    if not isinstance(owner, Mapping) or set(owner) != {"source", "value"}:
        raise ContractError(
            f"{field_name} owner must contain exact source and value fields"
        )
    source = owner["source"]
    value = owner["value"]
    if not isinstance(source, Mapping) or set(source) != {"id", "digest"}:
        raise ContractError(
            f"{field_name} source must contain exact id and digest fields"
        )
    if source["id"] != expected_source_id:
        raise ContractError(f"{field_name} source id is not authoritative")
    if not isinstance(value, Mapping):
        raise ContractError(f"{field_name} owner value must be an object")
    if not _exact_json_equal(_thaw(value), _thaw(expected_value)):
        raise ContractError(f"{field_name} owner value is not authoritative")
    if source["digest"] != _digest(_thaw(value)):
        raise ContractError(f"{field_name} source digest does not match owner value")
    return _freeze(owner)


def _require_string_tuple(value: object, path: str) -> None:
    if type(value) is not tuple or any(type(item) is not str for item in value):
        raise ContractError(f"brand contract {path} must be a string tuple")


def _require_string_frozenset(value: object, path: str) -> None:
    if type(value) is not frozenset or any(
        type(item) is not str for item in value
    ):
        raise ContractError(f"brand contract {path} must be a string frozenset")


def _require_mapping_values(
    value: object,
    path: str,
    *,
    value_type: type,
) -> None:
    if not isinstance(value, Mapping) or any(
        type(key) is not str or type(item) is not value_type
        for key, item in value.items()
    ):
        raise ContractError(
            f"brand contract {path} must map strings to exact "
            f"{value_type.__name__} values"
        )


def _validate_brand_types(brand: BrandContract) -> None:
    if type(brand.id) is not str or not brand.id:
        raise ContractError("brand contract id must be non-empty text")
    _require_string_tuple(brand.font_stack, "font_stack")
    _require_mapping_values(brand.colors, "colors", value_type=str)
    _require_mapping_values(brand.type_scale, "type_scale", value_type=int)
    if not isinstance(brand.allowed_components, Mapping) or any(
        type(role) is not str
        for role in brand.allowed_components
    ):
        raise ContractError(
            "brand contract allowed_components must be a string-keyed mapping"
        )
    for role, values in brand.allowed_components.items():
        _require_string_frozenset(values, f"allowed_components.{role}")
    _require_string_frozenset(
        brand.cover_identity_fields,
        "cover_identity_fields",
    )
    if not isinstance(brand.gradients, Mapping) or any(
        type(name) is not str or type(stops) is not tuple
        for name, stops in brand.gradients.items()
    ):
        raise ContractError(
            "brand contract gradients must map strings to exact tuples"
        )
    for name, stops in brand.gradients.items():
        for stop in stops:
            if (
                type(stop) is not tuple
                or len(stop) != 2
                or type(stop[0]) not in {int, float}
                or not math.isfinite(stop[0])
                or type(stop[1]) is not str
            ):
                raise ContractError(
                    f"brand contract gradients.{name} has an invalid stop"
                )
    for field_name in (
        "color_sources",
        "role_surfaces",
        "assets",
        "classification_labels",
        "legal_notice",
    ):
        _require_mapping_values(
            getattr(brand, field_name),
            field_name,
            value_type=str,
        )
    for field_name in ("type_roles", "geometry"):
        _require_mapping_values(
            getattr(brand, field_name),
            field_name,
            value_type=int,
        )


def _brand_value(brand: BrandContract) -> dict[str, Any]:
    fields = set(BrandContract.__dataclass_fields__)
    expected = {
        "id",
        "font_stack",
        "colors",
        "type_scale",
        "allowed_components",
        "cover_identity_fields",
        "gradients",
        "color_sources",
        "type_roles",
        "geometry",
        "role_surfaces",
        "assets",
        "classification_labels",
        "legal_notice",
    }
    if fields != expected:
        raise ContractError("BrandContract fields drifted from editor policy wire")
    _validate_brand_types(brand)
    return {
        "id": brand.id,
        "fontStack": list(brand.font_stack),
        "colors": dict(brand.colors),
        "typeScale": dict(brand.type_scale),
        "allowedComponents": {
            role: sorted(values, key=_utf16_key)
            for role, values in brand.allowed_components.items()
        },
        "coverIdentityFields": sorted(
            brand.cover_identity_fields,
            key=_utf16_key,
        ),
        "gradients": {
            name: [[position, color] for position, color in stops]
            for name, stops in brand.gradients.items()
        },
        "colorSources": dict(brand.color_sources),
        "typeRoles": dict(brand.type_roles),
        "geometry": dict(brand.geometry),
        "roleSurfaces": dict(brand.role_surfaces),
        "assets": dict(brand.assets),
        "classificationLabels": dict(brand.classification_labels),
        "legalNotice": dict(brand.legal_notice),
    }


def _media_value() -> dict[str, Any]:
    from kingdee_slide import media

    value = {
        "version": 1,
        "schemaVersion": media.MEDIA_SCHEMA_VERSION,
        "sizeLimits": {
            "inlineImageMaxBytes": media.INLINE_IMAGE_MAX_BYTES,
            "inlineCaptionMaxBytes": media.INLINE_CAPTION_MAX_BYTES,
            "maxDecodedImageDataBytes": media.MAX_DECODED_IMAGE_DATA_BYTES,
        },
        "imageTypes": {
            extension: {"mime": values[0], "format": values[1]}
            for extension, values in media.IMAGE_TYPES.items()
        },
        "mimeExtensions": dict(media.MIME_EXTENSIONS),
        "videoTypes": dict(media.VIDEO_TYPES),
        "roleDirectories": dict(media.ROLE_DIRECTORIES),
    }
    return value


def _reject_symlink_segments(path: Path) -> None:
    current = Path(path.anchor)
    for part in path.parts[1:]:
        current /= part
        try:
            mode = current.lstat().st_mode
        except OSError as exc:
            raise ContractError(f"editor policy resource is unavailable: {current}") from exc
        if stat.S_ISLNK(mode):
            raise ContractError(f"editor policy resource symlink is forbidden: {current}")


def _distribution_root() -> Path:
    anchor = Path(os.path.abspath(__file__))
    if not anchor.is_absolute():
        raise ContractError("brand contract module anchor must be absolute")
    _reject_symlink_segments(anchor)
    if not anchor.is_file():
        raise ContractError("brand contract module anchor must be a regular file")
    root = anchor.parents[2]
    resolved_root = root.resolve(strict=True)
    return resolved_root


def _manifest_path(relative: Path) -> Path:
    root = _distribution_root()
    lexical_root = Path(os.path.abspath(__file__)).parents[2]
    candidate = lexical_root / relative
    _reject_symlink_segments(candidate)
    if not candidate.is_file():
        raise ContractError(f"editor policy manifest must be a regular file: {relative}")
    resolved = candidate.resolve(strict=True)
    try:
        resolved.relative_to(root)
    except ValueError as exc:
        raise ContractError("editor policy manifest escapes distribution root") from exc
    return resolved


def _closed_json_object(path: Path) -> dict[str, Any]:
    payload = path.read_bytes()
    if payload.startswith(b"\xef\xbb\xbf"):
        raise ContractError("editor policy manifest UTF-8 BOM is forbidden")
    try:
        text = payload.decode("utf-8", errors="strict")

        def pairs(values: list[tuple[str, Any]]) -> dict[str, Any]:
            result: dict[str, Any] = {}
            for key, value in values:
                if key in result:
                    raise ContractError(
                        f"editor policy manifest duplicate JSON key: {key}"
                    )
                result[key] = value
            return result

        parsed = json.loads(
            text,
            object_pairs_hook=pairs,
            parse_constant=lambda value: (_ for _ in ()).throw(
                ContractError(f"editor policy manifest non-finite number: {value}")
            ),
        )
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ContractError("editor policy manifest is not strict JSON") from exc
    if not isinstance(parsed, dict):
        raise ContractError("editor policy manifest root must be an object")
    canonical_json_bytes(parsed)
    return parsed


def _asset_value(profile_id: str) -> dict[str, Any]:
    base = _closed_json_object(_manifest_path(_MANIFEST_PATHS["base"]))
    if profile_id == KINGDEE_STANDARD_V1.id:
        return {"base": base, "group": None, "icons": None}
    return {
        "base": base,
        "group": _closed_json_object(_manifest_path(_MANIFEST_PATHS["group"])),
        "icons": _closed_json_object(_manifest_path(_MANIFEST_PATHS["icons"])),
    }


def resolve_brand(profile_id: str | None) -> BrandContract:
    identifier = str(profile_id or "").strip() or DEFAULT_BRAND.id
    try:
        return BRAND_PROFILES[identifier]
    except KeyError as exc:
        raise ContractError(f"unknown brand profile: {identifier}") from exc


def build_editor_policy_input(profile_id: str) -> EditorPolicyInput:
    if type(profile_id) is not str or profile_id not in BRAND_PROFILES:
        raise ContractError("profile_id must equal a registered brand profile")
    brand = BRAND_PROFILES[profile_id]
    brand_value = _brand_value(brand)
    media_value = _media_value()
    asset_value = _asset_value(brand.id)
    return EditorPolicyInput(
        version=1,
        brand_profile=brand.id,
        brand_contract=_owner(
            f"kingdee-brand-contract-v1:{brand.id}",
            brand_value,
        ),
        normative_page_rules=_owner(
            "kingdee-normative-page-rules-v1",
            _PAGE_RULES,
        ),
        media_rules=_owner("kingdee-media-rules-v1", media_value),
        brand_asset_manifest=_owner(
            f"kingdee-brand-assets-v1:{brand.id}",
            asset_value,
        ),
    )


def canonical_editor_policy_input_bytes(profile_id: str) -> bytes:
    return canonical_json_bytes(build_editor_policy_input(profile_id).to_dict())


def brand_contract_digest(profile_id: str) -> str:
    return "sha256:" + hashlib.sha256(
        canonical_editor_policy_input_bytes(profile_id)
    ).hexdigest()


__all__ = [
    "BRAND_PROFILES",
    "DEFAULT_BRAND",
    "EditorPolicyInput",
    "GROUP_STANDARD_2024",
    "KINGDEE_BRAND",
    "KINGDEE_STANDARD_V1",
    "BrandContract",
    "brand_contract_digest",
    "build_editor_policy_input",
    "canonical_editor_policy_input_bytes",
    "resolve_brand",
]
