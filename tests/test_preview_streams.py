import sys
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import ANY, Mock, patch

import pipeline
import requests
import server


class PreviewFormatTests(unittest.TestCase):
    @patch("requests.Session")
    def test_bilibili_builds_avc_quality_choices(self, session_class):
        session = session_class.return_value.__enter__.return_value
        view_response = Mock()
        view_response.json.return_value = {
            "code": 0,
            "data": {
                "bvid": "BV1test",
                "title": "测试视频",
                "duration": 120,
                "pages": [{"cid": 99, "page": 1}],
            },
        }
        play_response = Mock()
        play_response.json.return_value = {
            "code": 0,
            "data": {
                "dash": {
                    "video": [
                        {
                            "id": 80,
                            "height": 1080,
                            "codecid": 7,
                            "bandwidth": 3000,
                            "baseUrl": "https://cdn.test/1080-avc.mp4",
                        },
                        {
                            "id": 80,
                            "height": 1080,
                            "codecid": 12,
                            "bandwidth": 4000,
                            "baseUrl": "https://cdn.test/1080-hevc.mp4",
                        },
                        {
                            "id": 64,
                            "height": 720,
                            "codecid": 7,
                            "bandwidth": 2000,
                            "baseUrl": "https://cdn.test/720.mp4",
                        },
                        {
                            "id": 32,
                            "height": 480,
                            "codecid": 7,
                            "bandwidth": 1000,
                            "baseUrl": "https://cdn.test/480.mp4",
                        },
                    ],
                    "audio": [{
                        "id": 30280,
                        "bandwidth": 192,
                        "baseUrl": "https://cdn.test/audio.m4s",
                    }],
                }
            },
        }
        session.get.side_effect = [view_response, play_response]

        preview = pipeline._resolve_bilibili_streams(
            "https://www.bilibili.com/video/BV1test"
        )

        self.assertIsNotNone(preview)
        self.assertEqual(preview["selected_quality"], "h720")
        self.assertEqual(
            [item["label"] for item in preview["qualities"]],
            ["1080p", "720p", "480p"],
        )
        by_height = {item["height"]: item for item in preview["qualities"]}
        self.assertEqual(by_height[1080]["video_url"], "https://cdn.test/1080-avc.mp4")
        self.assertEqual(by_height[720]["audio_url"], "https://cdn.test/audio.m4s")
        self.assertEqual(preview["video_url"], "https://cdn.test/720.mp4")
        self.assertEqual(preview["source"], "https://www.bilibili.com/video/BV1test")

    def test_ytdlp_lists_combined_and_split_qualities(self):
        info = {
            "http_headers": {"Referer": "https://example.test/", "X-Secret": "drop"},
            "formats": [
                {
                    "format_id": "18",
                    "height": 480,
                    "vcodec": "avc1.42001E",
                    "acodec": "mp4a.40.2",
                    "tbr": 1000,
                    "url": "https://cdn.test/480.mp4",
                    "protocol": "https",
                },
                {
                    "format_id": "137",
                    "format_note": "1080p60",
                    "vcodec": "avc1.640028",
                    "acodec": "none",
                    "tbr": 4000,
                    "url": "https://cdn.test/1080.mp4",
                    "protocol": "https",
                },
                {
                    "format_id": "22",
                    "height": 720,
                    "vcodec": "avc1.64001F",
                    "acodec": "none",
                    "tbr": 2500,
                    "url": "https://cdn.test/720.mp4",
                    "protocol": "https",
                },
                {
                    "format_id": "140",
                    "vcodec": "none",
                    "acodec": "mp4a.40.2",
                    "abr": 128,
                    "url": "https://cdn.test/audio-128.m4a",
                    "protocol": "https",
                },
                {
                    "format_id": "139",
                    "vcodec": "none",
                    "acodec": "mp4a.40.5",
                    "abr": 64,
                    "url": "https://cdn.test/audio-64.m4a",
                    "protocol": "https",
                },
            ],
        }

        class FakeYoutubeDL:
            def __init__(self, _options):
                pass

            def __enter__(self):
                return self

            def __exit__(self, *_args):
                return False

            def extract_info(self, _source, download=False):
                self.download = download
                return info

        with patch.object(pipeline, "ffmpeg_exe", return_value="ffmpeg"), patch.dict(
            sys.modules, {"yt_dlp": SimpleNamespace(YoutubeDL=FakeYoutubeDL)}
        ):
            preview = pipeline.resolve_preview_streams(
                "https://example.test/video", lambda _message: None
            )

        self.assertEqual(preview["selected_quality"], "h720")
        by_height = {item["height"]: item for item in preview["qualities"]}
        self.assertEqual(set(by_height), {480, 720, 1080})
        self.assertEqual(by_height[1080]["audio_url"], "https://cdn.test/audio-128.m4a")
        self.assertEqual(by_height[480]["audio_url"], "")
        self.assertEqual(
            by_height[720]["headers"],
            {"Referer": "https://example.test/"},
        )

    def test_ytdlp_combined_default_keeps_audio_fields_accurate(self):
        info = {
            "http_headers": {"Referer": "https://example.test/"},
            "formats": [
                {
                    "format_id": "22",
                    "height": 720,
                    "vcodec": "avc1.64001F",
                    "acodec": "mp4a.40.2",
                    "tbr": 2500,
                    "url": "https://cdn.test/720-combined.mp4",
                    "protocol": "https",
                },
                {
                    "format_id": "136",
                    "height": 720,
                    "vcodec": "avc1.64001F",
                    "acodec": "none",
                    "tbr": 1500,
                    "url": "https://cdn.test/720-video.mp4",
                    "protocol": "https",
                },
                {
                    "format_id": "135",
                    "height": 480,
                    "vcodec": "avc1.42001E",
                    "acodec": "none",
                    "tbr": 800,
                    "url": "https://cdn.test/480-video.mp4",
                    "protocol": "https",
                },
                {
                    "format_id": "140",
                    "vcodec": "none",
                    "acodec": "mp4a.40.2",
                    "abr": 128,
                    "url": "https://cdn.test/audio.m4a",
                    "protocol": "https",
                },
            ],
        }

        class FakeYoutubeDL:
            def __init__(self, _options):
                pass

            def __enter__(self):
                return self

            def __exit__(self, *_args):
                return False

            def extract_info(self, _source, download=False):
                return info

        with patch.object(pipeline, "ffmpeg_exe", return_value="ffmpeg"), patch.dict(
            sys.modules, {"yt_dlp": SimpleNamespace(YoutubeDL=FakeYoutubeDL)}
        ):
            preview = pipeline.resolve_preview_streams(
                "https://example.test/combined-default",
                lambda _message: None,
            )

        public = server.preview_public_payload(preview)
        by_id = {item["id"]: item for item in public["qualities"]}
        self.assertEqual(preview["selected_quality"], "h720")
        self.assertEqual(public["selected_quality"], "h720")
        self.assertEqual(public["audio_stream_url"], "")
        self.assertFalse(by_id["h720"]["has_separate_audio"])
        self.assertTrue(by_id["h480"]["has_separate_audio"])
        self.assertEqual(
            by_id["h480"]["audio_stream_url"],
            "/api/video/preview-audio",
        )

    def test_single_stream_gets_one_original_quality(self):
        preview = pipeline._finalize_preview(
            {
                "video_url": "https://example.test/video.mp4",
                "audio_url": "",
                "headers": {},
            },
            "https://example.test/page",
        )
        self.assertEqual(
            preview["qualities"],
            [{
                "id": "source",
                "label": "原画",
                "height": 0,
                "video_url": "https://example.test/video.mp4",
                "audio_url": "",
                "headers": {},
                "audio_headers": {},
            }],
        )
        self.assertEqual(preview["selected_quality"], "source")


class PreviewServerTests(unittest.TestCase):
    def setUp(self):
        self.preview = {
            "source": "https://example.test/video",
            "video_url": "https://cdn.test/720.mp4",
            "audio_url": "https://cdn.test/audio.m4s",
            "headers": {"Referer": "https://example.test/"},
            "audio_headers": {"Referer": "https://example.test/"},
            "selected_quality": "h720",
            "qualities": [
                {
                    "id": "h720",
                    "label": "720p",
                    "height": 720,
                    "video_url": "https://cdn.test/720.mp4",
                    "audio_url": "https://cdn.test/audio.m4s",
                    "headers": {"Referer": "https://example.test/"},
                    "audio_headers": {"Referer": "https://example.test/"},
                },
                {
                    "id": "h480",
                    "label": "480p",
                    "height": 480,
                    "video_url": "https://cdn.test/480.mp4",
                    "audio_url": "https://cdn.test/audio.m4s",
                    "headers": {"Referer": "https://example.test/"},
                    "audio_headers": {"Referer": "https://example.test/"},
                },
            ],
        }

    def test_selects_quality_and_hides_upstream_urls(self):
        selected = server._select_preview_quality(self.preview, "h480")
        self.assertEqual(selected["video_url"], "https://cdn.test/480.mp4")
        self.assertIsNone(server._select_preview_quality(self.preview, "missing"))
        public = server.preview_public_payload(self.preview)
        self.assertNotIn("video_url", public)
        self.assertNotIn("source", public)
        self.assertEqual(
            [item["id"] for item in public["qualities"]],
            ["h720", "h480"],
        )

    def test_state_keeps_remote_preview_when_local_fallback_is_ready(self):
        principal = "preview-state-test"
        with tempfile.TemporaryDirectory() as root:
            local_file = Path(root) / "source.mp4"
            local_file.write_bytes(b"video")
            server.set_remote_preview(self.preview, principal)
            try:
                with patch.object(
                    server.STORE,
                    "get_state",
                    return_value={
                        "source": str(local_file),
                        "title": "课程",
                        "workdir": root,
                    },
                ):
                    snapshot = server.state_snapshot(principal)
            finally:
                server.set_remote_preview(None, principal)
        video = snapshot["video"]
        self.assertEqual(video["stream_url"], "/api/video/preview")
        self.assertTrue(video["remote"])
        self.assertTrue(video["local_ready"])
        self.assertEqual(video["local_stream_url"], "/api/video/stream")
        self.assertEqual(video["selected_quality"], "h720")

    def test_state_snapshot_reads_source_and_preview_atomically(self):
        principal = "preview-state-atomic"
        old_preview = {
            **self.preview,
            "source": "https://example.test/old",
            "version": "old",
        }
        new_preview = {
            **self.preview,
            "source": "https://example.test/new",
            "version": "new",
        }
        state = {
            "source": "https://example.test/old",
            "title": "旧课程",
            "workdir": "",
        }
        entered = threading.Event()
        release = threading.Event()
        writer_done = threading.Event()
        snapshot_result = {}

        def slow_get_state(_principal):
            result = dict(state)
            entered.set()
            release.wait(3)
            return result

        def write_new_state():
            with server.JOB_LOCK:
                state.update(
                    source="https://example.test/new",
                    title="新课程",
                )
                server.set_remote_preview(new_preview, principal)
            writer_done.set()

        def take_snapshot():
            snapshot_result["value"] = server.state_snapshot(principal)

        server.set_remote_preview(old_preview, principal)
        snapshot_thread = threading.Thread(target=take_snapshot)
        writer_thread = threading.Thread(target=write_new_state)
        writer_started = False
        try:
            with patch.object(server.STORE, "get_state", side_effect=slow_get_state):
                snapshot_thread.start()
                self.assertTrue(entered.wait(2))
                writer_thread.start()
                writer_started = True
                self.assertFalse(writer_done.wait(0.1))
                release.set()
                snapshot_thread.join(3)
                writer_thread.join(3)
            self.assertFalse(snapshot_thread.is_alive())
            self.assertFalse(writer_thread.is_alive())
            self.assertEqual(
                snapshot_result["value"]["video"]["version"],
                "old",
            )
            self.assertEqual(
                server.get_remote_preview(principal)["version"],
                "new",
            )
        finally:
            release.set()
            snapshot_thread.join(3)
            if writer_started:
                writer_thread.join(3)
            server.set_remote_preview(None, principal)

    def test_refresh_replaces_preview_without_changing_job_source(self):
        principal = "preview-refresh-test"
        source = "https://example.test/video"
        old_preview = {**self.preview, "version": "old"}
        new_preview = {
            **self.preview,
            "source": source,
            "video_url": "https://cdn.test/720-fresh.mp4",
            "qualities": [
                {
                    **self.preview["qualities"][0],
                    "video_url": "https://cdn.test/720-fresh.mp4",
                }
            ],
        }
        job = server.JobState()
        job.set_context(source=source)
        job.set_preview(old_preview)
        server.JOBS[principal] = job
        server.set_remote_preview(old_preview, principal)
        self.addCleanup(lambda: server.JOBS.pop(principal, None))
        self.addCleanup(lambda: server.set_remote_preview(None, principal))
        try:
            with patch.object(
                pipeline, "resolve_preview_streams", return_value=new_preview
            ) as resolver, patch.object(
                server.STORE,
                "get_state",
                return_value={"source": "/tmp/source.mp4"},
            ):
                refreshed = server.refresh_remote_preview(principal)
        finally:
            server.JOBS.pop(principal, None)
            server.set_remote_preview(None, principal)
        resolver.assert_called_once()
        self.assertEqual(resolver.call_args.args[0], source)
        self.assertEqual(refreshed["video_url"], "https://cdn.test/720-fresh.mp4")
        self.assertNotEqual(refreshed["version"], "old")
        self.assertEqual(job.preview["video_url"], "https://cdn.test/720-fresh.mp4")

    def test_start_job_preserves_same_source_preview_and_clears_new_source(self):
        principal = "preview-reprocess-test"
        source = "https://example.test/video"
        preview = {**self.preview, "source": source, "version": "keep"}
        previous = server.JobState()
        previous.set_context(source=source)
        previous.set_preview(preview)
        server.JOBS[principal] = previous
        server.set_remote_preview(preview, principal)
        revision = server.PREVIEW_REVISIONS[principal]

        try:
            with patch.object(
                server,
                "_ensure_job_worker",
            ), patch.object(server.JOB_QUEUE, "put") as enqueue:
                same_source_job = server.start_job(
                    {"source": source},
                    principal,
                    config={},
                    output_root=tempfile.gettempdir(),
                )
                self.assertTrue(previous.cancel_event.is_set())
                self.assertEqual(enqueue.call_count, 1)
                self.assertEqual(
                    server.get_remote_preview(principal)["version"],
                    "keep",
                )
                self.assertEqual(
                    same_source_job.snapshot()["preview"]["version"],
                    "keep",
                )
                self.assertEqual(
                    server.PREVIEW_REVISIONS[principal],
                    revision + 1,
                )

                new_source_job = server.start_job(
                    {"source": "https://example.test/other"},
                    principal,
                    config={},
                    output_root=tempfile.gettempdir(),
                )
                self.assertIsNone(server.get_remote_preview(principal))
                self.assertIsNone(new_source_job.snapshot()["preview"])
                self.assertTrue(same_source_job.cancel_event.is_set())
        finally:
            server.JOBS.pop(principal, None)
            server.set_remote_preview(None, principal)

    def test_preview_proxy_forwards_selected_quality_range_and_headers(self):
        preview = {
            **self.preview,
            "qualities": [
                {
                    **item,
                    "audio_headers": {"Referer": "https://audio.test/"},
                }
                for item in self.preview["qualities"]
            ],
        }
        old_preview = server.get_remote_preview()
        server.set_remote_preview(preview)

        def upstream(body):
            response = Mock()
            response.status_code = 206
            response.headers = {
                "Content-Type": "video/mp4",
                "Content-Length": str(len(body)),
                "Content-Range": f"bytes 0-{len(body) - 1}/{len(body)}",
            }
            response.iter_content.return_value = [body]
            return response

        try:
            with server.create_server() as http, patch.object(
                server.Handler, "ensure_session"
            ), patch.object(server.Handler, "log_message"), patch(
                "requests.request", side_effect=[upstream(b"v"), upstream(b"a")]
            ) as upstream_request:
                thread = threading.Thread(target=http.serve_forever, daemon=True)
                thread.start()
                try:
                    base = f"http://127.0.0.1:{http.server_port}/api/video/"
                    video = requests.get(
                        base + "preview",
                        params={"quality": "h480"},
                        headers={"Range": "bytes=0-3"},
                        timeout=3,
                    )
                    audio = requests.get(
                        base + "preview-audio",
                        params={"quality": "h480"},
                        headers={"Range": "bytes=0-3"},
                        timeout=3,
                    )
                    missing = requests.get(
                        base + "preview",
                        params={"quality": "missing"},
                        timeout=3,
                    )
                finally:
                    http.shutdown()
                    thread.join()
        finally:
            server.set_remote_preview(old_preview)

        self.assertEqual(video.status_code, 206)
        self.assertEqual(video.content, b"v")
        self.assertEqual(audio.status_code, 206)
        self.assertEqual(audio.content, b"a")
        self.assertEqual(missing.status_code, 400)
        self.assertEqual(upstream_request.call_count, 2)
        video_call, audio_call = upstream_request.call_args_list
        self.assertEqual(video_call.args[1], "https://cdn.test/480.mp4")
        self.assertEqual(video_call.kwargs["headers"]["Range"], "bytes=0-3")
        self.assertEqual(
            video_call.kwargs["headers"]["Referer"], "https://example.test/"
        )
        self.assertEqual(audio_call.args[1], "https://cdn.test/audio.m4s")
        self.assertEqual(
            audio_call.kwargs["headers"]["Referer"], "https://audio.test/"
        )

    def test_public_audio_fields_follow_selected_quality(self):
        preview = {
            **self.preview,
            "audio_url": "",
            "selected_quality": "h720",
            "qualities": [
                {
                    **self.preview["qualities"][0],
                    "audio_url": "",
                    "audio_headers": {},
                },
                self.preview["qualities"][1],
            ],
        }
        public = server.preview_public_payload(preview)
        self.assertEqual(public["audio_stream_url"], "")
        by_id = {item["id"]: item for item in public["qualities"]}
        self.assertFalse(by_id["h720"]["has_separate_audio"])
        self.assertEqual(by_id["h720"]["audio_stream_url"], "")
        self.assertTrue(by_id["h480"]["has_separate_audio"])
        self.assertEqual(
            by_id["h480"]["audio_stream_url"],
            "/api/video/preview-audio",
        )

        job = server.JobState()
        job.set_preview(preview)
        snapshot = job.snapshot()
        self.assertEqual(snapshot["preview_audio_url"], "")
        self.assertEqual(snapshot["preview"]["audio_stream_url"], "")

        split_selected = {**preview, "selected_quality": "h480"}
        public = server.preview_public_payload(split_selected)
        self.assertEqual(
            public["audio_stream_url"],
            "/api/video/preview-audio",
        )
        job.set_preview(split_selected)
        self.assertEqual(
            job.snapshot()["preview_audio_url"],
            "/api/video/preview-audio",
        )

    def test_refresh_conflict_after_source_change_preserves_new_binding(self):
        principal = "preview-refresh-source-race"
        old_source = "https://example.test/old"
        new_source = "https://example.test/new"
        old_preview = {
            **self.preview,
            "source": old_source,
            "version": "old",
        }
        new_preview = {
            **self.preview,
            "source": new_source,
            "video_url": "https://cdn.test/new.mp4",
            "version": "new",
        }
        old_job = server.JobState()
        old_job.set_context(source=old_source)
        old_job.set_preview(old_preview)
        new_job = server.JobState()
        new_job.set_context(source=new_source)
        server.JOBS[principal] = old_job
        server.set_remote_preview(old_preview, principal)

        entered = threading.Event()
        release = threading.Event()
        result = {}

        def resolve(_source, _log):
            entered.set()
            release.wait(3)
            return {
                **self.preview,
                "source": old_source,
                "video_url": "https://cdn.test/old-fresh.mp4",
            }

        def refresh():
            try:
                result["preview"] = server.refresh_remote_preview(principal)
            except Exception as exc:
                result["error"] = exc

        try:
            with patch.object(pipeline, "resolve_preview_streams", side_effect=resolve):
                thread = threading.Thread(target=refresh)
                thread.start()
                self.assertTrue(entered.wait(2))
                with server.JOB_LOCK:
                    server.JOBS[principal] = new_job
                    server.set_remote_preview(new_preview, principal)
                release.set()
                thread.join(3)
            self.assertFalse(thread.is_alive())
            self.assertIsInstance(result.get("error"), server.PreviewRefreshConflict)
            self.assertEqual(
                server.get_remote_preview(principal)["source"],
                new_source,
            )
            self.assertEqual(
                server.get_remote_preview(principal)["version"],
                "new",
            )
            self.assertIs(server.JOBS[principal], new_job)
        finally:
            release.set()
            server.JOBS.pop(principal, None)
            server.set_remote_preview(None, principal)

    def test_refresh_conflict_after_job_cancel_preserves_old_preview(self):
        principal = "preview-refresh-cancel-race"
        source = "https://example.test/cancel"
        preview = {
            **self.preview,
            "source": source,
            "version": "before-cancel",
        }
        job = server.JobState()
        job.start()
        job.set_context(source=source)
        job.set_preview(preview)
        server.JOBS[principal] = job
        server.set_remote_preview(preview, principal)

        entered = threading.Event()
        release = threading.Event()
        result = {}

        def resolve(_source, _log):
            entered.set()
            release.wait(3)
            return {
                **self.preview,
                "source": source,
                "video_url": "https://cdn.test/cancel-fresh.mp4",
            }

        def refresh():
            try:
                result["preview"] = server.refresh_remote_preview(principal)
            except Exception as exc:
                result["error"] = exc

        try:
            with patch.object(pipeline, "resolve_preview_streams", side_effect=resolve):
                thread = threading.Thread(target=refresh)
                thread.start()
                self.assertTrue(entered.wait(2))
                self.assertTrue(server.cancel_current_job("test cancel", principal))
                release.set()
                thread.join(3)
            self.assertFalse(thread.is_alive())
            self.assertIsInstance(result.get("error"), server.PreviewRefreshConflict)
            self.assertEqual(
                server.get_remote_preview(principal)["version"],
                "before-cancel",
            )
        finally:
            release.set()
            server.JOBS.pop(principal, None)
            server.set_remote_preview(None, principal)

    def test_refresh_after_source_switch_ignores_cancelled_job(self):
        principal = "preview-refresh-after-switch"
        old_source = "https://example.test/old"
        new_source = "https://example.test/new"
        old_preview = {
            **self.preview,
            "source": old_source,
            "version": "old",
        }
        new_preview = {
            **self.preview,
            "source": new_source,
            "video_url": "https://cdn.test/new.mp4",
            "version": "new",
        }
        old_job = server.JobState()
        old_job.start()
        old_job.set_context(source=old_source)
        old_job.set_preview(old_preview)
        server.JOBS[principal] = old_job
        server.set_remote_preview(old_preview, principal)

        try:
            self.assertTrue(server.cancel_current_job("source switched", principal))
            with server.JOB_LOCK:
                server.set_remote_preview(None, principal)
            with patch.object(
                server.STORE,
                "get_state",
                return_value={"source": new_source, "title": "new", "workdir": ""},
            ), patch.object(
                pipeline,
                "resolve_preview_streams",
                return_value=new_preview,
            ) as resolver:
                refreshed = server.refresh_remote_preview(principal)
            resolver.assert_called_once_with(new_source, ANY)
            self.assertEqual(refreshed["source"], new_source)
            self.assertEqual(
                server.get_remote_preview(principal)["video_url"],
                "https://cdn.test/new.mp4",
            )
            self.assertEqual(old_job.preview["version"], "old")
        finally:
            server.JOBS.pop(principal, None)
            server.set_remote_preview(None, principal)

    def test_refresh_single_flight_shares_one_resolution(self):
        principal = "preview-refresh-single-flight"
        source = "https://example.test/single-flight"
        preview = {
            **self.preview,
            "source": source,
            "version": "old",
        }
        job = server.JobState()
        job.set_context(source=source)
        job.set_preview(preview)
        server.JOBS[principal] = job
        server.set_remote_preview(preview, principal)

        entered = threading.Event()
        release = threading.Event()
        results = []
        errors = []

        def resolve(_source, _log):
            entered.set()
            release.wait(3)
            return {
                **self.preview,
                "source": source,
                "video_url": "https://cdn.test/single-flight-fresh.mp4",
            }

        def refresh():
            try:
                results.append(server.refresh_remote_preview(principal))
            except Exception as exc:
                errors.append(exc)

        try:
            with patch.object(
                pipeline,
                "resolve_preview_streams",
                side_effect=resolve,
            ) as resolver:
                first = threading.Thread(target=refresh)
                second = threading.Thread(target=refresh)
                first.start()
                self.assertTrue(entered.wait(2))
                second.start()
                second.join(0.05)
                self.assertTrue(second.is_alive())
                release.set()
                first.join(3)
                second.join(3)
            self.assertFalse(first.is_alive())
            self.assertFalse(second.is_alive())
            self.assertEqual(errors, [])
            self.assertEqual(resolver.call_count, 1)
            self.assertEqual(len(results), 2)
            self.assertEqual(
                {item["video_url"] for item in results},
                {"https://cdn.test/single-flight-fresh.mp4"},
            )
            self.assertEqual(server.PREVIEW_REFRESH_INFLIGHT, {})
        finally:
            release.set()
            server.JOBS.pop(principal, None)
            server.set_remote_preview(None, principal)

    def test_refresh_concurrency_limit_rejects_extra_resolution(self):
        first_principal = "preview-refresh-slot-first"
        second_principal = "preview-refresh-slot-second"
        first_source = "https://example.test/slot-first"
        second_source = "https://example.test/slot-second"
        first_preview = {
            **self.preview,
            "source": first_source,
            "version": "first-old",
        }
        second_preview = {
            **self.preview,
            "source": second_source,
            "version": "second-old",
        }
        first_job = server.JobState()
        first_job.set_context(source=first_source)
        first_job.set_preview(first_preview)
        second_job = server.JobState()
        second_job.set_context(source=second_source)
        second_job.set_preview(second_preview)
        server.JOBS[first_principal] = first_job
        server.JOBS[second_principal] = second_job
        server.set_remote_preview(first_preview, first_principal)
        server.set_remote_preview(second_preview, second_principal)

        entered = threading.Event()
        release = threading.Event()
        result = {}

        def resolve(_source, _log):
            entered.set()
            release.wait(3)
            return {
                **self.preview,
                "source": first_source,
                "video_url": "https://cdn.test/slot-first-fresh.mp4",
            }

        def refresh_first():
            try:
                result["preview"] = server.refresh_remote_preview(first_principal)
            except Exception as exc:
                result["error"] = exc

        try:
            with patch.object(
                server,
                "PREVIEW_REFRESH_SLOTS",
                threading.BoundedSemaphore(1),
            ), patch.object(
                pipeline,
                "resolve_preview_streams",
                side_effect=resolve,
            ) as resolver:
                thread = threading.Thread(target=refresh_first)
                thread.start()
                self.assertTrue(entered.wait(2))
                with self.assertRaises(server.PreviewRefreshBusy):
                    server.refresh_remote_preview(second_principal)
                release.set()
                thread.join(3)
            self.assertFalse(thread.is_alive())
            self.assertNotIn("error", result)
            self.assertEqual(resolver.call_count, 1)
            self.assertEqual(
                server.get_remote_preview(first_principal)["source"],
                first_source,
            )
            self.assertEqual(
                server.get_remote_preview(second_principal)["version"],
                "second-old",
            )
        finally:
            release.set()
            server.JOBS.pop(first_principal, None)
            server.JOBS.pop(second_principal, None)
            server.set_remote_preview(None, first_principal)
            server.set_remote_preview(None, second_principal)

    def test_refresh_keeps_principals_isolated(self):
        first_principal = "preview-refresh-tenant-first"
        second_principal = "preview-refresh-tenant-second"
        first_source = "https://example.test/tenant-first"
        second_source = "https://example.test/tenant-second"
        first_preview = {
            **self.preview,
            "source": first_source,
            "version": "first-old",
        }
        second_preview = {
            **self.preview,
            "source": second_source,
            "version": "second-old",
        }
        first_job = server.JobState()
        first_job.set_context(source=first_source)
        first_job.set_preview(first_preview)
        second_job = server.JobState()
        second_job.set_context(source=second_source)
        second_job.set_preview(second_preview)
        server.JOBS[first_principal] = first_job
        server.JOBS[second_principal] = second_job
        server.set_remote_preview(first_preview, first_principal)
        server.set_remote_preview(second_preview, second_principal)

        def resolve(source, _log):
            return {
                **self.preview,
                "source": source,
                "video_url": f"{source}/fresh.mp4",
            }

        try:
            with patch.object(
                pipeline,
                "resolve_preview_streams",
                side_effect=resolve,
            ) as resolver:
                refreshed = server.refresh_remote_preview(first_principal)
            self.assertEqual(resolver.call_count, 1)
            self.assertEqual(refreshed["source"], first_source)
            self.assertEqual(
                server.get_remote_preview(second_principal)["version"],
                "second-old",
            )
            self.assertEqual(second_job.preview["version"], "second-old")
        finally:
            server.JOBS.pop(first_principal, None)
            server.JOBS.pop(second_principal, None)
            server.set_remote_preview(None, first_principal)
            server.set_remote_preview(None, second_principal)

    def test_job_preview_commit_rejects_replaced_job_and_stale_revision(self):
        principal = "preview-job-commit"
        source = "https://example.test/job-commit"
        first_job = server.JobState()
        first_job.set_context(source=source)
        server.JOBS[principal] = first_job
        with server.JOB_LOCK:
            expected_revision = server.PREVIEW_REVISIONS.get(principal, 0)
            server._store_remote_preview_locked(None, principal)
        stale_preview = {
            **self.preview,
            "source": source,
            "version": "stale",
        }
        try:
            replacement = server.JobState()
            replacement.set_context(source=source)
            with server.JOB_LOCK:
                server.JOBS[principal] = replacement
            self.assertIsNone(
                server._commit_job_preview(
                    principal,
                    first_job,
                    stale_preview,
                    expected_revision,
                )
            )
            self.assertIsNone(server.get_remote_preview(principal))

            with server.JOB_LOCK:
                current_revision = server.PREVIEW_REVISIONS.get(principal, 0)
                committed = server._commit_job_preview(
                    principal,
                    replacement,
                    stale_preview,
                    current_revision,
                )
            self.assertEqual(committed["version"], "stale")
            self.assertEqual(
                server.get_remote_preview(principal)["version"],
                "stale",
            )
            self.assertEqual(replacement.preview["version"], "stale")
        finally:
            server.JOBS.pop(principal, None)
            server.set_remote_preview(None, principal)


if __name__ == "__main__":
    unittest.main()
