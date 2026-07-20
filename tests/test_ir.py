import pytest

from kingdee_slide.errors import ContractError
from kingdee_slide.ir import Component, KingdeeDeck, Slide, SourceTrace


def test_deck_round_trips_with_typed_page_roles_and_trace():
    trace = SourceTrace(
        id="src-001",
        field_path="sections[0].title",
        source_excerpt="上半年结果",
        qualifiers=("内部口径",),
    )
    deck = KingdeeDeck(
        deck_id="demo",
        scenario="standard",
        metadata={"title": "增长来自聚焦"},
        slides=(
            Slide(
                id="slide-01",
                role="cover",
                title="增长来自聚焦",
                source_refs=("src-001",),
            ),
        ),
        source_trace=(trace,),
    )

    assert KingdeeDeck.from_dict(deck.to_dict()) == deck


def test_slide_rejects_unknown_role():
    with pytest.raises(ContractError, match="unknown page role"):
        Slide(id="slide-01", role="hero", title="不允许的角色")


@pytest.mark.parametrize(
    "key",
    [
        "html",
        "content_html",
        "raw",
        "markup",
        "template",
        "script",
        "svg",
        "style",
        "css",
        "class",
        "className",
        "attrs",
        "onclick",
    ],
)
def test_component_rejects_every_undeclared_payload_key(key):
    with pytest.raises(ContractError, match="unknown field"):
        Component(kind="statement", data={"text": "结论", key: "payload"})


def test_component_rejects_nested_presentation_injection():
    with pytest.raises(ContractError, match="forbidden nested field"):
        Component(
            kind="metrics",
            data={"items": [{"label": "达成率", "value": "100%", "style": "color:red"}]},
        )


@pytest.mark.parametrize(
    "src",
    ["https://example.com/a.png", "javascript:alert(1)", "file:///tmp/a.png"],
)
def test_image_component_rejects_unsafe_source(src):
    with pytest.raises(ContractError, match="unsafe image source"):
        Component(kind="image", data={"src": src, "alt": "示例"})


def test_image_component_accepts_asset_key_and_data_url():
    Component(kind="image", data={"asset": "kingdee-blue", "alt": "金蝶"})
    Component(
        kind="image",
        data={
            "src": "data:image/png;base64,"
            "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR4nGMQL3z9HwAEiQJz7m+I+QAAAABJRU5ErkJggg==",
            "alt": "金蝶",
        },
    )


def test_resolved_media_components_accept_only_canonical_sources():
    digest = "a" * 64
    image = f"./deck.assets/b-123456789abc/images/{digest}.png"
    video = f"./deck.assets/b-123456789abc/videos/{digest}.mp4"
    captions = (
        "data:text/vtt;base64,"
        "V0VCVlRUCgowMDowMC4wMDAgLS0+IDAwOjAxLjAwMApDYXB0aW9uCg=="
    )

    Component(kind="image", data={"src": image, "alt": "架构图"})
    Component(
        kind="video",
        data={"src": video, "captions": captions, "alt": "产品演示"},
    )


@pytest.mark.parametrize(
    ("kind", "data"),
    [
        ("image", {"file": "./image.png", "alt": "未准备图片"}),
        ("image", {"src": "data:image/png;base64,AA==", "alt": "损坏图片"}),
        ("video", {"file": "./video.mp4", "alt": "未准备视频"}),
        ("video", {"src": "https://example.com/video.mp4", "alt": "远程视频"}),
        ("video", {"src": "../video.mp4", "alt": "路径穿越"}),
        (
            "video",
            {
                "src": "./deck.assets/b-123456789abc/videos/"
                + "a" * 64
                + ".mp4",
                "captions": "./deck.assets/b-123456789abc/captions/"
                + "a" * 64
                + ".vtt",
            },
        ),
    ],
)
def test_ir_rejects_unprepared_or_unsafe_media(kind: str, data: dict[str, str]):
    with pytest.raises(ContractError):
        Component(kind=kind, data=data)


def test_deck_rejects_duplicate_source_trace_ids():
    trace = SourceTrace(id="src-001", field_path="a", source_excerpt="a")
    with pytest.raises(ContractError, match="duplicate source trace id"):
        KingdeeDeck(
            deck_id="demo",
            scenario="standard",
            metadata={},
            slides=(Slide(id="slide-01", role="cover", title="标题"),),
            source_trace=(trace, trace),
        )


def test_deck_rejects_unknown_source_refs():
    with pytest.raises(ContractError, match="unknown source ref"):
        KingdeeDeck(
            deck_id="demo",
            scenario="standard",
            metadata={},
            slides=(
                Slide(
                    id="slide-01",
                    role="cover",
                    title="标题",
                    source_refs=("missing",),
                ),
            ),
        )
