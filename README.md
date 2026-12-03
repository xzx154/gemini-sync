# Gemini-Sync：GitHub 仓库自动打包同步 Google Drive 工具（方式 A）

> **快速导航**：
> - 日常使用与 Gem 搭建：[个人操作说明书](docs/USER_MANUAL.md)
> - 一键接入任意新项目（直接复制发给本地 Agent）：[Agent 执行提示词手册](docs/AGENT_PROMPT.md)

本仓库为「方式 A（一项目一文件，跨仓库可复用）」的同步模板工程：
- **本地 Agent** 专注写代码并 `git push`；
- **GitHub Actions** 自动通过 `Repomix` 打包完整代码树 + 提取最近 Git 变更与最新 diff；
- **Google Drive 同步脚本**按文件名称查找并**原地覆盖更新**（保留原 File ID），自动同步至 `Gemini-Codebases/<仓库名>_codebase.txt` 与 `Gemini-Codebases/<仓库名>_changes.txt`；
- **网页版 Gemini（Gem）** 关联这两个 Drive 文件后，每次新对话自动读取最新版本，无需手动重复导入。

---

## 目录结构

- `docs/USER_MANUAL.md`：面向日常使用的个人操作说明书。
- `docs/AGENT_PROMPT.md`：给任意项目本地 Agent 一键接入本同步流程的提示词模板。
- `action.yml`：供其他所有业务仓库直接 `uses:` 调用的 Composite Action 入口。
- `scripts/generate_changes.py`：提取最近 N 次提交记录与最新一次提交 diff（纯 Python 3 标准库）。
- `scripts/sync_to_drive.py`：使用 OAuth2 Refresh Token 调用 Google Drive REST API v3 Resumable Upload，原地覆盖更新同名文件。
- `scripts/get_refresh_token.py`：一次性本地授权工具，引导完成 Google OAuth2 登录并在 Drive 创建 `Gemini-Codebases` 目录。
- `scripts/setup_repo.py`：一键将任意新项目仓库接入本同步工作流并可选自动注入 GitHub Secrets。
- `templates/caller-sync-gemini.yml`：业务仓库 `.github/workflows/sync-gemini.yml` 调用模板。
- `templates/repomix.config.json`：可选的项目级 Repomix 过滤配置模板。
- `templates/gem-system-prompt.md`：网页版 Gemini Gem 的「代码导师」系统指令模板。

---

## 第一步：一次性配置 Google Cloud OAuth2 凭证（只需做一次）

1. 打开 [Google Cloud Console](https://console.cloud.google.com/)，新建或选择一个项目（例如 `gemini-code-sync`）。
2. 在左侧菜单进入 **API 和服务 → 库（Library）**，搜索 **Google Drive API** 并点击 **启用（Enable）**。
3. 进入 **API 和服务 → OAuth 同意屏幕（OAuth consent screen）**：
   - 用户类型选择 **外部（External）**；
   - 填写应用名称（如 `Gemini Code Sync`）与支持邮箱；
   - **关键避坑步骤**：创建完成后，在同意屏幕页面找到 **发布状态（Publishing status）**，点击 **发布应用（Publish App）**（转为 *In production*，**无需提交 Google 验证审核**）。
     > 如果一直停留在 *Testing* 状态，Google 发放的 Refresh Token 会在 **7 天后自动过期**；转为生产状态后即可长期有效。授权时浏览器若提示“Google 尚未验证此应用”，点击左下角 **高级 → 前往 xxx（不安全）** 继续授权自己的账号即可。
4. 进入 **API 和服务 → 凭据（Credentials）**：
   - 点击 **创建凭据 → OAuth 客户端 ID**；
   - 应用类型选择 **桌面应用（Desktop app）**；
   - 创建后点击 **下载 JSON**（文件名类似 `client_secret_xxx.json`）。

---

## 第二步：本地运行一次授权脚本，拿到 4 个密钥

在本仓库根目录运行（零第三方依赖，直接用 Python 3）：

```bash
python scripts/get_refresh_token.py --credentials "你下载的client_secret文件路径.json"
```

脚本会自动：
1. 打开浏览器引导你登录 Google 账号并授予 `drive.file` 最小权限（仅能操作本脚本创建的目录与文件，不会读取盘中其他文件）；
2. 在你的 Google Drive 根目录自动创建 `Gemini-Codebases` 文件夹；
3. 在终端打印以下 4 个环境变量，并询问/自动保存到本地 `.env.secrets`（已被 `.gitignore` 忽略，不会被提交）：
   - `GOOGLE_CLIENT_ID`
   - `GOOGLE_CLIENT_SECRET`
   - `GOOGLE_REFRESH_TOKEN`
   - `GOOGLE_DRIVE_FOLDER_ID`

---

## 第三步：把本仓库推送到你的 GitHub（作为中央模板仓库）

1. 在 GitHub 上创建一个新仓库（例如 `你的用户名/gemini-sync`，公开或私有均可）。
2. 若设为**私有仓库**，务必开启跨仓库调用权限：
   - 打开 `gemini-sync` 仓库页面 → **Settings → Actions → General**；
   - 拉到最下方 **Access** 区域，选择 **`Accessible from repositories owned by the user '你的用户名'`** 并点击 **Save**。
3. 将当前目录初始化 Git 并推送到该仓库：

```bash
git init -b main
git add -A
git commit -m "feat: 初始化 gemini-sync 跨仓库同步模板"
git remote add origin https://github.com/你的用户名/gemini-sync.git
git push -u origin main
```

---

## 第四步：接入任意项目仓库（以后新开项目只需 1 条命令）

### 方式 1：使用一键接入脚本（推荐）

先确认本机 `gh auth login` 已登录（如之前 token 失效，先运行一次 `gh auth login -h github.com`），然后运行：

```bash
python scripts/setup_repo.py \
  --target "你的项目仓库本地路径" \
  --action-repo "你的用户名/gemini-sync" \
  --push-secrets
```

该命令会自动在目标仓库生成 `.github/workflows/sync-gemini.yml`，并自动把 `.env.secrets` 里的 4 个密钥注入目标仓库的 GitHub Secrets。之后只要 `git add .github/workflows/sync-gemini.yml && git commit && git push`，就全自动跑起来了。

> **进阶省事技巧**：如果你把个人项目都建在一个 **免费的 GitHub Organization** 下，只需要把这 4 个 Secrets 配成 **Organization Secrets**，以后新建任何项目都不用执行 `--push-secrets`，直接复制工作流文件即可生效。

### 方式 2：手动接入

1. 复制 `templates/caller-sync-gemini.yml` 到目标仓库的 `.github/workflows/sync-gemini.yml`，把 `uses:` 改成 `你的用户名/gemini-sync@main`。
2. 在目标仓库的 **GitHub Settings → Secrets and variables → Actions** 中添加上述 4 个 Secrets。
3. 推送一次代码（或在 Actions 页面手动点击 `Run workflow`）。

---

## 第五步：在网页版 Gemini 配置专属 Gem

1. 推送代码约 30 秒后，打开 Google Drive 的 `Gemini-Codebases` 文件夹，你会看到自动生成的两个文件：
   - `<仓库名>_codebase.txt`
   - `<仓库名>_changes.txt`
2. 打开 [网页版 Gemini](https://gemini.google.com/) → 左侧 **探索 Gem → 新建 Gem**。
3. 将 `templates/gem-system-prompt.md` 中的指令内容粘贴到 Gem 的 **指令** 框中。
4. 在 **知识** 中点击 `+` → 从 Google Drive 选择 `<仓库名>_codebase.txt` 和 `<仓库名>_changes.txt`。
5. 保存后即可开始对话！日后本地 Agent 每次 `git push`，GitHub Actions 都会自动原地覆盖这两个文件（File ID 不变），你在新对话里无需任何重新导入操作即可直接让 Gem 读取最新代码与 diff。

---

## 常见问题

- **大仓库包含数据集、权重文件或锁文件怎么办？**
  在目标业务仓库根目录放置一份 `repomix.config.json`（参考 `templates/repomix.config.json`），或在调用工作流时传入 `repomix-ignore` 输入项排除无关目录。
- **为什么用 `.txt` 后缀而不是 `.md`？**
  文件内容本身是干净的 Markdown 格式，使用 `.txt` 后缀在 Google Drive 索引和 Gemini `@Google Drive` / Gem 知识库读取时兼容性最稳，且不会被当作特殊富文本转换导致 File ID 变化。
- **本地运行单元测试验证工具脚本：**
  ```bash
  python -m unittest discover -s tests -v
  ```
