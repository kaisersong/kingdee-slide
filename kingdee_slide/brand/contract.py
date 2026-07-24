from __future__ import annotations

from dataclasses import dataclass
from types import MappingProxyType
from typing import Mapping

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


def resolve_brand(profile_id: str | None) -> BrandContract:
    identifier = str(profile_id or "").strip() or DEFAULT_BRAND.id
    try:
        return BRAND_PROFILES[identifier]
    except KeyError as exc:
        raise ContractError(f"unknown brand profile: {identifier}") from exc


__all__ = [
    "BRAND_PROFILES",
    "DEFAULT_BRAND",
    "GROUP_STANDARD_2024",
    "KINGDEE_BRAND",
    "KINGDEE_STANDARD_V1",
    "BrandContract",
    "resolve_brand",
]
