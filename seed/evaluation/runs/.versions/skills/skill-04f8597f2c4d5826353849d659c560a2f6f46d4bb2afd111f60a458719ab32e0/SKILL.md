---
name: tuxu-produce-template
description: 当运营需要把图序工作台中的素材制成可复用图文模板时使用。拆分指定原图、检查图层位置、起草图片和笔记替换要求，并保存带原笔记的模板。
---

# 图文模板制作

选定素材后，按运营确认的页序保留原图，第一页用作封面。默认用 Codex 逐页识别，分别保存图层和图片替换要求，全套图片共用一份笔记规则以及原标题、正文和标签。根据拆层结果核对背景、文字和图片的边界及层级。沿用运营调整后的坐标、删除项、可替换开关、必留项、字数限制和客户字段绑定。

起草两份分别可执行的替换要求。

- 图片要求写明哪些构图、背景、样式和位置需保留，以及每个可替换元素应从客户档案取什么。用模板中实际存在的图层编号引用元素，如当前图片的 `@L01`，共享笔记规则可用 `@P2.L01` 指向第 2 页。锁定元素保持原样。具体师资、价格和活动日期须有新客户资料支持，缺少时写明待补字段。
- 笔记要求分别用 `@标题`、`@正文`、`@标签` 说明可复用的结构、叙述顺序和选词依据。封面与文案需要呼应时引用相应图层。保留参考写法，将原笔记的产品事实留给新客户替换。

工作台调用规则起草时，输入是当前页的图层、勾选状态与参考笔记。只交付 JSON 对象，`cover` 和 `note` 分别是图片和笔记要求的非空字符串。

## 从 Codex 单独调用

在本机工作台 `http://127.0.0.1:8743` 读取 `GET /api/workspace/state`，定位素材、原图和类目。向 `POST /api/template/analyze` 提交 `materialId`、从零起算的 `page` 和所选识别方式 `engine`。「Codex 视觉识别」对应 `codex`，通过本机已登录的 Codex CLI 查看当前页原图，定位文字、插图等可编辑元素。本机 OCR 对应 `local`。取得 `analysisId` 与 `renderSpec` 后，在「制作模板」里对照原图检查转录和边界，按需移动、补画或删除图层，再起草替换要求。

用调整后的 `layers` 和原笔记 `note` 调用 `POST /api/template-rules` 取得两份替换要求和所用 Skill 的回执。可在编辑器的「分层 HTML」核对布局。需要直接保存时，向 `POST /api/template/save` 提交 `kind: "templates"` 和 `item`。item 包含名称 `name`、类目 `category/sub`、共享的笔记规则和有序的 `pages` 数组。每项带该原图的 `analysisId`、按图层 ID 索引的 `layers`、人工删除的 `deletedLayerIds` 以及 `replacementRules: {cover, note}`。每个保留图层写入位置、可替换状态和编辑约束，保留与本次草稿对应的 `ruleConfigVersion` 和 `ruleSkill`。修改已有模板时一并提交 `item.id` 和顶层 `expectedRevision`。返回保存的模板 ID 及 `/#template/{id}` 详情入口。
