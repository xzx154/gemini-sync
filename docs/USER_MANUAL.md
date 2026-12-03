# Gemini-Sync 个人操作说明书

> 适用对象：不想折腾命令行、日常由本地 Agent 写代码并自动同步给网页版 Gemini 学习的你。

---

## 一、整套工作流是如何自动运转的？

一次性底座已经全部配置完成，平时你的工作闭环只有一条线：

```text
本地 Agent 写代码 & git push
        ↓
GitHub Actions 自动触发（约 20~40 秒）
  ├── 打包全库源码与目录树 → <项目名>_codebase.txt
  └── 提取最近提交与最新 Diff → <项目名>_changes.txt
        ↓
原地覆盖更新 Google Drive 的 Gemini-Codebases 文件夹（File ID 永远不变）
        ↓
你在网页版 Gemini（gemini.google.com）的 Gem 里直接提问学习（自动读取最新版，零手动导入）
```

---

## 二、日常你唯一需要亲手做的 2 件事

### 第 1 件事：每开一个新项目时，让本地 Agent 自动接入（30 秒）
当你开始一个新项目并推送到 GitHub 后，**不要自己敲命令**，直接打开该项目的对话，把 [AGENT_PROMPT.md](AGENT_PROMPT.md) 里的**「短指令版」或「完整提示词」**发给本地 Agent 即可。它会自动完成：
1. 生成 `.github/workflows/sync-gemini.yml`；
2. 把本地底座里的 4 个 Google Drive 密钥静默注入新仓库的 GitHub Secrets；
3. 提交推送并等待云端第一次同步成功。

### 第 2 件事：新项目首次同步后，在网页版 Gemini 建一次 Gem（1 分钟）
1. 等本地 Agent 告诉你“首次同步已绿色通过”后，打开 [网页版 Gemini](https://gemini.google.com/)。
2. 左侧菜单点击 **探索 Gem → 新建 Gem**，给它起个名字（例如 `我的项目A导师`）。
3. 把 [gem-system-prompt.md](../templates/gem-system-prompt.md) 里的系统指令复制到 **指令（Instructions）** 框。
4. 在 **知识（Knowledge）** 点击 **`+` → Google 云端硬盘（Google Drive）**，进入 **`Gemini-Codebases`** 文件夹，勾选这 2 个文件：
   - `<你的项目仓库名>_codebase.txt`
   - `<你的项目仓库名>_changes.txt`
5. 点击 **保存**。

**做完这一次之后，以后这个项目再也不需要任何手动导入操作！** 本地 Agent 每次 `git push`，约半分钟后你在网页端开新对话，Gem 看到的就是最新代码和最新 diff。

---

## 三、多个 Google 账号如何共享这套额度？

如果你有多个 Google 账号想轮流用网页版 Gemini 额度，**不需要**每个账号单独跑同步，只需共享文件夹：
1. 用已绑定的主 Google 账号打开 [Google Drive](https://drive.google.com/)。
2. 找到根目录下的 **`Gemini-Codebases`** 文件夹 → 右键 → **共享（Share）**。
3. 输入你其他 Google 账号的邮箱，权限选 **查看者**（或编辑者）→ 发送。
4. 切换到另一个账号登录网页版 Gemini 建 Gem 时，在 Google Drive 选择框里点左侧 **「与我共享（Shared with me）」**，就能直接选中同步好的代码文件了。

---

## 四、网页版 Gemini 高效提问范式（推荐收藏）

每次本地 Agent 帮你完成一轮开发并 `git push` 后，可以在网页端对应项目的 Gem 里这样问：

- **复盘刚改了什么：**
  > “结合 `*_changes.txt` 中的最新一次提交，告诉我刚才本地改了哪几个文件、为什么要这样改、有没有引入新的边界风险？”
- **自顶向下理解项目架构：**
  > “结合 `*_codebase.txt`，用通俗的语言给我梳理这个项目的模块划分和核心数据流，并画一张 Mermaid 流程图。”
- **逐行精读关键模块：**
  > “带我精读 `<某个模块/文件>` 的实现，讲清楚关键函数的设计思路和输入输出，先别改代码。”
- **费曼学习法自测：**
  > “基于今天最新提交的核心逻辑，出 3 道思考题考考我，等我回答完再帮我批改点评。”

---

## 五、极简故障速查表（遇到问题时看这里）

| 现象 | 原因 | 怎么解决（发给 Agent 或自行操作） |
| :--- | :--- | :--- |
| GitHub Actions 报错 `invalid_grant` 或 `401` | Google Refresh Token 被撤销或失效 | 在 `e:\Code_Project\Antiworkspace\test1` 重跑一次 `python scripts/get_refresh_token.py`，再让 Agent 用 `--push-secrets` 刷新目标仓库密钥 |
| Actions 报错 `403` / 找不到目录 | `GOOGLE_DRIVE_FOLDER_ID` 被误删或填错 | 检查 Google Drive 中 `Gemini-Codebases` 是否存在，重跑一次 `get_refresh_token.py` 自动恢复 |
| 仓库太大 / 包含数据集或模型权重 | Repomix 把大量非代码文件打进去了 | 直接对本地 Agent 说：“给当前项目加一份 `repomix.config.json` 排除大文件和数据集目录，并重新推送同步” |
| 新建的是 GitHub **私有业务仓库** | 担心私有库无法用公开 Action | 完全支持！中央仓库 `xzx154/gemini-sync` 本身是公开模板库，私有业务仓库直接 `uses: xzx154/gemini-sync@main` 即可，业务代码只会同步到你自己的私人 Google Drive |
| 想手动触发一次同步（不改代码） | 需要立刻刷新 Drive 文件 | 去 GitHub 仓库页面 → **Actions** → 选中 `Sync Codebase to Google Drive for Gemini` → 点击 **Run workflow** |
