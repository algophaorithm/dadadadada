# -*- coding: utf-8 -*-
"""Local HTTP server and application API for 济济一讲."""
from __future__ import annotations

import argparse
import hashlib
import hmac
import json
import mimetypes
import os
import queue
import re
import secrets
import subprocess
import sys
import threading
import time
import uuid
import webbrowser
from datetime import datetime
from http import HTTPStatus
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, quote, unquote, urlparse

import materials
import tongji
import pipeline
from multiuser import AppStore, SESSION_COOKIE

ROOT = os.path.dirname(os.path.abspath(__file__))
WEB_DIR = os.path.join(ROOT, "web")
UPLOAD_DIR = os.path.join(ROOT, "uploads")
STATE_PATH = os.path.join(ROOT, "app_state.json")
MAX_UPLOAD_BYTES = 4 * 1024 * 1024 * 1024
MAX_FEEDBACK_REQUEST_BYTES = 24 * 1024 * 1024
MAX_MATERIAL_BYTES = 20 * 1024 * 1024
MAX_MATERIALS_PER_USER = 8
ADMIN_COOKIE = "jiji_admin"
ADMIN_TOKEN_ENV = "JIJI_ADMIN_TOKEN"
ADMIN_SESSION_SECONDS = 12 * 60 * 60
ADMIN_LOGIN_ATTEMPTS = 10
ADMIN_LOGIN_WINDOW_SECONDS = 10 * 60
MAX_USER_STORAGE_BYTES = int(
    os.environ.get("JIJI_USER_STORAGE_BYTES", str(5 * 1024 * 1024 * 1024))
)
ANON_IDENTITIES_PER_IP_DAY = int(
    os.environ.get("JIJI_ANON_IDENTITIES_PER_IP_DAY", "10")
)
ANON_IDENTITIES_GLOBAL_DAY = int(
    os.environ.get("JIJI_ANON_IDENTITIES_GLOBAL_DAY", "100")
)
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
PREVIEW_REVISIONS: dict[str, int] = {}
PREVIEW_REFRESH_LOCK = threading.Lock()
PREVIEW_REFRESH_MAX_CONCURRENCY = max(
    1,
    min(
        32,
        int(os.environ.get("JIJI_PREVIEW_REFRESH_CONCURRENCY", "4") or 4),
    ),
)
PREVIEW_REFRESH_SLOTS = threading.BoundedSemaphore(
    PREVIEW_REFRESH_MAX_CONCURRENCY
)
PREVIEW_REFRESH_INFLIGHT: dict[tuple[str, str], _PreviewRefreshFlight] = {}


class PreviewRefreshConflict(RuntimeError):
    def __init__(self) -> None:
        super().__init__("视频来源或预览状态已变化，请使用最新播放状态。")


class PreviewRefreshBusy(RuntimeError):
    def __init__(self) -> None:
        super().__init__("远程播放地址正在刷新，请稍后重试。")


class _PreviewRefreshFlight:
    def __init__(self) -> None:
        self.done = threading.Event()
        self.preview: dict | None = None
        self.revision = 0
        self.error: BaseException | None = None


def _preview_options(preview: dict | None) -> list[dict]:
    if not isinstance(preview, dict):
        return []
    raw = preview.get("qualities")
    if isinstance(raw, list) and raw:
        options = [dict(item) for item in raw if isinstance(item, dict)]
    else:
        headers = dict(preview.get("headers") or {})
        options = [{
            "id": "source",
            "label": "原画",
            "height": 0,
            "video_url": str(preview.get("video_url") or ""),
            "audio_url": str(preview.get("audio_url") or ""),
            "headers": headers,
            "audio_headers": dict(preview.get("audio_headers") or headers),
        }]
    result = []
    used: set[str] = set()
    for index, item in enumerate(options):
        quality_id = str(item.get("id") or f"source-{index + 1}")
        if quality_id in used:
            quality_id = f"{quality_id}-{index + 1}"
        used.add(quality_id)
        item["id"] = quality_id
        item.setdefault("label", "原画")
        item.setdefault("height", 0)
        item.setdefault("video_url", str(preview.get("video_url") or ""))
        item.setdefault("audio_url", "")
        item.setdefault("headers", dict(preview.get("headers") or {}))
        item.setdefault("audio_headers", item["headers"])
        result.append(item)
    return result


def _select_preview_quality(
    preview: dict | None, requested: str = ""
) -> dict | None:
    options = _preview_options(preview)
    if not options:
        return None
    requested = str(requested or "").strip()
    if requested:
        return next((item for item in options if item["id"] == requested), None)
    selected = str((preview or {}).get("selected_quality") or "")
    return next(
        (item for item in options if item["id"] == selected),
        options[0],
    )


def _preview_version(preview: dict) -> str:
    explicit = str(preview.get("version") or "")
    if explicit:
        return explicit
    digest = hashlib.sha256()
    for item in _preview_options(preview):
        digest.update(str(item.get("video_url") or "").encode("utf-8"))
        digest.update(b"\0")
        digest.update(str(item.get("audio_url") or "").encode("utf-8"))
        digest.update(b"\0")
    return digest.hexdigest()[:12]


def preview_public_payload(preview: dict | None) -> dict | None:
    options = _preview_options(preview)
    selected = _select_preview_quality(preview)
    if not preview or not options or not selected:
        return None
    selected_has_separate_audio = bool(selected.get("audio_url"))
    return {
        "available": bool(selected.get("video_url")),
        "stream_url": "/api/video/preview",
        "audio_stream_url": "/api/video/preview-audio"
        if selected_has_separate_audio
        else "",
        "qualities": [
            {
                "id": item["id"],
                "label": str(item.get("label") or "原画"),
                "height": int(item.get("height") or 0),
                "has_separate_audio": bool(item.get("audio_url")),
                "audio_stream_url": "/api/video/preview-audio"
                if item.get("audio_url")
                else "",
            }
            for item in options
        ],
        "selected_quality": selected["id"],
        "version": _preview_version(preview),
        "kind": "tongji" if preview.get("tongji") else "remote",
    }


def _copy_preview(preview: dict) -> dict:
    copied = dict(preview)
    copied["qualities"] = [
        {
            **item,
            "headers": dict(item.get("headers") or {}),
            "audio_headers": dict(item.get("audio_headers") or {}),
        }
        for item in _preview_options(preview)
    ]
    copied["version"] = _preview_version(preview)
    return copied


def is_local_distribution() -> bool:
    value = str(os.environ.get("JIJI_LOCAL_DISTRIBUTION") or "").strip().lower()
    if value in {"1", "true", "yes", "on"}:
        return True
    if value in {"0", "false", "no", "off"}:
        return False
    return os.path.isfile(os.path.join(ROOT, "START-HERE.txt"))


LOCAL_DISTRIBUTION = is_local_distribution()
STORE = AppStore(local_distribution=LOCAL_DISTRIBUTION)
CURRENT_JOB = None
REMOTE_PREVIEW = None
JOBS: dict[str, "JobState"] = {}
PREVIEWS: dict[str, dict] = {}
JOB_QUEUE: queue.Queue = queue.Queue()
JOB_WORKER_STARTED = False
IDENTITY_RATE_LOCK = threading.RLock()
IDENTITY_RATE_BY_IP: dict[str, list[float]] = {}
IDENTITY_RATE_GLOBAL: list[float] = []
ADMIN_SESSION_LOCK = threading.RLock()
ADMIN_SESSIONS: dict[str, float] = {}
ADMIN_LOGIN_LOCK = threading.RLock()
ADMIN_LOGIN_BY_IP: dict[str, list[float]] = {}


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
        self.status = "queued"
        self.progress = 0
        self.message = "排队等待处理"
        self.error = ""
        self.result = None
        self.logs: list[str] = []
        self.workdir = ""
        self.video_path = ""
        self.source = ""
        self.preview_stream_url = ""
        self.preview_audio_url = ""
        self.preview: dict | None = None
        self.started_at = time.time()
        self.finished_at = None
        self.lock = threading.RLock()
        self.cancel_event = threading.Event()

    def start(self) -> None:
        with self.lock:
            if self.cancel_event.is_set():
                return
            self.status = "running"
            self.message = "准备开始"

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

    def set_context(
        self,
        *,
        workdir: str = "",
        video_path: str = "",
        source: str = "",
    ) -> None:
        with self.lock:
            if workdir:
                self.workdir = workdir
            if video_path:
                self.video_path = video_path
            if source:
                self.source = source

    def set_preview(
        self,
        preview: dict | None = None,
        *,
        stream_url: str = "",
        audio_url: str = "",
    ) -> None:
        with self.lock:
            self.preview = _copy_preview(preview) if preview else None
            public = preview_public_payload(self.preview)
            self.preview_stream_url = stream_url or (
                "/api/video/preview" if public and public.get("available") else ""
            )
            self.preview_audio_url = audio_url or (
                "/api/video/preview-audio" if public and public.get("audio_stream_url") else ""
            )

    def cancel(self, message: str = "收到新任务，正在取消旧任务") -> None:
        with self.lock:
            if self.status not in {"queued", "running"}:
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

    def _public_result(self) -> dict | None:
        if not self.result:
            return None
        return {
            "title": self.result.get("title", ""),
            "duration": self.result.get("duration", 0),
            "completed_at": self.result.get("completed_at", ""),
        }

    def snapshot(self) -> dict:
        with self.lock:
            return {
                "id": self.id,
                "status": self.status,
                "progress": self.progress,
                "message": self.message,
                "error": self.error,
                "result": self._public_result(),
                "has_workdir": bool(self.workdir),
                "video_ready": bool(self.video_path),
                "video_version": hashlib.sha256(
                    self.video_path.encode("utf-8")
                ).hexdigest()[:12]
                if self.video_path
                else "",
                "preview_stream_url": self.preview_stream_url,
                "preview_audio_url": self.preview_audio_url,
                "preview": preview_public_payload(self.preview),
                "logs": list(self.logs[-12:]),
                "elapsed": int((self.finished_at or time.time()) - self.started_at),
            }


def state_snapshot(principal_id: str = "local") -> dict:
    with JOB_LOCK:
        if principal_id == "local":
            with STATE_LOCK:
                state = dict(APP_STATE)
        else:
            state = STORE.get_state(principal_id)
        current = JOBS.get(principal_id)
        if principal_id == "local" and not current:
            current = CURRENT_JOB
        job = current.snapshot() if current else None
        preview = preview_public_payload(get_remote_preview(principal_id))
    source = state.get("source", "")
    video_path = (
        source
        if source and not pipeline.is_url(source) and os.path.isfile(source)
        else ""
    )
    workdir = state.get("workdir") or ""
    note = pipeline.note_payload(workdir)
    version_source = video_path or source
    local_version = (
        hashlib.sha256(video_path.encode("utf-8")).hexdigest()[:12]
        if video_path
        else ""
    )
    if preview and preview.get("available"):
        video = {
            "title": state.get("title", ""),
            "available": True,
            "remote": True,
            "stream_url": preview["stream_url"],
            "preview_audio_url": preview["audio_stream_url"],
            "version": preview["version"],
            "qualities": preview["qualities"],
            "selected_quality": preview["selected_quality"],
            "kind": preview["kind"],
            "local_ready": bool(video_path),
            "local_stream_url": "/api/video/stream" if video_path else "",
            "local_version": local_version,
        }
    elif video_path:
        video = {
            "title": state.get("title", ""),
            "available": True,
            "remote": False,
            "stream_url": "/api/video/stream",
            "preview_audio_url": "",
            "version": local_version,
            "qualities": [{"id": "source", "label": "原画", "height": 0}],
            "selected_quality": "source",
            "kind": "local",
            "local_ready": True,
            "local_stream_url": "/api/video/stream",
            "local_version": local_version,
        }
    else:
        video = {
            "title": state.get("title", ""),
            "available": False,
            "remote": bool(source and pipeline.is_url(source)),
            "stream_url": "",
            "preview_audio_url": "",
            "version": hashlib.sha256(version_source.encode("utf-8")).hexdigest()[:12]
            if version_source
            else "",
            "qualities": [],
            "selected_quality": "",
            "kind": "remote" if source and pipeline.is_url(source) else "local",
            "local_ready": False,
            "local_stream_url": "",
            "local_version": "",
        }
    return {
        "video": video,
        "note_ready": note["ready"],
        "pdf_ready": note["pdf_ready"],
        "job": job,
    }


def _current_job_locked(principal_id: str) -> JobState | None:
    job = JOBS.get(principal_id)
    if principal_id == "local" and not job:
        job = CURRENT_JOB
    return job


def _session_source_locked(principal_id: str) -> str:
    if principal_id == "local":
        with STATE_LOCK:
            return str(APP_STATE.get("source") or "")
    return str(STORE.get_state(principal_id).get("source") or "")


def _store_remote_preview_locked(
    preview: dict | None,
    principal_id: str = "local",
) -> dict | None:
    global REMOTE_PREVIEW
    stored = _copy_preview(preview) if preview else None
    with PREVIEW_LOCK:
        if principal_id == "local":
            REMOTE_PREVIEW = stored
        if stored:
            PREVIEWS[principal_id] = stored
        else:
            PREVIEWS.pop(principal_id, None)
    PREVIEW_REVISIONS[principal_id] = PREVIEW_REVISIONS.get(principal_id, 0) + 1
    return stored


def set_remote_preview(preview: dict | None, principal_id: str = "local") -> None:
    with JOB_LOCK:
        _store_remote_preview_locked(preview, principal_id)


def get_remote_preview(principal_id: str = "local") -> dict | None:
    with PREVIEW_LOCK:
        if principal_id == "local" and REMOTE_PREVIEW:
            return _copy_preview(REMOTE_PREVIEW)
        preview = PREVIEWS.get(principal_id)
        return _copy_preview(preview) if preview else None


def _refresh_binding_locked(principal_id: str) -> dict:
    raw_job = _current_job_locked(principal_id)
    job_source = ""
    job_preview = None
    if raw_job:
        with raw_job.lock:
            if not raw_job.cancel_event.is_set():
                job_source = raw_job.source
                if raw_job.preview:
                    job_preview = _copy_preview(raw_job.preview)
    preview = get_remote_preview(principal_id) or job_preview
    state_source = _session_source_locked(principal_id)
    state_remote = state_source if pipeline.is_url(state_source) else ""
    source = str(
        state_remote
        or (preview or {}).get("source")
        or job_source
    ).strip()
    if not source or not pipeline.is_url(source):
        raise ValueError("当前没有可重新解析的远程播放地址")
    # A cancelled or unrelated task must not own a new source's preview.
    job = raw_job if raw_job and job_source == source else None
    return {
        "principal_id": principal_id,
        "source": source,
        "revision": PREVIEW_REVISIONS.get(principal_id, 0),
        "job": job,
    }


def _refresh_snapshot(principal_id: str) -> dict:
    with JOB_LOCK:
        return _refresh_binding_locked(principal_id)


def _refresh_snapshot_current_locked(snapshot: dict) -> bool:
    principal_id = snapshot["principal_id"]
    if PREVIEW_REVISIONS.get(principal_id, 0) != snapshot["revision"]:
        return False
    try:
        current = _refresh_binding_locked(principal_id)
    except ValueError:
        return False
    return (
        current["source"] == snapshot["source"]
        and current["job"] is snapshot["job"]
    )


def _commit_refreshed_preview(
    snapshot: dict,
    resolved: dict,
) -> tuple[dict, int]:
    with JOB_LOCK:
        if not _refresh_snapshot_current_locked(snapshot):
            raise PreviewRefreshConflict()
        principal_id = snapshot["principal_id"]
        stored = _store_remote_preview_locked(resolved, principal_id)
        if stored is None:
            raise RuntimeError("没有解析到可播放的远程视频流")
        job = snapshot["job"]
        if job:
            job.set_preview(stored)
        return stored, PREVIEW_REVISIONS[principal_id]


def _commit_job_preview(
    principal_id: str,
    job: JobState,
    preview: dict,
    expected_revision: int,
) -> dict | None:
    with JOB_LOCK:
        if _current_job_locked(principal_id) is not job:
            return None
        if job.cancel_event.is_set():
            return None
        if PREVIEW_REVISIONS.get(principal_id, 0) != expected_revision:
            return None
        stored = _store_remote_preview_locked(preview, principal_id)
        job.set_preview(stored)
        return stored


def _current_refresh_result(snapshot: dict, committed_revision: int) -> dict:
    with JOB_LOCK:
        principal_id = snapshot["principal_id"]
        if PREVIEW_REVISIONS.get(principal_id, 0) < committed_revision:
            raise PreviewRefreshConflict()
        try:
            current = _refresh_binding_locked(principal_id)
        except ValueError as exc:
            raise PreviewRefreshConflict() from exc
        if (
            current["job"] is not snapshot["job"]
            or current["source"] != snapshot["source"]
        ):
            raise PreviewRefreshConflict()
        stored = get_remote_preview(principal_id)
        if not stored or str(stored.get("source") or "") != snapshot["source"]:
            raise PreviewRefreshConflict()
        return stored


def refresh_remote_preview(
    principal_id: str = "local",
    *,
    source_validator=None,
) -> dict:
    snapshot = _refresh_snapshot(principal_id)
    source = snapshot["source"]
    if source_validator is not None and not source_validator(source):
        raise PermissionError("同济录课仅限本地桌面版使用。")

    key = (principal_id, source)
    with PREVIEW_REFRESH_LOCK:
        flight = PREVIEW_REFRESH_INFLIGHT.get(key)
        leader = flight is None
        if leader:
            flight = _PreviewRefreshFlight()
            PREVIEW_REFRESH_INFLIGHT[key] = flight

    if not leader:
        flight.done.wait()
        if flight.error is not None:
            raise flight.error
        if flight.preview is None or not flight.revision:
            raise PreviewRefreshConflict()
        return _current_refresh_result(snapshot, flight.revision)

    acquired = False
    try:
        acquired = PREVIEW_REFRESH_SLOTS.acquire(blocking=False)
        if not acquired:
            raise PreviewRefreshBusy()
        resolved = pipeline.resolve_preview_streams(source, lambda _message: None)
        if not resolved:
            raise RuntimeError("没有解析到可播放的远程视频流")
        resolved = pipeline._finalize_preview(resolved, source) or resolved
        resolved["version"] = uuid.uuid4().hex[:12]
        stored, revision = _commit_refreshed_preview(snapshot, resolved)
        flight.preview = stored
        flight.revision = revision
    except BaseException as exc:
        flight.error = exc
    finally:
        if acquired:
            PREVIEW_REFRESH_SLOTS.release()
        with PREVIEW_REFRESH_LOCK:
            if PREVIEW_REFRESH_INFLIGHT.get(key) is flight:
                PREVIEW_REFRESH_INFLIGHT.pop(key, None)
        flight.done.set()

    if flight.error is not None:
        raise flight.error
    assert flight.preview is not None
    return flight.preview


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


def save_uploaded_material(
    filename: str,
    source,
    content_length: int,
    upload_dir: str,
) -> tuple[str, str]:
    if content_length <= 0:
        raise ValueError("上传资料为空")
    if content_length > MAX_MATERIAL_BYTES:
        raise ValueError("单份学习资料不能超过 20 MB")

    original_name = os.path.basename(str(filename or "").replace("\\", "/"))
    extension = materials.validate_filename(original_name)
    stem = os.path.splitext(original_name)[0]
    safe_stem = re.sub(r"[^\w.-]+", "_", stem.strip(), flags=re.UNICODE).strip("._-")
    safe_stem = safe_stem or "material"
    os.makedirs(upload_dir, exist_ok=True)
    target = os.path.join(
        upload_dir,
        f"{datetime.now():%Y%m%d_%H%M%S}_{uuid.uuid4().hex[:8]}_{safe_stem}{extension}",
    )

    remaining = content_length
    try:
        with open(target, "wb") as handle:
            while remaining > 0:
                chunk = source.read(min(1024 * 1024, remaining))
                if not chunk:
                    raise ValueError("资料上传中断，请重新上传")
                handle.write(chunk)
                remaining -= len(chunk)
    except Exception:
        try:
            os.remove(target)
        except OSError:
            pass
        raise
    return target, original_name


def cancel_current_job(message: str, principal_id: str = "local") -> bool:
    with JOB_LOCK:
        job = JOBS.get(principal_id)
        if principal_id == "local" and not job:
            job = CURRENT_JOB
        if not job or job.status not in {"queued", "running"}:
            return False
        job.cancel(message)
        PREVIEW_REVISIONS[principal_id] = PREVIEW_REVISIONS.get(principal_id, 0) + 1
        return True


def _run_job_worker() -> None:
    while True:
        principal_id, job, request, config, output_root = JOB_QUEUE.get()
        try:
            if job.cancel_event.is_set():
                job.finish(error="任务已取消", cancelled=True)
                continue
            job.start()
            job.set_context(source=str(request.get("source") or ""))
            with JOB_LOCK:
                if _current_job_locked(principal_id) is not job or job.cancel_event.is_set():
                    job.finish(error="任务已取消", cancelled=True)
                    continue
                preview_revision = PREVIEW_REVISIONS.get(principal_id, 0)

            def progress(value: int, message: str) -> None:
                job.set_progress(value, message)
                job.log(message)

            def on_workdir(workdir: str) -> None:
                save_state = False
                with JOB_LOCK:
                    if (
                        _current_job_locked(principal_id) is not job
                        or job.cancel_event.is_set()
                    ):
                        return
                    job.set_context(workdir=workdir)
                    if principal_id == "local":
                        with STATE_LOCK:
                            APP_STATE["workdir"] = workdir
                        save_state = True
                    else:
                        STORE.update_state(principal_id, workdir=workdir)
                if save_state:
                    save_app_state()

            def on_video_ready(video_path: str, duration: float) -> None:
                save_state = False
                with JOB_LOCK:
                    if (
                        _current_job_locked(principal_id) is not job
                        or job.cancel_event.is_set()
                    ):
                        return
                    job.set_context(video_path=video_path)
                    if principal_id == "local":
                        with STATE_LOCK:
                            APP_STATE["source"] = video_path
                        save_state = True
                    else:
                        STORE.update_state(principal_id, source=video_path)
                if save_state:
                    save_app_state()

            def on_preview_ready(preview: dict) -> None:
                stored_preview = dict(preview)
                if job.source:
                    stored_preview["source"] = job.source
                committed = _commit_job_preview(
                    principal_id,
                    job,
                    stored_preview,
                    preview_revision,
                )
                if committed is None:
                    job.log("已有更新的预览状态，已忽略本次解析结果")

            result = pipeline.process_video(
                request,
                progress,
                job.log,
                config=config,
                output_root=output_root,
                on_workdir=on_workdir,
                on_video_ready=on_video_ready,
                on_preview_ready=on_preview_ready,
                cancel_event=job.cancel_event,
            )
            if job.cancel_event.is_set():
                job.finish(error="任务已取消", cancelled=True)
                continue
            save_state = False
            with JOB_LOCK:
                if (
                    _current_job_locked(principal_id) is not job
                    or job.cancel_event.is_set()
                ):
                    job.finish(error="任务已取消", cancelled=True)
                    continue
                if principal_id == "local":
                    with STATE_LOCK:
                        APP_STATE["source"] = result.get("video_path") or request.get(
                            "source", ""
                        )
                        APP_STATE["title"] = result.get("title", "")
                        APP_STATE["workdir"] = result.get("workdir", "")
                    save_state = True
                else:
                    STORE.update_state(
                        principal_id,
                        source=result.get("video_path") or request.get("source", ""),
                        title=result.get("title", ""),
                        workdir=result.get("workdir", ""),
                    )
                job.finish(result=result)
            if save_state:
                save_app_state()
        except pipeline.JobCancelled:
            job.log("任务已取消")
            job.finish(error="任务已取消", cancelled=True)
        except Exception as exc:
            job.log(f"失败：{exc}")
            job.finish(error=str(exc))
        finally:
            JOB_QUEUE.task_done()


def _ensure_job_worker() -> None:
    global JOB_WORKER_STARTED
    with JOB_LOCK:
        if JOB_WORKER_STARTED:
            return
        JOB_WORKER_STARTED = True
    threading.Thread(
        target=_run_job_worker,
        daemon=True,
        name="lecture-job-worker",
    ).start()


def start_job(
    request: dict,
    principal_id: str = "local",
    *,
    config: dict | None = None,
    output_root: str | None = None,
) -> JobState:
    global CURRENT_JOB
    with JOB_LOCK:
        source = str(request.get("source") or "").strip()
        existing_preview = get_remote_preview(principal_id)
        keep_preview = bool(
            existing_preview
            and source
            and str(existing_preview.get("source") or "").strip() == source
        )
        previous = JOBS.get(principal_id)
        if previous and previous.status in {"queued", "running"}:
            previous.cancel("检测到新任务，正在取消旧任务")
        job = JobState()
        job.set_context(source=source)
        JOBS[principal_id] = job
        if principal_id == "local":
            CURRENT_JOB = job
        stored_preview = _store_remote_preview_locked(
            existing_preview if keep_preview else None,
            principal_id,
        )
        if stored_preview:
            job.set_preview(stored_preview)
        config = config or (
            STORE.resolve_config(principal_id)
            if principal_id != "local"
            else pipeline.load_config()
        )
        output_root = output_root or (
            STORE.output_dir(principal_id)
            if principal_id != "local"
            else pipeline.OUTPUT_DIR
        )
    _ensure_job_worker()
    JOB_QUEUE.put((principal_id, job, dict(request), config, output_root))
    return job


class Handler(BaseHTTPRequestHandler):
    server_version = "JijiYijiang/1.0"

    def __init__(self, *args, **kwargs) -> None:
        self.principal_id = "local"
        self.principal = {"id": "local", "display_name": "本机用户"}
        self._session_cookie = ""
        self._admin_cookie = ""
        super().__init__(*args, **kwargs)

    def log_message(self, fmt: str, *args) -> None:
        return

    def _cookie_value(self, name: str) -> str:
        raw = self.headers.get("Cookie") or ""
        if not raw:
            return ""
        cookie = SimpleCookie()
        try:
            cookie.load(raw)
        except Exception:
            return ""
        morsel = cookie.get(name)
        return morsel.value if morsel else ""

    def _request_is_https(self) -> bool:
        forwarded = (self.headers.get("X-Forwarded-Proto") or "").lower()
        return forwarded.split(",", 1)[0].strip() == "https" or bool(
            self.headers.get("X-Forwarded-Ssl")
        )

    def _client_ip(self) -> str:
        forwarded = str(self.headers.get("X-Forwarded-For") or "")
        if forwarded:
            return forwarded.split(",", 1)[0].strip()
        return str(self.client_address[0] if self.client_address else "unknown")

    def _direct_loopback(self) -> bool:
        if self.headers.get("X-Forwarded-For") or self.headers.get("X-Real-IP"):
            return False
        host = str(self.client_address[0] if self.client_address else "")
        return host in {"127.0.0.1", "::1"}

    def _admin_token_configured(self) -> bool:
        return bool(str(os.environ.get(ADMIN_TOKEN_ENV) or "").strip())

    def _admin_authorized(self) -> bool:
        if not self._admin_token_configured():
            return self._direct_loopback()
        token = self._cookie_value(ADMIN_COOKIE)
        if not token:
            return False
        key = hashlib.sha256(token.encode("utf-8")).hexdigest()
        now = time.time()
        with ADMIN_SESSION_LOCK:
            ADMIN_SESSIONS.update(
                {
                    session: expires
                    for session, expires in ADMIN_SESSIONS.items()
                    if expires > now
                }
            )
            return ADMIN_SESSIONS.get(key, 0) > now

    def _set_admin_session(self) -> None:
        raw = secrets.token_urlsafe(32)
        key = hashlib.sha256(raw.encode("utf-8")).hexdigest()
        with ADMIN_SESSION_LOCK:
            ADMIN_SESSIONS[key] = time.time() + ADMIN_SESSION_SECONDS
        secure = "; Secure" if self._request_is_https() else ""
        self._admin_cookie = (
            f"{ADMIN_COOKIE}={raw}; Path=/; Max-Age={ADMIN_SESSION_SECONDS}; "
            f"HttpOnly; SameSite=Strict{secure}"
        )

    def _clear_admin_session(self) -> None:
        raw = self._cookie_value(ADMIN_COOKIE)
        if raw:
            key = hashlib.sha256(raw.encode("utf-8")).hexdigest()
            with ADMIN_SESSION_LOCK:
                ADMIN_SESSIONS.pop(key, None)
        secure = "; Secure" if self._request_is_https() else ""
        self._admin_cookie = (
            f"{ADMIN_COOKIE}=; Path=/; Max-Age=0; "
            f"HttpOnly; SameSite=Strict{secure}"
        )

    def _allow_admin_login_attempt(self) -> None:
        now = time.time()
        cutoff = now - ADMIN_LOGIN_WINDOW_SECONDS
        client_ip = self._client_ip()
        with ADMIN_LOGIN_LOCK:
            recent = [
                stamp
                for stamp in ADMIN_LOGIN_BY_IP.get(client_ip, [])
                if stamp >= cutoff
            ]
            if len(recent) >= ADMIN_LOGIN_ATTEMPTS:
                raise ValueError("管理员登录尝试过多，请稍后再试")
            recent.append(now)
            ADMIN_LOGIN_BY_IP[client_ip] = recent

    def _require_admin(self) -> bool:
        if self._admin_authorized():
            return True
        self.send_json(
            {"error": "需要管理员登录", "auth_required": True},
            401,
        )
        return False

    def _allow_new_identity(self) -> None:
        now = time.time()
        cutoff = now - 24 * 60 * 60
        client_ip = self._client_ip()
        with IDENTITY_RATE_LOCK:
            IDENTITY_RATE_GLOBAL[:] = [
                stamp for stamp in IDENTITY_RATE_GLOBAL if stamp >= cutoff
            ]
            recent = [
                stamp
                for stamp in IDENTITY_RATE_BY_IP.get(client_ip, [])
                if stamp >= cutoff
            ]
            if len(recent) >= ANON_IDENTITIES_PER_IP_DAY:
                raise ValueError("当前网络今天创建的工作区过多，请保留当前浏览器 Cookie")
            if len(IDENTITY_RATE_GLOBAL) >= ANON_IDENTITIES_GLOBAL_DAY:
                raise ValueError("今天创建的工作区数量已达上限，请稍后再试")
            recent.append(now)
            IDENTITY_RATE_BY_IP[client_ip] = recent
            IDENTITY_RATE_GLOBAL.append(now)

    def ensure_session(self) -> dict:
        token = self._cookie_value(SESSION_COOKIE)
        if not STORE.has_valid_session(token):
            self._allow_new_identity()
        principal, new_token = STORE.authenticate_or_create(token or None)
        self.principal_id = principal["id"]
        self.principal = principal
        if new_token:
            secure = "; Secure" if self._request_is_https() else ""
            self._session_cookie = (
                f"{SESSION_COOKIE}={new_token}; Path=/; Max-Age=7776000; "
                f"HttpOnly; SameSite=Lax{secure}"
            )
        return principal

    def end_headers(self) -> None:
        if self._session_cookie:
            self.send_header("Set-Cookie", self._session_cookie)
            self._session_cookie = ""
        if self._admin_cookie:
            self.send_header("Set-Cookie", self._admin_cookie)
            self._admin_cookie = ""
        super().end_headers()

    def require_same_origin(self) -> None:
        origin = str(self.headers.get("Origin") or "").strip()
        if not origin:
            return
        origin_host = urlparse(origin).netloc.lower()
        request_host = str(self.headers.get("Host") or "").lower()
        if origin_host and request_host and origin_host != request_host:
            raise ValueError("请求来源无效")

    def send_json(self, payload, status: int = 200) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def read_json(self, max_bytes: int | None = None) -> dict:
        length = int(self.headers.get("Content-Length") or 0)
        if length <= 0:
            return {}
        if max_bytes is not None and length > max_bytes:
            raise ValueError("反馈附件过大")
        body = self.rfile.read(length)
        return json.loads(body.decode("utf-8"))

    def admin_session_payload(self) -> dict:
        return {
            "authorized": self._admin_authorized(),
            "token_configured": self._admin_token_configured(),
            "direct_local": self._direct_loopback(),
        }

    def handle_admin_login(self) -> None:
        self.require_same_origin()
        self._allow_admin_login_attempt()
        payload = self.read_json(4096)
        expected = str(os.environ.get(ADMIN_TOKEN_ENV) or "").strip()
        if not expected:
            if not self._direct_loopback():
                self.send_json(
                    {
                        "error": "管理员令牌尚未配置，当前只能从服务器本机访问",
                        "token_configured": False,
                    },
                    403,
                )
                return
            self.send_json(
                {
                    "ok": True,
                    "authorized": True,
                    "token_configured": False,
                }
            )
            return

        supplied = str(payload.get("token") or "").strip()
        if not supplied or not hmac.compare_digest(supplied, expected):
            self.send_json({"error": "管理员令牌错误"}, 401)
            return
        self._set_admin_session()
        self.send_json(
            {
                "ok": True,
                "authorized": True,
                "token_configured": True,
            }
        )

    def admin_feedback_payload(self, status: str = "") -> dict:
        all_items = STORE.list_feedback(limit=500)
        counts = {"all": len(all_items), "new": 0, "processed": 0, "rewarded": 0}
        for item in all_items:
            if item["status"] in counts:
                counts[item["status"]] += 1
        items = [
            item for item in all_items if not status or item["status"] == status
        ]
        for item in items:
            for image in item["images"]:
                image["url"] = (
                    "/api/admin/feedback-image?id="
                    + quote(item["id"])
                    + "&name="
                    + quote(str(image.get("file") or ""))
                )
        return {"items": items, "counts": counts}

    def serve_admin_feedback_image(self, parsed) -> None:
        query = parse_qs(parsed.query)
        feedback_id = (query.get("id") or [""])[0]
        name = os.path.basename((query.get("name") or [""])[0])
        if not re.fullmatch(r"[0-9a-f]{32}", feedback_id) or not name:
            raise FileNotFoundError("反馈图片")
        record = STORE.get_feedback(feedback_id)
        allowed = {
            str(image.get("file") or "")
            for image in record.get("images", [])
            if image.get("file")
        }
        if name not in allowed:
            raise FileNotFoundError("反馈图片")
        self.serve_file(
            os.path.join(
                STORE.data_root,
                "feedback",
                feedback_id,
                name,
            )
        )

    def _tongji_allowed(self):
        host = self.headers.get("Host", "")
        origin = self.headers.get("Origin")
        return (LOCAL_DISTRIBUTION and self._direct_loopback()
                and host.split(":")[0] in ("127.0.0.1", "localhost")
                and (not origin or origin == "http://" + host)
                and self.headers.get("Sec-Fetch-Site", "same-origin") in ("same-origin", "none"))

    def _tongji_action(self, action):
        if not self._tongji_allowed():
            self.send_json({"error": "同济录课仅限本地桌面版使用。"}, 403)
            return
        try:
            self.send_json(action())
        except tongji.TongjiError as exc:
            self.send_json({"error": str(exc), "code": exc.code}, 400)
        except Exception:
            self.send_json({"error": "无法连接同济专用 Edge，请关闭专用窗口后重试。"}, 500)

    def _refresh_video_preview(self):
        try:
            refresh_remote_preview(
                self.principal_id,
                source_validator=lambda source: (
                    not tongji.is_tongji_look_url(source)
                    or self._tongji_allowed()
                ),
            )
        except PermissionError as exc:
            self.send_json({"error": str(exc)}, 403)
            return
        except PreviewRefreshConflict as exc:
            self.send_json(
                {"error": str(exc), "code": "preview_changed"},
                HTTPStatus.CONFLICT,
            )
            return
        except PreviewRefreshBusy as exc:
            self.send_json(
                {"error": str(exc), "code": "preview_busy"},
                HTTPStatus.SERVICE_UNAVAILABLE,
            )
            return
        except tongji.TongjiError as exc:
            status = HTTPStatus.UNAUTHORIZED if exc.code == "login" else HTTPStatus.BAD_GATEWAY
            self.send_json({"error": str(exc), "code": exc.code}, status)
            return
        except ValueError as exc:
            self.send_json({"error": str(exc)}, HTTPStatus.BAD_REQUEST)
            return
        except Exception:
            self.send_json(
                {"error": "远程播放地址已失效，请使用本地文件或重新打开链接。"},
                HTTPStatus.BAD_GATEWAY,
            )
            return
        self.send_json(state_snapshot(self.principal_id))

    def do_GET(self) -> None:
        parsed = urlparse(self.path)
        path = unquote(parsed.path)
        try:
            public_path = path in {
                "/admin",
                "/api/health",
                "/api/admin/session",
                "/assets/admin.css",
                "/assets/admin.js",
            }
            if not public_path:
                self.ensure_session()
            if path == "/api/tongji/status":
                return self._tongji_action(tongji.get_login_status)
            if path == "/admin":
                self.serve_static(os.path.join(WEB_DIR, "admin.html"))
            elif path in {"/", "/index.html"}:
                self.serve_static(os.path.join(WEB_DIR, "index.html"))
            elif path.startswith("/assets/"):
                self.serve_static(os.path.join(WEB_DIR, path.lstrip("/")))
            elif path == "/api/admin/session":
                self.send_json(self.admin_session_payload())
            elif path == "/api/admin/feedback":
                if not self._require_admin():
                    return
                query = parse_qs(parsed.query)
                status = (query.get("status") or [""])[0]
                self.send_json(self.admin_feedback_payload(status))
            elif path == "/api/admin/feedback-image":
                if not self._require_admin():
                    return
                self.serve_admin_feedback_image(parsed)
            elif path == "/api/state":
                self.send_json(state_snapshot(self.principal_id))
            elif path == "/api/config":
                self.send_json(STORE.public_config(self.principal_id))
            elif path == "/api/materials":
                self.send_json(
                    {"materials": STORE.list_materials(self.principal_id)}
                )
            elif path == "/api/timeline":
                workdir = STORE.get_state(self.principal_id)["workdir"]
                self.send_json(pipeline.timeline_payload(workdir))
            elif path == "/api/frames":
                workdir = STORE.get_state(self.principal_id)["workdir"]
                frames = pipeline.load_workdir_json(workdir, "frames.json", [])
                for frame in frames:
                    frame["url"] = "/api/frame?name=" + frame.get("file", "")
                self.send_json({"frames": frames})
            elif path == "/api/frame":
                query = parse_qs(parsed.query)
                name = os.path.basename((query.get("name") or [""])[0])
                workdir = STORE.get_state(self.principal_id)["workdir"]
                frame_path = os.path.join(workdir, "frames", name)
                self.serve_file(frame_path)
            elif path == "/api/note":
                workdir = STORE.get_state(self.principal_id)["workdir"]
                self.send_json(pipeline.note_payload(workdir))
            elif path == "/api/job":
                query = parse_qs(parsed.query)
                requested = (query.get("id") or [""])[0]
                with JOB_LOCK:
                    job = JOBS.get(self.principal_id)
                if not job or (requested and job.id != requested):
                    self.send_json({"status": "idle"})
                else:
                    self.send_json(job.snapshot())
            elif path == "/api/video/stream":
                source = STORE.get_state(self.principal_id)["source"]
                self.serve_video(source)
            elif path == "/api/video/preview":
                self.serve_remote_preview("video", principal_id=self.principal_id)
            elif path == "/api/video/preview-audio":
                self.serve_remote_preview("audio", principal_id=self.principal_id)
            elif path == "/api/download-pdf":
                workdir = STORE.get_state(self.principal_id)["workdir"]
                self.serve_file(
                    os.path.join(workdir, "handout.pdf"),
                    download_name="handout.pdf",
                )
            elif path == "/api/health":
                self.send_json({"ok": True})
            else:
                self.send_error(HTTPStatus.NOT_FOUND)
        except FileNotFoundError:
            self.send_error(HTTPStatus.NOT_FOUND)
        except ValueError as exc:
            self.send_json({"error": str(exc)}, 400)
        except Exception as exc:
            self.send_json({"error": str(exc)}, 500)

    def do_HEAD(self) -> None:
        path = unquote(urlparse(self.path).path)
        self.ensure_session()
        if path == "/api/video/stream":
            source = STORE.get_state(self.principal_id)["source"]
            self.serve_video(source, head_only=True)
            return
        if path == "/api/video/preview":
            self.serve_remote_preview(
                "video", head_only=True, principal_id=self.principal_id
            )
            return
        if path == "/api/video/preview-audio":
            self.serve_remote_preview(
                "audio", head_only=True, principal_id=self.principal_id
            )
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
        if (
            STORE.workspace_usage(self.principal_id) + content_length
            > MAX_USER_STORAGE_BYTES
        ):
            self.send_json({"error": "当前匿名工作区存储空间不足"}, 413)
            return

        try:
            target, title = save_uploaded_video(
                filename,
                self.rfile,
                content_length,
                upload_dir=STORE.uploads_dir(self.principal_id),
            )
        except ValueError as exc:
            self.send_json({"error": str(exc)}, 400)
            return

        with JOB_LOCK:
            cancel_current_job("检测到新视频，正在取消旧任务", self.principal_id)
            STORE.update_state(
                self.principal_id,
                source=target,
                title=title,
                workdir="",
            )
            set_remote_preview(None, self.principal_id)
        self.send_json(state_snapshot(self.principal_id), 201)

    def receive_material_upload(self, parsed) -> None:
        query = parse_qs(parsed.query)
        filename = (query.get("filename") or [""])[0]
        try:
            content_length = int(self.headers.get("Content-Length") or 0)
        except ValueError as exc:
            raise ValueError("上传长度无效") from exc
        if content_length <= 0:
            raise ValueError("上传资料为空")
        if content_length > MAX_MATERIAL_BYTES:
            self.send_json({"error": "单份学习资料不能超过 20 MB"}, 413)
            return
        if (
            STORE.workspace_usage(self.principal_id) + content_length
            > MAX_USER_STORAGE_BYTES
        ):
            self.send_json({"error": "当前匿名工作区存储空间不足"}, 413)
            return
        if len(STORE.list_materials(self.principal_id)) >= MAX_MATERIALS_PER_USER:
            self.send_json(
                {"error": f"每个工作区最多保存 {MAX_MATERIALS_PER_USER} 份学习资料"},
                400,
            )
            return

        target = ""
        try:
            target, original_name = save_uploaded_material(
                filename,
                self.rfile,
                content_length,
                STORE.materials_dir(self.principal_id),
            )
            config = STORE.resolve_config(self.principal_id)
            text = materials.extract_text(
                target,
                original_name,
                ocr_config=pipeline.unified_vision_config(config),
            )
            record = STORE.add_material(
                self.principal_id,
                filename=original_name,
                stored_name=os.path.basename(target),
                mime=materials.mime_for(original_name),
                size=content_length,
                text=text,
                limit=MAX_MATERIALS_PER_USER,
            )
        except Exception:
            if target:
                try:
                    os.remove(target)
                except OSError:
                    pass
            raise

        self.send_json(
            {
                "ok": True,
                "material": record,
                "materials": STORE.list_materials(self.principal_id),
            },
            201,
        )

    def do_POST(self) -> None:
        parsed = urlparse(self.path)
        path = unquote(parsed.path)
        try:
            if path == "/api/admin/login":
                self.handle_admin_login()
                return
            self.require_same_origin()
            if path == "/api/admin/logout":
                self._clear_admin_session()
                self.send_json({"ok": True})
                return
            if path == "/api/admin/feedback/status":
                if not self._require_admin():
                    return
                payload = self.read_json(64 * 1024)
                item = STORE.update_feedback(
                    str(payload.get("id") or "").strip(),
                    str(payload.get("status") or "").strip(),
                    str(payload.get("reward_note") or ""),
                )
                self.send_json({"ok": True, "item": item})
                return
            self.ensure_session()
            if path == "/api/upload-video":
                self.receive_video_upload(parsed)
                return
            if path == "/api/upload-material":
                self.receive_material_upload(parsed)
                return
            if path == "/api/feedback":
                payload = self.read_json(MAX_FEEDBACK_REQUEST_BYTES)
                feedback = STORE.create_feedback(self.principal_id, payload)
                self.send_json({"ok": True, "feedback": feedback}, 201)
                return
            if path == "/api/material/delete":
                payload = self.read_json(4096)
                STORE.delete_material(
                    self.principal_id,
                    str(payload.get("id") or "").strip(),
                )
                self.send_json(
                    {
                        "ok": True,
                        "materials": STORE.list_materials(self.principal_id),
                    }
                )
                return
            payload = self.read_json()
            if path in ("/api/tongji/login", "/api/tongji/logout"):
                return self._tongji_action(tongji.launch_login_browser if path.endswith("/login")
                                           else tongji.clear_login_session)
            if path == "/api/video/preview/refresh":
                self._refresh_video_preview()
                return
            if path == "/api/select-video":
                self.send_json(
                    {"error": "网页模式不支持打开服务器本机文件，请直接上传视频"},
                    403,
                )
            elif path == "/api/video/open":
                source = str(payload.get("url") or "").strip()
                if not source:
                    raise ValueError("没有选择视频")
                if not pipeline.is_url(source):
                    raise ValueError("网页模式只接受视频 URL，请使用上传按钮")
                if tongji.is_tongji_look_url(source):
                    if not self._tongji_allowed():
                        return self.send_json({"error": "同济录课仅限本地桌面版使用。"}, 403)
                    source = tongji.canonical_url(source)
                    if not tongji.get_login_status()["logged_in"]:
                        raise ValueError("请先打开同济登录窗口，完成登录后刷新状态。")
                title = str(payload.get("title") or "").strip()
                if not title:
                    title = "远程录播课程"
                with JOB_LOCK:
                    previous = STORE.get_state(self.principal_id)["source"]
                    if source != previous:
                        cancel_current_job(
                            "检测到新视频，正在取消旧任务", self.principal_id
                        )
                    state_changes = {"source": source, "title": title}
                    if source != previous:
                        state_changes["workdir"] = ""
                    STORE.update_state(self.principal_id, **state_changes)
                    set_remote_preview(None, self.principal_id)
                self.send_json(state_snapshot(self.principal_id))
            elif path == "/api/process":
                state = STORE.get_state(self.principal_id)
                source = state["source"]
                if not source:
                    raise ValueError("请先选择视频")
                if tongji.is_tongji_look_url(source) and not self._tongji_allowed():
                    return self.send_json({"error": "同济录课仅限本地桌面版使用。"}, 403)
                resolved_config = STORE.resolve_config(self.principal_id)
                request = {
                    "source": source,
                    "title": payload.get("title") or state["title"],
                    "engine": payload.get("engine")
                    or resolved_config["asr"].get("engine", "local"),
                    "materials_text": STORE.material_context(self.principal_id),
                }
                job = start_job(
                    request,
                    self.principal_id,
                    config=resolved_config,
                    output_root=STORE.output_dir(self.principal_id),
                )
                self.send_json({"job": job.snapshot()}, 202)
            elif path == "/api/ask":
                workdir = STORE.get_state(self.principal_id)["workdir"]
                answer = pipeline.answer_question(
                    workdir,
                    str(payload.get("question") or ""),
                    payload.get("timestamp"),
                    config=STORE.resolve_config(self.principal_id),
                    materials_text=STORE.material_context(self.principal_id),
                )
                self.send_json({"answer": answer})
            elif path == "/api/config":
                STORE.update_settings(self.principal_id, payload)
                self.send_json(STORE.public_config(self.principal_id))
            elif path == "/api/models":
                config = STORE.resolve_llm_draft(
                    self.principal_id, payload.get("llm") or {}
                )
                models = pipeline.list_models(config)
                self.send_json({"ok": True, "models": models})
            elif path == "/api/test/llm":
                config = STORE.resolve_config(self.principal_id)["llm"]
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

                config = pipeline.unified_vision_config(
                    STORE.resolve_config(self.principal_id)
                )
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
                self.send_json(
                    {"error": "网页模式不支持打开服务器文件夹，请下载生成的文件"},
                    403,
                )
            elif path == "/api/open-pdf":
                workdir = STORE.get_state(self.principal_id)["workdir"]
                pdf_path = os.path.join(workdir, "handout.pdf")
                self.serve_file(pdf_path, download_name="handout.pdf")
            else:
                self.send_error(HTTPStatus.NOT_FOUND)
        except FileNotFoundError as exc:
            self.send_json({"error": f"文件不存在：{exc}"}, 404)
        except ValueError as exc:
            self.send_json({"error": str(exc)}, 400)
        except Exception as exc:
            self.send_json({"error": str(exc)}, 500)

    def serve_static(self, path: str) -> None:
        root = os.path.realpath(WEB_DIR)
        target = os.path.realpath(path)
        if not target.startswith(root + os.sep) and target != root:
            raise FileNotFoundError(path)
        self.serve_file(target)

    def serve_file(
        self,
        path: str,
        head_only: bool = False,
        download_name: str = "",
    ) -> None:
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
        if download_name:
            self.send_header(
                "Content-Disposition",
                f'attachment; filename="{download_name}"',
            )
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

    def serve_remote_preview(
        self,
        kind: str,
        head_only: bool = False,
        principal_id: str = "local",
    ) -> None:
        import requests

        preview = get_remote_preview(principal_id)
        if not preview:
            self.send_error(HTTPStatus.NOT_FOUND)
            return
        query = parse_qs(urlparse(self.path).query)
        quality_id = (query.get("quality") or [""])[0]
        selected = _select_preview_quality(preview, quality_id)
        if not selected:
            self.send_error(HTTPStatus.BAD_REQUEST, "Unknown preview quality")
            return
        url = str(
            selected.get("audio_url" if kind == "audio" else "video_url") or ""
        )
        if not url:
            self.send_error(HTTPStatus.NOT_FOUND)
            return

        headers = dict(
            selected.get("audio_headers" if kind == "audio" else "headers")
            or preview.get("audio_headers" if kind == "audio" else "headers")
            or {}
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
                allow_redirects=not preview.get("tongji"),
                timeout=(10, 90),
            )
        except requests.RequestException as exc:
            self.send_error(HTTPStatus.BAD_GATEWAY, "Preview unavailable" if preview.get("tongji") else str(exc))
            return

        try:
            if preview.get("tongji") and (upstream.status_code not in (200, 206)
                    or not upstream.headers.get("Content-Type", "").lower().startswith("video/mp4")):
                self.send_error(HTTPStatus.BAD_GATEWAY, "Preview unavailable")
                return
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


def create_server(port: int = 0, host: str = "127.0.0.1") -> ThreadingHTTPServer:
    server = ThreadingHTTPServer((host, port), Handler)
    server.daemon_threads = True
    return server


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--host", default=os.environ.get("JIJI_HOST", "127.0.0.1"))
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--browser", action="store_true")
    args = parser.parse_args()
    server = create_server(args.port, args.host)
    url = f"http://{args.host}:{server.server_address[1]}/"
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
