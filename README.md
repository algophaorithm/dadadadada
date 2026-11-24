# 济济一讲

本地视频课程学习工作台。支持本地视频与课程链接，将音频转写、关键画面理解和 AI 讲义整理到同一个界面中。

## 功能

- 支持解析的网站可边下载边播放，完整视频下载后保留进度切换到本地文件。
- 先分析课程知识主线，再按自然章节生成时间戳，不按固定段落堆砌标记。
- 生成 Markdown、HTML 和 PDF 讲义，支持围绕当前课程提问。
- 文本与画面理解共用一套 OpenAI 兼容 API；不支持图片的模型会自动退回纯转写笔记。
- 本地 Faster Whisper 或云端转写；NVIDIA CUDA 不可用时自动回退 CPU。
- 播放器支持进度跳转、全屏，以及鼠标悬停时展开的竖向音量滑轨。

## 从源码运行

推荐使用 Windows 与 Python 3.11 或更高版本。

```powershell
py -3.11 -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt
.venv\Scripts\python.exe server.py --port 8765 --browser
```

启动后访问 `http://127.0.0.1:8765/`。

也可以配置系统 Python 到 PATH 后运行：

- `dev.bat`：开发模式，终端显示服务日志。
- `start.bat`：以 Microsoft Edge 应用窗口打开；没有 Edge 时使用默认浏览器。

仓库不包含体积较大的 Python 运行时、Whisper 模型、FFmpeg 和第三方下载工具。`imageio-ffmpeg` 会提供运行时需要的 FFmpeg。本地 Whisper 首次运行时默认下载 `small` 模型；如需完全离线运行，可先准备模型并在配置文件中指定本地路径。

## 配置

直接在界面底部展开“API 配置”，填写 Base URL、API Key 和模型。配置会自动保存在本机 `config.json`，该文件不会提交到仓库。

- 可以使用 DeepSeek、SiliconFlow、其他 OpenAI 兼容服务，或本地 Ollama。
- 统一模型不支持图片时，音频转写和文本笔记仍然可用，但不会利用板书、幻灯片和图表。
- 转写可切换本地与云端。
- `config.example.json` 是空白配置示例；留空的 API Key 字段会被忽略，不覆盖已保存 Key。

Ollama 示例：Base URL 填写 `http://127.0.0.1:11434/v1`，模型填写已下载的视觉模型名，API Key 留空。

## 输出

每次任务的输出位于 `output/<任务目录>/`，包括讲义、转写文本、章节时间戳、转写片段、关键帧及画面分析结果。

本地配置、用户状态、输出文件和运行环境均已列入 `.gitignore`，不会被上传。

详细操作和常见问题见 `使用说明.txt`。
