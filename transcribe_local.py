# -*- coding: utf-8 -*-
"""transcribe_local.py — 由 l2h.py 在内嵌 Python 3.11 环境下调用的本地转写脚本。
用法: python transcribe_local.py --chunks a.mp3 b.mp3 --model small --language zh --out out.json
输出: JSON 数组 [{"chunk": 分片序号, "start": 秒, "end": 秒, "text": "..."}]
"""
import argparse
import gc
import json
import os
import sys

os.environ.setdefault("HF_ENDPOINT", "https://hf-mirror.com")  # 国内镜像下载模型
_DLL_HANDLES = []


def _register_nvidia_dlls():
    if os.name != "nt":
        return
    directories = []
    for base in sys.path:
        nvidia_root = os.path.join(base, "nvidia")
        if not os.path.isdir(nvidia_root):
            continue
        for relative in (
            os.path.join("cuda_runtime", "bin"),
            os.path.join("cublas", "bin"),
            os.path.join("cudnn", "bin"),
        ):
            directory = os.path.join(nvidia_root, relative)
            if os.path.isdir(directory):
                directories.append(directory)
    if not directories:
        return
    os.environ["PATH"] = os.pathsep.join(directories + [os.environ.get("PATH", "")])
    if hasattr(os, "add_dll_directory"):
        _DLL_HANDLES.extend(os.add_dll_directory(path) for path in directories)


def _write_results(path, results):
    temp_path = path + ".tmp"
    with open(temp_path, "w", encoding="utf-8") as handle:
        json.dump(results, handle, ensure_ascii=False)
    os.replace(temp_path, path)


def _device_candidates(requested):
    if requested == "cuda":
        return [("cuda", "float16")]
    if requested == "cpu":
        return [("cpu", "int8")]

    try:
        import ctranslate2

        if ctranslate2.get_cuda_device_count() > 0:
            return [("cuda", "float16"), ("cpu", "int8")]
    except Exception as exc:
        print("CUDA 检测失败，将使用 CPU：%s" % exc, flush=True)
    return [("cpu", "int8")]


def _transcribe_chunks(model, args, chunk_seconds, results):
    for i, path in enumerate(args.chunks):
        print("转写分片 %d/%d: %s" % (i + 1, len(args.chunks), os.path.basename(path)), flush=True)
        segments, _ = model.transcribe(
            path,
            language=args.language,
            vad_filter=True,
            beam_size=args.beam_size,
            initial_prompt="以下是简体中文普通话的课程录音讲义。",
        )
        for seg in segments:
            results.append(
                {
                    "chunk": i,
                    "start": i * chunk_seconds + seg.start,
                    "end": i * chunk_seconds + seg.end,
                    "text": seg.text,
                }
            )
        _write_results(args.out, results)
        print("PARTIAL %d/%d" % (i + 1, len(args.chunks)), flush=True)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--chunks", nargs="+", required=True)
    ap.add_argument("--model", default="small")
    ap.add_argument("--language", default="zh")
    ap.add_argument("--chunk-seconds", type=int, default=600)
    ap.add_argument("--device", choices=("auto", "cuda", "cpu"), default="auto")
    ap.add_argument("--beam-size", type=int, default=3)
    ap.add_argument("--out", required=True)
    args = ap.parse_args()

    _register_nvidia_dlls()
    from faster_whisper import WhisperModel
    # 相对路径按脚本所在目录（项目根）解析，便于打包后跨机器使用
    model_path = args.model
    if not os.path.isabs(model_path):
        model_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), model_path)

    chunk_seconds = args.chunk_seconds
    candidates = _device_candidates(args.device)
    last_error = None
    for device, compute_type in candidates:
        model = None
        try:
            print(
                "加载模型 %s（%s / %s）..." % (model_path, device, compute_type),
                flush=True,
            )
            model = WhisperModel(model_path, device=device, compute_type=compute_type)
            results = []
            _transcribe_chunks(model, args, chunk_seconds, results)
            break
        except Exception as exc:
            last_error = exc
            if device == "cuda" and len(candidates) > 1:
                print("CUDA 推理不可用，自动回退 CPU：%s" % exc, flush=True)
                continue
            raise
        finally:
            del model
            gc.collect()
    else:
        raise RuntimeError("本地语音转写失败：%s" % last_error)

    print("完成，共 %d 个片段 -> %s" % (len(results), args.out), flush=True)


if __name__ == "__main__":
    main()
