#!/usr/bin/env python3
"""LAN File Share — 局域网临时文件传输站（仅使用 Python 标准库）。"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import socket
import sys
import threading
import time
import uuid
import webbrowser
from datetime import datetime
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, quote, urlparse

BASE_DIR = Path(__file__).resolve().parent
STATIC_DIR = BASE_DIR / "static"
DEFAULT_UPLOAD_DIR = BASE_DIR / "uploads"
CHUNK_SIZE = 256 * 1024
MAX_NAME_LENGTH = 200
ID_RE = re.compile(r"^[0-9a-f]{16}$")
INVALID_NAME_RE = re.compile(r'[\\/:*?"<>|\x00-\x1f\x7f]')
ALLOWED_STATIC = {".html", ".css", ".js", ".svg", ".ico"}
MIME_TYPES = {
    ".html": "text/html; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".js": "application/javascript; charset=utf-8",
    ".svg": "image/svg+xml",
    ".ico": "image/x-icon",
}


def format_size(num: float) -> str:
    units = ["B", "KB", "MB", "GB", "TB"]
    value = float(num)
    for unit in units:
        if abs(value) < 1024 or unit == units[-1]:
            return f"{value:.0f} {unit}" if unit == "B" else f"{value:.1f} {unit}"
        value /= 1024
    return f"{value:.1f} TB"


def sanitize_filename(raw: str) -> str:
    name = os.path.basename(raw.replace("\\", "/").strip())
    name = INVALID_NAME_RE.sub("_", name).strip(" .")
    if not name:
        name = "未命名文件"
    if len(name) > MAX_NAME_LENGTH:
        stem, ext = os.path.splitext(name)
        ext = ext[:20]
        name = stem[: MAX_NAME_LENGTH - len(ext)] + ext
    return name


def content_disposition(filename: str) -> str:
    ascii_name = filename.encode("ascii", "ignore").decode("ascii")
    ascii_name = re.sub(r"[^A-Za-z0-9 ._()\-\[\]]", "_", ascii_name).strip() or "download"
    return f"attachment; filename=\"{ascii_name}\"; filename*=UTF-8''{quote(filename)}"


def lan_ips() -> list[str]:
    ips: list[str] = []
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            sock.connect(("8.8.8.8", 80))
            ips.append(sock.getsockname()[0])
    except OSError:
        pass
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            ip = info[4][0]
            if not ip.startswith("127.") and ip not in ips:
                ips.append(ip)
    except OSError:
        pass
    return ips


class FileStore:
    """上传文件的元数据与磁盘管理（线程安全）。"""

    def __init__(self, directory: Path, ttl_hours: float = 0.0):
        self.dir = Path(directory)
        self.dir.mkdir(parents=True, exist_ok=True)
        self.index_path = self.dir / "index.json"
        self.ttl_seconds = max(0.0, float(ttl_hours)) * 3600.0
        self.lock = threading.Lock()
        self.items: dict[str, dict] = {}
        self._load()

    def _load(self) -> None:
        if self.index_path.exists():
            try:
                data = json.loads(self.index_path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                data = []
            for item in data if isinstance(data, list) else []:
                if isinstance(item, dict) and ID_RE.match(str(item.get("id", ""))):
                    self.items[item["id"]] = item
        self.cleanup_expired()
        changed = False
        for file_id in list(self.items):
            if not self.file_path(file_id).is_file():
                self.items.pop(file_id, None)
                changed = True
        if changed:
            with self.lock:
                self._save()

    def _save(self) -> None:
        tmp_path = self.index_path.with_suffix(".json.tmp")
        tmp_path.write_text(
            json.dumps(list(self.items.values()), ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        os.replace(tmp_path, self.index_path)

    def _is_expired(self, item: dict, now: float) -> bool:
        if self.ttl_seconds <= 0:
            return False
        return now - float(item.get("uploaded_ts", 0)) > self.ttl_seconds

    def file_path(self, file_id: str) -> Path:
        return self.dir / file_id

    def cleanup_expired(self) -> int:
        with self.lock:
            now = time.time()
            expired = [fid for fid, it in self.items.items() if self._is_expired(it, now)]
            for file_id in expired:
                self.items.pop(file_id, None)
                self.file_path(file_id).unlink(missing_ok=True)
            if expired:
                self._save()
            return len(expired)

    def _unique_name(self, name: str) -> str:
        taken = {it["name"] for it in self.items.values()}
        if name not in taken:
            return name
        stem, ext = os.path.splitext(name)
        index = 1
        while f"{stem} ({index}){ext}" in taken:
            index += 1
        return f"{stem} ({index}){ext}"

    def commit(self, file_id: str, name: str, part_path: Path, size: int) -> dict:
        with self.lock:
            unique_name = self._unique_name(name)
            os.replace(part_path, self.file_path(file_id))
            now = time.time()
            item = {
                "id": file_id,
                "name": unique_name,
                "size": size,
                "uploaded_ts": now,
                "uploaded_at": datetime.fromtimestamp(now).astimezone().isoformat(timespec="seconds"),
            }
            self.items[file_id] = item
            self._save()
            return item

    def get(self, file_id: str) -> dict | None:
        if not ID_RE.match(file_id):
            return None
        self.cleanup_expired()
        with self.lock:
            return self.items.get(file_id)

    def delete(self, file_id: str) -> bool:
        with self.lock:
            item = self.items.pop(file_id, None)
            if item is None:
                return False
            self.file_path(file_id).unlink(missing_ok=True)
            self._save()
            return True

    def list(self) -> list[dict]:
        self.cleanup_expired()
        with self.lock:
            items = sorted(self.items.values(), key=lambda it: it.get("uploaded_ts", 0), reverse=True)
            return [dict(it) for it in items]


class RequestHandler(BaseHTTPRequestHandler):
    server_version = "LanFileShare/1.0"
    protocol_version = "HTTP/1.1"

    store: FileStore = None  # type: ignore[assignment]
    max_bytes: int = 4 * 1024 * 1024 * 1024
    _head_only = False

    def log_message(self, fmt: str, *args: object) -> None:
        timestamp = time.strftime("%H:%M:%S")
        sys.stderr.write(f"[{timestamp}] {self.address_string()} - {fmt % args}\n")

    def do_HEAD(self) -> None:
        self._head_only = True
        try:
            self.do_GET()
        finally:
            self._head_only = False

    def do_GET(self) -> None:
        path = urlparse(self.path).path
        if path in ("/", "/index.html"):
            self._serve_static("index.html")
        elif path == "/api/info":
            self._handle_info()
        elif path == "/api/files":
            self._handle_list_files()
        elif path.startswith("/files/"):
            self._handle_download(path[len("/files/"):])
        elif path.startswith("/"):
            self._serve_static(path.lstrip("/"))
        else:
            self._send_error_json(HTTPStatus.NOT_FOUND, "未找到")

    def do_POST(self) -> None:
        parsed = urlparse(self.path)
        if parsed.path == "/api/upload":
            self._handle_upload(parsed.query)
        else:
            self.close_connection = True
            self._send_error_json(HTTPStatus.NOT_FOUND, "未找到")

    def do_DELETE(self) -> None:
        prefix = "/api/files/"
        path = urlparse(self.path).path
        if not path.startswith(prefix):
            self._send_error_json(HTTPStatus.NOT_FOUND, "未找到")
            return
        file_id = path[len(prefix):].strip("/")
        if not ID_RE.match(file_id):
            self._send_error_json(HTTPStatus.BAD_REQUEST, "文件 ID 无效")
            return
        if not self.store.delete(file_id):
            self._send_error_json(HTTPStatus.NOT_FOUND, "文件不存在")
            return
        self._send_json(HTTPStatus.OK, {"ok": True})

    def _serve_static(self, name: str) -> None:
        if "/" in name or "\\" in name or ".." in name:
            self._send_error_json(HTTPStatus.NOT_FOUND, "未找到")
            return
        target = (STATIC_DIR / name).resolve()
        if (
            target.parent != STATIC_DIR.resolve()
            or target.suffix.lower() not in ALLOWED_STATIC
            or not target.is_file()
        ):
            self._send_error_json(HTTPStatus.NOT_FOUND, "未找到")
            return
        data = target.read_bytes()
        content_type = MIME_TYPES.get(target.suffix.lower(), "application/octet-stream")
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-cache")
        self.end_headers()
        if self._head_only:
            return
        try:
            self.wfile.write(data)
        except (BrokenPipeError, ConnectionResetError):
            self.close_connection = True

    def _handle_info(self) -> None:
        host, port = self.server.server_address[:2]
        urls = [f"http://127.0.0.1:{port}"]
        if host in ("0.0.0.0", "::", ""):
            urls += [f"http://{ip}:{port}" for ip in lan_ips()]
        elif not host.startswith("127."):
            urls.append(f"http://{host}:{port}")
        self._send_json(
            HTTPStatus.OK,
            {
                "max_bytes": self.max_bytes,
                "ttl_hours": self.store.ttl_seconds / 3600.0,
                "urls": urls,
            },
        )

    def _handle_list_files(self) -> None:
        files = []
        for item in self.store.list():
            entry = dict(item)
            entry["download_url"] = f"/files/{item['id']}"
            files.append(entry)
        self._send_json(
            HTTPStatus.OK,
            {
                "files": files,
                "max_bytes": self.max_bytes,
                "ttl_hours": self.store.ttl_seconds / 3600.0,
            },
        )

    def _handle_download(self, raw_id: str) -> None:
        file_id = raw_id.strip("/")
        item = self.store.get(file_id) if ID_RE.match(file_id) else None
        if item is None:
            self._send_error_json(HTTPStatus.NOT_FOUND, "文件不存在或已过期")
            return
        file_path = self.store.file_path(file_id)
        try:
            file_size = file_path.stat().st_size
        except OSError:
            self._send_error_json(HTTPStatus.NOT_FOUND, "文件不存在或已过期")
            return
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", "application/octet-stream")
        self.send_header("Content-Length", str(file_size))
        self.send_header("Content-Disposition", content_disposition(item["name"]))
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        if self._head_only:
            return
        try:
            with file_path.open("rb") as fh:
                shutil.copyfileobj(fh, self.wfile, CHUNK_SIZE)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            self.close_connection = True

    def _discard_body(self, length: int, limit: int = 4 * 1024 * 1024) -> None:
        remaining = min(length, limit)
        while remaining > 0:
            chunk = self.rfile.read(min(CHUNK_SIZE, remaining))
            if not chunk:
                break
            remaining -= len(chunk)
        if length > limit:
            self.close_connection = True

    def _handle_upload(self, query: str) -> None:
        values = parse_qs(query).get("name") or [""]
        clean_name = sanitize_filename(values[0])
        raw_length = self.headers.get("Content-Length")
        if raw_length is None:
            self.close_connection = True
            self._send_error_json(HTTPStatus.LENGTH_REQUIRED, "缺少 Content-Length")
            return
        try:
            length = int(raw_length)
        except ValueError:
            self.close_connection = True
            self._send_error_json(HTTPStatus.BAD_REQUEST, "Content-Length 无效")
            return
        if length < 0:
            self.close_connection = True
            self._send_error_json(HTTPStatus.BAD_REQUEST, "Content-Length 无效")
            return
        if length > self.max_bytes:
            self._discard_body(length)
            self._send_error_json(
                HTTPStatus.REQUEST_ENTITY_TOO_LARGE,
                f"文件超过大小限制（最大 {format_size(self.max_bytes)}）",
            )
            return

        file_id = uuid.uuid4().hex[:16]
        part_path = self.store.dir / f"{file_id}.part"
        remaining = length
        try:
            with part_path.open("wb") as fh:
                while remaining > 0:
                    chunk = self.rfile.read(min(CHUNK_SIZE, remaining))
                    if not chunk:
                        raise ConnectionError("客户端中断上传")
                    fh.write(chunk)
                    remaining -= len(chunk)
        except (ConnectionError, OSError):
            part_path.unlink(missing_ok=True)
            self.close_connection = True
            return

        item = self.store.commit(file_id, clean_name, part_path, length)
        entry = dict(item)
        entry["download_url"] = f"/files/{file_id}"
        self._send_json(HTTPStatus.CREATED, entry)

    def _send_json(self, status: HTTPStatus, payload: dict) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        if self._head_only:
            return
        try:
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            self.close_connection = True

    def _send_error_json(self, status: HTTPStatus, message: str) -> None:
        self._send_json(status, {"error": message})


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="局域网临时文件传输站：上传文件，另一台电脑通过浏览器下载")
    parser.add_argument("--host", default="0.0.0.0", help="监听地址（默认 0.0.0.0，局域网可访问）")
    parser.add_argument("--port", type=int, default=8000, help="监听端口（默认 8000）")
    parser.add_argument("--dir", default=str(DEFAULT_UPLOAD_DIR), help="上传文件保存目录（默认 ./uploads）")
    parser.add_argument("--max-mb", type=float, default=4096, help="单文件大小上限，单位 MB（默认 4096）")
    parser.add_argument(
        "--ttl-hours", type=float, default=0, help="文件保留小时数，超时自动清理；0 表示不自动清理（默认 0）"
    )
    parser.add_argument("--open", action="store_true", help="启动后自动打开本机浏览器")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    store = FileStore(Path(args.dir), args.ttl_hours)
    RequestHandler.store = store
    RequestHandler.max_bytes = max(1, int(args.max_mb * 1024 * 1024))

    try:
        httpd = ThreadingHTTPServer((args.host, args.port), RequestHandler)
    except OSError as exc:
        print(f"服务启动失败: {exc}", file=sys.stderr)
        return 1
    httpd.daemon_threads = True
    port = httpd.server_address[1]
    local_url = f"http://127.0.0.1:{port}"

    print("=" * 56)
    print("  LAN File Share — 局域网临时文件传输站")
    print("=" * 56)
    print(f"  本机访问地址  : {local_url}")
    if args.host in ("0.0.0.0", "::", ""):
        for ip in lan_ips():
            print(f"  局域网访问地址: http://{ip}:{port}  <- 另一台电脑打开")
    elif not args.host.startswith("127."):
        print(f"  局域网访问地址: http://{args.host}:{port}")
    print(f"  保存目录      : {store.dir}")
    print(f"  单文件上限    : {format_size(RequestHandler.max_bytes)}")
    if args.ttl_hours > 0:
        print(f"  自动清理      : 超过 {args.ttl_hours:g} 小时的文件会被删除")
    else:
        print("  自动清理      : 关闭（可在页面手动删除文件）")
    print("  按 Ctrl+C 停止服务")
    print("=" * 56)

    if args.ttl_hours > 0:
        def cleanup_loop() -> None:
            while True:
                time.sleep(60)
                try:
                    store.cleanup_expired()
                except Exception:
                    pass

        threading.Thread(target=cleanup_loop, daemon=True).start()

    if args.open:
        threading.Timer(0.4, webbrowser.open, args=[local_url]).start()

    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\n正在停止服务...")
    finally:
        httpd.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
