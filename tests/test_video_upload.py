import io
import os
import tempfile
import unittest

import server


class VideoUploadTests(unittest.TestCase):
    def test_streams_video_to_unique_sanitized_path(self):
        with tempfile.TemporaryDirectory() as upload_dir:
            path, title = server.save_uploaded_video(
                "../../课程 01.mp4",
                io.BytesIO(b"video-data"),
                10,
                upload_dir=upload_dir,
            )

            self.assertEqual(os.path.dirname(path), upload_dir)
            self.assertTrue(os.path.basename(path).endswith(".mp4"))
            self.assertEqual(title, "课程 01")
            with open(path, "rb") as handle:
                self.assertEqual(handle.read(), b"video-data")

    def test_rejects_non_video_file(self):
        with tempfile.TemporaryDirectory() as upload_dir:
            with self.assertRaisesRegex(ValueError, "视频格式"):
                server.save_uploaded_video(
                    "notes.txt",
                    io.BytesIO(b"text"),
                    4,
                    upload_dir=upload_dir,
                )

    def test_removes_partial_file_when_upload_is_truncated(self):
        with tempfile.TemporaryDirectory() as upload_dir:
            with self.assertRaisesRegex(ValueError, "上传中断"):
                server.save_uploaded_video(
                    "lecture.mp4",
                    io.BytesIO(b"short"),
                    20,
                    upload_dir=upload_dir,
                )
            self.assertEqual(os.listdir(upload_dir), [])


if __name__ == "__main__":
    unittest.main()
