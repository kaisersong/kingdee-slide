# Standard 场景

适用于述职、方案、产品、经营分析和正式业务汇报。正式生成默认走 strict/evidence 路径；输入至少包含 `metadata.title`、一个非空 `sections`、`presentation_contract`、`source_registry` 和可完整覆盖内容页的 `source_trace`。旧输入只允许通过显式 `--relaxed --no-evidence` 作开发诊断。

```yaml
metadata:
  brand_profile: group-standard-2024
  title: 汇报标题
  subtitle: 副标题
  speaker: 汇报人
  department: 部门
  date_location: 日期地点
  classification: 04-internal
presentation_contract:
  audience: 企业管理者
  objective: 解释材料中的关键判断
  decision_or_action: 形成后续决策依据
  duration_minutes: 20
  target_slides: 12
  long_deck_reason: ""
source_registry:
  - id: source-doc
    kind: rendered-source
    file_name: sources/source.html
    sha256: 64位小写SHA-256
    assurance: rendered-source
sections:
  - title: 章节标题
    slides:
      - title: 结论式内容页标题
        layout: wide
        intent:
          evidence_refs: [src-title, src-body]
          implication: 该事实对受众意味着什么
        components:
          - kind: statement
            data:
              text: 有材料依据的正文
            source_refs: [src-body]
        source_refs: [src-title, src-body]
closing:
  title: 谢谢
# group-standard-2024 省略 legal 时默认生成固定法律页
source_trace:
  - id: src-title
    field_path: sections[0].slides[0].title
    field_pointer: /sections/0/slides/0/title
    source_excerpt: 原材料中的标题依据
    transform: summarize
    verified: true
    source_id: source-doc
    locator: {page: 1}
  - id: src-body
    field_path: sections[0].slides[0].components[0].data.text
    field_pointer: /sections/0/slides/0/components/0/data/text
    source_excerpt: 原材料中的正文依据
    transform: copy
    verified: true
    source_id: source-doc
    locator: {page: 1}
```

`source_registry.file_name` 是相对于输入文件目录的安全相对路径，可以包含
`sources/` 等子目录。不得使用绝对路径、Windows 盘符、`~`、反斜杠、空路径段，
也不得包含 `.` 或 `..` 路径段。

`verified: true` 只表示该映射已由生成流程核对；最终 HTML 另行输出：

- `data-source-trace-coverage="complete|partial|missing"`
- `data-source-fact-assurance="rendered-source|primary-source-verified|unverified"`

从旧 HTML 重建即使覆盖完整，也只能是 `complete + rendered-source`，不得写成业务事实已核验。

内容组件可选：`statement`、`bullet-list`、`info-cards`、`metrics`、`bar-chart`、`donut-chart`、`comparison`、`process`、`timeline`、`matrix`、`quote`、`image`、`video`、`simple-table`、`icon-grid`、`icon-feature-list`。组件只能出现在内容页；例如 KPI 必须使用内容页的 `metrics`，不能放封面。使用 `image` 或 `video` 前读取 `references/media.md`。

有真实同量纲分类值时，可使用最小横向条形图：

```yaml
- kind: bar-chart
  data:
    unit: 家
    items:
      - label: ISV伙伴
        value: 18
        display: 18家
      - label: 渠道伙伴
        value: 12
        display: 12家
  source_refs: [src-partner-types]
```

`bar-chart` 需要 2 至 8 项有限非负数，并必须有 `source_refs`。全部为零时显示“全部为 0”，不会伪造最小条形。不能从一个总数推导不存在的分类。`metrics` 的 5 至 6 项固定为 `3×2` 且数值和单位不换行；8 行 `simple-table` 保持单页，只有真实溢出才生成“（续）”。

互斥分类共同构成一个整体时，可使用环形图：

```yaml
- kind: donut-chart
  data:
    total_label: 伙伴总数
    unit: 家
    items:
      - label: 全额收款
        value: 8
      - label: 部分收款
        value: 3
      - label: 低于50%
        value: 19
  source_refs: [src-collection]
```

`donut-chart` 需要 2 至 6 项有限非负数并必须有 `source_refs`，中心总数由分项自动求和。分类必须互斥且覆盖整体；角色交叉等重叠分类不得使用环形图，改用 `metrics`。全部为零时显示中性圆环和“全部为 0”，不会伪造扇区。

布局可选：`wide`、`two-column`、`grid`、`stacked`、`image-grid`、`image-mosaic`、`media-left`、`media-right`。strict 合同：

`two-column` 和 `grid` 至少需要两个同级组件；组件内部的卡片或指标不计作外层同级组件。

- `wide`：恰好 1 个顶层组件；
- `two-column`：恰好 2 个，不得嵌套 `comparison`、`process`、`timeline`、`matrix`、表格、图表或图标列表等 full-span 组件；
- `grid`：恰好 2 或 4 个，同样不得嵌套 full-span 组件；
- `stacked`：1 或 2 个；两个时都必须是 compact；
- `media-left/right`：恰好 2 个，其中恰好 1 个是 `image` 或 `video`；
- `image-grid`：2 或 4 个 `image`；
- `image-mosaic`：恰好 3 个 `image`。

`statement` 默认独占页面，不能再承担“导语 + 主组件 + 总结”的包装角色。单个 `info-cards` 中的多张卡片不属于同级组件，外层必须使用 `wide`。图片和视频分别使用 `image`、`video` 组件；布局只决定组合方式。standard + `group-standard-2024` 省略 `legal` 时会在 `closing` 后添加合同固定法律页；显式 `legal: false` 可关闭，其他 brand 省略时不生成。法律正文不接受自由改写。集团 standard 致谢页不承载可见内容，只保留官方背景、Thanks、版权页脚、保密标识和页码；需要保留的综合结论写入 `closing.notes`，并用 `closing.source_refs` 连接来源。

内容多时增加 slide，保留章节结构；内容少时优先 `wide`，不要制造双栏空位。至少 8 张内容页时会检查组件占比超过 60% 和连续三张相同组件签名；至少 12 张内容页时，每章少于 3 张内容页会被视为章节碎片化。`statement` 正文上限 70 个去空白字符，卡片标题上限 16、正文上限 60；超出时先重写或拆页。规则不设置图表配额，材料没有视觉证据时允许使用文字。

可参考 `examples/standard-midyear-report.yaml`，其中指标均明确标为示例，且使用 `unverified` 事实保障级别。

```bash
python3 scripts/generate.py --scenario standard --input input.yaml --check
python3 scripts/generate.py --scenario standard --input input.yaml --output deck.html
python3 scripts/verify_delivery.py deck.html
python3 scripts/package_delivery.py deck.html --output deck.delivery.zip
```

`--check` 只做 schema、规范化、规划和全部 policy/IR 规则校验后即停，不渲染也不跑 Browser QA，秒级返回；先用它把静态 fatal 迭代干净，再运行下面的正式生成。该预检无交付资格。

正式生成会自动保留完整四视口 Browser QA、三份报告、来源文件和截图到 `deck.evidence/<artifact-sha256>/`；存在外置媒体时，delivery manifest 同时绑定当前 `.assets/<bundle-id>/` 的 manifest 与全部文件，便携 ZIP 也会携带 HTML、`.assets` 和 `.evidence`。如只需诊断旧输入：

```bash
python3 scripts/generate.py --scenario standard --input legacy.yaml --output legacy.html --relaxed --no-evidence
```

该兼容输出没有交付资格。
