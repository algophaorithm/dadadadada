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
const port = Number(process.env.JIJI_TEST_PORT || 18766);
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
      // Retry while the local static server starts.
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
let jobComplete = false;
try {
  await waitForServer();
  browser = await chromium.launch({ executablePath: edge, headless: true });
  const page = await browser.newPage();

  await page.route("**/api/**", async (route) => {
    const url = new URL(route.request().url());
    if (url.pathname === "/api/state") {
      await route.fulfill(
        json({
          video: { source: "", title: "", available: false, remote: false },
          workdir: "",
          job: null,
        }),
      );
      return;
    }
    if (url.pathname === "/api/config") {
      await route.fulfill(
        json({
          llm: {
            provider: "OpenAI 兼容",
            model: "test-model",
            base_url: "http://127.0.0.1:11434/v1",
          },
          vision: { enabled: true },
          asr: { engine: "local" },
        }),
      );
      return;
    }
    if (url.pathname === "/api/timeline") {
      await route.fulfill(json({ segments: [], mode: "pending" }));
      return;
    }
    if (url.pathname === "/api/note") {
      await route.fulfill(
        json(
          jobComplete
            ? {
                ready: true,
                phase: "complete",
                html: "<h1>讲义完成</h1><p>课程内容已经整理完成。</p>",
                pdf_ready: true,
              }
            : { ready: false, phase: "pending" },
        ),
      );
      return;
    }
    if (url.pathname === "/api/video/open") {
      await route.fulfill(
        json({
          video: {
            source: "https://example.test/lecture.mp4",
            title: "测试课程",
            available: true,
            remote: true,
            stream_url: "/api/video/preview",
          },
          workdir: "",
          job: null,
        }),
      );
      return;
    }
    if (url.pathname === "/api/process") {
      await route.fulfill(
        json({
          job: {
            id: "job-progress-test",
            status: "running",
            progress: 2,
            message: "正在准备",
            workdir: "test-workdir",
          },
        }),
      );
      return;
    }
    if (url.pathname === "/api/job") {
      await route.fulfill(
        json({
          id: "job-progress-test",
          status: jobComplete ? "complete" : "running",
          progress: jobComplete ? 100 : 2,
          message: jobComplete ? "生成完成" : "正在准备",
          workdir: "test-workdir",
        }),
      );
      return;
    }
    await route.fulfill({ status: 204, body: "" });
  });

  await page.goto(baseUrl, { waitUntil: "networkidle" });
  await page.locator("#open-video").click();
  await page.locator("#video-url").fill("https://example.test/lecture.mp4");
  await page.locator("#use-url").click();
  await page.waitForFunction(
    () => document.querySelector("#job-status")?.textContent?.includes("正在准备"),
    null,
    { timeout: 5000 },
  );
  await page.waitForTimeout(1100);

  const noteText = (await page.locator("#note-content").innerText()).trim();
  const noteStatus = (await page.locator("#note-status").innerText()).trim();
  if (noteText.includes("还没有课程笔记")) {
    throw new Error(
      `BUG: task is running but notes still show the idle empty state (status="${noteStatus}")`,
    );
  }
  if (!/(正在|准备|转写|分析|生成)/.test(`${noteText} ${noteStatus}`)) {
    throw new Error(
      `BUG: notes do not show generation progress (text="${noteText}", status="${noteStatus}")`,
    );
  }
  if (process.env.NOTE_PROGRESS_SCREENSHOT) {
    await page.screenshot({
      path: path.resolve(projectRoot, process.env.NOTE_PROGRESS_SCREENSHOT),
      fullPage: true,
    });
  }
  console.log(`PASS: notes show progress while task runs (status="${noteStatus}")`);

  jobComplete = true;
  await page.waitForFunction(
    () => document.querySelector("#note-content")?.textContent?.includes("讲义完成"),
    null,
    { timeout: 5000 },
  );
  console.log("PASS: completed note replaces the progress state");
} finally {
  await browser?.close();
  server.kill();
  if (!server.killed) await once(server, "exit").catch(() => {});
}
