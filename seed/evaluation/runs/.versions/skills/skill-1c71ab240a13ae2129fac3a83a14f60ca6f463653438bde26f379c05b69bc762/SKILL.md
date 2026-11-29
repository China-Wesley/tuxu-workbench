---
name: tuxu-render-note
description: 图序工作台中的单卡图文生成。用于客户和模板已选定，需要读取拆层图片、位置和两份规则，输出一张封面与一篇笔记并检查客户禁用词的请求。
---

# 单卡图文生成

使用本轮选定的模板快照。读取 renderSpec.source、size、每层的 image、ID、x/y/width/height、可替换权限、绑定字段与字数限制；读取参考笔记 title/body/tags 及 replacementRules.cover 和 replacementRules.note。

图片规则里的 @图层定位要替换的对象。逐层给出保留、换字、换图、移除或待补操作。使用客户确认的文字或对应绑定素材，保持固定层的像素。ImageGen 在同一创作会话中读取整张模板封面、涉及修改的图层裁片以及指定的客户图片，再按坐标合成最终封面。

笔记规则中的 @标题、@正文、@标签 分别约束对应字段。@图层同时可以出现在笔记规则里，用来把文案与封面该处的最终信息对齐。涉及价格、时间、师资和效果时查客户事实；原帖仅供参考写法和结构。缺少必需资料时标明具体字段。

对标题、正文、各标签和上图文字逐项核对客户禁用词。发现命中、超字数或超行数时，在当前会话改写对应字段，保留已通过的文字、客户事实和数学含义，按原约束复查，再继续制图。在执行日志记录修订位置、原因和结果。

成图后核对封面 OCR。可编辑区域出现与排稿不同的禁词时，使用已通过检查的文字重新排版，再核验成图。锁定图层、互相冲突的要求或辨识不清的文字随成品标出具体待复核位置。输出图文、所用模板、两份规则、检查结果和待补项。

## 从 Codex 单独调用

从本机 `http://127.0.0.1:8743/api/workspace/state` 查客户和模板 ID。向同一工作台 `POST /api/production/draws` 提交 requestId（同一操作复用）、customerId、templateId、brief 和 `"count":1`，需要续作时附 sessionId。返回 jobIds 中的一张卡。读取 `GET /api/workspace/jobs/{id}`，完成后以 plan.note、result.image、result.sensitiveCheck 和 result.missing 交付。编排器在卡片执行中已完成路由，直接处理传入的快照即可。
