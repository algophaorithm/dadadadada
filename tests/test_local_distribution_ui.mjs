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
const port = Number(process.env.JIJI_TEST_PORT || 18767);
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
      // Retry while the static server starts.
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

let browser;
try {
  await waitForServer();
  browser = await chromium.launch({ executablePath: edge, headless: true });
  const page = await browser.newPage();
  let loggedIn = false;
  await page.route("**/api/**", async (route) => {
    const url = new URL(route.request().url());
    if (url.pathname.startsWith("/api/tongji/")) {
      if (url.pathname.endsWith("/login")) {
        loggedIn = true;
        await route.fulfill(json({ opened: true }));
      } else {
        if (url.pathname.endsWith("/logout")) loggedIn = false;
        await route.fulfill(json({ logged_in: loggedIn }));
      }
      return;
    }
    if (url.pathname === "/api/state") {
      await route.fulfill(
        json({
          video: { title: "", available: false, remote: false },
          job: null,
        }),
      );
      return;
    }
    if (url.pathname === "/api/config") {
      await route.fulfill(
        json({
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
        }),
      );
      return;
    }
    if (url.pathname === "/api/timeline") {
      await route.fulfill(json({ segments: [], mode: "pending" }));
      return;
    }
    if (url.pathname === "/api/note") {
      await route.fulfill(json({ ready: false, phase: "pending" }));
      return;
    }
    if (url.pathname === "/api/materials") {
      await route.fulfill(json({ materials: [] }));
      return;
    }
    await route.fulfill({ status: 204, body: "" });
  });

  await page.goto(baseUrl, { waitUntil: "networkidle" });
  await page.locator("#empty-open-video").click();
  const input = page.locator("#video-url");
  await input.fill("https://look.tongji.edu.cn/livingroom?course_id=1&sub_id=2");
  const status = page.locator("#tongji-status");
  await status.filter({ hasText: "未登录" }).waitFor();
  await page.locator("#tongji-login").click();
  await status.filter({ hasText: "手动登录" }).waitFor();
  await status.filter({ hasText: "已登录" }).waitFor({ timeout: 8000 });
  await page.locator("#tongji-refresh").click();
  await status.filter({ hasText: "已登录" }).waitFor();
  await page.locator("#tongji-logout").click();
  await status.filter({ hasText: "未登录" }).waitFor();
  await input.fill("https://example.org/video.mp4");
  if (await page.locator("#tongji-panel").isVisible()) throw new Error("同济状态区未隐藏");
  await page.keyboard.press("Escape");
  console.log("PASS: 同济链接识别、登录、刷新、清除与切换");
  await page.locator("#api-toggle").click();

  if (!(await page.locator("#llm-mode-field").isHidden())) {
    throw new Error("Local distribution still shows the LLM platform/custom selector");
  }
  if (!(await page.locator("#asr-mode-field").isHidden())) {
    throw new Error("Local distribution still shows the ASR platform/custom selector");
  }
  if (await page.locator("#asr-engine").isDisabled()) {
    throw new Error("ASR engine selector is unexpectedly disabled");
  }
  if (!(await page.locator("#asr-cloud-fields").isHidden())) {
    throw new Error("Cloud ASR fields should be hidden for local Whisper");
  }

  await page.locator("#asr-engine").selectOption("cloud");
  if (await page.locator("#asr-cloud-fields").isHidden()) {
    throw new Error("Cloud ASR fields did not appear after selecting cloud ASR");
  }

  if (process.env.LOCAL_UI_SCREENSHOT) {
    await page.screenshot({
      path: path.resolve(projectRoot, process.env.LOCAL_UI_SCREENSHOT),
      fullPage: true,
    });
  }
  console.log("PASS: local distribution hides platform model selectors");
  console.log("PASS: ASR engine can switch between local and cloud");
} finally {
  await browser?.close();
  server.kill();
  if (!server.killed) await once(server, "exit").catch(() => {});
}
