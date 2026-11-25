import unittest

import whisper_api


class WhisperApiFormattingTests(unittest.TestCase):
    def test_srt_timestamp_and_content(self):
        content = whisper_api.format_srt(
            [{"start": 1.25, "end": 3.5, "text": "第一段"}]
        )
        self.assertEqual(
            content,
            "1\n00:00:01,250 --> 00:00:03,500\n第一段\n",
        )

    def test_vtt_timestamp_and_content(self):
        content = whisper_api.format_vtt(
            [{"start": 0, "end": 2.25, "text": "hello"}]
        )
        self.assertEqual(
            content,
            "WEBVTT\n\n00:00:00.000 --> 00:00:02.250\nhello\n",
        )

    def test_model_aliases_remove_faster_whisper_prefix(self):
        self.assertEqual(
            whisper_api.model_aliases(
                r"C:\models\faster-whisper-small"
            ),
            ["faster-whisper-small", "small"],
        )

    def test_parse_bool(self):
        self.assertTrue(whisper_api._parse_bool("true"))
        self.assertTrue(whisper_api._parse_bool("1"))
        self.assertFalse(whisper_api._parse_bool("false", True))


if __name__ == "__main__":
    unittest.main()
