from kingdee_slide.validation.brand import validate_brand_html


def test_html_rejects_wrong_font_order():
    html = '<!doctype html><html><head><style>body{font-family:Arial,"Microsoft YaHei"}</style></head><body data-preset="Kingdee"></body></html>'
    assert "font_stack_order" in validate_brand_html(html).codes


def test_html_rejects_cover_metric_marker():
    html = '<!doctype html><html><head><style>body{font-family:"Microsoft YaHei","微软雅黑"}</style></head><body data-preset="Kingdee"><section data-role="cover"><div data-component-role="metrics"></div></section></body></html>'
    assert "cover_forbidden_component:metrics" in validate_brand_html(html).codes


def test_html_rejects_cover_kpi_disguised_as_title_or_subtitle():
    html = '''<!doctype html><html><head><style>
      body { font-family: "Microsoft YaHei", "微软雅黑"; }
    </style></head><body data-preset="Kingdee">
      <section data-role="cover">
        <h1 data-cover-field="title">年度汇报</h1>
        <p data-cover-field="subtitle">达成率 100% | 收入增长 35%</p>
      </section>
    </body></html>'''
    assert "cover_kpi_text" in validate_brand_html(html).codes


def test_html_allows_cover_edition_group_and_location_identity_text():
    html = '''<!doctype html><html><head><style>
      body { font-family: "Microsoft YaHei", "微软雅黑"; }
    </style></head><body data-preset="Kingdee">
      <section data-role="cover">
        <h1 data-cover-field="title">2026 年中期经营大会</h1>
        <p data-cover-field="meeting_group">第3组</p>
        <p data-cover-field="edition">第12届</p>
        <p data-cover-field="date_location">2026.07 · 上海</p>
      </section>
    </body></html>'''
    assert validate_brand_html(html).ok


def test_html_rejects_wrong_preset_identity():
    html = '<!doctype html><html><head><style>body{font-family:"Microsoft YaHei","微软雅黑"}</style></head><body data-preset="Kingdee Meeting Slide"></body></html>'
    assert "preset_identity" in validate_brand_html(html).codes
