"""同济录播适配。凭据始终由独立 Edge 配置目录管理。"""
from __future__ import annotations

import base64
import hashlib
import json
import os
from pathlib import Path
import re
import socket
import struct
import subprocess
import threading
import time
from urllib.parse import parse_qs, quote, urlencode, urljoin, urlsplit

import requests

SITE = "https://look.tongji.edu.cn"
PROFILE = Path(__file__).resolve().parent / "data/browser-profiles/tongji-look"
_LOCK = threading.RLock()
_LOGIN = "请打开同济登录窗口，完成登录后刷新状态。"


class TongjiError(ValueError):
    """可直接展示的错误，不包含请求地址或凭据。"""

    def __init__(self, code, message):
        super().__init__(message)
        self.code = code


def is_tongji_look_url(url):
    try:
        return urlsplit(url).hostname == "look.tongji.edu.cn"
    except ValueError:
        return False


def parse_livingroom(url):
    p = urlsplit(url)
    args = parse_qs(p.query, keep_blank_values=True)
    keys = ("course_id", "sub_id", "tenant_code")
    if (p.scheme != "https" or p.netloc.lower() not in ("look.tongji.edu.cn", "look.tongji.edu.cn:443")
            or p.path.rstrip("/") != "/livingroom"
            or any(len(args.get(k, [])) != 1 or not re.fullmatch(r"[0-9]{1,20}", args[k][0])
                   for k in keys if k != "tenant_code" or k in args)):
        raise TongjiError("url", "请复制同济录课播放页链接，需包含 course_id 和 sub_id。")
    return {k: args[k][0] for k in keys if k in args}


def canonical_url(url):
    return SITE + "/livingroom?" + urlencode(parse_livingroom(url))


def _edge():
    for key in ("ProgramFiles(x86)", "ProgramFiles", "LOCALAPPDATA"):
        if os.getenv(key):
            exe = Path(os.environ[key]) / "Microsoft/Edge/Application/msedge.exe"
            if exe.is_file():
                return str(exe)
    raise TongjiError("edge", "未找到 Microsoft Edge，请安装后重试。")


def _cdp(port, path, method, **params):
    """通过回环地址发送一次 Edge 调试命令，支持分帧响应和心跳。"""
    with socket.create_connection(("127.0.0.1", port), timeout=15) as sock, sock.makefile("rb") as stream:
        key = base64.b64encode(os.urandom(16)).decode()
        sock.sendall((f"GET {path} HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\n"
                      f"Upgrade: websocket\r\nConnection: Upgrade\r\nSec-WebSocket-Key: {key}\r\n"
                      "Sec-WebSocket-Version: 13\r\n\r\n").encode())
        accept = base64.b64encode(hashlib.sha1((key + "258EAFA5-E914-47DA-95CA-C5AB0DC85B11").encode()).digest())
        if b" 101 " not in stream.readline():
            raise OSError
        headers = []
        while (line := stream.readline()) not in (b"\r\n", b""):
            headers.append(line.strip().split(b": ", 1)[-1])
        if accept not in headers:
            raise OSError

        def send(op, data):
            mask = os.urandom(4)
            size = len(data)
            length = bytes([128 | size]) if size < 126 else struct.pack("!BH", 254, size)
            sock.sendall(bytes([128 | op]) + length + mask +
                         bytes(b ^ mask[i % 4] for i, b in enumerate(data)))

        send(1, json.dumps(dict(id=1, method=method, params=params)).encode())
        buf = bytearray()
        while True:
            flags, size = struct.unpack("!BB", stream.read(2))
            if size in (126, 127):
                size = int.from_bytes(stream.read(2 if size == 126 else 8), "big")
            if len(buf) + size > 32 << 20 or flags & 15 == 8:
                raise OSError
            data = stream.read(size)
            if flags & 15 == 9:
                send(10, data)
                continue
            buf.extend(data)
            if flags & 128:
                msg = json.loads(buf)
                buf.clear()
                if msg.get("id") == 1:
                    return msg["result"]


def _local(port, path, method="GET"):
    with requests.Session() as session:
        session.trust_env = False
        r = session.request(method, f"http://127.0.0.1:{port}/json/{path}",
                            timeout=(.3, 3), allow_redirects=False)
        r.raise_for_status()
        return r


def _active():
    # 校验浏览器实例标识，避免复用旧端口上其他浏览器的会话。
    try:
        raw, path = (PROFILE / "DevToolsActivePort").read_text().splitlines()[:2]
        port = int(raw)
        if (re.fullmatch(r"/devtools/browser/[\da-f-]+", path)
                and urlsplit(_local(port, "version").json()["webSocketDebuggerUrl"]).path == path):
            return port, path
    except (OSError, ValueError, KeyError, requests.RequestException):
        pass


def _start(hidden):
    PROFILE.mkdir(parents=True, exist_ok=True)
    args = [_edge(), f"--user-data-dir={PROFILE}", "--remote-debugging-port=0",
            "--remote-debugging-address=127.0.0.1", "--no-first-run", "--no-default-browser-check",
            "--disable-background-mode", "--disable-sync", "--disable-session-crashed-bubble"]
    if hidden:
        args.append("--headless=new")
    subprocess.Popen(args + [SITE + "/"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    for _ in range(60):
        time.sleep(.2)
        if active := _active():
            return active
    raise TongjiError("edge", "独立 Edge 未能启动，请关闭同济专用窗口后重试。")


_pending_login = None


def _login_page(port):
    """只观察现有页面，认证或跳转期间不创建标签，也不切换焦点。"""
    pages = [p for p in _local(port, "list").json() if p["type"] == "page"]
    if not pages or any(not p["url"].startswith(SITE + "/") or
                        urlsplit(p["url"]).path.startswith(("/yjlogin", "/casapi", "/login"))
                        for p in pages):
        return None
    return pages[0]["id"]


def _close_browser(instance):
    """关闭指定实例，并等待调试端口释放后再允许复用配置目录。"""
    try:
        _cdp(*instance, "Browser.close")
    except (OSError, KeyError, struct.error):
        # Edge 可能在返回命令响应前就断开连接。
        pass
    for _ in range(30):
        if _active() != instance:
            return True
        time.sleep(.1)
    return False


def _finish_login(instance):
    global _pending_login
    time.sleep(.7)
    with _LOCK:
        if _pending_login is not instance or _active() != instance:
            return
        try:
            if _login_page(instance[0]) and _close_browser(instance):
                _pending_login = None
        except (requests.RequestException, ValueError, KeyError):
            # 用户可能恰好关闭了窗口，交给下一轮确认实例是否仍存在。
            return


def _logged_in(browser):
    info = browser.read("/userapi/v1/infosimple")
    return isinstance(info, dict) and bool(info)


def _watch_login(instance):
    """轮询及网络请求不占用业务锁，只有关闭时才与后台解析互斥。"""
    global _pending_login
    deadline = time.monotonic() + 600
    while time.monotonic() < deadline:
        time.sleep(1.5)
        if _pending_login is not instance or _active() != instance:
            break
        try:
            browser = _Browser()
            browser.port, browser.path = instance
            browser.hidden = False
            browser.page = _login_page(browser.port)
            if browser.page and _logged_in(browser):
                _finish_login(instance)
                if _pending_login is not instance:
                    return
        except (TongjiError, OSError, requests.RequestException, KeyError, ValueError, struct.error):
            continue
    with _LOCK:
        if _pending_login is instance:
            _pending_login = None


def launch_login_browser():
    global _pending_login
    with _LOCK:
        active = _active()
        if not active:
            _pending_login = _start(False)
            threading.Thread(target=_watch_login, args=(_pending_login,), daemon=True).start()
        return {"opened": True}


def _eval(port, page, expression):
    result = _cdp(port, "/devtools/page/" + page, "Runtime.evaluate",
                  expression=expression, returnByValue=True, awaitPromise=True)
    return result["result"].get("value")


class _Browser:
    """只在专用浏览器内执行同源读取，关闭临时创建的标签。"""

    def __enter__(self):
        active = _active()
        self.hidden = not active
        self.port, self.path = active or _start(True)
        self.created = []
        self.page = None
        return self

    def open(self, url):
        page = _local(self.port, "new?" + quote(url, safe=""), "PUT").json()["id"]
        self.created.append(page)
        return page

    def read(self, path):
        if not self.page and not self.hidden:
            self.page = _login_page(self.port)
            if not self.page:
                raise TongjiError("login", _LOGIN)
        if not self.page:
            pages = _local(self.port, "list").json()
            self.page = next((p["id"] for p in pages if p["type"] == "page"
                              and p["url"].startswith(SITE + "/")), None) or self.open(SITE + "/")
            for _ in range(40):
                if _eval(self.port, self.page, "location.origin") == SITE:
                    break
                time.sleep(.2)
        expr = ("location.origin===" + json.dumps(SITE) + " && fetch(" + json.dumps(path)
                + ",{cache:'no-store',redirect:'error'}).then(r=>r.json()).catch(()=>null)")
        if path == "/userapi/v1/infosimple" and not getattr(self, "hidden", False):
            # 页面仍在加载时留给下一轮检测，限制可见窗口的状态请求时长。
            expr = ("document.readyState==='complete' && location.origin===" + json.dumps(SITE)
                    + " && fetch('/userapi/v1/infosimple',{cache:'no-store',redirect:'error',"
                    "signal:AbortSignal.timeout(2500)}).then(r=>r.json()).catch(()=>null)")
        result = _eval(self.port, self.page, expr)
        if not isinstance(result, dict):
            raise TongjiError("login", _LOGIN)
        code = str(result.get("code"))
        if code not in ("0", "200"):
            if code == "403" and "study-auth" in path:
                raise TongjiError("permission", "当前账号没有这节录课的观看权限。")
            raise TongjiError("login", _LOGIN)
        if path == "/userapi/v1/infosimple":
            if code != "200":
                return {}
            return result["data"] if result.get("data") is not None else result.get("params") or {}
        return result.get("data") or {}

    def current_src(self, url):
        page = self.open(url)
        for _ in range(40):
            time.sleep(.5)
            src = _eval(self.port, page, "location.origin===" + json.dumps(SITE)
                        + " && document.querySelector('video')?.currentSrc")
            if src and src.startswith("https://"):
                return src
        return ""

    def __exit__(self, *_):
        try:
            if self.hidden:
                _close_browser((self.port, self.path))
            else:
                for page in self.created:
                    _local(self.port, "close/" + page)
        except (OSError, requests.RequestException, struct.error, KeyError):
            pass


def get_login_status():
    with _LOCK:
        if not PROFILE.exists():
            return {"logged_in": False}
        try:
            with _Browser() as browser:
                logged_in = _logged_in(browser)
                pending = _pending_login
                if not logged_in or not pending or (browser.port, browser.path) != pending:
                    return {"logged_in": logged_in}
        except TongjiError as exc:
            if exc.code != "login":
                raise
            return {"logged_in": False}
        except Exception:
            raise TongjiError("edge", "无法读取独立 Edge 登录状态，请重新打开登录窗口。") from None

    _finish_login(pending)
    return {"logged_in": True}


def clear_login_session():
    """仅清除该专用浏览器的登录 Cookie，不删除目录或其他浏览器数据。"""
    global _pending_login
    with _LOCK:
        _pending_login = None
        if PROFILE.exists():
            with _Browser() as browser:
                _cdp(browser.port, browser.path, "Storage.clearCookies")
        return {"logged_in": False}


def check_permission(auth):
    if not all(str(auth.get(k)).lower() in ("1", "true") for k in ("hasPermission", "videoPermission")):
        raise TongjiError("permission", "当前账号没有这节录课的观看权限。")


def _values(obj):
    if isinstance(obj, list):
        return obj
    if isinstance(obj, dict):
        return [obj] if "preview_url" in obj else list(obj.values())
    return [obj] if isinstance(obj, str) else []


def _media_url(value):
    if not isinstance(value, str) or not value:
        return ""
    url = urljoin(SITE + "/", value)
    p = urlsplit(url)
    if p.scheme == "https" and p.netloc.lower() == "look.tongji.edu.cn" and p.path.lower().endswith(".mp4"):
        return url
    return ""


def _probe(url):
    try:
        with requests.get(url, headers={"Range": "bytes=0-1"}, stream=True,
                          timeout=(5, 10), allow_redirects=False) as response:
            return (response.status_code in (200, 206)
                    and response.headers.get("Content-Type", "").lower().startswith("video/mp4"))
    except requests.RequestException:
        return False


def _tracks(data):
    tracks = {"main": [], "teacher": [], "ppt": [], "student": []}

    def collect(role, values):
        for item in _values(values):
            url = _media_url(item.get("preview_url") if isinstance(item, dict) else item)
            if url and url not in tracks[role]:
                tracks[role].append(url)

    segments = data.get("segment_video_list")
    if isinstance(segments, dict) and any(k.endswith("_list") for k in segments):
        segments = [segments]
    for segment in _values(segments):
        if isinstance(segment, dict):
            for role in ("teacher", "ppt", "student"):
                collect(role, segment.get(role + "_list"))
    collect("main", data.get("video_list"))
    collect("main", data.get("playurl"))
    return tracks


def _resolve(browser, url):
    args = parse_livingroom(url)
    course, sub = args["course_id"], args["sub_id"]
    detail = browser.read("/courseapi/v3/multi-search/get-course-detail?course_id=" + course)
    auth = browser.read(f"/coursesourceapi/course/study-auth/{course}/{sub}")
    check_permission(auth)
    data = browser.read(f"/courseapi/v3/portal-home-setting/get-sub-info?course_id={course}&sub_id={sub}")
    if str(data.get("is_export")).lower() not in ("1", "true", "yes"):
        raise TongjiError("export", "此录课未开放导出，请在同济平台观看。")
    for field in ("drm", "is_drm", "encrypted", "is_encrypted", "is_m3u8"):
        if str(data.get(field, "")).lower() not in ("", "0", "false", "no", "none"):
            raise TongjiError("format", "暂不支持加密、DRM 或 HLS 录课，请使用可导出的 MP4。")
    tracks = _tracks(data)
    secondary = set(tracks["ppt"] + tracks["student"])
    candidates = [u for u in tracks["main"] if u not in secondary] + tracks["teacher"]
    media = next((u for u in dict.fromkeys(candidates) if _probe(u)), "")
    if not media:
        media = _media_url(browser.current_src(canonical_url(url)))
        if not media or not _probe(media):
            raise TongjiError("media", "未找到可用的同济 MP4，请确认登录、校园网连接及播放权限。")
    name = data.get("course_title") or detail.get("title")
    title = " - ".join(dict.fromkeys(x for x in (name, data.get("sub_title")) if x))
    return {"video_url": media, "audio_url": "", "headers": {}, "tracks": tracks,
            "title": title or "同济录课", "tongji": True}


def resolve_media(url):
    parse_livingroom(url)
    with _LOCK:
        if not PROFILE.exists():
            raise TongjiError("login", _LOGIN)
        try:
            with _Browser() as browser:
                return _resolve(browser, url)
        except TongjiError:
            raise
        except Exception:
            raise TongjiError("browser", "同济录课解析失败，请检查网络并重新登录。") from None


def download(media, workdir, check_cancel):
    target = Path(workdir) / "tongji.mp4"
    part = target.with_suffix(".part")
    try:
        with requests.get(media["video_url"], stream=True, timeout=(10, 90),
                          allow_redirects=False) as response:
            if response.status_code != 200 or not response.headers.get("Content-Type", "").lower().startswith("video/mp4"):
                raise TongjiError("download", "同济媒体地址已失效，请重新打开课程链接。")
            with part.open("wb") as handle:
                for chunk in response.iter_content(256 * 1024):
                    check_cancel()
                    handle.write(chunk)
            if response.headers.get("Content-Length") and part.stat().st_size != int(response.headers["Content-Length"]):
                raise TongjiError("download", "同济录课下载不完整，请重试。")
        part.replace(target)
        return str(target)
    except requests.RequestException:
        raise TongjiError("download", "下载同济录课失败，请检查校园网连接并重试。") from None
    finally:
        part.unlink(missing_ok=True)

