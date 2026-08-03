# 内容与来源纪律

## 写 YAML 前必查清单

**先读完这份清单再动笔写结构化输入，不要靠 strict 生成报错来试错学习门禁**——每条规则都对应一个 fatal 检查，写错要重新走一次完整生成 + 四视口 Browser QA，单轮成本很高。

写完结构化输入后、正式生成前，先跑一次快速预检定位静态错误：`python3 scripts/generate.py --scenario standard --input input.yaml --check`。它只做 schema、规范化、规划和全部 policy/IR 规则校验后即停，不渲染 HTML、不启动 Browser QA，秒级返回本清单覆盖的绝大多数 fatal（字段名、字数、页数预算、布局合同、组件签名、source_trace 覆盖等）。反复用 `--check` 迭代到 `ok: true`，再走正式生成，只留下必须靠浏览器渲染才能发现的问题（如中文标题孤行、指标数值溢出）。`--check` 无交付资格，不能替代正式生成。

### 组件字段名（照抄，不要按直觉猜）

| kind | 必须字段 | 常见错误 |
|---|---|---|
| `statement` | `text`（可选 `emphasis`） | 不是 `body` |
| `info-cards` | `items`（每项 `title` + `text`，可选 `description`） | 不是 `cards` |
| `metrics` | `items`（每项 `value` + `label`） | — |
| `bar-chart` | `items`（每项 `label`+`value`，可选 `display`），顶层还需 `source_refs` | — |
| `donut-chart` | 同 `bar-chart`，可选 `total_label` | — |
| `comparison` | `items`（每项 `title`+`text`） | — |
| `process` | `steps`（每项 `title`+`text`） | 不是 `items` |
| `timeline` | `items`（每项 `title`+`text`） | 不是 `steps`；和 `process` 恰好反过来 |
| `matrix` | `items`/`rows`/`columns` | — |
| `quote` | `text`（可选 `attribution`） | — |
| `icon-grid` | `items`（每项 `icon`+`title`，`title` 去首尾空白后 ≤ 16 字符） | `icon` 必须是集团图标目录里的合法 id；这条 16 字符限制是 `icon-grid` 专属检查，和下面 `info-cards` 的字数上限是两套独立规则，不要混用 |
| `icon-feature-list` | `items`（每项 `icon`+`title`+`text`） | `icon` 同上，且这三个字段全部必填 |
| `simple-table` | `columns`+`rows` | — |
| `image` | `asset`/`src`/`file` 三者恰好给一个 | — |
| `video` | `file`（必填），可选 `poster_file`/`captions_file` | — |

不确定就去看 `kingdee_slide/ir.py` 里的 `COMPONENT_FIELDS` 和 `kingdee_slide/scenarios/standard/schema.json`，这两处是唯一的字段真相来源，比记忆或猜测可靠。

### 字数上限（超过直接 fatal，不是建议）

- `statement.text` ≤ 70 个字符。
- `info-cards` 每项 `title` ≤ 16 个字符。
- `info-cards` 每项 `text`/`description` ≤ 60 个字符。
- 计数规则（`_equivalent_text_length`）：去除全部空白字符后按字符数计数，中英文不区分权重，一个汉字和一个字母都算 1。
- 超限不要硬编，先精简措辞；实在压不下去就拆页，不要指望"先生成再看报错再改"。

### 页数预算：写 sections 前先算一遍

总页数 = `1`（封面） + `1`（目录，仅当 `sections` 数量 ≥ 2 时才有） + `章节数`（每个 section 自动加 1 张分节页） + `内容页总数`（跨所有 section 累加，`_split_spec` 自动拆页后可能比你写的条目更多） + `1`（致谢） + `1`（法律声明，`group-standard-2024` 默认开启，除非显式 `legal: false`）。

写完 `presentation_contract.target_slides` 之后，先用这个公式倒推草稿的章节数和每章内容页数，而不是先把材料全部塞进 sections 再让 strict 报 `slide_budget_exceeded`（超出 `target_slides + 2` 才会 fatal，但预留量很小）。如果确实需要超出，提前想好非空的 `long_deck_reason`，不要等报错才补。

### 布局与组件多样性：写之前先规划序列，别写完再补救

- **连续 3 张内容页不能是同一种版式骨架**：判定标准是 `(content-area 布局模式, 组件家族)`，不是组件 kind 是否字面相同——`info-cards`（wide）→`process`（wide）→`process`（wide）一样会触发 `repeated_component_signature`，因为三张都是"wide + 单组件、无对比"这同一个骨架。写 sections 前先在纸面上排一遍每张内容页的 `layout` 序列（`wide`/`two-column`/`grid`/...），确保任意连续 3 张不同时满足"同布局 + 单组件"。
- **内容页 ≥ 8 张时，任何单一组件 kind 占比不能超过 60%**（`component_monoculture`）。规划阶段就混用 `info-cards`/`metrics`/`process`/`comparison`/`bar-chart` 等，不要图省事全用同一种。
- 上面两条规则都只在内容页 ≥ 8 张时才启用检查（同一个阈值），短稿不受影响，但长稿几乎必然触发，规划时按此假设。

### 无法靠读文档提前避免、只能靠浏览器渲染发现的问题

- 中文标题末行只剩一个汉字（`cjk_heading_widow`）——语义分词换行在字符层面很难静态预测，写标题时尽量避免"办公室""选择权"这类完整词语被拆到两行，但最终仍需跑一次生成 + Browser QA 才能确认。这是唯一预期需要靠实际生成来验证、而非提前读文档就能完全避免的一类问题。

## 事实边界

- 只使用用户材料和明确标注的示例数据，不推测真实指标、增长率、金额、责任人、日期、风险或会议决策。
- 可以压缩、归纳和重排原文，但不得把建议改写成已达成共识，也不得把目标改写成实际结果。
- 缺少关键内容时先向用户索取；技术烟雾测试可使用 `examples/`，但必须说明示例不代表用户事实。

## 来源追溯

正式 standard 交付先在顶层登记不可变来源：

```yaml
source_registry:
  - id: source-doc
    kind: rendered-source
    file_name: sources/source.html
    sha256: 64位小写SHA-256
    assurance: rendered-source
```

`file_name` 相对输入文件所在目录解析，允许安全子目录；禁止绝对路径、盘符、
`~`、反斜杠、空路径段以及 `.` / `..` 路径段。

需要追溯的内容在顶层写 `source_trace`。strict standard 每条至少包含：

```yaml
- id: src-001
  field_path: sections[0].slides[0].components[0].data.text
  field_pointer: /sections/0/slides/0/components/0/data/text
  source_excerpt: 原材料中的对应片段
  transform: copy
  verified: true
  source_id: source-doc
  locator: {page: 1}
```

允许变换是 `copy`、`dedupe`、`merge` 和 `summarize`。`source_refs` 引用 trace ID。内容页标题和每个组件都要覆盖；JSON Pointer 必须指向标题、组件数据叶子，或组件数据中的一个明确集合字段（如 `data/items`），不能用整张 slide 的根路径充数。`verified: true` 只表示映射被核对，不能提升 `source_registry.assurance`；未被材料支持的内容不得通过自报 verified 绕过审计。

## 信息结构

- 一页表达一个主要判断；标题写结论，不写模糊主题标签。
- 每张内容页填写 `intent.evidence_refs` 与 `intent.implication`；title 本身就是唯一 claim，不复制第二份 claim 文本，也不手填可从组件推导的 visual signature。
- 标题先精简到最多两行，再考虑拆页。不得插入无语义的强制换行，也不得让单个主题占三行。
- 稀疏内容扩大字号并使用宽布局；密集内容执行 `split-before-shrink`。
- 外层栅格按同级组件数量选择，不按组件内部的卡片、指标或列表项数量选择；只有一个同级组件时使用 `wide`。
- 新生成默认使用 `group-standard-2024`：正文和组件标题下限为 `24px`。只有显式 `kingdee-standard-v1` 才保留 `18px` 兼容下限。
- 封面、章节页和尾页不承载 KPI 或其他内容组件。
- `metrics` 同页数值使用统一字号，数字与单位保持单行。1 至 3 项使用 1、2、3 列，4 项使用 `2×2`，5 至 6 项使用 `3×2`；超过 6 项先拆页，不得用单行 6 列压窄指标卡。
- `simple-table` 的 8 行短表保持一页，正文仍为 `24px`；只有超过 8 行或 Browser QA 证明真实溢出时才拆分并增加“（续）”。

## 分析视觉

- 源材料明确提供至少 2 个同量纲、同粒度的分类数值时，优先使用 `bar-chart`。2 至 6 个互斥、无遗漏且共同构成整体的分类值可使用 `donut-chart`，中心总数必须由分项求和，不能单独输入。角色交叉等重叠分类不得使用环形图，优先使用 `metrics`。
- 每个 `bar-chart` 或 `donut-chart` 都必须填写 `source_refs`，并回溯到覆盖所有图表值的 `source_trace`。环形图全部为零时显示中性圆环和“全部为 0”，不得伪造最小扇区。
- 金额、数量、比例等不同单位不得放入同一比较图；单一汇总值不能被扩写为不存在的分类分布。
- 明确的步骤、阶段、依赖或责任关系可使用 `process`、`timeline` 或 `matrix`。不得为了增加图形数量虚构关系。
- 材料没有可视化证据时允许使用文字，不以强制作图或造数消除提示。

## 尾页与编辑

- `group-standard-2024` 的 standard 致谢页只保留官方背景、Thanks 字标、版权页脚、保密标识和页码；致谢页不再放内容。
- 需要随讲保留但不应占据可见页面的综合结论写入 `closing.notes`，并通过 `closing.source_refs` 关联来源；notes 不得被渲染成致谢页正文。
- 编辑按钮打开 HTML 后常显，保存按钮只在编辑态出现。两者不得遮挡可见文字或其他交互控件。浏览器内保存会把来源状态改为 `edited-unvalidated`；编辑后的文件必须重新走正式生成/复验，不能沿用原 evidence。

## 人工视觉验收

机械门禁通过后仍要逐页检查以下问题：

- 视觉分组应对应客户、案例、单位或因果关系；不能只因同在一页就混入一组卡片或指标。
- 中文标题按语义短语换行，避免把“办公”“选择”“优势”等完整词语拆开，也避免末行只剩一个汉字。
- 检查页边距、列间距、卡片基线、指标归属和上下留白；数值与标签必须一眼看出所属案例。
- 连续页面不能只是重复同一种拉伸表面；组件表达必须与页面主张相符，例如行动变化使用 process，不把非数值判断伪装成 metric。
- 来源覆盖完整只证明“可追溯”，不等于内容就适合演示；仍要复核断言强度、归因、合并关系、单位和对受众的价值。
- `390×844` 视口用于验证画框、控件、聚焦与无裁切；当前 16:9 页面保持等比缩放，不代表已经提供原生移动端阅读排版。

## 交付证据

结构化输入、不可变来源、最终 HTML、可选同名 `.assets/`、三份验证报告、完整 Browser QA 与截图属于同一交付证据。正式生成在 Browser QA 前先把输入与来源固化为 staging snapshot；完成校验后，把当前 media bundle 的 manifest 与每个文件也写入 delivery manifest 并绑定 hash、run id 和 artifact SHA-256。evidence 的实际文件集合必须与 manifest 精确相等，不接受额外文件或符号链接；随后安装或复用 content-addressed `deck.evidence/<artifact-sha256>/` 与媒体 bundle，最后才原子替换 HTML。任何报告、截图、来源、媒体、hash 或 run id 失败都不能覆盖上一版 HTML。

只有 `scripts/verify_delivery.py deck.html` 返回 `0`，且四个视口均无容器或文字绘制溢出、文字重叠、指标换行、空白页、空网格、字号角色、深色表面、控件碰撞或媒体加载违规，才可声明完成。含 sidecar 的交付物还必须把 HTML、`.assets` 和 `.evidence` 整体复制到新目录并从 `file://` 复验。ZIP 只是已验证交付物的可搬迁封装，不能替代 HTML 发布事务；打包输出不能位于这三部分内部，临时 ZIP 必须解压后再次通过交付验证，才可原子替换最终 ZIP。
