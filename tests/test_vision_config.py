import unittest

from pipeline import unified_vision_config


class VisionConfigTests(unittest.TestCase):
    def test_vision_always_uses_unified_llm_credentials(self):
        config = {
            "llm": {
                "base_url": "https://unified.example/v1",
                "model": "unified-model",
                "api_key": "unified-key",
            },
            "vision": {
                "enabled": True,
                "base_url": "https://vision.example/v1",
                "model": "vision-only-model",
                "api_key": "wrong-key",
            },
        }

        vision = unified_vision_config(config)

        self.assertEqual(vision["base_url"], "https://unified.example/v1")
        self.assertEqual(vision["model"], "unified-model")
        self.assertEqual(vision["api_key"], "unified-key")
        self.assertTrue(vision["enabled"])

    def test_vision_keeps_non_model_settings(self):
        config = {
            "llm": {
                "base_url": "https://unified.example/v1",
                "model": "unified-model",
                "api_key": "",
            },
            "vision": {
                "enabled": True,
                "sample_interval": 30,
                "max_frames": 48,
                "video_playback": "focus",
            },
        }

        vision = unified_vision_config(config)

        self.assertEqual(vision["sample_interval"], 30)
        self.assertEqual(vision["max_frames"], 48)
        self.assertEqual(vision["video_playback"], "focus")


if __name__ == "__main__":
    unittest.main()
