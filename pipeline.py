# -*- coding: utf-8 -*-
"""Core lecture-to-notes pipeline for 济济一讲."""
from __future__ import annotations

import tongji
import base64
import glob
import json
import math
import os
import re
import shutil
import statistics
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
from typing import Callable, Iterable
from urllib.parse import parse_qs, urlparse

ROOT = os.path.dirname(os.path.abspath(__file__))
OUTPUT_DIR = os.path.join(ROOT, "output")
CONFIG_PATH = os.path.join(ROOT, "config.json")
LOCAL_PYTHON = os.path.join(ROOT, "tools", "python311", "python.exe")
if not os.path.exists(LOCAL_PYTHON):
    LOCAL_PYTHON = sys.executable
TRANSCRIBE_SCRIPT = os.path.join(ROOT, "transcribe_local.py")
ASR_LOCK = threading.Lock()


class JobCancelled(RuntimeError):
    """Raised when a replacement upload cancels the current job."""


def _raise_if_cancelled(cancel_event: threading.Event | None) -> None:
    if cancel_event is not None and cancel_event.is_set():
        raise JobCancelled("任务已取消")


def _wait_or_cancel(
    seconds: float,
    cancel_event: threading.Event | None,
) -> None:
    if cancel_event is not None:
        if cancel_event.wait(max(0.0, seconds)):
            raise JobCancelled("任务已取消")
    elif seconds > 0:
        time.sleep(seconds)

DEFAULT_CONFIG = {
    "asr": {
        "engine": "local",
        "cloud": {
            "base_url": "https://api.siliconflow.cn/v1",
            "api_key": "",
            "model": "FunAudioLLM/SenseVoiceSmall",
            "request_interval_seconds": 3,
            "max_retries": 6,
        },
        "local": {
            "model": (
                os.path.join(ROOT, "tools", "models", "faster-whisper-small")
                if os.path.isdir(os.path.join(ROOT, "tools", "models", "faster-whisper-small"))
                else "small"
            ),
            "language": "zh",
            "device": "auto",
            "beam_size": 3,
        },
    },
    "llm": {
        "provider": "DeepSeek",
        "base_url": "https://api.deepseek.com/v1",
        "api_key": "",
        "model": "deepseek-chat",
    },
    "vision": {
        "enabled": True,
        "sampling_mode": "hybrid",
        "sample_interval": 90,
        "scan_fps": 1,
        "scene_threshold": 0.18,
        "settle_seconds": 2,
        "scene_min_gap": 10,
        "chapter_anchor_offset": 5,
        "fallback_interval": 480,
        "max_frames": 24,
    },
    "chunk_minutes": 10,
    "live_chunk_seconds": 120,
    "handout": {
        "self_test": False,
    },
}

OUTLINE_SYSTEM_PROMPT = (
    "你是课程内容架构师。你的任务不是逐句摘要，而是先判断这节课究竟在讲什么，"
    "识别知识主线、内容边界和自然章节。课堂转写决定视频中实际讲授的顺序，"
    "用户上传的学习资料只能用于校准概念、术语和知识结构；不得编造课堂中没有的内容。"
)

OUTLINE_SINGLE_PROMPT = (
    "请先完整理解下面这节课，再输出严格 JSON，不要输出 Markdown 代码块或额外解释。\n"
    "JSON 结构必须为：\n"
    "{\n"
    '  "course_title": "准确的课程标题",\n'
    '  "course_topic": "一句话说明这节课在研究什么",\n'
    '  "overview": "80-160 字课程导读，先讲整体知识主线",\n'
    '  "learning_goals": ["3-6 条可检验的学习目标"],\n'
    '  "chapters": [\n'
    '    {"start_seconds": 0, "title": "内容主题，不要写第几部分", '
    '"summary": "本章核心内容，80 字以内", "key_points": ["1-4 个关键点"]}\n'
    "  ]\n"
    "}\n"
    "章节规则：\n"
    "1. 先归纳主题，再按知识结构划分章节；不要按转写切片、固定分钟数或说话停顿机械切分；\n"
    "2. 只保留真正有教学意义的主题转换。目标章节数见输入，不要超过上限；\n"
    "3. 相邻内容若只是同一知识点的定义、图像、例题和补充说明，应合并为一章；\n"
    "4. 忽略寒暄、口头禅、重复提醒和无信息过渡；\n"
    "5. start_seconds 必须直接取自转写中某条内容的 [mm:ss] 并换算为秒，"
    "不要把边界改成整分钟；第一段通常为 0，章节按时间递增；\n"
    "6. 标题要具体，例如“指数函数与自然指数 e”，不要用“课程内容”“第一部分”等空泛标题；\n"
    "7. 若提供了学习资料，可参考其中的术语、章节结构和重点，但时间戳必须来自课堂转写。\n\n"
)

OUTLINE_MAP_PROMPT = (
    "这是长课程的一部分。请只提取本段中可以作为章节边界的候选主题，输出严格 JSON："
    '{"topics":[{"start_seconds":0,"title":"具体主题","summary":"本主题在讲什么",'
    '"key_points":["关键点"]}]}。start_seconds 必须取自本段转写中某条内容的 [mm:ss]，'
    "不要改成整分钟。不要按转写切片机械拆分，只保留有教学意义的主题。\n\n"
)

OUTLINE_REDUCE_PROMPT = (
    "下面是同一节课各部分的主题候选。请从全局角度合并重复主题，判断课程主线，"
    "重新划分自然章节，并输出与单段大纲相同的严格 JSON 结构。"
    "保留候选中的具体秒数，不要简单拼接候选列表，不要按固定时间切片。\n\n"
)

NOTES_SYSTEM_PROMPT = (
    "你是一位严谨的大学课程编辑。先依据全局大纲理解课程，再把课堂口语转写成"
    "可直接复习的结构化讲义。讲义应重组知识，而不是逐句复述转写。"
    "讲义的主体必须是可直接复习的核心知识；背景介绍、常识铺垫和话题引入"
    "只做最简交代，不得展开。用户上传的学习资料可用于补充定义、公式、术语和"
    "知识结构，但不得用资料内容替换课堂实际讲授，也不得编造视频时间戳。"
)

CHAPTER_NOTES_PROMPT = (
    "请依据全局课程主线，只整理下面这一章。要求：\n"
    "1. 合并口语、重复和识别噪声，按概念逻辑重写，不逐句复述；\n"
    "2. 只使用三级标题组织本章内部结构，不要输出一级或二级标题；\n"
    "3. 正文不要添加时间戳，章节时间戳由系统统一添加；\n"
    "4. 保留定义、公式、图像特征、例题、结论和易错点，必要时使用表格；\n"
    "5. 权重控制：本章内容以核心知识（定义、原理、方法、例题、结论）为主体；"
    "背景知识、常识铺垫和话题引入合计不超过本章篇幅的一成，一句话带过即可；\n"
    "6. 本章篇幅要足够复习，但避免重复其他章节和空泛套话；\n"
    "7. 公式使用 Unicode 字符，不输出 LaTeX；只输出本章 Markdown 正文；\n"
    "8. 若提供了学习资料，只选取与本章直接相关的定义、公式和术语来补充课堂内容。\n\n"
)

SELF_TEST_PROMPT = (
    "请依据课程大纲和关键知识点，出 3-5 道用于课后自测的简答题。"
    "题目要覆盖不同章节、能检验理解，不要出简单复述题，不要给答案。"
    "只输出 Markdown 有序列表。\n\n"
)


def merge_dict(base: dict, override: dict) -> dict:
    result = dict(base)
    for key, value in (override or {}).items():
        if isinstance(value, dict) and isinstance(result.get(key), dict):
            result[key] = merge_dict(result[key], value)
        else:
            result[key] = value
    return result


def load_config() -> dict:
    config = {}
    if os.path.exists(CONFIG_PATH):
        with open(CONFIG_PATH, "r", encoding="utf-8-sig") as handle:
            config = json.load(handle)
    merged = merge_dict(DEFAULT_CONFIG, config)
    raw_vision = config.get("vision") if isinstance(config, dict) else None
    if isinstance(raw_vision, dict) and "scene_scan_fps" in raw_vision:
        if "scan_fps" not in raw_vision:
            merged["vision"]["scan_fps"] = raw_vision["scene_scan_fps"]
    if not os.path.exists(CONFIG_PATH):
        save_config(merged)
    return merged


def save_config(config: dict) -> dict:
    merged = merge_dict(DEFAULT_CONFIG, config)
    os.makedirs(os.path.dirname(CONFIG_PATH), exist_ok=True)
    with open(CONFIG_PATH, "w", encoding="utf-8") as handle:
        json.dump(merged, handle, ensure_ascii=False, indent=2)
    return merged


def public_config() -> dict:
    config = load_config()
    llm = dict(config["llm"])
    asr_cloud = dict(config["asr"]["cloud"])
    vision = dict(config["vision"])
    vision.pop("base_url", None)
    vision.pop("model", None)
    vision.pop("api_key", None)
    vision["uses_unified_model"] = True
    llm_key_set = bool(llm.pop("api_key", "").strip())
    asr_key_set = bool(asr_cloud.pop("api_key", "").strip())
    return {
        "llm": llm,
        "llm_key_set": llm_key_set,
        "asr": {
            "engine": config["asr"].get("engine", "local"),
            "local": config["asr"]["local"],
            "cloud": asr_cloud,
            "cloud_key_set": asr_key_set,
        },
        "vision": vision,
    }


def update_config(payload: dict) -> dict:
    config = load_config()
    llm = payload.get("llm") or {}
    for key in ("provider", "base_url", "model"):
        if key in llm:
            config["llm"][key] = str(llm[key]).strip()
    if llm.get("api_key"):
        config["llm"]["api_key"] = str(llm["api_key"]).strip()

    asr = payload.get("asr") or {}
    if asr.get("engine") in {"local", "cloud"}:
        config["asr"]["engine"] = asr["engine"]
    cloud = asr.get("cloud") or {}
    for key in ("base_url", "model"):
        if key in cloud:
            config["asr"]["cloud"][key] = str(cloud[key]).strip()
    if cloud.get("api_key"):
        config["asr"]["cloud"]["api_key"] = str(cloud["api_key"]).strip()

    vision = payload.get("vision") or {}
    if "enabled" in vision:
        config["vision"]["enabled"] = bool(vision["enabled"])
    for key in ("sample_interval", "max_frames"):
        if key in vision:
            config["vision"][key] = int(vision[key])
    for key in (
        "scan_fps",
        "scene_scan_fps",
        "scene_threshold",
        "settle_seconds",
        "scene_min_gap",
        "chapter_anchor_offset",
        "fallback_interval",
    ):
        if key in vision:
            config["vision"][key] = float(vision[key])
    if "scene_scan_fps" in vision and "scan_fps" not in vision:
        config["vision"]["scan_fps"] = float(vision["scene_scan_fps"])
    if vision.get("sampling_mode") in {"hybrid", "fixed"}:
        config["vision"]["sampling_mode"] = vision["sampling_mode"]

    return save_config(config)


def ffmpeg_exe() -> str:
    system_ffmpeg = shutil.which("ffmpeg")
    if system_ffmpeg:
        return system_ffmpeg
    import imageio_ffmpeg

    return imageio_ffmpeg.get_ffmpeg_exe()


def fmt_ts(seconds: float) -> str:
    total = max(0, int(float(seconds or 0) + 0.5))
    minutes, sec = divmod(total, 60)
    hours, minutes = divmod(minutes, 60)
    if hours:
        return f"{hours:02d}:{minutes:02d}:{sec:02d}"
    return f"{minutes:02d}:{sec:02d}"


def sanitize_name(name: str) -> str:
    value = re.sub(r'[\\/:*?"<>|\r\n\t]', "_", name or "").strip(" ._")
    return value[:80] or "lecture"


def is_url(value: str) -> bool:
    return value.startswith("http://") or value.startswith("https://")


def is_local_endpoint(value: str) -> bool:
    base = str(value or "").strip().lower()
    return (
        base.startswith("http://127.0.0.1")
        or base.startswith("http://localhost")
        or base.startswith("http://[::1]")
    )


def has_model_config(config: dict) -> bool:
    return bool(str(config.get("api_key") or "").strip()) or is_local_endpoint(
        config.get("base_url", "")
    )


def llm_request_config(overrides: dict | None = None) -> dict:
    """Build a temporary LLM config without persisting credentials."""
    saved = load_config()["llm"]
    config = dict(saved)
    overrides = overrides or {}
    for key in ("provider", "base_url", "model"):
        if key in overrides:
            config[key] = str(overrides[key] or "").strip()

    typed_key = str(overrides.get("api_key") or "").strip()
    if typed_key:
        config["api_key"] = typed_key
    elif str(config.get("base_url") or "").rstrip("/") != str(
        saved.get("base_url") or ""
    ).rstrip("/"):
        # Never reuse a saved key against a different endpoint.
        config["api_key"] = ""
    return config


def unified_vision_config(config: dict | None = None) -> dict:
    config = config or load_config()
    vision = dict(config.get("vision") or {})
    llm = config.get("llm") or {}
    vision["base_url"] = llm.get("base_url", "")
    vision["model"] = llm.get("model", "")
    vision["api_key"] = llm.get("api_key", "")
    return vision


def _decode(data: bytes) -> str:
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        return data.decode("gbk", "replace")


PLAYBACK_TAG = "【播放视频】"


def _video_playback_policy(config: dict | None = None) -> str:
    """播放视频片段的处理策略：tag=标注辅助信息，focus=作为重要内容整理，skip=忽略。"""
    try:
        vision = (config or load_config()).get("vision") or {}
        policy = str(vision.get("video_playback") or "tag").strip().lower()
    except Exception:
        policy = "tag"
    return policy if policy in ("tag", "focus", "skip") else "tag"


def is_playback_frame(frame: dict) -> bool:
    return str(frame.get("description") or "").strip().startswith(PLAYBACK_TAG)


def build_video_segments(frames: list[dict], sample_interval: int) -> list[dict]:
    """把连续标注为【播放视频】的关键帧合并成课堂播放片段。"""
    ordered_frames = []
    for frame in frames:
        try:
            time_value = float(frame.get("time") or 0)
        except (AttributeError, TypeError, ValueError):
            continue
        if math.isfinite(time_value):
            ordered_frames.append((time_value, frame))
    ordered_frames.sort(key=lambda item: item[0])
    gaps = [
        current[0] - previous[0]
        for previous, current in zip(ordered_frames, ordered_frames[1:])
        if current[0] > previous[0]
    ]
    typical_gap = (
        statistics.median(gaps)
        if gaps
        else max(float(sample_interval), 60.0)
    )
    typical_gap = max(10.0, min(float(typical_gap), 600.0))
    bridge = max(15.0, min(typical_gap * 1.5, 300.0))
    typical_pad = max(5.0, min(typical_gap / 2, 120.0))

    def local_gap(index: int, direction: int) -> float:
        current_time = ordered_frames[index][0]
        neighbor_index = index + direction
        if 0 <= neighbor_index < len(ordered_frames):
            neighbor_time = ordered_frames[neighbor_index][0]
            gap = abs(neighbor_time - current_time)
            if gap > 0:
                return gap
        return typical_gap

    merged: list[dict] = []
    for index, (time, frame) in enumerate(ordered_frames):
        if not is_playback_frame(frame):
            continue
        summary = str(frame.get("description") or "").strip()
        summary = summary[len(PLAYBACK_TAG):].strip() or "视频片段"
        left_pad = max(5.0, min(local_gap(index, -1) / 2, typical_pad))
        right_pad = max(5.0, min(local_gap(index, 1) / 2, typical_pad))
        segment_start = max(0.0, time - left_pad)
        segment_end = time + right_pad
        if merged and segment_start - merged[-1]["end"] <= bridge:
            last = merged[-1]
            last["end"] = max(last["end"], segment_end)
            last["frame_count"] += 1
            if len(last["summaries"]) < 3:
                last["summaries"].append(summary)
        else:
            merged.append(
                {
                    "start": segment_start,
                    "end": segment_end,
                    "frame_count": 1,
                    "summaries": [summary],
                }
            )
    segments = []
    for item in merged:
        segments.append(
            {
                "start": item["start"],
                "end": item["end"],
                "timestamp": fmt_ts(item["start"]),
                "end_timestamp": fmt_ts(item["end"]),
                "frame_count": item["frame_count"],
                "summary": "；".join(item["summaries"])[:400],
            }
        )
    return segments


def _validate_tongji_video(path):
    """优先用 ffprobe 检查音视频轨，精简运行时回退到内置 FFmpeg。"""
    probe = shutil.which("ffprobe")
    if probe:
        result = subprocess.run([probe, "-v", "error", "-show_entries", "stream=codec_type",
                                 "-of", "csv=p=0", path], capture_output=True)
        valid = result.returncode == 0 and {b"audio", b"video"} <= set(result.stdout.splitlines())
    else:
        result = subprocess.run([ffmpeg_exe(), "-v", "error", "-i", path, "-map", "0:v:0",
                                 "-map", "0:a:0", "-t", "1", "-f", "null", "-"], capture_output=True)
        valid = result.returncode == 0
    if not valid:
        raise ValueError("同济录课文件无效或缺少音视频轨道，请重新选择课程。")


def probe_duration(video_path: str) -> float:
    result = subprocess.run(
        [ffmpeg_exe(), "-hide_banner", "-i", video_path],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    text = _decode(result.stderr)
    match = re.search(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)", text)
    if not match:
        return 0.0
    hours, minutes, seconds = match.groups()
    return int(hours) * 3600 + int(minutes) * 60 + float(seconds)


_BILIBILI_API_HEADERS = {
    "User-Agent": "curl/8.12.1",
    "Referer": "https://www.bilibili.com/",
    "Origin": "https://www.bilibili.com",
}
_BILIBILI_STREAM_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/131.0.0.0 Safari/537.36"
    ),
    "Referer": "https://www.bilibili.com/",
}

_BILIBILI_QUALITY_LABELS = {
    127: "8K",
    126: "杜比视界",
    125: "HDR",
    120: "4K",
    116: "1080P60",
    112: "1080P+",
    80: "1080P",
    74: "720P60",
    64: "720P",
    32: "480P",
    16: "360P",
    6: "240P",
    5: "144P",
}


def _bilibili_video_key(source: str) -> tuple[str, int] | None:
    parsed = urlparse(source)
    if "bilibili.com" not in parsed.netloc.lower():
        return None
    match = re.search(r"/video/(BV[0-9A-Za-z]+|av\d+)", parsed.path, re.IGNORECASE)
    if not match:
        return None
    page_text = parse_qs(parsed.query).get("p", ["1"])[0]
    page = int(page_text) if page_text.isdigit() else 1
    return match.group(1), max(1, page)


def _bilibili_stream_url(item: dict) -> str:
    return str(item.get("baseUrl") or item.get("base_url") or item.get("url") or "")


def _quality_id(label: str, height: int, used: set[str]) -> str:
    if height > 0:
        base = f"h{height}"
    else:
        base = re.sub(r"[^a-z0-9]+", "-", str(label or "source").lower()).strip("-") or "source"
    candidate = base
    suffix = 2
    while candidate in used:
        candidate = f"{base}-{suffix}"
        suffix += 1
    used.add(candidate)
    return candidate


def _quality_label(height: int, fallback: str = "") -> str:
    return f"{int(height)}p" if int(height or 0) > 0 else str(fallback or "原画")


def _finalize_preview(preview: dict | None, source: str) -> dict | None:
    if not preview:
        return preview
    preview["source"] = source
    if not preview.get("qualities"):
        audio_url = str(preview.get("audio_url") or "")
        headers = dict(preview.get("headers") or {})
        preview["qualities"] = [{
            "id": "source",
            "label": "原画",
            "height": 0,
            "video_url": str(preview.get("video_url") or ""),
            "audio_url": audio_url,
            "headers": headers,
            "audio_headers": dict(preview.get("audio_headers") or headers),
        }]
        preview["selected_quality"] = "source"
    elif not preview.get("selected_quality"):
        preview["selected_quality"] = str(preview["qualities"][0].get("id") or "source")
    return preview


def _best_compact_quality(qualities: list[dict]) -> dict:
    compact = [
        item
        for item in qualities
        if 0 < int(item.get("height") or 0) <= 720
    ]
    return max(
        compact or qualities,
        key=lambda item: (
            int(item.get("_rank") or 0),
            int(item.get("height") or 0),
            float(item.get("_bandwidth") or 0),
        ),
    )


def _resolve_bilibili_streams(source: str) -> dict | None:
    """Resolve Bilibili streams through its API instead of the blocked webpage."""
    key = _bilibili_video_key(source)
    if not key:
        return None

    import requests

    video_id, page = key
    with requests.Session() as session:
        session.headers.update(_BILIBILI_API_HEADERS)
        view_response = session.get(
            "https://api.bilibili.com/x/web-interface/view",
            params={"bvid": video_id} if video_id.lower().startswith("bv") else {"aid": video_id[2:]},
            timeout=20,
        )
        view_response.raise_for_status()
        view_payload = view_response.json()
        if view_payload.get("code") != 0:
            raise RuntimeError("B 站视频信息接口返回失败：" + str(view_payload.get("message") or ""))

        video = view_payload.get("data") or {}
        pages = video.get("pages") or []
        if page > len(pages):
            raise RuntimeError(f"B 站视频不存在第 {page} 个分 P")
        page_info = pages[page - 1] if pages else video
        cid = page_info.get("cid") or video.get("cid")
        if not cid:
            raise RuntimeError("B 站视频缺少 cid，无法解析播放地址")

        play_response = session.get(
            "https://api.bilibili.com/x/player/playurl",
            params={
                "bvid": video.get("bvid") or video_id,
                "cid": cid,
                "qn": 80,
                "fnval": 16,
                "fourk": 1,
            },
            timeout=20,
        )
        play_response.raise_for_status()
        play_payload = play_response.json()
        if play_payload.get("code") != 0:
            raise RuntimeError("B 站播放地址接口返回失败：" + str(play_payload.get("message") or ""))

        play_data = play_payload.get("data") or {}
        dash = play_data.get("dash") or {}
        video_items = [
            item
            for item in (dash.get("video") or [])
            if _bilibili_stream_url(item)
        ]
        audio_items = [
            item
            for item in (dash.get("audio") or [])
            if _bilibili_stream_url(item)
        ]

        if video_items and audio_items:
            avc_items = [
                item
                for item in video_items
                if int(item.get("codecid") or 0) == 7
            ]
            browser_items = avc_items or video_items
            grouped: dict[tuple[str, int], dict] = {}
            for item in browser_items:
                height = int(item.get("height") or 0)
                quality_number = int(item.get("id") or 0)
                key = ("height", height) if height > 0 else ("quality", quality_number)
                current = grouped.get(key)
                if current is None or int(item.get("bandwidth") or 0) > int(
                    current.get("bandwidth") or 0
                ):
                    grouped[key] = item
            audio_item = max(
                audio_items,
                key=lambda item: int(item.get("bandwidth") or 0),
            )
            used_ids: set[str] = set()
            qualities = []
            for item in sorted(
                grouped.values(),
                key=lambda value: (
                    int(value.get("height") or 0),
                    int(value.get("bandwidth") or 0),
                ),
                reverse=True,
            ):
                height = int(item.get("height") or 0)
                fallback = _BILIBILI_QUALITY_LABELS.get(
                    int(item.get("id") or 0), "原画"
                )
                label = _quality_label(height, fallback)
                qualities.append({
                    "id": _quality_id(label, height, used_ids),
                    "label": label,
                    "height": height,
                    "video_url": _bilibili_stream_url(item),
                    "audio_url": _bilibili_stream_url(audio_item),
                    "headers": dict(_BILIBILI_STREAM_HEADERS),
                    "audio_headers": dict(_BILIBILI_STREAM_HEADERS),
                    "_bandwidth": int(item.get("bandwidth") or 0),
                    "_rank": 3 if int(item.get("codecid") or 0) == 7 else 1,
                })
            selected = _best_compact_quality(qualities)
            for quality in qualities:
                quality.pop("_bandwidth", None)
                quality.pop("_rank", None)
            return _finalize_preview({
                "qualities": qualities,
                "selected_quality": selected["id"],
                "video_url": selected["video_url"],
                "audio_url": selected["audio_url"],
                "headers": dict(selected["headers"]),
                "audio_headers": dict(selected["audio_headers"]),
                "title": str(video.get("title") or ""),
                "duration": float(video.get("duration") or 0),
            }, source)

        durl_items = [
            item
            for item in (play_data.get("durl") or [])
            if _bilibili_stream_url(item)
        ]
        if len(durl_items) == 1:
            return _finalize_preview({
                "video_url": _bilibili_stream_url(durl_items[0]),
                "audio_url": "",
                "headers": dict(_BILIBILI_STREAM_HEADERS),
                "title": str(video.get("title") or ""),
                "duration": float(video.get("duration") or 0),
            }, source)

    return None


def _run_cancelable(
    command: list[str],
    cancel_event: threading.Event | None = None,
) -> subprocess.CompletedProcess:
    process = subprocess.Popen(
        command,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
    )
    tail: list[str] = []
    assert process.stdout is not None
    while True:
        if cancel_event is not None and cancel_event.is_set():
            process.terminate()
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()
            raise JobCancelled("任务已取消")
        line = process.stdout.readline()
        if not line:
            break
        text = _decode(line).strip()
        if text:
            tail.append(text)
            tail = tail[-20:]
    process.wait()
    return subprocess.CompletedProcess(
        command,
        process.returncode,
        b"",
        "\n".join(tail).encode("utf-8"),
    )


def _download_bilibili(
    source: str,
    workdir: str,
    log: Callable[[str], None],
    cancel_event: threading.Event | None = None,
) -> str | None:
    _raise_if_cancelled(cancel_event)
    streams = _resolve_bilibili_streams(source)
    _raise_if_cancelled(cancel_event)
    if not streams:
        return None

    output_path = os.path.join(workdir, "source.mp4")
    headers = streams.get("headers") or {}
    audio_headers = streams.get("audio_headers") or headers
    command = [
        ffmpeg_exe(),
        "-y",
        "-user_agent",
        str(headers.get("User-Agent") or ""),
        "-referer",
        str(headers.get("Referer") or "https://www.bilibili.com/"),
        "-i",
        streams["video_url"],
    ]
    if streams.get("audio_url"):
        command.extend(
            [
                "-user_agent",
                str(audio_headers.get("User-Agent") or headers.get("User-Agent") or ""),
                "-referer",
                str(audio_headers.get("Referer") or "https://www.bilibili.com/"),
                "-i",
                streams["audio_url"],
                "-map",
                "0:v:0",
                "-map",
                "1:a:0",
            ]
        )
    command.extend(
        [
            "-c",
            "copy",
            "-progress",
            "pipe:1",
            "-nostats",
            "-loglevel",
            "error",
            output_path,
        ]
    )
    log("正在通过 B 站专用接口下载视频...")
    result = _run_cancelable(command, cancel_event)
    if result.returncode != 0 or not os.path.isfile(output_path):
        detail = _decode(result.stderr)[-1200:]
        raise RuntimeError("B 站视频下载失败：" + detail)
    return output_path


def acquire_source(
    source: str,
    workdir: str,
    log: Callable[[str], None],
    cancel_event: threading.Event | None = None,
    tongji_media: dict | None = None,
) -> str:
    _raise_if_cancelled(cancel_event)
    if tongji.is_tongji_look_url(source):
        media = tongji_media or tongji.resolve_media(source)
        return tongji.download(media, workdir, lambda: _raise_if_cancelled(cancel_event))
    if not is_url(source):
        if not os.path.isfile(source):
            raise FileNotFoundError(f"视频文件不存在：{source}")
        return os.path.abspath(source)

    if _bilibili_video_key(source):
        try:
            downloaded = _download_bilibili(source, workdir, log, cancel_event)
            if downloaded:
                return downloaded
        except JobCancelled:
            raise
        except Exception as exc:
            log(f"B 站专用下载失败，改用通用下载器：{exc}")

    try:
        import yt_dlp
    except ImportError as exc:
        raise RuntimeError("缺少 yt-dlp，无法下载视频链接") from exc

    log("正在下载远程视频...")
    output_template = os.path.join(workdir, "source.%(ext)s")
    options = {
        "outtmpl": output_template,
        "format": "bestvideo[ext=mp4]+bestaudio[ext=m4a]/best[ext=mp4]/best",
        "merge_output_format": "mp4",
        "ffmpeg_location": ffmpeg_exe(),
        "noplaylist": True,
        "quiet": True,
        "no_warnings": True,
        "progress_hooks": [
            lambda _status: _raise_if_cancelled(cancel_event),
        ],
    }
    with yt_dlp.YoutubeDL(options) as downloader:
        downloader.download([source])
    _raise_if_cancelled(cancel_event)
    candidates = sorted(glob.glob(os.path.join(workdir, "source.*")))
    if not candidates:
        raise RuntimeError("视频下载完成，但没有找到输出文件")
    return candidates[0]


def _preview_headers(info: dict, selected: dict) -> dict:
    allowed = {
        "accept",
        "accept-language",
        "cookie",
        "origin",
        "referer",
        "user-agent",
    }
    headers = {}
    for source in (info.get("http_headers"), selected.get("http_headers")):
        if not isinstance(source, dict):
            continue
        for key, value in source.items():
            if str(key).lower() in allowed and value:
                headers[str(key)] = str(value)
    return headers


def resolve_preview_streams(
    source: str,
    log: Callable[[str], None],
    cancel_event: threading.Event | None = None,
    tongji_media: dict | None = None,
) -> dict | None:
    """Resolve a browser-friendly preview without waiting for the full download."""
    _raise_if_cancelled(cancel_event)
    if tongji.is_tongji_look_url(source):
        media = tongji_media or tongji.resolve_media(source)
        return _finalize_preview(media, source)
    if not is_url(source):
        return None
    if _bilibili_video_key(source):
        try:
            preview = _resolve_bilibili_streams(source)
            if preview:
                return preview
        except JobCancelled:
            raise
        except Exception as exc:
            log(f"B 站专用预览解析失败，改用通用解析器：{exc}")

    try:
        import yt_dlp
    except ImportError:
        return None

    log("正在解析边下载边看的预览流")
    options = {
        "quiet": True,
        "no_warnings": True,
        "noplaylist": True,
        "skip_download": True,
        "ffmpeg_location": ffmpeg_exe(),
    }
    with yt_dlp.YoutubeDL(options) as downloader:
        info = downloader.extract_info(source, download=False)
    _raise_if_cancelled(cancel_event)

    formats = [
        item
        for item in (info.get("formats") or [])
        if item.get("url") and str(item.get("protocol") or "").startswith("http")
    ]

    def has_video(item: dict) -> bool:
        return str(item.get("vcodec") or "") not in ("", "none")

    def has_audio(item: dict) -> bool:
        return str(item.get("acodec") or "") not in ("", "none")

    combined = [
        item
        for item in formats
        if has_video(item) and has_audio(item)
    ]
    videos = [
        item
        for item in formats
        if has_video(item) and not has_audio(item)
    ]
    audios = [
        item
        for item in formats
        if has_audio(item) and not has_video(item)
    ]
    audio = max(
        audios,
        key=lambda item: float(item.get("tbr") or item.get("abr") or 0),
        default=None,
    )

    candidates: list[tuple[dict, dict | None]] = [
        (item, None)
        for item in combined
    ] + [
        (item, audio)
        for item in videos
        if audio is not None
    ]
    if not candidates:
        return None

    def codec_rank(item: dict) -> int:
        codec = str(item.get("vcodec") or "")
        if codec.startswith("avc1"):
            return 4
        if codec.startswith(("vp9", "vp09")):
            return 3
        if codec.startswith("av01"):
            return 2
        if codec.startswith(("hev1", "hvc1")):
            return 1
        return 0

    def format_height(item: dict) -> int:
        height = int(item.get("height") or 0)
        if height > 0:
            return height
        for value in (item.get("format_note"), item.get("resolution")):
            match = re.search(r"(?:^|\D)(\d{3,4})p", str(value or ""), re.IGNORECASE)
            if match:
                return int(match.group(1))
            match = re.search(r"\d+\s*x\s*(\d{3,4})", str(value or ""), re.IGNORECASE)
            if match:
                return int(match.group(1))
        return 0

    grouped: dict[str, tuple[dict, dict | None]] = {}
    for item, external_audio in candidates:
        height = format_height(item) or int(info.get("height") or 0)
        key = f"height:{height}" if height > 0 else (
            "format:" + str(item.get("format_id") or item.get("url"))
        )
        current = grouped.get(key)

        def candidate_score(candidate: tuple[dict, dict | None]) -> tuple[int, int, float]:
            video, used_audio = candidate
            return (
                codec_rank(video),
                0 if used_audio is not None else 1,
                float(video.get("tbr") or 0),
            )

        if current is None or candidate_score((item, external_audio)) > candidate_score(current):
            grouped[key] = (item, external_audio)

    used_ids: set[str] = set()
    qualities = []
    for item, external_audio in sorted(
        grouped.values(),
        key=lambda candidate: (
            format_height(candidate[0]) or int(info.get("height") or 0),
            int(codec_rank(candidate[0])),
            float(candidate[0].get("tbr") or 0),
        ),
        reverse=True,
    ):
        height = format_height(item) or int(info.get("height") or 0)
        fallback = str(
            item.get("format_note")
            or item.get("format_id")
            or "原画"
        )
        label = _quality_label(height, fallback)
        video_headers = _preview_headers(info, item)
        audio_headers = _preview_headers(info, external_audio) if external_audio else video_headers
        qualities.append({
            "id": _quality_id(label, height, used_ids),
            "label": label,
            "height": height,
            "video_url": str(item["url"]),
            "audio_url": str(external_audio["url"]) if external_audio else "",
            "headers": video_headers,
            "audio_headers": audio_headers,
            "_bandwidth": float(item.get("tbr") or 0),
            "_rank": int(codec_rank(item)),
        })
    selected = _best_compact_quality(qualities)
    for quality in qualities:
        quality.pop("_bandwidth", None)
        quality.pop("_rank", None)
    return _finalize_preview({
        "qualities": qualities,
        "selected_quality": selected["id"],
        "video_url": selected["video_url"],
        "audio_url": selected["audio_url"],
        "headers": dict(selected["headers"]),
        "audio_headers": dict(selected["audio_headers"]),
    }, source)


def split_audio(
    video_path: str,
    workdir: str,
    chunk_seconds: int,
    log: Callable[[str], None],
    cancel_event: threading.Event | None = None,
) -> list[str]:
    _raise_if_cancelled(cancel_event)
    pattern = os.path.join(workdir, "chunk_*.mp3")
    for old_path in glob.glob(pattern):
        os.remove(old_path)

    template = os.path.join(workdir, "chunk_%03d.mp3")
    command = [
        ffmpeg_exe(),
        "-y",
        "-i",
        video_path,
        "-vn",
        "-ac",
        "1",
        "-ar",
        "16000",
        "-b:a",
        "48k",
        "-f",
        "segment",
        "-segment_time",
        str(chunk_seconds),
        "-reset_timestamps",
        "1",
        "-progress",
        "pipe:1",
        "-nostats",
        "-loglevel",
        "error",
        template,
    ]
    log("正在提取音频...")
    result = _run_cancelable(command, cancel_event)
    if result.returncode != 0:
        raise RuntimeError("音频提取失败：" + _decode(result.stderr)[-1200:])
    _raise_if_cancelled(cancel_event)
    chunks = sorted(glob.glob(pattern))
    if not chunks:
        raise RuntimeError("没有检测到可用音轨")
    return chunks


def transcribe_local(
    chunks: list[str],
    local_config: dict,
    chunk_seconds: int,
    log: Callable[[str], None],
    on_partial: Callable[[list[dict], int, int], None] | None = None,
    cancel_event: threading.Event | None = None,
) -> list[dict]:
    _raise_if_cancelled(cancel_event)
    if not os.path.isfile(LOCAL_PYTHON):
        raise RuntimeError("本地 Whisper 运行时不存在")
    output_path = os.path.join(ROOT, "_local_transcript.json")
    if os.path.exists(output_path):
        os.remove(output_path)

    command = [
        LOCAL_PYTHON,
        TRANSCRIBE_SCRIPT,
        "--chunks",
        *chunks,
        "--model",
        local_config.get("model", "small"),
        "--language",
        local_config.get("language", "zh"),
        "--chunk-seconds",
        str(chunk_seconds),
        "--device",
        str(local_config.get("device", "auto")),
        "--beam-size",
        str(int(local_config.get("beam_size", 3))),
        "--out",
        output_path,
    ]
    log("本地 Whisper 正在转写...")
    process = subprocess.Popen(
        command,
        cwd=ROOT,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    assert process.stdout is not None
    for raw_line in iter(process.stdout.readline, b""):
        if cancel_event is not None and cancel_event.is_set():
            process.terminate()
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()
            raise JobCancelled("任务已取消")
        line = _decode(raw_line).strip()
        if line:
            if line.startswith("PARTIAL ") and on_partial:
                try:
                    with open(output_path, "r", encoding="utf-8") as handle:
                        partial = json.load(handle)
                    _, progress_text = line.split(" ", 1)
                    completed, total = progress_text.split("/", 1)
                    on_partial(partial, int(completed), int(total))
                except (OSError, ValueError, json.JSONDecodeError) as exc:
                    log(f"读取增量转写失败：{exc}")
            else:
                log(line)
    process.wait()
    if process.returncode != 0 or not os.path.exists(output_path):
        raise RuntimeError("本地语音转写失败")
    _raise_if_cancelled(cancel_event)

    with open(output_path, "r", encoding="utf-8") as handle:
        segments = json.load(handle)
    os.remove(output_path)
    return segments


def chat_completion_url(base_url: str) -> str:
    base = (base_url or "").strip().rstrip("/")
    if base.endswith("/chat/completions"):
        return base
    if base.endswith("/v1"):
        return base + "/chat/completions"
    return base + "/v1/chat/completions"


def models_url(base_url: str) -> str:
    base = (base_url or "").strip().rstrip("/")
    if base.endswith("/chat/completions"):
        base = base[: -len("/chat/completions")]
    if base.endswith("/models"):
        return base
    if base.endswith("/v1"):
        return base + "/models"
    return base + "/v1/models"


def transcription_url(base_url: str) -> str:
    base = (base_url or "").strip().rstrip("/")
    if base.endswith("/audio/transcriptions") or "/nonstandard/asr/" in base:
        return base
    return base + "/audio/transcriptions"


def list_models(config: dict) -> list[str]:
    """Return model IDs exposed by an OpenAI-compatible models endpoint."""
    import requests

    base_url = str(config.get("base_url") or "").strip()
    if not base_url:
        raise ValueError("请先填写 Base URL")

    headers = {}
    api_key = str(config.get("api_key") or "").strip()
    if api_key:
        headers["Authorization"] = "Bearer " + api_key

    response = requests.get(models_url(base_url), headers=headers, timeout=30)
    response.raise_for_status()
    data = response.json()
    items = data.get("data") if isinstance(data, dict) else data
    if not isinstance(items, list):
        items = data.get("models") if isinstance(data, dict) else []

    models = set()
    for item in items or []:
        if isinstance(item, str):
            name = item
        elif isinstance(item, dict):
            name = item.get("id") or item.get("name") or item.get("model")
        else:
            name = ""
        name = str(name or "").strip()
        if name:
            models.add(name)
    if not models:
        raise RuntimeError("模型服务返回成功，但没有可用模型")
    return sorted(models, key=str.casefold)


def _cloud_error_message(response) -> str:
    try:
        payload = response.json()
    except (TypeError, ValueError):
        payload = None

    message = ""
    if isinstance(payload, dict):
        error = payload.get("error")
        if isinstance(error, dict):
            message = error.get("message") or error.get("detail") or ""
        elif isinstance(error, str):
            message = error
        if not message:
            message = payload.get("message") or payload.get("detail") or ""
    if not message:
        message = getattr(response, "text", "") or ""
    return str(message).strip()


def _is_quota_exhausted_response(response) -> bool:
    if response.status_code != 429:
        return False
    message = "".join(_cloud_error_message(response).lower().split())
    markers = (
        "额度已用尽",
        "钱包积分为0",
        "quotaexhausted",
        "insufficient_quota",
        "creditbalance",
    )
    return any(marker in message for marker in markers)


def transcribe_cloud(
    chunks: list[str],
    cloud_config: dict,
    chunk_seconds: int,
    log: Callable[[str], None],
    on_partial: Callable[[list[dict], int, int], None] | None = None,
    cancel_event: threading.Event | None = None,
) -> list[dict]:
    _raise_if_cancelled(cancel_event)
    import requests

    if not cloud_config.get("api_key"):
        raise RuntimeError("云端转写尚未配置 API Key")
    endpoint = transcription_url(cloud_config["base_url"])
    headers = {"Authorization": "Bearer " + cloud_config["api_key"]}
    request_interval = max(
        0.0,
        float(cloud_config.get("request_interval_seconds", 3)),
    )
    max_retries = max(0, int(cloud_config.get("max_retries", 6)))
    segments = []
    last_request_at = 0.0
    for index, chunk in enumerate(chunks):
        _raise_if_cancelled(cancel_event)
        log(f"云端转写 {index + 1}/{len(chunks)}")
        response = None
        for attempt in range(max_retries + 1):
            _raise_if_cancelled(cancel_event)
            wait_before = request_interval - (time.monotonic() - last_request_at)
            if wait_before > 0:
                _wait_or_cancel(wait_before, cancel_event)
            last_request_at = time.monotonic()
            try:
                with open(chunk, "rb") as handle:
                    response = requests.post(
                        endpoint,
                        headers=headers,
                        data={
                            "model": cloud_config.get(
                                "model", "FunAudioLLM/SenseVoiceSmall"
                            ),
                            "response_format": "verbose_json",
                        },
                        files={
                            "file": (os.path.basename(chunk), handle, "audio/mpeg")
                        },
                        timeout=(10, 300),
                    )
                _raise_if_cancelled(cancel_event)
            except requests.RequestException as exc:
                if attempt >= max_retries:
                    raise RuntimeError(
                        "云端转写网络请求失败，已重试到上限"
                    ) from exc
                wait_seconds = min(60, 5 * (2 ** attempt))
                log(
                    f"云端转写网络异常，{wait_seconds} 秒后重试 "
                    f"({attempt + 1}/{max_retries})"
                )
                _wait_or_cancel(wait_seconds, cancel_event)
                continue

            if response.status_code == 429 or 500 <= response.status_code < 600:
                server_message = _cloud_error_message(response)
                if _is_quota_exhausted_response(response):
                    detail = f"：{server_message}" if server_message else ""
                    raise RuntimeError(f"云端转写额度已用尽，请等待额度刷新{detail}")
                if attempt >= max_retries:
                    if response.status_code == 429:
                        detail = f"：{server_message}" if server_message else ""
                        raise RuntimeError(
                            "云端转写请求过于频繁，已重试到上限，请稍后再试"
                            + detail
                        )
                    response.raise_for_status()
                retry_after = response.headers.get("Retry-After", "").strip()
                try:
                    wait_seconds = float(retry_after)
                except ValueError:
                    wait_seconds = 0
                if wait_seconds <= 0:
                    wait_seconds = min(60, 5 * (2 ** attempt))
                wait_seconds = min(120, wait_seconds)
                reason = "触发限流" if response.status_code == 429 else "服务暂不可用"
                log(
                    f"云端转写{reason}，{wait_seconds:g} 秒后重试 "
                    f"({attempt + 1}/{max_retries})"
                )
                _wait_or_cancel(wait_seconds, cancel_event)
                continue
            break

        if response is None:
            raise RuntimeError("云端转写没有收到响应")
        response.raise_for_status()
        payload = response.json()
        chunk_start = index * chunk_seconds
        chunk_segments = []
        for item in payload.get("segments") or []:
            if not isinstance(item, dict):
                continue
            text = str(item.get("text") or "").strip()
            if not text:
                continue
            start = chunk_start + float(item.get("start") or 0)
            end = chunk_start + float(item.get("end") or start - chunk_start)
            chunk_segments.append(
                {
                    "start": round(start, 2),
                    "end": round(max(start, end), 2),
                    "text": text,
                    "chunk": index,
                }
            )
        if not chunk_segments:
            text = str(payload.get("text") or "").strip()
            if text:
                chunk_segments.append(
                    {
                        "start": chunk_start,
                        "end": chunk_start + chunk_seconds,
                        "text": text,
                        "chunk": index,
                    }
                )
        segments.extend(chunk_segments)
        if on_partial:
            on_partial(list(segments), index + 1, len(chunks))
    return segments


def compact_segments(segments: Iterable[dict], target_seconds: int = 45) -> list[dict]:
    result: list[dict] = []
    current: dict | None = None
    for segment in segments:
        text = str(segment.get("text") or "").strip()
        if not text:
            continue
        start = float(segment.get("start") or 0)
        end = float(segment.get("end") or start)
        if current is None:
            current = {"start": start, "end": end, "text": text}
            continue
        next_duration = end - current["start"]
        next_length = len(current["text"]) + len(text)
        if next_duration <= target_seconds and next_length <= 160:
            current["end"] = end
            current["text"] += text
        else:
            result.append(current)
            current = {"start": start, "end": end, "text": text}
    if current is not None:
        result.append(current)
    return result


def write_transcript(workdir: str, title: str, segments: list[dict]) -> list[dict]:
    compacted = compact_segments(segments)
    markdown_lines = [f"# 课程转写：{title}", ""]
    transcript_data = []
    for segment in compacted:
        timestamp = fmt_ts(segment["start"])
        markdown_lines.extend(
            [f"## [{timestamp}]", "", segment["text"], ""]
        )
        transcript_data.append(
            {
                "offset": segment["start"],
                "end": segment["end"],
                "timestamp": timestamp,
                "text": segment["text"],
            }
        )
    with open(os.path.join(workdir, "transcript.md"), "w", encoding="utf-8") as handle:
        handle.write("\n".join(markdown_lines))
    with open(
        os.path.join(workdir, "transcript_segments.json"), "w", encoding="utf-8"
    ) as handle:
        json.dump(transcript_data, handle, ensure_ascii=False, indent=2)
    return transcript_data


def write_live_handout(
    workdir: str,
    title: str,
    duration: float,
    transcript: list[dict],
) -> str:
    lines = [
        f"# {title}",
        "",
        "> AI 正在处理课程内容。完成语音转写后会先梳理课程主线，再生成章节时间轴和精炼讲义。",
        "",
        "## 处理进度",
        "",
        f"- 视频时长：{fmt_ts(duration)}",
        f"- 已完成语音转写：{len(transcript)} 个片段",
        "- 下一步：梳理课程主线并生成章节时间轴",
        "",
    ]
    path = os.path.join(workdir, "handout.md")
    with open(path, "w", encoding="utf-8") as handle:
        handle.write("\n".join(lines).strip() + "\n")
    return path


def write_semantic_timeline(workdir: str, outline: dict) -> list[dict]:
    chapters = list(outline.get("chapters") or [])
    payload = {
        "version": 2,
        "mode": "chapters",
        "course_title": outline.get("course_title", ""),
        "course_topic": outline.get("course_topic", ""),
        "overview": outline.get("overview", ""),
        "learning_goals": outline.get("learning_goals", []),
        "chapters": chapters,
    }
    with open(os.path.join(workdir, "timeline.json"), "w", encoding="utf-8") as handle:
        json.dump(payload, handle, ensure_ascii=False, indent=2)
    return chapters


def write_outline_handout(workdir: str, outline: dict) -> str:
    lines = [
        f"# {outline.get('course_title') or '课程讲义'}",
        "",
        f"> {outline.get('overview') or outline.get('course_topic') or ''}",
        "",
        "## 课程脉络",
        "",
    ]
    for chapter in outline.get("chapters") or []:
        lines.extend(
            [
                f"### [{chapter.get('timestamp')}] {chapter.get('title')}",
                "",
                str(chapter.get("summary") or "").strip(),
                "",
            ]
        )
        key_points = chapter.get("key_points") or []
        if key_points:
            lines.extend(f"- {point}" for point in key_points)
            lines.append("")
    goals = outline.get("learning_goals") or []
    if goals:
        lines.extend(["## 学习目标", ""])
        lines.extend(f"- {goal}" for goal in goals)
        lines.append("")
    lines.extend(
        [
            "## 详细笔记",
            "",
            "> 课程结构已整理，正在结合关键画面补充详细内容。",
            "",
        ]
    )
    path = os.path.join(workdir, "handout.md")
    with open(path, "w", encoding="utf-8") as handle:
        handle.write("\n".join(lines).strip() + "\n")
    return path


def llm_chat(
    config: dict,
    messages: list[dict],
    max_tokens: int = 8000,
    timeout: int = 600,
) -> str:
    import requests

    api_key = str(config.get("api_key") or "").strip()
    headers = {"Content-Type": "application/json"}
    if api_key:
        headers["Authorization"] = "Bearer " + api_key
    response = requests.post(
        chat_completion_url(config.get("base_url", "")),
        headers=headers,
        json={
            "model": config.get("model", "deepseek-chat"),
            "messages": messages,
            "temperature": 0.25,
            "max_tokens": max_tokens,
        },
        timeout=timeout,
    )
    response.raise_for_status()
    data = response.json()
    return str(data["choices"][0]["message"]["content"]).strip()


def _context_parts(
    transcript: list[dict], frames: list[dict], max_chars: int = 14000
) -> list[str]:
    entries: list[tuple[float, str]] = []
    for segment in transcript:
        entries.append(
            (
                float(segment.get("offset") or 0),
                f"[{fmt_ts(segment.get('offset'))}] {segment.get('text', '')}",
            )
        )
    for frame in frames:
        description = str(frame.get("description") or "").strip()
        if description:
            entries.append(
                (
                    float(frame.get("time") or 0),
                    f"[{fmt_ts(frame.get('time'))}] 画面：{description}",
                )
            )
    entries.sort(key=lambda item: item[0])

    parts: list[str] = []
    buffer: list[str] = []
    length = 0
    for _, line in entries:
        if buffer and length + len(line) > max_chars:
            parts.append("\n".join(buffer))
            buffer = []
            length = 0
        buffer.append(line)
        length += len(line) + 1
    if buffer:
        parts.append("\n".join(buffer))
    return parts


def _material_excerpt(
    materials_text: str,
    query: str = "",
    max_chars: int = 10_000,
) -> str:
    """Select the most relevant uploaded-material excerpts for one prompt."""
    text = str(materials_text or "").strip()
    if not text:
        return ""
    limit = max(1000, int(max_chars))
    if len(text) <= limit:
        return text

    chunks = [
        chunk.strip()
        for chunk in re.split(r"(?m)(?=^###\s+资料：)", text)
        if chunk.strip()
    ]
    if not chunks:
        return text[:limit].rstrip()

    keywords = [
        token.lower()
        for token in re.split(r"[\s，。！？、；：,.!?;:（）()\[\]【】]+", query)
        if len(token) >= 2
    ]

    def relevance(chunk: str) -> int:
        lowered = chunk.lower()
        return sum(lowered.count(keyword) for keyword in keywords)

    indexed = list(enumerate(chunks))
    if keywords:
        indexed.sort(key=lambda item: (-relevance(item[1]), item[0]))

    selected: list[tuple[int, str]] = []
    used = 0
    for index, chunk in indexed:
        remaining = limit - used
        if remaining <= 0:
            break
        piece = chunk if len(chunk) <= remaining else chunk[:remaining].rstrip()
        if not piece:
            continue
        selected.append((index, piece))
        used += len(piece) + 2
    selected.sort(key=lambda item: item[0])
    return "\n\n".join(piece for _, piece in selected).strip()


def _json_object_from_text(text: str) -> dict:
    raw = str(text or "").strip()
    raw = re.sub(r"^```(?:json)?\s*", "", raw, flags=re.IGNORECASE)
    raw = re.sub(r"\s*```$", "", raw)
    start = raw.find("{")
    if start < 0:
        raise ValueError("模型没有返回 JSON 对象")
    value, _ = json.JSONDecoder().raw_decode(raw[start:])
    if not isinstance(value, dict):
        raise ValueError("模型返回的 JSON 不是对象")
    return value


def _seconds_value(value) -> float | None:
    if isinstance(value, (int, float)):
        return float(value)
    text = str(value or "").strip()
    if not text:
        return None
    if re.fullmatch(r"\d+(?:\.\d+)?", text):
        return float(text)
    match = re.fullmatch(r"(?:(\d+):)?(\d{1,2}):(\d{2})(?:\.\d+)?", text)
    if not match:
        return None
    hours, minutes, seconds = match.groups()
    return int(hours or 0) * 3600 + int(minutes) * 60 + int(seconds)


def _string_list(value, limit: int = 8) -> list[str]:
    if isinstance(value, list):
        items = value
    else:
        items = re.split(r"[\n;；]+", str(value or ""))
    result = []
    for item in items:
        text = str(item or "").strip(" -•\t")
        if text:
            result.append(text[:180])
    return result[:limit]


def _chapter_limit(duration: float) -> int:
    if duration <= 600:
        return 5
    if duration <= 1800:
        return 7
    if duration <= 3600:
        return 9
    return 10


def _merge_chapters(first: dict, second: dict) -> dict:
    summaries = [
        str(first.get("summary") or "").strip(),
        str(second.get("summary") or "").strip(),
    ]
    summary = "；".join(dict.fromkeys(item for item in summaries if item))
    points = []
    for chapter in (first, second):
        for point in chapter.get("key_points") or []:
            if point not in points:
                points.append(point)
    return {
        "start": float(first.get("start") or 0),
        "title": str(first.get("title") or second.get("title") or "课程内容"),
        "summary": summary[:260],
        "key_points": points[:6],
    }


def _snap_chapter_starts(
    chapters: list[dict],
    transcript: list[dict],
    duration: float,
) -> None:
    candidates = sorted(
        {
            round(float(segment.get("offset") or 0), 2)
            for segment in transcript
            if 0 <= float(segment.get("offset") or 0) < (duration or float("inf"))
        }
    )
    if len(candidates) < 2:
        return

    previous_start = 0.0
    for chapter in chapters[1:]:
        start = float(chapter["start"])
        valid = [
            candidate
            for candidate in candidates
            if candidate > previous_start + 15
            and (not duration or candidate < duration)
        ]
        if valid:
            nearest = min(valid, key=lambda candidate: abs(candidate - start))
            if abs(nearest - start) <= 35:
                chapter["start"] = nearest
        previous_start = float(chapter["start"])


def _normalize_outline(
    raw: dict,
    title: str,
    duration: float,
    transcript: list[dict],
) -> dict:
    items = raw.get("chapters") or raw.get("sections") or raw.get("topics") or []
    chapters = []
    for item in items:
        if not isinstance(item, dict):
            continue
        start_value = next(
            (
                item.get(key)
                for key in ("start_seconds", "start", "start_time", "timestamp")
                if item.get(key) not in (None, "")
            ),
            None,
        )
        start = _seconds_value(start_value)
        if start is None:
            continue
        chapter_title = str(
            item.get("title") or item.get("name") or item.get("heading") or ""
        ).strip()
        if not chapter_title:
            continue
        chapters.append(
            {
                "start": max(0.0, start),
                "title": chapter_title[:60],
                "summary": str(
                    item.get("summary") or item.get("description") or ""
                ).strip()[:260],
                "key_points": _string_list(item.get("key_points"), limit=6),
            }
        )
    if not chapters:
        raise ValueError("大纲中没有可用章节")

    chapters.sort(key=lambda item: item["start"])
    chapters[0]["start"] = 0.0
    _snap_chapter_starts(chapters, transcript, duration)
    deduplicated = []
    for chapter in chapters:
        if deduplicated and chapter["start"] <= deduplicated[-1]["start"] + 15:
            deduplicated[-1] = _merge_chapters(deduplicated[-1], chapter)
        else:
            deduplicated.append(chapter)
    chapters = deduplicated

    limit = _chapter_limit(duration)
    while len(chapters) > limit:
        index = min(
            range(len(chapters)),
            key=lambda item: (
                (chapters[item + 1]["start"] if item + 1 < len(chapters) else duration)
                - chapters[item]["start"]
            ),
        )
        if index == 0:
            chapters[0] = _merge_chapters(chapters[0], chapters[1])
            del chapters[1]
        else:
            chapters[index - 1] = _merge_chapters(
                chapters[index - 1], chapters[index]
            )
            del chapters[index]

    if duration and len(chapters) > 1:
        last_start = chapters[-1]["start"]
        if duration - last_start < 60:
            chapters[-2] = _merge_chapters(chapters[-2], chapters[-1])
            chapters.pop()

    final_chapters = []
    for index, chapter in enumerate(chapters):
        start = chapter["start"]
        end = (
            chapters[index + 1]["start"]
            if index + 1 < len(chapters)
            else duration or start
        )
        final_chapters.append(
            {
                "offset": round(start, 2),
                "end": round(max(start, end), 2),
                "timestamp": fmt_ts(start),
                "title": chapter["title"],
                "summary": chapter["summary"],
                "key_points": chapter["key_points"],
            }
        )

    return {
        "course_title": str(
            raw.get("course_title") or raw.get("title") or title
        ).strip(),
        "course_topic": str(
            raw.get("course_topic") or raw.get("topic") or ""
        ).strip(),
        "overview": str(
            raw.get("overview") or raw.get("summary") or raw.get("one_sentence") or ""
        ).strip(),
        "learning_goals": _string_list(raw.get("learning_goals"), limit=6),
        "chapters": final_chapters,
    }


def fallback_outline(
    title: str, duration: float, transcript: list[dict]
) -> dict:
    limit = min(_chapter_limit(duration), 6)
    span = max(180.0, (duration or 1800.0) / max(1, limit))
    chapters = []
    for index in range(limit):
        start = index * span
        if duration and start >= duration:
            break
        bucket = [
            segment
            for segment in transcript
            if start <= float(segment.get("offset") or 0) < start + span
        ]
        text = " ".join(str(item.get("text") or "").strip() for item in bucket)
        excerpt = re.sub(r"\s+", " ", text).strip()
        chapter_title = (
            re.split(r"[，。！？；,:;]", excerpt)[0][:26]
            if excerpt
            else f"课程内容 {index + 1}"
        )
        chapters.append(
            {
                "offset": round(start, 2),
                "end": round(min(duration or start + span, start + span), 2),
                "timestamp": fmt_ts(start),
                "title": chapter_title or f"课程内容 {index + 1}",
                "summary": excerpt[:180],
                "key_points": [],
            }
        )
    if not chapters:
        chapters = [
            {
                "offset": 0,
                "end": duration,
                "timestamp": "00:00",
                "title": "课程内容",
                "summary": "当前没有足够的转写内容用于章节分析。",
                "key_points": [],
            }
        ]
    return {
        "course_title": title,
        "course_topic": "",
        "overview": "当前使用本地规则生成课程结构，配置模型后可获得更准确的主题划分。",
        "learning_goals": [],
        "chapters": chapters,
    }


def _outline_json_completion(
    config: dict,
    system_prompt: str,
    user_prompt: str,
    log: Callable[[str], None],
) -> dict:
    last_error = None
    for attempt in range(2):
        prompt = user_prompt
        if attempt:
            prompt += (
                "\n\n上一次输出不是完整 JSON。请重新输出严格、紧凑、完整的 JSON，"
                "overview 不超过 100 字，每章 summary 不超过 60 字，"
                "key_points 最多 2 条，不要输出代码块或解释。"
            )
        try:
            response = llm_chat(
                config,
                [
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": prompt},
                ],
                max_tokens=7000,
            )
            return _json_object_from_text(response)
        except Exception as exc:
            last_error = exc
            if attempt == 0:
                log("大纲格式不完整，正在重新生成")
    raise RuntimeError(f"课程大纲生成失败：{last_error}")


def build_course_outline(
    title: str,
    duration: float,
    transcript: list[dict],
    frames: list[dict],
    config: dict,
    log: Callable[[str], None],
    materials_text: str = "",
) -> dict:
    if not has_model_config(config):
        log("未配置模型，使用本地规则整理课程结构")
        return fallback_outline(title, duration, transcript)

    parts = _context_parts(transcript, frames, max_chars=14000)
    if not parts:
        return fallback_outline(title, duration, transcript)
    limit = _chapter_limit(duration)
    target_min = 3 if limit <= 5 else 4
    request_head = (
        f"课程标题：{title}\n"
        f"视频时长：{fmt_ts(duration)}\n"
        f"目标章节数：{target_min}-{limit}，绝对不要超过 {limit}。\n\n"
    )
    material_block = ""
    excerpt = _material_excerpt(
        materials_text,
        title + " " + " ".join(
            str(segment.get("text") or "")[:80] for segment in transcript[:20]
        ),
        max_chars=12_000,
    )
    if excerpt:
        material_block = (
            "用户上传的学习资料（仅用于校准概念和知识结构，"
            "不能作为视频时间戳来源）：\n"
            + excerpt
            + "\n\n"
        )
        log("已将学习资料加入课程主线分析")
    try:
        if len(parts) == 1:
            log("AI 正在理解课程主线并划分章节")
            raw = _outline_json_completion(
                config,
                OUTLINE_SYSTEM_PROMPT,
                request_head + material_block + OUTLINE_SINGLE_PROMPT + parts[0],
                log,
            )
        else:
            topic_candidates = []
            for index, part in enumerate(parts):
                log(f"分析课程结构 {index + 1}/{len(parts)}")
                candidate = _outline_json_completion(
                    config,
                    OUTLINE_SYSTEM_PROMPT,
                    request_head + material_block + OUTLINE_MAP_PROMPT + part,
                    log,
                )
                topic_candidates.append(json.dumps(candidate, ensure_ascii=False))
            log("合并课程章节")
            raw = _outline_json_completion(
                config,
                OUTLINE_SYSTEM_PROMPT,
                request_head
                + material_block
                + OUTLINE_REDUCE_PROMPT
                + "\n\n---\n\n".join(topic_candidates),
                log,
            )
        outline = _normalize_outline(raw, title, duration, transcript)
        log(
            "课程主线已整理："
            + (outline.get("course_topic") or outline.get("course_title") or title)
        )
        return outline
    except Exception as exc:
        log(f"课程结构分析失败，改用本地规则：{exc}")
        return fallback_outline(title, duration, transcript)


def fallback_notes(
    title: str,
    duration: float,
    transcript: list[dict],
    frames: list[dict],
    outline: dict,
) -> str:
    lines = [
        f"# {outline.get('course_title') or title}",
        "",
        f"> {outline.get('overview') or outline.get('course_topic') or '课程内容整理'}",
        "",
        "## 课程脉络",
        "",
    ]
    for chapter in outline.get("chapters") or []:
        lines.extend(
            [
                f"## [{chapter.get('timestamp')}] {chapter.get('title')}",
                "",
                str(chapter.get("summary") or "本章节暂无可用摘要。").strip(),
                "",
            ]
        )
        for point in chapter.get("key_points") or []:
            lines.append(f"- {point}")
        if chapter.get("key_points"):
            lines.append("")
    if frames:
        lines.extend(["## 关键画面", ""])
        for frame in frames[:8]:
            description = str(frame.get("description") or "").strip()
            if description:
                lines.append(f"- [{fmt_ts(frame.get('time'))}] {description}")
        lines.append("")
    lines.extend(
        [
            "## 说明",
            "",
            (
                f"当前为本地结构整理结果，共 {len(transcript)} 个转写片段、"
                f"{len(frames)} 个画面描述。配置云端模型 API 后可生成更完整的精炼讲义。"
            ),
            "",
        ]
    )
    return "\n".join(lines)


def _clean_markdown_response(text: str, title: str) -> str:
    markdown = str(text or "").strip()
    markdown = re.sub(r"^```(?:markdown|md)?\s*", "", markdown, flags=re.IGNORECASE)
    markdown = re.sub(r"\s*```$", "", markdown)
    if not re.match(r"^#\s+\S", markdown):
        markdown = f"# {title}\n\n{markdown}"
    return markdown.strip()


def _limit_note_timestamps(markdown: str, max_keep: int) -> str:
    pattern = re.compile(r"\[(?:\d{1,2}:)?\d{1,2}:\d{2}(?:-\d{1,2}:\d{2})?\]")
    matches = list(pattern.finditer(markdown))
    if len(matches) <= max_keep:
        return markdown

    keep = set()
    for index, match in enumerate(matches):
        line_start = markdown.rfind("\n", 0, match.start()) + 1
        line = markdown[line_start : match.start()].lstrip()
        if line.startswith("## ") and len(keep) < max_keep:
            keep.add(index)
    for index in range(len(matches)):
        if len(keep) >= max_keep:
            break
        keep.add(index)

    pieces = []
    cursor = 0
    for index, match in enumerate(matches):
        pieces.append(markdown[cursor : match.start()])
        if index in keep:
            pieces.append(match.group(0))
        cursor = match.end()
    pieces.append(markdown[cursor:])
    return re.sub(r"[ \t]{2,}", " ", "".join(pieces))


def _chapter_material(
    chapter: dict,
    transcript: list[dict],
    frames: list[dict],
    config: dict | None = None,
) -> str:
    start = float(chapter.get("offset") or 0)
    end = float(chapter.get("end") or start)
    entries = []
    for segment in transcript:
        offset = float(segment.get("offset") or 0)
        if start <= offset < end:
            entries.append(
                f"[{fmt_ts(offset)}] {str(segment.get('text') or '').strip()}"
            )
    for frame in frames:
        offset = float(frame.get("time") or 0)
        description = str(frame.get("description") or "").strip()
        if description and start <= offset < end:
            entries.append(f"[{fmt_ts(offset)}] 画面：{description}")
    playback = [
        frame
        for frame in frames
        if is_playback_frame(frame) and start <= float(frame.get("time") or 0) < end
    ]
    if playback:
        if _video_playback_policy(config) == "focus":
            entries.append(
                "提示：本段时间内老师播放了视频/动画片段（画面已标注【播放视频】），"
                "其内容是本课的重要教学素材，请把其中的关键信息整理进讲义正文。"
            )
        else:
            entries.append(
                "提示：本段时间内老师播放了视频/动画片段（画面已标注【播放视频】），"
                "请在讲义中注明播放时间段并简要概括其内容，作为辅助信息整理。"
            )
    return "\n".join(entries)


def _clean_chapter_body(text: str) -> str:
    body = str(text or "").strip()
    body = re.sub(r"^```(?:markdown|md)?\s*", "", body, flags=re.IGNORECASE)
    body = re.sub(r"\s*```$", "", body)
    body = "\n".join(
        line
        for line in body.splitlines()
        if not re.match(r"^#{1,2}\s+", line.strip())
    )
    return body.strip()


def _normalize_math_markup(text: str) -> str:
    value = str(text or "")
    replacements = {
        r"\operatorname{arccot}": "arccot",
        r"\arcsin": "arcsin",
        r"\arccos": "arccos",
        r"\arctan": "arctan",
        r"\mathbb{R}": "ℝ",
        r"\infty": "∞",
        r"\times": "×",
        r"\cdot": "·",
        r"\leq": "≤",
        r"\geq": "≥",
        r"\neq": "≠",
        r"\in": "∈",
        r"\pi": "π",
        r"\mu": "μ",
        r"\theta": "θ",
        r"\sin": "sin",
        r"\cos": "cos",
        r"\tan": "tan",
        r"\cot": "cot",
        r"\sec": "sec",
        r"\csc": "csc",
        r"\ln": "ln",
        r"\log": "log",
        r"\left": "",
        r"\right": "",
    }
    for source, target in replacements.items():
        value = value.replace(source, target)
    value = re.sub(
        r"\\frac\{([^{}]+)\}\{([^{}]+)\}",
        lambda match: f"{match.group(1)}/{match.group(2)}",
        value,
    )
    value = re.sub(
        r"\\frac(\d)(\d)",
        lambda match: f"{match.group(1)}/{match.group(2)}",
        value,
    )
    value = value.replace(r"\(", "").replace(r"\)", "")
    value = value.replace(r"\[", "").replace(r"\]", "")
    return value.replace("$", "")


def _chapter_body_incomplete(body: str) -> bool:
    compact = body.strip()
    if len(compact) < 120:
        return True
    return compact[-1] not in "。！？；：.!?|）)"


def _fallback_chapter_body(chapter: dict) -> str:
    lines = [str(chapter.get("summary") or "本章节暂无可用摘要。").strip(), ""]
    points = chapter.get("key_points") or []
    if points:
        lines.extend(["### 关键点", ""])
        lines.extend(f"- {point}" for point in points)
        lines.append("")
    return "\n".join(lines).strip()


def _generate_chapter_part(
    chapter: dict,
    material: str,
    outline: dict,
    config: dict,
    materials_text: str = "",
) -> str:
    chapter_query = " ".join(
        [
            str(chapter.get("title") or ""),
            str(chapter.get("summary") or ""),
            " ".join(str(point) for point in chapter.get("key_points") or []),
        ]
    )
    reference_material = _material_excerpt(
        materials_text,
        chapter_query,
        max_chars=6_000,
    )
    reference_block = ""
    if reference_material:
        reference_block = (
            "\n\n相关学习资料（用于补充术语、定义和公式，"
            "不要据此编造课堂时间戳）：\n"
            + reference_material
        )
    context = (
        f"课程标题：{outline.get('course_title') or ''}\n"
        f"课程主线：{outline.get('course_topic') or outline.get('overview') or ''}\n"
        f"本章标题：{chapter.get('title') or ''}\n"
        f"本章摘要：{chapter.get('summary') or ''}\n"
        f"本段范围：{fmt_ts(chapter.get('offset'))} - {fmt_ts(chapter.get('end'))}\n"
        f"本章关键点：{json.dumps(chapter.get('key_points') or [], ensure_ascii=False)}\n\n"
        "本段课堂材料：\n"
        + material
        + reference_block
    )
    last_body = ""
    for attempt in range(2):
        retry_note = ""
        if attempt:
            retry_note = (
                "\n\n上一版输出被截断或过短。请更紧凑地重写本段，"
                "优先保留定义、公式、例题和易错点，确保结尾完整。"
            )
        response = llm_chat(
            config,
            [
                {"role": "system", "content": NOTES_SYSTEM_PROMPT},
                {
                    "role": "user",
                    "content": CHAPTER_NOTES_PROMPT + retry_note + context,
                },
            ],
            max_tokens=6000 if attempt else 4500,
        )
        body = _clean_chapter_body(response)
        last_body = body
        if not _chapter_body_incomplete(body):
            return body
    raise RuntimeError(f"章节内容不完整，末尾为：{last_body[-40:]}")


def _generate_chapter_body(
    chapter: dict,
    transcript: list[dict],
    frames: list[dict],
    outline: dict,
    config: dict,
    materials_text: str = "",
) -> str:
    material = _chapter_material(chapter, transcript, frames, config)
    if not material:
        return _fallback_chapter_body(chapter)

    start = float(chapter.get("offset") or 0)
    end = float(chapter.get("end") or start)
    duration = end - start
    if duration <= 480:
        return _generate_chapter_part(
            chapter,
            material,
            outline,
            config,
            materials_text=materials_text,
        )

    part_seconds = 360.0
    part_bodies = []
    part_start = start
    while part_start < end:
        part_end = min(end, part_start + part_seconds)
        part_chapter = dict(chapter)
        part_chapter["offset"] = part_start
        part_chapter["end"] = part_end
        part_material = _chapter_material(part_chapter, transcript, frames, config)
        if part_material:
            try:
                part_bodies.append(
                    _generate_chapter_part(
                        part_chapter,
                        part_material,
                        outline,
                        config,
                        materials_text=materials_text,
                    )
                )
            except Exception:
                part_bodies.append(_fallback_chapter_body(part_chapter))
        part_start = part_end
    return "\n\n".join(body for body in part_bodies if body).strip()


def _fallback_self_tests(outline: dict) -> str:
    questions = []
    for chapter in (outline.get("chapters") or [])[:5]:
        questions.append(
            f"{len(questions) + 1}. 请用自己的话说明「{chapter.get('title')}」"
            "的核心内容，并举一个应用或例子。"
        )
    return "\n".join(questions) or "1. 请概括本课的知识主线，并说明各部分之间的联系。"


def _generate_self_tests(
    outline: dict,
    config: dict,
    log: Callable[[str], None],
) -> str:
    compact_outline = {
        "course_title": outline.get("course_title", ""),
        "course_topic": outline.get("course_topic", ""),
        "learning_goals": outline.get("learning_goals", []),
        "chapters": [
            {
                "title": chapter.get("title", ""),
                "summary": chapter.get("summary", ""),
                "key_points": chapter.get("key_points", []),
            }
            for chapter in outline.get("chapters") or []
        ],
    }
    last_error = None
    for attempt in range(2):
        try:
            retry_note = ""
            if attempt:
                retry_note = "\n\n请严格使用“1. 2. 3.”编号，不要输出其他内容。"
            response = llm_chat(
                config,
                [
                    {"role": "system", "content": NOTES_SYSTEM_PROMPT},
                    {
                        "role": "user",
                        "content": SELF_TEST_PROMPT
                        + retry_note
                        + json.dumps(compact_outline, ensure_ascii=False, indent=2),
                    },
                ],
                max_tokens=1400,
            )
            tests = _clean_chapter_body(response)
            tests = re.sub(r"(?m)^\s*(\d+)[．)、]\s*", r"\1. ", tests)
            numbered = re.findall(r"(?m)^\s*\d+[.．、)]\s+", tests)
            if len(tests) >= 80 and len(numbered) >= 3:
                return tests
            raise RuntimeError("自测题格式无效")
        except Exception as exc:
            last_error = exc
    log(f"自测题生成失败，使用基础题：{last_error}")
    return _fallback_self_tests(outline)


def _assemble_semantic_notes(
    title: str,
    outline: dict,
    chapter_bodies: list[str],
    self_tests: str,
) -> str:
    course_title = outline.get("course_title") or title
    overview = outline.get("overview") or outline.get("course_topic") or ""
    chapters = outline.get("chapters") or []
    lines = [f"# {course_title}", ""]
    if overview:
        lines.extend([f"> 导读：{overview}", ""])

    goals = outline.get("learning_goals") or []
    if goals:
        lines.extend(["## 学习目标", ""])
        lines.extend(f"- {goal}" for goal in goals)
        lines.append("")

    lines.extend(["## 课程脉络", ""])
    for chapter in chapters:
        lines.append(
            f"- **{chapter.get('title')}**："
            f"{chapter.get('summary') or ''}"
        )
    lines.append("")

    for index, chapter in enumerate(chapters):
        lines.extend(
            [
                f"## [{chapter.get('timestamp')}] {chapter.get('title')}",
                "",
                chapter_bodies[index].strip(),
                "",
            ]
        )

    key_points = []
    for chapter in chapters:
        for point in chapter.get("key_points") or []:
            if point not in key_points:
                key_points.append(point)
    if key_points:
        lines.extend(["## 重点与关键结论", ""])
        lines.extend(f"- {point}" for point in key_points)
        lines.append("")

    if self_tests.strip():
        lines.extend(["## 自测题", "", self_tests.strip(), ""])
    return "\n".join(lines).strip()


def generate_notes(
    workdir: str,
    title: str,
    duration: float,
    transcript: list[dict],
    frames: list[dict],
    outline: dict,
    config: dict,
    log: Callable[[str], None],
    include_self_test: bool = False,
    materials_text: str = "",
) -> str:
    if not has_model_config(config):
        log("未配置可用模型，使用课程大纲整理笔记")
        markdown = fallback_notes(title, duration, transcript, frames, outline)
    else:
        chapters = outline.get("chapters") or []
        if not chapters:
            markdown = fallback_notes(title, duration, transcript, frames, outline)
        else:
            log(f"AI 正在按 {len(chapters)} 个章节生成精炼讲义")
            chapter_bodies = [""] * len(chapters)
            workers = min(2, len(chapters))
            with ThreadPoolExecutor(max_workers=workers) as executor:
                futures = {
                    executor.submit(
                        _generate_chapter_body,
                        chapter,
                        transcript,
                        frames,
                        outline,
                        config,
                        materials_text,
                    ): index
                    for index, chapter in enumerate(chapters)
                }
                for future in as_completed(futures):
                    index = futures[future]
                    chapter = chapters[index]
                    try:
                        chapter_bodies[index] = future.result()
                    except Exception as exc:
                        log(
                            f"章节「{chapter.get('title')}」生成失败，使用大纲内容：{exc}"
                        )
                        chapter_bodies[index] = _fallback_chapter_body(chapter)
                    log(f"已完成章节 {index + 1}/{len(chapters)}")
            self_tests = ""
            if include_self_test:
                self_tests = _generate_self_tests(outline, config, log)
            markdown = _assemble_semantic_notes(
                title,
                outline,
                chapter_bodies,
                self_tests,
            )

    markdown = _clean_markdown_response(markdown, title)
    markdown = _normalize_math_markup(markdown)
    max_timestamps = max(3, min(10, len(outline.get("chapters") or []) + 2))
    markdown = _limit_note_timestamps(markdown, max_timestamps)

    markdown_path = os.path.join(workdir, "handout.md")
    with open(markdown_path, "w", encoding="utf-8") as handle:
        handle.write(markdown + "\n")
    return markdown_path


PDF_CSS = """
@page { size: A4; margin: 18mm 16mm; }
* { box-sizing: border-box; }
body { font-family: "Microsoft YaHei", "PingFang SC", sans-serif;
       font-size: 10.5pt; line-height: 1.75; color: #24292f; margin: 0; }
h1 { font-size: 20pt; border-bottom: 2.5px solid #0b6b61; padding-bottom: 8px;
     color: #133b36; margin: 0 0 16px; }
h2 { font-size: 14.5pt; color: #133b36; border-left: 4px solid #0b6b61;
     padding-left: 10px; margin: 22px 0 10px; page-break-after: avoid; }
h3 { font-size: 12pt; color: #0b6b61; margin: 16px 0 8px; page-break-after: avoid; }
p { margin: 8px 0; text-align: justify; }
strong { color: #a95022; }
ul, ol { padding-left: 1.6em; margin: 8px 0; }
li { margin: 3px 0; }
blockquote { margin: 10px 0; padding: 8px 14px; background: #edf6f3;
             border-left: 4px solid #69a99f; color: #344943; }
code { font-family: Consolas, "Courier New", monospace; background: #f2f3f5;
       padding: 1px 5px; border-radius: 3px; font-size: 9.5pt; }
pre { background: #f6f8fa; border: 1px solid #e1e4e8; border-radius: 6px;
      padding: 10px 14px; overflow-x: auto; page-break-inside: avoid; }
pre code { background: none; padding: 0; }
table { border-collapse: collapse; width: 100%; margin: 12px 0;
        page-break-inside: avoid; }
th, td { border: 1px solid #c8cdd4; padding: 6px 10px; text-align: left; }
th { background: #edf5f2; color: #133b36; }
tr:nth-child(even) td { background: #fafbfc; }
"""


def markdown_to_html(markdown_text: str) -> str:
    import mistune

    renderer = mistune.create_markdown(escape=False, plugins=["table"])
    return renderer(markdown_text)


def make_pdf(workdir: str, title: str, log: Callable[[str], None]) -> str | None:
    markdown_path = os.path.join(workdir, "handout.md")
    if not os.path.exists(markdown_path):
        return None
    with open(markdown_path, "r", encoding="utf-8") as handle:
        markdown_text = handle.read()
    body = markdown_to_html(markdown_text)
    html = (
        "<!doctype html><html><head><meta charset='utf-8'>"
        f"<title>{title}</title><style>{PDF_CSS}</style></head>"
        f"<body>{body}</body></html>"
    )
    html_path = os.path.join(workdir, "handout.html")
    with open(html_path, "w", encoding="utf-8") as handle:
        handle.write(html)

    edge_candidates = [
        r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
    ]
    edge = next((path for path in edge_candidates if os.path.exists(path)), None)
    if not edge:
        log("未找到 Edge，PDF 已跳过，讲义 HTML 已生成")
        return None

    pdf_path = os.path.join(workdir, "handout.pdf")
    result = subprocess.run(
        [
            edge,
            "--headless",
            "--disable-gpu",
            "--no-pdf-header-footer",
            "--virtual-time-budget=15000",
            "--print-to-pdf=" + pdf_path,
            "file:///" + html_path.replace("\\", "/"),
        ],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        timeout=120,
    )
    if os.path.exists(pdf_path) and os.path.getsize(pdf_path) > 1000:
        log("PDF 已生成")
        return pdf_path
    log("PDF 生成失败，但 Markdown 与 HTML 已保存")
    return None


def process_video(
    request: dict,
    progress: Callable[[int, str], None],
    log: Callable[[str], None],
    *,
    config: dict | None = None,
    output_root: str | None = None,
    on_workdir: Callable[[str], None] | None = None,
    on_video_ready: Callable[[str, float], None] | None = None,
    on_preview_ready: Callable[[dict], None] | None = None,
    cancel_event: threading.Event | None = None,
) -> dict:
    _raise_if_cancelled(cancel_event)
    config = config or load_config()
    source = str(request.get("source") or "").strip()
    if not source:
        raise ValueError("没有选择视频")
    materials_text = str(request.get("materials_text") or "").strip()

    title = str(request.get("title") or "").strip()
    media = None
    if tongji.is_tongji_look_url(source):
        progress(2, "解析同济录课")
        media = tongji.resolve_media(source)
        if title in ("", "远程录播课程", "录播课程"):
            title = media["title"]
    if not title:
        title = os.path.splitext(os.path.basename(source))[0] if not is_url(source) else "录播课程"
    title = sanitize_name(title)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    workdir = os.path.join(output_root or OUTPUT_DIR, f"{stamp}_{title}")
    os.makedirs(workdir, exist_ok=True)
    if on_workdir:
        on_workdir(workdir)
    if materials_text:
        with open(
            os.path.join(workdir, "materials_context.txt"),
            "w",
            encoding="utf-8",
        ) as handle:
            handle.write(materials_text + "\n")
        log(f"已载入 {len(materials_text)} 字学习资料，将辅助理解课程")

    progress(3, "准备视频")
    log("任务工作区已创建")
    if is_url(source) and on_preview_ready:
        try:
            preview = media or resolve_preview_streams(source, log, cancel_event)
            preview = _finalize_preview(preview, source)
            _raise_if_cancelled(cancel_event)
            if preview:
                on_preview_ready(preview)
                log("边下载边看已就绪，后台继续下载完整视频")
        except JobCancelled:
            raise
        except Exception as exc:
            log(f"预览流解析失败，仍会继续下载完整视频：{exc}")
    if media:
        video_path = acquire_source(source, workdir, log, cancel_event, tongji_media=media)
        _validate_tongji_video(video_path)
    else:
        video_path = acquire_source(source, workdir, log, cancel_event)
    _raise_if_cancelled(cancel_event)
    duration = probe_duration(video_path)
    progress(8, "视频已载入")
    log(f"视频时长：{fmt_ts(duration)}")
    if on_video_ready:
        on_video_ready(video_path, duration)

    chunk_seconds = max(
        60,
        int(
            config.get(
                "live_chunk_seconds",
                int(config.get("chunk_minutes", 10)) * 60,
            )
        ),
    )
    chunks = split_audio(video_path, workdir, chunk_seconds, log, cancel_event)
    _raise_if_cancelled(cancel_event)
    progress(15, "音频已提取")

    def publish_partial(raw_segments: list[dict], completed: int, total: int) -> None:
        partial = write_transcript(workdir, title, raw_segments)
        write_live_handout(workdir, title, duration, partial)
        value = 15 + int(33 * completed / max(1, total))
        progress(value, f"已生成 {completed}/{total} 个转写片段")
        log(f"时间轴已更新：{len(partial)} 个片段")

    engine = request.get("engine") or config["asr"].get("engine", "local")
    with ASR_LOCK:
        _raise_if_cancelled(cancel_event)
        if engine == "cloud":
            raw_segments = transcribe_cloud(
                chunks,
                config["asr"]["cloud"],
                chunk_seconds,
                log,
                on_partial=publish_partial,
                cancel_event=cancel_event,
            )
        else:
            raw_segments = transcribe_local(
                chunks,
                config["asr"]["local"],
                chunk_seconds,
                log,
                on_partial=publish_partial,
                cancel_event=cancel_event,
            )
    _raise_if_cancelled(cancel_event)
    progress(48, "语音转写完成")

    transcript = write_transcript(workdir, title, raw_segments)
    _raise_if_cancelled(cancel_event)
    log(f"已生成 {len(transcript)} 个转写片段，开始分析课程主线")
    progress(50, "AI 正在理解课程主线")
    outline = build_course_outline(
        title,
        duration,
        transcript,
        [],
        config["llm"],
        log,
        materials_text=materials_text,
    )
    _raise_if_cancelled(cancel_event)
    chapters = write_semantic_timeline(workdir, outline)
    write_outline_handout(workdir, outline)
    progress(58, f"课程结构已整理为 {len(chapters)} 个章节")
    log(f"章节时间轴已生成：{len(chapters)} 个章节")

    frames = []
    _raise_if_cancelled(cancel_event)
    if config["vision"].get("enabled", True):
        try:
            from vision import analyze_video_frames

            vision_config = unified_vision_config(config)
            frames = analyze_video_frames(
                video_path,
                workdir,
                vision_config,
                duration,
                progress=lambda ratio, message: progress(
                    58 + int(ratio * 17), message
                ),
                log=log,
                chapters=chapters,
            )
            _raise_if_cancelled(cancel_event)
        except JobCancelled:
            raise
        except Exception as exc:
            log(f"画面理解已跳过：{exc}")
    progress(76, "画面分析完成")

    _raise_if_cancelled(cancel_event)
    sample_interval = int(config["vision"].get("sample_interval", 90))
    video_segments = build_video_segments(frames, sample_interval)
    if video_segments:
        with open(
            os.path.join(workdir, "video_segments.json"), "w", encoding="utf-8"
        ) as handle:
            json.dump(video_segments, handle, ensure_ascii=False, indent=2)
        log(
            "检测到 %d 个课堂播放视频片段：%s"
            % (
                len(video_segments),
                "、".join(seg["timestamp"] for seg in video_segments),
            )
        )
        if _video_playback_policy(config) == "skip":
            frames = [
                frame for frame in frames if not is_playback_frame(frame)
            ]
            log("video_playback=skip：播放视频片段不进入讲义")

    handout_path = generate_notes(
        workdir,
        title,
        duration,
        transcript,
        frames,
        outline,
        config["llm"],
        log,
        include_self_test=bool(
            (config.get("handout") or {}).get("self_test", False)
        ),
        materials_text=materials_text,
    )
    _raise_if_cancelled(cancel_event)
    progress(90, "讲义已生成")
    _raise_if_cancelled(cancel_event)
    pdf_path = make_pdf(workdir, title, log)
    progress(100, "全部完成")

    metadata = {
        "title": title,
        "source": source,
        "video_path": video_path,
        "duration": duration,
        "workdir": workdir,
        "handout_path": handout_path,
        "pdf_path": pdf_path,
        "completed_at": datetime.now().isoformat(timespec="seconds"),
    }
    with open(os.path.join(workdir, "job.json"), "w", encoding="utf-8") as handle:
        json.dump(metadata, handle, ensure_ascii=False, indent=2)
    return metadata


def load_workdir_json(workdir: str | None, filename: str, default):
    if not workdir:
        return default
    path = os.path.join(workdir, filename)
    if not os.path.exists(path):
        return default
    try:
        with open(path, "r", encoding="utf-8") as handle:
            return json.load(handle)
    except (OSError, json.JSONDecodeError):
        return default


def timeline_payload(workdir: str | None) -> dict:
    semantic = load_workdir_json(workdir, "timeline.json", None)
    if isinstance(semantic, dict):
        chapters = semantic.get("chapters")
        if isinstance(chapters, list) and chapters:
            return {
                "mode": "chapters",
                "course_title": semantic.get("course_title", ""),
                "course_topic": semantic.get("course_topic", ""),
                "segments": chapters,
                "video_segments": load_workdir_json(
                    workdir, "video_segments.json", []
                ),
            }
    return {"mode": "pending", "segments": []}


def note_payload(workdir: str | None) -> dict:
    if not workdir:
        return {
            "ready": False,
            "phase": "empty",
            "html": "",
            "markdown": "",
            "pdf_ready": False,
        }
    markdown_path = os.path.join(workdir, "handout.md")
    if not os.path.exists(markdown_path):
        return {
            "ready": False,
            "phase": "empty",
            "html": "",
            "markdown": "",
            "pdf_ready": False,
        }
    with open(markdown_path, "r", encoding="utf-8") as handle:
        markdown_text = handle.read()
    semantic = load_workdir_json(workdir, "timeline.json", None)
    has_timeline = (
        isinstance(semantic, dict)
        and isinstance(semantic.get("chapters"), list)
        and bool(semantic.get("chapters"))
    )
    is_live = (
        "## 最近识别内容" in markdown_text
        or "AI 正在识别课程内容" in markdown_text
        or ("## 当前进度" in markdown_text and "已识别内容" in markdown_text)
    )
    if is_live:
        # Older live handouts embedded raw transcript excerpts. Strip them even
        # when the workdir was created before the live format was simplified.
        markdown_text = re.split(
            r"(?m)^##\s+最近识别内容\s*$", markdown_text, maxsplit=1
        )[0].rstrip()
        markdown_text = markdown_text.replace("## 当前进度", "## 处理进度")
        markdown_text = markdown_text.replace(
            "> AI 正在识别课程内容。转写完成后会先梳理课程主线，再生成章节时间轴和精炼讲义。",
            "> AI 正在处理课程内容。完成语音转写后会先梳理课程主线，再生成章节时间轴和精炼讲义。",
        )
        markdown_text = markdown_text.replace("- 已识别内容：", "- 已完成语音转写：")
        phase = "processing"
    elif (
        os.path.exists(os.path.join(workdir, "job.json"))
        or "## 自测题" in markdown_text
        or "## 重点与关键结论" in markdown_text
    ):
        phase = "complete"
    elif has_timeline:
        phase = "outline"
    else:
        phase = "complete"
    return {
        "ready": True,
        "phase": phase,
        "html": markdown_to_html(markdown_text),
        "markdown": markdown_text,
        "pdf_ready": os.path.exists(os.path.join(workdir, "handout.pdf")),
    }


def _relevant_segments(
    workdir: str | None, timestamp: float | None, question: str
) -> list[dict]:
    segments = load_workdir_json(workdir, "transcript_segments.json", [])
    if not segments:
        return []
    if timestamp is not None:
        nearby = [
            segment
            for segment in segments
            if abs(float(segment.get("offset") or 0) - timestamp) <= 120
        ]
        if nearby:
            return nearby[:8]
    keywords = [
        token
        for token in re.split(r"[\s，。！？、；：,.!?;:]+", question)
        if len(token) >= 2
    ]
    ranked = []
    for segment in segments:
        text = str(segment.get("text") or "")
        score = sum(1 for keyword in keywords if keyword in text)
        if score:
            ranked.append((score, segment))
    ranked.sort(key=lambda item: item[0], reverse=True)
    return [item[1] for item in ranked[:6]] or segments[:4]


def answer_question(
    workdir: str | None,
    question: str,
    timestamp: float | None,
    *,
    config: dict | None = None,
    materials_text: str = "",
) -> str:
    question = question.strip()
    if not question:
        raise ValueError("问题不能为空")
    config = config or load_config()
    segments = _relevant_segments(workdir, timestamp, question)
    frames = load_workdir_json(workdir, "frames.json", [])
    nearby_frames = [
        frame
        for frame in frames
        if timestamp is None
        or abs(float(frame.get("time") or 0) - timestamp) <= 150
    ][:4]

    context_lines = []
    for segment in segments:
        context_lines.append(
            f"[{fmt_ts(segment.get('offset'))}] {segment.get('text', '')}"
        )
    for frame in nearby_frames:
        context_lines.append(
            f"[{fmt_ts(frame.get('time'))}] 画面：{frame.get('description', '')}"
        )
    material_excerpt = _material_excerpt(
        materials_text,
        question,
        max_chars=10_000,
    )
    if material_excerpt:
        context_lines.append("学习资料：\n" + material_excerpt)
    context = "\n".join(context_lines)

    if has_model_config(config["llm"]) and context:
        try:
            return llm_chat(
                config["llm"],
                [
                    {
                        "role": "system",
                        "content": (
                            "你是课程笔记助教。根据给定的课堂转写、画面描述和"
                            "用户上传的学习资料回答。引用课堂内容时使用相关时间戳；"
                            "引用学习资料时说明来自资料；如果材料不足，要明确说明。"
                            "不要编造视频中没有出现的时间戳。回答使用中文。"
                        ),
                    },
                    {
                        "role": "user",
                        "content": f"可用学习上下文：\n{context}\n\n问题：{question}",
                    },
                ],
                max_tokens=1800,
                timeout=180,
            )
        except Exception:
            pass

    if not context:
        return "当前课程还没有可用的转写或学习资料，请先生成笔记或上传资料。"
    first = segments[0] if segments else None
    if not segments:
        frame_text = " ".join(
            str(frame.get("description") or "").strip()
            for frame in nearby_frames
            if str(frame.get("description") or "").strip()
        )
        if frame_text:
            return "根据当前关键画面：" + frame_text[:900]
        if material_excerpt:
            return "根据上传的学习资料：" + material_excerpt[:1200]
        return "当前课程还没有可用的转写或学习资料，请先生成笔记或上传资料。"
    prefix = f"根据 {fmt_ts(first.get('offset'))} 附近的转写，" if first else "根据当前转写，"
    body = " ".join(str(segment.get("text") or "").strip() for segment in segments[:3])
    return prefix + body[:900]
