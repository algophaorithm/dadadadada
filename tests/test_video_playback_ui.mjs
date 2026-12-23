import { spawn } from "node:child_process";
import { once } from "node:events";
import http from "node:http";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { chromium } from "playwright-core";

const projectRoot = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const webRoot = path.join(projectRoot, "web");
const python =
  process.env.JIJI_TEST_PYTHON ||
  path.join(projectRoot, "tools", "python311", "python.exe");
const edge =
  process.env.JIJI_TEST_EDGE ||
  "C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe";
const port = Number(process.env.JIJI_TEST_PORT || 18769);
const baseUrl = `http://127.0.0.1:${port}/`;

const server = spawn(
  python,
  [
    "-m",
    "http.server",
    String(port),
    "--bind",
    "127.0.0.1",
    "--directory",
    webRoot,
  ],
  { cwd: projectRoot, stdio: ["ignore", "pipe", "pipe"] },
);

async function waitForServer() {
  const deadline = Date.now() + 10000;
  while (Date.now() < deadline) {
    try {
      await new Promise((resolve, reject) => {
        const request = http.get(baseUrl, (response) => {
          response.resume();
          response.on("end", resolve);
        });
        request.on("error", reject);
        request.setTimeout(1000, () => request.destroy(new Error("timeout")));
      });
      return;
    } catch {
      // Keep polling while the static file server starts.
    }
    await new Promise((resolve) => setTimeout(resolve, 100));
  }
  throw new Error("Timed out waiting for the local test server");
}

function json(body) {
  return {
    status: 200,
    contentType: "application/json; charset=utf-8",
    body: JSON.stringify(body),
  };
}

function deferred() {
  let resolve;
  const promise = new Promise((res) => {
    resolve = res;
  });
  return { promise, resolve };
}

function remoteState({
  title = "测试课程",
  kind = "remote",
  version = "v1",
  localReady = false,
  localVersion = "local-v1",
  qualities = [
    { id: "h720", label: "720p", height: 720, has_separate_audio: true },
    { id: "h480", label: "480p", height: 480, has_separate_audio: true },
  ],
  selectedQuality = qualities[0]?.id || "source",
  audio = true,
} = {}) {
  return {
    video: {
      title: kind === "tongji" ? "同济录课" : title,
      available: true,
      remote: true,
      stream_url: "/api/video/preview",
      preview_audio_url: audio ? "/api/video/preview-audio" : "",
      version,
      qualities,
      selected_quality: selectedQuality,
      kind,
      local_ready: localReady,
      local_stream_url: localReady ? "/api/video/stream" : "",
      local_version: localReady ? localVersion : "",
    },
    note_ready: false,
    pdf_ready: false,
    job: null,
  };
}

function localState({ title = "本地视频", version = "local-v1" } = {}) {
  return {
    video: {
      title,
      available: true,
      remote: false,
      stream_url: "/api/video/stream",
      preview_audio_url: "",
      version,
      qualities: [{ id: "source", label: "原画", height: 0 }],
      selected_quality: "source",
      kind: "local",
      local_ready: true,
      local_stream_url: "/api/video/stream",
      local_version: version,
    },
    note_ready: false,
    pdf_ready: false,
    job: null,
  };
}

function jobState(
  state,
  {
    id = "playback-job",
    status = "running",
    videoReady = false,
    includePreview = true,
  } = {},
) {
  const video = state.video;
  const job = {
    id,
    status,
    progress: videoReady ? 42 : 8,
    message: videoReady ? "视频已载入" : "准备视频",
    workdir: "test-workdir",
    has_workdir: false,
    video_ready: videoReady,
    video_version: videoReady ? video.local_version || "local-v1" : "",
  };
  if (includePreview) {
    job.preview_stream_url = video.stream_url;
    job.preview_audio_url = video.preview_audio_url;
    job.preview = {
      available: true,
      stream_url: video.stream_url,
      audio_stream_url: video.preview_audio_url,
      version: video.version,
      qualities: video.qualities,
      selected_quality: video.selected_quality,
      kind: video.kind,
    };
  }
  return job;
}

async function openSourceFromDialog(page, url) {
  await page.locator("#open-video").click();
  await page.locator("#video-url").fill(url);
  await page.locator("#use-url").click();
  await page.waitForFunction(() => !document.querySelector("#source-dialog").open);
}

const config = {
  distribution: "local",
  llm: {
    mode: "custom",
    provider: "OpenAI 兼容",
    base_url: "",
    model: "",
    configured: false,
  },
  asr: {
    mode: "platform",
    engine: "local",
    local: { model: "faster-whisper-small" },
    cloud: { configured: false },
  },
  vision: { enabled: true },
};

async function routeCommon(route, url, getState, hooks = {}) {
  if (hooks.handle && (await hooks.handle(route, url))) return;
  if (url.pathname === "/api/state") return route.fulfill(json(getState()));
  if (url.pathname === "/api/config") return route.fulfill(json(config));
  if (url.pathname === "/api/timeline") {
    return route.fulfill(json({ segments: [], mode: "pending" }));
  }
  if (url.pathname === "/api/note") {
    return route.fulfill(json({ ready: false, phase: "pending" }));
  }
  if (url.pathname === "/api/materials") {
    return route.fulfill(json({ materials: [] }));
  }
  return route.fulfill({ status: 204, body: "" });
}

async function installMediaMocks(page) {
  await page.addInitScript(() => {
    const nativeAudio = window.Audio;
    window.__audioInstances = [];
    function MockedAudio(...args) {
      const audio = new nativeAudio(...args);
      window.__audioInstances.push(audio);
      return audio;
    }
    MockedAudio.prototype = nativeAudio.prototype;
    window.Audio = MockedAudio;

    const nativeGet = Element.prototype.getAttribute;
    const nativeSet = Element.prototype.setAttribute;
    const nativeRemove = Element.prototype.removeAttribute;
    const media = HTMLMediaElement.prototype;
    media.getAttribute = function getMediaAttribute(name) {
      if (String(name).toLowerCase() === "src") return this.__mockSrc ?? null;
      return nativeGet.call(this, name);
    };
    media.setAttribute = function setMediaAttribute(name, value) {
      if (String(name).toLowerCase() === "src") {
        this.__mockSrc = String(value);
        return;
      }
      return nativeSet.call(this, name, value);
    };
    media.removeAttribute = function removeMediaAttribute(name) {
      if (String(name).toLowerCase() === "src") {
        this.__mockSrc = null;
        return;
      }
      return nativeRemove.call(this, name);
    };
    Object.defineProperties(media, {
      src: {
        configurable: true,
        get() {
          return this.getAttribute("src") || "";
        },
        set(value) {
          this.setAttribute("src", value);
        },
      },
      paused: {
        configurable: true,
        get() {
          return this.__paused !== false;
        },
        set(value) {
          this.__paused = Boolean(value);
        },
      },
      ended: {
        configurable: true,
        get() {
          return false;
        },
      },
      currentTime: {
        configurable: true,
        get() {
          return Number(this.__mockTime) || 0;
        },
        set(value) {
          this.__mockTime = Number(value) || 0;
        },
      },
      duration: {
        configurable: true,
        get() {
          return Number(this.__mockDuration) || 120;
        },
      },
      readyState: {
        configurable: true,
        get() {
          return Number(this.__mockReadyState) || 0;
        },
      },
      error: {
        configurable: true,
        get() {
          return this.__mockError || null;
        },
      },
      playbackRate: {
        configurable: true,
        get() {
          return this.__mockPlaybackRate ?? 1;
        },
        set(value) {
          this.__mockPlaybackRate = Number(value) || 1;
        },
      },
      defaultPlaybackRate: {
        configurable: true,
        get() {
          return this.__mockDefaultPlaybackRate ?? 1;
        },
        set(value) {
          this.__mockDefaultPlaybackRate = Number(value) || 1;
        },
      },
    });
    Object.defineProperty(HTMLVideoElement.prototype, "videoHeight", {
      configurable: true,
      get() {
        return 480;
      },
    });
    media.load = function loadMockMedia() {
      const src = this.getAttribute("src");
      this.__mockReadyState = 0;
      this.__mockError = null;
      if (!src) {
        this.__paused = true;
        return;
      }
      this.dispatchEvent(new Event("loadstart"));
      const metadataDelay = Math.max(0, Number(window.__mockMetadataDelay) || 0);
      setTimeout(() => {
        if (this.getAttribute("src") !== src) return;
        this.__mockReadyState = 4;
        this.dispatchEvent(new Event("loadedmetadata"));
        this.dispatchEvent(new Event("canplay"));
      }, metadataDelay);
    };
    media.play = function playMockMedia() {
      this.__paused = false;
      this.dispatchEvent(new Event("play"));
      this.dispatchEvent(new Event("playing"));
      return Promise.resolve();
    };
    media.pause = function pauseMockMedia() {
      if (this.__paused === false) {
        this.__paused = true;
        this.dispatchEvent(new Event("pause"));
      } else {
        this.__paused = true;
      }
    };
  });
}

async function simulateMediaError(page) {
  await page.evaluate(() => {
    const video = document.querySelector("#video-player");
    video.__mockError = { code: 2, message: "expired" };
    video.dispatchEvent(new Event("error"));
  });
}

let browser;
try {
  await waitForServer();
  browser = await chromium.launch({ executablePath: edge, headless: true });
  const context = await browser.newContext();
  await context.addInitScript(() => {});

  {
    const page = await context.newPage();
    await installMediaMocks(page);
    const initial = remoteState({ localReady: false });
    let refreshCalls = 0;
    let jobCalls = 0;
    await page.route("**/api/**", async (route) => {
      const url = new URL(route.request().url());
      await routeCommon(route, url, () => initial, {
        handle: async (target, requestUrl) => {
          if (requestUrl.pathname === "/api/process") {
            await target.fulfill(
              json({
                job: {
                  id: "playback-job",
                  status: "running",
                  progress: 3,
                  message: "准备视频",
                  workdir: "test-workdir",
                  video_ready: false,
                  preview_stream_url: "/api/video/preview",
                  preview_audio_url: "/api/video/preview-audio",
                  preview: {
                    available: true,
                    stream_url: "/api/video/preview",
                    audio_stream_url: "/api/video/preview-audio",
                    version: "v1",
                    qualities: initial.video.qualities,
                    selected_quality: "h720",
                    kind: "remote",
                  },
                },
              }),
            );
            return true;
          }
          if (requestUrl.pathname === "/api/job") {
            jobCalls += 1;
            await target.fulfill(
              json({
                id: "playback-job",
                status: "running",
                progress: 8,
                message: "视频已载入",
                workdir: "test-workdir",
                video_ready: true,
                video_version: "local-v1",
                preview_stream_url: "/api/video/preview",
                preview_audio_url: "/api/video/preview-audio",
                preview: null,
              }),
            );
            return true;
          }
          if (requestUrl.pathname === "/api/video/preview/refresh") {
            refreshCalls += 1;
            await target.fulfill(json(initial));
            return true;
          }
          return false;
        },
      });
    });

    await page.goto(baseUrl, { waitUntil: "networkidle" });
      await page.waitForFunction(() =>
        document.querySelector("#video-player")?.getAttribute("src")?.includes("quality=h720"),
      );
      const initialOptions = await page.locator("#quality-select option").allTextContents();
      if (JSON.stringify(initialOptions) !== JSON.stringify(["720p", "480p"])) {
        throw new Error(`清晰度选项不正确: ${initialOptions.join(",")}`);
      }
      const initialAudioCount = await page.evaluate(() => window.__audioInstances.length);
      if (initialAudioCount < 1) throw new Error("独立预览音轨未创建");

      await page.evaluate(() => {
        const video = document.querySelector("#video-player");
        video.currentTime = 35;
        video.dispatchEvent(new Event("timeupdate"));
      });
      await page.locator("#playback-rate").selectOption("1.5");
      const speed = await page.evaluate(() => ({
        video: document.querySelector("#video-player").playbackRate,
        audio: window.__audioInstances.at(-1).playbackRate,
      }));
      if (speed.video !== 1.5 || speed.audio !== 1.5) {
        throw new Error(`倍速未同步到视频和音轨: ${JSON.stringify(speed)}`);
      }

      await page.locator("#play-toggle").click();
      await page.locator("#quality-select").selectOption("h480");
      await page.waitForFunction(() =>
        document.querySelector("#video-player")?.getAttribute("src")?.includes("quality=h480"),
      );
      await page.waitForTimeout(30);
      const switched = await page.evaluate(() => {
        const video = document.querySelector("#video-player");
        const audio = window.__audioInstances.at(-1);
        return {
          src: video.getAttribute("src"),
          time: video.currentTime,
          paused: video.paused,
          rate: video.playbackRate,
          audioSrc: audio.getAttribute("src"),
          audioTime: audio.currentTime,
          audioRate: audio.playbackRate,
          audioPaused: audio.paused,
        };
      });
      if (
        switched.time !== 35 ||
        switched.paused ||
        switched.rate !== 1.5 ||
        !switched.src.includes("quality=h480") ||
        !switched.audioSrc.includes("quality=h480") ||
        Math.abs(switched.audioTime - 35) > 0.5 ||
        switched.audioRate !== 1.5 ||
        switched.audioPaused
      ) {
        throw new Error(`清晰度切换未恢复播放状态: ${JSON.stringify(switched)}`);
      }

      await page.locator("#process-video").click();
      await page.waitForFunction(() => document.querySelector("#job-status")?.textContent?.includes("8%"));
      await page.waitForTimeout(1100);
      const afterReady = await page.evaluate(() => ({
        src: document.querySelector("#video-player").getAttribute("src"),
        quality: document.querySelector("#quality-select").value,
        rate: document.querySelector("#video-player").playbackRate,
        paused: document.querySelector("#video-player").paused,
        time: document.querySelector("#video-player").currentTime,
      }));
      if (
        !afterReady.src.includes("/api/video/preview") ||
        !afterReady.src.includes("v=v1") ||
        afterReady.src.includes("/api/video/stream") ||
        afterReady.quality !== "h480" ||
        afterReady.rate !== 1.5 ||
        afterReady.paused ||
        afterReady.time !== 35 ||
        refreshCalls !== 0
      ) {
        throw new Error(`本地文件就绪后未保持远程预览: ${JSON.stringify(afterReady)}`);
      }
      if (jobCalls < 1) throw new Error("未轮询到视频就绪状态");
      await page.setViewportSize({ width: 320, height: 844 });
      await page.evaluate(() => {
        const video = document.querySelector("#video-player");
        video.__mockDuration = 3725;
        video.currentTime = 1234;
        video.dispatchEvent(new Event("durationchange"));
      });
      const mobileControls = await page.evaluate(() => {
        const stage = document.querySelector("#video-stage").getBoundingClientRect();
        const fullscreen = document.querySelector("#fullscreen").getBoundingClientRect();
        const controls = document.querySelector(".video-controls");
        return {
          clientWidth: controls.clientWidth,
          scrollWidth: controls.scrollWidth,
          fullscreen: {
            left: fullscreen.left,
            right: fullscreen.right,
            top: fullscreen.top,
            bottom: fullscreen.bottom,
            width: fullscreen.width,
            height: fullscreen.height,
          },
          stage: {
            left: stage.left,
            right: stage.right,
            top: stage.top,
            bottom: stage.bottom,
          },
          items: Array.from(controls.children).map((node) => {
            const rect = node.getBoundingClientRect();
            return { left: rect.left, right: rect.right, width: rect.width };
          }),
        };
      });
      if (
        mobileControls.scrollWidth > mobileControls.clientWidth + 1 ||
        mobileControls.fullscreen.width <= 0 ||
        mobileControls.fullscreen.left < mobileControls.stage.left ||
        mobileControls.fullscreen.right > mobileControls.stage.right + 0.5 ||
        mobileControls.items.some(
          (rect) =>
            rect.left < mobileControls.stage.left ||
            rect.right > mobileControls.stage.right + 0.5,
        )
      ) {
        throw new Error(`移动端播放控件超出播放器: ${JSON.stringify(mobileControls)}`);
      }
      console.log("PASS: 倍速、清晰度切换与下载完成后持续远程播放");
    await page.close();
  }

  {
    const page = await context.newPage();
    await installMediaMocks(page);
    const tongjiQualities = [
      { id: "source", label: "原画", height: 0, has_separate_audio: false },
    ];
    const initial = remoteState({
      kind: "tongji",
      localReady: true,
      qualities: tongjiQualities,
      selectedQuality: "source",
      audio: false,
    });
    const refreshed = remoteState({
      kind: "tongji",
      version: "v2",
      localReady: true,
      qualities: tongjiQualities,
      selectedQuality: "source",
      audio: false,
    });
    let loggedIn = false;
    let refreshCalls = 0;
    await page.route("**/api/**", async (route) => {
      const url = new URL(route.request().url());
      await routeCommon(route, url, () => initial, {
        handle: async (target, requestUrl) => {
          if (requestUrl.pathname === "/api/tongji/login") {
            loggedIn = true;
            await target.fulfill(json({ opened: true }));
            return true;
          }
          if (requestUrl.pathname === "/api/tongji/status") {
            await target.fulfill(json({ logged_in: loggedIn }));
            return true;
          }
          if (requestUrl.pathname === "/api/video/preview/refresh") {
            refreshCalls += 1;
            await target.fulfill(json(refreshed));
            return true;
          }
          return false;
        },
      });
    });
    await page.goto(baseUrl, { waitUntil: "networkidle" });
      await page.waitForFunction(() =>
        document.querySelector("#video-player")?.getAttribute("src")?.includes("v=v1"),
      );
    await page.waitForFunction(
      () => document.querySelector("#quality-select")?.selectedOptions[0]?.textContent === "480p",
      null,
      { timeout: 3000 },
    );
      const single = await page.evaluate(() => ({
        options: Array.from(document.querySelector("#quality-select").options).map((item) => item.textContent),
        disabled: document.querySelector("#quality-select").disabled,
        title: document.querySelector("#quality-select").title,
      }));
      if (
        single.options.length !== 1 ||
        single.options[0] !== "480p" ||
        !single.disabled ||
        !single.title.includes("仅此清晰度")
      ) {
        throw new Error(`单清晰度标识不正确: ${JSON.stringify(single)}`);
      }

      await page.locator("#playback-rate").selectOption("1.25");
      await page.evaluate(() => {
        const video = document.querySelector("#video-player");
        video.currentTime = 37;
        video.dispatchEvent(new Event("timeupdate"));
      });
      await page.locator("#play-toggle").click();
      await simulateMediaError(page);
      await simulateMediaError(page);
      if (!(await page.locator("#video-failure").isVisible())) {
        throw new Error("同济远程失效未显示提示");
      }
      if (!(await page.locator("#video-failure-title").innerText()).includes("登录")) {
        throw new Error("同济远程失效提示文案不正确");
      }
      if (!(await page.locator("#video-failure-secondary").isVisible())) {
        throw new Error("本地文件已就绪时未显示本地回退按钮");
      }
      if (refreshCalls !== 0) throw new Error("同济播放失败在点击重新登录前不应自动刷新");

      await page.locator("#video-failure-primary").click();
      await page.waitForFunction(() =>
        document.querySelector("#video-player")?.getAttribute("src")?.includes("v=v2"),
      );
      await page.waitForTimeout(30);
      const recovered = await page.evaluate(() => {
        const video = document.querySelector("#video-player");
        return {
          time: video.currentTime,
          paused: video.paused,
          rate: video.playbackRate,
          failureHidden: document.querySelector("#video-failure").hidden,
        };
      });
      if (
        refreshCalls !== 1 ||
        recovered.time !== 37 ||
        recovered.paused ||
        recovered.rate !== 1.25 ||
        !recovered.failureHidden
      ) {
        throw new Error(`同济重新登录后未恢复播放状态: ${JSON.stringify(recovered)}`);
      }
      console.log("PASS: 同济失效只提示一次并可在重新登录后恢复播放");
    await page.close();
  }

  {
    const page = await context.newPage();
    await installMediaMocks(page);
    const initial = remoteState({ localReady: true, version: "v1" });
    const refreshedVersions = ["v2", "v3", "v4"].map((version) =>
      remoteState({ localReady: true, version }),
    );
    let refreshCalls = 0;
    let tongjiLoginCalls = 0;
    await page.route("**/api/**", async (route) => {
      const url = new URL(route.request().url());
      await routeCommon(route, url, () => initial, {
        handle: async (target, requestUrl) => {
          if (requestUrl.pathname === "/api/tongji/login") {
            tongjiLoginCalls += 1;
            await target.fulfill(json({ opened: true }));
            return true;
          }
          if (requestUrl.pathname === "/api/video/preview/refresh") {
            refreshCalls += 1;
            const refreshed = refreshedVersions[Math.min(refreshCalls, 3) - 1];
            await target.fulfill(json(refreshed));
            return true;
          }
          return false;
        },
      });
    });
    await page.goto(baseUrl, { waitUntil: "networkidle" });
    await page.waitForFunction(() =>
      document.querySelector("#video-player")?.getAttribute("src")?.includes("v=v1"),
    );
    await page.locator("#playback-rate").selectOption("1.75");
    await page.evaluate(() => {
      const video = document.querySelector("#video-player");
      video.currentTime = 22;
      video.dispatchEvent(new Event("timeupdate"));
    });
    await page.locator("#play-toggle").click();

    await simulateMediaError(page);
    await page.waitForFunction(() => {
      const video = document.querySelector("#video-player");
      return video?.getAttribute("src")?.includes("v=v2") && !video.paused;
    });
    await page.waitForTimeout(30);
    await simulateMediaError(page);
    await page.waitForFunction(() =>
      document.querySelector("#video-failure-title")?.textContent?.includes("失效"),
    );
    const prompt = await page.evaluate(() => ({
      primary: document.querySelector("#video-failure-primary").textContent,
      secondary: document.querySelector("#video-failure-secondary").textContent,
      secondaryVisible: !document.querySelector("#video-failure-secondary").hidden,
    }));
    if (
      refreshCalls !== 1 ||
      tongjiLoginCalls !== 0 ||
      prompt.primary !== "重试远程播放" ||
      prompt.secondary !== "使用本地文件" ||
      !prompt.secondaryVisible
    ) {
      throw new Error(
        `短时播放后未限制重试预算: ${JSON.stringify({
          ...prompt,
          refreshCalls,
          tongjiLoginCalls,
        })}`,
      );
    }

    await page.evaluate(() => {
      document.querySelector("#video-player").dispatchEvent(new Event("loadedmetadata"));
    });
    const promptAfterOldMetadata = await page.evaluate(() => ({
      hidden: document.querySelector("#video-failure").hidden,
      title: document.querySelector("#video-failure-title").textContent,
    }));
    if (promptAfterOldMetadata.hidden || !promptAfterOldMetadata.title.includes("失效")) {
      throw new Error(`旧 loadedmetadata 关闭了当前提示: ${JSON.stringify(promptAfterOldMetadata)}`);
    }

    await page.locator("#video-failure-primary").click();
    await page.waitForFunction(() => {
      const video = document.querySelector("#video-player");
      return video?.getAttribute("src")?.includes("v=v3") && !video.paused;
    });
    await page.waitForTimeout(5200);
    await simulateMediaError(page);
    await page.waitForFunction(() => {
      const video = document.querySelector("#video-player");
      return video?.getAttribute("src")?.includes("v=v4") && !video.paused;
    });
    await page.waitForTimeout(30);
    const recoveredAfterStablePlay = await page.evaluate(() => ({
      src: document.querySelector("#video-player").getAttribute("src"),
      failureHidden: document.querySelector("#video-failure").hidden,
    }));
    if (
      refreshCalls !== 3 ||
      !recoveredAfterStablePlay.src.includes("v=v4") ||
      !recoveredAfterStablePlay.failureHidden
    ) {
      throw new Error(
        `稳定播放后未恢复重试预算: ${JSON.stringify({
          ...recoveredAfterStablePlay,
          refreshCalls,
        })}`,
      );
    }

    await simulateMediaError(page);
    await page.waitForFunction(() =>
      document.querySelector("#video-failure-title")?.textContent?.includes("失效"),
    );
    await page.locator("#video-failure-secondary").click();
    await page.waitForFunction(() =>
      document.querySelector("#video-player")?.getAttribute("src")?.includes("/api/video/stream"),
    );
    await page.waitForTimeout(30);
    const fallback = await page.evaluate(() => {
      const video = document.querySelector("#video-player");
      return {
        src: video.getAttribute("src"),
        time: video.currentTime,
        paused: video.paused,
        rate: video.playbackRate,
        quality: document.querySelector("#quality-select").value,
        failureHidden: document.querySelector("#video-failure").hidden,
      };
    });
    if (
      refreshCalls !== 3 ||
      !fallback.src.includes("/api/video/stream") ||
      !fallback.src.includes("v=local-v1") ||
      fallback.time !== 22 ||
      fallback.paused ||
      fallback.rate !== 1.75 ||
      fallback.quality !== "source" ||
      !fallback.failureHidden
    ) {
      throw new Error(`本地回退未恢复播放状态: ${JSON.stringify(fallback)}`);
    }
    console.log("PASS: 重试预算、稳定播放重置、旧元数据隔离与本地回退");
    await page.close();
  }

  {
    const page = await context.newPage();
    await installMediaMocks(page);
    const initial = remoteState({
      title: "来源 A",
      version: "old-v1",
      localReady: false,
    });
    const staleRefresh = remoteState({
      title: "来源 A 旧响应",
      version: "stale-v2",
      localReady: false,
    });
    const sourceB = remoteState({
      title: "来源 B",
      version: "new-v1",
      localReady: false,
    });
    const sourceC = remoteState({
      title: "来源 C",
      version: "new-v2",
      localReady: false,
    });
    const refreshGates = [deferred(), deferred()];
    let refreshCalls = 0;
    await page.route("**/api/**", async (route) => {
      const url = new URL(route.request().url());
      await routeCommon(route, url, () => initial, {
        handle: async (target, requestUrl) => {
          if (requestUrl.pathname === "/api/video/open") {
            const body = target.request().postDataJSON();
            const nextState = String(body.url || "").endsWith("/source-c")
              ? sourceC
              : sourceB;
            await target.fulfill(json(nextState));
            return true;
          }
          if (requestUrl.pathname === "/api/process") {
            await target.fulfill(json({ job: { status: "complete", progress: 100 } }));
            return true;
          }
          if (requestUrl.pathname === "/api/video/preview/refresh") {
            const index = refreshCalls;
            refreshCalls += 1;
            const result = await refreshGates[index].promise;
            if (result.error) {
              await target.fulfill({
                status: 502,
                contentType: "application/json; charset=utf-8",
                body: JSON.stringify({ error: result.error }),
              });
            } else {
              await target.fulfill(json(result.state));
            }
            return true;
          }
          return false;
        },
      });
    });
    await page.goto(baseUrl, { waitUntil: "networkidle" });
    await page.waitForFunction(() =>
      document.querySelector("#video-player")?.getAttribute("src")?.includes("v=old-v1"),
    );
    await simulateMediaError(page);
    await page.waitForFunction(() =>
      document.querySelector("#video-failure-title")?.textContent?.includes("正在恢复"),
    );
    if (refreshCalls !== 1) throw new Error(`首次来源未发起刷新: ${refreshCalls}`);
    await page.evaluate(() => {
      document.querySelector("#video-player").dispatchEvent(new Event("loadedmetadata"));
    });
    const oldMetadataState = await page.evaluate(() => ({
      hidden: document.querySelector("#video-failure").hidden,
      title: document.querySelector("#video-failure-title").textContent,
    }));
    if (oldMetadataState.hidden || !oldMetadataState.title.includes("正在恢复")) {
      throw new Error(`恢复中的旧 loadedmetadata 影响了提示: ${JSON.stringify(oldMetadataState)}`);
    }

    await openSourceFromDialog(page, "https://example.test/source-b");
    await page.waitForFunction(() => {
      const src = document.querySelector("#video-player")?.getAttribute("src") || "";
      const title = document.querySelector("#video-file")?.textContent || "";
      return src.includes("v=new-v1") && title === "来源 B";
    });
    refreshGates[0].resolve({ state: staleRefresh });
    await page.waitForTimeout(80);
    const afterStaleSuccess = await page.evaluate(() => ({
      src: document.querySelector("#video-player").getAttribute("src"),
      title: document.querySelector("#video-file").textContent,
      failureHidden: document.querySelector("#video-failure").hidden,
    }));
    if (
      !afterStaleSuccess.src.includes("v=new-v1") ||
      afterStaleSuccess.title !== "来源 B" ||
      !afterStaleSuccess.failureHidden
    ) {
      throw new Error(`旧刷新成功响应覆盖了新来源: ${JSON.stringify(afterStaleSuccess)}`);
    }

    await simulateMediaError(page);
    await page.waitForFunction(() =>
      document.querySelector("#video-failure-title")?.textContent?.includes("正在恢复"),
    );
    if (refreshCalls !== 2) throw new Error(`新来源刷新计数不正确: ${refreshCalls}`);
    await openSourceFromDialog(page, "https://example.test/source-c");
    await page.waitForFunction(() => {
      const src = document.querySelector("#video-player")?.getAttribute("src") || "";
      const title = document.querySelector("#video-file")?.textContent || "";
      return src.includes("v=new-v2") && title === "来源 C";
    });
    refreshGates[1].resolve({ error: "旧来源刷新失败" });
    await page.waitForTimeout(80);
    const afterStaleFailure = await page.evaluate(() => ({
      src: document.querySelector("#video-player").getAttribute("src"),
      title: document.querySelector("#video-file").textContent,
      failureHidden: document.querySelector("#video-failure").hidden,
    }));
    if (
      refreshCalls !== 2 ||
      !afterStaleFailure.src.includes("v=new-v2") ||
      afterStaleFailure.title !== "来源 C" ||
      !afterStaleFailure.failureHidden
    ) {
      throw new Error(`旧刷新失败响应覆盖了新来源: ${JSON.stringify(afterStaleFailure)}`);
    }
    console.log("PASS: 旧刷新响应、旧失败与旧 loadedmetadata 均不影响新来源");
    await page.close();
  }

  {
    const page = await context.newPage();
    await installMediaMocks(page);
    const initial = remoteState({ localReady: false, version: "v1" });
    await page.route("**/api/**", async (route) => {
      const url = new URL(route.request().url());
      await routeCommon(route, url, () => initial);
    });
    await page.goto(baseUrl, { waitUntil: "networkidle" });
    await page.waitForFunction(() =>
      document.querySelector("#video-player")?.getAttribute("src")?.includes("v=v1"),
    );
    await page.locator("#playback-rate").selectOption("1.5");
    await page.evaluate(() => {
      const video = document.querySelector("#video-player");
      video.currentTime = 35;
      video.dispatchEvent(new Event("timeupdate"));
      window.__mockMetadataDelay = 500;
    });
    await page.locator("#play-toggle").click();
    await page.waitForFunction(() => !document.querySelector("#video-player").paused);
    await page.locator("#quality-select").selectOption("h480");
    await page.locator("#playback-rate").selectOption("1.75");
    await page.locator("#quality-select").selectOption("h720");
    await page.evaluate(() => {
      const video = document.querySelector("#video-player");
      if (video.error) throw new Error("新资源意外带有错误状态");
      if (video.readyState !== 0) throw new Error("新资源不应已就绪");
      video.dispatchEvent(new Event("error"));
      video.dispatchEvent(new Event("loadedmetadata"));
    });
    await page.waitForTimeout(50);
    if (!(await page.locator("#video-failure").isHidden())) {
      throw new Error("无错误码的旧 error 事件污染了新清晰度");
    }
    await page.waitForFunction(() => {
      const video = document.querySelector("#video-player");
      const src = video?.getAttribute("src") || "";
      return (
        src.includes("quality=h720") &&
        src.includes("r=2") &&
        video.readyState === 4 &&
        !video.paused
      );
    });
    await page.waitForTimeout(30);
    const switched = await page.evaluate(() => {
      const video = document.querySelector("#video-player");
      const audio = window.__audioInstances.at(-1);
      return {
        time: video.currentTime,
        paused: video.paused,
        rate: video.playbackRate,
        audioSrc: audio?.getAttribute("src") || "",
        audioTime: audio?.currentTime ?? -1,
        audioRate: audio?.playbackRate ?? -1,
        audioPaused: audio?.paused ?? true,
      };
    });
    if (
      switched.time !== 35 ||
      switched.paused ||
      switched.rate !== 1.75 ||
      !switched.audioSrc.includes("quality=h720") ||
      Math.abs(switched.audioTime - 35) > 0.5 ||
      switched.audioRate !== 1.75 ||
      switched.audioPaused
    ) {
      throw new Error(`连续清晰度切换未保留初始状态或当前倍速: ${JSON.stringify(switched)}`);
    }
    console.log("PASS: 连续清晰度切换保留初始进度并使用最新倍速");
    await page.close();
  }

  {
    const page = await context.newPage();
    await installMediaMocks(page);
    const base = remoteState({ localReady: false, version: "v1" });
    const initial = {
      ...base,
      job: jobState(base, { id: "generic-local-job", videoReady: false }),
    };
    let jobReady = false;
    let jobCalls = 0;
    let refreshCalls = 0;
    await page.route("**/api/**", async (route) => {
      const url = new URL(route.request().url());
      await routeCommon(route, url, () => initial, {
        handle: async (target, requestUrl) => {
          if (requestUrl.pathname === "/api/job") {
            jobCalls += 1;
            await target.fulfill(
              json(
                jobState(base, {
                  id: "generic-local-job",
                  videoReady: jobReady,
                  includePreview: !jobReady,
                }),
              ),
            );
            return true;
          }
          if (requestUrl.pathname === "/api/video/preview/refresh") {
            refreshCalls += 1;
            await target.fulfill({
              status: 502,
              contentType: "application/json; charset=utf-8",
              body: JSON.stringify({ error: "远程地址已过期" }),
            });
            return true;
          }
          return false;
        },
      });
    });
    await page.goto(baseUrl, { waitUntil: "networkidle" });
    await page.waitForFunction(() =>
      document.querySelector("#video-player")?.getAttribute("src")?.includes("v=v1"),
    );
    await simulateMediaError(page);
    await page.waitForFunction(() =>
      document.querySelector("#video-failure-title")?.textContent?.includes("失效"),
    );
    const beforeLocalReady = await page.evaluate(() => ({
      primary: document.querySelector("#video-failure-primary").textContent,
      secondaryHidden: document.querySelector("#video-failure-secondary").hidden,
    }));
    if (
      refreshCalls !== 1 ||
      beforeLocalReady.primary !== "重新打开链接" ||
      !beforeLocalReady.secondaryHidden
    ) {
      throw new Error(`本地未就绪时提示不正确: ${JSON.stringify(beforeLocalReady)}`);
    }
    jobReady = true;
    await page.waitForFunction(() => {
      const button = document.querySelector("#video-failure-secondary");
      return button && !button.hidden && button.textContent === "使用本地文件";
    });
    const afterLocalReady = await page.evaluate(() => ({
      primary: document.querySelector("#video-failure-primary").textContent,
      visible: document.querySelector("#video-failure").offsetParent !== null,
      secondary: document.querySelector("#video-failure-secondary").textContent,
      audioCount: window.__audioInstances.length,
      audioSrc: window.__audioInstances[0]?.getAttribute("src") ?? null,
      src: document.querySelector("#video-player").getAttribute("src"),
    }));
    if (
      !afterLocalReady.visible ||
      afterLocalReady.primary !== "重试远程播放" ||
      afterLocalReady.secondary !== "使用本地文件" ||
      afterLocalReady.audioCount !== 1 ||
      afterLocalReady.audioSrc !== null ||
      !afterLocalReady.src.includes("/api/video/preview") ||
      afterLocalReady.src.includes("/api/video/stream")
    ) {
      throw new Error(`本地就绪后未动态更新故障提示: ${JSON.stringify(afterLocalReady)}`);
    }
    await page.locator("#video-failure-secondary").click();
    await page.waitForFunction(() => {
      const video = document.querySelector("#video-player");
      return (
        video?.getAttribute("src")?.includes("/api/video/stream") &&
        video.getAttribute("src").includes("v=local-v1")
      );
    });
    await page.waitForTimeout(30);
    const fallback = await page.evaluate(() => ({
      src: document.querySelector("#video-player").getAttribute("src"),
      failureHidden: document.querySelector("#video-failure").hidden,
      quality: document.querySelector("#quality-select").value,
    }));
    if (
      jobCalls < 1 ||
      !fallback.src.includes("v=local-v1") ||
      fallback.quality !== "source" ||
      !fallback.failureHidden
    ) {
      throw new Error(`动态本地回退失败: ${JSON.stringify({ ...fallback, jobCalls })}`);
    }
    console.log("PASS: 通用远程提示会随 local_ready 动态补出本地回退");
    await page.close();
  }

  {
    const page = await context.newPage();
    await installMediaMocks(page);
    const tongjiQualities = [
      { id: "source", label: "原画", height: 0, has_separate_audio: false },
    ];
    const base = remoteState({
      kind: "tongji",
      localReady: false,
      version: "tongji-v1",
      qualities: tongjiQualities,
      selectedQuality: "source",
      audio: false,
    });
    const initial = {
      ...base,
      job: jobState(base, { id: "tongji-local-job", videoReady: false }),
    };
    const statusGate = deferred();
    const statusStarted = deferred();
    let jobReady = false;
    let refreshCalls = 0;
    let loginCalls = 0;
    let statusCalls = 0;
    await page.route("**/api/**", async (route) => {
      const url = new URL(route.request().url());
      await routeCommon(route, url, () => initial, {
        handle: async (target, requestUrl) => {
          if (requestUrl.pathname === "/api/job") {
            await target.fulfill(
              json(jobState(base, { id: "tongji-local-job", videoReady: jobReady })),
            );
            return true;
          }
          if (requestUrl.pathname === "/api/tongji/login") {
            loginCalls += 1;
            await target.fulfill(json({ opened: true }));
            return true;
          }
          if (requestUrl.pathname === "/api/tongji/status") {
            statusCalls += 1;
            statusStarted.resolve();
            await statusGate.promise;
            await target.fulfill(json({ logged_in: true }));
            return true;
          }
          if (requestUrl.pathname === "/api/video/preview/refresh") {
            refreshCalls += 1;
            await target.fulfill(
              json(
                remoteState({
                  kind: "tongji",
                  localReady: true,
                  version: "tongji-v2",
                  qualities: tongjiQualities,
                  selectedQuality: "source",
                  audio: false,
                }),
              ),
            );
            return true;
          }
          return false;
        },
      });
    });
    await page.goto(baseUrl, { waitUntil: "networkidle" });
    await page.waitForFunction(() =>
      document.querySelector("#video-player")?.getAttribute("src")?.includes("v=tongji-v1"),
    );
    await page.locator("#playback-rate").selectOption("1.25");
    await page.evaluate(() => {
      const video = document.querySelector("#video-player");
      video.currentTime = 19;
      video.dispatchEvent(new Event("timeupdate"));
    });
    await page.locator("#play-toggle").click();
    await page.waitForFunction(() => !document.querySelector("#video-player").paused);
    await simulateMediaError(page);
    await page.waitForFunction(() =>
      document.querySelector("#video-failure-title")?.textContent?.includes("登录状态"),
    );
    if (!(await page.locator("#video-failure-secondary").isHidden())) {
      throw new Error("同济本地文件未就绪时不应提前显示回退按钮");
    }
    await page.locator("#video-failure-primary").click();
    await statusStarted.promise;
    await page.waitForFunction(() =>
      document.querySelector("#video-failure-title")?.textContent?.includes("等待同济登录"),
    );
    if (!(await page.locator("#video-failure-secondary").isHidden())) {
      throw new Error("同济等待登录时本地文件未就绪却显示回退按钮");
    }
    jobReady = true;
    await page.waitForFunction(() => {
      const button = document.querySelector("#video-failure-secondary");
      return button && !button.hidden && button.textContent === "使用本地文件";
    });
    const waitingPrompt = await page.evaluate(() => ({
      title: document.querySelector("#video-failure-title").textContent,
      secondary: document.querySelector("#video-failure-secondary").textContent,
    }));
    if (
      !waitingPrompt.title.includes("等待同济登录") ||
      waitingPrompt.secondary !== "使用本地文件"
    ) {
      throw new Error(`同济等待提示未动态补出本地回退: ${JSON.stringify(waitingPrompt)}`);
    }
    await page.locator("#video-failure-secondary").click();
    await page.waitForFunction(() =>
      document.querySelector("#video-player")?.getAttribute("src")?.includes("/api/video/stream"),
    );
    statusGate.resolve();
    await page.waitForTimeout(100);
    await page.waitForTimeout(30);
    const fallback = await page.evaluate(() => {
      const video = document.querySelector("#video-player");
      return {
        src: video.getAttribute("src"),
        time: video.currentTime,
        paused: video.paused,
        rate: video.playbackRate,
        quality: document.querySelector("#quality-select").value,
        failureHidden: document.querySelector("#video-failure").hidden,
      };
    });
    if (
      refreshCalls !== 0 ||
      loginCalls !== 1 ||
      statusCalls !== 1 ||
      !fallback.src.includes("/api/video/stream") ||
      !fallback.src.includes("v=local-v1") ||
      fallback.time !== 19 ||
      fallback.paused ||
      fallback.rate !== 1.25 ||
      fallback.quality !== "source" ||
      !fallback.failureHidden
    ) {
      throw new Error(
        `同济等待登录回退或旧轮询隔离失败: ${JSON.stringify({
          ...fallback,
          refreshCalls,
          loginCalls,
          statusCalls,
        })}`,
      );
    }
    console.log("PASS: 同济等待登录可动态本地回退且旧登录轮询不覆盖状态");
    await page.close();
  }

  {
    const page = await context.newPage();
    await installMediaMocks(page);
    const mixedQualities = [
      { id: "h720", label: "720p", height: 720, has_separate_audio: true },
      { id: "h480", label: "480p", height: 480, has_separate_audio: false },
    ];
    const initial = remoteState({
      qualities: mixedQualities,
      selectedQuality: "h480",
      audio: true,
      version: "mixed-v1",
    });
    await page.route("**/api/**", async (route) => {
      const url = new URL(route.request().url());
      await routeCommon(route, url, () => initial);
    });
    await page.goto(baseUrl, { waitUntil: "networkidle" });
    await page.waitForFunction(() => {
      const video = document.querySelector("#video-player");
      return video?.getAttribute("src")?.includes("quality=h480") && video.readyState === 4;
    });
    await page.waitForTimeout(30);
    const withoutAudio = await page.evaluate(() => ({
      count: window.__audioInstances.length,
      videoMuted: document.querySelector("#video-player").muted,
    }));
    if (withoutAudio.count !== 0 || withoutAudio.videoMuted) {
      throw new Error(`has_separate_audio=false 时创建了音轨: ${JSON.stringify(withoutAudio)}`);
    }
    await page.locator("#quality-select").selectOption("h720");
    await page.waitForFunction(() => {
      const video = document.querySelector("#video-player");
      return (
        video?.getAttribute("src")?.includes("quality=h720") &&
        video.readyState === 4 &&
        window.__audioInstances.length >= 1
      );
    });
    await page.waitForTimeout(30);
    const withAudio = await page.evaluate(() => ({
      count: window.__audioInstances.length,
      videoMuted: document.querySelector("#video-player").muted,
      audioSrc: window.__audioInstances.at(-1).getAttribute("src") || "",
      audioRate: window.__audioInstances.at(-1).playbackRate,
    }));
    if (
      withAudio.count !== 1 ||
      !withAudio.videoMuted ||
      !withAudio.audioSrc.includes("/api/video/preview-audio") ||
      !withAudio.audioSrc.includes("quality=h720") ||
      withAudio.audioRate !== 1
    ) {
      throw new Error(`has_separate_audio=true 时未创建正确音轨: ${JSON.stringify(withAudio)}`);
    }
    await page.locator("#quality-select").selectOption("h480");
    await page.waitForFunction(() => {
      const video = document.querySelector("#video-player");
      return video?.getAttribute("src")?.includes("quality=h480") && video.readyState === 4;
    });
    await page.waitForTimeout(30);
    const audioDisposed = await page.evaluate(() => ({
      count: window.__audioInstances.length,
      audioSrc: window.__audioInstances[0].getAttribute("src"),
      videoMuted: document.querySelector("#video-player").muted,
    }));
    if (
      audioDisposed.count !== 1 ||
      audioDisposed.audioSrc !== null ||
      audioDisposed.videoMuted
    ) {
      throw new Error(`切回无独立音轨清晰度后未释放音轨: ${JSON.stringify(audioDisposed)}`);
    }
    await page.close();

    const legacyPage = await context.newPage();
    await installMediaMocks(legacyPage);
    const legacy = remoteState({
      qualities: [{ id: "source", label: "原画", height: 0 }],
      selectedQuality: "source",
      audio: true,
      version: "legacy-v1",
    });
    await legacyPage.route("**/api/**", async (route) => {
      const url = new URL(route.request().url());
      await routeCommon(route, url, () => legacy);
    });
    await legacyPage.goto(baseUrl, { waitUntil: "networkidle" });
    await legacyPage.waitForFunction(() => {
      const video = document.querySelector("#video-player");
      return video?.getAttribute("src")?.includes("v=legacy-v1") && video.readyState === 4;
    });
    await legacyPage.waitForTimeout(30);
    const legacyAudio = await legacyPage.evaluate(() => ({
      count: window.__audioInstances.length,
      audioSrc: window.__audioInstances.at(-1)?.getAttribute("src") || "",
      videoMuted: document.querySelector("#video-player").muted,
    }));
    if (
      legacyAudio.count !== 1 ||
      !legacyAudio.audioSrc.includes("/api/video/preview-audio") ||
      !legacyAudio.audioSrc.includes("quality=source") ||
      !legacyAudio.videoMuted
    ) {
      throw new Error(`旧响应缺少 has_separate_audio 时未兼容全局音轨: ${JSON.stringify(legacyAudio)}`);
    }
    console.log("PASS: 独立音轨按所选清晰度加载并兼容旧全局音轨字段");
    await legacyPage.close();
  }

  {
    const page = await context.newPage();
    await installMediaMocks(page);
    const initialBase = remoteState({
      title: "旧来源",
      version: "old-v1",
      localReady: false,
    });
    const initial = {
      ...initialBase,
      job: jobState(initialBase, { id: "old-job", videoReady: false }),
    };
    const newState = remoteState({
      title: "新来源",
      version: "new-v1",
      localReady: false,
    });
    const newJob = jobState(newState, { id: "new-job", videoReady: false });
    const staleJob = jobState(
      remoteState({ title: "污染来源", version: "polluted-v1", localReady: false }),
      { id: "old-job", videoReady: true },
    );
    const oldPollGate = deferred();
    const oldPollStarted = deferred();
    await page.route("**/api/**", async (route) => {
      const url = new URL(route.request().url());
      await routeCommon(route, url, () => initial, {
        handle: async (target, requestUrl) => {
          if (requestUrl.pathname === "/api/job") {
            const jobId = requestUrl.searchParams.get("id");
            if (jobId === "old-job") {
              oldPollStarted.resolve();
              await target.fulfill(json(await oldPollGate.promise));
              return true;
            }
            if (jobId === "new-job") {
              await target.fulfill(json(newJob));
              return true;
            }
          }
          if (requestUrl.pathname === "/api/video/open") {
            await target.fulfill(json(newState));
            return true;
          }
          if (requestUrl.pathname === "/api/process") {
            await target.fulfill(json({ job: newJob }));
            return true;
          }
          return false;
        },
      });
    });
    await page.goto(baseUrl, { waitUntil: "networkidle" });
    await page.waitForFunction(() =>
      document.querySelector("#video-player")?.getAttribute("src")?.includes("v=old-v1"),
    );
    await oldPollStarted.promise;
    await openSourceFromDialog(page, "https://example.test/poll-new-source");
    await page.waitForFunction(() => {
      const src = document.querySelector("#video-player")?.getAttribute("src") || "";
      const title = document.querySelector("#video-file")?.textContent || "";
      return (
        src.includes("v=new-v1") &&
        title === "新来源" &&
        document.querySelector("#job-status")?.textContent?.includes("8%")
      );
    });
    oldPollGate.resolve(staleJob);
    await page.waitForTimeout(150);
    const afterLateSuccess = await page.evaluate(() => ({
      src: document.querySelector("#video-player").getAttribute("src"),
      title: document.querySelector("#video-file").textContent,
      status: document.querySelector("#job-status").textContent,
    }));
    if (
      !afterLateSuccess.src.includes("v=new-v1") ||
      afterLateSuccess.title !== "新来源" ||
      !afterLateSuccess.status.includes("8%")
    ) {
      throw new Error(`旧 job 成功响应污染了 openVideo 新来源: ${JSON.stringify(afterLateSuccess)}`);
    }
    await page.close();
  }

  {
    const page = await context.newPage();
    await installMediaMocks(page);
    const initialBase = remoteState({
      title: "上传前视频",
      version: "before-v1",
      localReady: false,
    });
    const initial = {
      ...initialBase,
      job: jobState(initialBase, { id: "old-upload-job", videoReady: false }),
    };
    const uploadedState = localState({ title: "上传新视频", version: "upload-v1" });
    const uploadedJob = jobState(uploadedState, {
      id: "upload-job",
      videoReady: false,
      includePreview: false,
    });
    const oldPollGate = deferred();
    const oldPollStarted = deferred();
    let uploadCalls = 0;
    await page.route("**/api/**", async (route) => {
      const url = new URL(route.request().url());
      await routeCommon(route, url, () => initial, {
        handle: async (target, requestUrl) => {
          if (requestUrl.pathname === "/api/job") {
            const jobId = requestUrl.searchParams.get("id");
            if (jobId === "old-upload-job") {
              oldPollStarted.resolve();
              const outcome = await oldPollGate.promise;
              await target.fulfill({
                status: 502,
                contentType: "application/json; charset=utf-8",
                body: JSON.stringify({ error: outcome.error }),
              });
              return true;
            }
            if (jobId === "upload-job") {
              await target.fulfill(json(uploadedJob));
              return true;
            }
          }
          if (requestUrl.pathname === "/api/upload-video") {
            uploadCalls += 1;
            await target.fulfill(json(uploadedState));
            return true;
          }
          if (requestUrl.pathname === "/api/process") {
            await target.fulfill(json({ job: uploadedJob }));
            return true;
          }
          return false;
        },
      });
    });
    await page.goto(baseUrl, { waitUntil: "networkidle" });
    await page.waitForFunction(() =>
      document.querySelector("#video-player")?.getAttribute("src")?.includes("v=before-v1"),
    );
    await oldPollStarted.promise;
    await page.locator("#open-video").click();
    await page.locator("#local-video-input").setInputFiles({
      name: "upload-new.mp4",
      mimeType: "video/mp4",
      buffer: Buffer.from("video"),
    });
    await page.waitForFunction(() => {
      const src = document.querySelector("#video-player")?.getAttribute("src") || "";
      const title = document.querySelector("#video-file")?.textContent || "";
      return (
        src.includes("/api/video/stream") &&
        src.includes("v=upload-v1") &&
        title === "上传新视频" &&
        document.querySelector("#job-status")?.textContent?.includes("8%")
      );
    });
    oldPollGate.resolve({ error: "旧轮询失败" });
    await page.waitForTimeout(150);
    const afterLateError = await page.evaluate(() => ({
      src: document.querySelector("#video-player").getAttribute("src"),
      title: document.querySelector("#video-file").textContent,
      status: document.querySelector("#job-status").textContent,
      processHidden: document.querySelector("#process-video").hidden,
    }));
    if (
      uploadCalls !== 1 ||
      !afterLateError.src.includes("v=upload-v1") ||
      afterLateError.title !== "上传新视频" ||
      !afterLateError.status.includes("8%") ||
      afterLateError.status.includes("失败") ||
      !afterLateError.processHidden
    ) {
      throw new Error(`旧 job 错误响应污染了 uploadLocalVideo 新来源: ${JSON.stringify(afterLateError)}`);
    }
    console.log("PASS: 新来源落地后旧 job 成功与失败响应均被丢弃");
    await page.close();
  }

  {
    const page = await context.newPage();
    await installMediaMocks(page);
    const initial = remoteState({
      title: "当前来源",
      version: "current-v1",
      localReady: false,
    });
    const expectedJob = jobState(initial, {
      id: "expected-job",
      videoReady: false,
    });
    const wrongJob = jobState(
      remoteState({ title: "错误任务", version: "wrong-v1", localReady: true }),
      { id: "other-job", status: "failed", videoReady: true },
    );
    const pollStarted = deferred();
    let pollCalls = 0;
    await page.route("**/api/**", async (route) => {
      const url = new URL(route.request().url());
      await routeCommon(route, url, () => initial, {
        handle: async (target, requestUrl) => {
          if (requestUrl.pathname === "/api/process") {
            await target.fulfill(json({ job: expectedJob }));
            return true;
          }
          if (requestUrl.pathname === "/api/job") {
            pollCalls += 1;
            pollStarted.resolve();
            await target.fulfill(json(wrongJob));
            return true;
          }
          return false;
        },
      });
    });
    await page.goto(baseUrl, { waitUntil: "networkidle" });
    await page.waitForFunction(() =>
      document.querySelector("#video-player")?.getAttribute("src")?.includes("v=current-v1"),
    );
    await page.locator("#process-video").click();
    await pollStarted.promise;
    await page.waitForTimeout(150);
    const afterMismatch = await page.evaluate(() => ({
      src: document.querySelector("#video-player").getAttribute("src"),
      status: document.querySelector("#job-status").textContent,
    }));
    if (
      pollCalls !== 1 ||
      !afterMismatch.src.includes("v=current-v1") ||
      !afterMismatch.status.includes("8%") ||
      afterMismatch.status.includes("失败")
    ) {
      throw new Error(`job id 不匹配的响应污染了当前任务: ${JSON.stringify(afterMismatch)}`);
    }
    console.log("PASS: 轮询响应必须匹配当前 job id");
    await page.close();
  }

  {
    const page = await context.newPage();
    await installMediaMocks(page);
    const initialBase = remoteState({
      title: "完成旧来源",
      version: "complete-old-v1",
      localReady: false,
    });
    const runningJob = jobState(initialBase, {
      id: "complete-job",
      videoReady: false,
    });
    const completeJob = jobState(initialBase, {
      id: "complete-job",
      status: "complete",
      videoReady: false,
    });
    const initial = { ...initialBase, job: runningJob };
    const newState = remoteState({
      title: "完成新来源",
      version: "complete-new-v1",
      localReady: false,
    });
    const newJob = jobState(newState, {
      id: "complete-new-job",
      videoReady: false,
    });
    const refreshStateGate = deferred();
    const refreshStateStarted = deferred();
    let stateCalls = 0;
    await page.route("**/api/**", async (route) => {
      const url = new URL(route.request().url());
      if (url.pathname === "/api/state") {
        stateCalls += 1;
        if (stateCalls === 1) {
          await route.fulfill(json(initial));
        } else {
          refreshStateStarted.resolve();
          await route.fulfill(json(await refreshStateGate.promise));
        }
        return;
      }
      await routeCommon(route, url, () => initial, {
        handle: async (target, requestUrl) => {
          if (requestUrl.pathname === "/api/job") {
            const jobId = requestUrl.searchParams.get("id");
            await target.fulfill(
              json(jobId === "complete-job" ? completeJob : newJob),
            );
            return true;
          }
          if (requestUrl.pathname === "/api/video/open") {
            await target.fulfill(json(newState));
            return true;
          }
          if (requestUrl.pathname === "/api/process") {
            await target.fulfill(json({ job: newJob }));
            return true;
          }
          return false;
        },
      });
    });
    await page.goto(baseUrl, { waitUntil: "networkidle" });
    await page.waitForFunction(() =>
      document.querySelector("#video-player")?.getAttribute("src")?.includes("v=complete-old-v1"),
    );
    await refreshStateStarted.promise;
    await openSourceFromDialog(page, "https://example.test/complete-new-source");
    await page.waitForFunction(() => {
      const src = document.querySelector("#video-player")?.getAttribute("src") || "";
      const title = document.querySelector("#video-file")?.textContent || "";
      return (
        src.includes("v=complete-new-v1") &&
        title === "完成新来源" &&
        document.querySelector("#job-status")?.textContent?.includes("8%")
      );
    });
    refreshStateGate.resolve(initial);
    await page.waitForTimeout(150);
    const afterStaleComplete = await page.evaluate(() => ({
      src: document.querySelector("#video-player").getAttribute("src"),
      title: document.querySelector("#video-file").textContent,
      status: document.querySelector("#job-status").textContent,
    }));
    if (
      stateCalls !== 2 ||
      !afterStaleComplete.src.includes("v=complete-new-v1") ||
      afterStaleComplete.title !== "完成新来源" ||
      !afterStaleComplete.status.includes("8%") ||
      afterStaleComplete.status.includes("完成")
    ) {
      throw new Error(
        `旧 complete 刷新状态覆盖了新来源: ${JSON.stringify({
          ...afterStaleComplete,
          stateCalls,
        })}`,
      );
    }
    console.log("PASS: complete 轮询后的旧状态刷新不会覆盖新来源");
    await page.close();
  }

  {
    const page = await context.newPage();
    await installMediaMocks(page);
    const initial = localState({ title: "本地重试视频", version: "retry-v1" });
    await page.route("**/api/**", async (route) => {
      const url = new URL(route.request().url());
      await routeCommon(route, url, () => initial);
    });
    await page.goto(baseUrl, { waitUntil: "networkidle" });
    await page.waitForFunction(() => {
      const video = document.querySelector("#video-player");
      return (
        video?.getAttribute("src")?.includes("/api/video/stream") &&
        video.getAttribute("src").includes("v=retry-v1") &&
        video.readyState === 4
      );
    });
    await simulateMediaError(page);
    await page.waitForFunction(() => {
      const video = document.querySelector("#video-player");
      return (
        video?.getAttribute("src")?.includes("_retry=") &&
        video.readyState === 4
      );
    });
    const retrySrc = await page.evaluate(() =>
      document.querySelector("#video-player").getAttribute("src"),
    );
    await simulateMediaError(page);
    await page.waitForFunction(() => {
      const empty = document.querySelector("#video-empty");
      return (
        empty &&
        !empty.hidden &&
        empty.querySelector("strong")?.textContent?.includes("无法播放")
      );
    });
    const firstErrorView = await page.evaluate(() => ({
      src: document.querySelector("#video-player").getAttribute("src"),
      emptyHidden: document.querySelector("#video-empty").hidden,
      title: document.querySelector("#video-empty strong").textContent,
    }));
    await page.waitForTimeout(850);
    const afterWait = await page.evaluate(() => ({
      src: document.querySelector("#video-player").getAttribute("src"),
      emptyHidden: document.querySelector("#video-empty").hidden,
      title: document.querySelector("#video-empty strong").textContent,
    }));
    if (
      firstErrorView.src !== retrySrc ||
      afterWait.src !== retrySrc ||
      firstErrorView.emptyHidden ||
      afterWait.emptyHidden ||
      !afterWait.title.includes("无法播放")
    ) {
      throw new Error(
        `本地内部重试未限制为一次: ${JSON.stringify({
          retrySrc,
          firstErrorView,
          afterWait,
        })}`,
      );
    }
    console.log("PASS: 本地文件两次失败只内部重试一次并显示最终错误");
    await page.close();
  }
} finally {
  await browser?.close();
  server.kill();
  if (!server.killed) await once(server, "exit").catch(() => {});
}
