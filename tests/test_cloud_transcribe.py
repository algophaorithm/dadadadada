import os
import tempfile
import unittest
from unittest import mock

import pipeline


class FakeResponse:
    def __init__(self, status_code, payload=None, headers=None):
        self.status_code = status_code
        self._payload = payload or {}
        self.headers = headers or {}

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(f"HTTP {self.status_code}")

    def json(self):
        return self._payload


class CloudTranscribeTests(unittest.TestCase):
    def test_preserves_whisper_verbose_segment_timestamps(self):
        with tempfile.NamedTemporaryFile(suffix=".mp3", delete=False) as handle:
            handle.write(b"fake audio")
            chunk_path = handle.name
        try:
            config = {
                "base_url": "http://127.0.0.1:9000/v1",
                "api_key": "local",
                "model": "small",
                "max_retries": 0,
                "request_interval_seconds": 0,
            }
            response = FakeResponse(
                200,
                {
                    "text": "第一段第二段",
                    "segments": [
                        {"start": 4.3, "end": 31.2, "text": "第一段"},
                        {"start": 58.7, "end": 91.4, "text": "第二段"},
                    ],
                },
            )
            with mock.patch("requests.post", return_value=response) as post:
                segments = pipeline.transcribe_cloud(
                    [chunk_path],
                    config,
                    120,
                    lambda _message: None,
                )

            self.assertEqual(
                [(segment["start"], segment["end"]) for segment in segments],
                [(4.3, 31.2), (58.7, 91.4)],
            )
            self.assertEqual(post.call_args.kwargs["data"]["response_format"], "verbose_json")
        finally:
            os.remove(chunk_path)

    def test_retries_429_and_returns_next_success(self):
        with tempfile.NamedTemporaryFile(suffix=".mp3", delete=False) as handle:
            handle.write(b"fake audio")
            chunk_path = handle.name
        try:
            config = {
                "base_url": "https://example.test/nonstandard/asr/whisper",
                "api_key": "test-key",
                "model": "Whisper",
                "max_retries": 2,
                "request_interval_seconds": 0,
            }
            responses = [
                FakeResponse(429, headers={"Retry-After": "2"}),
                FakeResponse(200, {"text": "转写结果"}),
            ]
            with mock.patch("requests.post", side_effect=responses) as post:
                with mock.patch("pipeline.time.sleep") as sleep:
                    segments = pipeline.transcribe_cloud(
                        [chunk_path],
                        config,
                        120,
                        lambda _message: None,
                    )

            self.assertEqual(segments[0]["text"], "转写结果")
            self.assertEqual(post.call_count, 2)
            sleep.assert_called()
        finally:
            os.remove(chunk_path)

    def test_does_not_retry_when_quota_is_exhausted(self):
        with tempfile.NamedTemporaryFile(suffix=".mp3", delete=False) as handle:
            handle.write(b"fake audio")
            chunk_path = handle.name
        try:
            config = {
                "base_url": "https://example.test/nonstandard/asr/whisper",
                "api_key": "test-key",
                "model": "Whisper",
                "max_retries": 6,
                "request_interval_seconds": 0,
            }
            response = FakeResponse(
                429,
                {
                    "error": {
                        "code": 429,
                        "message": (
                            "语音额度已用尽（时长上限、5 小时窗口或积分池），"
                            "且钱包积分为 0；请等待额度刷新"
                        ),
                    }
                },
            )
            with mock.patch("requests.post", return_value=response) as post:
                with mock.patch("pipeline.time.sleep") as sleep:
                    with self.assertRaisesRegex(RuntimeError, "语音额度已用尽"):
                        pipeline.transcribe_cloud(
                            [chunk_path],
                            config,
                            120,
                            lambda _message: None,
                        )

            self.assertEqual(post.call_count, 1)
            sleep.assert_not_called()
        finally:
            os.remove(chunk_path)


if __name__ == "__main__":
    unittest.main()
