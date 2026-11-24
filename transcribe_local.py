# -*- coding: utf-8 -*-
"""transcribe_local.py — 由 l2h.py 在内嵌 Python 3.11 环境下调用的本地转写脚本。
用法: python transcribe_local.py --chunks a.mp3 b.mp3 --model small --language zh --out out.json
输出: JSON 数组 [{"chunk": 分片序号, "start": 秒, "end": 秒, "text": "..."}]
"""
import argparse
import json
import os
import sys

os.environ.setdefault("HF_ENDPOINT", "https://hf-mirror.com")  # 国内镜像下载模型


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--chunks", nargs="+", required=True)
    ap.add_argument("--model", default="small")
    ap.add_argument("--language", default="zh")
    ap.add_argument("--hotwords", default="",
                    help="领域热词，逗号分隔，可显著提高专业术语识别准确度")
    ap.add_argument("--out", required=True)
    args = ap.parse_args()

    from faster_whisper import WhisperModel
    # 相对路径按脚本所在目录（项目根）解析，便于打包后跨机器使用
    model_path = args.model
    if not os.path.isabs(model_path):
        model_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), model_path)
    print("加载模型 %s（首次运行会自动下载，请耐心等待）..." % model_path, flush=True)
    model = WhisperModel(model_path, device="cpu", compute_type="int8")

    chunk_seconds = 600  # 与 l2h.py 的切片时长保持一致
    # 引导模型输出规范简体中文+标点，并可注入领域热词提升专业术语准确度
    initial_prompt = "以下是普通话课程录音的逐字稿，请输出带标点的简体中文。"
    hotwords = args.hotwords.strip()
    if hotwords:
        initial_prompt += "课程涉及以下术语：" + hotwords + "。"
    results = []
    for i, path in enumerate(args.chunks):
        print("转写分片 %d/%d: %s" % (i + 1, len(args.chunks), os.path.basename(path)), flush=True)
        segments, info = model.transcribe(
            path, language=args.language,
            vad_filter=True,
            vad_parameters={"min_silence_duration_ms": 500, "speech_pad_ms": 400},
            beam_size=5,
            # 长课程音频下关闭上下文延续，可避免重复/幻觉文本循环
            condition_on_previous_text=False,
            hotwords=hotwords or None,
            initial_prompt=initial_prompt)
        for seg in segments:
            results.append({
                "chunk": i,
                "start": i * chunk_seconds + seg.start,
                "end": i * chunk_seconds + seg.end,
                "text": seg.text,
            })
    with open(args.out, "w", encoding="utf-8") as f:
        json.dump(results, f, ensure_ascii=False)
    print("完成，共 %d 个片段 -> %s" % (len(results), args.out), flush=True)


if __name__ == "__main__":
    main()
