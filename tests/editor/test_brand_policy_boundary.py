from __future__ import annotations

import copy
import hashlib
import inspect
import json
import typing
from collections.abc import Mapping
from dataclasses import replace
from pathlib import Path
from types import MappingProxyType

import pytest
import yaml

from kingdee_slide.brand import contract as contract_module
from kingdee_slide.canonical_json import canonical_json_bytes
from kingdee_slide.errors import ContractError
from kingdee_slide.scenarios.meeting_report import build_deck as build_meeting
from kingdee_slide.scenarios.standard import build_deck as build_standard


ROOT = Path(__file__).resolve().parents[2]
PROFILES = ("kingdee-standard-v1", "group-standard-2024")
CANONICAL_INPUT_SHA256 = {
    "kingdee-standard-v1": "165cb92af07a5cb6707e26421f6c3181f57561edbb96549467bb146e62d79fb3",
    "group-standard-2024": "c5a8a6d9af91a9edebfcfd156ac99cc727fa74e4f0fd4a0fa57ea1fa334469df",
}
OWNER_DIGESTS = {
    "kingdee-standard-v1": {
        "brand_contract": "sha256:6104fb02a172ebf26956e2fd3eb161bc194132fb3b6a3e974d655581f76d7d3a",
        "normative_page_rules": "sha256:84fc9629352c98efb43f60adefced59456f4cd2d9f20f48480bc0fe3294d1903",
        "media_rules": "sha256:ac4453390fb15593f6acb7ac3212b1d68be2183f799c299441d124bd62d9d473",
        "brand_asset_manifest": "sha256:d943a3d3f9238c684f12d3186e70fd50bf1d570319faa4d275bf178a35a811c9",
    },
    "group-standard-2024": {
        "brand_contract": "sha256:ba23175ab16a58b5d3d8b0389da0fcc2f702c16cdfdb928a1332ffe8285397aa",
        "normative_page_rules": "sha256:84fc9629352c98efb43f60adefced59456f4cd2d9f20f48480bc0fe3294d1903",
        "media_rules": "sha256:ac4453390fb15593f6acb7ac3212b1d68be2183f799c299441d124bd62d9d473",
        "brand_asset_manifest": "sha256:53e224de6182994bd8f15de53bb1fbc3b8a12d6132f9f4a5b0d74fc30a91088d",
    },
}
IDENTITY_PROJECTION_SHA256 = {
    "standard-v1": "587fb676b146c958b2c42923d1c1708b5c7abbbf55d34c22faf6b11971a39558",
    "meeting-v1": "c82bbcefa14a2356ef68569bd799f47be2031d68b2392d523c194d4ec26bf782",
    "standard-legacy": "b4abb5d9084d33285913ef5fb7a2c649d366fc6bef467d2dc4d7c3bfba5b7ed9",
}


def _api():
    return (
        contract_module.EditorPolicyInput,
        contract_module.build_editor_policy_input,
        contract_module.canonical_editor_policy_input_bytes,
        contract_module.brand_contract_digest,
    )


def _identity_projection(deck) -> dict[str, object]:
    collection_members: list[dict[str, object]] = []
    for slide in deck.slides:
        for component in slide.components:
            if not isinstance(component.data, Mapping):
                continue
            for value in component.data.values():
                if (
                    isinstance(value, (list, tuple))
                    and value
                    and all(
                        isinstance(item, Mapping)
                        and isinstance(item.get("id"), str)
                        for item in value
                    )
                ):
                    collection_members.append(
                        {
                            "componentId": component.id,
                            "itemIds": [item["id"] for item in value],
                        }
                    )
    return {
        "identityVersion": deck.identity_version,
        "deckId": deck.deck_id,
        "slides": [
            {"id": slide.id, "semanticKey": slide.semantic_key}
            for slide in deck.slides
        ],
        "components": [
            {"slideId": slide.id, "componentId": component.id}
            for slide in deck.slides
            for component in slide.components
        ],
        "collectionMembers": collection_members,
        "sourceCorpus": [
            {"id": trace.id, "fieldPath": trace.field_path}
            for trace in deck.source_trace
        ],
        "fragmentPartitions": (
            deck.fragment_partitions.to_ir_dict()
            if deck.fragment_partitions is not None
            else None
        ),
    }


def _projection_digest(deck) -> str:
    return hashlib.sha256(
        canonical_json_bytes(_identity_projection(deck))
    ).hexdigest()


def _legacy_standard_input() -> dict[str, object]:
    return {
        "metadata": {
            "title": "增长来自三大战役",
            "subtitle": "2026 中期述职",
            "department": "AI 原生业务与赋能部",
            "speaker": "示例汇报人",
            "date_location": "2026.07 · 深圳",
            "confidentiality": "内部资料",
        },
        "sections": [
            {
                "title": "上半年结果",
                "slides": [
                    {
                        "title": "订阅收款达标，AI 套件保持增长",
                        "components": [
                            {
                                "kind": "metrics",
                                "data": {
                                    "items": [
                                        {"label": "达成率", "value": "100%"},
                                        {"label": "示例增速", "value": "35%"},
                                    ]
                                },
                            }
                        ],
                    }
                ],
            },
            {
                "title": "下半年重点",
                "slides": [
                    {
                        "title": "聚焦客户价值与规模复制",
                        "components": [
                            {
                                "kind": "statement",
                                "data": {"text": "聚焦三项任务"},
                            }
                        ],
                    }
                ],
            },
        ],
        "legal": False,
    }


@pytest.mark.parametrize("profile", PROFILES)
def test_editor_policy_input_has_literal_canonical_authority_golden(profile: str):
    _, build, canonical_bytes, digest = _api()

    value = build(profile)
    wire = value.to_dict()
    payload = canonical_bytes(profile)

    assert set(wire) == {
        "version",
        "brand_profile",
        "brand_contract",
        "normative_page_rules",
        "media_rules",
        "brand_asset_manifest",
    }
    assert wire["version"] == 1
    assert wire["brand_profile"] == profile
    assert payload == canonical_json_bytes(wire)
    assert hashlib.sha256(payload).hexdigest() == CANONICAL_INPUT_SHA256[profile]
    assert digest(profile) == "sha256:" + CANONICAL_INPUT_SHA256[profile]
    for owner, expected in OWNER_DIGESTS[profile].items():
        assert wire[owner]["source"]["digest"] == expected


def test_direct_editor_policy_input_construction_recursively_freezes_owners():
    EditorPolicyInput, build, _, _ = _api()
    wire = build("kingdee-standard-v1").to_dict()
    value = EditorPolicyInput(
        version=wire["version"],
        brand_profile=wire["brand_profile"],
        brand_contract=wire["brand_contract"],
        normative_page_rules=wire["normative_page_rules"],
        media_rules=wire["media_rules"],
        brand_asset_manifest=wire["brand_asset_manifest"],
    )
    before = value.to_dict()

    wire["brand_contract"]["value"]["fontStack"].append("FORGED")
    with pytest.raises((AttributeError, TypeError)):
        value.brand_contract["value"]["fontStack"].append("FORGED")

    assert value.to_dict() == before


def test_direct_editor_policy_input_construction_rejects_forged_owner_source():
    EditorPolicyInput, build, _, _ = _api()
    wire = build("kingdee-standard-v1").to_dict()
    wire["brand_contract"]["source"]["id"] = "forged-owner"

    with pytest.raises(ContractError, match="brand_contract.*source|source.*brand_contract"):
        EditorPolicyInput(
            version=wire["version"],
            brand_profile=wire["brand_profile"],
            brand_contract=wire["brand_contract"],
            normative_page_rules=wire["normative_page_rules"],
            media_rules=wire["media_rules"],
            brand_asset_manifest=wire["brand_asset_manifest"],
        )


@pytest.mark.parametrize("profile", PROFILES)
@pytest.mark.parametrize(
    "owner",
    [
        "brand_contract",
        "normative_page_rules",
        "media_rules",
        "brand_asset_manifest",
    ],
)
def test_direct_editor_policy_input_rejects_self_signed_forged_owner_value(
    profile: str,
    owner: str,
):
    EditorPolicyInput, build, _, _ = _api()
    wire = build(profile).to_dict()
    forged = {"forged": owner}
    wire[owner]["value"] = forged
    wire[owner]["source"]["digest"] = (
        "sha256:" + hashlib.sha256(canonical_json_bytes(forged)).hexdigest()
    )

    with pytest.raises(ContractError, match=owner):
        EditorPolicyInput(**wire)


@pytest.mark.parametrize("profile", PROFILES)
@pytest.mark.parametrize(
    ("owner", "path", "replacement_kind"),
    [
        ("brand_contract", ("typeScale", "cover_min"), "float"),
        ("normative_page_rules", ("version",), "bool"),
        ("media_rules", ("version",), "bool"),
        ("brand_asset_manifest", ("base", "version"), "bool"),
    ],
)
def test_direct_editor_policy_input_rejects_python_equal_scalar_type_forgery(
    profile: str,
    owner: str,
    path: tuple[str, ...],
    replacement_kind: str,
):
    EditorPolicyInput, build, _, _ = _api()
    wire = build(profile).to_dict()
    value = wire[owner]["value"]
    target = value
    for segment in path[:-1]:
        target = target[segment]
    original = target[path[-1]]
    replacement = float(original) if replacement_kind == "float" else bool(original)
    assert target[path[-1]] == replacement
    assert type(target[path[-1]]) is not type(replacement)
    target[path[-1]] = replacement
    wire[owner]["source"]["digest"] = (
        "sha256:" + hashlib.sha256(canonical_json_bytes(value)).hexdigest()
    )

    with pytest.raises(ContractError, match=owner):
        EditorPolicyInput(**wire)


def test_public_classification_type_hints_are_runtime_resolvable():
    from kingdee_slide.brand.classification import normalize_classification
    from kingdee_slide.validation.issues import ValidationReport

    return_type = typing.get_type_hints(normalize_classification)["return"]

    assert ValidationReport in typing.get_args(return_type)


def test_validation_lazy_public_exports_remain_runtime_discoverable():
    import kingdee_slide.validation as validation

    expected = {
        "ValidatedDeck",
        "validate_deck",
        "validate_deck_or_raise",
    }

    assert expected <= set(dir(validation))
    assert expected <= dict(inspect.getmembers(validation)).keys()
    for name in expected:
        assert getattr(validation, name) is not None
        assert name in vars(validation)
    assert expected <= set(dir(validation))
    assert expected <= dict(inspect.getmembers(validation)).keys()


@pytest.mark.parametrize("profile", PROFILES)
def test_editor_policy_owner_sources_and_closed_values_are_exact(profile: str):
    _, build, _, _ = _api()
    wire = build(profile).to_dict()

    assert wire["brand_contract"]["source"]["id"] == (
        f"kingdee-brand-contract-v1:{profile}"
    )
    assert wire["normative_page_rules"]["source"]["id"] == (
        "kingdee-normative-page-rules-v1"
    )
    assert wire["media_rules"]["source"]["id"] == "kingdee-media-rules-v1"
    assert wire["brand_asset_manifest"]["source"]["id"] == (
        f"kingdee-brand-assets-v1:{profile}"
    )

    brand = wire["brand_contract"]["value"]
    assert set(brand) == {
        "id",
        "fontStack",
        "colors",
        "typeScale",
        "allowedComponents",
        "coverIdentityFields",
        "gradients",
        "colorSources",
        "typeRoles",
        "geometry",
        "roleSurfaces",
        "assets",
        "classificationLabels",
        "legalNotice",
    }
    page = wire["normative_page_rules"]["value"]
    assert page["scenarioCoverFields"] == {
        "standard": {"year": "absent"},
        "meeting-report": {"year": "constrained"},
    }
    assert "year" not in page["coverFields"]
    assert page["closingRules"]["standard"] == {
        "mode": "template-only",
        "title": "谢谢",
        "subtitle": "",
        "notes": "",
        "sourceRefs": [],
        "background": "locked",
        "wordmark": "locked",
        "footer": "locked",
        "legal": "locked",
    }
    media = wire["media_rules"]["value"]
    assert media["sizeLimits"] == {
        "inlineImageMaxBytes": 524288,
        "inlineCaptionMaxBytes": 1048576,
        "maxDecodedImageDataBytes": 67108864,
    }
    assert media["imageTypes"][".jpeg"] == {
        "mime": "image/jpeg",
        "format": "JPEG",
    }
    assert media["roleDirectories"] == {
        "image": "images",
        "poster": "posters",
        "video": "videos",
    }

    assets = wire["brand_asset_manifest"]["value"]
    assert set(assets) == {"base", "group", "icons"}
    assert assets["base"] == json.loads(
        (ROOT / "assets/brand/manifest.json").read_text(encoding="utf-8")
    )
    if profile == "kingdee-standard-v1":
        assert assets["group"] is None
        assert assets["icons"] is None
    else:
        assert assets["group"] == json.loads(
            (
                ROOT / "assets/brand/group-standard-2024/manifest.json"
            ).read_text(encoding="utf-8")
        )
        assert assets["icons"] == json.loads(
            (
                ROOT
                / "assets/brand/group-standard-2024/icon-manifest.json"
            ).read_text(encoding="utf-8")
        )


def test_editor_policy_input_is_recursively_immutable_and_to_dict_is_fresh():
    _, build, canonical_bytes, digest = _api()
    value = build("group-standard-2024")
    before_bytes = canonical_bytes("group-standard-2024")
    before_digest = digest("group-standard-2024")

    with pytest.raises(TypeError):
        value.brand_contract["value"]["colors"]["blue"] = "#000000"
    with pytest.raises(TypeError):
        value.brand_asset_manifest["value"]["icons"]["icons"][0]["id"] = "changed"

    first = value.to_dict()
    second = value.to_dict()
    first["brand_contract"]["value"]["colors"]["blue"] = "#000000"
    first["brand_asset_manifest"]["value"]["icons"]["icons"][0]["id"] = "changed"

    assert second["brand_contract"]["value"]["colors"]["blue"] != "#000000"
    assert second["brand_asset_manifest"]["value"]["icons"]["icons"][0]["id"] != (
        "changed"
    )
    assert canonical_bytes("group-standard-2024") == before_bytes
    assert digest("group-standard-2024") == before_digest


def test_editor_policy_resolution_ignores_cwd_environment_and_caller_paths(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    _, build, canonical_bytes, _ = _api()
    baseline = canonical_bytes("kingdee-standard-v1")
    fake = tmp_path / "assets/brand"
    fake.mkdir(parents=True)
    (fake / "manifest.json").write_text('{"forged":true}', encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("KINGDEE_ASSET_ROOT", str(tmp_path))
    monkeypatch.setenv("KINGDEE_BRAND_MANIFEST", str(fake / "manifest.json"))

    assert canonical_bytes("kingdee-standard-v1") == baseline
    assert set(inspect.signature(build).parameters) == {"profile_id"}


@pytest.mark.parametrize(
    "profile",
    [
        "unknown-profile",
        "",
        "   ",
        " kingdee-standard-v1 ",
    ],
)
def test_editor_policy_rejects_any_nonliteral_registered_profile(profile: str):
    _, build, _, _ = _api()

    with pytest.raises(ContractError, match="profile|brand"):
        build(profile)


def test_editor_policy_rejects_symlinked_anchor_segment(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    _, build, _, _ = _api()
    distribution = tmp_path / "distribution"
    anchor = distribution / "kingdee_slide/brand/contract.py"
    anchor.parent.mkdir(parents=True)
    anchor.write_text("# test anchor\n", encoding="utf-8")
    linked = tmp_path / "linked-distribution"
    linked.symlink_to(distribution, target_is_directory=True)
    monkeypatch.setattr(
        contract_module,
        "__file__",
        str(linked / "kingdee_slide/brand/contract.py"),
    )

    with pytest.raises(ContractError, match="symlink"):
        build("kingdee-standard-v1")


def test_editor_policy_rejects_symlinked_manifest_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    _, build, _, _ = _api()
    distribution = tmp_path / "distribution"
    anchor = distribution / "kingdee_slide/brand/contract.py"
    anchor.parent.mkdir(parents=True)
    anchor.write_text("# test anchor\n", encoding="utf-8")
    manifest = distribution / "assets/brand/manifest.json"
    manifest.parent.mkdir(parents=True)
    manifest.symlink_to(ROOT / "assets/brand/manifest.json")
    monkeypatch.setattr(contract_module, "__file__", str(anchor))

    with pytest.raises(ContractError, match="symlink"):
        build("kingdee-standard-v1")


def test_frozenset_projection_uses_shared_utf16_order(
    monkeypatch: pytest.MonkeyPatch,
):
    _, build, _, _ = _api()
    original = contract_module.KINGDEE_STANDARD_V1
    changed_allowed = dict(original.allowed_components)
    changed_allowed["cover"] = frozenset({"\uE000", "😀"})
    changed = replace(
        original,
        allowed_components=MappingProxyType(changed_allowed),
    )
    monkeypatch.setattr(
        contract_module,
        "BRAND_PROFILES",
        MappingProxyType(
            {
                changed.id: changed,
                contract_module.GROUP_STANDARD_2024.id: (
                    contract_module.GROUP_STANDARD_2024
                ),
            }
        ),
    )

    projected = build(changed.id).to_dict()

    assert projected["brand_contract"]["value"]["allowedComponents"]["cover"] == [
        "😀",
        "\uE000",
    ]


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("type_scale", MappingProxyType({"cover_min": True})),
        ("colors", MappingProxyType({"blue": 123})),
        ("font_stack", ("Arial", 123)),
        ("allowed_components", MappingProxyType({"cover": ("x", "y")})),
    ],
)
def test_brand_authority_projection_rejects_nonexact_owner_types(
    field: str,
    value: object,
    monkeypatch: pytest.MonkeyPatch,
):
    _, build, _, _ = _api()
    original = contract_module.KINGDEE_STANDARD_V1
    changed = replace(original, **{field: value})
    monkeypatch.setattr(
        contract_module,
        "BRAND_PROFILES",
        MappingProxyType(
            {
                changed.id: changed,
                contract_module.GROUP_STANDARD_2024.id: (
                    contract_module.GROUP_STANDARD_2024
                ),
            }
        ),
    )

    with pytest.raises(ContractError, match="brand|contract|owner|type"):
        build(changed.id)


def test_owner_mutation_changes_canonical_authority_digest(
    monkeypatch: pytest.MonkeyPatch,
):
    _, build, _, digest = _api()
    baseline = digest("kingdee-standard-v1")
    original = contract_module.KINGDEE_STANDARD_V1
    changed_colors = dict(original.colors)
    changed_colors["blue"] = "#000000"
    changed = replace(original, colors=MappingProxyType(changed_colors))
    monkeypatch.setattr(
        contract_module,
        "BRAND_PROFILES",
        MappingProxyType(
            {
                changed.id: changed,
                contract_module.GROUP_STANDARD_2024.id: (
                    contract_module.GROUP_STANDARD_2024
                ),
            }
        ),
    )

    assert build(changed.id).brand_profile == changed.id
    assert digest(changed.id) != baseline


@pytest.mark.parametrize("owner", ["brand", "page", "media", "asset"])
def test_each_owner_mutation_changes_canonical_authority_digest(
    owner: str,
    monkeypatch: pytest.MonkeyPatch,
):
    from kingdee_slide import media

    _, _, _, digest = _api()
    baseline = digest("kingdee-standard-v1")
    if owner == "brand":
        original = contract_module.KINGDEE_STANDARD_V1
        colors = dict(original.colors)
        colors["blue"] = "#000000"
        changed = replace(original, colors=MappingProxyType(colors))
        monkeypatch.setattr(
            contract_module,
            "BRAND_PROFILES",
            MappingProxyType(
                {
                    changed.id: changed,
                    contract_module.GROUP_STANDARD_2024.id: (
                        contract_module.GROUP_STANDARD_2024
                    ),
                }
            ),
        )
    elif owner == "page":
        rules = copy.deepcopy(contract_module._PAGE_RULES)
        rules["scenarioCoverFields"]["standard"]["year"] = "constrained"
        monkeypatch.setattr(contract_module, "_PAGE_RULES", rules)
    elif owner == "media":
        monkeypatch.setattr(
            media,
            "INLINE_IMAGE_MAX_BYTES",
            media.INLINE_IMAGE_MAX_BYTES + 1,
        )
    else:
        original_loader = contract_module._closed_json_object

        def changed_loader(path):
            value = original_loader(path)
            value["testMutation"] = True
            return value

        monkeypatch.setattr(
            contract_module,
            "_closed_json_object",
            changed_loader,
        )

    assert digest("kingdee-standard-v1") != baseline


def test_task2_preserves_literal_base_identity_projections():
    standard_raw = yaml.safe_load(
        (ROOT / "tests/fixtures/standard-identity-v1.yaml").read_text(
            encoding="utf-8"
        )
    )
    standard_raw["closing"] = {}
    meeting_raw = json.loads(
        (ROOT / "tests/fixtures/meeting-identity-v1.json").read_text(
            encoding="utf-8"
        )
    )

    actual = {
        "standard-v1": _projection_digest(build_standard(standard_raw)),
        "meeting-v1": _projection_digest(build_meeting(meeting_raw)),
        "standard-legacy": _projection_digest(
            build_standard(_legacy_standard_input())
        ),
    }

    assert actual == IDENTITY_PROJECTION_SHA256
