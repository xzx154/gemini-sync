#!/usr/bin/env python3
"""将本地文件同步到 Google Drive 指定文件夹（若同名文件已存在则原地覆盖以保留 File ID）。"""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import sys
import time
from typing import Any
from urllib import error, parse, request

TOKEN_ENDPOINT = "https://oauth2.googleapis.com/token"
DRIVE_FILES_ENDPOINT = "https://www.googleapis.com/drive/v3/files"
DRIVE_UPLOAD_ENDPOINT = "https://www.googleapis.com/upload/drive/v3/files"

RETRYABLE_STATUS_CODES = {429, 500, 502, 503, 504}


class DriveSyncError(RuntimeError):
    """Google Drive 同步过程中的显式异常。"""


def _request_with_retry(
    req: request.Request,
    timeout: int = 30,
    max_attempts: int = 3,
) -> tuple[int, dict[str, str], bytes]:
    """执行 HTTP 请求，对 429/5xx 与瞬时网络异常执行指数退避重试。"""
    last_exc: Exception | None = None
    for attempt in range(1, max_attempts + 1):
        try:
            with request.urlopen(req, timeout=timeout) as resp:
                status = getattr(resp, "status", 200)
                headers = {k.lower(): v for k, v in resp.headers.items()}
                body = resp.read()
                return status, headers, body
        except error.HTTPError as exc:
            err_body = exc.read().decode("utf-8", errors="replace")
            if exc.code in RETRYABLE_STATUS_CODES and attempt < max_attempts:
                last_exc = exc
                time.sleep(2 ** (attempt - 1))
                continue
            raise DriveSyncError(
                f"HTTP 请求失败 [{exc.code}] {req.get_method()} {req.full_url}: {err_body}"
            ) from exc
        except (error.URLError, TimeoutError, OSError) as exc:
            last_exc = exc
            if attempt < max_attempts:
                time.sleep(2 ** (attempt - 1))
                continue
            raise DriveSyncError(
                f"网络请求失败 {req.get_method()} {req.full_url}: {exc}"
            ) from exc

    raise DriveSyncError(f"请求重试耗尽: {last_exc}")


def refresh_access_token(
    client_id: str,
    client_secret: str,
    refresh_token: str,
    timeout: int = 30,
) -> str:
    """使用 OAuth2 Refresh Token 换取最新的 Access Token。"""
    payload = parse.urlencode(
        {
            "client_id": client_id,
            "client_secret": client_secret,
            "refresh_token": refresh_token,
            "grant_type": "refresh_token",
        }
    ).encode("utf-8")

    req = request.Request(
        TOKEN_ENDPOINT,
        data=payload,
        method="POST",
        headers={"Content-Type": "application/x-www-form-urlencoded"},
    )
    _, _, body = _request_with_retry(req, timeout=timeout)
    data = json.loads(body.decode("utf-8"))
    access_token = data.get("access_token")
    if not access_token:
        raise DriveSyncError(f"刷新 Access Token 响应中缺少 access_token: {data}")
    return str(access_token)


def escape_drive_query(value: str) -> str:
    """转义 Google Drive 搜索表达式中的反斜杠与单引号。"""
    return value.replace("\\", "\\\\").replace("'", "\\'")


def find_file_in_folder(
    access_token: str,
    folder_id: str,
    filename: str,
    timeout: int = 30,
) -> dict[str, Any] | None:
    """在指定 Google Drive 文件夹中按名称查找未删除文件，返回最新一条记录。"""
    escaped_name = escape_drive_query(filename)
    escaped_folder = escape_drive_query(folder_id)
    query = (
        f"name = '{escaped_name}' and '{escaped_folder}' in parents and trashed = false"
    )
    params = parse.urlencode(
        {
            "q": query,
            "orderBy": "modifiedTime desc",
            "pageSize": "5",
            "fields": "files(id,name,modifiedTime)",
            "supportsAllDrives": "true",
            "includeItemsFromAllDrives": "true",
        }
    )
    req = request.Request(
        f"{DRIVE_FILES_ENDPOINT}?{params}",
        method="GET",
        headers={"Authorization": f"Bearer {access_token}"},
    )
    _, _, body = _request_with_retry(req, timeout=timeout)
    data = json.loads(body.decode("utf-8"))
    files = data.get("files") or []
    return files[0] if files else None


def _init_resumable_session(
    access_token: str,
    url: str,
    method: str,
    metadata: dict[str, Any],
    content_type: str,
    content_length: int,
    timeout: int,
) -> str:
    """初始化 Google Drive Resumable Upload 会话并返回 Location 上传地址。"""
    req = request.Request(
        url,
        data=json.dumps(metadata).encode("utf-8"),
        method=method,
        headers={
            "Authorization": f"Bearer {access_token}",
            "Content-Type": "application/json; charset=UTF-8",
            "X-Upload-Content-Type": content_type,
            "X-Upload-Content-Length": str(content_length),
        },
    )
    _, headers, _ = _request_with_retry(req, timeout=timeout)
    upload_url = headers.get("location")
    if not upload_url:
        raise DriveSyncError("Google Drive Resumable Upload 初始化响应缺少 Location 头")
    return upload_url


def upload_or_update_file(
    access_token: str,
    folder_id: str,
    local_path: Path,
    remote_name: str,
    mime_type: str = "text/plain; charset=utf-8",
    timeout: int = 120,
) -> dict[str, Any]:
    """上传本地文件至目标文件夹；若同名文件已存在则通过 PATCH 原地覆盖内容。"""
    if not local_path.is_file():
        raise FileNotFoundError(f"待上传的本地文件不存在: {local_path}")

    content_bytes = local_path.read_bytes()
    content_length = len(content_bytes)
    existing = find_file_in_folder(access_token, folder_id, remote_name, timeout=30)

    if existing:
        file_id = str(existing["id"])
        init_url = (
            f"{DRIVE_UPLOAD_ENDPOINT}/{parse.quote(file_id, safe='')}"
            "?uploadType=resumable&supportsAllDrives=true"
        )
        init_method = "PATCH"
        # 更新已有文件时保留原位置和 File ID，仅刷新 MIME 类型与内容
        metadata = {"mimeType": mime_type}
        action = "updated"
    else:
        init_url = f"{DRIVE_UPLOAD_ENDPOINT}?uploadType=resumable&supportsAllDrives=true"
        init_method = "POST"
        metadata = {
            "name": remote_name,
            "parents": [folder_id],
            "mimeType": mime_type,
        }
        action = "created"

    upload_url = _init_resumable_session(
        access_token=access_token,
        url=init_url,
        method=init_method,
        metadata=metadata,
        content_type=mime_type,
        content_length=content_length,
        timeout=timeout,
    )

    put_headers: dict[str, str] = {
        "Content-Type": mime_type,
        "Content-Length": str(content_length),
    }
    if content_length > 0:
        put_headers["Content-Range"] = f"bytes 0-{content_length - 1}/{content_length}"

    put_req = request.Request(
        upload_url,
        data=content_bytes,
        method="PUT",
        headers=put_headers,
    )
    _, _, body = _request_with_retry(put_req, timeout=timeout)
    result = json.loads(body.decode("utf-8")) if body else {}

    return {
        "id": result.get("id") or (existing["id"] if existing else None),
        "name": result.get("name") or remote_name,
        "action": action,
        "size_bytes": content_length,
    }


def _parse_file_spec(spec: str) -> tuple[Path, str]:
    """解析 '<本地路径>[:<远端文件名>]' 参数，兼容 Windows 盘符路径（如 C:\\...）。"""
    # 在 Windows 下存在 'C:\\foo.txt:bar.txt' 的可能，因此只在盘符冒号之后查找分隔符
    search_start = 2 if len(spec) >= 2 and spec[1] == ":" and spec[0].isalpha() else 0
    sep_idx = spec.find(":", search_start)
    if sep_idx == -1:
        local = Path(spec)
        return local, local.name
    local = Path(spec[:sep_idx])
    remote = spec[sep_idx + 1 :].strip() or local.name
    return local, remote


def _require_env(name: str) -> str:
    """读取必需的环境变量，缺失时给出明确提示。"""
    value = os.environ.get(name, "").strip()
    if not value:
        raise DriveSyncError(f"缺少必需的环境变量: {name}")
    return value


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    """解析命令行参数。"""
    parser = argparse.ArgumentParser(
        description="使用 Google Drive OAuth2 Refresh Token 上传或原地覆盖更新文件。"
    )
    parser.add_argument(
        "--file",
        dest="files",
        action="append",
        required=True,
        help="待同步文件，格式为 '<本地路径>' 或 '<本地路径>:<远端文件名>'，可重复指定。",
    )
    parser.add_argument(
        "--mime-type",
        default="text/plain; charset=utf-8",
        help="上传文件的 MIME 类型（默认 text/plain; charset=utf-8）",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    """脚本入口。"""
    args = parse_args(argv)
    client_id = _require_env("GOOGLE_CLIENT_ID")
    client_secret = _require_env("GOOGLE_CLIENT_SECRET")
    refresh_token = _require_env("GOOGLE_REFRESH_TOKEN")
    folder_id = _require_env("GOOGLE_DRIVE_FOLDER_ID")

    access_token = refresh_access_token(client_id, client_secret, refresh_token)
    for spec in args.files:
        local_path, remote_name = _parse_file_spec(spec)
        res = upload_or_update_file(
            access_token=access_token,
            folder_id=folder_id,
            local_path=local_path,
            remote_name=remote_name,
            mime_type=args.mime_type,
        )
        action_cn = "原地覆盖更新" if res["action"] == "updated" else "新建文件"
        print(
            f"[sync_to_drive] {action_cn}: {res['name']} "
            f"(file_id={res['id']}, size={res['size_bytes']} 字节)"
        )
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as exc:
        print(f"[sync_to_drive] 错误: {exc}", file=sys.stderr)
        sys.exit(1)
