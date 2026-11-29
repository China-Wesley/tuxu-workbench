# 图序工作台

本地运行的图文运营工作台。这个仓库包含打包时主站使用的业务数据，首次启动即可浏览素材和原图、模板及图层、客户档案、创作记录、评测和知识库。

## 第一次启动

在 macOS 上准备好 Git 和 Python 3.11 或 3.12。装有 Homebrew 的电脑可以用 `brew install python@3.11` 安装 Python。从私有仓库的 **Code** 按钮复制地址，替换下面第一行的示例地址。

```sh
git clone https://github.com/OWNER/REPO.git tuxu-workbench
cd tuxu-workbench
./start.sh
```

保持终端打开，在浏览器访问 [图序工作台](http://127.0.0.1:8743/)。首次运行会从 `seed/` 校验、恢复一份自己的 `data/`，并在独立的 Python 环境中安装 Pillow 和 NumPy。首次安装依赖需要网络。前端已构建好。以后仍用同一个命令启动，程序会继续使用本地修改后的资料。按 `Ctrl+C` 退出。已有服务占用 8743 时，可以运行 `./start.sh --port 8750`，然后打开 [8750 上的工作台](http://127.0.0.1:8750/)。

## 浏览和创作

- 浏览已有内容和原图可以直接进行。素材、模板、文稿、图层、评测和知识资料随仓库提供。工作台内已存的会话消息、执行日志和生成结果也可以查看。
- 在新机器上生成内容时，先安装并用自己的账号登录 Codex CLI，再在「系统配置 → 模型连接」配置业务需要的百炼和 Jev。「新内容生产」里可以新建会话，引用随库的客户或模板后开始创作。旧会话的原生 Codex 线程保存在创建它的电脑上。
- 已保存的 OCR 结果可以直接查看。生成时需要 Apple Vision 的环节使用 macOS 的 Swift 工具链，可通过 `xcode-select --install` 安装。在制版时选用本机 RapidOCR，可用 `./.venv/bin/python -m pip install rapidocr-onnxruntime==1.4.4` 补装（Python 3.11 或 3.12）。重新抓取小红书链接时，解析服务需要使用者自己的连接或登录态。

## 这份数据如何保存

| 路径 | 用途 |
| --- | --- |
| `seed/workspace.sqlite3` | 素材、模板、档案、目录、创作任务、回执等数据的 SQLite 一致性备份 |
| `seed/media/`、`seed/analysis/` | 按内容哈希保存的图片，以及历史拆层资料 |
| `seed/evaluation/` | 当前工作台使用的评测、版本和知识资料 |
| `snapshot-manifest.json` | 启动时用于校验快照文件的 SHA-256 清单 |
| `data/` | 本次 clone 的可写工作区，再次启动时继续使用 |

这是打包时刻的快照。两台电脑之后各自新增的内容会存入各自的 `data/`。模型密钥、个人 Codex 登录态和浏览器登录态由各自的机器保存。仓库包含真实客户和原始分享链接，请通过私有仓库给指定协作者授权。

如果需要分享后续新增的内容，可在正在使用的工作台目录执行 `python3.11 scripts/export_snapshot.py ../tuxu-next-snapshot`。指定一个尚不存在的目录，导出程序会等待在途生产任务结束，备份 SQLite 并校验关联媒体。原工作台可继续使用。

## 把已准备好的本地仓库推到 GitHub

在 GitHub 创建**空的私有仓库**，创建时留空 README、许可证和 .gitignore。进入已经有首个提交的交付目录，替换下面的仓库地址后执行这两条命令。

```sh
git remote add origin https://github.com/OWNER/REPO.git
git push -u origin main
```

推送后，在 GitHub 仓库的 **Settings → Collaborators** 中邀请接收方。对方接受邀请后即可按上面的命令 clone。详细步骤见 [GitHub 官方说明](https://docs.github.com/en/migrations/importing-source-code/using-the-command-line-to-import-source-code/adding-locally-hosted-code-to-github)。
