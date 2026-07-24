# Standard 场景

适用于述职、方案、产品、经营分析和正式业务汇报。输入至少包含 `metadata.title` 和一个非空 `sections`。

```yaml
metadata:
  brand_profile: group-standard-2024
  title: 汇报标题
  subtitle: 副标题
  speaker: 汇报人
  department: 部门
  date_location: 日期地点
  classification: 04-internal
sections:
  - title: 章节标题
    slides:
      - title: 结论式内容页标题
        layout: wide
        components:
          - kind: statement
            data:
              text: 有材料依据的正文
        source_refs: [src-001]
closing:
  title: 谢谢
# group-standard-2024 省略 legal 时默认生成固定法律页
source_trace: []
```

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

布局可选：`wide`、`two-column`、`grid`、`stacked`、`image-grid`、`image-mosaic`、`media-left`、`media-right`。`two-column` 和 `grid` 至少需要两个同级组件；单个 `info-cards` 中的多张卡片不属于同级组件，外层必须使用 `wide`。图片和视频分别使用 `image`、`video` 组件；布局只决定组合方式。standard + `group-standard-2024` 省略 `legal` 时会在 `closing` 后添加合同固定法律页；显式 `legal: false` 可关闭，其他 brand 省略时不生成。法律正文不接受自由改写。集团 standard 致谢页不承载内容，只保留官方背景、Thanks、版权页脚、保密标识和页码。

内容多时增加 slide，保留章节结构；内容少时优先 `wide`，不要制造双栏空位。可参考 `examples/standard-midyear-report.yaml`，其中指标均明确标为示例。

```bash
python3 scripts/generate.py --scenario standard --input input.yaml --output deck.html --report deck.validation.json
python3 scripts/browser_qa.py deck.html --report deck.browser.json --work-dir deck-screenshots
```
