---
name: tuxu-produce-content
description: 在图序工作台按已有客户档案生产小红书图文。用于需要先按真实类目和模板做 Jev 选择，再交付一组可追溯候选稿的请求。
---

# 图序内容生产

读取引用的客户 ID、档案事实、学段、学科、客户禁用词和本轮要求。用档案中的产品、服务和受众限定选材范围。

### 选用素材模板

自动选模调用 `tuxu-select-template`。先从客户一级类目下的已保存模板中排除客户自己的源笔记，把余下模板实际所在的叶子路径作为候选真实类目。候选为空时提示缺少可用模板。

1. 本批选一次类目。把客户档案摘要、本轮要求和候选类目交给 Jev 的 `category` 选择。
2. 每张卡在选定类目中选模板。把本卡方向、候选模板图层、图片与笔记替换要求、同批已用的模板交给 Jev 的 `template` 选择。两步都使用本轮锁定的 `tuxu-select-template` 版本。不同卡可以选中同一模板。
3. 保存类目、模板快照、选择所用 Skill 版本和两步的请求回执。用户已明确指定可用模板时，直接记录手动指定的快照。Jev 拒选或调用失败时，记录停在哪一步及原因，等待重试或指定模板。

### 生成图文

每张卡选定模板后，先在「选用的素材模板」展示该快照，再在「生成产物」出现该卡的待生成占位。调用 `tuxu-render-note`，传入客户和模板快照、会话 ID、本轮要求、卡片方向及先前卡片摘要。随实际执行更新备稿、制图和核验进度，完成后展示标题、正文、标签、封面、敏感词检查结果和待补项。

## 从 Codex 单独调用

本机工作台地址为 `http://127.0.0.1:8743`。从 `GET /api/workspace/state` 的 customers 解析客户 ID；用户明确指定模板时，从 templates 解析模板 ID。已绑定的会话可以沿用 sessionId。歧义会影响客户归属时，先让用户选定。

向 `POST /api/production/draws` 提交 JSON，字段为 requestId（同次请求复用同一 UUID）、customerId、brief，以及按需传入的 sessionId、templateId 和 count（1 或 3，默认 3）。这个入口会执行两级选取并调用单卡生成。跟踪返回的 jobIds，通过 `GET /api/workspace/jobs/{id}` 读取状态、categorySelection、selection、plan.note、result.image 和 result.sensitiveCheck。用工作台地址拼接媒体路径，在已返回的 sessionId 下交付；失败时展示 error。
