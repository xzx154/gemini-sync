#!/usr/bin/env python3
"""一键将任意目标项目仓库接入本 Gemini-Sync 工作流，并可选通过 gh CLI 自动注入 Secrets。"""

from __future__ import annotations

import argparse
from pathlib import Path
import shutil
import subprocess
import sys

REQUIRED_SECRET_KEYS = (
    "GOOGLE_CLIENT_ID",
    "GOOGLE_CLIENT_SECRET",
    "GOOGLE_REFRESH_TOKEN",
    "GOOGLE_DRIVE_FOLDER_ID",
)


def render_caller_workflow(
    action_repo: str,
    action_ref: str = "main",
    branches: list[str] | None = None,
    file_prefix: str = "",
) -> str:
    """渲染写入业务仓库 .github/workflows/sync-gemini.yml 的调用配置。"""
    branch_list = branches or ["main", "master"]
    branches_yaml = "\n".join(f"      - {b}" for b in branch_list)

    with_block = ""
    if file_prefix.strip():
        with_block = f"\n          file-prefix: {file_prefix.strip()}"

    return (
        "name: Sync Codebase to Google Drive for Gemini\n\n"
        "on:\n"
        "  push:\n"
        "    branches:\n"
        f"{branches_yaml}\n"
        "  workflow_dispatch:\n\n"
        "jobs:\n"
        "  sync-to-drive:\n"
        "    runs-on: ubuntu-latest\n"
        "    steps:\n"
        "      - name: Checkout repository\n"
        "        uses: actions/checkout@v4\n"
        "        with:\n"
        "          # 拉取最近 20 条提交历史以便生成最近变更摘要\n"
        "          fetch-depth: 20\n\n"
        "      - name: Pack codebase & sync to Google Drive\n"
        f"        uses: {action_repo}@{action_ref}\n"
        "        with:\n"
        "          google-client-id: ${{ secrets.GOOGLE_CLIENT_ID }}\n"
        "          google-client-secret: ${{ secrets.GOOGLE_CLIENT_SECRET }}\n"
        "          google-refresh-token: ${{ secrets.GOOGLE_REFRESH_TOKEN }}\n"
        "          drive-folder-id: ${{ secrets.GOOGLE_DRIVE_FOLDER_ID }}"
        f"{with_block}\n"
    )


def load_env_file(env_path: Path) -> dict[str, str]:
    """读取 KEY=VALUE 格式的本地凭证文件。"""
    if not env_path.is_file():
        raise FileNotFoundError(
            f"未找到本地凭证文件: {env_path}。请先运行 scripts/get_refresh_token.py 生成。"
        )
    result: dict[str, str] = {}
    for raw_line in env_path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, val = line.split("=", 1)
        result[key.strip()] = val.strip()
    return result


def push_secrets_with_gh(target_dir: Path, secrets_map: dict[str, str]) -> None:
    """调用 gh CLI 将 4 个 Google Drive Secrets 写入目标 GitHub 仓库。"""
    if shutil.which("gh") is None:
        raise RuntimeError("未检测到 GitHub CLI (`gh`)，请先安装并执行 `gh auth login`。")

    missing = [k for k in REQUIRED_SECRET_KEYS if not secrets_map.get(k)]
    if missing:
        raise ValueError(f"凭证文件缺少必要字段: {', '.join(missing)}")

    for key in REQUIRED_SECRET_KEYS:
        proc = subprocess.run(
            ["gh", "secret", "set", key, "--body", secrets_map[key]],
            cwd=str(target_dir),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
        )
        if proc.returncode != 0:
            raise RuntimeError(
                f"写入 GitHub Secret `{key}` 失败: {proc.stderr.strip() or proc.stdout.strip()}"
            )
        print(f"[setup_repo] 已注入 Secret: {key}")


def setup_target_repo(
    target_dir: Path,
    action_repo: str,
    action_ref: str = "main",
    branches: list[str] | None = None,
    file_prefix: str = "",
    force: bool = False,
) -> Path:
    """在目标仓库生成 .github/workflows/sync-gemini.yml。"""
    if not target_dir.is_dir():
        raise FileNotFoundError(f"目标仓库目录不存在: {target_dir}")

    workflow_path = target_dir / ".github" / "workflows" / "sync-gemini.yml"
    if workflow_path.exists() and not force:
        raise FileExistsError(
            f"目标文件已存在: {workflow_path}（如确认覆盖，请追加 --force 参数）"
        )

    workflow_path.parent.mkdir(parents=True, exist_ok=True)
    content = render_caller_workflow(
        action_repo=action_repo,
        action_ref=action_ref,
        branches=branches,
        file_prefix=file_prefix,
    )
    workflow_path.write_text(content, encoding="utf-8")
    return workflow_path


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    """解析命令行参数。"""
    parser = argparse.ArgumentParser(
        description="为目标项目仓库生成 sync-gemini.yml 并可选注入 GitHub Secrets。"
    )
    parser.add_argument(
        "--target",
        required=True,
        help="目标本地项目仓库路径",
    )
    parser.add_argument(
        "--action-repo",
        required=True,
        help="你的中央同步模板仓库（格式：<GitHub用户名>/<仓库名>，例如 xzx154/gemini-sync）",
    )
    parser.add_argument(
        "--action-ref",
        default="main",
        help="引用的模板仓库分支或 Tag（默认 main）",
    )
    parser.add_argument(
        "--branches",
        default="main,master",
        help="触发同步的分支列表，逗号分隔（默认 main,master）",
    )
    parser.add_argument(
        "--file-prefix",
        default="",
        help="自定义 Drive 文件名前缀（留空则默认使用目标仓库名）",
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="若目标仓库已存在 sync-gemini.yml，允许覆盖",
    )
    parser.add_argument(
        "--push-secrets",
        action="store_true",
        help="从本地 .env.secrets 读取凭证并通过 gh CLI 自动写入目标仓库 Secrets",
    )
    parser.add_argument(
        "--env-file",
        default=str(Path(__file__).resolve().parent.parent / ".env.secrets"),
        help="本地 .env.secrets 文件路径（默认读取工具仓库根目录下的 .env.secrets）",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    """脚本入口。"""
    args = parse_args(argv)
    target_dir = Path(args.target).resolve()
    branches = [b.strip() for b in args.branches.split(",") if b.strip()]

    workflow_path = setup_target_repo(
        target_dir=target_dir,
        action_repo=args.action_repo,
        action_ref=args.action_ref,
        branches=branches,
        file_prefix=args.file_prefix,
        force=args.force,
    )
    print(f"[setup_repo] 已生成工作流文件: {workflow_path}")

    if args.push_secrets:
        secrets_map = load_env_file(Path(args.env_file))
        push_secrets_with_gh(target_dir, secrets_map)
        print("[setup_repo] 所有 GitHub Secrets 注入完成。")
    else:
        print(
            "[setup_repo] 提示：若目标仓库尚未配置 Secrets，请在该仓库的 GitHub Settings -> "
            "Secrets and variables -> Actions 中添加 4 个 Google Drive 密钥（或使用 --push-secrets）。"
        )

    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as exc:
        print(f"[setup_repo] 错误: {exc}", file=sys.stderr)
        sys.exit(1)
