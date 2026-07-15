from __future__ import annotations

from kingdee_slide.brand.contract import BrandContract


def render_styles(brand: BrandContract) -> str:
    fonts = ", ".join(f'"{font}"' if " " in font or font == "微软雅黑" else font for font in brand.font_stack)
    return f"""
:root {{
  --kd-blue: {brand.colors['blue']};
  --kd-cyan: {brand.colors['cyan']};
  --kd-gold: {brand.colors['gold']};
  --kd-navy: {brand.colors['navy']};
  --kd-text: {brand.colors['text']};
  --kd-muted: {brand.colors['muted']};
  --kd-card: {brand.colors['card']};
  --kd-canvas: {brand.colors['canvas']};
  --kd-border: {brand.colors['border']};
  --kd-white: {brand.colors['white']};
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
.slide-shell {{ position: relative; width: 100%; height: 100%; padding: 54px 68px 50px; }}
.slide.active .slide-shell {{ animation: slideEnter .52s cubic-bezier(.2,.8,.2,1) both; }}
@keyframes slideEnter {{ from {{ transform: translateY(12px); }} to {{ transform: translateY(0); }} }}
@media (prefers-reduced-motion: reduce) {{ .slide.active .slide-shell {{ animation: none; }} }}
.brand-logo {{ position: absolute; z-index: 3; width: 126px; height: auto; object-fit: contain; }}
.agenda .brand-logo {{ top: 42px; right: 58px; left: auto; width: 108px; }}
.page-header {{ display: flex; align-items: flex-start; justify-content: space-between; gap: 28px; }}
.page-title {{ margin: 0; max-width: 980px; font-size: 36px; line-height: 1.25; font-weight: 700; text-wrap: balance; }}
.page-kicker {{ margin-bottom: 8px; color: var(--kd-blue); font-size: 18px; font-weight: 700; }}
.title-rule {{ width: 52px; height: 4px; margin-top: 18px; background: var(--kd-blue); }}
.content-area {{ position: absolute; left: 68px; right: 68px; top: 178px; bottom: 62px; display: grid; gap: 24px; align-items: stretch; }}
.content-with-kicker .content-area {{ top: 208px; }}
.content-area[data-layout="wide"] {{ grid-template-columns: 1fr; }}
.content-area[data-layout="two-column"] {{ grid-template-columns: repeat(2, minmax(0, 1fr)); }}
.content-area[data-layout="grid"] {{ grid-template-columns: repeat(2, minmax(0, 1fr)); }}
.content-area[data-layout="stacked"] {{ grid-template-columns: 1fr; }}
.component {{ min-width: 0; min-height: 0; display: flex; align-items: flex-start; }}
.statement {{ padding: 42px 48px; align-items: center; border-left: 6px solid var(--kd-blue); background: var(--kd-card); }}
.statement-text {{ margin: 0; font-size: 30px; line-height: 1.5; font-weight: 600; }}
.bullet-list {{ width: 100%; min-height: 240px; margin: 0; padding: 30px 40px 30px 62px; background: var(--kd-card); font-size: 24px; line-height: 1.55; }}
.bullet-list li + li {{ margin-top: 16px; }}
.card-grid, .metric-grid, .comparison-grid, .matrix-grid {{ width: 100%; display: grid; grid-template-columns: repeat(auto-fit, minmax(180px, 1fr)); gap: 18px; }}
.info-card, .metric, .comparison-column, .matrix-cell {{ min-height: 320px; padding: 32px 34px; border: 1px solid var(--kd-border); background: var(--kd-card); border-radius: 6px; }}
.info-card, .comparison-column, .matrix-cell {{ display: flex; flex-direction: column; justify-content: center; }}
.info-card h3, .comparison-column h3, .matrix-cell h3 {{ margin: 0 0 14px; font-size: 26px; }}
.info-card p, .comparison-column p, .matrix-cell p {{ margin: 0; font-size: 22px; line-height: 1.5; }}
.metric {{ display: flex; flex-direction: column; justify-content: center; min-height: 320px; }}
.metric-value {{ color: var(--kd-blue); font-size: 58px; line-height: 1; }}
.metric-label {{ margin-top: 18px; color: var(--kd-muted); font-size: 22px; }}
.sequence {{ width: 100%; display: grid; gap: 14px; }}
.sequence-step {{ display: grid; grid-template-columns: 58px 1fr; gap: 22px; align-items: center; padding: 26px 28px; background: var(--kd-card); border-radius: 6px; }}
.sequence-index {{ color: var(--kd-blue); font-size: 24px; font-weight: 700; }}
.sequence-step h3 {{ margin: 0 0 4px; font-size: 24px; }}
.sequence-step p {{ margin: 0; font-size: 20px; line-height: 1.45; }}
.quote {{ width: 100%; min-height: 320px; margin: 0; padding: 42px 50px; border-left: 6px solid var(--kd-gold); background: var(--kd-card); }}
.quote blockquote {{ margin: 0; font-size: 30px; line-height: 1.5; }}
.quote figcaption {{ margin-top: 20px; color: var(--kd-muted); font-size: 18px; }}
.image-block {{ width: 100%; height: 100%; margin: 0; display: grid; grid-template-rows: minmax(0, 1fr) auto; gap: 10px; }}
.image-block img {{ width: 100%; height: 100%; object-fit: contain; }}
.image-block figcaption {{ color: var(--kd-muted); font-size: 16px; text-align: center; }}
.simple-table {{ width: 100%; border-collapse: collapse; align-self: stretch; font-size: 18px; }}
.simple-table th, .simple-table td {{ padding: 14px 16px; border: 1px solid var(--kd-border); text-align: left; }}
.simple-table th {{ color: white; background: var(--kd-blue); }}
.cover, .closing, .section {{ color: white; background-size: cover; background-position: center; background-repeat: no-repeat; }}
.closing .brand-logo, .section .brand-logo {{ top: 48px; left: 66px; }}
.cover-content {{ position: absolute; z-index: 2; left: 64px; right: 64px; top: 160px; bottom: 160px; display: flex; flex-direction: column; align-items: center; justify-content: center; text-align: center; }}
.cover-title {{ margin: 0; max-width: 1000px; font-size: 68px; line-height: 1.17; font-weight: 700; text-wrap: balance; }}
.cover-subtitle {{ margin: 24px 0 0; font-size: 25px; line-height: 1.4; }}
.cover-identities {{ position: absolute; z-index: 2; left: 68px; right: 300px; bottom: 54px; display: flex; flex-wrap: wrap; gap: 10px 26px; font-size: 18px; }}
.cover-identity {{ padding-right: 28px; border-right: 1px solid rgba(255,255,255,.45); }}
.cover-identity:last-child {{ border-right: 0; }}
.cover-confidentiality {{ position: absolute; right: 58px; bottom: 34px; z-index: 2; font-size: 12px; }}
.brand-motion {{ position: absolute; z-index: 3; top: 18px; left: 30px; width: 192px; height: 108px; object-fit: contain; pointer-events: none; }}
.meeting-cover-content {{ position: absolute; z-index: 2; top: 56px; left: 72px; width: 760px; color: white; text-shadow: 0 8px 24px rgba(120,0,0,.24); }}
.meeting-cover-date {{ margin: 0 0 8px; font-size: 20px; line-height: 1.3; font-weight: 700; }}
.meeting-cover-year {{ font-size: 122px; line-height: .86; font-weight: 900; }}
.meeting-cover .cover-title {{ max-width: 760px; margin-top: 6px; font-size: 58px; line-height: 1.04; }}
.meeting-cover .cover-subtitle {{ margin-top: 10px; font-size: 26px; font-weight: 700; }}
.meeting-cover-badges {{ display: flex; flex-wrap: wrap; gap: 10px; margin-top: 14px; }}
.meeting-cover-badges .cover-identity {{ min-height: 38px; padding: 7px 18px; border: 1px solid rgba(255,255,255,.58); border-radius: 19px; font-size: 18px; font-weight: 700; }}
.meeting-cover-byline {{ display: flex; flex-wrap: wrap; gap: 8px 22px; margin-top: 10px; font-size: 17px; }}
.meeting-cover-byline .cover-identity {{ padding-right: 22px; }}
.meeting-cover-no-year .cover-title {{ margin-top: 38px; }}
.agenda-list {{ position: absolute; left: 92px; right: 92px; top: 186px; bottom: 72px; display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 18px 44px; align-content: start; }}
.agenda-item {{ display: grid; grid-template-columns: 52px 1fr; gap: 18px; align-items: center; padding: 18px 0; border-bottom: 1px solid rgba(42,113,236,.2); font-size: 23px; }}
.agenda-index {{ color: var(--kd-blue); font-weight: 700; }}
.section-content, .closing-content {{ position: absolute; z-index: 2; left: 76px; right: 76px; top: 190px; bottom: 86px; display: flex; flex-direction: column; justify-content: center; }}
.section-number {{ margin-bottom: 18px; color: var(--kd-cyan); font-size: 24px; font-weight: 700; }}
.section-title, .closing-title {{ margin: 0; max-width: 940px; font-size: 62px; line-height: 1.2; text-wrap: balance; }}
.section-subtitle, .closing-subtitle {{ margin: 20px 0 0; max-width: 820px; font-size: 24px; line-height: 1.5; }}
.page-footer {{ position: absolute; left: 68px; right: 68px; bottom: 24px; display: flex; justify-content: space-between; color: var(--kd-muted); font-size: 12px; }}
.sr-only {{ position: fixed; width: 1px; height: 1px; padding: 0; margin: -1px; overflow: hidden; clip: rect(0,0,0,0); white-space: nowrap; border: 0; }}
.progress-bar {{ position: fixed; z-index: 21; top: 0; left: 0; width: 0; height: 3px; background: var(--kd-blue); opacity: .72; transition: width .2s ease; }}
.nav-dots {{ position: fixed; z-index: 22; left: 50%; bottom: 10px; display: flex; max-width: calc(100% - 112px); overflow-x: auto; align-items: center; transform: translateX(-50%); scrollbar-width: none; }}
.nav-dots::-webkit-scrollbar {{ display: none; }}
.nav-dot {{ position: relative; flex: 0 0 28px; width: 28px; height: 28px; padding: 0; border: 0; border-radius: 14px; background: transparent; cursor: pointer; }}
.nav-dot::before {{ position: absolute; top: 50%; left: 50%; width: 6px; height: 6px; border-radius: 999px; background: rgba(147,197,253,.62); content: ""; transform: translate(-50%,-50%); transition: width .2s ease, background .2s ease; }}
.nav-dot[aria-current="step"]::before {{ width: 28px; background: var(--kd-blue); }}
.nav-dot:focus-visible {{ outline: 2px solid white; outline-offset: 1px; box-shadow: 0 0 0 4px rgba(42,113,236,.62); }}
.edit-hotzone {{ position: fixed; z-index: 24; top: 0; left: 0; width: 80px; height: 80px; cursor: pointer; }}
.edit-actions {{ position: fixed; z-index: 25; top: 16px; left: 16px; display: flex; gap: 6px; pointer-events: none; }}
.edit-toggle, .edit-save {{ min-height: 34px; padding: 6px 14px; border: 1px solid rgba(42,113,236,.24); border-radius: 17px; color: var(--kd-muted); background: rgba(255,255,255,.92); box-shadow: 0 2px 12px rgba(16,34,63,.12); cursor: pointer; font: 600 12px/1.2 var(--kd-font); opacity: 0; pointer-events: none; transition: opacity .2s ease, background .2s ease, color .2s ease; }}
.edit-toggle.show, body.editing .edit-toggle, body.editing .edit-save {{ opacity: 1; pointer-events: auto; }}
body.editing .edit-toggle {{ color: white; border-color: var(--kd-blue); background: var(--kd-blue); }}
#present-btn, #present-exit {{ position: fixed; z-index: 25; display: grid; width: 44px; height: 44px; padding: 0; place-items: center; border: 1.5px solid rgba(42,113,236,.22); border-radius: 50%; color: rgba(16,34,63,.72); background: rgba(255,255,255,.86); box-shadow: 0 3px 16px rgba(16,34,63,.14); cursor: pointer; font-size: 16px; opacity: 0; pointer-events: none; transition: opacity .2s ease, background .2s ease; }}
#present-btn {{ right: 12px; bottom: 18px; }}
body:hover #present-btn, #present-btn:focus-visible {{ opacity: 1; pointer-events: auto; }}
#present-btn:hover {{ background: white; }}
#present-exit {{ top: 16px; right: 16px; color: white; border-color: rgba(255,255,255,.3); background: rgba(16,34,63,.72); }}
#present-counter {{ display: none; position: fixed; z-index: 25; left: 50%; bottom: 20px; color: rgba(255,255,255,.55); transform: translateX(-50%); font: 600 11px/1 var(--kd-font); }}
body[data-export-progress="false"] .nav-dots, body[data-export-progress="false"] .progress-bar, body[data-export-progress="false"] .edit-hotzone, body[data-export-progress="false"] .edit-actions, body[data-export-progress="false"] #present-btn, body[data-export-progress="false"] #present-exit, body[data-export-progress="false"] #present-counter {{ display: none !important; }}
body.presenting .nav-dots, body.presenting .progress-bar, body.presenting .edit-hotzone, body.presenting .edit-actions, body.presenting #present-btn {{ display: none !important; }}
body.presenting #present-counter {{ display: block; }}
body.presenting.present-controls-visible #present-exit {{ opacity: 1; pointer-events: auto; }}
body.editing .editable {{ outline: 1px dashed rgba(42,113,236,.7); outline-offset: 3px; }}
@media (pointer: coarse), (hover: none) {{
  #present-btn {{ opacity: .68; pointer-events: auto; }}
  .edit-toggle {{ opacity: .68; pointer-events: auto; }}
}}
""".strip()
