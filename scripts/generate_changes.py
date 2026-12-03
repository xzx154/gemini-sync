#!/usr/bin/env python3
"""从目标 Git 仓库提取最近提交记录与最新一次改动 diff，生成纯文本 Markdown 报告。"""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
from pathlib import Path
import subprocess
import sys


def _run_git(repo_dir: Path, args: list[str]) -> subprocess.CompletedProcess[str]:
    """在指定仓库目录下执行 git 子命令，统一采用 UTF-8 容错解码。"""
    return subprocess.run(
        ["git", *args],
        cwd=str(repo_dir),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )


def _truncate_utf8_bytes(text: str, max_bytes: int) -> tuple[str, bool, int]:
    """按 UTF-8 字节上限安全截断文本，返回 (截断后文本, 是否截断, 原总字节数)。"""
    raw = text.encode("utf-8")
    total_bytes = len(raw)
    if max_bytes <= 0 or total_bytes <= max_bytes:
        return text, False, total_bytes

    clipped = raw[:max_bytes].decode("utf-8", errors="ignore")
    # 尽量在换行处截断，保持 diff 行完整可读
    last_newline = clipped.rfind("\n")
    if last_newline > 0:
        clipped = clipped[:last_newline]
    return clipped, True, total_bytes


def build_changes_report(
    repo_dir: Path,
    repo_name: str | None = None,
    branch: str | None = None,
    max_commits: int = 10,
    max_diff_kb: int = 80,
) -> str:
    """构造仓库近期变更摘要的纯文本 Markdown 报告。"""
    resolved_dir = repo_dir.resolve()
    display_name = repo_name or resolved_dir.name
    generated_at = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")

    lines: list[str] = [
        f"# {display_name} 最近变更摘要",
        "",
        f"- 生成时间: `{generated_at}`",
    ]

    inside_check = _run_git(resolved_dir, ["rev-parse", "--is-inside-work-tree"])
    if inside_check.returncode != 0 or inside_check.stdout.strip() != "true":
        lines.extend(
            [
                "- 状态: 当前目录不是有效的 Git 仓库，未能提取提交记录。",
                "",
            ]
        )
        return "\n".join(lines)

    head_sha_res = _run_git(resolved_dir, ["rev-parse", "--short", "HEAD"])
    if head_sha_res.returncode != 0:
        lines.extend(
            [
                "- 状态: 仓库尚无任何提交记录（空仓库）。",
                "",
            ]
        )
        return "\n".join(lines)

    head_sha = head_sha_res.stdout.strip()

    if not branch:
        branch_res = _run_git(resolved_dir, ["rev-parse", "--abbrev-ref", "HEAD"])
        branch = branch_res.stdout.strip() if branch_res.returncode == 0 else "unknown"

    head_subject_res = _run_git(resolved_dir, ["log", "-1", "--pretty=format:%s", "HEAD"])
    head_subject = head_subject_res.stdout.strip() if head_subject_res.returncode == 0 else ""

    lines.extend(
        [
            f"- 分支: `{branch}`",
            f"- 当前 HEAD: `{head_sha}` — {head_subject}",
            "",
            f"## 最近 {max_commits} 次提交记录",
            "",
        ]
    )

    log_res = _run_git(
        resolved_dir,
        [
            "log",
            f"-n{max(1, max_commits)}",
            "--stat",
            "--date=iso-strict",
            "--pretty=format:### %h | %ad | %an%n**%s**%n%b",
        ],
    )
    if log_res.returncode == 0 and log_res.stdout.strip():
        lines.append(log_res.stdout.strip())
    else:
        lines.append("_暂无可展示的提交历史。_")

    lines.extend(
        [
            "",
            "## 最新一次提交详细 Diff（HEAD）",
            "",
        ]
    )

    # 使用 git show HEAD 可兼容首次提交以及 fetch-depth=1 的浅克隆场景
    diff_res = _run_git(
        resolved_dir,
        ["show", "--format=", "--stat", "--patch", "HEAD"],
    )
    diff_text = diff_res.stdout.strip() if diff_res.returncode == 0 else ""

    if not diff_text:
        lines.append("_最新提交未包含文本文件改动（可能是空提交或纯二进制文件）。_")
    else:
        clipped_diff, truncated, total_bytes = _truncate_utf8_bytes(
            diff_text, max_diff_kb * 1024
        )
        lines.append("```diff")
        lines.append(clipped_diff)
        lines.append("```")
        if truncated:
            lines.extend(
                [
                    "",
                    (
                        f"> 注意：最新提交 diff 总大小为 {total_bytes / 1024:.1f} KB，"
                        f"已按上限 {max_diff_kb} KB 安全截断。"
                    ),
                ]
            )

    lines.append("")
    return "\n".join(lines)


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    """解析命令行参数。"""
    parser = argparse.ArgumentParser(
        description="提取 Git 仓库最近提交与最新一次改动 diff，输出 Markdown 摘要文件。"
    )
    parser.add_argument(
        "--repo-dir",
        default=".",
        help="目标 Git 仓库路径（默认为当前目录）",
    )
    parser.add_argument(
        "--output",
        required=True,
        help="输出文件路径",
    )
    parser.add_argument(
        "--repo-name",
        default=None,
        help="展示用的仓库名称（默认取目录名）",
    )
    parser.add_argument(
        "--branch",
        default=None,
        help="分支名称（默认自动检测当前 HEAD 所在分支）",
    )
    parser.add_argument(
        "--max-commits",
        type=int,
        default=10,
        help="提取最近多少条提交记录（默认 10）",
    )
    parser.add_argument(
        "--max-diff-kb",
        type=int,
        default=80,
        help="最新一次提交 diff 的最大输出体积（KB，默认 80）",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    """脚本入口。"""
    args = parse_args(argv)
    report = build_changes_report(
        repo_dir=Path(args.repo_dir),
        repo_name=args.repo_name,
        branch=args.branch,
        max_commits=args.max_commits,
        max_diff_kb=args.max_diff_kb,
    )
    output_path = Path(args.output)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(report, encoding="utf-8")
    print(f"[generate_changes] 已生成变更摘要: {output_path} ({len(report.encode('utf-8'))} 字节)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
