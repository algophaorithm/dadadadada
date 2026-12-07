# -*- coding: utf-8 -*-
"""Video frame sampling and multimodal model description."""
from __future__ import annotations

import base64
import json
import math
import os
import re
import subprocess
from typing import Callable

from pipeline import _decode, chat_completion_url, ffmpeg_exe


def _scene_times(
    video_path: str,
    scan_fps: float = 1.0,
    threshold: float = 0.18,
) -> list[float]:
    command = [
        ffmpeg_exe(),
        "-hide_banner",
        "-i",
        video_path,
        "-filter:v",
        f"fps={max(0.1, float(scan_fps))},"
        "scale=320:-2,"
        f"select=gt(scene\\,{max(0.01, float(threshold))}),showinfo",
        "-an",
        "-f",
        "null",
        "-",
    ]
    result = subprocess.run(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if result.returncode != 0:
        raise RuntimeError("FFmpeg 画面变化检测失败")
    text = _decode(result.stderr)
    times = []
    for match in re.finditer(r"pts_time:(\d+(?:\.\d+)?)", text):
        value = float(match.group(1))
        if value >= 1.0:
            times.append(value)
    return times


def _fixed_sample_times(
    duration: float,
    interval: int,
    max_frames: int,
) -> list[float]:
    times = []
    if duration > 0:
        times.extend(
            float(value)
            for value in range(max(1, interval), int(duration), max(1, interval))
        )
    if duration > 0:
        times.append(min(duration - 1, max(1.0, duration * 0.5)))
    times = sorted({round(value, 2) for value in times if value >= 1.0})
    if not times:
        times = [1.0]
    if len(times) > max_frames:
        step = len(times) / float(max_frames)
        times = [times[min(len(times) - 1, int(index * step))] for index in range(max_frames)]
    return times


def _chapter_start_times(
    chapters: list[dict] | None,
    anchor_offset: float = 5.0,
) -> list[float]:
    starts = []
    offset = max(0.0, float(anchor_offset))
    for chapter in chapters or []:
        if not isinstance(chapter, dict):
            continue
        raw_value = next(
            (
                chapter.get(key)
                for key in ("offset", "start", "start_seconds", "start_time", "time")
                if chapter.get(key) not in (None, "")
            ),
            None,
        )
        try:
            value = float(raw_value)
        except (TypeError, ValueError):
            continue
        if math.isfinite(value):
            starts.append(max(0.0, value) + offset)
    return sorted({round(value, 2) for value in starts})


def _evenly_select(values: list[float], limit: int) -> list[float]:
    if limit <= 0 or not values:
        return []
    if len(values) <= limit:
        return list(values)
    step = len(values) / float(limit)
    return [
        values[min(len(values) - 1, int((index + 0.5) * step))]
        for index in range(limit)
    ]


def _hybrid_sample_times(
    duration: float,
    max_frames: int,
    scene_times: list[float],
    chapters: list[dict] | None,
    settle_seconds: float,
    fallback_interval: float,
    scene_min_gap: float,
    chapter_anchor_offset: float,
) -> list[float]:
    if duration <= 0:
        return [1.0]

    limit = max(1, int(max_frames))
    settle = max(0.0, float(settle_seconds))
    fallback = max(30.0, float(fallback_interval))
    min_gap = max(0.0, float(scene_min_gap))
    end = max(1.0, float(duration) - 0.5)

    def clamp(value: float) -> float:
        return round(min(end, max(1.0, value)), 2)

    def far_enough(value: float, selected: list[float]) -> bool:
        return not min_gap or all(abs(value - item) >= min_gap for item in selected)

    anchors = [
        clamp(value)
        for value in _chapter_start_times(
            chapters,
            anchor_offset=chapter_anchor_offset,
        )
        if value <= end
    ]
    anchors = sorted(set(anchors))
    selected = _evenly_select(anchors, limit)

    remaining = limit - len(selected)
    if remaining <= 0:
        return sorted(selected)

    scene_candidates = sorted(
        {
            clamp(float(value) + settle)
            for value in scene_times
            if math.isfinite(float(value))
        }
    )
    scene_candidates = [
        value
        for value in scene_candidates
        if far_enough(value, selected)
    ]
    scene_quota = min(
        remaining,
        max(1, int(math.ceil(remaining * 0.65))) if scene_candidates else 0,
    )
    selected.extend(_evenly_select(scene_candidates, scene_quota))
    selected = sorted(set(selected))

    remaining = limit - len(selected)
    fallback_candidates = [
        clamp(float(value))
        for value in range(int(fallback), int(duration), int(fallback))
    ]
    if not selected:
        fallback_candidates.insert(0, 1.0)
    for value in fallback_candidates:
        if len(selected) >= limit:
            break
        if far_enough(value, selected):
            selected.append(value)

    return sorted(set(selected))


def _sample_times(
    video_path: str,
    duration: float,
    interval: int,
    max_frames: int,
    config: dict | None = None,
    chapters: list[dict] | None = None,
    log: Callable[[str], None] | None = None,
) -> list[float]:
    settings = config or {}
    sampling_mode = str(settings.get("sampling_mode") or "hybrid").lower()
    if sampling_mode == "fixed":
        return _fixed_sample_times(duration, interval, max_frames)

    scan_fps = float(settings.get("scan_fps", settings.get("scene_scan_fps", 1)))
    threshold = float(settings.get("scene_threshold", 0.18))
    settle_seconds = float(settings.get("settle_seconds", 2))
    scene_min_gap = float(settings.get("scene_min_gap", 10))
    fallback_interval = float(settings.get("fallback_interval", 480))
    chapter_anchor_offset = float(settings.get("chapter_anchor_offset", 5))
    try:
        scenes = _scene_times(video_path, scan_fps=scan_fps, threshold=threshold)
    except Exception as exc:
        if log:
            log(f"画面变化检测不可用，改用固定间隔采样：{exc}")
        return _fixed_sample_times(duration, interval, max_frames)

    if log:
        log(
            "画面采样：检测到 %d 个变化点，按场景变化、章节起点和兜底间隔选帧"
            % len(scenes)
        )
    return _hybrid_sample_times(
        duration,
        max_frames,
        scenes,
        chapters,
        settle_seconds,
        fallback_interval,
        scene_min_gap,
        chapter_anchor_offset,
    )


def _extract_frame(video_path: str, output_path: str, timestamp: float) -> bool:
    os.makedirs(os.path.dirname(output_path), exist_ok=True)
    command = [
        ffmpeg_exe(),
        "-y",
        "-ss",
        str(max(0, timestamp)),
        "-i",
        video_path,
        "-frames:v",
        "1",
        "-vf",
        "scale=960:-2",
        "-q:v",
        "3",
        output_path,
    ]
    result = subprocess.run(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    return result.returncode == 0 and os.path.exists(output_path)


def _describe_frame(config: dict, frame_path: str, timestamp: str) -> str:
    import requests

    with open(frame_path, "rb") as handle:
        image_data = base64.b64encode(handle.read()).decode("ascii")
    headers = {"Content-Type": "application/json"}
    api_key = str(config.get("api_key") or "").strip()
    if api_key:
        headers["Authorization"] = "Bearer " + api_key
    response = requests.post(
        chat_completion_url(config.get("base_url", "")),
        headers=headers,
        json={
            "model": config.get("model", "gpt-4o-mini"),
            "temperature": 0.1,
            "max_tokens": 280,
            "messages": [
                {
                    "role": "user",
                    "content": [
                        {
                            "type": "text",
                            "text": (
                                f"这是课程视频在 {timestamp} 的画面。请先判断画面类型："
                                "如果画面明显是老师正在播放的影视片段、动画或课件内嵌视频"
                                "（而不是老师自己的教学幻灯片、板书、代码或实物演示），"
                                "请以【播放视频】开头，否则直接描述。\n"
                                "然后用一到三句中文描述画面中的幻灯片、板书、代码、公式、"
                                "图表或视频内容要点，并指出它对课程笔记最有价值的信息。"
                                "只描述实际可见内容，不要猜测。"
                            ),
                        },
                        {
                            "type": "image_url",
                            "image_url": {
                                "url": "data:image/jpeg;base64," + image_data
                            },
                        },
                    ],
                }
            ],
        },
        timeout=180,
    )
    response.raise_for_status()
    data = response.json()
    return str(data["choices"][0]["message"]["content"]).strip()


PROBE_IMAGE = (
    "iVBORw0KGgoAAAANSUhEUgAAACAAAAAgCAIAAAD8GO2jAAAAJklEQVR4nO3NMQ0AAAwDoPo33arYsQQM"
    "kB6LQCAQCAQCgUAg+BIMi1X0pjxKe0gAAAAASUVORK5CYII="
)


def probe_vision(config: dict) -> str:
    """Check whether the configured model accepts an image input."""
    import requests

    headers = {"Content-Type": "application/json"}
    api_key = str(config.get("api_key") or "").strip()
    if api_key:
        headers["Authorization"] = "Bearer " + api_key
    response = requests.post(
        chat_completion_url(config.get("base_url", "")),
        headers=headers,
        json={
            "model": config.get("model", ""),
            "temperature": 0,
            "max_tokens": 30,
            "messages": [
                {
                    "role": "user",
                    "content": [
                        {
                            "type": "text",
                            "text": "这张图片是什么颜色？只回答颜色。",
                        },
                        {
                            "type": "image_url",
                            "image_url": {
                                "url": "data:image/png;base64," + PROBE_IMAGE
                            },
                        },
                    ],
                }
            ],
        },
        timeout=30,
    )
    response.raise_for_status()
    data = response.json()
    return str(data["choices"][0]["message"]["content"]).strip()


def analyze_video_frames(
    video_path: str,
    workdir: str,
    config: dict,
    duration: float,
    progress: Callable[[float, str], None],
    log: Callable[[str], None],
    chapters: list[dict] | None = None,
) -> list[dict]:
    base_url = str(config.get("base_url") or "").rstrip("/")
    if not base_url:
        raise RuntimeError("未配置模型 API 地址")

    times = _sample_times(
        video_path,
        duration,
        int(config.get("sample_interval", 90)),
        int(config.get("max_frames", 24)),
        config=config,
        chapters=chapters,
        log=log,
    )
    frames_dir = os.path.join(workdir, "frames")
    os.makedirs(frames_dir, exist_ok=True)
    results = []
    for index, timestamp in enumerate(times):
        progress(index / max(1, len(times)), f"分析画面 {index + 1}/{len(times)}")
        filename = f"frame_{index + 1:04d}.jpg"
        frame_path = os.path.join(frames_dir, filename)
        if not _extract_frame(video_path, frame_path, timestamp):
            log(f"跳过无法截取的画面：{timestamp:.1f}s")
            continue
        try:
            description = _describe_frame(config, frame_path, _format_time(timestamp))
        except Exception as exc:
            log(f"画面 {index + 1} 识别失败：{exc}")
            log("后续画面分析已跳过，将继续使用音频转写生成笔记")
            break
        results.append(
            {
                "time": timestamp,
                "timestamp": _format_time(timestamp),
                "file": filename,
                "description": description,
            }
        )
    with open(os.path.join(workdir, "frames.json"), "w", encoding="utf-8") as handle:
        json.dump(results, handle, ensure_ascii=False, indent=2)
    progress(1.0, "画面分析完成")
    return results


def _format_time(seconds: float) -> str:
    total = max(0, int(seconds))
    minutes, sec = divmod(total, 60)
    hours, minutes = divmod(minutes, 60)
    if hours:
        return f"{hours:02d}:{minutes:02d}:{sec:02d}"
    return f"{minutes:02d}:{sec:02d}"
