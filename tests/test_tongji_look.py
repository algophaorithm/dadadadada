"""同济适配的离线契约测试，不接触真实账号和专用配置目录。"""
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import Mock, patch

import requests

import pipeline
import server
import tongji as tj


URL = tj.SITE + "/livingroom?sub_id=2&course_id=1"
MP4 = tj.SITE + "/media/main.mp4"
PPT = tj.SITE + "/media/slides.mp4"


class MediaTests(unittest.TestCase):
    def setUp(self):
        self.auth = {"hasPermission": True, "videoPermission": True}
        self.info = {"is_export": "1", "is_m3u8": "no", "sub_title": "第三节",
                     "video_list": {"0": {"preview_url": MP4}}}
        self.browser = Mock()
        self.browser.read.side_effect = [{"title": "控制工程"}, self.auth, self.info]
        self.probe = patch.object(tj, "_probe", return_value=True)
        self.check = self.probe.start()
        self.addCleanup(self.probe.stop)

    def resolve(self):
        return tj._resolve(self.browser, URL)

    def test_url(self):
        self.assertTrue(tj.is_tongji_look_url(URL))
        self.assertEqual(tj.parse_livingroom(URL), {"course_id": "1", "sub_id": "2"})
        self.assertEqual(tj.parse_livingroom(URL + "&tenant_code=222")["tenant_code"], "222")
        self.assertFalse(tj.is_tongji_look_url("https://look.tongji.edu.cn.example.org"))
        for url in [tj.SITE, URL.split("&")[0], URL + "&sub_id=3",
                    URL.replace("https:", "http:"), URL + "x", URL.replace("look.", "other.")]:
            with self.subTest(url=url), self.assertRaises(tj.TongjiError):
                tj.parse_livingroom(url)
        self.assertNotIn("extra", tj.canonical_url(URL + "&extra=123"))

    def test_single(self):
        media = self.resolve()
        self.assertEqual(media["title"], "控制工程 - 第三节")
        self.assertEqual(media["video_url"], MP4)
        self.assertEqual([call.args[0] for call in self.browser.read.call_args_list], [
            "/courseapi/v3/multi-search/get-course-detail?course_id=1",
            "/coursesourceapi/course/study-auth/1/2",
            "/courseapi/v3/portal-home-setting/get-sub-info?course_id=1&sub_id=2"])
        self.browser.current_src.assert_not_called()

    def test_tracks(self):
        self.info.update(video_list=[{"preview_url": PPT}], segment_video_list={
            "0": {"ppt_list": {"preview_url": PPT}, "teacher_list": [{"preview_url": MP4}]}})
        media = self.resolve()
        self.assertEqual(media["tracks"]["ppt"], [PPT])
        self.assertEqual(media["video_url"], MP4)

    def test_playurl(self):
        self.info.update(video_list={}, playurl={"4": MP4})
        self.assertEqual(self.resolve()["video_url"], MP4)

    def test_signed_fallback(self):
        self.check.side_effect = [False, True]
        self.browser.current_src.return_value = MP4 + "?t=123"
        self.assertEqual(self.resolve()["video_url"], MP4 + "?t=123")
        self.browser.current_src.assert_called_once_with(tj.canonical_url(URL))

    def test_reject_foreign_media(self):
        self.info["video_list"] = [{"preview_url": "https://example.org/a.mp4"}]
        self.browser.current_src.return_value = "blob:example"
        with self.assertRaisesRegex(tj.TongjiError, "未找到"):
            self.resolve()
        self.check.assert_not_called()

    def test_permission(self):
        self.auth["videoPermission"] = "0"
        with self.assertRaisesRegex(tj.TongjiError, "观看权限"):
            self.resolve()
        self.check.assert_not_called()

    def test_export(self):
        self.info["is_export"] = "0"
        with self.assertRaisesRegex(tj.TongjiError, "导出"):
            self.resolve()

    def test_drm(self):
        self.info["drm"] = True
        with self.assertRaisesRegex(tj.TongjiError, "DRM"):
            self.resolve()

    def test_hls(self):
        self.info["is_m3u8"] = "yes"
        with self.assertRaisesRegex(tj.TongjiError, "HLS"):
            self.resolve()

    def test_login_status_payloads(self):
        info = {"id": 1, "account": "demo"}
        browser = tj._Browser()
        browser.port, browser.page = 1, "test"
        cases = [
            ({"code": 200, "message": "success", "params": info}, True),
            ({"code": 200, "data": info}, True),
            ({"code": 200, "data": None, "params": info}, True),
            ({"code": 200, "params": {}}, False),
            ({"code": 200, "data": {}}, False),
            ({"code": 200, "params": ["invalid"]}, False),
            ({"code": 401, "params": info}, False),
            ({"code": 0, "params": info}, False),
        ]
        with patch.object(tj, "PROFILE") as profile, patch.object(tj, "_Browser") as factory:
            profile.exists.return_value = True
            factory.return_value.__enter__.return_value = browser
            for payload, expected in cases:
                with self.subTest(payload=payload), patch.object(tj, "_eval", return_value=payload):
                    self.assertEqual(tj.get_login_status(), {"logged_in": expected})

    def test_expired(self):
        browser = tj._Browser()
        browser.port, browser.page = 1, "test"
        with patch.object(tj, "_eval", return_value={"code": 401}), self.assertRaisesRegex(tj.TongjiError, "登录"):
            browser.read("/userapi/v1/infosimple")

    def test_reuse(self):
        media = self.resolve()
        with patch.object(tj, "resolve_media") as resolve, patch.object(tj, "download", return_value="video"):
            self.assertIs(pipeline.resolve_preview_streams(URL, print, tongji_media=media), media)
            self.assertEqual(pipeline.acquire_source(URL, ".", print, tongji_media=media), "video")
            resolve.assert_not_called()

    def test_process_once(self):
        media = self.resolve()
        preview = Mock()
        with tempfile.TemporaryDirectory() as root, patch.object(tj, "resolve_media", return_value=media) as resolve, \
                patch.object(tj, "download", return_value="file") as download, \
                patch.object(pipeline, "_validate_tongji_video", side_effect=RuntimeError("测试截止")):
            with self.assertRaisesRegex(RuntimeError, "测试截止"):
                pipeline.process_video({"source": URL}, Mock(), Mock(), output_root=root,
                                       config={"test": True}, on_preview_ready=preview)
            resolve.assert_called_once_with(URL)
            preview.assert_called_once_with(media)
            self.assertIs(download.call_args.args[0], media)
            self.assertIn(media["title"], download.call_args.args[1])

    def test_probe_requires_mp4(self):
        self.probe.stop()
        with patch.object(tj.requests, "get") as get:
            response = get.return_value.__enter__.return_value
            response.status_code = 206
            response.headers = {"Content-Type": "video/mp4"}
            self.assertTrue(tj._probe(MP4))
            self.assertEqual(get.call_args.kwargs["headers"], {"Range": "bytes=0-1"})
            response.headers = {"Content-Type": "text/html"}
            self.assertFalse(tj._probe(MP4))

    def test_download(self):
        with tempfile.TemporaryDirectory() as root, patch.object(tj.requests, "get") as get:
            response = get.return_value.__enter__.return_value
            response.status_code = 200
            response.headers = {"Content-Type": "video/mp4", "Content-Length": "4"}
            response.iter_content.return_value = [b"test"]
            target = tj.download({"video_url": MP4}, root, Mock())
            self.assertEqual(Path(target).read_bytes(), b"test")
            response.headers["Content-Length"] = "5"
            with self.assertRaises(tj.TongjiError):
                tj.download({"video_url": MP4}, root, Mock())
            self.assertFalse(Path(target).with_suffix(".part").exists())


class LoginWindowTests(unittest.TestCase):
    def setUp(self):
        self.instance = (1234, "/devtools/browser/test")
        self.active = self.instance
        self.pages = [{"type": "page", "url": tj.SITE + "/", "id": "home"}]
        for name, value in [("_pending_login", self.instance),
                            ("_active", Mock(side_effect=lambda: self.active)),
                            ("_local", Mock()), ("_eval", Mock(return_value={"code": 200, "params": {"id": 1}})),
                            ("_cdp", Mock(side_effect=self.close)), ("PROFILE", Mock())]:
            mock = patch.object(tj, name, value)
            mock.start()
            self.addCleanup(mock.stop)
        tj._local.return_value.json.return_value = self.pages
        sleep = patch.object(tj.time, "sleep")
        self.sleep = sleep.start()
        self.addCleanup(sleep.stop)

    def close(self, port, path, method):
        self.assertEqual((port, path), self.instance)
        self.assertEqual(method, "Browser.close")
        self.active = None

    def test_ids_untouched(self):
        self.pages.append({"type": "page", "url": "https://ids.tongji.edu.cn/login", "id": "ids"})
        self.assertEqual(tj.get_login_status(), {"logged_in": False})
        tj.launch_login_browser()
        self.assertEqual([c.args for c in tj._local.call_args_list], [(1234, "list")])
        tj._eval.assert_not_called()
        tj._cdp.assert_not_called()

    def test_watcher_only_observes_ids_until_manual_close(self):
        self.pages[0]["url"] = "https://ids.tongji.edu.cn/login"
        tj._active.side_effect = [self.instance, None]
        tj._watch_login(self.instance)
        tj._local.assert_called_once_with(1234, "list")
        tj._eval.assert_not_called()
        tj._cdp.assert_not_called()
        self.assertIsNone(tj._pending_login)

    def test_watcher_closes_owned_browser(self):
        self.sleep.side_effect = [None, None]
        tj._watch_login(self.instance)
        tj._cdp.assert_called_once_with(*self.instance, "Browser.close")
        self.assertIsNone(tj._pending_login)

    def test_manual_refresh_closes_owned_browser(self):
        self.assertEqual(tj.get_login_status(), {"logged_in": True})
        tj._cdp.assert_called_once_with(*self.instance, "Browser.close")
        self.assertIsNone(tj._pending_login)

    def test_replaced_browser_is_safe(self):
        self.active = (1235, "/devtools/browser/other")
        tj._watch_login(self.instance)
        tj._cdp.assert_not_called()
        self.assertIsNone(tj._pending_login)

    def test_launch_once(self):
        self.active = None
        with patch.object(tj, "_start", return_value=self.instance) as start, patch.object(tj.threading, "Thread") as thread:
            tj.launch_login_browser()
            self.active = self.instance
            tj.launch_login_browser()
            start.assert_called_once_with(False)
            thread.assert_called_once_with(target=tj._watch_login, args=(self.instance,), daemon=True)
            thread.return_value.start.assert_called_once()


class ServerTests(unittest.TestCase):
    def test_routes(self):
        with server.create_server() as http, patch.object(server.Handler, "ensure_session"), \
                patch.object(server.Handler, "log_message"):
            thread = threading.Thread(target=http.serve_forever, daemon=True)
            thread.start()
            try:
                base = f"http://127.0.0.1:{http.server_port}/api/"
                for local in [True, False]:
                    for path, name in [("status", "get_login_status"), ("login", "launch_login_browser"),
                                       ("logout", "clear_login_session")]:
                        with self.subTest(local=local, path=path), patch.object(server, "LOCAL_DISTRIBUTION", local), \
                                patch.object(tj, name, return_value={"ok": True}) as action:
                            r = requests.request("GET" if path == "status" else "POST",
                                                 base + "tongji/" + path, json={}, timeout=3)
                            self.assertEqual(r.status_code, 200 if local else 403)
                            self.assertEqual(action.call_count, int(local))
                with patch.object(server, "LOCAL_DISTRIBUTION", False):
                    self.assertEqual(requests.post(base + "video/open", json={"url": URL}, timeout=3).status_code, 403)
                with patch.object(server, "LOCAL_DISTRIBUTION", True), patch.object(tj, "get_login_status", return_value={"logged_in": False}):
                    r = requests.post(base + "video/open", json={"url": URL}, timeout=3)
                    self.assertIn("登录", r.json()["error"])
                    r = requests.get(base + "tongji/status", headers={"X-Forwarded-For": "127.0.0.1"}, timeout=3)
                    self.assertEqual(r.status_code, 403)
            finally:
                http.shutdown()
                thread.join()

