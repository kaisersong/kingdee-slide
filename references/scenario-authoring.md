# 场景包开发协议

只有新增金蝶会议或业务场景时读取本文件。场景包负责输入模型、内容策略和场景资产，不复制共享品牌 CSS、组件、播放编辑 runtime 或通用验证器。

## 最小结构

```text
kingdee_slide/scenarios/<scenario>/
  __init__.py
  manifest.json
  schema.json
  model.py
  normalize.py
  plan.py
  policy.py
```

场景协议固定为 `normalize -> plan -> validate`：

1. `normalize(raw, source_context)` 只做可追溯的规范化，返回场景模型和问题。
2. `plan(model)` 只生成共享 `KingdeeDeck IR`。
3. `validate(model, deck)` 增加场景政策，但不能删除、降级或绕过共享问题。
4. 只有合并报告无 fatal 问题时，管线才构造 `ValidatedDeck` 并调用共享渲染器。

## 所有权边界

- 品牌字体、颜色、页面角色和封面字段归 `kingdee_slide/brand/`。
- 通用组件、布局和交互归 `kingdee_slide/renderer/`。
- 静态、品牌、密度和 Browser QA 归 `kingdee_slide/validation/`。
- 场景触发提示、输入 schema、内容规划和专用资产归场景包。
- `slide-creator/themes/kingdee` 只能由单向同步脚本生成，不得成为权威来源。
- 新场景先增加 schema、负向测试、迁移/来源测试和浏览器验收，再注册到显式 `--scenario` 列表。
