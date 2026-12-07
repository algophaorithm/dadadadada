import json
import os
import tempfile
import unittest
from unittest import mock

import pipeline
from pipeline import unified_vision_config


class VisionConfigTests(unittest.TestCase):
    def test_load_config_accepts_utf8_bom(self):
        with tempfile.TemporaryDirectory() as tempdir:
            config_path = os.path.join(tempdir, "config.json")
            with open(config_path, "w", encoding="utf-8-sig") as handle:
                json.dump({"chunk_minutes": 12}, handle)
            with mock.patch.object(pipeline, "CONFIG_PATH", config_path):
                config = pipeline.load_config()

        self.assertEqual(config["chunk_minutes"], 12)

    def test_legacy_scene_scan_fps_is_migrated(self):
        with tempfile.TemporaryDirectory() as tempdir:
            config_path = os.path.join(tempdir, "config.json")
            with open(config_path, "w", encoding="utf-8") as handle:
                json.dump(
                    {
                        "vision": {
                            "sampling_mode": "hybrid",
                            "scene_scan_fps": 2,
                        }
                    },
                    handle,
                )
            with mock.patch.object(pipeline, "CONFIG_PATH", config_path):
                config = pipeline.load_config()

        self.assertEqual(config["vision"]["scan_fps"], 2)

    def test_update_config_accepts_anchor_offset_and_legacy_scan_fps(self):
        with tempfile.TemporaryDirectory() as tempdir:
            config_path = os.path.join(tempdir, "config.json")
            with mock.patch.object(pipeline, "CONFIG_PATH", config_path):
                config = pipeline.update_config(
                    {
                        "vision": {
                            "scene_scan_fps": 1.5,
                            "chapter_anchor_offset": 7,
                        }
                    }
                )

        self.assertEqual(config["vision"]["scan_fps"], 1.5)
        self.assertEqual(config["vision"]["chapter_anchor_offset"], 7)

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
