from __future__ import annotations

from kingdee_slide.brand.contract import BrandContract


def render_styles(brand: BrandContract) -> str:
    fonts = ", ".join(f'"{font}"' if " " in font or font == "微软雅黑" else font for font in brand.font_stack)
    geometry = brand.geometry
    roles = brand.type_roles
    color_variables = "\n".join(
        f"  --kd-{token.replace('_', '-')}: {value};"
        for token, value in brand.colors.items()
    )
    cover_size = 72 if brand.id == "group-standard-2024" else 68
    meeting_cover_size = 64 if brand.id == "group-standard-2024" else 58
    return f"""
:root {{
{color_variables}
  --kd-font: {fonts};
  --type-body: {roles['body']}px;
  --type-heading: {roles['heading']}px;
  --type-subtitle: {roles['subtitle']}px;
  --type-label: {roles['label']}px;
  --type-caption: {roles['caption']}px;
  --type-legal: {roles['legal']}px;
  --type-footer: {roles['footer']}px;
  --deck-scale: 1;
}}
* {{ box-sizing: border-box; }}
html, body {{ width: 100%; height: 100%; margin: 0; overflow: hidden; }}
body {{
  font-family: {fonts};
  color: var(--kd-text);
  background: var(--kd-canvas);
  letter-spacing: 0;
}}
button, input, textarea {{ font: inherit; }}
.deck-viewport {{ position: fixed; inset: 0; overflow: hidden; touch-action: none; overscroll-behavior: none; }}
.deck-stage {{
  position: absolute;
  left: 50%;
  top: 50%;
  width: 1280px;
  height: 720px;
  transform: translate(-50%, -50%) scale(var(--deck-scale));
  transform-origin: center;
  background: white;
  box-shadow: 0 24px 80px rgba(16, 34, 63, .18);
}}
.slide {{
  position: absolute;
  inset: 0;
  width: 1280px;
  height: 720px;
  overflow: hidden;
  visibility: hidden;
  pointer-events: none;
  background: white;
}}
.slide.active {{ visibility: visible; pointer-events: auto; z-index: 2; }}
.slide-shell {{ position: relative; width: 100%; height: 100%; padding: {geometry['title_top']}px {geometry['content_right']}px {geometry['content_bottom']}px {geometry['content_left']}px; }}
.slide.active .slide-shell {{ animation: slideEnter .52s cubic-bezier(.2,.8,.2,1) both; }}
@keyframes slideEnter {{ from {{ transform: translateY(12px); }} to {{ transform: translateY(0); }} }}
@media (prefers-reduced-motion: reduce) {{ .slide.active .slide-shell {{ animation: none; }} }}
.brand-logo {{ position: absolute; z-index: 3; width: 126px; height: auto; object-fit: contain; }}
.agenda .brand-logo {{ top: {geometry['logo_top']}px; right: {geometry['logo_right']}px; left: auto; width: 108px; }}
.content-logo {{ top: {geometry['logo_top']}px; right: {geometry['logo_right']}px; left: auto; width: 108px; }}
.page-header {{ display: flex; align-items: flex-start; justify-content: space-between; gap: 28px; }}
.page-title {{ margin: 0; max-width: 980px; font-size: 36px; line-height: 1.25; font-weight: 700; text-wrap: balance; }}
.page-kicker {{ margin-bottom: 8px; color: var(--kd-blue); font-size: var(--type-label); font-weight: 700; }}
.title-rule {{ width: 52px; height: 4px; margin-top: 18px; background: var(--kd-blue); }}
.content-area {{ position: absolute; left: {geometry['content_left']}px; right: {geometry['content_right']}px; top: {geometry['content_top']}px; bottom: {geometry['content_bottom']}px; display: grid; gap: 24px; align-items: stretch; }}
.content-with-kicker .content-area {{ top: {geometry['content_top']}px; }}
.content-area[data-layout="wide"] {{ grid-template-columns: 1fr; }}
.content-area[data-layout="two-column"] {{ grid-template-columns: repeat(2, minmax(0, 1fr)); }}
.content-area[data-layout="grid"] {{ grid-template-columns: repeat(2, minmax(0, 1fr)); }}
.content-area[data-layout="stacked"] {{ grid-template-columns: 1fr; }}
.content-area[data-layout="image-grid"] {{ grid-template-columns: repeat(2, minmax(0, 1fr)); }}
.content-area[data-layout="image-mosaic"] {{ grid-template-columns: minmax(0, 1.25fr) minmax(0, .75fr); grid-template-rows: repeat(2, minmax(0, 1fr)); }}
.content-area[data-layout="image-mosaic"] .image:first-child {{ grid-row: 1 / span 2; }}
.content-area[data-layout="media-left"], .content-area[data-layout="media-right"] {{ grid-template-columns: minmax(0, 1.08fr) minmax(0, .92fr); }}
.content-area[data-layout="media-left"] .image {{ order: -1; }}
.content-area[data-layout="media-right"] .image {{ order: 2; }}
.content-area[data-layout="media-left"] .video {{ order: -1; }}
.content-area[data-layout="media-right"] .video {{ order: 2; }}
.component {{ min-width: 0; min-height: 0; display: flex; align-items: stretch; }}
.component > * {{ flex: 1 1 auto; min-height: 0; }}
.statement {{ padding: 42px 48px; align-items: center; border-left: 6px solid var(--kd-blue); background: var(--kd-card); }}
.statement-text {{ margin: 0; font-size: 30px; line-height: 1.5; font-weight: 600; }}
.component.bullet-list {{ background: var(--kd-card); }}
.bullet-list-items {{ width: 100%; min-height: 240px; margin: 0; padding: 30px 40px 30px 62px; font-size: var(--type-body); line-height: 1.55; }}
.bullet-list-items li + li {{ margin-top: 16px; }}
.card-grid, .metric-grid, .comparison-grid, .matrix-grid {{ width: 100%; display: grid; grid-template-columns: repeat(auto-fit, minmax(180px, 1fr)); gap: 18px; }}
.card-grid[data-card-layout="2x2"] {{ grid-template-columns: repeat(2, minmax(0, 1fr)); grid-template-rows: repeat(2, minmax(0, 1fr)); }}
.metric-grid {{ grid-auto-rows: minmax(0, 1fr); }}
.metrics-count-1 {{ grid-template-columns: 1fr; }}
.metrics-count-2 {{ grid-template-columns: repeat(2, minmax(0, 1fr)); }}
.metrics-count-3 {{ grid-template-columns: repeat(3, minmax(0, 1fr)); }}
.metrics-count-4 {{ grid-template-columns: repeat(2, minmax(0, 1fr)); }}
.metrics-count-5, .metrics-count-6 {{ grid-template-columns: repeat(3, minmax(0, 1fr)); }}
.metric-size-58 {{ font-size: 58px; }}
.metric-size-50 {{ font-size: 50px; }}
.metric-size-40 {{ font-size: 40px; }}
.info-card, .metric, .comparison-column, .matrix-cell {{ min-height: 100%; padding: 32px 34px; border: 1px solid var(--kd-border); background: var(--kd-card); border-radius: 6px; }}
.info-card, .comparison-column, .matrix-cell {{ display: flex; flex-direction: column; justify-content: center; }}
.info-card h3, .comparison-column h3, .matrix-cell h3 {{ margin: 0 0 14px; font-size: var(--type-heading); }}
.info-card p, .comparison-column p, .matrix-cell p {{ margin: 0; font-size: var(--type-body); line-height: 1.5; }}
.metric {{ display: flex; flex-direction: column; justify-content: center; min-height: 0; }}
.metric-value {{ color: var(--kd-blue); font-size: inherit; line-height: 1; white-space: nowrap; word-break: keep-all; overflow-wrap: normal; }}
.metric-label {{ margin-top: 18px; color: var(--kd-muted); font-size: var(--type-body); }}
.bar-chart-list {{ width: 100%; height: 100%; min-height: 0; display: flex; flex-direction: column; gap: 12px; }}
.bar-chart-items {{ min-height: 0; flex: 1 1 auto; display: grid; grid-auto-rows: minmax(0, 1fr); gap: 12px; }}
.bar-chart-item {{ min-height: 0; display: grid; align-content: center; gap: 8px; padding: 12px 22px; border: 1px solid var(--kd-border); border-radius: 6px; background: var(--kd-card); }}
.bar-chart-label-row {{ display: flex; align-items: baseline; justify-content: space-between; gap: 24px; }}
.bar-chart-label {{ min-width: 0; font-size: var(--type-body); }}
.bar-chart-value {{ color: var(--kd-blue); font-size: var(--type-heading); white-space: nowrap; }}
.bar-chart-track {{ height: 18px; overflow: hidden; border-radius: 4px; background: #E8EEF7; }}
.bar-chart-fill {{ display: block; width: var(--bar-ratio); height: 100%; background: var(--kd-blue); }}
.bar-chart-zero {{ margin: 4px 0 0; color: var(--kd-muted); font-size: var(--type-body); text-align: center; }}
.bar-chart-count-6 .bar-chart-items, .bar-chart-count-7 .bar-chart-items, .bar-chart-count-8 .bar-chart-items {{ gap: 6px; }}
.bar-chart-count-6 .bar-chart-item, .bar-chart-count-7 .bar-chart-item, .bar-chart-count-8 .bar-chart-item {{ gap: 4px; padding: 4px 16px; }}
.bar-chart-count-6 .bar-chart-track, .bar-chart-count-7 .bar-chart-track, .bar-chart-count-8 .bar-chart-track {{ height: 10px; }}
.component.donut-chart > .donut-chart {{ width: 100%; height: 100%; min-height: 0; display: grid; grid-template-columns: minmax(300px, .9fr) minmax(0, 1.1fr); align-items: center; gap: 48px; padding: 28px 44px; border: 1px solid var(--kd-border); border-radius: 6px; background: var(--kd-card); }}
.donut-chart-plot {{ position: relative; display: grid; place-items: center; width: min(100%, 360px); min-width: 280px; aspect-ratio: 1; justify-self: center; border-radius: 50%; }}
.donut-chart-hole {{ width: 58%; aspect-ratio: 1; display: flex; flex-direction: column; align-items: center; justify-content: center; border-radius: 50%; background: var(--kd-white); box-shadow: 0 0 0 1px rgba(16,34,63,.05); text-align: center; }}
.donut-chart-total {{ color: var(--kd-blue); font-size: 48px; line-height: 1; white-space: nowrap; }}
.donut-chart-total-label {{ margin-top: 14px; color: var(--kd-muted); font-size: var(--type-body); }}
.donut-chart-zero {{ margin-top: 8px; color: var(--kd-muted); font-size: var(--type-body); }}
.donut-chart-legend {{ min-width: 0; display: grid; gap: 14px; }}
.donut-chart-legend-item {{ min-width: 0; display: grid; grid-template-columns: 16px minmax(0, 1fr) auto; align-items: center; gap: 16px; padding: 20px 22px; border-bottom: 1px solid var(--kd-border); }}
.donut-chart-swatch {{ width: 14px; height: 14px; border-radius: 2px; background: var(--donut-color); }}
.donut-chart-legend-label {{ min-width: 0; font-size: var(--type-body); }}
.donut-chart-legend-value {{ color: var(--kd-text); font-size: var(--type-heading); white-space: nowrap; }}
.sequence {{ width: 100%; display: grid; gap: 14px; }}
.sequence-step {{ display: grid; grid-template-columns: 58px 1fr; gap: 22px; align-items: center; padding: 26px 28px; background: var(--kd-card); border-radius: 6px; }}
.sequence-index {{ color: var(--kd-blue); font-size: var(--type-label); font-weight: 700; }}
.sequence-step h3 {{ margin: 0 0 4px; font-size: var(--type-heading); }}
.sequence-step p {{ margin: 0; font-size: var(--type-body); line-height: 1.45; }}
.content-area[data-layout="wide"] .process .sequence {{ height: 100%; min-height: 0; grid-auto-rows: minmax(0, 1fr); }}
.content-area[data-layout="wide"] .process .sequence-count-2 {{ grid-template-columns: repeat(2, minmax(0, 1fr)); }}
.content-area[data-layout="wide"] .process .sequence-count-3 {{ grid-template-columns: repeat(3, minmax(0, 1fr)); }}
.content-area[data-layout="wide"] .process .sequence-count-4 {{ grid-template-columns: repeat(2, minmax(0, 1fr)); }}
.content-area[data-layout="wide"] .process .sequence-count-5, .content-area[data-layout="wide"] .process .sequence-count-6 {{ grid-template-columns: repeat(3, minmax(0, 1fr)); }}
.content-area[data-layout="wide"] .process .sequence-count-2 .sequence-step, .content-area[data-layout="wide"] .process .sequence-count-3 .sequence-step, .content-area[data-layout="wide"] .process .sequence-count-4 .sequence-step, .content-area[data-layout="wide"] .process .sequence-count-5 .sequence-step, .content-area[data-layout="wide"] .process .sequence-count-6 .sequence-step {{ min-height: 0; grid-template-columns: 1fr; align-content: center; text-align: center; }}
.content-area[data-layout="wide"] .timeline .sequence {{ grid-auto-flow: column; grid-auto-columns: minmax(0, 1fr); }}
.content-area[data-layout="wide"] .timeline .sequence-step {{ grid-template-columns: 1fr; align-content: center; text-align: center; }}
.component.quote {{ border-left: 6px solid var(--kd-gold); background: var(--kd-card); }}
.quote-body {{ width: 100%; min-height: 320px; margin: 0; padding: 42px 50px; }}
.quote-body blockquote {{ margin: 0; font-size: 30px; line-height: 1.5; }}
.quote-body figcaption {{ margin-top: 20px; color: var(--kd-muted); font-size: var(--type-caption); }}
.image-block {{ width: 100%; height: 100%; margin: 0; display: grid; grid-template-rows: minmax(0, 1fr) auto; gap: 10px; }}
.image-block img {{ width: 100%; height: 100%; object-fit: contain; }}
.image-block figcaption {{ color: var(--kd-muted); font-size: 16px; text-align: center; }}
.video-block {{ width: 100%; height: 100%; margin: 0; display: grid; grid-template-rows: minmax(0, 1fr) auto; gap: 10px; }}
.video-block video {{ width: 100%; height: 100%; min-height: 0; object-fit: contain; background: #000000; }}
.video-block figcaption {{ color: var(--kd-muted); font-size: 16px; text-align: center; }}
.simple-table {{ width: 100%; height: 100%; border-collapse: collapse; align-self: stretch; font-size: var(--type-body); }}
.simple-table th, .simple-table td {{ padding: 10px 14px; border: 1px solid var(--kd-border); line-height: 1.25; text-align: left; }}
.simple-table th {{ color: white; background: var(--kd-blue); }}
.simple-table tbody tr:nth-child(even) {{ background: #EAF4FF; }}
.cover, .closing, .section {{ color: white; background-size: cover; background-position: center; background-repeat: no-repeat; }}
.agenda {{ background-size: cover; background-position: center; background-repeat: no-repeat; }}
.legal {{ color: white; }}
[data-surface="dark"] {{ color: var(--kd-white); }}
[data-surface="dark"] .page-footer, [data-surface="dark"] .page-footer span {{ color: rgba(255,255,255,.84); }}
.closing .brand-logo, .section .brand-logo {{ top: 48px; left: 66px; }}
.cover-content {{ position: absolute; z-index: 2; left: 64px; right: 64px; top: 160px; bottom: 160px; display: flex; flex-direction: column; align-items: center; justify-content: center; text-align: center; }}
.cover-title {{ margin: 0; max-width: 1000px; font-size: {cover_size}px; line-height: 1.17; font-weight: 700; text-wrap: balance; }}
.cover-subtitle {{ margin: 24px 0 0; font-size: 25px; line-height: 1.4; }}
.cover-identities {{ position: absolute; z-index: 2; left: 68px; right: 300px; bottom: 54px; display: flex; flex-wrap: wrap; gap: 10px 26px; font-size: {roles['subtitle']}px; }}
.cover-identity {{ padding-right: 28px; border-right: 1px solid rgba(255,255,255,.45); }}
.cover-identity:last-child {{ border-right: 0; }}
.cover-confidentiality {{ position: absolute; right: 58px; bottom: 34px; z-index: 2; font-size: 12px; }}
.brand-motion {{ position: absolute; z-index: 3; top: 18px; left: 30px; width: 192px; height: 108px; object-fit: contain; pointer-events: none; }}
.meeting-cover-content {{ position: absolute; z-index: 2; top: 56px; left: 72px; width: 760px; color: white; text-shadow: 0 8px 24px rgba(120,0,0,.24); }}
.meeting-cover-date {{ margin: 0 0 4px; font-size: var(--type-subtitle); line-height: 1.3; font-weight: 700; }}
.meeting-cover-year {{ font-size: 122px; line-height: .86; font-weight: 900; }}
.meeting-cover .cover-title {{ max-width: 760px; margin-top: 2px; font-size: {meeting_cover_size}px; line-height: 1.04; }}
.meeting-cover .cover-subtitle {{ margin-top: 6px; font-size: 26px; font-weight: 700; }}
.meeting-cover-badges {{ display: flex; flex-wrap: wrap; gap: 10px; margin-top: 8px; }}
.meeting-cover-badges .cover-identity {{ min-height: 38px; padding: 7px 18px; border: 1px solid rgba(255,255,255,.58); border-radius: 19px; font-size: var(--type-subtitle); font-weight: 700; }}
.meeting-cover-byline {{ display: flex; flex-wrap: wrap; gap: 8px 22px; margin-top: 6px; font-size: var(--type-subtitle); }}
.meeting-cover-byline .cover-identity {{ padding-right: 22px; }}
.meeting-cover-no-year .cover-title {{ margin-top: 38px; }}
.agenda-list {{ position: absolute; left: 92px; right: 92px; top: 186px; bottom: 72px; display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 18px 44px; align-content: start; }}
.agenda-item {{ display: grid; grid-template-columns: 52px 1fr; gap: 18px; align-items: center; padding: 18px 0; border-bottom: 1px solid rgba(42,113,236,.2); font-size: var(--type-body); }}
.agenda-index {{ color: var(--kd-blue); font-weight: 700; }}
.section-content, .closing-content {{ position: absolute; z-index: 2; left: 76px; right: 76px; top: 190px; bottom: 86px; display: flex; flex-direction: column; justify-content: center; }}
.section-number {{ margin-bottom: 18px; color: var(--kd-white); font-size: 24px; font-weight: 700; }}
.section-title, .closing-title {{ margin: 0; max-width: 940px; font-size: 62px; line-height: 1.2; text-wrap: balance; }}
.section-subtitle, .closing-subtitle {{ margin: 20px 0 0; max-width: 820px; font-size: 24px; line-height: 1.5; }}
.closing-wordmark {{ position: absolute; z-index: 2; right: 72px; top: 190px; width: 430px; max-height: 300px; object-fit: contain; }}
.legal .brand-logo {{ top: 36px; left: 42px; }}
.legal-content {{ position: absolute; left: 84px; right: 84px; top: 150px; bottom: 90px; display: flex; flex-direction: column; justify-content: center; }}
.legal-title {{ margin: 0 0 42px; font-size: 40px; }}
.legal-copy {{ max-width: 1040px; margin: 0; font-size: var(--type-legal); line-height: 1.9; }}
.legal-version {{ margin: 20px 0 0; font-size: var(--type-legal); opacity: .72; }}
.icon-grid-list {{ width: 100%; display: grid; grid-template-columns: repeat(var(--icon-columns), minmax(150px, 1fr)); gap: 18px; }}
.icon-grid-item {{ min-height: 150px; padding: 24px 16px; display: flex; flex-direction: column; align-items: center; justify-content: center; gap: 18px; border: 1px solid var(--kd-border); border-radius: 6px; background: var(--kd-card); text-align: center; }}
.icon-picture {{ display: grid; width: 72px; height: 72px; place-items: center; }}
.icon-picture img {{ width: 100%; height: 100%; object-fit: contain; }}
.icon-grid-item > span {{ font-size: 22px; font-weight: 700; }}
.icon-feature-list {{ width: 100%; display: grid; gap: 18px; }}
.icon-feature-count-4 {{ grid-template-columns: repeat(2, minmax(0, 1fr)); grid-template-rows: repeat(2, minmax(0, 1fr)); }}
.icon-feature-item {{ min-height: 118px; padding: 24px 28px; display: grid; grid-template-columns: 72px 1fr; gap: 24px; align-items: center; border: 1px solid var(--kd-border); border-radius: 6px; background: var(--kd-card); }}
.icon-feature-copy h3 {{ margin: 0 0 8px; font-size: var(--type-heading); }}
.icon-feature-copy p {{ margin: 0; font-size: var(--type-body); line-height: 1.45; }}
.page-footer {{ position: absolute; left: max({geometry['content_left']}px, 104px); right: max({geometry['content_right']}px, 104px); bottom: {geometry['footer_bottom']}px; display: flex; justify-content: space-between; gap: 24px; color: var(--kd-muted); font-size: var(--type-footer); }}
.sr-only {{ position: fixed; width: 1px; height: 1px; padding: 0; margin: -1px; overflow: hidden; clip: rect(0,0,0,0); white-space: nowrap; border: 0; }}
.progress-bar {{ position: fixed; z-index: 21; top: 0; left: 0; width: 0; height: 3px; background: var(--kd-blue); opacity: .72; transition: width .2s ease; }}
.nav-dots {{ position: fixed; z-index: 22; left: 50%; bottom: 10px; display: flex; max-width: min(316px, calc(100% - 224px)); overflow: hidden; align-items: center; justify-content: center; transform: translateX(-50%); }}
.nav-dots::-webkit-scrollbar {{ display: none; }}
.nav-dot {{ position: relative; flex: 0 0 28px; width: 28px; height: 28px; padding: 0; border: 0; border-radius: 14px; background: transparent; cursor: pointer; }}
.nav-ellipsis {{ display: grid; flex: 0 0 18px; width: 18px; height: 28px; place-items: center; color: var(--kd-muted); font-size: 14px; }}
.nav-dot::before {{ position: absolute; top: 50%; left: 50%; width: 6px; height: 6px; border-radius: 999px; background: rgba(147,197,253,.62); content: ""; transform: translate(-50%,-50%); transition: width .2s ease, background .2s ease; }}
.nav-dot[aria-current="page"]::before {{ width: 28px; background: var(--kd-blue); }}
.nav-dot:focus-visible {{ outline: 2px solid white; outline-offset: 1px; box-shadow: 0 0 0 4px rgba(42,113,236,.62); }}
.edit-actions {{ position: fixed; z-index: 25; left: 12px; bottom: 12px; display: flex; gap: 6px; pointer-events: auto; }}
.edit-toggle, .edit-save {{ display: grid; width: 34px; height: 34px; padding: 0; place-items: center; border: 1px solid rgba(42,113,236,.24); border-radius: 50%; color: var(--kd-muted); background: rgba(255,255,255,.94); box-shadow: 0 2px 12px rgba(16,34,63,.12); cursor: pointer; font: 700 18px/1 var(--kd-font); opacity: 1; pointer-events: auto; transition: background .2s ease, color .2s ease; }}
.edit-save {{ display: none; }}
body.editing .edit-save {{ display: grid; }}
body.editing .edit-toggle {{ color: white; border-color: var(--kd-blue); background: var(--kd-blue); }}
#present-btn, #present-exit {{ position: fixed; z-index: 25; display: grid; width: 44px; height: 44px; padding: 0; place-items: center; border: 1.5px solid rgba(42,113,236,.22); border-radius: 50%; color: rgba(16,34,63,.72); background: rgba(255,255,255,.86); box-shadow: 0 3px 16px rgba(16,34,63,.14); cursor: pointer; font-size: 16px; opacity: 0; pointer-events: none; transition: opacity .2s ease, background .2s ease; }}
#present-btn {{ right: 12px; bottom: 18px; }}
body:hover #present-btn, #present-btn:focus-visible {{ opacity: 1; pointer-events: auto; }}
#present-btn:hover {{ background: white; }}
#present-exit {{ top: 16px; right: clamp(168px, 12.5%, 240px); color: white; border-color: rgba(255,255,255,.3); background: rgba(16,34,63,.72); }}
#present-counter {{ display: none; position: fixed; z-index: 25; left: 50%; bottom: 20px; color: rgba(255,255,255,.55); transform: translateX(-50%); font: 600 11px/1 var(--kd-font); }}
body[data-export-progress="false"] .nav-dots, body[data-export-progress="false"] .progress-bar, body[data-export-progress="false"] .edit-actions, body[data-export-progress="false"] #present-btn, body[data-export-progress="false"] #present-exit, body[data-export-progress="false"] #present-counter {{ display: none !important; }}
body.presenting .nav-dots, body.presenting .progress-bar, body.presenting .edit-actions, body.presenting #present-btn {{ display: none !important; }}
body.presenting #present-counter {{ display: block; }}
body.presenting.present-controls-visible #present-exit {{ opacity: 1; pointer-events: auto; }}
body.editing .editable {{ outline: 1px dashed rgba(42,113,236,.7); outline-offset: 3px; }}
@media (pointer: coarse), (hover: none) {{
  #present-btn {{ opacity: .68; pointer-events: auto; }}
}}
""".strip()
