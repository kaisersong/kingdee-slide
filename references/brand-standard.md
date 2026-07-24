# 金蝶品牌标准

## 品牌档案

- 新生成默认档案：`group-standard-2024`。
- 旧版兼容档案：`kingdee-standard-v1`，只有用户明确要求时才设置 `brand_profile`。
- 字体栈始终以 `Microsoft YaHei` 开始，其后为 `微软雅黑`、`PingFang SC`、`Noto Sans CJK SC`、`Arial`、`sans-serif`。
- 页面固定为 `1280x720`，在不同视口整体等比缩放；不得按视口宽度单独缩放字号。
- 集团主蓝为 `#1771EB`，并保留兼容蓝 `#2A71EC`；不得自行推测或扩展品牌色。

## 字号角色

所有可见文字使用封闭的 `data-type-role`，不得通过标签名或自由字号绕过门槛。

| 角色 | group 最小字号 | 用途 |
|---|---:|---|
| `cover-title` | 64px | 封面标题 |
| `page-title` | 32px | 页面标题 |
| `subtitle` | 21px | 副标题和身份字段 |
| `body` | 24px | 正文、列表、指标标签、表格单元格 |
| `heading` | 24px | 组件内标题 |
| `label` | 18px | 页眉、编号、图标短标签 |
| `caption` | 16px | 图片/视频图注和引语署名 |
| `legal` | 13px | 仅固定法律正文 |
| `footer` | 12px | 页脚、页码和分级 |

`kingdee-standard-v1` 的正文兼容下限为 18px。空间不足一律 `split-before-shrink`；标题最多两行，并按语义短语平衡换行。

## 页面角色

共享角色为 `cover`、`agenda`、`section`、`content`、`closing`、`legal`。只有 `content` 可承载内容组件；`legal` 最多一页，存在时必须是最后一页且紧跟 `closing`。

封面严格为 `identity-only`，只允许标题、副标题、汇报人、部门、会议组、版本、日期地点和分级。KPI、metrics、卡片、列表、表格、时间线、流程、引语和图片组件都必须移到内容页。

封面身份字段规范化后必须去重；例如 `speaker` 与 `department` 完全相同时只显示一次，并保留非致命 `cover_identity_duplicate` 诊断。章节页的 `SECTION 01..NN` 使用独立章节序号，页脚仍使用全稿页码，不能用全稿页索引冒充章节序号。

## 分级与表面

- 新输入使用 `classification`：`01-top-secret`、`02-confidential`、`03-secret`、`04-internal` 或 `public`。
- 旧 `confidentiality` 只用于已知别名迁移；未知值或与 `classification` 冲突时失败。
- 缺失分级兼容默认到 `04-internal` 并产生 warning；`public` 必须显式输入。
- 深色页面使用 `data-surface="dark"`，文字必须为白色/近白色，图标必须使用 `dark` 变体。

## 官方资产与布局

- 集团档案包含封面、目录、章节、致谢背景、动态 Logo，以及 72 个内部使用的语义图标。
- 图标组件仅有 `icon-grid` 和 `icon-feature-list`；SVG 通过 `<picture>` 使用，PNG 为离线 fallback。
- 图片仍使用 `image` 组件；`image-grid`、`image-mosaic`、`media-left`、`media-right` 只是布局，不是新组件。
- 集团提取资产的 license 为 unknown、distribution scope 为 internal；公共分发必须 fail closed。

## 空间使用

- 单一观点使用 `wide`；两项内容使用 `two-column`；图片组合按实际内容选择图片布局。
- 多个同类项目才使用网格，项目不足时不得留下空槽；表格、图标列表和长列表超量时拆页。
- `wide` 恰好 1 个顶层组件；`two-column` 恰好 2 个；`grid` 恰好 2 或 4 个；`stacked` 只允许 1 个组件或 2 个 compact 组件。full-span 组件不能嵌入双栏或网格，`statement` 默认独占一页。
- 不得用撑满的空卡伪造占用率。Browser QA 同时记录 `surface_occupancy`、`semantic_occupancy` 和 `surface_to_semantic_ratio`；背景、边框和整张 card surface 不计入 semantic area。首期的 `stretched_surface_density` 只作 warning，阈值必须由独立 fixture 校准。

## 导航与控件安全区

- 总页数不超过 12 且宽度足够时显示全部导航；超过 12 时优先显示首页、尾页、当前页前后各 2 页和不可点击、`aria-hidden="true"` 的省略号。窄屏必须保留 28px 点击目标，并按导航容器真实宽度逐级缩小邻页半径；`390×844` 的长稿中段固定保留首页、当前页、尾页与两处分隔省略号。任何标记为可见的按钮必须完整位于导航容器内且中心点可命中；窗口外按钮 hidden 且不可聚焦，活动页始终是唯一 `aria-current="page"`，可访问标签包含页码和页标题。
- 导航必须避开左下编辑按钮、右下演示按钮和页脚。`.edit-actions`、`.nav-dots`、`#present-btn`、`.progress-bar` 都进入碰撞检测。
- Browser QA 将碰撞区分为 `content_element_overlap` 与 `runtime_control_overlap`，并记录 viewport、selector pair、双方 rect 和 overlap 尺寸。runtime control 冲突直接失败，不得触发内容拆页或布局重试。

## 资源与中文排版诊断

- heading 或 card title 至少两行且最后一行只有一个中日韩字符时，Browser QA 报 `cjk_heading_widow`；先改写或平衡标题，不能缩小到字号下限以下。
- 相同完整 data URI 重复造成的解码浪费超过 `128 KiB` 时警告 `duplicate_inline_asset`；raster natural/rendered 面积比超过 `16` 时警告 `oversized_rendered_asset`；HTML 超过 `3 MiB` 时警告 `artifact_payload_large`。
- 以上资源项本阶段是非致命 warning，但必须留在 evidence 并接受人工审阅；不得为了消除 warning 改变官方资产语义、下载远程替代品或静默转码。
