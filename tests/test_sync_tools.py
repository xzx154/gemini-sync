"""同步工具脚本的单元测试（覆盖变更提取、Drive 上传覆盖、OAuth 解析与仓库接入）。"""

from __future__ import annotations

import io
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest import mock
from urllib import error

# 将 scripts 目录加入导入路径，便于直接测试核心函数
PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT / "scripts"))

import generate_changes  # noqa: E402
import get_refresh_token  # noqa: E402
import setup_repo  # noqa: E402
import sync_to_drive  # noqa: E402


class _FakeHTTPResponse:
    """模拟 urllib.request.urlopen 返回的上下文管理器。"""

    def __init__(self, status: int, headers: dict[str, str], body: bytes) -> None:
        self.status = status
        self.headers = headers
        self._body = body

    def read(self) -> bytes:
        return self._body

    def __enter__(self) -> _FakeHTTPResponse:
        return self

    def __exit__(self, exc_type, exc, tb) -> bool:
        return False


def _git(cwd: Path, *args: str) -> None:
    """在测试临时目录中运行 git 命令。"""
    subprocess.run(
        ["git", *args],
        cwd=str(cwd),
        check=True,
        capture_output=True,
        text=True,
        encoding="utf-8",
    )


class TestGenerateChanges(unittest.TestCase):
    """测试 generate_changes.py 的正常与边界行为。"""

    def test_non_git_directory_graceful_fallback(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            report = generate_changes.build_changes_report(Path(tmp), repo_name="demo")
            self.assertIn("# demo 最近变更摘要", report)
            self.assertIn("不是有效的 Git 仓库", report)

    def test_single_commit_and_truncation(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            _git(repo, "init", "-b", "main")
            _git(repo, "config", "user.name", "Tester")
            _git(repo, "config", "user.email", "tester@example.com")

            (repo / "hello.py").write_text("print('hi')\n", encoding="utf-8")
            _git(repo, "add", "hello.py")
            _git(repo, "commit", "-m", "feat: 初始提交")

            report = generate_changes.build_changes_report(
                repo, repo_name="owner/demo", max_commits=5, max_diff_kb=80
            )
            self.assertIn("# owner/demo 最近变更摘要", report)
            self.assertIn("分支: `main`", report)
            self.assertIn("feat: 初始提交", report)
            self.assertIn("print('hi')", report)

            # 第二次提交写入超大文本，验证 UTF-8 字节截断保护
            big_lines = "\n".join(f"line_{i} = '中文测试内容_{i}'" for i in range(600))
            (repo / "big.py").write_text(big_lines + "\n", encoding="utf-8")
            _git(repo, "add", "big.py")
            _git(repo, "commit", "-m", "chore: 大文件提交")

            clipped_report = generate_changes.build_changes_report(
                repo, repo_name="owner/demo", max_commits=2, max_diff_kb=2
            )
            self.assertIn("已按上限 2 KB 安全截断", clipped_report)
            self.assertIn("chore: 大文件提交", clipped_report)
            self.assertIn("feat: 初始提交", clipped_report)


class TestSyncToDrive(unittest.TestCase):
    """测试 sync_to_drive.py 的查重、覆盖更新、新建与重试逻辑。"""

    def test_escape_drive_query(self) -> None:
        self.assertEqual(
            sync_to_drive.escape_drive_query(r"a'b\c"),
            r"a\'b\\c",
        )

    def test_parse_file_spec_windows_and_unix(self) -> None:
        local1, remote1 = sync_to_drive._parse_file_spec(r"C:\tmp\out.txt:repo_codebase.txt")
        self.assertEqual(local1, Path(r"C:\tmp\out.txt"))
        self.assertEqual(remote1, "repo_codebase.txt")

        local2, remote2 = sync_to_drive._parse_file_spec("/tmp/repo_changes.txt")
        self.assertEqual(local2, Path("/tmp/repo_changes.txt"))
        self.assertEqual(remote2, "repo_changes.txt")

    def test_refresh_access_token_success_and_error(self) -> None:
        with mock.patch(
            "sync_to_drive.request.urlopen",
            return_value=_FakeHTTPResponse(
                200, {}, json.dumps({"access_token": "tok_123"}).encode("utf-8")
            ),
        ):
            token = sync_to_drive.refresh_access_token("cid", "csec", "rtok")
            self.assertEqual(token, "tok_123")

        with mock.patch(
            "sync_to_drive.request.urlopen",
            return_value=_FakeHTTPResponse(200, {}, json.dumps({}).encode("utf-8")),
        ):
            with self.assertRaises(sync_to_drive.DriveSyncError):
                sync_to_drive.refresh_access_token("cid", "csec", "rtok")

    def test_upload_updates_existing_file_in_place(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            local_file = Path(tmp) / "demo_codebase.txt"
            local_file.write_text("updated content", encoding="utf-8")

            calls: list[tuple[str, str, str | None]] = []

            def fake_urlopen(req, timeout=30):
                method = req.get_method()
                url = req.full_url
                body = req.data.decode("utf-8", errors="replace") if req.data else None
                calls.append((method, url, body))

                if method == "GET" and "drive/v3/files" in url:
                    return _FakeHTTPResponse(
                        200,
                        {},
                        json.dumps(
                            {"files": [{"id": "existing_file_id", "name": "demo_codebase.txt"}]}
                        ).encode("utf-8"),
                    )
                if method == "PATCH" and "existing_file_id" in url:
                    return _FakeHTTPResponse(
                        200,
                        {"Location": "https://upload.example.com/session_patch"},
                        b"",
                    )
                if method == "PUT" and url == "https://upload.example.com/session_patch":
                    return _FakeHTTPResponse(
                        200,
                        {},
                        json.dumps(
                            {"id": "existing_file_id", "name": "demo_codebase.txt"}
                        ).encode("utf-8"),
                    )
                raise AssertionError(f"未预期的请求: {method} {url}")

            with mock.patch("sync_to_drive.request.urlopen", side_effect=fake_urlopen):
                res = sync_to_drive.upload_or_update_file(
                    access_token="tok",
                    folder_id="folder_1",
                    local_path=local_file,
                    remote_name="demo_codebase.txt",
                )

            self.assertEqual(res["action"], "updated")
            self.assertEqual(res["id"], "existing_file_id")
            self.assertEqual([c[0] for c in calls], ["GET", "PATCH", "PUT"])

    def test_upload_creates_new_file_when_missing(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            local_file = Path(tmp) / "new_changes.txt"
            local_file.write_text("brand new", encoding="utf-8")

            calls: list[tuple[str, str, str | None]] = []

            def fake_urlopen(req, timeout=30):
                method = req.get_method()
                url = req.full_url
                body = req.data.decode("utf-8", errors="replace") if req.data else None
                calls.append((method, url, body))

                if method == "GET":
                    return _FakeHTTPResponse(200, {}, json.dumps({"files": []}).encode("utf-8"))
                if method == "POST":
                    meta = json.loads(body or "{}")
                    self.assertEqual(meta["parents"], ["folder_99"])
                    self.assertEqual(meta["name"], "new_changes.txt")
                    return _FakeHTTPResponse(
                        200,
                        {"Location": "https://upload.example.com/session_post"},
                        b"",
                    )
                if method == "PUT":
                    return _FakeHTTPResponse(
                        200,
                        {},
                        json.dumps({"id": "new_id_456", "name": "new_changes.txt"}).encode("utf-8"),
                    )
                raise AssertionError(f"未预期的请求: {method} {url}")

            with mock.patch("sync_to_drive.request.urlopen", side_effect=fake_urlopen):
                res = sync_to_drive.upload_or_update_file(
                    access_token="tok",
                    folder_id="folder_99",
                    local_path=local_file,
                    remote_name="new_changes.txt",
                )

            self.assertEqual(res["action"], "created")
            self.assertEqual(res["id"], "new_id_456")
            self.assertEqual([c[0] for c in calls], ["GET", "POST", "PUT"])

    def test_retry_on_429_then_succeed(self) -> None:
        attempts = {"count": 0}

        def fake_urlopen(req, timeout=30):
            attempts["count"] += 1
            if attempts["count"] == 1:
                raise error.HTTPError(
                    req.full_url,
                    429,
                    "Too Many Requests",
                    hdrs={},
                    fp=io.BytesIO(b"rate limited"),
                )
            return _FakeHTTPResponse(
                200, {}, json.dumps({"access_token": "ok_after_retry"}).encode("utf-8")
            )

        with (
            mock.patch("sync_to_drive.request.urlopen", side_effect=fake_urlopen),
            mock.patch("sync_to_drive.time.sleep", return_value=None),
        ):
            token = sync_to_drive.refresh_access_token("cid", "csec", "rtok")
            self.assertEqual(token, "ok_after_retry")
            self.assertEqual(attempts["count"], 2)


class TestGetRefreshTokenAndSetupRepo(unittest.TestCase):
    """测试 get_refresh_token.py 与 setup_repo.py 的核心逻辑。"""

    def test_load_oauth_client_credentials_formats(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            p1 = Path(tmp) / "installed.json"
            p1.write_text(
                json.dumps({"installed": {"client_id": "id1", "client_secret": "sec1"}}),
                encoding="utf-8",
            )
            self.assertEqual(get_refresh_token.load_oauth_client_credentials(p1), ("id1", "sec1"))

            p2 = Path(tmp) / "web.json"
            p2.write_text(
                json.dumps({"web": {"client_id": "id2", "client_secret": "sec2"}}),
                encoding="utf-8",
            )
            self.assertEqual(get_refresh_token.load_oauth_client_credentials(p2), ("id2", "sec2"))

    def test_setup_target_repo_and_force_overwrite(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "my-app"
            target.mkdir()

            wf = setup_repo.setup_target_repo(
                target_dir=target,
                action_repo="xzx154/gemini-sync",
                action_ref="main",
                branches=["main", "dev"],
                file_prefix="custom-prefix",
            )
            self.assertTrue(wf.is_file())
            content = wf.read_text(encoding="utf-8")
            self.assertIn("uses: xzx154/gemini-sync@main", content)
            self.assertIn("file-prefix: custom-prefix", content)
            self.assertIn("- dev", content)

            with self.assertRaises(FileExistsError):
                setup_repo.setup_target_repo(
                    target_dir=target,
                    action_repo="xzx154/gemini-sync",
                )

            setup_repo.setup_target_repo(
                target_dir=target,
                action_repo="xzx154/gemini-sync",
                force=True,
            )
            self.assertNotIn("file-prefix:", wf.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
