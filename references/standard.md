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
legal: true
source_trace: []
```

内容组件可选：`statement`、`bullet-list`、`info-cards`、`metrics`、`comparison`、`process`、`timeline`、`matrix`、`quote`、`image`、`video`、`simple-table`、`icon-grid`、`icon-feature-list`。组件只能出现在内容页；例如 KPI 必须使用内容页的 `metrics`，不能放封面。使用 `image` 或 `video` 前读取 `references/media.md`。

布局可选：`wide`、`two-column`、`grid`、`stacked`、`image-grid`、`image-mosaic`、`media-left`、`media-right`。`two-column` 和 `grid` 至少需要两个同级组件；单个 `info-cards` 中的多张卡片不属于同级组件，外层必须使用 `wide`。图片和视频分别使用 `image`、`video` 组件；布局只决定组合方式。`legal: true` 会在 `closing` 后添加合同固定法律页，不接受自由法律正文。

内容多时增加 slide，保留章节结构；内容少时优先 `wide`，不要制造双栏空位。可参考 `examples/standard-midyear-report.yaml`，其中指标均明确标为示例。

```bash
python3 scripts/generate.py --scenario standard --input input.yaml --output deck.html --report deck.validation.json
python3 scripts/browser_qa.py deck.html --report deck.browser.json --work-dir deck-screenshots
```
