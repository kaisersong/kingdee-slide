from kingdee_slide.ir import Component, KingdeeDeck, Slide, SourceTrace
from kingdee_slide.validation.ir import validate_deck


def minimum_deck(*, title="年度汇报", subtitle="", metadata=None, component=None):
    cover = Slide(
        id="slide-01",
        role="cover",
        title=title,
        subtitle=subtitle,
        components=(component,) if component else (),
    )
    return KingdeeDeck(
        deck_id="validation-demo",
        scenario="standard",
        metadata=metadata or {"title": title},
        slides=(cover, Slide(id="slide-02", role="closing", title="谢谢")),
    )


def test_cover_rejects_metric_even_when_css_class_cannot_help():
    deck = minimum_deck(
        component=Component(
            kind="metrics",
            data={"items": [{"label": "达成率", "value": "100"}]},
        )
    )
    assert "cover_forbidden_component:metrics" in validate_deck(deck).codes


def test_cover_rejects_kpi_disguised_as_subtitle():
    deck = minimum_deck(subtitle="达成率 100% | 收入增长 35%")
    assert "cover_kpi_text" in validate_deck(deck).codes


def test_cover_allows_year_meeting_group_edition_and_location():
    deck = minimum_deck(
        title="2026 年中期经营大会",
        subtitle="面向未来，共创共赢",
        metadata={
            "title": "2026 年中期经营大会",
            "meeting_group": "第3组",
            "edition": "第12届",
            "date_location": "2026.07 · 上海",
        },
    )
    assert validate_deck(deck).ok


def test_unverified_and_missing_trace_are_auditable_warnings():
    trace = SourceTrace(
        id="src-001",
        field_path="topics[0].recommendation",
        source_excerpt="",
        verified=False,
        missing=True,
    )
    deck = KingdeeDeck(
        deck_id="trace-demo",
        scenario="meeting-report",
        metadata={"title": "会议汇报"},
        slides=(
            Slide(id="slide-01", role="cover", title="会议汇报"),
            Slide(id="slide-02", role="closing", title="谢谢"),
        ),
        source_trace=(trace,),
    )
    report = validate_deck(deck)

    assert report.ok
    assert "source_unverified" in report.codes
    assert "source_missing" in report.codes


def test_strict_report_escalates_named_trace_warnings_only():
    report = validate_deck(
        KingdeeDeck(
            deck_id="trace-demo",
            scenario="standard",
            metadata={"title": "汇报"},
            slides=(
                Slide(id="slide-01", role="cover", title="汇报"),
                Slide(id="slide-02", role="closing", title="谢谢"),
            ),
            source_trace=(
                SourceTrace(
                    id="src-001",
                    field_path="title",
                    source_excerpt="汇报",
                    verified=False,
                ),
            ),
        )
    )
    strict = report.escalate({"source_unverified"})

    assert report.ok
    assert not strict.ok
