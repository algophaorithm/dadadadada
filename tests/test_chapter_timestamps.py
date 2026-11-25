import unittest

import pipeline


class ChapterTimestampTests(unittest.TestCase):
    def test_timestamp_format_rounds_instead_of_truncating_seconds(self):
        self.assertEqual(pipeline.fmt_ts(240.98), "04:01")
        self.assertEqual(pipeline.fmt_ts(124.3), "02:04")
        self.assertEqual(pipeline.fmt_ts(119.99), "02:00")

    def test_chapter_boundaries_snap_to_transcript_and_keep_real_seconds(self):
        transcript = [
            {"offset": 0.0, "end": 45.0, "text": "开场"},
            {"offset": 124.3, "end": 163.66, "text": "新主题开始"},
            {"offset": 240.98, "end": 280.33, "text": "第二个主题开始"},
            {"offset": 328.84, "end": 328.84, "text": "总结"},
        ]
        raw = {
            "course_title": "测试课程",
            "chapters": [
                {"start_seconds": 0, "title": "开场"},
                {"start_seconds": 120, "title": "第一个主题"},
                {"start_seconds": 240, "title": "第二个主题"},
            ],
        }

        outline = pipeline._normalize_outline(
            raw,
            title="测试课程",
            duration=328.84,
            transcript=transcript,
        )
        chapters = outline["chapters"]

        self.assertEqual([chapter["offset"] for chapter in chapters], [0.0, 124.3, 240.98])
        self.assertEqual(
            [chapter["timestamp"] for chapter in chapters],
            ["00:00", "02:04", "04:01"],
        )


if __name__ == "__main__":
    unittest.main()
