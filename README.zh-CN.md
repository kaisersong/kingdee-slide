# kingdee-slide

[English](README.md)

从结构化 YAML 或 JSON 输入，生成经过品牌、结构和浏览器门禁的离线 HTML 金蝶
（Kingdee）业务演示稿。每一份正式产物都走同一条严格流水线：来源追溯证据、
布局/内容合同校验、四视口无头浏览器 QA，以及原子化、内容寻址的交付打包——
不允许手改 HTML，不允许未经核验的断言。

## 产出形态

- 当全部媒体都足够小可以内联时，交付单个自包含 `.html` 文件；存在较大图片
  或视频时，交付 `.html` + 同名 `<deck>.assets/` sidecar 目录。
- 演示稿完全离线：无网络请求，为禁用 JavaScript 的场景提供 `<noscript>`
  回退，导航支持打印与键盘操作。
- 幻灯片上出现的每一个字段都能追溯回引用的来源片段（`source_registry` +
  `source_trace`），并明确区分"映射已核对"与"事实已经过一手来源核验"两个
  不可伪造的状态。

## 场景

- `standard` —— 述职、方案、产品/经营分析报告。
- `meeting-report` —— 会议纪要、分组讨论、闭幕总结。

两个场景共享同一套品牌合同、布局系统和交付流水线，只有输入 schema 和少量
政策规则不同。详见 `references/standard.md` 与
`references/meeting-report.md`。

## 结构化编辑器（可选启用）

使用 `editor_mode="structured"` 生成的演示稿（默认仍为 `legacy`）会内嵌一个
体积很小（压缩后 < 180 KiB）、完全离线的运行时，提供：

- **只读校验**：一个实时完整性徽标，从当前 DOM 重新计算文档的规范化哈希，
  并与生成器嵌入的值比对，全部在客户端本地完成。
- **浏览器内编辑** Phase 1A 政策白名单明确允许的字段（幻灯片标题/副标题、
  封面元数据、statement/bullet-list/info-cards 正文、metrics 数值/标签、
  bar-chart/donut-chart 图注）——锁定内容、派生内容和目录页内容始终只读。
  第一次真实编辑会立即把文档的验证状态降级并清除其加密哈希；运行时中不存在
  任何能重新声称"已验证"的代码路径。
- **上下文检查器面板**：选中字段后在旁边打开，展示当前内容、字符数，以及
  两个默认收起的折叠区块——引用的来源摘录和实时校验状态。编辑按钮旁的
  上一页/下一页按钮可以在编辑状态下直接跳转幻灯片，并始终先清空可能过期的
  字段选中态。
- 对同一批 Phase 1A 组件类型的**富组件编辑**：删除当前选中组件、在其后插入
  一张 `data:` 图片（本地文件或已有 data URI，512 KiB 内联上限，不支持
  远程链接）或一段经过清洗的内联 SVG，以及一个 4 个字段的文字样式白名单
  （颜色/字号/字体/粗细）。删除和插入都会立即生效并支持撤销重做，但结构化
  文档里每个组件都被一份生成时形成、不可变的结构记录追踪，所以只要有这类
  改动待处理，"另存为"就会被明确提示阻止——先撤销，再保存。
- **撤销/重做**（有上限的历史记录）与**另存为**（下载，绝不是就地、静默
  重新认证的覆盖写入）。
- 一套**面向 Agent 的乐观并发 patch API**
  （`kingdee_slide.editor.patch.apply_patch_operations`）和一个受控的
  单文件保存 CLI（`scripts/edit_document.py`），供程序化编辑使用，带
  compare-and-swap 冲突检测。

结构化编辑器目前有意还未覆盖：sidecar/大媒体包编辑、针对原始来源输入的
正式重新验证、把删除/插入的内容随保存持久化，以及 `kai-html-export` 的
PPTX/PNG/PDF 导出门禁——这些仍是独立的、更大的工作。

## 环境要求

- Python >= 3.11
- `PyYAML`、`beautifulsoup4`、`jsonschema`、`Pillow`
- `playwright`（浏览器 QA 门禁与测试套件需要），并安装其 Chromium 浏览器
  （`playwright install chromium`）

## 安装

```bash
git clone https://github.com/kaisersong/kingdee-slide.git
cd kingdee-slide
python3 -m venv .venv && source .venv/bin/activate
pip install -e ".[test]"
playwright install chromium
```

## 使用

```bash
# 生成（生产模式默认就是 strict + evidence）
python3 scripts/generate.py --scenario standard --input input.yaml --output deck.html
python3 scripts/generate.py --scenario meeting-report --input meeting.yaml --output meeting.html

# 验证并打包已生成的演示稿
python3 scripts/verify_delivery.py deck.html --report deck.delivery-verify.json
python3 scripts/package_delivery.py deck.html --output deck.delivery.zip

# 仅诊断路径，用于旧输入或烟雾测试（不具备交付资格）
python3 scripts/generate.py --scenario standard --input legacy.yaml --output diagnostic.html --relaxed --no-evidence

# 对结构化模式的演示稿应用 Agent 编写的 patch（乐观 CAS）
python3 scripts/edit_document.py deck.html --patch patch.json --output deck.html
```

完整的撰写规则（组件字段名、字数上限、布局合同、来源追溯要求）都在
`SKILL.md` 与 `references/*.md` 中——写 YAML/JSON 输入前先读
`references/content-rules.md` 开头的必查清单；大多数失败都是 `strict`
模式下的 fatal 检查，提前读文档避免它们，比靠试错发现要便宜得多。

## 测试

```bash
PYTHONPATH=. python3 -m pytest -q
```

测试套件除了单元测试和流水线测试，还包含针对生成的演示稿和结构化编辑器
页内行为的真实无头浏览器测试（Playwright/Chromium）。完整跑一遍预计需要
15-20 分钟。

## 项目结构

- `kingdee_slide/` —— 核心库：场景模型、IR、品牌合同、渲染器、校验、
  交付/发布流水线，以及结构化编辑器（`kingdee_slide/editor/`）。
- `scripts/` —— CLI 入口（`generate.py`、`verify_delivery.py`、
  `package_delivery.py`、`edit_document.py` 及配套工具）。
- `references/` 与 `SKILL.md` —— 生成器本身据以校验的撰写/政策文档。
- `examples/` —— 示例输入文件。
- `tests/` —— 单元、流水线、交付与浏览器测试套件。
