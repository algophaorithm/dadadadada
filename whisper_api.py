# -*- coding: utf-8 -*-
"""Local Faster-Whisper service with an OpenAI-compatible API."""
from __future__ import annotations

import argparse
import hmac
import json
import os
import sys
import threading
import time
import traceback
import warnings
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from urllib.parse import urlparse

warnings.filterwarnings("ignore", message="'cgi' is deprecated.*")

import cgi

ROOT = os.path.dirname(os.path.abspath(__file__))
DEFAULT_MODEL_DIR = os.path.join(ROOT, "tools", "models", "faster-whisper-small")
DEFAULT_PROMPT = "以下是简体中文普通话的课程录音讲义。"
_DLL_HANDLES = []


def _register_nvidia_dlls() -> None:
    if os.name != "nt":
        return
    directories = []
    for base in sys.path:
        nvidia_root = os.path.join(base, "nvidia")
        if not os.path.isdir(nvidia_root):
            continue
        for relative in (
            os.path.join("cuda_runtime", "bin"),
            os.path.join("cublas", "bin"),
            os.path.join("cudnn", "bin"),
        ):
            directory = os.path.join(nvidia_root, relative)
            if os.path.isdir(directory):
                directories.append(directory)
    if not directories:
        return
    os.environ["PATH"] = os.pathsep.join(directories + [os.environ.get("PATH", "")])
    if hasattr(os, "add_dll_directory"):
        _DLL_HANDLES.extend(os.add_dll_directory(path) for path in directories)


def resolve_model_source(value: str) -> str:
    source = str(value or "").strip()
    if not source:
        source = DEFAULT_MODEL_DIR
    if os.path.isabs(source):
        return source

    project_path = os.path.join(ROOT, source)
    if os.path.exists(project_path):
        return project_path

    local_model = os.path.join(ROOT, "tools", "models", "faster-whisper-" + source)
    if os.path.exists(local_model):
        return local_model
    return source


def model_aliases(source: str) -> list[str]:
    name = os.path.basename(os.path.normpath(source))
    aliases = [name]
    if name.startswith("faster-whisper-"):
        aliases.append(name[len("faster-whisper-") :])
    return list(dict.fromkeys(item for item in aliases if item))


def _form_value(form: cgi.FieldStorage, name: str, default: str = "") -> str:
    item = form[name] if name in form else None
    if item is None:
        return default
    if isinstance(item, list):
        item = item[0] if item else None
    value = getattr(item, "value", default)
    return str(value if value is not None else default)


def _parse_bool(value: str, default: bool = False) -> bool:
    text = str(value or "").strip().lower()
    if not text:
        return default
    return text in {"1", "true", "yes", "on"}


def _openai_error(
    message: str,
    error_type: str = "invalid_request_error",
    code: str | None = None,
) -> dict[str, Any]:
    return {
        "error": {
            "message": str(message),
            "type": error_type,
            "param": None,
            "code": code,
        }
    }


def _timestamp(seconds: float, separator: str) -> str:
    total_ms = max(0, int(round(float(seconds or 0) * 1000)))
    hours, remainder = divmod(total_ms, 3_600_000)
    minutes, remainder = divmod(remainder, 60_000)
    secs, millis = divmod(remainder, 1000)
    return f"{hours:02d}:{minutes:02d}:{secs:02d}{separator}{millis:03d}"


def format_srt(segments: list[dict[str, Any]]) -> str:
    blocks = []
    for index, segment in enumerate(segments, start=1):
        blocks.append(
            "\n".join(
                (
                    str(index),
                    f"{_timestamp(segment['start'], ',')} --> "
                    f"{_timestamp(segment['end'], ',')}",
                    str(segment.get("text") or "").strip(),
                )
            )
        )
    return "\n\n".join(blocks).strip() + ("\n" if blocks else "")


def format_vtt(segments: list[dict[str, Any]]) -> str:
    blocks = ["WEBVTT"]
    for segment in segments:
        blocks.append(
            "\n".join(
                (
                    f"{_timestamp(segment['start'], '.')} --> "
                    f"{_timestamp(segment['end'], '.')}",
                    str(segment.get("text") or "").strip(),
                )
            )
        )
    return "\n\n".join(blocks).strip() + "\n"


class WhisperService:
    def __init__(
        self,
        *,
        model_source: str,
        device: str,
        compute_type: str,
        language: str,
        beam_size: int,
        initial_prompt: str,
    ) -> None:
        self.model_source = model_source
        self.requested_device = device
        self.requested_compute_type = compute_type
        self.language = language
        self.beam_size = beam_size
        self.initial_prompt = initial_prompt
        self.device = ""
        self.compute_type = ""
        self._model = None
        self._load_lock = threading.Lock()
        self._inference_lock = threading.Lock()

    def _candidates(self) -> list[tuple[str, str]]:
        if self.requested_device == "cpu":
            return [("cpu", "int8")]
        if self.requested_device == "cuda":
            return [
                (
                    "cuda",
                    "float16"
                    if self.requested_compute_type == "auto"
                    else self.requested_compute_type,
                )
            ]

        try:
            import ctranslate2

            if ctranslate2.get_cuda_device_count() > 0:
                return [
                    (
                        "cuda",
                        "float16"
                        if self.requested_compute_type == "auto"
                        else self.requested_compute_type,
                    ),
                    ("cpu", "int8"),
                ]
        except Exception as exc:
            print(f"CUDA detection failed, using CPU: {exc}", flush=True)
        return [("cpu", "int8")]

    def _load(self):
        if self._model is not None:
            return self._model
        with self._load_lock:
            if self._model is not None:
                return self._model
            _register_nvidia_dlls()
            from faster_whisper import WhisperModel

            last_error = None
            for device, compute_type in self._candidates():
                try:
                    print(
                        f"Loading Whisper model: {self.model_source} "
                        f"({device}/{compute_type})",
                        flush=True,
                    )
                    model = WhisperModel(
                        self.model_source,
                        device=device,
                        compute_type=compute_type,
                        cpu_threads=max(1, os.cpu_count() or 4),
                        num_workers=1,
                    )
                    self._model = model
                    self.device = device
                    self.compute_type = compute_type
                    print("Whisper model loaded.", flush=True)
                    return model
                except Exception as exc:
                    last_error = exc
                    if self.requested_device == "auto" and device == "cuda":
                        print(f"CUDA inference unavailable, falling back to CPU: {exc}", flush=True)
                        continue
                    raise
            raise RuntimeError(f"Unable to load Whisper model: {last_error}")

    def health(self) -> dict[str, Any]:
        return {
            "ok": True,
            "service": "faster-whisper-openai-api",
            "model": self.model_source,
            "model_aliases": model_aliases(self.model_source),
            "model_loaded": self._model is not None,
            "device": self.device or self.requested_device,
            "compute_type": self.compute_type or self.requested_compute_type,
        }

    def transcribe(
        self,
        audio_file,
        *,
        language: str,
        prompt: str,
        beam_size: int,
        temperature: float,
        vad_filter: bool,
    ) -> dict[str, Any]:
        started_at = time.monotonic()
        with self._inference_lock:
            model = self._load()
            audio_file.seek(0)
            segment_iter, info = model.transcribe(
                audio_file,
                language=language or None,
                task="transcribe",
                beam_size=max(1, beam_size),
                temperature=max(0.0, temperature),
                vad_filter=vad_filter,
                vad_parameters={"min_silence_duration_ms": 500},
                initial_prompt=prompt or None,
                condition_on_previous_text=False,
            )
            segments = []
            for index, segment in enumerate(segment_iter):
                segments.append(
                    {
                        "id": index,
                        "start": round(float(segment.start), 3),
                        "end": round(float(segment.end), 3),
                        "text": str(segment.text or "").strip(),
                        "avg_logprob": round(float(segment.avg_logprob), 6),
                        "compression_ratio": round(float(segment.compression_ratio), 6),
                        "no_speech_prob": round(float(segment.no_speech_prob), 6),
                    }
                )

        full_text = "".join(segment.get("text") or "" for segment in segments).strip()
        duration = float(getattr(info, "duration", 0) or 0)
        return {
            "task": "transcribe",
            "language": str(getattr(info, "language", "") or language or ""),
            "duration": round(duration, 3),
            "text": full_text,
            "segments": segments,
            "model": os.path.basename(os.path.normpath(self.model_source)),
            "device": self.device,
            "elapsed_seconds": round(time.monotonic() - started_at, 3),
        }


class WhisperHTTPServer(ThreadingHTTPServer):
    allow_reuse_address = True
    daemon_threads = True

    def __init__(
        self,
        server_address,
        handler_class,
        *,
        service: WhisperService,
        api_key: str,
        max_upload_bytes: int,
    ):
        super().__init__(server_address, handler_class)
        self.service = service
        self.api_key = api_key
        self.max_upload_bytes = max_upload_bytes


class WhisperRequestHandler(BaseHTTPRequestHandler):
    server: WhisperHTTPServer
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt: str, *args) -> None:
        print(f"[{self.log_date_time_string()}] {self.address_string()} {fmt % args}", flush=True)

    def _send(
        self,
        status: int,
        body: bytes,
        content_type: str,
        extra_headers: dict[str, str] | None = None,
    ) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Headers", "Authorization, Content-Type")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        for key, value in (extra_headers or {}).items():
            self.send_header(key, value)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _send_json(
        self,
        status: int,
        payload: dict[str, Any],
        extra_headers: dict[str, str] | None = None,
    ) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self._send(status, body, "application/json; charset=utf-8", extra_headers)

    def _authorized(self) -> bool:
        if not self.server.api_key:
            return True
        expected = "Bearer " + self.server.api_key
        received = str(self.headers.get("Authorization") or "")
        return hmac.compare_digest(received, expected)

    def _require_auth(self) -> bool:
        if self._authorized():
            return True
        self._send_json(
            HTTPStatus.UNAUTHORIZED,
            _openai_error("Invalid API key", "authentication_error", "invalid_api_key"),
            {"WWW-Authenticate": "Bearer"},
        )
        return False

    def do_OPTIONS(self) -> None:
        self._send(HTTPStatus.NO_CONTENT, b"", "text/plain")

    def do_HEAD(self) -> None:
        self.do_GET()

    def do_GET(self) -> None:
        path = urlparse(self.path).path.rstrip("/") or "/"
        if path in {"/health", "/v1/health"}:
            self._send_json(HTTPStatus.OK, self.server.service.health())
            return
        if not self._require_auth():
            return
        if path in {"/v1/models", "/models"}:
            model_id = os.path.basename(os.path.normpath(self.server.service.model_source))
            data = [
                {
                    "id": name,
                    "object": "model",
                    "created": 0,
                    "owned_by": "local",
                }
                for name in model_aliases(self.server.service.model_source)
            ]
            if not data:
                data = [{"id": model_id, "object": "model", "created": 0, "owned_by": "local"}]
            self._send_json(HTTPStatus.OK, {"object": "list", "data": data})
            return
        if path == "/":
            self._send_json(
                HTTPStatus.OK,
                {
                    "name": "Local Faster-Whisper API",
                    "health": "/health",
                    "models": "/v1/models",
                    "transcriptions": "/v1/audio/transcriptions",
                },
            )
            return
        self._send_json(HTTPStatus.NOT_FOUND, _openai_error("Not found", code="not_found"))

    def do_POST(self) -> None:
        path = urlparse(self.path).path.rstrip("/")
        if path not in {"/v1/audio/transcriptions", "/audio/transcriptions"}:
            self._send_json(HTTPStatus.NOT_FOUND, _openai_error("Not found", code="not_found"))
            return
        if not self._require_auth():
            return
        if not str(self.headers.get("Content-Type") or "").lower().startswith(
            "multipart/form-data"
        ):
            self._send_json(
                HTTPStatus.UNSUPPORTED_MEDIA_TYPE,
                _openai_error("Content-Type must be multipart/form-data"),
            )
            return

        try:
            content_length = int(self.headers.get("Content-Length") or "0")
        except ValueError:
            content_length = 0
        if content_length <= 0:
            self._send_json(
                HTTPStatus.LENGTH_REQUIRED,
                _openai_error("Content-Length is required"),
            )
            return
        if content_length > self.server.max_upload_bytes:
            self._send_json(
                HTTPStatus.REQUEST_ENTITY_TOO_LARGE,
                _openai_error(
                    f"Upload exceeds {self.server.max_upload_bytes} bytes",
                    code="file_too_large",
                ),
            )
            return

        try:
            form = cgi.FieldStorage(
                fp=self.rfile,
                headers=self.headers,
                environ={
                    "REQUEST_METHOD": "POST",
                    "CONTENT_TYPE": self.headers.get("Content-Type", ""),
                    "CONTENT_LENGTH": str(content_length),
                },
            )
            file_item = form["file"] if "file" in form else None
            if isinstance(file_item, list):
                file_item = file_item[0] if file_item else None
            if file_item is None or not getattr(file_item, "file", None):
                raise ValueError("Missing multipart field: file")

            language = _form_value(form, "language", self.server.service.language).strip()
            prompt = _form_value(form, "prompt", self.server.service.initial_prompt)
            beam_size = int(
                _form_value(form, "beam_size", str(self.server.service.beam_size)) or "5"
            )
            temperature = float(_form_value(form, "temperature", "0") or "0")
            vad_filter = _parse_bool(_form_value(form, "vad_filter", "true"), True)
            response_format = _form_value(form, "response_format", "json").strip().lower()
            if response_format not in {"json", "text", "verbose_json", "srt", "vtt"}:
                raise ValueError(f"Unsupported response_format: {response_format}")

            result = self.server.service.transcribe(
                file_item.file,
                language=language,
                prompt=prompt,
                beam_size=beam_size,
                temperature=temperature,
                vad_filter=vad_filter,
            )
        except ValueError as exc:
            self._send_json(HTTPStatus.BAD_REQUEST, _openai_error(str(exc)))
            return
        except Exception as exc:
            traceback.print_exc()
            self._send_json(
                HTTPStatus.INTERNAL_SERVER_ERROR,
                _openai_error(str(exc), "server_error", "transcription_failed"),
            )
            return

        if response_format == "text":
            self._send(
                HTTPStatus.OK,
                result["text"].encode("utf-8"),
                "text/plain; charset=utf-8",
            )
        elif response_format == "srt":
            self._send(
                HTTPStatus.OK,
                format_srt(result["segments"]).encode("utf-8"),
                "application/x-subrip; charset=utf-8",
            )
        elif response_format == "vtt":
            self._send(
                HTTPStatus.OK,
                format_vtt(result["segments"]).encode("utf-8"),
                "text/vtt; charset=utf-8",
            )
        else:
            self._send_json(HTTPStatus.OK, result)


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Local Faster-Whisper OpenAI-compatible API")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=9000)
    parser.add_argument("--model", default=DEFAULT_MODEL_DIR)
    parser.add_argument("--device", choices=("auto", "cuda", "cpu"), default="auto")
    parser.add_argument("--compute-type", default="auto")
    parser.add_argument("--language", default="zh")
    parser.add_argument("--beam-size", type=int, default=5)
    parser.add_argument("--prompt", default=DEFAULT_PROMPT)
    parser.add_argument("--api-key", default=os.environ.get("WHISPER_API_KEY", ""))
    parser.add_argument("--max-upload-mb", type=int, default=4096)
    return parser.parse_args()


def main() -> None:
    args = _parse_args()
    model_source = resolve_model_source(args.model)
    service = WhisperService(
        model_source=model_source,
        device=args.device,
        compute_type=args.compute_type,
        language=args.language,
        beam_size=args.beam_size,
        initial_prompt=args.prompt,
    )
    server = WhisperHTTPServer(
        (args.host, args.port),
        WhisperRequestHandler,
        service=service,
        api_key=str(args.api_key or "").strip(),
        max_upload_bytes=max(1, args.max_upload_mb) * 1024 * 1024,
    )
    auth_note = "enabled" if server.api_key else "disabled"
    print(
        f"Local Whisper API listening on http://{args.host}:{args.port}\n"
        f"Model: {model_source}\n"
        f"Authentication: {auth_note}",
        flush=True,
    )
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopping local Whisper API.", flush=True)
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
