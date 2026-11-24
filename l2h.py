# -*- coding: utf-8 -*-
"""l2h.py — 录播课转讲义工具
流程: 获取视频(URL/本地) -> 提取音频切片 -> 语音转写 -> AI 生成讲义 -> 排版 PDF
用法:
  python l2h.py run <url或本地视频路径> [--name 课程名] [--engine cloud|local] [--from <分钟>] [--to <分钟>]
  python l2h.py transcribe <视频文件> [--engine cloud|local]
  python l2h.py generate <transcript.md> [--name 课程名]
  python l2h.py pdf <handout.md>
  python l2h.py setup-local        # 安装本地 faster-whisper 引擎(内嵌 Python 3.11)
"""
import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import time
from datetime import datetime

PY37 = sys.version_info[0] == 3 and sys.version_info[1] == 7
ROOT = os.path.dirname(os.path.abspath(__file__))
LIB = os.path.join(ROOT, "lib")
CONFIG_PATH = os.path.join(ROOT, "config.json")
OUTPUT_DIR = os.path.join(ROOT, "讲义输出")
CHUNK_SECONDS = 600          # 每个转写分片 10 分钟
ASR_MAX_RETRY = 3
LLM_MAX_RETRY = 3

DEFAULT_CONFIG = {
    "asr": {
        "cloud": {
            "base_url": "https://api.siliconflow.cn/v1",
            "api_key": "",
            "model": "FunAudioLLM/SenseVoiceSmall"
        },
        "local": {
            "model": "small",
            "language": "zh",
            "hotwords": ""
        }
    },
    "llm": {
        "base_url": "https://api.deepseek.com/v1",
        "api_key": "",
        "model": "deepseek-chat"
    },
    "chunk_minutes": 10
}


def log(msg):
    print("[%s] %s" % (datetime.now().strftime("%H:%M:%S"), msg))


def load_config():
    if not os.path.exists(CONFIG_PATH):
        with open(CONFIG_PATH, "w", encoding="utf-8") as f:
            json.dump(DEFAULT_CONFIG, f, ensure_ascii=False, indent=2)
        log("已生成配置文件 config.json，请先填入 api_key 后重试。")
        sys.exit(1)
    with open(CONFIG_PATH, "r", encoding="utf-8") as f:
        cfg = json.load(f)
    return cfg


def ensure_lib():
    """把项目 lib 目录加入 sys.path（yt-dlp 等）。"""
    if os.path.isdir(LIB) and LIB not in sys.path:
        sys.path.insert(0, LIB)


def ffmpeg_exe():
    import imageio_ffmpeg
    return imageio_ffmpeg.get_ffmpeg_exe()


def sanitize_name(name):
    name = re.sub(r'[\\/:*?"<>|\r\n\t]', "_", name).strip(" ._")
    return name[:80] or "lecture"


def fmt_ts(seconds):
    m, s = divmod(int(seconds), 60)
    h, m = divmod(m, 60)
    return "%02d:%02d:%02d" % (h, m, s)


# ---------------------------------------------------------------- 阶段1: 获取视频
def is_url(s):
    return s.startswith("http://") or s.startswith("https://")


def acquire(source, workdir, name):
    """返回视频文件路径。URL 用 yt-dlp 下载，本地路径直接返回。"""
    if not is_url(source):
        if not os.path.exists(source):
            sys.exit("本地文件不存在: %s" % source)
        return os.path.abspath(source)
    ensure_lib()
    import yt_dlp
    outtmpl = os.path.join(workdir, "source.%(ext)s")
    opts = {
        "outtmpl": outtmpl,
        "format": "bestvideo[ext=mp4]+bestaudio[ext=m4a]/best[ext=mp4]/best",
        "merge_output_format": "mp4",
        "noplaylist": True,
        "quiet": True,
        "no_warnings": True,
    }
    log("正在用 yt-dlp 下载视频...")
    with yt_dlp.YoutubeDL(opts) as ydl:
        ydl.download([source])
    for fn in os.listdir(workdir):
        if fn.startswith("source."):
            path = os.path.join(workdir, fn)
            log("下载完成: %s (%.1f MB)" % (fn, os.path.getsize(path) / 1048576.0))
            return path
    sys.exit("下载失败：未找到输出文件")


# ---------------------------------------------------------------- 阶段2: 音频切片
def split_audio(video_path, workdir, chunk_seconds):
    """切片为 16kHz 单声道 mp3，返回 [文件路径列表]（按时间顺序）。"""
    import glob
    pattern = os.path.join(workdir, "chunk_*.mp3")
    for old in glob.glob(pattern):
        os.remove(old)
    template = os.path.join(workdir, "chunk_%03d.mp3")
    cmd = [
        ffmpeg_exe(), "-y", "-i", video_path, "-vn",
        "-ac", "1", "-ar", "16000", "-b:a", "48k",
        "-f", "segment", "-segment_time", str(chunk_seconds),
        "-reset_timestamps", "1", template,
    ]
    log("正在提取音频并按 %d 分钟切片..." % (chunk_seconds // 60))
    res = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if res.returncode != 0:
        sys.stderr.write(res.stderr.decode("utf-8", "ignore")[-2000:])
        sys.exit("ffmpeg 音频切片失败")
    chunks = sorted(glob.glob(pattern))
    if not chunks:
        sys.exit("音频切片为空，请检查视频文件是否含音轨")
    log("共 %d 个分片" % len(chunks))
    return chunks


# ---------------------------------------------------------------- 阶段3: 语音转写
def transcribe_cloud(chunks, asr_cfg):
    import requests
    base = asr_cfg["base_url"].rstrip("/")
    url = base + "/audio/transcriptions"
    headers = {"Authorization": "Bearer " + asr_cfg["api_key"]}
    texts = []
    for i, chunk in enumerate(chunks):
        offset = i * CHUNK_SECONDS
        data = {"model": asr_cfg["model"], "response_format": "json"}
        for attempt in range(1, ASR_MAX_RETRY + 1):
            try:
                with open(chunk, "rb") as f:
                    r = requests.post(url, headers=headers, data=data,
                                      files={"file": (os.path.basename(chunk), f, "audio/mpeg")},
                                      timeout=600)
                r.raise_for_status()
                text = (r.json().get("text") or "").strip()
                texts.append((offset, text))
                log("转写分片 %d/%d 完成（%s 起）" % (i + 1, len(chunks), fmt_ts(offset)))
                break
            except Exception as e:
                log("分片 %d 第 %d 次失败: %s" % (i + 1, attempt, e))
                if attempt == ASR_MAX_RETRY:
                    texts.append((offset, "[本分片转写失败]"))
                else:
                    time.sleep(5 * attempt)
    ok = [t for _, t in texts if t != "[本分片转写失败]"]
    if not ok:
        sys.exit("转写全部失败：请检查 asr.cloud.api_key 是否有效、网络是否可达")
    return texts


def transcribe_local(chunks, local_cfg):
    """调用 tools/python311 下的 faster-whisper 子进程。"""
    py = os.path.join(ROOT, "tools", "python311", "python.exe")
    script = os.path.join(ROOT, "transcribe_local.py")
    if not (os.path.exists(py) and os.path.exists(script)):
        sys.exit("本地引擎未安装，请先运行: python l2h.py setup-local")
    tmp_json = os.path.join(ROOT, "_local_transcript.json")
    if os.path.exists(tmp_json):
        os.remove(tmp_json)
    cmd = [py, script, "--chunks"] + chunks + ["--model", local_cfg.get("model", "small"),
                                              "--language", local_cfg.get("language", "zh"),
                                              "--hotwords", local_cfg.get("hotwords", ""),
                                              "--out", tmp_json]
    log("本地转写中（CPU 较慢，请耐心等待）...")
    res = subprocess.run(cmd, stdout=sys.stdout, stderr=sys.stderr)
    if res.returncode != 0 or not os.path.exists(tmp_json):
        sys.exit("本地转写失败")
    with open(tmp_json, "r", encoding="utf-8") as f:
        segs = json.load(f)
    os.remove(tmp_json)
    # 按 chunk 聚合
    by_chunk = {}
    for seg in segs:
        by_chunk.setdefault(seg["chunk"], []).append(seg)
    texts = []
    for i in sorted(by_chunk):
        parts = [s["text"].strip() for s in sorted(by_chunk[i], key=lambda x: x["start"])]
        texts.append((i * CHUNK_SECONDS, "".join(parts)))
    return texts


def write_transcript(workdir, name, texts):
    lines = ["# 课程转写：%s" % name, ""]
    data = []
    for offset, text in texts:
        lines.append("## [%s]" % fmt_ts(offset))
        lines.append("")
        lines.append(text)
        lines.append("")
        data.append({"offset": offset, "text": text})
    md_path = os.path.join(workdir, "transcript.md")
    with open(md_path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines))
    with open(os.path.join(workdir, "transcript.json"), "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    total_chars = sum(len(t) for _, t in texts)
    log("转写完成，共 %d 字 -> transcript.md" % total_chars)
    return md_path


# ---------------------------------------------------------------- 阶段4: AI 讲义
SYSTEM_PROMPT = (
    "你是一位经验丰富的助教，负责把课程录音的语音转写稿整理成高质量的中文讲义。"
    "要求：\n"
    "1. 修正口语中的错别字、语气词和明显语音识别错误，补全被截断的句子；\n"
    "2. 按主题重新组织为清晰的分节结构（用 ## 二级标题）；\n"
    "3. 保留并突出专业术语（首次出现可附英文）、公式、代码、例题；\n"
    "4. 重点内容用 **加粗**，易混淆概念可用表格对比；\n"
    "5. 讲义开头给出课程主题概述和学习目标，结尾给出「本讲小结」和 3-5 道「课后思考题」；\n"
    "6. 公式一律用 Unicode 字符直接书写（例如 F = ma、x²、√x、∫f(x)dx、±、≈、≤），"
    "禁止使用 LaTeX 语法（不要出现 \\frac、\\(、$$ 等）；\n"
    "7. 只输出 Markdown 正文，不要输出任何解释性文字。"
)

MAP_PROMPT = (
    "以下是某节课录音转写稿的一个片段，请将其整理为详细的结构化笔记 Markdown，"
    "保留所有知识点、术语、公式和例题。只输出 Markdown 正文。\n\n【转写片段】\n"
)

REDUCE_PROMPT = (
    "以下是一节课各部分的笔记草稿（按时间顺序拼接）。请合并整理成一份完整、连贯、"
    "无重复的中文讲义 Markdown，补充整体开头（课程主题概述+学习目标）和结尾（本讲小结+课后思考题）。"
    "只输出 Markdown 正文。\n\n【笔记草稿】\n"
)


def llm_chat(cfg, messages, max_tokens=8000):
    import requests
    base = cfg["base_url"].rstrip("/")
    headers = {"Authorization": "Bearer " + cfg["api_key"],
               "Content-Type": "application/json"}
    body = {"model": cfg["model"], "messages": messages,
            "max_tokens": max_tokens, "temperature": 0.3}
    for attempt in range(1, LLM_MAX_RETRY + 1):
        try:
            r = requests.post(base + "/chat/completions", headers=headers,
                              data=json.dumps(body), timeout=600)
            r.raise_for_status()
            return r.json()["choices"][0]["message"]["content"]
        except Exception as e:
            log("LLM 请求第 %d 次失败: %s" % (attempt, e))
            if attempt == LLM_MAX_RETRY:
                raise
            time.sleep(5 * attempt)


def split_text_by_chunks(texts, max_chars=7000):
    """把带时间戳的转写按字数切成若干段，供 map 阶段。"""
    parts, buf, buf_len = [], [], 0
    for offset, text in texts:
        buf.append("【%s】%s" % (fmt_ts(offset), text))
        buf_len += len(text) + 12
        if buf_len >= max_chars:
            parts.append("\n".join(buf))
            buf, buf_len = [], 0
    if buf:
        parts.append("\n".join(buf))
    return parts


def generate_handout(workdir, name, texts, llm_cfg):
    parts = split_text_by_chunks(texts)
    log("转写共 %d 字，分 %d 段生成讲义..." % (sum(len(t) for _, t in texts), len(parts)))
    drafts = []
    for i, part in enumerate(parts):
        log("整理第 %d/%d 段..." % (i + 1, len(parts)))
        drafts.append(llm_chat(llm_cfg, [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": MAP_PROMPT + part},
        ]))
    if len(drafts) == 1:
        handout = drafts[0]
    else:
        log("合并 %d 段草稿为最终讲义..." % len(drafts))
        handout = llm_chat(llm_cfg, [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": REDUCE_PROMPT + "\n\n---\n\n".join(drafts)},
        ])
    header = "---\ntitle: %s\ndate: %s\n---\n\n" % (
        name, datetime.now().strftime("%Y-%m-%d"))
    md_path = os.path.join(workdir, "handout.md")
    with open(md_path, "w", encoding="utf-8") as f:
        f.write(header + handout.strip() + "\n")
    log("讲义已生成 -> handout.md")
    return md_path


# ---------------------------------------------------------------- 阶段5: PDF
PDF_CSS = """
@page { size: A4; margin: 18mm 16mm; }
* { box-sizing: border-box; }
body { font-family: "Microsoft YaHei", "PingFang SC", sans-serif;
       font-size: 10.5pt; line-height: 1.75; color: #24292f; margin: 0; }
h1 { font-size: 20pt; border-bottom: 2.5px solid #2c5fa8; padding-bottom: 8px;
     color: #1a3c6e; margin: 0 0 16px; }
h2 { font-size: 14.5pt; color: #1a3c6e; border-left: 4px solid #2c5fa8;
     padding-left: 10px; margin: 22px 0 10px; page-break-after: avoid; }
h3 { font-size: 12pt; color: #2c5fa8; margin: 16px 0 8px; page-break-after: avoid; }
p { margin: 8px 0; text-align: justify; }
strong { color: #b03030; }
ul, ol { padding-left: 1.6em; margin: 8px 0; }
li { margin: 3px 0; }
blockquote { margin: 10px 0; padding: 8px 14px; background: #f0f5fb;
             border-left: 4px solid #7ba3d4; color: #3a4a5c; }
code { font-family: Consolas, "Courier New", monospace; background: #f2f3f5;
       padding: 1px 5px; border-radius: 3px; font-size: 9.5pt; }
pre { background: #f6f8fa; border: 1px solid #e1e4e8; border-radius: 6px;
      padding: 10px 14px; overflow-x: auto; page-break-inside: avoid; }
pre code { background: none; padding: 0; }
table { border-collapse: collapse; width: 100%; margin: 12px 0;
        page-break-inside: avoid; }
th, td { border: 1px solid #c8cdd4; padding: 6px 10px; text-align: left; }
th { background: #eef2f7; color: #1a3c6e; }
tr:nth-child(even) td { background: #fafbfc; }
hr { border: none; border-top: 1px solid #d8dce2; margin: 18px 0; }
a { color: #2c5fa8; text-decoration: none; }
"""


def md_to_html(md_text):
    import mistune
    return mistune.markdown(md_text)


def make_pdf(workdir, name):
    md_path = os.path.join(workdir, "handout.md")
    with open(md_path, "r", encoding="utf-8") as f:
        md_text = f.read()
    body = md_to_html(md_text)
    html = ("<!DOCTYPE html><html><head><meta charset='utf-8'>"
            "<title>%s</title><style>%s</style></head><body>%s</body></html>"
            % (name.replace("&", "&amp;"), PDF_CSS, body))
    html_path = os.path.join(workdir, "handout.html")
    with open(html_path, "w", encoding="utf-8") as f:
        f.write(html)
    edge_candidates = [
        r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
    ]
    edge = next((p for p in edge_candidates if os.path.exists(p)), None)
    pdf_path = os.path.join(workdir, "handout.pdf")
    if edge is None:
        log("未找到 Edge，跳过 PDF，已生成 handout.html（可用浏览器打开后打印为 PDF）")
        return None
    cmd = [edge, "--headless", "--disable-gpu", "--no-pdf-header-footer",
           "--virtual-time-budget=15000",
           "--print-to-pdf=" + pdf_path,
           "file:///" + html_path.replace("\\", "/")]
    res = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=120)
    if os.path.exists(pdf_path) and os.path.getsize(pdf_path) > 1000:
        log("PDF 已生成 -> handout.pdf (%.0f KB)"
            % (os.path.getsize(pdf_path) / 1024.0))
        return pdf_path
    sys.stderr.write(res.stderr.decode("utf-8", "ignore")[-1000:])
    log("Edge 打印 PDF 失败，已生成 handout.html 可手动打印")
    return None


# ---------------------------------------------------------------- 主流程
def load_transcript_texts(workdir):
    with open(os.path.join(workdir, "transcript.json"), "r", encoding="utf-8") as f:
        data = json.load(f)
    return [(d["offset"], d["text"]) for d in data]


def run(args):
    cfg = load_config()
    source = args.source
    # 决定课程名与工作目录
    if args.name:
        name = sanitize_name(args.name)
    elif is_url(source):
        name = sanitize_name(datetime.now().strftime("%Y%m%d_") + "录播课")
    else:
        stem = os.path.splitext(os.path.basename(source))[0]
        name = sanitize_name(datetime.now().strftime("%Y%m%d_") + stem)
    workdir = os.path.join(OUTPUT_DIR, name)
    os.makedirs(workdir, exist_ok=True)
    log("课程: %s\n输出目录: %s" % (name, workdir))

    video = acquire(source, workdir, name)

    # 截取时间段（可选）
    if args.from_ is not None or args.to is not None:
        start = args.from_ if args.from_ is not None else 0
        end = args.to if args.to is not None else 10 ** 9
        trimmed = os.path.join(workdir, "trimmed.mp4")
        cmd = [ffmpeg_exe(), "-y", "-ss", str(start * 60)]
        if args.to is not None:
            cmd += ["-t", str(end - start)]
        cmd += ["-i", video, "-c", "copy", trimmed]
        subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        if os.path.exists(trimmed):
            video = trimmed
            log("已截取 [%d:%d] 分钟片段" % (start, end if args.to is not None else -1))

    global CHUNK_SECONDS
    CHUNK_SECONDS = int(cfg.get("chunk_minutes", 10)) * 60
    chunks = split_audio(video, workdir, CHUNK_SECONDS)

    engine = args.engine or "cloud"
    if engine == "local":
        texts = transcribe_local(chunks, cfg["asr"]["local"])
    else:
        if not cfg["asr"]["cloud"].get("api_key"):
            sys.exit("config.json 中 asr.cloud.api_key 为空，请填入后再试（或用 --engine local）")
        texts = transcribe_cloud(chunks, cfg["asr"]["cloud"])
    write_transcript(workdir, name, texts)

    if not cfg["llm"].get("api_key"):
        log("config.json 中 llm.api_key 为空，跳过讲义生成与 PDF。")
        return
    generate_handout(workdir, name, texts, cfg["llm"])
    make_pdf(workdir, name)
    log("全部完成！输出目录: %s" % workdir)


def cmd_transcribe(args):
    cfg = load_config()
    name = sanitize_name(args.name or os.path.splitext(os.path.basename(args.video))[0])
    workdir = os.path.join(OUTPUT_DIR, name)
    os.makedirs(workdir, exist_ok=True)
    global CHUNK_SECONDS
    CHUNK_SECONDS = int(cfg.get("chunk_minutes", 10)) * 60
    chunks = split_audio(os.path.abspath(args.video), workdir, CHUNK_SECONDS)
    engine = args.engine or "cloud"
    if engine == "local":
        texts = transcribe_local(chunks, cfg["asr"]["local"])
    else:
        texts = transcribe_cloud(chunks, cfg["asr"]["cloud"])
    write_transcript(workdir, name, texts)


def cmd_generate(args):
    cfg = load_config()
    name = sanitize_name(args.name or "lecture")
    workdir = os.path.join(OUTPUT_DIR, name)
    texts = load_transcript_texts(workdir)
    generate_handout(workdir, name, texts, cfg["llm"])
    make_pdf(workdir, name)


def cmd_pdf(args):
    name = sanitize_name(args.name or os.path.splitext(os.path.basename(args.md))[0])
    workdir = os.path.dirname(os.path.abspath(args.md))
    make_pdf(workdir, name)


def cmd_setup_local(args):
    """安装内嵌 Python 3.11 + faster-whisper（用于本地转写引擎）。"""
    tools = os.path.join(ROOT, "tools")
    pydir = os.path.join(tools, "python311")
    mirrors = [
        "https://registry.npmmirror.com/-/binary/python/3.11.9/python-3.11.9-embed-amd64.zip",
        "https://www.python.org/ftp/python/3.11.9/python-3.11.9-embed-amd64.zip",
        "https://mirrors.huaweicloud.com/python/3.11.9/python-3.11.9-embed-amd64.zip",
    ]
    zip_path = os.path.join(tools, "python311.zip")
    if not os.path.exists(os.path.join(pydir, "python.exe")):
        os.makedirs(pydir, exist_ok=True)
        log("下载内嵌 Python 3.11.9 ...")
        ok = False
        for mirror in mirrors:
            log("尝试镜像: %s" % mirror)
            r = subprocess.run(["curl.exe", "-L", "--retry", "2", "--connect-timeout", "15",
                                "-o", zip_path, mirror])
            if r.returncode == 0 and os.path.getsize(zip_path) > 10000000:
                ok = True
                break
            log("该镜像失败，换下一个")
        if not ok:
            sys.exit("所有镜像均下载失败，请检查网络")
        subprocess.run(["tar.exe", "-xf", zip_path, "-C", pydir], check=True)
        os.remove(zip_path)
        # 启用 site-packages 导入
        pth = os.path.join(pydir, "python311._pth")
        with open(pth, "r", encoding="utf-8") as f:
            content = f.read()
        content = content.replace("#import site", "import site")
        if "site-packages" not in content:
            content = content.rstrip("\n") + "\nsite-packages\n"
        with open(pth, "w", encoding="utf-8") as f:
            f.write(content)
    # get-pip
    getpip = os.path.join(tools, "get-pip.py")
    if not os.path.exists(getpip):
        log("下载 get-pip.py ...")
        subprocess.run(["curl.exe", "-L", "--retry", "3", "-o", getpip,
                        "https://bootstrap.pypa.io/get-pip.py"], check=True)
    sp = os.path.join(pydir, "site-packages")
    os.makedirs(sp, exist_ok=True)
    log("安装 faster-whisper（含模型首次运行时自动下载）...")
    subprocess.run([os.path.join(pydir, "python.exe"), getpip, "--no-warn-script-location"], check=True)
    subprocess.run([os.path.join(pydir, "python.exe"), "-m", "pip", "install",
                    "--target", sp, "-i", "https://pypi.tuna.tsinghua.edu.cn/simple",
                    "faster-whisper"], check=True)
    # 复制本地转写脚本说明（脚本已在项目根）
    log("本地引擎安装完成。之后可用: python l2h.py run <视频> --engine local")


def main():
    parser = argparse.ArgumentParser(description="录播课转讲义")
    sub = parser.add_subparsers(dest="cmd")

    p = sub.add_parser("run", help="全流程: 获取->转写->讲义->PDF")
    p.add_argument("source", help="视频 URL 或本地文件路径")
    p.add_argument("--name", help="课程名（默认 日期_文件名）")
    p.add_argument("--engine", choices=["cloud", "local"], help="转写引擎，默认 cloud")
    p.add_argument("--from", dest="from_", type=int, default=None, help="起始分钟")
    p.add_argument("--to", type=int, default=None, help="结束分钟")
    p.set_defaults(func=run)

    p = sub.add_parser("transcribe", help="仅转写")
    p.add_argument("video", help="视频文件路径")
    p.add_argument("--name", help="课程名")
    p.add_argument("--engine", choices=["cloud", "local"])
    p.set_defaults(func=cmd_transcribe)

    p = sub.add_parser("generate", help="仅生成讲义+PDF（需已有 transcript.json）")
    p.add_argument("--name", help="课程名")
    p.set_defaults(func=cmd_generate)

    p = sub.add_parser("pdf", help="仅把 handout.md 排版为 PDF")
    p.add_argument("md", help="handout.md 路径")
    p.add_argument("--name", help="课程名")
    p.set_defaults(func=cmd_pdf)

    p = sub.add_parser("setup-local", help="安装本地 faster-whisper 引擎")
    p.set_defaults(func=cmd_setup_local)

    args = parser.parse_args()
    if not getattr(args, "func", None):
        parser.print_help()
        return
    ensure_lib()
    args.func(args)


if __name__ == "__main__":
    main()
