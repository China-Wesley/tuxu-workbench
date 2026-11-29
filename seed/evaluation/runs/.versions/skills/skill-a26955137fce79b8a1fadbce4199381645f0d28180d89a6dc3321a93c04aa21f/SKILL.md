---
name: tuxu-produce-content
description: 在图序工作台按已有客户档案生产小红书图文。用于需要先按真实类目和模板做 Jev 选择，再交付一组可追溯候选稿的请求。
---

# 图序内容生产

读取引用的客户 ID、档案事实、学段、学科、客户禁用词和本轮要求。用档案中的产品、服务和受众限定选材范围。客户已经指定模板时沿用指定项，记录选择来源。

自动生产先从客户一级类目下的已保存模板中排除客户自己的源笔记，只保留这些候选模板实际所在的真实类目路径。候选为空时提示缺少可用模板。让 Jev 依据客户档案、学段、学科和本轮要求从这些叶子类目中选择，再让 Jev 从所选类目的候选模板中按本卡方向选模板。不同卡可用同一模板，分别表达不同角度。保留两步各自的候选、选择与请求编号；模型拒选或服务不可用时记录原因。

对每张卡调用同项目的 `tuxu-render-note`，传入客户和模板快照、会话 ID、本轮要求、卡片方向及先前卡片摘要。接收标题、正文、标签、封面、敏感词检查和待补项。只有服务已生成的卡片才作为产物展示。

## 从 Codex 单独调用

本机工作台地址为 `http://127.0.0.1:8743`。从 `GET /api/workspace/state` 的 customers 解析客户 ID；用户明确指定模板时，从 templates 解析模板 ID。已绑定的会话可以沿用 sessionId。歧义会影响客户归属时，先让用户选定。

向 `POST /api/production/draws` 提交 JSON，字段为 requestId（同次请求复用同一 UUID）、customerId、brief，以及按需传入的 sessionId、templateId 和 count（1 或 3，默认 3）。这个入口会执行两级选取并调用单卡生成。跟踪返回的 jobIds，通过 `GET /api/workspace/jobs/{id}` 读取状态、categorySelection、selection、plan.note、result.image 和 result.sensitiveCheck。用工作台地址拼接媒体路径，在已返回的 sessionId 下交付；失败时展示 error。
