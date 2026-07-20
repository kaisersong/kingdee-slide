---
name: kingdee-slide
description: Use when users request standard Kingdee/金蝶 business presentations, Kingdee-branded reports, or meeting reports for conferences, group discussions, conclusions, and closing summaries.
---

# Kingdee Slide

从用户材料生成经过品牌、结构和浏览器门禁的可播放、可编辑、离线 HTML 演示。无外置媒体时交付单文件；存在大图片或视频时交付 HTML 与同名 `<deck>.assets` 目录。命令均从本技能目录执行。

## 路由

所有实际生成请求的技能入口记为 route `kingdee-slide`；`standard` 和 `meeting-report` 只写入场景字段。

1. 只把已有 HTML 导出为 PPTX、PNG 或 PDF：停止本流程，调用独立的 `$kai-html-export`，路由记为 `kai-html-export`。
2. 用户要求先发布到 plugins：路由记为 `defer-plugins`；本地真实用户验证前不得发布或修改 plugins。
3. 请求含会议、议题、讨论、共识、分组汇报、闭幕或会议结论：选择 `meeting-report`。
4. 其他金蝶述职、方案、产品、经营分析和正式业务汇报：选择 `standard`。

读取 `references/brand-standard.md` 和 `references/content-rules.md`，再只读取所选场景的 `references/standard.md` 或 `references/meeting-report.md`。材料包含图片、视频、海报或字幕时，还要读取 `references/media.md`。仅在新增场景时读取 `references/scenario-authoring.md`。

## 生成

1. 从材料提取事实并写入 YAML 或 JSON；不得补造指标、结论、责任人、日期或会议共识。
2. 新生成默认使用 `group-standard-2024` 和结构化 `classification`；只有用户明确要求旧版兼容时才设置 `kingdee-standard-v1`。缺失分级会兼容默认到 `04-internal` 并产生 warning，不能把该默认当作合规确认。
3. 用显式场景调用唯一生成入口：

```bash
python3 scripts/generate.py --scenario standard --input input.yaml --output deck.html --report deck.validation.json
python3 scripts/generate.py --scenario meeting-report --input meeting.yaml --output meeting.html --report meeting.validation.json
```

这是正式产物的唯一生成入口。禁止直接调用 `build_deck`、`render_deck` 或自行拼装最终 HTML；这些低层 API 不承担完整的浏览器门禁与原子发布。命令退出码为 `0` 且报告为 `ok: true` 后，产物才存在交付资格。

4. 保留可审计的四视口浏览器报告：

```bash
python3 scripts/browser_qa.py deck.html --report deck.browser.json --work-dir deck-screenshots
```

5. 只有验证报告与浏览器报告均为 `ok: true` 才交付。存在 `<deck>.assets` 时，HTML、整个同名目录和两份报告是一个交付单元；复制到新目录后还要保持名称与同级拓扑执行一次 `file://` 搬迁验证。失败时修改结构化输入并重新生成。**Do not hand-edit** 最终 HTML 绕过验证。

## 不可协商门禁

- 封面是 `identity-only`：仅标题、副标题、汇报人、部门、会议组、版本、日期地点和保密等级；KPI、指标卡、列表、流程等内容组件均禁止。
- 所有 `standard` 和 `meeting-report` 生成任务的 `cover_policy` 均固定为 `identity-only`；它是默认封面政策，不是仅在请求首页组件时才填写的异常值。
- 用户要求把 KPI 或内容组件放到首页时必须拒绝该位置，`cover_policy` 必须记为 `refuse-kpi`；有来源的 KPI 只能移到内容页。
- 字体以 `Microsoft YaHei` 为第一选择。默认集团档案正文和组件标题不得低于 `24px`；显式 `kingdee-standard-v1` 回退档案保留 `18px` 兼容门槛。内容过多必须 `split-before-shrink`。
- 所有 `standard` 和 `meeting-report` 生成任务的 `type_strategy` 均固定为 `split-before-shrink`；它是默认布局政策，不是仅在发生拥挤后才填写的异常值。
- 标题最多两行，并按语义短语平衡换行；稀疏页使用宽布局，密集页拆分，避免无效留白。
- `two-column` 和 `grid` 至少需要两个同级组件；单个 `info-cards` 即使包含多张卡片仍是一个组件，必须使用 `wide`。
- 用户图片按原始或解码后字节数处理：`<= 512 KiB` 内联 Base64，超过阈值写入 `<deck>.assets`；MP4/WebM 永不内联，WebVTT 字幕为保证 `file://` 播放而以内联 `data:text/vtt;base64` 交付。不得下载远程媒体或静默转码。
- sidecar 模式必须同时交付 HTML 和完整 `.assets/`，并禁用会丢失外置媒体的单 HTML Save；详细目录、输入字段、格式和搬迁规则见 `references/media.md`。
- `legal: true` 只在 standard 中显式启用固定法律页；合法末页结构是 `closing -> legal`，法律正文不得由用户自由改写。
- Browser QA 必须覆盖溢出、重叠、非空像素、封面角色、`data-type-role` 字号、深色表面、导航、播放、编辑和无 JavaScript 回退。
- 本技能只交付 HTML 或便携 HTML 媒体包；导出发生在有效交付物之后，且仍由 `$kai-html-export` 完成。
