# Meeting Report 场景

适用于中期会议、经营大会、分组讨论、会议共识、闭幕总结和会议结论汇报。默认结构是封面、两个及以上议题时的目录、每个议题一张主内容页、尾页。

```yaml
meeting:
  brand_profile: group-standard-2024
  classification: 04-internal
  title: 会议名称
  subtitle: 汇报主题
  group: 第3组
  date_location: 日期地点
  speaker: 汇报人
  department: 部门
report:
  purpose: 小组汇报
  audience: 经营管理团队
  tone: 正式、聚焦、可执行
  desired_action: 形成共识并明确下一步行动
  summary: 有来源的总述
topics:
  - title: 议题一
    question: 会议原始问题
    stance: 有来源的核心判断
    recommendations:
      - 有来源的建议
closing:
  summary: 有来源的会议总结
source_trace: []
```

每个议题默认只生成一张主内容页。`actions`、`metrics`、`risks`、`owners`、`decisions` 不会自动扩成独立页面；只有用户明确要求独立页，且 `requested_detail_pages` 引用一个已验证、记录该请求的 `source_trace` 时才可生成。

不得补造缺失建议、行动、指标、风险、责任人、决策或共识。历史 `transform: condense` 会规范化为 `summarize` 并保留 `legacy_transform: condense`。可参考 `examples/midyear-group-report.yaml`。

```bash
python3 scripts/generate.py --scenario meeting-report --input meeting.yaml --output meeting.html
python3 scripts/browser_qa.py meeting.html --report meeting.browser.json --work-dir meeting-screenshots
```

生产命令不接受 `--report`；正式 generate/browser/final 报告从已安装的 content-addressed evidence 读取。只有 `--relaxed --no-evidence` 诊断路径可用 `--report` 写开发报告。
