# 济济一讲

本地视频课程学习工作台。支持本地视频与课程链接，将音频转写、关键画面理解和 AI 讲义整理到同一个界面中。

## 功能

- 支持解析的网站可边下载边播放，后台下载用于 AI 处理。下载完成后继续使用远程预览，并可在远程失效时切换到本地文件。
- 先分析课程知识主线，再按自然章节生成时间戳，不按固定段落堆砌标记。
- 生成 Markdown、HTML 和 PDF 讲义，支持围绕当前课程提问。
- 文本与画面理解共用一套云端 OpenAI 兼容 API；不支持图片的模型会自动退回纯转写笔记。
- 画面采样会检测 PPT 翻页、板书变化等场景切换，在变化后取稳定画面；固定采样保留为自动兜底。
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

直接在界面底部展开“API 配置”，填写 Base URL、API Key 和模型。用户配置保存在本机 `data` 目录，API Key 使用本机密钥加密。

- 可以使用 DeepSeek、SiliconFlow 或其他云端 OpenAI 兼容服务。
- 云端模型不支持图片时，音频转写和文本笔记仍然可用，但不会利用板书、幻灯片和图表。
- 转写可切换本地与云端。
- `config.example.json` 是系统默认配置示例；留空的 API Key 字段会被忽略，不覆盖已保存 Key。

## 本地 Whisper API

项目附带一个独立的 Faster Whisper API，可用于本机其他程序，也可以作为当前项目的云端转写服务使用。

```powershell
.\start-whisper-api.bat
```

服务默认监听 `http://127.0.0.1:9000`，首次转写时加载模型，优先使用 NVIDIA CUDA，失败后自动回退 CPU。

```powershell
curl.exe http://127.0.0.1:9000/v1/audio/transcriptions ^
  -H "Authorization: Bearer local" ^
  -F "file=@lecture.mp4" ^
  -F "model=small" ^
  -F "language=zh" ^
  -F "response_format=verbose_json"
```

接口兼容常用的 OpenAI 转写字段：

- `POST /v1/audio/transcriptions`
- `GET /v1/models`
- `GET /health`
- `response_format` 支持 `json`、`text`、`verbose_json`、`srt`、`vtt`

在当前项目中调用时，把语音转写切换为“云端转写”：

- Base URL：`http://127.0.0.1:9000/v1`
- API Key：`local`
- 模型：`small`

这个 API 默认只允许本机访问。如果要给局域网或公网使用，需要显式修改 `--host`，并设置自己的 API Key。

### 让服务器调用本机显卡

如果网站部署在远程服务器，而 Whisper 运行在本机，可以使用 SSH 反向隧道：

```powershell
.\start-remote-whisper-tunnel.bat
```

脚本会把服务器上的 `127.0.0.1:19000` 转发到本机 `127.0.0.1:9000`，并且不会把端口开放到公网。然后在服务器上的项目里填写：

- Base URL：`http://127.0.0.1:19000/v1`
- API Key：`local`
- 模型：`small`

运行期间必须保持本机联网、`start-remote-whisper-tunnel.bat` 窗口开启。电脑休眠、断网或隧道退出后，服务器会暂时无法转写。

脚本默认使用：

- 服务器：`47.116.188.95`
- SSH Key：`%USERPROFILE%\.ssh\openfic_deploy_ed25519`
- 远程端口：`19000`

可以通过环境变量 `JIJI_SERVER_HOST`、`JIJI_SERVER_USER`、`JIJI_SSH_KEY`、`JIJI_REMOTE_PORT` 覆盖。

## 输出

每次任务的输出位于 `data/users/<用户目录>/workspace/output/<任务目录>/`，包括讲义、转写文本、章节时间戳、转写片段、关键帧及画面分析结果。

本地配置、用户状态、输出文件和运行环境均已列入 `.gitignore`，不会被上传。

详细操作和常见问题见 `使用说明.txt`。

## 构建 Windows 本地整合包

构建脚本会复用已有的 Python 运行时和 Whisper 模型，但不会复制旧用户数据、API Key、浏览器配置或视频。

```powershell
.\packaging\build-local.ps1 -Version 2.1.7
```

默认输出到 `D:\jiji-yijiang-releases\`，并生成 ZIP 与 SHA-256 校验文件。
