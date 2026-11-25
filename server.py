# -*- coding: utf-8 -*-
"""Local HTTP server and application API for 济济一讲."""
from __future__ import annotations

import argparse
import json
import mimetypes
import os
import re
import subprocess
import sys
import threading
import time
import uuid
import webbrowser
from datetime import datetime
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, unquote, urlparse

import pipeline

ROOT = os.path.dirname(os.path.abspath(__file__))
WEB_DIR = os.path.join(ROOT, "web")
UPLOAD_DIR = os.path.join(ROOT, "uploads")
STATE_PATH = os.path.join(ROOT, "app_state.json")
MAX_UPLOAD_BYTES = 4 * 1024 * 1024 * 1024
ALLOWED_VIDEO_EXTENSIONS = {
    ".avi",
    ".flv",
    ".m4v",
    ".mkv",
    ".mov",
    ".mp4",
    ".mpeg",
    ".mpg",
    ".mts",
    ".ts",
    ".webm",
    ".wmv",
}

STATE_LOCK = threading.RLock()
JOB_LOCK = threading.RLock()
PREVIEW_LOCK = threading.RLock()
CURRENT_JOB = None
REMOTE_PREVIEW = None


def load_app_state() -> dict:
    if not os.path.exists(STATE_PATH):
        return {"source": "", "title": "", "workdir": ""}
    try:
        with open(STATE_PATH, "r", encoding="utf-8") as handle:
            data = json.load(handle)
    except (OSError, json.JSONDecodeError):
        data = {}
    return {
        "source": str(data.get("source") or ""),
        "title": str(data.get("title") or ""),
        "workdir": str(data.get("workdir") or ""),
    }


APP_STATE = load_app_state()


def save_app_state() -> None:
    with STATE_LOCK:
        data = dict(APP_STATE)
    with open(STATE_PATH, "w", encoding="utf-8") as handle:
        json.dump(data, handle, ensure_ascii=False, indent=2)


class JobState:
    def __init__(self) -> None:
        self.id = uuid.uuid4().hex
        self.status = "running"
        self.progress = 0
        self.message = "准备开始"
        self.error = ""
        self.result = None
        self.logs: list[str] = []
        self.workdir = ""
        self.video_path = ""
        self.preview_stream_url = ""
        self.preview_audio_url = ""
        self.started_at = time.time()
        self.finished_at = None
        self.lock = threading.RLock()
        self.cancel_event = threading.Event()

    def set_progress(self, value: int, message: str) -> None:
        with self.lock:
            self.progress = max(self.progress, min(100, int(value)))
            self.message = message

    def log(self, message: str) -> None:
        text = str(message).strip()
        if not text:
            return
        with self.lock:
            stamp = datetime.now().strftime("%H:%M:%S")
            self.logs.append(f"[{stamp}] {text}")
            self.logs = self.logs[-80:]
            self.message = text

    def set_context(self, *, workdir: str = "", video_path: str = "") -> None:
        with self.lock:
            if workdir:
                self.workdir = workdir
            if video_path:
                self.video_path = video_path

    def set_preview(self, *, stream_url: str = "", audio_url: str = "") -> None:
        with self.lock:
            self.preview_stream_url = stream_url
            self.preview_audio_url = audio_url

    def cancel(self, message: str = "收到新任务，正在取消旧任务") -> None:
        with self.lock:
            if self.status != "running":
                return
            self.cancel_event.set()
            self.message = message
            stamp = datetime.now().strftime("%H:%M:%S")
            self.logs.append(f"[{stamp}] {message}")
            self.logs = self.logs[-80:]

    def finish(self, result=None, error: str = "", cancelled: bool = False) -> None:
        with self.lock:
            self.result = result
            self.error = error
            if cancelled:
                self.status = "cancelled"
            else:
                self.status = "failed" if error else "complete"
            if not error and not cancelled:
                self.progress = 100
            self.finished_at = time.time()

    def snapshot(self) -> dict:
        with self.lock:
            return {
                "id": self.id,
                "status": self.status,
                "progress": self.progress,
                "message": self.message,
                "error": self.error,
                "result": self.result,
                "workdir": self.workdir,
                "video_path": self.video_path,
                "preview_stream_url": self.preview_stream_url,
                "preview_audio_url": self.preview_audio_url,
                "logs": list(self.logs[-12:]),
                "elapsed": int((self.finished_at or time.time()) - self.started_at),
            }


def state_snapshot() -> dict:
    with STATE_LOCK:
        state = dict(APP_STATE)
    source = state.get("source", "")
    video_path = source if source and not pipeline.is_url(source) and os.path.isfile(source) else ""
    workdir = state.get("workdir") or ""
    note = pipeline.note_payload(workdir)
    with JOB_LOCK:
        job = CURRENT_JOB.snapshot() if CURRENT_JOB else None
    return {
        "video": {
            "source": source,
            "title": state.get("title", ""),
            "available": bool(video_path),
            "remote": bool(source and pipeline.is_url(source)),
            "stream_url": "/api/video/stream" if video_path else "",
        },
        "workdir": workdir,
        "note_ready": note["ready"],
        "pdf_ready": note["pdf_ready"],
        "job": job,
    }


def set_remote_preview(preview: dict | None) -> None:
    global REMOTE_PREVIEW
    with PREVIEW_LOCK:
        REMOTE_PREVIEW = dict(preview) if preview else None


def open_local_dialog() -> str:
    import tkinter as tk
    from tkinter import filedialog

    root = tk.Tk()
    root.withdraw()
    try:
        root.attributes("-topmost", True)
        return filedialog.askopenfilename(
            parent=root,
            title="选择课程视频",
            filetypes=[
                (
                    "视频文件",
                    "*.mp4 *.mkv *.flv *.avi *.mov *.wmv *.ts *.webm *.m4v",
                ),
                ("音频文件", "*.mp3 *.wav *.m4a *.aac *.flac"),
                ("所有文件", "*.*"),
            ],
        )
    finally:
        root.destroy()


def open_path(path: str) -> None:
    if not path or not os.path.exists(path):
        raise FileNotFoundError(path or "路径为空")
    if os.name == "nt":
        os.startfile(path)
    else:
        subprocess.Popen(["xdg-open", path])


def save_uploaded_video(
    filename: str,
    source,
    content_length: int,
    upload_dir: str | None = None,
) -> tuple[str, str]:
    if content_length <= 0:
        raise ValueError("上传文件为空")
    if content_length > MAX_UPLOAD_BYTES:
        raise ValueError("视频文件超过 4 GB 上限")

    original_name = os.path.basename(str(filename or "").replace("\\", "/"))
    stem, extension = os.path.splitext(original_name)
    extension = extension.lower()
    if extension not in ALLOWED_VIDEO_EXTENSIONS:
        raise ValueError("不支持的视频格式")

    safe_stem = re.sub(r"[^\w.-]+", "_", stem.strip(), flags=re.UNICODE).strip("._-")
    safe_stem = safe_stem or "video"
    target_dir = upload_dir or UPLOAD_DIR
    os.makedirs(target_dir, exist_ok=True)
    target = os.path.join(
        target_dir,
        f"{datetime.now():%Y%m%d_%H%M%S}_{uuid.uuid4().hex[:8]}_{safe_stem}{extension}",
    )

    remaining = content_length
    try:
        with open(target, "wb") as handle:
            while remaining > 0:
                chunk = source.read(min(1024 * 1024, remaining))
                if not chunk:
                    raise ValueError("视频上传中断，请重新上传")
                handle.write(chunk)
                remaining -= len(chunk)
    except Exception:
        try:
            os.remove(target)
        except OSError:
            pass
        raise

    return target, stem.strip() or safe_stem


def cancel_current_job(message: str) -> bool:
    with JOB_LOCK:
        job = CURRENT_JOB
    if not job or job.status != "running":
        return False
    job.cancel(message)
    return True


def start_job(request: dict) -> JobState:
    global CURRENT_JOB
    with JOB_LOCK:
        previous = CURRENT_JOB
        if previous and previous.status == "running":
            previous.cancel("检测到新任务，正在取消旧任务")
        job = JobState()
        CURRENT_JOB = job
    set_remote_preview(None)

    def progress(value: int, message: str) -> None:
        job.set_progress(value, message)
        job.log(message)

    def on_workdir(workdir: str) -> None:
        if job.cancel_event.is_set():
            return
        job.set_context(workdir=workdir)
        with STATE_LOCK:
            APP_STATE["workdir"] = workdir
        save_app_state()

    def on_video_ready(video_path: str, duration: float) -> None:
        if job.cancel_event.is_set():
            return
        job.set_context(video_path=video_path)
        with STATE_LOCK:
            APP_STATE["source"] = video_path
        save_app_state()

    def on_preview_ready(preview: dict) -> None:
        if job.cancel_event.is_set():
            return
        set_remote_preview(preview)
        job.set_preview(
            stream_url="/api/video/preview",
            audio_url="/api/video/preview-audio" if preview.get("audio_url") else "",
        )

    def worker() -> None:
        try:
            result = pipeline.process_video(
                request,
                progress,
                job.log,
                on_workdir=on_workdir,
                on_video_ready=on_video_ready,
                on_preview_ready=on_preview_ready,
                cancel_event=job.cancel_event,
            )
            if job.cancel_event.is_set():
                return
            with STATE_LOCK:
                APP_STATE["source"] = result.get("video_path") or request.get("source", "")
                APP_STATE["title"] = result.get("title", "")
                APP_STATE["workdir"] = result.get("workdir", "")
            save_app_state()
            job.finish(result=result)
        except pipeline.JobCancelled:
            job.log("旧任务已取消")
            job.finish(error="任务已取消", cancelled=True)
        except Exception as exc:
            job.log(f"失败：{exc}")
            job.finish(error=str(exc))

    threading.Thread(target=worker, daemon=True, name="lecture-job").start()
    return job


class Handler(BaseHTTPRequestHandler):
    server_version = "JijiYijiang/1.0"

    def log_message(self, fmt: str, *args) -> None:
        return

    def send_json(self, payload, status: int = 200) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def read_json(self) -> dict:
        length = int(self.headers.get("Content-Length") or 0)
        if length <= 0:
            return {}
        body = self.rfile.read(length)
        return json.loads(body.decode("utf-8"))

    def do_GET(self) -> None:
        parsed = urlparse(self.path)
        path = unquote(parsed.path)
        try:
            if path in {"/", "/index.html"}:
                self.serve_static(os.path.join(WEB_DIR, "index.html"))
            elif path.startswith("/assets/"):
                self.serve_static(os.path.join(WEB_DIR, path.lstrip("/")))
            elif path == "/api/state":
                self.send_json(state_snapshot())
            elif path == "/api/config":
                self.send_json(pipeline.public_config())
            elif path == "/api/timeline":
                workdir = state_snapshot()["workdir"]
                self.send_json(pipeline.timeline_payload(workdir))
            elif path == "/api/frames":
                state = state_snapshot()
                workdir = state["workdir"]
                frames = pipeline.load_workdir_json(workdir, "frames.json", [])
                for frame in frames:
                    frame["url"] = "/api/frame?name=" + frame.get("file", "")
                self.send_json({"frames": frames})
            elif path == "/api/frame":
                query = parse_qs(parsed.query)
                name = os.path.basename((query.get("name") or [""])[0])
                workdir = state_snapshot()["workdir"]
                frame_path = os.path.join(workdir, "frames", name)
                self.serve_file(frame_path)
            elif path == "/api/note":
                workdir = state_snapshot()["workdir"]
                self.send_json(pipeline.note_payload(workdir))
            elif path == "/api/job":
                query = parse_qs(parsed.query)
                requested = (query.get("id") or [""])[0]
                with JOB_LOCK:
                    job = CURRENT_JOB
                if not job or (requested and job.id != requested):
                    self.send_json({"status": "idle"})
                else:
                    self.send_json(job.snapshot())
            elif path == "/api/video/stream":
                with STATE_LOCK:
                    source = APP_STATE.get("source", "")
                self.serve_video(source)
            elif path == "/api/video/preview":
                self.serve_remote_preview("video")
            elif path == "/api/video/preview-audio":
                self.serve_remote_preview("audio")
            elif path == "/api/health":
                self.send_json({"ok": True})
            else:
                self.send_error(HTTPStatus.NOT_FOUND)
        except FileNotFoundError:
            self.send_error(HTTPStatus.NOT_FOUND)
        except Exception as exc:
            self.send_json({"error": str(exc)}, 500)

    def do_HEAD(self) -> None:
        path = unquote(urlparse(self.path).path)
        if path == "/api/video/stream":
            with STATE_LOCK:
                source = APP_STATE.get("source", "")
            self.serve_video(source, head_only=True)
            return
        if path == "/api/video/preview":
            self.serve_remote_preview("video", head_only=True)
            return
        if path == "/api/video/preview-audio":
            self.serve_remote_preview("audio", head_only=True)
            return
        self.send_error(HTTPStatus.NOT_FOUND)

    def receive_video_upload(self, parsed) -> None:
        query = parse_qs(parsed.query)
        filename = (query.get("filename") or [""])[0]
        try:
            content_length = int(self.headers.get("Content-Length") or 0)
        except ValueError as exc:
            raise ValueError("上传长度无效") from exc
        if content_length > MAX_UPLOAD_BYTES:
            self.send_json({"error": "视频文件超过 4 GB 上限"}, 413)
            return

        try:
            target, title = save_uploaded_video(
                filename,
                self.rfile,
                content_length,
            )
        except ValueError as exc:
            self.send_json({"error": str(exc)}, 400)
            return

        cancel_current_job("检测到新视频，正在取消旧任务")
        with STATE_LOCK:
            APP_STATE["source"] = target
            APP_STATE["title"] = title
            APP_STATE["workdir"] = ""
        save_app_state()
        set_remote_preview(None)
        self.send_json(state_snapshot(), 201)

    def do_POST(self) -> None:
        parsed = urlparse(self.path)
        path = unquote(parsed.path)
        try:
            if path == "/api/upload-video":
                self.receive_video_upload(parsed)
                return
            payload = self.read_json()
            if path == "/api/select-video":
                selected = open_local_dialog()
                self.send_json({"path": selected or ""})
            elif path == "/api/video/open":
                source = str(payload.get("path") or payload.get("url") or "").strip()
                if not source:
                    raise ValueError("没有选择视频")
                if not pipeline.is_url(source) and not os.path.isfile(source):
                    raise FileNotFoundError(source)
                title = str(payload.get("title") or "").strip()
                if not title:
                    if pipeline.is_url(source):
                        title = "远程录播课程"
                    else:
                        title = os.path.splitext(os.path.basename(source))[0]
                with STATE_LOCK:
                    previous = APP_STATE.get("source")
                if source != previous:
                    cancel_current_job("检测到新视频，正在取消旧任务")
                with STATE_LOCK:
                    APP_STATE["source"] = source
                    APP_STATE["title"] = title
                    if source != previous:
                        APP_STATE["workdir"] = ""
                save_app_state()
                set_remote_preview(None)
                self.send_json(state_snapshot())
            elif path == "/api/process":
                state = state_snapshot()
                source = state["video"]["source"]
                if not source:
                    raise ValueError("请先选择视频")
                request = {
                    "source": source,
                    "title": payload.get("title") or state["video"]["title"],
                    "engine": payload.get("engine") or "local",
                }
                job = start_job(request)
                self.send_json({"job": job.snapshot()}, 202)
            elif path == "/api/ask":
                workdir = state_snapshot()["workdir"]
                answer = pipeline.answer_question(
                    workdir,
                    str(payload.get("question") or ""),
                    payload.get("timestamp"),
                )
                self.send_json({"answer": answer})
            elif path == "/api/config":
                pipeline.update_config(payload)
                self.send_json(pipeline.public_config())
            elif path == "/api/models":
                config = pipeline.llm_request_config(payload.get("llm") or {})
                models = pipeline.list_models(config)
                self.send_json({"ok": True, "models": models})
            elif path == "/api/test/llm":
                config = pipeline.load_config()["llm"]
                text = pipeline.llm_chat(
                    config,
                    [
                        {
                            "role": "user",
                            "content": "只回复：连接成功",
                        }
                    ],
                    max_tokens=20,
                    timeout=30,
                )
                self.send_json({"ok": True, "message": text})
            elif path == "/api/test/vision":
                import vision

                config = pipeline.unified_vision_config(pipeline.load_config())
                try:
                    message = vision.probe_vision(config)
                    self.send_json(
                        {
                            "ok": True,
                            "supports_vision": True,
                            "message": message,
                        }
                    )
                except Exception as exc:
                    self.send_json(
                        {
                            "ok": True,
                            "supports_vision": False,
                            "message": f"图片输入不可用：{exc}",
                        }
                    )
            elif path == "/api/open-output":
                workdir = state_snapshot()["workdir"] or pipeline.OUTPUT_DIR
                open_path(workdir)
                self.send_json({"ok": True})
            elif path == "/api/open-pdf":
                workdir = state_snapshot()["workdir"]
                pdf_path = os.path.join(workdir, "handout.pdf")
                open_path(pdf_path)
                self.send_json({"ok": True})
            else:
                self.send_error(HTTPStatus.NOT_FOUND)
        except FileNotFoundError as exc:
            self.send_json({"error": f"文件不存在：{exc}"}, 404)
        except Exception as exc:
            self.send_json({"error": str(exc)}, 500)

    def serve_static(self, path: str) -> None:
        root = os.path.realpath(WEB_DIR)
        target = os.path.realpath(path)
        if not target.startswith(root + os.sep) and target != root:
            raise FileNotFoundError(path)
        self.serve_file(target)

    def serve_file(self, path: str, head_only: bool = False) -> None:
        if not os.path.isfile(path):
            raise FileNotFoundError(path)
        size = os.path.getsize(path)
        content_type = mimetypes.guess_type(path)[0] or "application/octet-stream"
        if content_type.startswith("text/") or content_type in {
            "application/javascript",
            "application/json",
        }:
            content_type += "; charset=utf-8"
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(size))
        self.send_header("Cache-Control", "no-cache")
        self.end_headers()
        if head_only:
            return
        with open(path, "rb") as handle:
            while True:
                chunk = handle.read(1024 * 1024)
                if not chunk:
                    break
                self.wfile.write(chunk)

    def serve_video(self, source: str, head_only: bool = False) -> None:
        if not source or pipeline.is_url(source) or not os.path.isfile(source):
            raise FileNotFoundError(source or "视频")
        path = os.path.abspath(source)
        size = os.path.getsize(path)
        content_type = mimetypes.guess_type(path)[0] or "video/mp4"
        range_header = self.headers.get("Range", "")
        start = 0
        end = size - 1
        status = 200
        if range_header:
            match = re.match(r"bytes=(\d*)-(\d*)", range_header)
            if not match:
                self.send_error(HTTPStatus.REQUESTED_RANGE_NOT_SATISFIABLE)
                return
            if match.group(1):
                start = int(match.group(1))
            if match.group(2):
                end = int(match.group(2))
            end = min(end, size - 1)
            if start > end or start >= size:
                self.send_error(HTTPStatus.REQUESTED_RANGE_NOT_SATISFIABLE)
                return
            status = 206
        length = end - start + 1
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Content-Length", str(length))
        if status == 206:
            self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
        self.end_headers()
        if head_only:
            return
        with open(path, "rb") as handle:
            handle.seek(start)
            remaining = length
            while remaining > 0:
                chunk = handle.read(min(1024 * 1024, remaining))
                if not chunk:
                    break
                self.wfile.write(chunk)
                remaining -= len(chunk)

    def serve_remote_preview(self, kind: str, head_only: bool = False) -> None:
        import requests

        with PREVIEW_LOCK:
            preview = dict(REMOTE_PREVIEW) if REMOTE_PREVIEW else None
        if not preview:
            self.send_error(HTTPStatus.NOT_FOUND)
            return
        url = str(preview.get("audio_url" if kind == "audio" else "video_url") or "")
        if not url:
            self.send_error(HTTPStatus.NOT_FOUND)
            return

        headers = dict(
            preview.get("audio_headers" if kind == "audio" else "headers") or {}
        )
        range_header = self.headers.get("Range", "")
        if range_header:
            headers["Range"] = range_header
        try:
            upstream = requests.request(
                "HEAD" if head_only else "GET",
                url,
                headers=headers,
                stream=not head_only,
                allow_redirects=True,
                timeout=(10, 90),
            )
        except requests.RequestException as exc:
            self.send_error(HTTPStatus.BAD_GATEWAY, str(exc))
            return

        try:
            if upstream.status_code >= 400:
                self.send_error(upstream.status_code)
                return
            self.send_response(upstream.status_code)
            fallback_type = "video/mp4" if kind == "video" else "audio/mp4"
            content_type = upstream.headers.get("Content-Type") or fallback_type
            if kind == "audio" and not content_type.startswith("audio/"):
                content_type = fallback_type
            self.send_header("Content-Type", content_type)
            for header in ("Content-Length", "Content-Range"):
                value = upstream.headers.get(header)
                if value:
                    self.send_header(header, value)
            self.send_header("Accept-Ranges", "bytes")
            self.send_header("Cache-Control", "no-store, no-cache, must-revalidate")
            self.end_headers()
            if head_only:
                return
            for chunk in upstream.iter_content(chunk_size=256 * 1024):
                if chunk:
                    self.wfile.write(chunk)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            pass
        finally:
            upstream.close()


def create_server(port: int = 0) -> ThreadingHTTPServer:
    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    server.daemon_threads = True
    return server


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--browser", action="store_true")
    args = parser.parse_args()
    server = create_server(args.port)
    url = f"http://127.0.0.1:{server.server_address[1]}/"
    print(f"济济一讲已启动：{url}")
    if args.browser:
        webbrowser.open(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
