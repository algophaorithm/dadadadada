# -*- coding: utf-8 -*-
"""Anonymous principals, sessions, workspaces, and per-user model settings."""
from __future__ import annotations

import base64
import binascii
import copy
import hashlib
import ipaddress
import json
import os
import re
import secrets
import sqlite3
import threading
import uuid
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from urllib.parse import urlparse

from cryptography.fernet import Fernet, InvalidToken

import pipeline


SESSION_COOKIE = "jiji_session"
SESSION_DAYS = 90
PRIVATE_MODEL_URLS_ENV = "JIJI_ALLOW_PRIVATE_MODEL_URLS"
FEEDBACK_MAX_CONTENT = 5000
FEEDBACK_MAX_IMAGES = 6
FEEDBACK_MAX_IMAGE_BYTES = 5 * 1024 * 1024
FEEDBACK_MAX_TOTAL_IMAGE_BYTES = 15 * 1024 * 1024
FEEDBACK_HOURLY_LIMIT = 5
FEEDBACK_STATUSES = {"new", "processed", "rewarded"}
FEEDBACK_IMAGE_EXTENSIONS = {
    "image/png": ".png",
    "image/jpeg": ".jpg",
    "image/webp": ".webp",
    "image/gif": ".gif",
}


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _iso(value: datetime | None = None) -> str:
    return (value or _utc_now()).isoformat(timespec="seconds")


def _safe_id() -> str:
    return uuid.uuid4().hex


def _token_hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def _public_key_state(value: str | None) -> bool:
    return bool(str(value or "").strip())


def _allow_private_model_urls() -> bool:
    return str(os.environ.get(PRIVATE_MODEL_URLS_ENV, "")).strip().lower() in {
        "1",
        "true",
        "yes",
        "on",
    }


def validate_custom_base_url(value: str, allow_private: bool = False) -> str:
    """Reject local/private endpoints unless explicitly enabled for local dev."""
    base_url = str(value or "").strip().rstrip("/")
    if not base_url:
        raise ValueError("请填写模型接口地址")
    parsed = urlparse(base_url)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        raise ValueError("模型接口地址必须是 http:// 或 https:// 地址")

    host = parsed.hostname.strip().lower().rstrip(".")
    if allow_private or _allow_private_model_urls():
        return base_url
    if host in {"localhost", "localhost.localdomain"} or host.endswith(".local"):
        raise ValueError("不能填写本机或局域网模型地址")
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        return base_url
    if (
        address.is_private
        or address.is_loopback
        or address.is_link_local
        or address.is_reserved
        or address.is_multicast
        or address.is_unspecified
    ):
        raise ValueError("不能填写本机或内网模型地址")
    return base_url


def _decode_feedback_image(item: dict) -> tuple[str, str, bytes]:
    if not isinstance(item, dict):
        raise ValueError("反馈图片格式无效")
    mime = str(item.get("type") or "").strip().lower()
    if mime not in FEEDBACK_IMAGE_EXTENSIONS:
        raise ValueError("反馈图片仅支持 PNG、JPEG、WebP 或 GIF")
    data_url = str(item.get("data_url") or "")
    match = re.fullmatch(r"data:(image/[a-z0-9.+-]+);base64,(.+)", data_url, re.DOTALL)
    if not match or match.group(1).lower() != mime:
        raise ValueError("反馈图片数据无效")
    try:
        payload = base64.b64decode(re.sub(r"\s+", "", match.group(2)), validate=True)
    except (binascii.Error, ValueError) as exc:
        raise ValueError("反馈图片数据无效") from exc
    if not payload:
        raise ValueError("反馈图片为空")
    if len(payload) > FEEDBACK_MAX_IMAGE_BYTES:
        raise ValueError("单张反馈图片不能超过 5 MB")

    valid_magic = (
        (mime == "image/png" and payload.startswith(b"\x89PNG\r\n\x1a\n"))
        or (mime == "image/jpeg" and payload.startswith(b"\xff\xd8\xff"))
        or (mime == "image/gif" and payload[:6] in {b"GIF87a", b"GIF89a"})
        or (
            mime == "image/webp"
            and len(payload) >= 12
            and payload[:4] == b"RIFF"
            and payload[8:12] == b"WEBP"
        )
    )
    if not valid_magic:
        raise ValueError("反馈图片内容与格式不匹配")
    name = os.path.basename(str(item.get("name") or "").strip())[:120]
    return mime, name, payload


class SecretBox:
    """Small encrypted-at-rest store for user-supplied API keys."""

    def __init__(self, path: str) -> None:
        self.path = path
        os.makedirs(os.path.dirname(path), exist_ok=True)
        if os.path.exists(path):
            with open(path, "rb") as handle:
                key = handle.read().strip()
        else:
            key = Fernet.generate_key()
            with open(path, "wb") as handle:
                handle.write(key)
            try:
                os.chmod(path, 0o600)
            except OSError:
                pass
        self._fernet = Fernet(key)

    def encrypt(self, value: str) -> str:
        return self._fernet.encrypt(value.encode("utf-8")).decode("ascii")

    def decrypt(self, value: str | None) -> str:
        if not value:
            return ""
        try:
            return self._fernet.decrypt(value.encode("ascii")).decode("utf-8")
        except (InvalidToken, ValueError, TypeError):
            return ""


class AppStore:
    """SQLite-backed identity and workspace state."""

    def __init__(
        self,
        data_root: str | None = None,
        local_distribution: bool = False,
    ) -> None:
        root = data_root or os.environ.get("JIJI_DATA_DIR")
        self.data_root = os.path.abspath(root or os.path.join(pipeline.ROOT, "data"))
        self.local_distribution = bool(local_distribution)
        self.db_path = os.path.join(self.data_root, "db", "app.sqlite3")
        self.secret_box = SecretBox(
            os.path.join(self.data_root, "secrets", "master.key")
        )
        self._lock = threading.RLock()
        os.makedirs(os.path.dirname(self.db_path), exist_ok=True)
        self._init_db()

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.db_path, timeout=30)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA journal_mode=WAL")
        connection.execute("PRAGMA foreign_keys=ON")
        return connection

    @contextmanager
    def _db_connection(self):
        connection = self._connect()
        try:
            with connection:
                yield connection
        finally:
            connection.close()

    def _init_db(self) -> None:
        with self._db_connection() as connection:
            connection.executescript(
                """
                CREATE TABLE IF NOT EXISTS principals (
                    id TEXT PRIMARY KEY,
                    kind TEXT NOT NULL DEFAULT 'anonymous',
                    display_name TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'active',
                    created_at TEXT NOT NULL,
                    last_seen_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS sessions (
                    token_hash TEXT PRIMARY KEY,
                    principal_id TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    last_seen_at TEXT NOT NULL,
                    expires_at TEXT NOT NULL,
                    revoked_at TEXT,
                    FOREIGN KEY(principal_id) REFERENCES principals(id)
                );

                CREATE INDEX IF NOT EXISTS idx_sessions_principal
                    ON sessions(principal_id);

                CREATE TABLE IF NOT EXISTS app_states (
                    principal_id TEXT PRIMARY KEY,
                    source TEXT NOT NULL DEFAULT '',
                    title TEXT NOT NULL DEFAULT '',
                    workdir TEXT NOT NULL DEFAULT '',
                    updated_at TEXT NOT NULL,
                    FOREIGN KEY(principal_id) REFERENCES principals(id)
                );

                CREATE TABLE IF NOT EXISTS user_model_settings (
                    principal_id TEXT PRIMARY KEY,
                    llm_mode TEXT NOT NULL DEFAULT 'platform',
                    llm_provider TEXT NOT NULL DEFAULT '',
                    llm_base_url TEXT NOT NULL DEFAULT '',
                    llm_model TEXT NOT NULL DEFAULT '',
                    llm_api_key_enc TEXT NOT NULL DEFAULT '',
                    asr_mode TEXT NOT NULL DEFAULT 'platform',
                    asr_engine TEXT NOT NULL DEFAULT 'local',
                    asr_base_url TEXT NOT NULL DEFAULT '',
                    asr_model TEXT NOT NULL DEFAULT '',
                    asr_api_key_enc TEXT NOT NULL DEFAULT '',
                    vision_enabled INTEGER NOT NULL DEFAULT 1,
                    updated_at TEXT NOT NULL,
                    FOREIGN KEY(principal_id) REFERENCES principals(id)
                );

                CREATE TABLE IF NOT EXISTS feedback (
                    id TEXT PRIMARY KEY,
                    principal_id TEXT NOT NULL,
                    qq TEXT NOT NULL,
                    content TEXT NOT NULL,
                    image_count INTEGER NOT NULL DEFAULT 0,
                    images_json TEXT NOT NULL DEFAULT '[]',
                    status TEXT NOT NULL DEFAULT 'new',
                    reward_note TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL,
                    FOREIGN KEY(principal_id) REFERENCES principals(id)
                );

                CREATE TABLE IF NOT EXISTS materials (
                    id TEXT PRIMARY KEY,
                    principal_id TEXT NOT NULL,
                    filename TEXT NOT NULL,
                    stored_name TEXT NOT NULL,
                    mime TEXT NOT NULL DEFAULT '',
                    size INTEGER NOT NULL DEFAULT 0,
                    char_count INTEGER NOT NULL DEFAULT 0,
                    extracted_text TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    FOREIGN KEY(principal_id) REFERENCES principals(id)
                );

                CREATE INDEX IF NOT EXISTS idx_feedback_principal_created
                    ON feedback(principal_id, created_at);
                CREATE INDEX IF NOT EXISTS idx_feedback_created
                    ON feedback(created_at);
                CREATE INDEX IF NOT EXISTS idx_materials_principal_created
                    ON materials(principal_id, created_at);
                """
            )
            columns = {
                row["name"]
                for row in connection.execute(
                    "PRAGMA table_info(user_model_settings)"
                ).fetchall()
            }
            if "asr_engine" not in columns:
                connection.execute(
                    "ALTER TABLE user_model_settings "
                    "ADD COLUMN asr_engine TEXT NOT NULL DEFAULT 'local'"
                )

    def _principal_from_row(self, row: sqlite3.Row) -> dict:
        return {
            "id": row["id"],
            "kind": row["kind"],
            "display_name": row["display_name"],
            "status": row["status"],
        }

    def authenticate_or_create(self, token: str | None) -> tuple[dict, str | None]:
        """Return a principal and a new raw token when a cookie must be set."""
        with self._lock, self._db_connection() as connection:
            if token:
                row = connection.execute(
                    """
                    SELECT p.id, p.kind, p.display_name, p.status
                    FROM sessions s
                    JOIN principals p ON p.id = s.principal_id
                    WHERE s.token_hash = ?
                      AND s.revoked_at IS NULL
                      AND s.expires_at > ?
                      AND p.status = 'active'
                    """,
                    (_token_hash(token), _iso()),
                ).fetchone()
                if row:
                    now = _iso()
                    connection.execute(
                        "UPDATE sessions SET last_seen_at = ? WHERE token_hash = ?",
                        (now, _token_hash(token)),
                    )
                    connection.execute(
                        "UPDATE principals SET last_seen_at = ? WHERE id = ?",
                        (now, row["id"]),
                    )
                    return self._principal_from_row(row), None

            principal_id = _safe_id()
            now = _iso()
            display_name = f"访客-{principal_id[:4].upper()}"
            connection.execute(
                """
                INSERT INTO principals
                    (id, kind, display_name, status, created_at, last_seen_at)
                VALUES (?, 'anonymous', ?, 'active', ?, ?)
                """,
                (principal_id, display_name, now, now),
            )
            raw_token = secrets.token_urlsafe(32)
            expires_at = _iso(_utc_now() + timedelta(days=SESSION_DAYS))
            connection.execute(
                """
                INSERT INTO sessions
                    (token_hash, principal_id, created_at, last_seen_at, expires_at)
                VALUES (?, ?, ?, ?, ?)
                """,
                (_token_hash(raw_token), principal_id, now, now, expires_at),
            )
            connection.execute(
                """
                INSERT INTO app_states (principal_id, updated_at)
                VALUES (?, ?)
                """,
                (principal_id, now),
            )
            return {
                "id": principal_id,
                "kind": "anonymous",
                "display_name": display_name,
                "status": "active",
            }, raw_token

    def get_principal(self, principal_id: str) -> dict:
        with self._db_connection() as connection:
            row = connection.execute(
                """
                SELECT id, kind, display_name, status
                FROM principals
                WHERE id = ? AND status = 'active'
                """,
                (principal_id,),
            ).fetchone()
        if not row:
            raise ValueError("用户身份不存在")
        return self._principal_from_row(row)

    def has_valid_session(self, token: str | None) -> bool:
        if not token:
            return False
        with self._db_connection() as connection:
            row = connection.execute(
                """
                SELECT 1
                FROM sessions s
                JOIN principals p ON p.id = s.principal_id
                WHERE s.token_hash = ?
                  AND s.revoked_at IS NULL
                  AND s.expires_at > ?
                  AND p.status = 'active'
                """,
                (_token_hash(token), _iso()),
            ).fetchone()
        return bool(row)

    def get_state(self, principal_id: str) -> dict:
        with self._db_connection() as connection:
            row = connection.execute(
                "SELECT source, title, workdir, updated_at FROM app_states WHERE principal_id = ?",
                (principal_id,),
            ).fetchone()
        if not row:
            return {"source": "", "title": "", "workdir": "", "updated_at": ""}
        return {
            "source": row["source"] or "",
            "title": row["title"] or "",
            "workdir": row["workdir"] or "",
            "updated_at": row["updated_at"] or "",
        }

    def update_state(self, principal_id: str, **changes) -> dict:
        allowed = {"source", "title", "workdir"}
        values = {key: str(value or "") for key, value in changes.items() if key in allowed}
        now = _iso()
        with self._lock, self._db_connection() as connection:
            row = connection.execute(
                "SELECT source, title, workdir FROM app_states WHERE principal_id = ?",
                (principal_id,),
            ).fetchone()
            current = (
                {
                    "source": row["source"] or "",
                    "title": row["title"] or "",
                    "workdir": row["workdir"] or "",
                }
                if row
                else {"source": "", "title": "", "workdir": ""}
            )
            current.update(values)
            connection.execute(
                """
                INSERT INTO app_states
                    (principal_id, source, title, workdir, updated_at)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(principal_id) DO UPDATE SET
                    source = excluded.source,
                    title = excluded.title,
                    workdir = excluded.workdir,
                    updated_at = excluded.updated_at
                """,
                (
                    principal_id,
                    current["source"],
                    current["title"],
                    current["workdir"],
                    now,
                ),
            )
        return {**current, "updated_at": now}

    def workspace_dir(self, principal_id: str) -> str:
        path = os.path.join(self.data_root, "users", principal_id, "workspace")
        os.makedirs(path, exist_ok=True)
        return path

    def uploads_dir(self, principal_id: str) -> str:
        path = os.path.join(self.workspace_dir(principal_id), "uploads")
        os.makedirs(path, exist_ok=True)
        return path

    def materials_dir(self, principal_id: str) -> str:
        path = os.path.join(self.workspace_dir(principal_id), "materials")
        os.makedirs(path, exist_ok=True)
        return path

    def output_dir(self, principal_id: str) -> str:
        path = os.path.join(self.workspace_dir(principal_id), "output")
        os.makedirs(path, exist_ok=True)
        return path

    def list_materials(self, principal_id: str) -> list[dict]:
        with self._db_connection() as connection:
            rows = connection.execute(
                """
                SELECT id, filename, stored_name, mime, size, char_count, created_at
                FROM materials
                WHERE principal_id = ?
                ORDER BY created_at DESC
                """,
                (principal_id,),
            ).fetchall()
        return [dict(row) for row in rows]

    def add_material(
        self,
        principal_id: str,
        *,
        filename: str,
        stored_name: str,
        mime: str,
        size: int,
        text: str,
        limit: int = 8,
    ) -> dict:
        material_id = _safe_id()
        created_at = _iso()
        extracted_text = str(text or "").strip()
        if not extracted_text:
            raise ValueError("资料没有可用文字")
        with self._lock, self._db_connection() as connection:
            count = connection.execute(
                "SELECT COUNT(*) FROM materials WHERE principal_id = ?",
                (principal_id,),
            ).fetchone()[0]
            if count >= max(1, int(limit)):
                raise ValueError(f"每个工作区最多保存 {limit} 份学习资料")
            connection.execute(
                """
                INSERT INTO materials
                    (id, principal_id, filename, stored_name, mime, size,
                     char_count, extracted_text, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    material_id,
                    principal_id,
                    os.path.basename(str(filename or ""))[:240],
                    os.path.basename(str(stored_name or "")),
                    str(mime or "")[:160],
                    max(0, int(size or 0)),
                    len(extracted_text),
                    extracted_text,
                    created_at,
                ),
            )
        return {
            "id": material_id,
            "filename": os.path.basename(str(filename or ""))[:240],
            "stored_name": os.path.basename(str(stored_name or "")),
            "mime": str(mime or "")[:160],
            "size": max(0, int(size or 0)),
            "char_count": len(extracted_text),
            "created_at": created_at,
        }

    def delete_material(self, principal_id: str, material_id: str) -> None:
        material_id = str(material_id or "").strip()
        with self._lock, self._db_connection() as connection:
            row = connection.execute(
                """
                SELECT stored_name
                FROM materials
                WHERE id = ? AND principal_id = ?
                """,
                (material_id, principal_id),
            ).fetchone()
            if not row:
                raise ValueError("学习资料不存在")
            connection.execute(
                "DELETE FROM materials WHERE id = ? AND principal_id = ?",
                (material_id, principal_id),
            )
        path = os.path.join(
            self.materials_dir(principal_id),
            os.path.basename(str(row["stored_name"] or "")),
        )
        try:
            os.remove(path)
        except FileNotFoundError:
            pass

    def material_context(self, principal_id: str, max_chars: int = 120_000) -> str:
        with self._db_connection() as connection:
            rows = connection.execute(
                """
                SELECT filename, extracted_text
                FROM materials
                WHERE principal_id = ?
                ORDER BY created_at ASC
                """,
                (principal_id,),
            ).fetchall()
        chunks = []
        used = 0
        limit = max(1000, int(max_chars))
        for row in rows:
            text = str(row["extracted_text"] or "").strip()
            if not text:
                continue
            header = f"### 资料：{row['filename']}\n"
            remaining = limit - used - len(header)
            if remaining <= 0:
                break
            chunk = header + text[:remaining]
            chunks.append(chunk)
            used += len(chunk) + 2
        return "\n\n".join(chunks).strip()

    def workspace_usage(self, principal_id: str) -> int:
        root = self.workspace_dir(principal_id)
        total = 0
        for base, _dirs, files in os.walk(root):
            for name in files:
                try:
                    total += os.path.getsize(os.path.join(base, name))
                except OSError:
                    continue
        return total

    def create_feedback(self, principal_id: str, payload: dict) -> dict:
        if not isinstance(payload, dict):
            raise ValueError("反馈内容无效")
        qq = str(payload.get("qq") or "").strip()
        content = str(payload.get("content") or "").strip()
        raw_images = payload.get("images") or []
        if not re.fullmatch(r"[1-9]\d{4,11}", qq):
            raise ValueError("请填写有效的 QQ 号")
        if len(content) > FEEDBACK_MAX_CONTENT:
            raise ValueError("反馈内容不能超过 5000 字")
        if not isinstance(raw_images, list):
            raise ValueError("反馈图片列表无效")
        if len(raw_images) > FEEDBACK_MAX_IMAGES:
            raise ValueError("最多上传 6 张反馈图片")
        if not content and not raw_images:
            raise ValueError("请填写反馈内容或添加图片")

        decoded_images = [_decode_feedback_image(item) for item in raw_images]
        total_image_bytes = sum(len(item[2]) for item in decoded_images)
        if total_image_bytes > FEEDBACK_MAX_TOTAL_IMAGE_BYTES:
            raise ValueError("反馈图片总大小不能超过 15 MB")

        feedback_id = _safe_id()
        created_at = _iso()
        cutoff = _iso(_utc_now() - timedelta(hours=1))
        feedback_dir = os.path.join(self.data_root, "feedback", feedback_id)
        written_paths: list[str] = []
        image_manifest = []

        with self._lock:
            with self._db_connection() as connection:
                recent = connection.execute(
                    """
                    SELECT COUNT(*)
                    FROM feedback
                    WHERE principal_id = ? AND created_at >= ?
                    """,
                    (principal_id, cutoff),
                ).fetchone()[0]
            if recent >= FEEDBACK_HOURLY_LIMIT:
                raise ValueError("反馈提交太频繁，请稍后再试")

            try:
                os.makedirs(feedback_dir, exist_ok=False)
                for index, (mime, original_name, data) in enumerate(
                    decoded_images, start=1
                ):
                    filename = f"{index}{FEEDBACK_IMAGE_EXTENSIONS[mime]}"
                    image_path = os.path.join(feedback_dir, filename)
                    with open(image_path, "xb") as handle:
                        handle.write(data)
                    written_paths.append(image_path)
                    image_manifest.append(
                        {
                            "file": filename,
                            "name": original_name,
                            "type": mime,
                            "size": len(data),
                        }
                    )

                manifest = {
                    "id": feedback_id,
                    "principal_id": principal_id,
                    "qq": qq,
                    "content": content,
                    "images": image_manifest,
                    "status": "new",
                    "reward_note": "",
                    "created_at": created_at,
                }
                manifest_path = os.path.join(feedback_dir, "feedback.json")
                with open(manifest_path, "x", encoding="utf-8") as handle:
                    json.dump(manifest, handle, ensure_ascii=False, indent=2)
                written_paths.append(manifest_path)

                with self._db_connection() as connection:
                    connection.execute(
                        """
                        INSERT INTO feedback
                            (id, principal_id, qq, content, image_count,
                             images_json, status, reward_note, created_at)
                        VALUES (?, ?, ?, ?, ?, ?, 'new', '', ?)
                        """,
                        (
                            feedback_id,
                            principal_id,
                            qq,
                            content,
                            len(image_manifest),
                            json.dumps(image_manifest, ensure_ascii=False),
                            created_at,
                        ),
                    )
            except Exception:
                for path in reversed(written_paths):
                    try:
                        os.remove(path)
                    except OSError:
                        pass
                try:
                    os.rmdir(feedback_dir)
                except OSError:
                    pass
                raise

        return {"id": feedback_id, "created_at": created_at}

    def get_feedback(self, feedback_id: str) -> dict:
        with self._db_connection() as connection:
            row = connection.execute(
                "SELECT * FROM feedback WHERE id = ?",
                (feedback_id,),
            ).fetchone()
        if not row:
            raise ValueError("反馈记录不存在")
        result = dict(row)
        result["images"] = json.loads(result.pop("images_json") or "[]")
        return result

    def list_feedback(self, status: str = "", limit: int = 200) -> list[dict]:
        status = str(status or "").strip()
        if status and status not in FEEDBACK_STATUSES:
            raise ValueError("反馈状态无效")
        limit = max(1, min(500, int(limit)))
        query = "SELECT * FROM feedback"
        params: list = []
        if status:
            query += " WHERE status = ?"
            params.append(status)
        query += " ORDER BY created_at DESC LIMIT ?"
        params.append(limit)
        with self._db_connection() as connection:
            rows = connection.execute(query, params).fetchall()
        results = []
        for row in rows:
            item = dict(row)
            item["images"] = json.loads(item.pop("images_json") or "[]")
            results.append(item)
        return results

    def update_feedback(
        self,
        feedback_id: str,
        status: str,
        reward_note: str = "",
    ) -> dict:
        status = str(status or "").strip()
        reward_note = str(reward_note or "").strip()
        if status not in FEEDBACK_STATUSES:
            raise ValueError("反馈状态无效")
        if len(reward_note) > 500:
            raise ValueError("奖励备注不能超过 500 字")
        with self._lock, self._db_connection() as connection:
            row = connection.execute(
                "SELECT * FROM feedback WHERE id = ?",
                (feedback_id,),
            ).fetchone()
            if not row:
                raise ValueError("反馈记录不存在")
            connection.execute(
                """
                UPDATE feedback
                SET status = ?, reward_note = ?
                WHERE id = ?
                """,
                (status, reward_note, feedback_id),
            )

        manifest_path = os.path.join(
            self.data_root,
            "feedback",
            feedback_id,
            "feedback.json",
        )
        if os.path.isfile(manifest_path):
            try:
                with open(manifest_path, "r", encoding="utf-8") as handle:
                    manifest = json.load(handle)
                manifest["status"] = status
                manifest["reward_note"] = reward_note
                with open(manifest_path, "w", encoding="utf-8") as handle:
                    json.dump(manifest, handle, ensure_ascii=False, indent=2)
            except (OSError, json.JSONDecodeError):
                pass
        return self.get_feedback(feedback_id)

    def _settings_row(self, principal_id: str) -> dict:
        with self._db_connection() as connection:
            row = connection.execute(
                "SELECT * FROM user_model_settings WHERE principal_id = ?",
                (principal_id,),
            ).fetchone()
        if not row:
            return {
                "llm_mode": "custom" if self.local_distribution else "platform",
                "llm_provider": "",
                "llm_base_url": "",
                "llm_model": "",
                "llm_api_key_enc": "",
                "asr_mode": "platform",
                "asr_engine": "local",
                "asr_base_url": "",
                "asr_model": "",
                "asr_api_key_enc": "",
                "vision_enabled": 1,
            }
        return dict(row)

    def get_settings(self, principal_id: str) -> dict:
        return self._settings_row(principal_id)

    def update_settings(self, principal_id: str, payload: dict) -> dict:
        current = self._settings_row(principal_id)
        llm = payload.get("llm") or {}
        asr = payload.get("asr") or {}
        asr_cloud = asr.get("cloud") or {}
        vision = payload.get("vision") or {}

        llm_mode = str(
            "custom"
            if self.local_distribution
            else (llm.get("mode") or current["llm_mode"] or "platform")
        ).strip()
        asr_engine = str(
            asr.get("engine")
            or current.get("asr_engine")
            or ("cloud" if current["asr_mode"] == "custom" else "local")
        ).strip()
        if asr_engine not in {"local", "cloud"}:
            raise ValueError("语音转写引擎无效")
        asr_mode = str(
            ("custom" if asr_engine == "cloud" else "platform")
            if self.local_distribution
            else (asr.get("mode") or current["asr_mode"] or "platform")
        ).strip()
        if llm_mode not in {"platform", "custom"}:
            raise ValueError("文本模型来源无效")
        if asr_mode not in {"platform", "custom"}:
            raise ValueError("语音模型来源无效")
        if asr_mode == "custom":
            asr_engine = "cloud"

        llm_base_url = str(llm.get("base_url") or current["llm_base_url"] or "").strip()
        asr_base_url = str(
            asr_cloud.get("base_url")
            or asr.get("base_url")
            or current["asr_base_url"]
            or ""
        ).strip()
        if llm_mode == "custom":
            llm_base_url = validate_custom_base_url(
                llm_base_url,
                allow_private=self.local_distribution,
            )
            if not str(llm.get("model") or current["llm_model"] or "").strip():
                raise ValueError("请填写自己的文本模型名称")
        if asr_mode == "custom":
            asr_base_url = validate_custom_base_url(
                asr_base_url,
                allow_private=self.local_distribution,
            )
            if not str(
                asr_cloud.get("model")
                or asr.get("model")
                or current["asr_model"]
                or ""
            ).strip():
                raise ValueError("请填写自己的语音模型名称")

        llm_key = str(llm.get("api_key") or "").strip()
        asr_key = str(asr_cloud.get("api_key") or asr.get("api_key") or "").strip()
        llm_key_enc = current["llm_api_key_enc"]
        asr_key_enc = current["asr_api_key_enc"]
        if (
            llm_base_url.rstrip("/")
            != str(current["llm_base_url"] or "").rstrip("/")
            and not llm_key
        ):
            llm_key_enc = ""
        if (
            asr_base_url.rstrip("/")
            != str(current["asr_base_url"] or "").rstrip("/")
            and not asr_key
        ):
            asr_key_enc = ""
        if llm_key:
            llm_key_enc = self.secret_box.encrypt(llm_key)
        if asr_key:
            asr_key_enc = self.secret_box.encrypt(asr_key)

        values = {
            "llm_mode": llm_mode,
            "llm_provider": str(
                llm.get("provider") or current["llm_provider"] or "自定义模型"
            ).strip(),
            "llm_base_url": llm_base_url,
            "llm_model": str(llm.get("model") or current["llm_model"] or "").strip(),
            "llm_api_key_enc": llm_key_enc,
            "asr_mode": asr_mode,
            "asr_engine": asr_engine,
            "asr_base_url": asr_base_url,
            "asr_model": str(
                asr_cloud.get("model") or asr.get("model") or current["asr_model"] or ""
            ).strip(),
            "asr_api_key_enc": asr_key_enc,
            "vision_enabled": 1
            if vision.get("enabled", bool(current["vision_enabled"]))
            else 0,
            "updated_at": _iso(),
        }
        with self._lock, self._db_connection() as connection:
            connection.execute(
                """
                INSERT INTO user_model_settings
                    (principal_id, llm_mode, llm_provider, llm_base_url,
                     llm_model, llm_api_key_enc, asr_mode, asr_engine,
                     asr_base_url, asr_model, asr_api_key_enc,
                     vision_enabled, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(principal_id) DO UPDATE SET
                    llm_mode = excluded.llm_mode,
                    llm_provider = excluded.llm_provider,
                    llm_base_url = excluded.llm_base_url,
                    llm_model = excluded.llm_model,
                    llm_api_key_enc = excluded.llm_api_key_enc,
                    asr_mode = excluded.asr_mode,
                    asr_engine = excluded.asr_engine,
                    asr_base_url = excluded.asr_base_url,
                    asr_model = excluded.asr_model,
                    asr_api_key_enc = excluded.asr_api_key_enc,
                    vision_enabled = excluded.vision_enabled,
                    updated_at = excluded.updated_at
                """,
                (
                    principal_id,
                    values["llm_mode"],
                    values["llm_provider"],
                    values["llm_base_url"],
                    values["llm_model"],
                    values["llm_api_key_enc"],
                    values["asr_mode"],
                    values["asr_engine"],
                    values["asr_base_url"],
                    values["asr_model"],
                    values["asr_api_key_enc"],
                    values["vision_enabled"],
                    values["updated_at"],
                ),
            )
        return self._settings_row(principal_id)

    def public_config(self, principal_id: str) -> dict:
        admin = pipeline.load_config()
        settings = self._settings_row(principal_id)
        llm_mode = (
            "custom"
            if self.local_distribution
            else (settings["llm_mode"] or "platform")
        )
        asr_mode = settings["asr_mode"] or "platform"
        asr_engine = settings.get("asr_engine") or (
            "cloud" if asr_mode == "custom" else admin["asr"].get("engine", "local")
        )
        if asr_engine not in {"local", "cloud"}:
            asr_engine = "local"

        admin_llm = admin["llm"]
        admin_cloud = admin["asr"]["cloud"]
        if llm_mode == "platform":
            llm_view = {
                "mode": "platform",
                "provider": admin_llm.get("provider") or "平台模型",
                "model": admin_llm.get("model") or "",
                "configured": pipeline.has_model_config(admin_llm),
            }
        else:
            custom_key = self.secret_box.decrypt(settings["llm_api_key_enc"])
            llm_view = {
                "mode": "custom",
                "provider": settings["llm_provider"] or "自定义模型",
                "base_url": settings["llm_base_url"],
                "model": settings["llm_model"],
                "configured": bool(
                    settings["llm_model"]
                    and (custom_key or pipeline.is_local_endpoint(settings["llm_base_url"]))
                ),
            }

        if asr_mode == "platform":
            local_view = dict(admin["asr"].get("local", {}))
            local_model = str(local_view.get("model") or "")
            if os.path.sep in local_model or "/" in local_model:
                local_view["model"] = os.path.basename(local_model)
            asr_view = {
                "mode": "platform",
                "engine": asr_engine,
                "local": local_view,
                "cloud": {
                    "model": admin_cloud.get("model") or "",
                    "configured": (
                        asr_engine == "local"
                        or _public_key_state(admin_cloud.get("api_key"))
                    ),
                },
            }
        else:
            custom_key = self.secret_box.decrypt(settings["asr_api_key_enc"])
            asr_view = {
                "mode": "custom",
                "engine": "cloud",
                "local": admin["asr"].get("local", {}),
                "cloud": {
                    "base_url": settings["asr_base_url"],
                    "model": settings["asr_model"],
                    "configured": bool(
                        settings["asr_model"]
                        and (
                            custom_key
                            or pipeline.is_local_endpoint(settings["asr_base_url"])
                        )
                    ),
                },
            }

        return {
            "llm": llm_view,
            "asr": asr_view,
            "vision": {
                "enabled": bool(settings["vision_enabled"]),
                "uses_unified_model": True,
            },
            "distribution": "local" if self.local_distribution else "server",
        }

    def resolve_config(self, principal_id: str) -> dict:
        config = copy.deepcopy(pipeline.load_config())
        settings = self._settings_row(principal_id)
        if self.local_distribution or settings["llm_mode"] == "custom":
            config["llm"] = {
                "provider": settings["llm_provider"] or "自定义模型",
                "base_url": settings["llm_base_url"],
                "model": settings["llm_model"],
                "api_key": self.secret_box.decrypt(settings["llm_api_key_enc"]),
            }
        if settings["asr_mode"] == "custom":
            config["asr"]["engine"] = "cloud"
            config["asr"]["cloud"] = {
                "base_url": settings["asr_base_url"],
                "model": settings["asr_model"],
                "api_key": self.secret_box.decrypt(settings["asr_api_key_enc"]),
            }
        else:
            engine = settings.get("asr_engine") or config["asr"].get("engine", "local")
            config["asr"]["engine"] = engine if engine in {"local", "cloud"} else "local"
        config["vision"]["enabled"] = bool(settings["vision_enabled"])
        return config

    def resolve_llm_draft(self, principal_id: str, overrides: dict | None = None) -> dict:
        config = dict(self.resolve_config(principal_id)["llm"])
        saved_base_url = str(config.get("base_url") or "").rstrip("/")
        overrides = overrides or {}
        for key in ("provider", "base_url", "model"):
            if key in overrides:
                config[key] = str(overrides[key] or "").strip()
        typed_key = str(overrides.get("api_key") or "").strip()
        if typed_key:
            config["api_key"] = typed_key
        elif str(config.get("base_url") or "").rstrip("/") != saved_base_url:
            config["api_key"] = ""
        return config

    def resolve_asr_draft(self, principal_id: str, overrides: dict | None = None) -> dict:
        config = dict(self.resolve_config(principal_id)["asr"]["cloud"])
        saved_base_url = str(config.get("base_url") or "").rstrip("/")
        overrides = overrides or {}
        for key in ("base_url", "model"):
            if key in overrides:
                config[key] = str(overrides[key] or "").strip()
        typed_key = str(overrides.get("api_key") or "").strip()
        if typed_key:
            config["api_key"] = typed_key
        elif str(config.get("base_url") or "").rstrip("/") != saved_base_url:
            config["api_key"] = ""
        return config
