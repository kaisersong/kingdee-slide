# Standard 场景

适用于述职、方案、产品、经营分析和正式业务汇报。输入至少包含 `metadata.title` 和一个非空 `sections`。

```yaml
metadata:
  title: 汇报标题
  subtitle: 副标题
  speaker: 汇报人
  department: 部门
  date_location: 日期地点
  confidentiality: 内部资料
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
source_trace: []
```

内容组件可选：`statement`、`bullet-list`、`info-cards`、`metrics`、`comparison`、`process`、`timeline`、`matrix`、`quote`、`image`、`simple-table`。组件只能出现在内容页；例如 KPI 必须使用内容页的 `metrics`，不能放封面。

内容多时增加 slide，保留章节结构；内容少时优先 `wide`，不要制造双栏空位。可参考 `examples/standard-midyear-report.yaml`，其中指标均明确标为示例。

```bash
python3 scripts/generate.py --scenario standard --input input.yaml --output deck.html --report deck.validation.json
python3 scripts/browser_qa.py deck.html --report deck.browser.json --work-dir deck-screenshots
```
