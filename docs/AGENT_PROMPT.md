# 给本地 Agent 的专用执行提示词手册

以后你每新开一个项目（或者接入任何已有项目）时，**不需要自己敲任何命令**，直接把下面任一版本的提示词复制发给那个项目里的本地 Agent 即可。

---

## 版本一：极简一句话版（推荐日常使用）

> 适用场景：本地 Agent 可以读取你电脑上的 `e:\Code_Project\Antiworkspace\test1` 目录。

```text
请阅读 `e:\Code_Project\Antiworkspace\test1\docs\AGENT_PROMPT.md` 中的「完整标准执行提示词」，并严格按照里面的步骤、代理配置和安全红线，将当前项目仓库接入 `xzx154/gemini-sync` 自动同步工作流，推送并等待 GitHub Actions 首次同步成功后再向我汇报结果。
```

---

## 版本二：完整自包含提示词（任何项目通用，可单独收藏）

> 适用场景：直接贴给任何新打开的 Agent 对话框，无需它额外查找文档即可一次性完成全部操作。

```text
请帮我将当前工作区的项目仓库接入我的中央同步工具 `xzx154/gemini-sync`（本地位于 `e:\Code_Project\Antiworkspace\test1`），实现每次 `git push` 自动打包代码树与最近变更 diff 并原地覆盖同步到 Google Drive，供网页版 Gemini Gem 读取。

请严格按以下规范和顺序执行：

### 1. 安全红线（必须遵守）
- 严禁读取、打印、回显或复制 `e:\Code_Project\Antiworkspace\test1\.env.secrets` 文件中的任何密钥内容。
- 必须通过 `setup_repo.py --push-secrets` 参数从该文件静默读取并写入目标仓库的 GitHub Secrets。
- 提交前务必确认 `.env.secrets` 不会被添加到当前仓库。

### 2. Windows 代理配置（必须执行）
- 在 PowerShell 中执行任何 `gh`、`git push` 或 `setup_repo.py --push-secrets` 命令前，在同一会话中先设置 Clash Verge 本地代理：
  `$env:HTTP_PROXY="http://127.0.0.1:7897"; $env:HTTPS_PROXY="http://127.0.0.1:7897"`

### 3. 前置环境检查
1. 确认当前项目是一个 Git 仓库且已配置 `origin` 远程仓库；若未关联 GitHub 远端，先停止并询问我确认仓库名称后再继续。
2. 识别当前项目的主分支名称（如 `main` 或 `master`）。
3. 运行 `gh auth status` 检查 GitHub CLI 登录态；若凭证失效，请停止并提示我先手动运行 `gh auth login -h github.com`。

### 4. 大文件过滤检查（按需）
- 快速检查当前项目是否存在会被打包进代码库的体积较大目录（如 `data/`、`datasets/`、`checkpoints/`、大型二进制/模型权重文件、构建产物等且未写入 `.gitignore`）。
- 如果存在，从 `e:\Code_Project\Antiworkspace\test1\templates\repomix.config.json` 复制一份 `repomix.config.json` 到当前项目根目录并补充对应的排除规则。

### 5. 一键接入并注入 Secrets
在当前仓库路径执行（将 `<主分支>` 替换为实际分支名，多个分支用逗号分隔）：
`python e:\Code_Project\Antiworkspace\test1\scripts\setup_repo.py --target . --action-repo "xzx154/gemini-sync" --branches "<主分支>" --push-secrets`

### 6. 仅提交接入配置并端到端验证
1. 只暂存 `.github/workflows/sync-gemini.yml`（以及若新建了 `repomix.config.json`），不要顺带提交无关改动。
2. 提交并推送：`git commit -m "ci: 接入 gemini-sync 自动同步至 Google Drive"` 后执行 `git push`。
3. 使用 `gh run list --limit 3` 获取刚刚触发的 `Sync Codebase to Google Drive for Gemini` 运行 ID，并运行 `gh run watch <run-id> --exit-status` 等待执行完成。
4. 运行 `gh run view <run-id> --log` 核对 `Repomix`、`generate_changes.py` 与 `sync_to_drive.py` 的输出，确认两个文件均已成功上传或覆盖更新。

### 7. 向我汇报
完成后只需简洁告诉我：
1. GitHub Actions 工作流的运行结论（成功/失败及关键日志）；
2. Google Drive `Gemini-Codebases` 文件夹中对应的两个文件名（`<仓库名>_codebase.txt` 和 `<仓库名>_changes.txt`），以便我直接关联到网页版 Gemini Gem。
```

---

## 版本三：常用维护提示词（按需使用）

### 场景 A：刚重刷了本地 `.env.secrets`，让 Agent 刷新某个项目的 GitHub Secrets
```text
我在 `e:\Code_Project\Antiworkspace\test1\.env.secrets` 更新了 Google Drive 凭证。请先设置 PowerShell 代理 `$env:HTTP_PROXY="http://127.0.0.1:7897"; $env:HTTPS_PROXY="http://127.0.0.1:7897"`，严禁读取或打印该文件内容，直接对当前仓库运行 `python e:\Code_Project\Antiworkspace\test1\scripts\setup_repo.py --target . --action-repo "xzx154/gemini-sync" --force --push-secrets` 刷新 Secrets，并用 `gh workflow run sync-gemini.yml` 手动触发一次同步验证是否恢复正常。
```

### 场景 B：某个项目包含新数据集/大文件，让 Agent 优化打包过滤规则
```text
当前项目同步到 Google Drive 的代码包太大（或包含无关大文件）。请检查仓库内非源码大文件目录，参考 `e:\Code_Project\Antiworkspace\test1\templates\repomix.config.json` 在当前项目根目录创建或更新 `repomix.config.json` 排除无关目录，提交推送后监控 GitHub Actions 跑完，并汇报打包后的新文件体积。
```
