#!/usr/bin/env python3
"""一次性本地 OAuth2 授权助手：获取 Google Refresh Token 并自动创建 Drive 同步目录。"""

from __future__ import annotations

import argparse
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
from pathlib import Path
import secrets
import sys
import threading
from typing import Any
from urllib import error, parse, request
import webbrowser

AUTH_ENDPOINT = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_ENDPOINT = "https://oauth2.googleapis.com/token"
DRIVE_FILES_ENDPOINT = "https://www.googleapis.com/drive/v3/files"
# 使用最小权限范围：仅允许访问本应用创建的文件和目录，不读取盘中其他文件
OAUTH_SCOPE = "https://www.googleapis.com/auth/drive.file"
FOLDER_MIME_TYPE = "application/vnd.google-apps.folder"


def load_oauth_client_credentials(json_path: Path) -> tuple[str, str]:
    """解析 Google Cloud Console 下载的 client_secret*.json（兼容 installed/web）。"""
    data = json.loads(json_path.read_text(encoding="utf-8"))
    section: dict[str, Any] | None = None
    if isinstance(data, dict):
        if "installed" in data and isinstance(data["installed"], dict):
            section = data["installed"]
        elif "web" in data and isinstance(data["web"], dict):
            section = data["web"]
        elif "client_id" in data and "client_secret" in data:
            section = data

    if not section:
        raise ValueError(f"无法识别的 OAuth 客户端凭证文件格式: {json_path}")

    client_id = str(section.get("client_id", "")).strip()
    client_secret = str(section.get("client_secret", "")).strip()
    if not client_id or not client_secret:
        raise ValueError(f"凭证文件缺少 client_id 或 client_secret: {json_path}")
    return client_id, client_secret


def _http_json(
    url: str,
    method: str = "GET",
    headers: dict[str, str] | None = None,
    data: bytes | None = None,
) -> dict[str, Any]:
    """发送 HTTP 请求并解析 JSON 响应。"""
    req = request.Request(url, data=data, method=method, headers=headers or {})
    try:
        with request.urlopen(req, timeout=30) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"Google API 请求失败 [{exc.code}]: {detail}") from exc


def exchange_code_for_tokens(
    client_id: str,
    client_secret: str,
    code: str,
    redirect_uri: str,
) -> dict[str, Any]:
    """用授权码换取 access_token 与 refresh_token。"""
    payload = parse.urlencode(
        {
            "code": code,
            "client_id": client_id,
            "client_secret": client_secret,
            "redirect_uri": redirect_uri,
            "grant_type": "authorization_code",
        }
    ).encode("utf-8")
    return _http_json(
        TOKEN_ENDPOINT,
        method="POST",
        headers={"Content-Type": "application/x-www-form-urlencoded"},
        data=payload,
    )


def ensure_drive_folder(access_token: str, folder_name: str) -> tuple[str, bool]:
    """在 Drive 根目录查找或创建目标同步文件夹，返回 (folder_id, 是否新建)。"""
    escaped = folder_name.replace("\\", "\\\\").replace("'", "\\'")
    query = (
        f"name = '{escaped}' and mimeType = '{FOLDER_MIME_TYPE}' "
        "and 'root' in parents and trashed = false"
    )
    params = parse.urlencode(
        {
            "q": query,
            "pageSize": "5",
            "fields": "files(id,name)",
        }
    )
    res = _http_json(
        f"{DRIVE_FILES_ENDPOINT}?{params}",
        method="GET",
        headers={"Authorization": f"Bearer {access_token}"},
    )
    files = res.get("files") or []
    if files:
        return str(files[0]["id"]), False

    created = _http_json(
        f"{DRIVE_FILES_ENDPOINT}?fields=id,name",
        method="POST",
        headers={
            "Authorization": f"Bearer {access_token}",
            "Content-Type": "application/json; charset=UTF-8",
        },
        data=json.dumps(
            {
                "name": folder_name,
                "mimeType": FOLDER_MIME_TYPE,
                "parents": ["root"],
            }
        ).encode("utf-8"),
    )
    return str(created["id"]), True


def _wait_for_oauth_callback(auth_url_builder, expected_state: str) -> tuple[str, str]:
    """启动本地临时回环 HTTP 服务接收 Google OAuth 回调，返回 (code, redirect_uri)。"""
    result: dict[str, str] = {}
    done_event = threading.Event()

    class CallbackHandler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            parsed = parse.urlparse(self.path)
            if parsed.path != "/callback":
                self.send_response(404)
                self.end_headers()
                return

            qs = parse.parse_qs(parsed.query)
            state = (qs.get("state") or [""])[0]
            err = (qs.get("error") or [""])[0]
            code = (qs.get("code") or [""])[0]

            if err:
                result["error"] = err
                html = f"<h2>授权失败：{err}</h2><p>请返回终端查看详情。</p>"
            elif state != expected_state:
                result["error"] = "state_mismatch"
                html = "<h2>安全校验失败（state 不匹配）</h2><p>请重新运行授权脚本。</p>"
            elif not code:
                result["error"] = "missing_code"
                html = "<h2>未收到授权码 code</h2><p>请重新授权。</p>"
            else:
                result["code"] = code
                html = "<h2>授权成功！</h2><p>可以关闭此浏览器标签页，返回终端查看结果。</p>"

            body = f"<html><meta charset='utf-8'><body>{html}</body></html>".encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            done_event.set()

        def log_message(self, format: str, *args: object) -> None:
            # 屏蔽标准 HTTP 访问日志，保持终端输出清爽
            return

    server = HTTPServer(("127.0.0.1", 0), CallbackHandler)
    port = server.server_address[1]
    redirect_uri = f"http://127.0.0.1:{port}/callback"
    auth_url = auth_url_builder(redirect_uri)

    print("\n请在浏览器中完成 Google 账号授权（如浏览器未自动打开，请手动复制下方链接）：")
    print(f"\n{auth_url}\n")
    try:
        webbrowser.open(auth_url)
    except Exception:
        pass

    server_thread = threading.Thread(target=server.serve_forever, daemon=True)
    server_thread.start()
    try:
        if not done_event.wait(timeout=300):
            raise TimeoutError("等待浏览器 OAuth 授权回调超时（超过 300 秒）")
    finally:
        server.shutdown()
        server.server_close()

    if "error" in result:
        raise RuntimeError(f"OAuth 授权未完成: {result['error']}")
    return result["code"], redirect_uri


def _save_env_secrets(env_path: Path, values: dict[str, str]) -> None:
    """将 4 个凭证以 KEY=VALUE 格式保存到本地 .env.secrets 文件。"""
    lines = [
        "# Google Drive OAuth2 凭证（已被 .gitignore 忽略，切勿提交到仓库）",
        *(f"{k}={v}" for k, v in values.items()),
        "",
    ]
    env_path.write_text("\n".join(lines), encoding="utf-8")


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    """解析命令行参数。"""
    parser = argparse.ArgumentParser(
        description="获取 Google Drive OAuth2 Refresh Token 并创建 Gemini-Codebases 目录。"
    )
    parser.add_argument(
        "--credentials",
        default=None,
        help="从 Google Cloud Console 下载的 client_secret_*.json 路径（可选）",
    )
    parser.add_argument(
        "--folder-name",
        default="Gemini-Codebases",
        help="在 Google Drive 根目录自动创建或复用的同步目录名（默认 Gemini-Codebases）",
    )
    parser.add_argument(
        "--save-env",
        default=".env.secrets",
        help="本地保存凭证的文件路径（默认 .env.secrets）",
    )
    parser.add_argument(
        "--no-save",
        action="store_true",
        help="仅在终端打印凭证，不写入本地文件",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    """脚本入口。"""
    args = parse_args(argv)

    if args.credentials:
        client_id, client_secret = load_oauth_client_credentials(Path(args.credentials))
    else:
        print("请输入 Google Cloud Console 中「桌面应用」类型的 OAuth 客户端信息：")
        client_id = input("GOOGLE_CLIENT_ID: ").strip()
        client_secret = input("GOOGLE_CLIENT_SECRET: ").strip()

    if not client_id or not client_secret:
        print("错误: Client ID 和 Client Secret 不能为空。", file=sys.stderr)
        return 1

    state = secrets.token_urlsafe(24)

    def build_auth_url(redirect_uri: str) -> str:
        params = parse.urlencode(
            {
                "client_id": client_id,
                "redirect_uri": redirect_uri,
                "response_type": "code",
                "scope": OAUTH_SCOPE,
                "access_type": "offline",
                "prompt": "consent",
                "state": state,
            }
        )
        return f"{AUTH_ENDPOINT}?{params}"

    code, redirect_uri = _wait_for_oauth_callback(build_auth_url, state)
    tokens = exchange_code_for_tokens(client_id, client_secret, code, redirect_uri)
    refresh_token = str(tokens.get("refresh_token", "")).strip()
    access_token = str(tokens.get("access_token", "")).strip()

    if not refresh_token:
        raise RuntimeError(
            "Google 未返回 refresh_token。请先到 Google 账号权限管理撤销该应用授权后重试。"
        )
    if not access_token:
        raise RuntimeError("Google 未返回 access_token。")

    folder_id, created = ensure_drive_folder(access_token, args.folder_name)
    folder_tip = "已新建文件夹" if created else "已复用现有文件夹"

    secrets_map = {
        "GOOGLE_CLIENT_ID": client_id,
        "GOOGLE_CLIENT_SECRET": client_secret,
        "GOOGLE_REFRESH_TOKEN": refresh_token,
        "GOOGLE_DRIVE_FOLDER_ID": folder_id,
    }

    print("\n================ 配置获取成功 ================")
    print(f"Google Drive 目录: {args.folder_name} ({folder_tip})")
    print("请将以下 4 个 Secrets 配置到你的 GitHub 仓库（或 Organization Secrets）：\n")
    for k, v in secrets_map.items():
        print(f"{k}={v}")
    print("==============================================")

    if not args.no_save:
        env_path = Path(args.save_env)
        _save_env_secrets(env_path, secrets_map)
        print(f"\n已保存到本地文件: {env_path.resolve()}（已在 .gitignore 中忽略）")
        print("后续接入新仓库时，可通过 scripts/setup_repo.py --push-secrets 自动注入。")

    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as exc:
        print(f"[get_refresh_token] 错误: {exc}", file=sys.stderr)
        sys.exit(1)
