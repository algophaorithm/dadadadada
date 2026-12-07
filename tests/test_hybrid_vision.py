import unittest
from unittest import mock

import vision
from pipeline import build_video_segments


class HybridVisionSamplingTests(unittest.TestCase):
    def test_scene_scan_uses_low_resolution_analysis(self):
        completed = mock.Mock(returncode=0, stderr=b"pts_time:12.5")
        with mock.patch.object(vision, "ffmpeg_exe", return_value="ffmpeg"), \
             mock.patch.object(vision.subprocess, "run", return_value=completed) as run:
            times = vision._scene_times(
                "lecture.mp4",
                scan_fps=1,
                threshold=0.18,
            )

        self.assertEqual(times, [12.5])
        command = run.call_args.args[0]
        filter_value = command[command.index("-filter:v") + 1]
        self.assertIn("scale=320:-2", filter_value)

    def test_chapter_offsets_include_zero_and_apply_anchor_offset(self):
        chapters = [
            {"offset": 0},
            {"start": 120},
            {"start_seconds": 240},
        ]

        self.assertEqual(
            vision._chapter_start_times(chapters, anchor_offset=5),
            [5.0, 125.0, 245.0],
        )

    def test_scene_changes_use_settle_delay_and_chapter_anchors(self):
        config = {
            "sampling_mode": "hybrid",
            "sample_interval": 90,
            "scan_fps": 1,
            "scene_threshold": 0.18,
            "settle_seconds": 2,
            "scene_min_gap": 10,
            "chapter_anchor_offset": 5,
            "fallback_interval": 480,
            "max_frames": 24,
        }
        with mock.patch.object(
            vision,
            "_scene_times",
            return_value=[100.0, 100.5, 130.0],
        ):
            times = vision._sample_times(
                "lecture.mp4",
                1000,
                90,
                24,
                config=config,
                chapters=[{"offset": 200}],
            )

        self.assertIn(102.0, times)
        self.assertIn(132.0, times)
        self.assertIn(205.0, times)
        self.assertIn(480.0, times)
        self.assertLessEqual(len(times), 24)
        self.assertEqual(times, sorted(times))

    def test_hybrid_sampling_does_not_mix_fixed_90_second_frames(self):
        config = {
            "sampling_mode": "hybrid",
            "sample_interval": 90,
            "scan_fps": 1,
            "scene_threshold": 0.18,
            "settle_seconds": 2,
            "scene_min_gap": 10,
            "chapter_anchor_offset": 5,
            "fallback_interval": 480,
            "max_frames": 8,
        }
        with mock.patch.object(
            vision,
            "_scene_times",
            return_value=[95.0, 180.0, 360.0, 720.0],
        ):
            times = vision._sample_times(
                "lecture.mp4",
                1000,
                90,
                8,
                config=config,
                chapters=[{"offset": 0}, {"offset": 500}],
            )

        self.assertIn(5.0, times)
        self.assertIn(505.0, times)
        self.assertIn(97.0, times)
        self.assertIn(362.0, times)
        self.assertIn(722.0, times)
        self.assertNotIn(90.0, times)
        self.assertNotIn(180.0, times)
        self.assertNotIn(270.0, times)
        self.assertLessEqual(len(times), 8)

    def test_legacy_scene_scan_fps_config_is_still_supported(self):
        config = {
            "sampling_mode": "hybrid",
            "scene_scan_fps": 2,
        }
        with mock.patch.object(
            vision,
            "_scene_times",
            return_value=[],
        ) as scene_times:
            vision._sample_times(
                "lecture.mp4",
                300,
                90,
                24,
                config=config,
            )

        self.assertEqual(scene_times.call_args.kwargs["scan_fps"], 2.0)

    def test_playback_segments_use_actual_frame_spacing(self):
        frames = [
            {"time": 10.0, "description": "普通课件"},
            {"time": 20.0, "description": "【播放视频】片段 A"},
            {"time": 30.0, "description": "【播放视频】片段 B"},
            {"time": 200.0, "description": "普通课件"},
        ]

        segments = build_video_segments(frames, sample_interval=90)

        self.assertEqual(len(segments), 1)
        self.assertLess(segments[0]["end"], 40.0)

    def test_scene_scan_failure_falls_back_to_fixed_sampling(self):
        config = {
            "sampling_mode": "hybrid",
            "sample_interval": 90,
            "max_frames": 24,
        }
        with mock.patch.object(
            vision,
            "_scene_times",
            side_effect=RuntimeError("ffmpeg failed"),
        ):
            times = vision._sample_times(
                "lecture.mp4",
                300,
                90,
                24,
                config=config,
            )

        self.assertEqual(times, [90.0, 150.0, 180.0, 270.0])

    def test_fixed_mode_does_not_run_scene_detection(self):
        config = {"sampling_mode": "fixed", "max_frames": 3}
        with mock.patch.object(vision, "_scene_times") as scene_times:
            times = vision._sample_times(
                "lecture.mp4",
                600,
                90,
                3,
                config=config,
            )

        scene_times.assert_not_called()
        self.assertLessEqual(len(times), 3)


if __name__ == "__main__":
    unittest.main()
