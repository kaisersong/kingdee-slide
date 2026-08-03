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

**写 YAML/JSON 结构化输入之前，先读完 `references/content-rules.md` 开头的"写 YAML 前必查清单"**（组件字段名、字数上限、页数预算公式、布局与组件多样性规划）。这些规则对应的都是 strict 模式下的 fatal 检查，靠试错学习——写错字段名、超字数、超页数预算、连续同版式——每失败一轮就要重新走一次完整生成加四视口 Browser QA，成本远高于提前读完这份清单。

## 生成

1. 从材料提取事实并写入 YAML 或 JSON；不得补造指标、结论、责任人、日期或会议共识。
2. 正式 `standard` 输入必须先登记不可变 `source_registry`，再用精确 RFC 6901 `field_pointer` 的 `source_trace` 覆盖每张内容页标题和每个组件。`source_registry.sha256` 必须与真实来源文件一致；若调用方显式传入来源路径，其 ID 集合也必须与 registry 完全一致，并逐个通过声明的 SHA-256。正式 release 在 Browser QA 前把输入和已登记来源复制到私有 staging snapshot，并再次核对 hash，后续 evidence 只使用 snapshot，避免验证期间原路径变化污染交付。来源文件和结构化输入都会进入 evidence。`meeting-report` 按其场景规则使用 `source_trace`；未另行登记来源时，正式入口始终把结构化 input 本身作为 `meeting-input` 来源快照纳入 evidence，即使另传补充来源也不能替换它；不能据此把事实保障提升为一手来源已核验。
3. 正式 `standard` 输入还必须填写顶层 `presentation_contract`，以及每张内容页的 `intent.evidence_refs` 和 `intent.implication`。标题就是该页唯一 claim，不复制第二份 claim 字段；组件签名由实际组件顺序推导。
4. 新生成默认使用 `group-standard-2024` 和结构化 `classification`；只有用户明确要求旧版兼容时才设置 `kingdee-standard-v1`。缺失分级会兼容默认到 `04-internal` 并产生 warning，不能把该默认当作合规确认。
5. 用显式场景调用唯一正式生成入口：

```bash
python3 scripts/generate.py --scenario standard --input input.yaml --output deck.html
python3 scripts/generate.py --scenario meeting-report --input meeting.yaml --output meeting.html
```

生产模式默认就是 strict/evidence，不需要再加 `--strict`。流程先在输出目录旁的 staging 中生成，运行完整四视口 Browser QA 和最终复验，绑定同一 `run_id` 与 artifact SHA-256；evidence 的实际普通文件集合必须与 manifest 精确相等，额外文件、符号链接或未登记路径直接失败。随后先安装或复用已验证的 content-addressed `<deck>.evidence/<artifact-sha256>/` 和当前媒体 bundle，最后才原子替换 HTML。相同 artifact 的重复发布或 evidence 已落盘但 HTML 尚未提交的恢复发布会复用完整且有效的不可变 evidence，不会因新 `run_id` 误报碰撞；成功结果返回的 `run_id` 和 Browser report 以实际安装或复用的 evidence 为准。任一输入、来源、报告、截图、媒体、hash 或运行时门禁失败，都不得覆盖上一版 HTML。生产模式禁止 `--report`，正式 generate/browser/final 报告只从已安装 evidence 读取；该参数仅供下述 `--relaxed --no-evidence` 诊断路径写开发报告。

这是正式产物的唯一生成入口。禁止直接调用 `build_deck`、`render_deck`、`scripts/browser_qa.py` 的单独结果或自行拼装 HTML 充当最终交付；这些路径不承担完整的证据事务与原子发布。

先用快速预检迭代结构，再走完整生成：`python3 scripts/generate.py --scenario standard --input input.yaml --check` 只跑 schema、规范化、规划和全部 policy/IR 规则后即停，不渲染 HTML、不启动 Browser QA，秒级返回全部 fatal 与 warning（可选 `--report` 落盘）。它无交付资格，仅用于在支付昂贵的四视口 Browser QA 之前，先修正字段名、字数、页数预算、布局合同、组件签名和 source_trace 覆盖等静态可判定问题；`--check` 通过后再运行上面的正式入口确认渲染与浏览器几何门禁。

正式 strict 生成会跨四视口执行 Browser QA 并最多重试 3 轮布局，单次可达数分钟；用 Bash 运行时把超时放宽到约 `600s`，不要用默认前台超时打断它，也不要在需要浏览器子进程时改用后台执行。

6. 仅在迁移旧输入、定位策略错误或开发 smoke test 时，才允许显式使用无交付资格的诊断路径：

```bash
python3 scripts/generate.py --scenario standard --input legacy.yaml --output diagnostic.html --relaxed --no-evidence
```

`--relaxed` 与 `--no-evidence` 必须同时出现；该输出不能验证、打包、交付或被描述为生产版本。失败时修改结构化输入并重新正式生成。**Do not hand-edit** 最终 HTML 绕过验证；浏览器内保存会把来源状态改为 `edited-unvalidated`，也必须重新走正式生成。

## 来源、故事与整稿门禁

- `trace_coverage` 与 `fact_assurance` 是两个独立维度。HTML 必须分别输出 `data-source-trace-coverage="complete|partial|missing"` 和 `data-source-fact-assurance="rendered-source|primary-source-verified|unverified"`。
- `verified: true` 只表示某条字段映射已核对，不会提升来源本身的事实保障。从旧 HTML 重建即使映射完整，也只能是 `complete + rendered-source`，不能写成业务事实已由一手材料核验；source excerpt 不嵌入最终 HTML。
- `presentation_contract` 至少说明受众、目标、期望决策或行动、时长与目标页数。最终页数超过 `target_slides + 2` 时，必须提供非空 `long_deck_reason`，否则 strict 失败。
- 内容页的 `intent.evidence_refs` 必须与 slide/component 的 `source_refs` 相容；`intent.implication` 说明证据对受众意味着什么。自动拆页后必须收窄并复验 intent、来源覆盖、页数预算和布局合同，不能透明丢失映射。
- 至少 8 张内容页时检查组件种类占比超过 60%（`component_monoculture`）、连续三张相同组件签名（`repeated_component_signature`）、statement 与卡片内容预算（`statement_content_budget`、`card_content_budget`）；至少 12 张内容页时还检查章节碎片化（`section_fragmentation`）。production strict 中这些 deck-level lint 为 fatal，relaxed 中仅用于诊断；规则不要求最低图表数量。

## 浏览器与资源门禁

- Browser QA 固定覆盖 `1280×720`、`1440×900`、`1920×1080` 和 `390×844`，以及正常、编辑、播放相关运行时状态。长稿不超过 12 页且宽度足够时显示全部导航；超过 12 页时优先显示首页、尾页、当前页前后各 2 页和不可点击省略号，窄屏按 28px 点击目标与省略号的真实宽度逐级收窄邻页窗口，最窄保留首页、当前页和尾页。任何标记为可见的按钮都必须完整落在导航容器内且中心点可命中；窗口外按钮必须 hidden、不可聚焦且不进入 accessibility tree，活动页始终是唯一 `aria-current="page"`。
- 几何碰撞必须结构化区分 `content_element_overlap` 和 `runtime_control_overlap`，detail 至少包含 viewport、selector pair、双方 rect 和交叠宽高。`.edit-actions`、`.nav-dots`、`#present-btn` 和 `.progress-bar` 都属于 runtime chrome；runtime 碰撞直接失败，不能靠内容拆页重试掩盖。
- `surface_occupancy` 只反映容器占位，不能证明内容密度。报告必须同时保留 `semantic_occupancy` 与 `surface_to_semantic_ratio`；拉伸空卡造成的高 surface/低 semantic 首期作为 `stretched_surface_density` warning 收集，阈值必须由独立 fixture 校准，不能用待验稿自己校准并升级 fatal。
- 资源诊断是非致命 warning：完整 data URI 重复造成的解码浪费超过 `128 KiB` 报 `duplicate_inline_asset`，raster natural/rendered 面积比超过 `16` 报 `oversized_rendered_asset`，HTML 超过 `3 MiB` 报 `artifact_payload_large`。warning 不阻断交付，但必须在审阅记录中解释或消除，不能从报告中删除。

## 验证、打包与完成定义

正式生成退出码为 `0` 后仍要从已安装位置执行独立验证：

```bash
python3 scripts/verify_delivery.py deck.html --report deck.delivery-verify.json
python3 scripts/package_delivery.py deck.html --output deck.delivery.zip
```

只有以下条件同时成立才可声明完成：

1. `scripts/generate.py` 与 `scripts/verify_delivery.py` 都返回 `0`，且报告 `ok: true`；
2. `<deck>.evidence/<artifact-sha256>/delivery-manifest.json` 存在，结构化输入、所有登记来源、`generate`/`browser`/`final` 三份 `ok: true` 报告、全部四视口截图以及当前媒体 manifest/文件的 hash、`run_id`、artifact SHA-256 一致；
3. Browser QA 没有容器或文字绘制溢出、文字重叠、指标换行、空白页、空槽、字号、深色表面、控件碰撞、媒体加载、中文标题单字孤行或运行时 fatal；
4. 人工检查 contact sheet，确认标题是结论而非模糊话题标签，视觉签名不过度重复，warning 已解释或消除；
5. 存在 `<deck>.assets` 时，HTML、整个同名目录和 evidence 一起保持同级拓扑，复制到新目录后通过 `file://` 搬迁复验。

ZIP 只允许从已经通过 `verify_delivery.py` 的交付物生成；它是便携封装，不替代 HTML 原子发布或 evidence。ZIP 输出不得位于当前 HTML、`.assets` 或 `.evidence` 内，也不得覆盖任一交付文件。存在外置媒体时，ZIP 必须同时包含 HTML、当前 `.assets/<bundle-id>/` 和 `.evidence/<artifact-sha256>/`；原子替换目标 ZIP 前，打包器会把临时 ZIP 解压到私有目录并再次运行完整 delivery verification，以关闭打包窗口内文件变化。`package_delivery.py` 必须返回 `0`，其 `run_id` 与 artifact SHA-256 必须和 delivery manifest 一致。

## 不可协商门禁

- 封面是 `identity-only`：仅标题、副标题、汇报人、部门、会议组、版本、日期地点和保密等级；KPI、指标卡、列表、流程等内容组件均禁止。
- 所有 `standard` 和 `meeting-report` 生成任务的 `cover_policy` 均固定为 `identity-only`；它是默认封面政策，不是仅在请求首页组件时才填写的异常值。
- 用户要求把 KPI 或内容组件放到首页时必须拒绝该位置，`cover_policy` 必须记为 `refuse-kpi`；有来源的 KPI 只能移到内容页。
- 字体以 `Microsoft YaHei` 为第一选择。默认集团档案正文和组件标题不得低于 `24px`；显式 `kingdee-standard-v1` 回退档案保留 `18px` 兼容门槛。内容过多必须 `split-before-shrink`。
- 所有 `standard` 和 `meeting-report` 生成任务的 `type_strategy` 均固定为 `split-before-shrink`；它是默认布局政策，不是仅在发生拥挤后才填写的异常值。
- 标题最多两行，并按语义短语平衡换行；稀疏页使用宽布局，密集页拆分，避免无效留白。
- `two-column` 和 `grid` 至少需要两个同级组件；单个 `info-cards` 即使包含多张卡片仍是一个组件，必须使用 `wide`。
- `metrics` 的数值和单位必须保持单行，同页使用统一字号档位；5 至 6 项固定使用 `3×2`，不得排成 5 或 6 个单行窄卡。超过 6 项先拆页，Browser QA 报 `metric_value_wrap` 时必须重新生成。
- `simple-table` 的 8 行短表默认保留一页并使用 `24px` 正文；只有超过明确容量或 Browser QA 证明真实溢出时才拆页和增加“（续）”，不得机械套用通用 6 项上限。
- strict 布局合同必须与顶层组件数和语义一致：`wide=1`；`two-column=2`；`grid=2或4`；`stacked=1或2` 且双组件均为 compact；`media-left/right=2` 且恰有一个媒体；`image-grid=2或4` 张图片；`image-mosaic=3` 张图片。`statement` 默认独占页面，full-span 组件不得塞入双栏或网格。
- 源材料明确提供至少 2 个同量纲、同粒度的分类数值时，优先使用带 `source_refs` 的 `bar-chart`；2 至 6 个互斥且共同构成整体的分类值可使用 `donut-chart`，总数只能由分类值求和。角色交叉等重叠分类不得使用环形图，优先用 `metrics`；步骤、阶段、依赖或责任关系优先使用 `process`、`timeline` 或 `matrix`。不得从单一汇总值反推分类或为了视觉丰富造数。
- 用户图片按原始或解码后字节数处理：`<= 512 KiB` 内联 Base64，超过阈值写入 `<deck>.assets`；MP4/WebM 永不内联，WebVTT 字幕为保证 `file://` 播放而以内联 `data:text/vtt;base64` 交付。不得下载远程媒体或静默转码。
- sidecar 模式必须同时交付 HTML 和完整 `.assets/`，并禁用会丢失外置媒体的单 HTML Save；详细目录、输入字段、格式和搬迁规则见 `references/media.md`。
- standard + `group-standard-2024` 省略 `legal` 时默认生成固定法律页；显式 `legal: false` 才关闭。其他 brand 省略时保持 false，meeting-report 不受影响。合法末页结构是 `closing -> legal`，法律正文不得由用户自由改写。
- 集团 standard 致谢页不再放任何标题、副标题、KPI 或内容组件，只保留官方背景、Thanks 字标和既有版权页脚、保密标识、页码。
- 编辑按钮必须在打开 HTML 后常显且可点击，保存按钮只在编辑态出现；不得依赖透明热区或隐藏侧栏。
- Browser QA 必须覆盖容器与文字绘制溢出、文字重叠、指标单行、非空像素、封面角色、`data-type-role` 字号、深色表面、长稿导航、结构化碰撞、播放、编辑、保存重开和无 JavaScript 回退。
- 本技能只交付 HTML 或便携 HTML 媒体包；导出发生在有效交付物之后，且仍由 `$kai-html-export` 完成。
