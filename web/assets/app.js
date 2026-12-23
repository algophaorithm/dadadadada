(() => {
  "use strict";

  const $ = (selector, root = document) => root.querySelector(selector);
  const $$ = (selector, root = document) => Array.from(root.querySelectorAll(selector));
  const PREVIEW_STREAM_URL = "/api/video/preview";
  const PREVIEW_AUDIO_URL = "/api/video/preview-audio";
  const PLAYBACK_RATES = [0.75, 1, 1.25, 1.5, 1.75, 2];
  const REMOTE_STABLE_PLAY_MS = 5000;

  const dom = {
    video: $("#video-player"),
    videoStage: $("#video-stage"),
    videoEmpty: $("#video-empty"),
    videoFile: $("#video-file"),
    titlebarFile: $("#titlebar-file"),
    openFeedback: $("#open-feedback"),
    feedbackDialog: $("#feedback-dialog"),
    feedbackForm: $("#feedback-form"),
    feedbackLocalCard: $("#feedback-local-card"),
    closeFeedback: $("#close-feedback"),
    closeFeedbackLocal: $("#close-feedback-local"),
    closeFeedbackLocalFooter: $("#close-feedback-local-footer"),
    feedbackQrImage: $("#feedback-qr-image"),
    feedbackQrPlaceholder: $("#feedback-qr-placeholder"),
    cancelFeedback: $("#cancel-feedback"),
    feedbackQq: $("#feedback-qq"),
    feedbackContent: $("#feedback-content"),
    feedbackContentCount: $("#feedback-content-count"),
    feedbackImagePicker: $("#feedback-image-picker"),
    feedbackImageInput: $("#feedback-image-input"),
    feedbackImageList: $("#feedback-image-list"),
    feedbackMessage: $("#feedback-message"),
    submitFeedback: $("#submit-feedback"),
    openMaterials: $("#open-materials"),
    materialsDialog: $("#materials-dialog"),
    materialsCard: $("#materials-dialog .materials-card"),
    closeMaterials: $("#close-materials"),
    closeMaterialsFooter: $("#close-materials-footer"),
    materialPicker: $("#material-picker"),
    materialInput: $("#material-input"),
    materialCount: $("#material-count"),
    materialsProgress: $("#materials-progress"),
    materialsProgressLabel: $("#materials-progress-label"),
    materialsMessage: $("#materials-message"),
    materialsList: $("#materials-list"),
    notesPanel: $(".notes-panel"),
    sourceCard: $("#source-dialog .dialog-card"),
    openVideo: $("#open-video"),
    emptyOpenVideo: $("#empty-open-video"),
    processVideo: $("#process-video"),
    jobStatus: $("#job-status"),
    jobProgress: $("#job-progress"),
    progressTrack: $(".progress-track"),
    progressValue: $("#progress-value"),
    playToggle: $("#play-toggle"),
    currentTime: $("#current-time"),
    duration: $("#duration"),
    seek: $("#seek"),
    volume: $("#volume"),
    muteToggle: $("#mute-toggle"),
    qualitySelect: $("#quality-select"),
    playbackRate: $("#playback-rate"),
    fullscreen: $("#fullscreen"),
    videoFailure: $("#video-failure"),
    videoFailureTitle: $("#video-failure-title"),
    videoFailureMessage: $("#video-failure-message"),
    videoFailurePrimary: $("#video-failure-primary"),
    videoFailureSecondary: $("#video-failure-secondary"),
    videoFailureClose: $("#video-failure-close"),
    timestampList: $("#timestamp-list"),
    timestampEmpty: $("#timestamp-empty"),
    timestampCount: $("#timestamp-count"),
    noteContent: $("#note-content"),
    noteStatus: $("#note-status"),
    openPdf: $("#open-pdf"),
    askForm: $("#ask-form"),
    askInput: $("#ask-input"),
    askButton: $("#ask-button"),
    answer: $("#answer"),
    apiToggle: $("#api-toggle"),
    apiToggleLabel: $("#api-toggle-label"),
    apiContent: $("#api-content"),
    apiSummary: $("#api-summary"),
    apiStatus: $("#api-status"),
    llmMode: $("#llm-mode"),
    llmModeField: $("#llm-mode-field"),
    llmSourceNote: $("#llm-source-note"),
    llmProvider: $("#llm-provider"),
    llmModel: $("#llm-model"),
    modelMenu: $("#llm-model-menu"),
    modelMenuToggle: $("#model-menu-toggle"),
    llmBaseUrl: $("#llm-base-url"),
    llmApiKey: $("#llm-api-key"),
    llmKeyState: $("#llm-key-state"),
    modelDetectState: $("#model-detect-state"),
    visionEnabled: $("#vision-enabled"),
    visionState: $("#vision-state"),
    asrMode: $("#asr-mode"),
    asrModeField: $("#asr-mode-field"),
    asrSourceNote: $("#asr-source-note"),
    asrSectionNote: $("#asr-section-note"),
    asrEngine: $("#asr-engine"),
    asrCloudFields: $("#asr-cloud-fields"),
    asrCloudBaseUrl: $("#asr-cloud-base-url"),
    asrCloudModel: $("#asr-cloud-model"),
    asrCloudApiKey: $("#asr-cloud-api-key"),
    asrCloudKeyState: $("#asr-cloud-key-state"),
    configMessage: $("#config-message"),
    saveConfig: $("#save-config"),
    testLlm: $("#test-llm"),
    sourceDialog: $("#source-dialog"),
    browseLocal: $("#browse-local"),
    localVideoInput: $("#local-video-input"),
    videoUrl: $("#video-url"),
    useUrl: $("#use-url"),
    toast: $("#toast"),
  };

  const app = {
    state: null,
    config: null,
    timeline: [],
    timelineMode: "pending",
    job: null,
    pollTimer: null,
    timestampNodes: [],
    activeSegment: -1,
    toastTimer: null,
    lastRenderedNote: "",
    noteReady: false,
    modelDiscoveryTimer: null,
    modelDiscoverySeq: 0,
    discoveredModels: [],
    liveWorkdir: "",
    lastLiveRefresh: 0,
    pollSeq: 0,
    pollJobId: "",
    videoRetryCount: 0,
    videoRetryTimer: null,
    videoStallTimer: null,
    previewAudio: null,
    userMuted: false,
    userVolume: 1,
    pendingResume: null,
    playback: {
      rate: 1,
      quality: "",
      mode: "",
      kind: "",
      revision: 0,
      generation: 0,
      refreshSeq: 0,
      resourceToken: 0,
      resourceStarted: false,
      resourceController: null,
      activeResource: null,
      audioResourceToken: 0,
      remoteHandled: false,
      refreshing: false,
      failureMode: "",
      failureDetail: "",
      failureGeneration: 0,
      stableTimer: null,
      activeConfig: null,
    },
    feedbackImages: [],
    materials: [],
    materialsUploading: false,
    localDistribution: false,
  };

  function icon(name) {
    return `<i data-lucide="${name}" aria-hidden="true"></i>`;
  }

  function refreshIcons() {
    if (window.lucide && typeof window.lucide.createIcons === "function") {
      window.lucide.createIcons();
    }
  }

  function formatTime(value) {
    const seconds = Math.max(0, Number(value) || 0);
    const total = Math.floor(seconds);
    const hours = Math.floor(total / 3600);
    const minutes = Math.floor((total % 3600) / 60);
    const secs = total % 60;
    if (hours > 0) {
      return `${String(hours).padStart(2, "0")}:${String(minutes).padStart(2, "0")}:${String(secs).padStart(2, "0")}`;
    }
    return `${String(minutes).padStart(2, "0")}:${String(secs).padStart(2, "0")}`;
  }

  function isLocalApi(baseUrl) {
    return /^https?:\/\/(127\.0\.0\.1|localhost|\[::1\])/i.test(
      String(baseUrl || "").trim(),
    );
  }

  function normalizeBaseUrl(value) {
    return String(value || "").trim().replace(/\/+$/, "");
  }

  function canDiscoverModels(baseUrl, apiKey, allowShortKey = false) {
    if (dom.llmMode.value !== "custom") return false;
    const normalized = normalizeBaseUrl(baseUrl);
    if (!/^https?:\/\//i.test(normalized)) return false;
    const typedKey = String(apiKey || "").trim();
    if (isLocalApi(normalized) || typedKey.length >= 8) return true;
    if (allowShortKey && typedKey) return true;
    const savedBaseUrl = normalizeBaseUrl(app.config?.llm?.base_url);
    return Boolean(app.config?.llm?.configured && normalized === savedBaseUrl);
  }

  function syncModelMenuSelection() {
    if (!dom.modelMenu) return;
    const current = dom.llmModel.value.trim();
    dom.modelMenu.querySelectorAll(".model-option").forEach((option) => {
      option.setAttribute("aria-selected", String(option.dataset.model === current));
    });
  }

  function setModelMenuOpen(open) {
    if (!dom.modelMenu || !dom.modelMenuToggle || !dom.llmModel) return;
    const shouldOpen = Boolean(open && dom.modelMenu.childElementCount);
    dom.modelMenu.hidden = !shouldOpen;
    dom.modelMenuToggle.setAttribute("aria-expanded", String(shouldOpen));
    dom.llmModel.setAttribute("aria-expanded", String(shouldOpen));
    if (shouldOpen) syncModelMenuSelection();
  }

  function renderModelOptions(models) {
    app.discoveredModels = Array.isArray(models) ? models : [];
    if (!dom.modelMenu) return;
    dom.modelMenu.innerHTML = "";
    if (!app.discoveredModels.length) {
      const empty = document.createElement("div");
      empty.className = "model-menu-empty";
      empty.textContent = "暂未检测到可用模型，可手动输入模型名";
      dom.modelMenu.appendChild(empty);
      setModelMenuOpen(false);
      return;
    }
    app.discoveredModels.forEach((name) => {
      const option = document.createElement("button");
      option.type = "button";
      option.className = "model-option";
      option.dataset.model = name;
      option.setAttribute("role", "option");
      option.setAttribute("aria-selected", "false");
      option.textContent = name;
      option.addEventListener("click", (event) => {
        event.preventDefault();
        event.stopPropagation();
        dom.llmModel.value = name;
        setModelMenuOpen(false);
        dom.llmModel.focus();
      });
      dom.modelMenu.appendChild(option);
    });
    setModelMenuOpen(false);
  }

  async function openModelMenu() {
    if (dom.llmMode.value !== "custom") {
      setText(dom.modelDetectState, "平台模型由管理员维护");
      return;
    }
    const baseUrl = dom.llmBaseUrl.value.trim();
    const apiKey = dom.llmApiKey.value.trim();
    if (!app.discoveredModels.length) {
      if (canDiscoverModels(baseUrl, apiKey, true)) {
        await discoverModels(true);
      } else {
        renderModelOptions([]);
      }
    }
    setModelMenuOpen(true);
  }

  function toggleModelMenu(event) {
    event?.preventDefault();
    event?.stopPropagation();
    if (!dom.modelMenu.hidden) {
      setModelMenuOpen(false);
      return;
    }
    openModelMenu();
  }

  function scheduleModelDiscovery(delay = 800, allowShortKey = false) {
    clearTimeout(app.modelDiscoveryTimer);
    if (dom.llmMode.value !== "custom") {
      setText(dom.modelDetectState, "平台模型由管理员维护");
      return;
    }
    const baseUrl = dom.llmBaseUrl.value.trim();
    const apiKey = dom.llmApiKey.value.trim();
    if (!baseUrl) {
      setText(dom.modelDetectState, "填写 Base URL 后自动获取可用模型");
      return;
    }
    if (!/^https?:\/\//i.test(baseUrl)) {
      setText(dom.modelDetectState, "Base URL 需要以 http:// 或 https:// 开头");
      return;
    }
    if (!canDiscoverModels(baseUrl, apiKey, allowShortKey)) {
      setText(dom.modelDetectState, "填写 API Key 后自动获取可用模型");
      return;
    }
    app.modelDiscoveryTimer = setTimeout(() => discoverModels(allowShortKey), delay);
  }

  async function discoverModels(allowShortKey = false) {
    if (dom.llmMode.value !== "custom") return;
    const baseUrl = dom.llmBaseUrl.value.trim();
    const apiKey = dom.llmApiKey.value.trim();
    if (!canDiscoverModels(baseUrl, apiKey, allowShortKey)) return;

    const requestId = ++app.modelDiscoverySeq;
    renderModelOptions([]);
    setText(dom.modelDetectState, "正在获取可用模型…");
    try {
      const data = await requestJson("/api/models", {
        method: "POST",
        body: JSON.stringify({
          llm: {
            mode: "custom",
            provider: dom.llmProvider.value,
            base_url: baseUrl,
            api_key: apiKey,
          },
        }),
      });
      if (requestId !== app.modelDiscoverySeq) return;
      const models = Array.from(
        new Set(
          (Array.isArray(data.models) ? data.models : [])
            .map((name) => String(name || "").trim())
            .filter(Boolean),
        ),
      );
      renderModelOptions(models);
      if (!models.length) {
        setText(dom.modelDetectState, "未发现可用模型，可手动输入模型名");
        return;
      }
      if (!dom.llmModel.value.trim() && models.length === 1) {
        dom.llmModel.value = models[0];
      }
      setText(
        dom.modelDetectState,
        `已发现 ${models.length} 个可用模型，可在模型输入框中选择`,
      );
    } catch (error) {
      if (requestId !== app.modelDiscoverySeq) return;
      renderModelOptions([]);
      setText(
        dom.modelDetectState,
        `自动检测失败：${String(error.message || "无法读取模型列表").slice(0, 100)}`,
      );
    }
  }

  function setText(element, value) {
    if (element) element.textContent = value == null ? "" : String(value);
  }

  function showToast(message, kind = "info") {
    if (!dom.toast) return;
    dom.toast.textContent = message;
    dom.toast.dataset.kind = kind;
    dom.toast.hidden = false;
    clearTimeout(app.toastTimer);
    app.toastTimer = setTimeout(() => {
      dom.toast.hidden = true;
    }, 4200);
  }

  function formatBytes(value) {
    const bytes = Math.max(0, Number(value) || 0);
    if (bytes < 1024) return `${bytes} B`;
    if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
    return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
  }

  function setMaterialsMessage(message, kind = "") {
    if (!dom.materialsMessage) return;
    dom.materialsMessage.textContent = message || "";
    dom.materialsMessage.dataset.kind = kind;
  }

  function setMaterialsProgress(ratio, label = "正在上传资料…") {
    if (!dom.materialsProgress) return;
    const visible = ratio !== null && ratio !== undefined;
    dom.materialsProgress.hidden = !visible;
    if (!visible) return;
    const value = Math.min(100, Math.max(0, Math.round(Number(ratio) * 100)));
    const fill = $(".materials-progress-track span", dom.materialsProgress);
    if (fill) fill.style.width = `${value}%`;
    setText(dom.materialsProgressLabel, `${label} ${value}%`);
  }

  function renderMaterials() {
    if (!dom.materialsList) return;
    const materials = Array.isArray(app.materials) ? app.materials : [];
    setText(dom.materialCount, String(materials.length));
    if (dom.materialCount) dom.materialCount.hidden = materials.length === 0;
    dom.materialsList.replaceChildren();
    if (!materials.length) {
      const empty = document.createElement("div");
      empty.className = "materials-empty";
      empty.textContent = "还没有上传学习资料。上传后可辅助生成课程结构和讲义。";
      dom.materialsList.appendChild(empty);
      refreshIcons();
      return;
    }

    materials.forEach((material) => {
      const item = document.createElement("div");
      item.className = "material-item";

      const fileIcon = document.createElement("span");
      fileIcon.className = "material-file-icon";
      fileIcon.innerHTML = icon("file-text");

      const copy = document.createElement("div");
      copy.className = "material-copy";
      const name = document.createElement("strong");
      name.textContent = material.filename || "未命名资料";
      name.title = material.filename || "";
      const detail = document.createElement("small");
      detail.textContent = `${formatBytes(material.size)} · 提取 ${Number(
        material.char_count || 0,
      ).toLocaleString()} 字`;
      copy.append(name, detail);

      const remove = document.createElement("button");
      remove.type = "button";
      remove.className = "icon-button material-delete";
      remove.title = "删除资料";
      remove.setAttribute("aria-label", `删除 ${material.filename || "资料"}`);
      remove.innerHTML = icon("trash-2");
      remove.addEventListener("click", () => removeMaterial(material));

      item.append(fileIcon, copy, remove);
      dom.materialsList.appendChild(item);
    });
    refreshIcons();
  }

  async function loadMaterials() {
    const data = await requestJson("/api/materials");
    app.materials = Array.isArray(data.materials) ? data.materials : [];
    renderMaterials();
    return app.materials;
  }

  async function openMaterialsDialog() {
    setMaterialsMessage("");
    setMaterialsProgress(null);
    if (dom.materialsDialog) dom.materialsDialog.showModal();
    try {
      await loadMaterials();
    } catch (error) {
      setMaterialsMessage(error.message, "error");
    }
  }

  function uploadMaterialFile(file, onProgress) {
    return new Promise((resolve, reject) => {
      const request = new XMLHttpRequest();
      request.open(
        "POST",
        `/api/upload-material?filename=${encodeURIComponent(file.name)}`,
      );
      request.withCredentials = true;
      request.setRequestHeader(
        "Content-Type",
        file.type || "application/octet-stream",
      );
      request.upload.addEventListener("progress", (event) => {
        if (event.lengthComputable && event.total > 0) {
          onProgress(event.loaded / event.total);
        }
      });
      request.addEventListener("load", () => {
        let data = {};
        try {
          data = JSON.parse(request.responseText || "{}");
        } catch {
          data = {};
        }
        if (request.status >= 200 && request.status < 300) {
          resolve(data);
          return;
        }
        reject(
          new Error(
            data.error || `资料上传失败（HTTP ${request.status || "未知"}）`,
          ),
        );
      });
      request.addEventListener("error", () => {
        reject(new Error("资料上传失败，请检查网络连接"));
      });
      request.addEventListener("abort", () => {
        reject(new Error("资料上传已取消"));
      });
      request.send(file);
    });
  }

  async function uploadMaterials(files) {
    const selected = Array.from(files || []).filter(Boolean);
    if (!selected.length || app.materialsUploading) return;
    const allowedExtensions = /\.(pdf|pptx|docx|txt|md|png|jpe?g|webp|bmp)$/i;
    const imageExtensions = /\.(png|jpe?g|webp|bmp)$/i;
    const remaining = Math.max(0, 8 - app.materials.length);
    if (selected.length > remaining) {
      const message = `每个工作区最多保存 8 份资料，当前还可上传 ${remaining} 份。`;
      setMaterialsMessage(message, "error");
      showToast(message, "error");
      return;
    }
    for (const file of selected) {
      if (!allowedExtensions.test(file.name)) {
        const message = `不支持 ${file.name}；支持 PDF、PPTX、DOCX、TXT、Markdown 及常见图片（旧版 .ppt 请先另存为 .pptx）。`;
        setMaterialsMessage(message, "error");
        showToast(message, "error");
        return;
      }
      if (file.size > 20 * 1024 * 1024) {
        const message = `${file.name} 超过 20 MB 限制。`;
        setMaterialsMessage(message, "error");
        showToast(message, "error");
        return;
      }
    }

    app.materialsUploading = true;
    dom.materialPicker.disabled = true;
    setMaterialsMessage("");
    const dialogClosed = !dom.materialsDialog || !dom.materialsDialog.open;
    if (dialogClosed) {
      showToast(`正在上传 ${selected.length} 份资料并提取文字…`, "info");
    }
    try {
      for (let index = 0; index < selected.length; index += 1) {
        const file = selected[index];
        setMaterialsProgress(0, `正在上传 ${index + 1}/${selected.length}：${file.name}`);
        const data = await uploadMaterialFile(file, (ratio) => {
          let extractHint = "";
          if (/\.pdf$/i.test(file.name)) {
            extractHint = "并检测扫描页";
          } else if (imageExtensions.test(file.name)) {
            extractHint = "并识别图片文字";
          }
          const label = ratio >= 0.999
            ? `上传完成，正在提取文字${extractHint}`
            : `正在上传 ${index + 1}/${selected.length}：${file.name}`;
          setMaterialsProgress(ratio, label);
        });
        app.materials = Array.isArray(data.materials) ? data.materials : app.materials;
        renderMaterials();
      }
      setMaterialsProgress(null);
      setMaterialsMessage("资料已保存，扫描版 PDF 与图片已自动执行 OCR。若已有笔记，请点击“重新生成”让笔记吸收新资料。", "success");
      showToast(`已上传 ${selected.length} 份学习资料`, "success");
      syncProcessButton();
    } catch (error) {
      setMaterialsProgress(null);
      setMaterialsMessage(error.message, "error");
      showToast(error.message, "error");
    } finally {
      app.materialsUploading = false;
      dom.materialPicker.disabled = false;
      dom.materialInput.value = "";
    }
  }

  /**
   * 为指定容器绑定文件拖拽上传交互（含防闪烁计数与高亮态）。
   */
  function bindFileDropZone(element, onFiles) {
    if (!element) return;
    let dragDepth = 0;

    const hasFiles = (event) => {
      const types = event.dataTransfer?.types;
      return Boolean(types && Array.from(types).includes("Files"));
    };

    const clearHighlight = () => {
      dragDepth = 0;
      element.classList.remove("is-dragover");
    };

    element.addEventListener("dragenter", (event) => {
      if (!hasFiles(event)) return;
      event.preventDefault();
      dragDepth += 1;
      element.classList.add("is-dragover");
    });

    element.addEventListener("dragover", (event) => {
      if (!hasFiles(event)) return;
      event.preventDefault();
      if (event.dataTransfer) {
        event.dataTransfer.dropEffect = "copy";
      }
      element.classList.add("is-dragover");
    });

    element.addEventListener("dragleave", (event) => {
      if (!hasFiles(event)) return;
      dragDepth = Math.max(0, dragDepth - 1);
      if (dragDepth === 0) {
        element.classList.remove("is-dragover");
      }
    });

    element.addEventListener("drop", (event) => {
      if (!hasFiles(event)) return;
      event.preventDefault();
      event.stopPropagation();
      clearHighlight();
      const files = event.dataTransfer?.files;
      if (files && files.length) {
        onFiles(files);
      }
    });
  }

  async function removeMaterial(material) {
    if (!material?.id) return;
    if (!window.confirm(`确定删除“${material.filename || "这份资料"}”吗？`)) return;
    try {
      const data = await requestJson("/api/material/delete", {
        method: "POST",
        body: JSON.stringify({ id: material.id }),
      });
      app.materials = Array.isArray(data.materials) ? data.materials : [];
      renderMaterials();
      setMaterialsMessage("资料已删除。若已有笔记，请点击“重新生成”同步更新。", "success");
      showToast("学习资料已删除", "success");
      syncProcessButton();
    } catch (error) {
      setMaterialsMessage(error.message, "error");
      showToast(error.message, "error");
    }
  }

  function clearFeedbackMessage() {
    setText(dom.feedbackMessage, "");
  }

  function setFeedbackMessage(message) {
    setText(dom.feedbackMessage, message);
  }

  function renderFeedbackImages() {
    if (!dom.feedbackImageList) return;
    dom.feedbackImageList.replaceChildren();
    dom.feedbackImageList.hidden = app.feedbackImages.length === 0;
    app.feedbackImages.forEach((item, index) => {
      const card = document.createElement("div");
      card.className = "feedback-image-item";
      const image = document.createElement("img");
      image.src = item.preview;
      image.alt = item.file.name || `反馈图片 ${index + 1}`;
      const remove = document.createElement("button");
      remove.type = "button";
      remove.className = "feedback-image-remove";
      remove.setAttribute("aria-label", `移除图片 ${index + 1}`);
      remove.textContent = "×";
      remove.addEventListener("click", () => {
        URL.revokeObjectURL(item.preview);
        app.feedbackImages.splice(index, 1);
        renderFeedbackImages();
      });
      card.append(image, remove);
      dom.feedbackImageList.appendChild(card);
    });
  }

  function addFeedbackImages(files) {
    const supported = new Set([
      "image/png",
      "image/jpeg",
      "image/webp",
      "image/gif",
    ]);
    const next = Array.from(files || []);
    let rejected = "";
    let totalBytes = app.feedbackImages.reduce(
      (sum, item) => sum + item.file.size,
      0,
    );

    for (const file of next) {
      if (app.feedbackImages.length >= 6) {
        rejected = "最多添加 6 张图片";
        break;
      }
      if (!supported.has(file.type)) {
        rejected = "仅支持 PNG、JPEG、WebP 或 GIF 图片";
        continue;
      }
      if (file.size > 5 * 1024 * 1024) {
        rejected = "单张图片不能超过 5 MB";
        continue;
      }
      if (totalBytes + file.size > 15 * 1024 * 1024) {
        rejected = "图片总大小不能超过 15 MB";
        break;
      }
      app.feedbackImages.push({
        file,
        preview: URL.createObjectURL(file),
      });
      totalBytes += file.size;
    }

    renderFeedbackImages();
    if (rejected) showToast(rejected, "error");
  }

  function resetFeedbackForm() {
    if (dom.feedbackForm) dom.feedbackForm.reset();
    app.feedbackImages.forEach((item) => URL.revokeObjectURL(item.preview));
    app.feedbackImages = [];
    renderFeedbackImages();
    setText(dom.feedbackContentCount, "0 / 5000");
    clearFeedbackMessage();
    if (dom.feedbackImageInput) dom.feedbackImageInput.value = "";
    if (dom.submitFeedback) {
      dom.submitFeedback.disabled = false;
      dom.submitFeedback.innerHTML = `${icon("send")}提交反馈`;
      refreshIcons();
    }
  }

  function openFeedbackDialog() {
    if (!dom.feedbackDialog) return;
    const isLocalQrMode = Boolean(app.localDistribution && dom.feedbackLocalCard);
    if (dom.feedbackForm) dom.feedbackForm.hidden = isLocalQrMode;
    if (dom.feedbackLocalCard) dom.feedbackLocalCard.hidden = !isLocalQrMode;
    if (isLocalQrMode && dom.feedbackQrImage && dom.feedbackQrImage.complete) {
      const hasImage = dom.feedbackQrImage.naturalWidth > 0;
      dom.feedbackQrImage.hidden = !hasImage;
      if (dom.feedbackQrPlaceholder) dom.feedbackQrPlaceholder.hidden = hasImage;
    }
    if (!isLocalQrMode) {
      clearFeedbackMessage();
    }
    dom.feedbackDialog.showModal();
    if (!isLocalQrMode) {
      setTimeout(() => dom.feedbackQq?.focus(), 0);
    }
  }

  function readFileAsDataUrl(file) {
    return new Promise((resolve, reject) => {
      const reader = new FileReader();
      reader.onload = () => resolve(String(reader.result || ""));
      reader.onerror = () => reject(new Error(`无法读取图片：${file.name}`));
      reader.readAsDataURL(file);
    });
  }

  async function submitFeedback(event) {
    event.preventDefault();
    const qq = dom.feedbackQq.value.trim();
    const content = dom.feedbackContent.value.trim();
    if (!/^[1-9]\d{4,11}$/.test(qq)) {
      setFeedbackMessage("请填写有效的 QQ 号");
      dom.feedbackQq.focus();
      return;
    }
    if (!content && app.feedbackImages.length === 0) {
      setFeedbackMessage("请填写反馈内容或添加图片");
      dom.feedbackContent.focus();
      return;
    }

    clearFeedbackMessage();
    dom.submitFeedback.disabled = true;
    dom.submitFeedback.textContent = "提交中…";
    try {
      const images = await Promise.all(
        app.feedbackImages.map(async (item) => ({
          name: item.file.name,
          type: item.file.type,
          data_url: await readFileAsDataUrl(item.file),
        })),
      );
      await requestJson("/api/feedback", {
        method: "POST",
        body: JSON.stringify({ qq, content, images }),
      });
      dom.feedbackDialog.close();
      resetFeedbackForm();
      showToast("反馈已提交，感谢你的帮助", "success");
    } catch (error) {
      setFeedbackMessage(error.message || "反馈提交失败");
    } finally {
      if (!dom.submitFeedback.disabled) return;
      dom.submitFeedback.disabled = false;
      dom.submitFeedback.innerHTML = `${icon("send")}提交反馈`;
      refreshIcons();
    }
  }

  async function requestJson(url, options = {}) {
    const response = await fetch(url, {
      ...options,
      credentials: "same-origin",
      headers: {
        "Content-Type": "application/json",
        ...(options.headers || {}),
      },
    });
    let data = null;
    try {
      data = await response.json();
    } catch {
      data = {};
    }
    if (!response.ok) {
      const error = new Error(data.error || `请求失败（${response.status}）`);
      error.code = data.code || "";
      error.status = response.status;
      throw error;
    }
    return data;
  }

  function setJobStatus(text, kind = "") {
    if (!dom.jobStatus) return;
    setText(dom.jobStatus, text);
    dom.jobStatus.classList.toggle("is-running", kind === "running");
    dom.jobStatus.classList.toggle("is-error", kind === "error");
  }

  function setJobProgress(progress, message = "") {
    const value = Math.max(0, Math.min(100, Number(progress) || 0));
    if (dom.jobProgress) dom.jobProgress.hidden = false;
    if (dom.progressValue) dom.progressValue.style.width = `${value}%`;
    if (dom.progressTrack) dom.progressTrack.setAttribute("aria-valuenow", String(value));
    if (message) {
      setJobStatus(`${value}% · ${message}`, "running");
    } else {
      setJobStatus(`${value}%`, "running");
    }
    if (!app.noteReady) {
      renderNoteProgress(message || "正在生成课程笔记", value);
    }
  }

  function setVideoEmpty(show, title, description) {
    if (!dom.videoEmpty) return;
    dom.videoEmpty.hidden = !show;
    if (show) {
      const strong = $("strong", dom.videoEmpty);
      const p = $("p", dom.videoEmpty);
      if (title) setText(strong, title);
      if (description) setText(p, description);
    }
    dom.videoStage.classList.toggle("is-ready", !show);
  }

  function updatePlayIcon() {
    const paused = dom.video.paused || dom.video.ended;
    dom.playToggle.innerHTML = icon(paused ? "play" : "pause");
    refreshIcons();
    dom.playToggle.setAttribute("aria-label", paused ? "播放视频" : "暂停视频");
  }

  function isPlayInterrupted(error) {
    return (
      error?.name === "AbortError" ||
      /interrupted by a call to pause\(\)/i.test(String(error?.message || ""))
    );
  }

  async function playMedia(media) {
    if (!media) return false;
    try {
      const request = media.play();
      if (request && typeof request.then === "function") {
        await request;
      }
      return true;
    } catch (error) {
      if (isPlayInterrupted(error)) return false;
      throw error;
    }
  }

  function updateVolumeIcon() {
    const muted = hasPreviewAudio()
      ? app.previewAudio.muted || app.previewAudio.volume === 0
      : dom.video.muted || dom.video.volume === 0;
    dom.muteToggle.innerHTML = icon(muted ? "volume-x" : "volume-2");
    refreshIcons();
    dom.muteToggle.setAttribute("aria-label", muted ? "取消静音" : "静音");
  }

  function applyVolume(value, { unmute = false } = {}) {
    const volume = Math.max(0, Math.min(1, Number(value) || 0));
    app.userVolume = volume;
    if (unmute && volume > 0) app.userMuted = false;
    dom.video.volume = volume;
    dom.video.muted = hasPreviewAudio() ? true : app.userMuted;
    if (app.previewAudio) {
      app.previewAudio.volume = volume;
      app.previewAudio.muted = app.userMuted;
    }
    if (dom.volume) {
      dom.volume.value = String(volume);
      dom.volume.setAttribute("aria-valuetext", `${Math.round(volume * 100)}%`);
    }
    updateVolumeIcon();
  }

  function toggleMuted() {
    app.userMuted = !app.userMuted;
    if (!app.userMuted && app.userVolume === 0) app.userVolume = 0.7;
    applyVolume(app.userVolume);
  }

  function applyPlaybackRate(value) {
    const numeric = Number(value);
    const rate = PLAYBACK_RATES.includes(numeric) ? numeric : 1;
    app.playback.rate = rate;
    for (const media of [dom.video, app.previewAudio]) {
      if (!media) continue;
      media.defaultPlaybackRate = rate;
      media.playbackRate = rate;
      try {
        media.preservesPitch = true;
      } catch {
        // Browsers without Web Audio pitch preservation ignore this flag.
      }
    }
    if (dom.playbackRate) dom.playbackRate.value = String(rate);
  }

  function qualityOptions(video) {
    const raw = Array.isArray(video?.qualities) ? video.qualities : [];
    const options = raw
      .filter((item) => item && item.id)
      .map((item) => ({
        id: String(item.id),
        label: String(item.label || "原画"),
        height: Number(item.height) || 0,
        has_separate_audio:
          typeof item.has_separate_audio === "boolean"
            ? item.has_separate_audio
            : null,
      }));
    if (options.length) return options;
    return [{ id: "source", label: "原画", height: 0, has_separate_audio: null }];
  }

  function selectedQualityOption(video) {
    const options = qualityOptions(video);
    return (
      options.find((item) => item.id === app.playback.quality) ||
      options.find((item) => item.id === String(video?.selected_quality || "")) ||
      options[0]
    );
  }

  function previewAudioSourceUrl(video) {
    const selected = selectedQualityOption(video);
    if (selected?.has_separate_audio === false) return "";
    if (selected?.has_separate_audio === true) {
      return (
        String(video?.preview_audio_url || video?.audio_stream_url || "") ||
        PREVIEW_AUDIO_URL
      );
    }
    return String(video?.preview_audio_url || video?.audio_stream_url || "");
  }

  function isRemoteVideo(video) {
    return (
      video?.kind === "remote" ||
      video?.kind === "tongji" ||
      String(video?.stream_url || "").startsWith(PREVIEW_STREAM_URL)
    );
  }

  function hasUsableRemotePreview(video) {
    return (
      isRemoteVideo(video) &&
      Boolean(video?.stream_url) &&
      Boolean(
        video?.available ||
        (Array.isArray(video?.qualities) && video.qualities.length > 0),
      )
    );
  }

  function localPlaybackConfig(video) {
    return {
      ...(video || {}),
      available: true,
      remote: false,
      stream_url:
        String(video?.local_stream_url || "") ||
        (isRemoteVideo(video) ? "/api/video/stream" : String(video?.stream_url || "")),
      preview_audio_url: "",
      version:
        String(video?.local_version || "") ||
        (isRemoteVideo(video) ? "" : String(video?.version || "")),
      qualities: [
        { id: "source", label: "原画", height: 0, has_separate_audio: false },
      ],
      selected_quality: "source",
      kind: "local",
      local_ready: true,
    };
  }

  function remotePlaybackConfig(video) {
    const options = qualityOptions(video);
    if (!options.some((item) => item.id === app.playback.quality)) {
      const preferred = String(video?.selected_quality || "");
      app.playback.quality = options.some((item) => item.id === preferred)
        ? preferred
        : options[0].id;
    }
    return {
      ...(video || {}),
      available: true,
      remote: true,
      stream_url: PREVIEW_STREAM_URL,
      preview_audio_url: previewAudioSourceUrl(video),
      qualities: options,
      selected_quality: app.playback.quality,
      kind: video?.kind === "tongji" ? "tongji" : "remote",
    };
  }

  function selectActivePlayback(video) {
    if (!video) return null;
    const remoteAvailable = hasUsableRemotePreview(video);
    if (remoteAvailable && (app.playback.mode !== "local" || !video.local_ready)) {
      return remotePlaybackConfig(video);
    }
    if (video.local_ready) return localPlaybackConfig(video);
    if (video.available && video.stream_url) {
      return isRemoteVideo(video)
        ? remotePlaybackConfig(video)
        : localPlaybackConfig(video);
    }
    return null;
  }

  function renderPlaybackOptions(video) {
    if (!dom.qualitySelect) return;
    const options = qualityOptions(video);
    const selected = qualityOptions(video).some(
      (item) => item.id === app.playback.quality,
    )
      ? app.playback.quality
      : String(video?.selected_quality || options[0].id);
    app.playback.quality = options.some((item) => item.id === selected)
      ? selected
      : options[0].id;
    dom.qualitySelect.replaceChildren(
      ...options.map((item) => {
        const option = document.createElement("option");
        option.value = item.id;
        option.textContent = item.label;
        return option;
      }),
    );
    dom.qualitySelect.value = app.playback.quality;
    dom.qualitySelect.disabled = options.length <= 1 || video?.kind === "local";
    dom.qualitySelect.title =
      options.length > 1
        ? "切换清晰度"
        : `${options[0].label}（仅此清晰度）`;
    dom.qualitySelect.setAttribute("aria-label", dom.qualitySelect.title);
    applyPlaybackRate(app.playback.rate);
  }

  function updateSingleQualityLabelFromMedia() {
    if (!dom.qualitySelect || dom.qualitySelect.options.length !== 1) return;
    if (!["remote", "tongji"].includes(app.playback.kind)) return;
    const height = Math.round(Number(dom.video.videoHeight) || 0);
    if (height <= 0) return;
    const label = `${height}p`;
    const option = dom.qualitySelect.options[0];
    if (option.textContent !== label) option.textContent = label;
    dom.qualitySelect.title = `${label}（仅此清晰度）`;
    dom.qualitySelect.setAttribute("aria-label", dom.qualitySelect.title);
  }

  function hideVideoFailureDom() {
    if (!dom.videoFailure) return;
    dom.videoFailure.hidden = true;
    dom.videoFailurePrimary.onclick = null;
    dom.videoFailureSecondary.onclick = null;
  }

  function clearVideoFailure() {
    app.playback.failureMode = "";
    app.playback.failureDetail = "";
    app.playback.failureGeneration = 0;
    hideVideoFailureDom();
  }

  function showVideoFailure({
    title = "远程视频暂时无法播放",
    message = "",
    primaryLabel = "",
    primaryAction = null,
    secondaryLabel = "",
    secondaryAction = null,
    closeable = true,
  } = {}) {
    if (!dom.videoFailure) return;
    setText(dom.videoFailureTitle, title);
    setText(dom.videoFailureMessage, message);
    dom.videoFailurePrimary.hidden = !primaryLabel;
    dom.videoFailurePrimary.disabled = false;
    setText(dom.videoFailurePrimary, primaryLabel);
    dom.videoFailurePrimary.onclick = primaryAction;
    dom.videoFailureSecondary.hidden = !secondaryLabel;
    dom.videoFailureSecondary.disabled = false;
    setText(dom.videoFailureSecondary, secondaryLabel);
    dom.videoFailureSecondary.onclick = secondaryAction;
    dom.videoFailureClose.hidden = !closeable;
    dom.videoFailure.hidden = false;
  }

  function renderVideoFailure() {
    const mode = app.playback.failureMode;
    const generation = app.playback.failureGeneration;
    if (!mode || generation !== app.playback.generation) {
      hideVideoFailureDom();
      return;
    }
    const localReady = Boolean(app.state?.video?.local_ready);
    const fallbackLabel = localReady ? "使用本地文件" : "";
    const fallbackAction = localReady
      ? () => switchToLocalFallback(generation)
      : null;
    const detail = app.playback.failureDetail;
    dom.videoFailureClose.onclick = null;

    if (mode === "remote_recovering") {
      showVideoFailure({
        title: "正在恢复远程播放",
        message:
          detail ||
          "远程播放地址可能已经失效，正在自动重新解析。本地下载和 AI 处理不受影响。",
        secondaryLabel: fallbackLabel,
        secondaryAction: fallbackAction,
        closeable: false,
      });
      return;
    }
    if (mode === "tongji_relogin") {
      showVideoFailure({
        title: "等待同济登录",
        message:
          detail ||
          "请在打开的专用 Edge 窗口中完成登录，登录成功后会自动恢复播放。",
        secondaryLabel: fallbackLabel,
        secondaryAction: fallbackAction,
        closeable: false,
      });
      return;
    }
    if (mode === "tongji_expired") {
      showVideoFailure({
        title: "登录状态可能已过期",
        message:
          detail ||
          (localReady
            ? "同济录课地址已失效。重新登录后会自动恢复当前清晰度、播放位置和倍速，也可以先切换本地文件继续观看。"
            : "同济录课地址已失效。请重新登录，成功后会自动恢复当前清晰度、播放位置和倍速。"),
        primaryLabel: "重新登录",
        primaryAction: () => reloginTongjiForPlayback(generation),
        secondaryLabel: fallbackLabel,
        secondaryAction: fallbackAction,
        closeable: true,
      });
    } else {
      showVideoFailure({
        title: "远程播放地址已失效",
        message:
          detail ||
          (localReady
            ? "远程播放地址已经失效。可以重新解析远程地址，或直接使用已经下载好的本地文件继续观看。"
            : "远程播放地址已经失效，请重新打开课程链接。"),
        primaryLabel: localReady ? "重试远程播放" : "重新打开链接",
        primaryAction: localReady
          ? () => retryRemoteFromPrompt(generation)
          : () => openSourceDialogFromFailure(generation),
        secondaryLabel: fallbackLabel,
        secondaryAction: fallbackAction,
        closeable: true,
      });
    }
    dom.videoFailureClose.onclick = () => {
      if (generation !== app.playback.generation) return;
      clearVideoFailure();
      app.playback.remoteHandled = false;
    };
  }

  function setVideoFailure(mode, detail = "") {
    app.playback.failureMode = mode;
    app.playback.failureDetail = String(detail || "");
    app.playback.failureGeneration = app.playback.generation;
    renderVideoFailure();
  }

  function resetPlayback() {
    clearTimeout(app.videoRetryTimer);
    app.videoRetryTimer = null;
    app.videoRetryCount = 0;
    app.pendingResume = null;
    app.playback.generation += 1;
    app.playback.refreshSeq += 1;
    app.playback.refreshing = false;
    app.playback.revision += 1;
    app.playback.quality = "";
    app.playback.mode = "";
    app.playback.kind = "";
    app.playback.remoteHandled = false;
    app.playback.activeConfig = null;
    clearVideoFailure();
    dom.video.pause();
    releaseVideoResource();
    disposePreviewAudio();
    dom.video.removeAttribute("src");
    dom.video.load();
    dom.video.muted = app.userMuted;
    dom.video.volume = app.userVolume;
    applyPlaybackRate(app.playback.rate);
    updatePlayIcon();
  }

  function syncSeek() {
    const duration = Number.isFinite(dom.video.duration) ? dom.video.duration : 0;
    dom.seek.max = String(duration);
    dom.seek.value = String(Math.min(dom.video.currentTime || 0, duration || 0));
    setText(dom.currentTime, formatTime(dom.video.currentTime));
    setText(dom.duration, formatTime(duration));
    updateActiveTimestamp(dom.video.currentTime || 0);
  }

  function hasPreviewAudio() {
    return Boolean(app.previewAudio && app.previewAudio.getAttribute("src"));
  }

  function disposePreviewAudio() {
    const audio = app.previewAudio;
    app.previewAudio = null;
    app.playback.audioResourceToken = 0;
    if (!audio) return;
    audio.pause();
    audio.removeAttribute("src");
    audio.load();
  }

  function setPreviewAudio(
    audioUrl,
    { token = app.playback.resourceToken, generation = app.playback.generation } = {},
  ) {
    if (!audioUrl) {
      disposePreviewAudio();
      dom.video.muted = app.userMuted;
      dom.video.volume = app.userVolume;
      applyPlaybackRate(app.playback.rate);
      return;
    }
    if (
      app.previewAudio &&
      app.previewAudio.getAttribute("src") === audioUrl &&
      app.playback.audioResourceToken === token
    ) {
      dom.video.muted = true;
      app.previewAudio.volume = app.userVolume;
      app.previewAudio.muted = app.userMuted;
      if (dom.volume) dom.volume.value = String(app.userVolume);
      applyPlaybackRate(app.playback.rate);
      updateVolumeIcon();
      return;
    }
    disposePreviewAudio();
    const audio = new Audio();
    app.previewAudio = audio;
    app.playback.audioResourceToken = token;
    audio.preload = "auto";
    audio.addEventListener("volumechange", updateVolumeIcon);
    audio.addEventListener("error", () => {
      if (
        audio !== app.previewAudio ||
        token !== app.playback.resourceToken ||
        generation !== app.playback.generation
      ) {
        return;
      }
      handleVideoFailure({ resourceToken: token, generation });
    });
    audio.src = audioUrl;
    audio.load();
    dom.video.muted = true;
    audio.volume = app.userVolume;
    audio.muted = app.userMuted;
    if (dom.volume) dom.volume.value = String(app.userVolume);
    applyPlaybackRate(app.playback.rate);
    updateVolumeIcon();
  }

  function syncPreviewAudio(shouldPlay) {
    if (!hasPreviewAudio()) return;
    const audio = app.previewAudio;
    const target = Number(dom.video.currentTime) || 0;
    if (Number.isFinite(target) && Math.abs(audio.currentTime - target) > 0.45) {
      try {
        audio.currentTime = target;
      } catch {
        // Audio metadata may still be loading; the next timeupdate will retry.
      }
    }
    audio.playbackRate = dom.video.playbackRate || 1;
    if (shouldPlay && audio.paused) {
      audio.play().catch(() => {});
    } else if (!shouldPlay && !audio.paused) {
      audio.pause();
    }
  }

  function clearRemoteStallCheck() {
    clearTimeout(app.videoStallTimer);
    app.videoStallTimer = null;
  }

  function clearStablePlaybackCheck() {
    clearTimeout(app.playback.stableTimer);
    app.playback.stableTimer = null;
  }

  function releaseVideoResource() {
    clearRemoteStallCheck();
    clearStablePlaybackCheck();
    if (app.playback.resourceController) {
      app.playback.resourceController.abort();
      app.playback.resourceController = null;
    }
    app.playback.resourceToken += 1;
    app.playback.resourceStarted = false;
    app.playback.audioResourceToken = 0;
    app.playback.activeResource = null;
  }

  function isCurrentVideoResource(token, generation) {
    return (
      token === app.playback.resourceToken &&
      generation === app.playback.generation &&
      app.playback.resourceStarted
    );
  }

  function beginVideoResource() {
    releaseVideoResource();
    const token = app.playback.resourceToken;
    const generation = app.playback.generation;
    const controller = new AbortController();
    const options = { signal: controller.signal };
    app.playback.resourceController = controller;
    const resource = { token, generation };
    const current = () => isCurrentVideoResource(token, generation);

    dom.video.addEventListener(
      "loadstart",
      () => {
        if (
          token === app.playback.resourceToken &&
          generation === app.playback.generation
        ) {
          app.playback.resourceStarted = true;
        }
      },
      options,
    );
    dom.video.addEventListener(
      "loadedmetadata",
      () => {
        if (current()) handleVideoLoadedMetadata(resource);
      },
      options,
    );
    dom.video.addEventListener(
      "playing",
      () => {
        if (current()) handleVideoPlaying(resource);
      },
      options,
    );
    dom.video.addEventListener(
      "canplay",
      () => {
        if (current()) clearRemoteStallCheck();
      },
      options,
    );
    dom.video.addEventListener(
      "waiting",
      () => {
        if (!current()) return;
        clearStablePlaybackCheck();
        syncPreviewAudio(false);
        scheduleRemoteStallCheck(resource);
      },
      options,
    );
    dom.video.addEventListener(
      "stalled",
      () => {
        if (!current()) return;
        clearStablePlaybackCheck();
        scheduleRemoteStallCheck(resource);
      },
      options,
    );
    dom.video.addEventListener(
      "ended",
      () => {
        if (!current()) return;
        clearRemoteStallCheck();
        clearStablePlaybackCheck();
        syncPreviewAudio(false);
      },
      options,
    );
    dom.video.addEventListener(
      "error",
      () => {
        if (current()) handleVideoResourceError(resource);
      },
      options,
    );
    return resource;
  }

  function startVideoResource(streamUrl, previewAudioUrl) {
    const resource = beginVideoResource();
    app.playback.activeResource = resource;
    setPreviewAudio(previewAudioUrl, resource);
    dom.video.src = streamUrl;
    dom.video.load();
    return resource;
  }

  function attachVideoSource(
    streamUrl,
    previewAudioUrl = "",
    { preserve = false, resetRetries = true } = {},
  ) {
    clearTimeout(app.videoRetryTimer);
    app.videoRetryTimer = null;
    if (!streamUrl) {
      if (resetRetries) app.videoRetryCount = 0;
      app.pendingResume = null;
      releaseVideoResource();
      disposePreviewAudio();
      dom.video.removeAttribute("src");
      dom.video.load();
      dom.video.muted = app.userMuted;
      dom.video.volume = app.userVolume;
      applyPlaybackRate(app.playback.rate);
      setVideoEmpty(true, "打开一段课程视频", "支持本地视频、课程录像和视频链接");
      return;
    }
    const previous = dom.video.getAttribute("src");
    const changed = previous !== streamUrl;
    if (changed) {
      if (preserve && previous) {
        if (!app.pendingResume) {
          app.pendingResume = capturePlaybackPosition();
        }
      } else {
        app.pendingResume = null;
      }
      if (resetRetries) app.videoRetryCount = 0;
      dom.video.pause();
      startVideoResource(streamUrl, previewAudioUrl);
    } else if (app.playback.activeResource) {
      setPreviewAudio(previewAudioUrl);
    }
    applyPlaybackRate(app.playback.rate);
  }

  function playbackUrl(rawUrl, { version = "", quality = "", revision = "" } = {}) {
    if (!rawUrl) return "";
    try {
      const url = new URL(rawUrl, window.location.href);
      if (version) url.searchParams.set("v", String(version));
      if (
        quality &&
        (url.pathname === PREVIEW_STREAM_URL || url.pathname === PREVIEW_AUDIO_URL)
      ) {
        url.searchParams.set("quality", String(quality));
      }
      if (revision) url.searchParams.set("r", String(revision));
      return url.origin === window.location.origin
        ? `${url.pathname}${url.search}`
        : url.href;
    } catch {
      return String(rawUrl);
    }
  }

  function videoPlaybackUrl(video) {
    const streamUrl = String(video?.stream_url || "");
    const version = String(video?.version || "");
    return playbackUrl(streamUrl, {
      version,
      quality: isRemoteVideo(video) ? app.playback.quality : "",
      revision: app.playback.revision,
    });
  }

  function previewAudioPlaybackUrl(video) {
    return playbackUrl(String(video?.preview_audio_url || ""), {
      version: String(video?.version || ""),
      quality: isRemoteVideo(video) ? app.playback.quality : "",
      revision: app.playback.revision,
    });
  }

  function syncProcessButton() {
    const hasVideo = Boolean(
      app.state?.video?.available || app.state?.video?.remote,
    );
    const running =
      app.job?.status === "running" || app.job?.status === "queued";
    dom.processVideo.hidden = !hasVideo || running;
    dom.processVideo.disabled = running;
  }

  function renderVideoState() {
    if (!app.state) return;
    const video = app.state.video || {};
    const title = video.title || "未选择视频";
    const active = selectActivePlayback(video);
    app.playback.activeConfig = active;
    if (active) {
      app.playback.kind = active.kind || "local";
      app.playback.mode =
        app.playback.kind === "local" ? "local" : "remote";
    }
    setText(
      dom.videoFile,
      video.available || active
        ? title
        : video.remote
          ? `${title} · 远程视频`
          : title,
    );
    setText(
      dom.titlebarFile,
      video.available || active ? title : "本地录播课学习工作台",
    );
    document.title = video.available || active ? `${title} · 济济一讲` : "济济一讲";

    if (active) {
      renderPlaybackOptions(active);
      attachVideoSource(videoPlaybackUrl(active), previewAudioPlaybackUrl(active), {
        preserve: true,
      });
      setVideoEmpty(false);
      dom.videoStage.classList.add("is-ready");
    } else if (video.remote) {
      renderPlaybackOptions({ kind: "remote", qualities: [] });
      attachVideoSource("");
      setVideoEmpty(
        true,
        "远程视频已加入",
        "视频会在后台自动下载，随后即可在播放器中查看并同步生成笔记。",
      );
    } else {
      renderPlaybackOptions({ kind: "local", qualities: [] });
      attachVideoSource("");
      setVideoEmpty(true, "打开一段课程视频", "支持本地视频、课程录像和视频链接");
    }
    if (app.playback.failureMode) renderVideoFailure();
    syncProcessButton();
  }

  function renderTimeline() {
    const segments = Array.isArray(app.timeline) ? app.timeline : [];
    const isChapterView = app.timelineMode === "chapters";
    const isPending = app.timelineMode === "pending";
    const isRunning =
      app.job?.status === "running" ||
      app.job?.status === "queued" ||
      app.state?.job?.status === "running" ||
      app.state?.job?.status === "queued";
    dom.timestampList.innerHTML = "";
    app.timestampNodes = [];
    app.activeSegment = -1;
    setText(
      dom.timestampCount,
      isPending
        ? isRunning
          ? "正在梳理"
          : "尚未生成"
        : isChapterView
          ? `${segments.length} 个章节`
          : `${segments.length} 个识别片段`,
    );

    if (!segments.length) {
      setText(
        dom.timestampEmpty,
        isPending
          ? isRunning
            ? "AI 正在梳理课程主线，完成后显示章节时间轴。"
            : "章节时间轴尚未生成，开始处理后显示。"
          : "生成后，这里会显示按课程内容整理的章节时间轴。",
      );
      dom.timestampList.appendChild(dom.timestampEmpty);
      dom.timestampEmpty.hidden = false;
      return;
    }

    segments.forEach((segment, index) => {
      const button = document.createElement("button");
      button.type = "button";
      button.className = "timestamp";
      button.dataset.index = String(index);
      button.dataset.offset = String(Number(segment.offset) || 0);

      const time = document.createElement("span");
      time.className = "timestamp-time";
      time.textContent = segment.timestamp || formatTime(segment.offset);

      const copy = document.createElement("span");
      copy.className = "timestamp-copy";
      const strong = document.createElement("strong");
      strong.textContent =
        segment.title || summarize(segment.summary || segment.text);
      const detail = document.createElement("span");
      detail.textContent =
        segment.summary || segment.text || (isChapterView ? "暂无章节摘要" : "无转写内容");
      copy.append(strong, detail);

      const mark = document.createElement("span");
      mark.className = "timestamp-mark";
      mark.innerHTML = icon("play");
      button.append(time, copy, mark);
      button.addEventListener("click", () => {
        const offset = Number(segment.offset) || 0;
        if (dom.video.src) {
          dom.video.currentTime = offset;
          dom.video.play().catch(() => {});
        }
        updateActiveTimestamp(offset);
      });
      dom.timestampList.appendChild(button);
      app.timestampNodes.push(button);
    });
    refreshIcons();
  }

  function summarize(text) {
    const value = String(text || "").trim().replace(/\s+/g, " ");
    return value.length > 28 ? `${value.slice(0, 28)}…` : value || "课程片段";
  }

  function updateActiveTimestamp(currentTime) {
    if (!app.timestampNodes.length) return;
    let index = -1;
    for (let i = 0; i < app.timeline.length; i += 1) {
      const start = Number(app.timeline[i].offset) || 0;
      const next = Number(app.timeline[i + 1]?.offset);
      const end = Number.isFinite(next) ? next : Number(app.timeline[i].end) || Infinity;
      if (currentTime >= start && currentTime < end) {
        index = i;
        break;
      }
    }
    if (index === app.activeSegment) return;
    app.timestampNodes.forEach((node, nodeIndex) => {
      node.classList.toggle("is-active", nodeIndex === index);
    });
    if (index >= 0) {
      const node = app.timestampNodes[index];
      const listRect = dom.timestampList.getBoundingClientRect();
      const nodeRect = node.getBoundingClientRect();
      if (nodeRect.top < listRect.top || nodeRect.bottom > listRect.bottom) {
        node.scrollIntoView({ block: "nearest", behavior: "smooth" });
      }
    }
    app.activeSegment = index;
  }

  function renderNoteProgress(message, progress) {
    const value = Math.max(0, Math.min(100, Number(progress) || 0));
    let progressView = $(".note-progress", dom.noteContent);
    if (!progressView) {
      dom.noteContent.innerHTML = `
        <div class="note-progress" role="status" aria-live="polite">
          <span class="empty-icon">${icon("loader-circle")}</span>
          <strong class="note-progress-title"></strong>
          <p>正在提取课程音频、识别讲解并整理课程笔记。</p>
          <div class="note-progress-meter" aria-hidden="true"><span></span></div>
          <small class="note-progress-value"></small>
        </div>`;
      progressView = $(".note-progress", dom.noteContent);
      refreshIcons();
    }
    setText($(".note-progress-title", progressView), message || "正在生成课程笔记");
    setText($(".note-progress-value", progressView), `${value}%`);
    const fill = $(".note-progress-meter span", progressView);
    if (fill) fill.style.width = `${value}%`;
    setText(dom.noteStatus, value ? `正在生成 · ${value}%` : "正在生成");
    dom.openPdf.disabled = true;
    app.lastRenderedNote = "";
    app.noteReady = false;
  }

  function renderNoteState(iconName, title, description, status) {
    dom.noteContent.innerHTML = `
      <div class="note-empty">
        <span class="empty-icon">${icon(iconName)}</span>
        <strong></strong>
        <p></p>
      </div>`;
    setText($(".note-empty strong", dom.noteContent), title);
    setText($(".note-empty p", dom.noteContent), description);
    setText(dom.noteStatus, status);
    dom.openPdf.disabled = true;
    app.lastRenderedNote = "";
    app.noteReady = false;
    refreshIcons();
  }

  function renderNote(note) {
    if (!note || !note.ready) {
      if (app.job?.status === "running" || app.job?.status === "queued") {
        renderNoteProgress(app.job.message || "正在生成课程笔记", app.job.progress);
        return;
      }
      if (app.job?.status === "failed") {
        renderNoteState(
          "circle-alert",
          "课程笔记生成失败",
          app.job.error || app.job.message || "请检查视频或模型配置后重试。",
          "生成失败",
        );
        return;
      }
      if (app.job?.status === "cancelled") {
        renderNoteState(
          "circle-pause",
          "课程笔记已取消",
          "重新打开视频或点击“重新生成”即可继续。",
          "已取消",
        );
        return;
      }
      renderNoteState(
        "notebook-pen",
        "还没有课程笔记",
        "打开视频后会自动生成课程结构、时间戳和精炼讲义。",
        "等待生成",
      );
      return;
    }
    const phaseLabels = {
      processing: "转写完成",
      outline: "课程结构已整理",
      complete: "已生成",
    };
    if (app.lastRenderedNote !== note.html) {
      dom.noteContent.innerHTML = note.html || "";
      app.lastRenderedNote = note.html || "";
    }
    app.noteReady = true;
    setText(dom.noteStatus, phaseLabels[note.phase] || "已生成");
    dom.openPdf.disabled = !note.pdf_ready;
  }

  function setLlmCustomFieldsEnabled(enabled) {
    [
      dom.llmProvider,
      dom.llmModel,
      dom.llmBaseUrl,
      dom.llmApiKey,
      dom.modelMenuToggle,
    ].forEach((element) => {
      if (element) element.disabled = !enabled;
    });
  }

  function toggleModelSourceFields() {
    const local = app.localDistribution;
    const llmMode = local ? "custom" : dom.llmMode.value || "platform";
    const asrMode = dom.asrMode.value || "platform";
    const asrEngine = dom.asrEngine.value || "local";
    dom.llmModeField.hidden = local;
    dom.asrModeField.hidden = local;
    setLlmCustomFieldsEnabled(local || llmMode === "custom");
    dom.llmBaseUrl.placeholder =
      llmMode === "platform"
        ? "由管理员配置，不显示"
        : "https://api.example.com/v1";
    dom.llmApiKey.placeholder =
      llmMode === "platform"
        ? "平台模型不显示 API Key"
        : "留空则保留已保存的 Key";
    dom.asrEngine.disabled = !local && asrMode === "custom";
    dom.asrCloudFields.hidden =
      asrEngine !== "cloud" || (!local && asrMode !== "custom");
    if (llmMode === "platform") {
      setText(
        dom.llmSourceNote,
        "使用管理员配置的平台模型，API Key 不会显示",
      );
    } else {
      setText(
        dom.llmSourceNote,
        local
          ? "填写自己的 OpenAI 兼容接口，API Key 只保存在本机"
          : "使用你自己的模型配置，API Key 只保存加密值",
      );
    }
    if (local) {
      setText(dom.asrSectionNote, "本地 Whisper，也可连接自己的云端转写");
      setText(
        dom.asrSourceNote,
        asrEngine === "cloud" ? "使用自己的云端转写服务" : "使用本机 Whisper",
      );
    } else if (asrMode === "platform") {
      setText(dom.asrSectionNote, "默认使用平台语音模型");
      setText(dom.asrSourceNote, "使用管理员配置的语音模型");
    } else {
      setText(dom.asrSectionNote, "使用自己的云端语音模型");
      setText(dom.asrSourceNote, "使用你自己的云端语音模型");
    }
  }

  function renderConfig(config) {
    app.config = config || {};
    app.localDistribution = app.config.distribution === "local";
    const llm = app.config.llm || {};
    const vision = app.config.vision || {};
    const asr = app.config.asr || {};
    const llmMode = app.localDistribution
      ? "custom"
      : llm.mode === "custom"
        ? "custom"
        : "platform";
    const asrMode = asr.mode === "custom" ? "custom" : "platform";
    dom.llmMode.value = llmMode;
    dom.asrMode.value = asrMode;

    dom.llmProvider.value =
      llm.provider || (app.localDistribution ? "OpenAI 兼容" : "平台模型");
    dom.llmModel.value = llm.model || "";
    dom.llmBaseUrl.value = llm.base_url || "";
    dom.llmBaseUrl.placeholder =
      llmMode === "platform"
        ? "由管理员配置，不显示"
        : "https://api.example.com/v1";
    dom.llmApiKey.placeholder =
      llmMode === "platform"
        ? "平台模型不显示 API Key"
        : "留空则保留已保存的 Key";
    setText(
      dom.llmKeyState,
      llmMode === "platform"
        ? llm.configured
          ? "平台模型已由管理员配置"
          : "管理员尚未配置平台模型"
        : llm.configured
          ? "已保存自有 Key，可留空保持不变"
          : "尚未保存自有 Key",
    );

    dom.visionEnabled.checked = vision.enabled !== false;
    dom.asrEngine.value = asr.engine || (asrMode === "custom" ? "cloud" : "local");
    dom.asrCloudBaseUrl.value = asr.cloud?.base_url || "";
    dom.asrCloudModel.value = asr.cloud?.model || "";
    setText(
      dom.asrCloudKeyState,
      asrMode === "platform"
        ? asr.cloud?.configured
          ? "平台语音模型已配置"
          : "管理员尚未配置平台语音模型"
        : asr.cloud?.configured
          ? "已保存自有语音 Key，可留空保持不变"
          : "尚未保存自有语音 Key",
    );
    toggleModelSourceFields();
    setText(
      dom.configMessage,
      app.localDistribution
        ? "配置只保存在本机"
        : "配置只保存在当前匿名工作区",
    );

    if (!app.discoveredModels.length) {
      setText(
        dom.modelDetectState,
        llmMode === "platform" && !app.localDistribution
          ? "平台模型由管理员维护"
          : llm.configured
            ? "填写接口后可自动获取可用模型"
            : "填写 Base URL 和 API Key 后自动获取可用模型",
      );
    }
    const modelConfigured = Boolean(llm.configured);
    setText(
      dom.apiSummary,
      modelConfigured
        ? `${
            app.localDistribution
              ? "云端模型"
              : llmMode === "platform"
                ? "平台模型"
                : "自有模型"
          } · ${
            llm.model || "已配置"
          } · 云端 API`
        : "尚未配置模型 API",
    );
    setText(dom.apiStatus, vision.enabled === false ? "纯音频模式" : "云端模型");
    setText(
      dom.visionState,
      vision.enabled === false ? "画面分析已关闭" : "使用云端模型识别关键画面",
    );
  }

  async function loadState(isCurrent = null) {
    const state = await requestJson("/api/state");
    if (isCurrent && !isCurrent()) return null;
    app.state = state;
    renderVideoState();
    if (app.state.job) {
      applyJob(app.state.job);
      if (
        app.state.job.status === "running" ||
        app.state.job.status === "queued"
      ) {
        startPolling(app.state.job.id);
      }
    }
    return app.state;
  }

  async function loadConfig() {
    const config = await requestJson("/api/config");
    renderConfig(config);
    return config;
  }

  async function loadTimeline(isCurrent = null) {
    const data = await requestJson("/api/timeline");
    if (isCurrent && !isCurrent()) return null;
    app.timeline = Array.isArray(data.segments) ? data.segments : [];
    app.timelineMode =
      data.mode === "chapters"
        ? "chapters"
        : data.mode === "pending"
          ? "pending"
          : "transcript";
    renderTimeline();
    return app.timeline;
  }

  async function loadNote(isCurrent = null) {
    const note = await requestJson("/api/note");
    if (isCurrent && !isCurrent()) return null;
    renderNote(note);
    return note;
  }

  function applyJob(job) {
    if (!job) return;
    app.job = job;
    if (app.state) {
      const existing = app.state.video || {};
      const before = JSON.stringify(existing);
      const preserveReadyRemote =
        Boolean(job.video_ready) &&
        !job.preview?.available &&
        hasUsableRemotePreview(existing);
      const preview = job.preview?.available
        ? job.preview
        : !preserveReadyRemote && job.preview_stream_url
          ? {
              available: true,
              stream_url: job.preview_stream_url,
              audio_stream_url: job.preview_audio_url || "",
              version: job.id,
              qualities:
                Array.isArray(existing.qualities) && existing.qualities.length
                  ? existing.qualities
                  : [
                      {
                        id: "source",
                        label: "原画",
                        height: 0,
                        has_separate_audio: Boolean(job.preview_audio_url),
                      },
                    ],
              selected_quality: existing.selected_quality || "source",
              kind: existing.kind || "remote",
            }
          : null;
      if (preview) {
        const localReady = Boolean(job.video_ready || existing.local_ready);
        const localUrl = String(existing.local_stream_url || "");
        const localVersion = String(existing.local_version || "");
        app.state.video = {
          ...existing,
          available: true,
          remote: true,
          stream_url: preview.stream_url || PREVIEW_STREAM_URL,
          preview_audio_url: preview.audio_stream_url || "",
          version: preview.version || job.id,
          qualities: preview.qualities || [],
          selected_quality: preview.selected_quality || "source",
          kind: preview.kind || "remote",
          local_ready: localReady,
          local_stream_url: localReady
            ? localUrl || "/api/video/stream"
            : localUrl,
          local_version: localVersion || job.video_version || "",
        };
      } else if (preserveReadyRemote) {
        app.state.video = {
          ...existing,
          available: true,
          remote: true,
          local_ready: true,
          local_stream_url:
            String(existing.local_stream_url || "") || "/api/video/stream",
          local_version:
            String(existing.local_version || "") ||
            String(job.video_version || job.id || ""),
        };
      } else if (job.video_ready) {
        app.state.video = {
          ...existing,
          ...localPlaybackConfig({
            ...existing,
            local_stream_url: "/api/video/stream",
            local_version: job.video_version || job.id,
          }),
          title: existing.title || "",
        };
      }
      if (JSON.stringify(app.state.video) !== before) {
        renderVideoState();
      }
    }
    const status = job.status || "running";
    const progress = Number(job.progress) || 0;
    if (status === "queued") {
      dom.processVideo.hidden = true;
      dom.processVideo.disabled = true;
      dom.jobProgress.hidden = false;
      setJobStatus("排队中", "running");
      if (!app.noteReady) {
        renderNoteProgress(job.message || "等待处理", 0);
      }
    } else if (status === "running") {
      dom.processVideo.hidden = true;
      dom.processVideo.disabled = true;
      dom.jobProgress.hidden = false;
      setJobProgress(progress, job.message || "处理中");
    } else if (status === "complete") {
      syncProcessButton();
      dom.jobProgress.hidden = false;
      setJobStatus("生成完成", "");
      if (dom.progressValue) dom.progressValue.style.width = "100%";
    } else if (status === "failed") {
      dom.processVideo.hidden = false;
      dom.processVideo.disabled = false;
      dom.jobProgress.hidden = false;
      setJobStatus("生成失败", "error");
      if (!app.noteReady) {
        renderNoteState(
          "circle-alert",
          "课程笔记生成失败",
          job.error || job.message || "请检查视频或模型配置后重试。",
          "生成失败",
        );
      }
      showToast(job.error || job.message || "生成失败", "error");
    } else if (status === "cancelled") {
      dom.processVideo.hidden = false;
      dom.processVideo.disabled = false;
      dom.jobProgress.hidden = false;
      setJobStatus("已取消", "");
      if (!app.noteReady) {
        renderNoteState(
          "circle-pause",
          "课程笔记已取消",
          "重新打开视频或点击“重新生成”即可继续。",
          "已取消",
        );
      }
    } else {
      syncProcessButton();
    }
  }

  async function refreshLiveJob(job, isCurrent = () => true) {
    if (!job?.has_workdir) return;
    if (!isCurrent()) return;
    if (app.liveWorkdir !== job.id) {
      app.liveWorkdir = job.id;
      app.lastLiveRefresh = 0;
    }
    const now = Date.now();
    if (now - app.lastLiveRefresh < 2500) return;
    app.lastLiveRefresh = now;
    try {
      await Promise.all([loadTimeline(isCurrent), loadNote(isCurrent)]);
      if (isCurrent() && app.job?.status === "running") {
        setText(
          dom.noteStatus,
          app.timeline.length
            ? app.timelineMode === "chapters"
              ? `边看边生成 · ${app.timeline.length} 个章节`
              : `正在识别 · ${app.timeline.length} 个片段`
            : app.timelineMode === "pending"
              ? "正在梳理课程结构"
              : "边看边生成中",
        );
      }
    } catch {
      // The next poll will retry while the pipeline is writing partial files.
    }
  }

  function clearPollTimer() {
    if (app.pollTimer) {
      clearTimeout(app.pollTimer);
      app.pollTimer = null;
    }
  }

  function isCurrentPoll(pollSeq, jobId) {
    return (
      pollSeq === app.pollSeq &&
      String(app.pollJobId ?? "") === String(jobId ?? "")
    );
  }

  function stopPolling() {
    clearPollTimer();
    app.pollSeq += 1;
    app.pollJobId = "";
  }

  function clearActiveJob() {
    stopPolling();
    app.job = null;
    app.liveWorkdir = "";
    app.lastLiveRefresh = 0;
  }

  function startPolling(jobId) {
    const expectedJobId = String(jobId ?? "").trim();
    if (!expectedJobId) return;
    stopPolling();
    app.pollJobId = expectedJobId;
    const pollSeq = app.pollSeq;
    const isCurrent = () => isCurrentPoll(pollSeq, expectedJobId);
    const poll = async () => {
      try {
        const job = await requestJson(
          `/api/job?id=${encodeURIComponent(expectedJobId)}`,
        );
        if (!isCurrent()) return;
        if (String(job?.id ?? "") !== expectedJobId) {
          stopPolling();
          return;
        }
        applyJob(job);
        if (job.status === "running" || job.status === "queued") {
          await refreshLiveJob(job, isCurrent);
          if (!isCurrent()) return;
          app.pollTimer = setTimeout(poll, 900);
          return;
        }
        clearPollTimer();
        if (job.status === "complete") {
          await refreshAfterJob(job, isCurrent);
          if (isCurrent()) stopPolling();
          return;
        }
        stopPolling();
      } catch (error) {
        if (!isCurrent()) return;
        stopPolling();
        dom.processVideo.disabled = false;
        setJobStatus("状态读取失败", "error");
        showToast(error.message, "error");
      }
    };
    app.pollTimer = setTimeout(poll, 600);
  }

  async function refreshAfterJob(job, isCurrent = () => true) {
    if (!isCurrent()) return;
    try {
      const state = await loadState(isCurrent);
      if (!isCurrent() || !state) return;
      await Promise.all([loadTimeline(isCurrent), loadNote(isCurrent)]);
      if (!isCurrent()) return;
      app.liveWorkdir = "";
      setText(dom.noteStatus, "已生成");
      showToast("笔记已生成，可以开始复习或提问", "success");
    } catch (error) {
      if (!isCurrent()) return;
      showToast(error.message, "error");
    }
  }

  async function openVideo(payload) {
    const result = await requestJson("/api/video/open", {
      method: "POST",
      body: JSON.stringify(payload),
    });
    clearActiveJob();
    app.state = result;
    resetPlayback();
    renderVideoState();
    await Promise.all([loadTimeline(), loadNote()]);
    if (result.video?.available) {
      setVideoEmpty(false);
    }
    const processStarted = await startProcess();
    return { ...result, processStarted };
  }

  function chooseLocalVideo() {
    dom.localVideoInput.value = "";
    dom.localVideoInput.click();
  }

  function uploadVideoFile(file, onProgress) {
    return new Promise((resolve, reject) => {
      const request = new XMLHttpRequest();
      request.open(
        "POST",
        `/api/upload-video?filename=${encodeURIComponent(file.name)}`,
      );
      request.withCredentials = true;
      request.setRequestHeader(
        "Content-Type",
        file.type || "application/octet-stream",
      );
      request.upload.addEventListener("progress", (event) => {
        if (event.lengthComputable && event.total > 0) {
          onProgress(event.loaded / event.total);
        }
      });
      request.addEventListener("load", () => {
        let data = {};
        try {
          data = JSON.parse(request.responseText || "{}");
        } catch {
          data = {};
        }
        if (request.status >= 200 && request.status < 300) {
          resolve(data);
          return;
        }
        reject(
          new Error(
            data.error || `视频上传失败（HTTP ${request.status || "未知"}）`,
          ),
        );
      });
      request.addEventListener("error", () => {
        reject(new Error("视频上传失败，请检查网络连接"));
      });
      request.addEventListener("abort", () => {
        reject(new Error("视频上传已取消"));
      });
      request.send(file);
    });
  }

  async function uploadLocalVideo(file) {
    if (!file) return;
    dom.browseLocal.disabled = true;
    dom.sourceDialog.close();
    dom.processVideo.hidden = true;
    setJobStatus("正在上传", "running");
    dom.jobProgress.hidden = false;
    setJobProgress(0, "正在上传视频");
    try {
      const result = await uploadVideoFile(file, (ratio) => {
        const percent = Math.min(100, Math.max(0, Math.round(ratio * 100)));
        setJobProgress(
          Math.max(1, Math.round(percent / 10)),
          `正在上传视频 ${percent}%`,
        );
      });
      clearActiveJob();
      app.state = result;
      resetPlayback();
      renderVideoState();
      await Promise.all([loadTimeline(), loadNote()]);
      setVideoEmpty(false);
      const processStarted = await startProcess();
      if (processStarted) {
        showToast("视频已上传，正在自动生成课程笔记", "success");
      }
    } catch (error) {
      setJobStatus("上传失败", "error");
      dom.jobProgress.hidden = true;
      if (!app.noteReady) {
        renderNoteState(
          "circle-alert",
          "视频上传失败",
          error.message,
          "上传失败",
        );
      }
      showToast(error.message, "error");
    } finally {
      dom.browseLocal.disabled = false;
      dom.localVideoInput.value = "";
    }
  }

  const tongjiPanel = $("#tongji-panel");
  let tongjiRequest = 0;
  let tongjiTimer;
  let tongjiDeadline = 0;

  function stopTongjiPolling() {
    clearTimeout(tongjiTimer);
    tongjiDeadline = 0;
    ++tongjiRequest;
  }

  dom.sourceDialog.addEventListener("close", stopTongjiPolling);

  async function updateTongji(action = "status", manual = false) {
    clearTimeout(tongjiTimer);
    if (action !== "status") tongjiDeadline = 0;
    const refresh = $("#tongji-refresh");
    if (manual) refresh.disabled = true;
    const seq = ++tongjiRequest;
    const status = $("#tongji-status");
    if (!tongjiDeadline || manual) status.textContent = "正在连接同济专用 Edge…";
    try {
      const result = await requestJson("/api/tongji/" + action,
        action === "status" ? {} : { method: "POST", body: "{}" });
      if (seq !== tongjiRequest) return;
      if (result.opened) tongjiDeadline = Date.now() + 120000;
      if (result.logged_in) {
        if (tongjiDeadline && !manual) showToast("同济录课登录成功", "success");
        tongjiDeadline = 0;
      }
      $("#tongji-logout").hidden = !result.logged_in;
      status.textContent = result.opened || (tongjiDeadline && !manual)
        ? "请在专用 Edge 中手动登录。"
        : result.logged_in ? "已登录，可导入允许导出的 MP4 录课。"
          : "未登录。请在专用 Edge 中登录同济账号，然后刷新状态。";
      if (manual) {
        status.textContent += "（已刷新 " + new Date().toLocaleTimeString() + "）";
        showToast(result.logged_in ? "已检测到同济录播登录状态" :
          "尚未检测到同济登录，请先在专用 Edge 中完成登录", result.logged_in ? "success" : "error");
      }
    } catch (error) {
      if (seq === tongjiRequest) {
        status.textContent = error.message;
        if (manual) showToast(error.message, "error");
      }
    } finally {
      if (manual) refresh.disabled = false;
      if (seq === tongjiRequest && tongjiDeadline) {
        if (Date.now() + 2000 <= tongjiDeadline && dom.sourceDialog.open && !tongjiPanel.hidden) {
          tongjiTimer = setTimeout(() => updateTongji(), 2000);
        } else {
          tongjiDeadline = 0;
          status.textContent = "自动检测已结束，完成登录后请手动刷新状态。";
        }
      }
    }
  }

  function showTongjiPanel() {
    let visible = false;
    try {
      visible = app.localDistribution &&
        new URL(dom.videoUrl.value.trim()).hostname === "look.tongji.edu.cn";
    } catch {}
    if (visible && tongjiPanel.hidden) updateTongji();
    if (!visible) stopTongjiPolling();
    tongjiPanel.hidden = !visible;
  }

  async function useVideoUrl() {
    const url = dom.videoUrl.value.trim();
    if (!url) {
      showToast("请先粘贴视频链接", "error");
      dom.videoUrl.focus();
      return;
    }
    dom.useUrl.disabled = true;
    try {
      const opened = await openVideo({ url });
      dom.sourceDialog.close();
      dom.videoUrl.value = "";
      showTongjiPanel();
      if (opened.processStarted) {
        showToast("视频链接已加入，正在自动下载并生成课程笔记", "success");
      }
    } catch (error) {
      showToast(error.message, "error");
    } finally {
      dom.useUrl.disabled = false;
    }
  }

  async function startProcess() {
    if (!app.state?.video?.available && !app.state?.video?.remote) {
      dom.sourceDialog.showModal();
      return false;
    }
    clearActiveJob();
    const processSeq = app.pollSeq;
    dom.processVideo.hidden = true;
    dom.processVideo.disabled = true;
    setJobStatus("准备开始", "running");
    dom.jobProgress.hidden = false;
    setJobProgress(0, "准备开始");
    try {
      const data = await requestJson("/api/process", {
        method: "POST",
        body: JSON.stringify({
          title: app.state.video.title || "",
          engine: app.config?.asr?.engine || "local",
        }),
      });
      if (processSeq !== app.pollSeq) return false;
      applyJob(data.job);
      if (data.job?.id) startPolling(data.job.id);
      return true;
    } catch (error) {
      if (processSeq !== app.pollSeq) return false;
      dom.processVideo.hidden = false;
      dom.processVideo.disabled = false;
      setJobStatus("启动失败", "error");
      if (!app.noteReady) {
        renderNoteState(
          "circle-alert",
          "课程笔记未能启动",
          error.message,
          "启动失败",
        );
      }
      showToast(error.message, "error");
      return false;
    }
  }

  async function askQuestion(event) {
    event.preventDefault();
    const question = dom.askInput.value.trim();
    if (!question) {
      dom.askInput.focus();
      return;
    }
    dom.askButton.disabled = true;
    dom.answer.innerHTML = `<span class="answer-mark">AI</span><p>正在结合课程内容整理回答…</p>`;
    try {
      const data = await requestJson("/api/ask", {
        method: "POST",
        body: JSON.stringify({
          question,
          timestamp: Number.isFinite(dom.video.currentTime) ? dom.video.currentTime : 0,
        }),
      });
      dom.answer.innerHTML = "";
      const mark = document.createElement("span");
      mark.className = "answer-mark";
      mark.textContent = "AI";
      const text = document.createElement("p");
      text.textContent = data.answer || "没有得到回答。";
      dom.answer.append(mark, text);
    } catch (error) {
      dom.answer.innerHTML = `<span class="answer-mark">AI</span><p></p>`;
      $("p", dom.answer).textContent = error.message;
      showToast(error.message, "error");
    } finally {
      dom.askButton.disabled = false;
    }
  }

  function collectConfig() {
    return {
      llm: {
        mode: dom.llmMode.value,
        provider: dom.llmProvider.value,
        model: dom.llmModel.value.trim(),
        base_url: dom.llmBaseUrl.value.trim(),
        api_key: dom.llmApiKey.value.trim(),
      },
      vision: {
        enabled: dom.visionEnabled.checked,
      },
      asr: {
        mode: dom.asrMode.value,
        engine: dom.asrEngine.value,
        cloud: {
          base_url: dom.asrCloudBaseUrl.value.trim(),
          model: dom.asrCloudModel.value.trim(),
          api_key: dom.asrCloudApiKey.value.trim(),
        },
      },
    };
  }

  async function saveConfig(showMessage = true) {
    dom.saveConfig.disabled = true;
    try {
      const config = await requestJson("/api/config", {
        method: "POST",
        body: JSON.stringify(collectConfig()),
      });
      renderConfig(config);
      dom.llmApiKey.value = "";
      dom.asrCloudApiKey.value = "";
      if (showMessage) {
        setText(
          dom.configMessage,
          app.localDistribution ? "已保存到本机配置" : "已保存到当前匿名工作区",
        );
        showToast("API 配置已保存", "success");
      }
      return config;
    } catch (error) {
      setText(dom.configMessage, error.message);
      showToast(error.message, "error");
      throw error;
    } finally {
      dom.saveConfig.disabled = false;
    }
  }

  async function testLlm() {
    dom.testLlm.disabled = true;
    setText(dom.llmKeyState, "正在测试连接…");
    try {
      await saveConfig(false);
      const data = await requestJson("/api/test/llm", {
        method: "POST",
        body: "{}",
      });
      setText(dom.llmKeyState, data.message || "文本输入可用");
      if (!dom.visionEnabled.checked) {
        setText(dom.visionState, "画面分析已关闭");
        showToast("模型连接成功，当前只使用音频转写", "success");
        return;
      }
      try {
        const vision = await requestJson("/api/test/vision", {
          method: "POST",
          body: "{}",
        });
        if (vision.supports_vision) {
          setText(dom.visionState, "图片输入可用");
          showToast("文本和图片输入均可用", "success");
        } else {
          setText(dom.visionState, "模型不支持图片，将只使用音频转写");
          showToast("文本可用；图片不可用，仍可正常生成笔记", "info");
        }
      } catch (error) {
        setText(dom.visionState, `图片能力检测失败：${error.message}`);
        showToast("文本模型可用，但图片能力检测失败", "info");
      }
    } catch (error) {
      setText(dom.llmKeyState, error.message);
      showToast(error.message, "error");
    } finally {
      dom.testLlm.disabled = false;
    }
  }

  function toggleApiPanel() {
    const expanded = dom.apiToggle.getAttribute("aria-expanded") === "true";
    dom.apiToggle.setAttribute("aria-expanded", String(!expanded));
    dom.apiContent.hidden = expanded;
    setText(dom.apiToggleLabel, expanded ? "展开" : "收起");
    dom.apiToggle.setAttribute("aria-label", expanded ? "展开 API 配置" : "收起 API 配置");
    if (expanded) {
      setModelMenuOpen(false);
    } else {
      scheduleModelDiscovery(150);
    }
  }

  function toggleAsrCloudFields() {
    toggleModelSourceFields();
  }

  function capturePlaybackPosition() {
    return {
      time: Number(dom.video.currentTime) || 0,
      play: Boolean(
        dom.video.getAttribute("src") &&
        !dom.video.paused &&
        !dom.video.ended,
      ),
    };
  }

  function preservePendingResume() {
    if (!app.pendingResume) {
      app.pendingResume = capturePlaybackPosition();
    }
  }

  function isCurrentGeneration(generation) {
    return generation === app.playback.generation;
  }

  function advancePlaybackGeneration() {
    app.playback.generation += 1;
    app.playback.refreshSeq += 1;
    app.playback.refreshing = false;
    return app.playback.generation;
  }

  function openSourceDialogFromFailure(generation) {
    if (!isCurrentGeneration(generation)) return;
    clearVideoFailure();
    app.playback.remoteHandled = false;
    dom.sourceDialog.showModal();
  }

  async function refreshRemotePreview({
    showStatus = true,
    generation = app.playback.generation,
  } = {}) {
    if (!isCurrentGeneration(generation) || app.playback.refreshing) return false;
    const previousQuality = app.playback.quality;
    preservePendingResume();
    dom.video.pause();
    releaseVideoResource();
    disposePreviewAudio();
    const requestSeq = ++app.playback.refreshSeq;
    app.playback.refreshing = true;
    if (showStatus) {
      setVideoFailure("remote_recovering");
    }
    try {
      const state = await requestJson("/api/video/preview/refresh", {
        method: "POST",
        body: "{}",
      });
      if (!isCurrentGeneration(generation) || requestSeq !== app.playback.refreshSeq) {
        return false;
      }
      if (!state?.video?.stream_url) {
        throw new Error("没有解析到可播放的远程视频流");
      }
      app.state = state;
      if (
        previousQuality &&
        Array.isArray(state.video.qualities) &&
        state.video.qualities.some((item) => item.id === previousQuality)
      ) {
        state.video.selected_quality = previousQuality;
      }
      app.playback.quality = previousQuality;
      app.playback.mode = "remote";
      app.playback.remoteHandled = true;
      app.playback.revision += 1;
      clearVideoFailure();
      renderVideoState();
      return true;
    } catch (error) {
      if (!isCurrentGeneration(generation) || requestSeq !== app.playback.refreshSeq) {
        return false;
      }
      throw error;
    } finally {
      if (requestSeq === app.playback.refreshSeq) {
        app.playback.refreshing = false;
      }
    }
  }

  async function retryRemoteFromPrompt(generation) {
    if (!isCurrentGeneration(generation)) return;
    app.playback.remoteHandled = true;
    setVideoFailure("remote_recovering");
    try {
      await refreshRemotePreview({ showStatus: false, generation });
    } catch (error) {
      if (!isCurrentGeneration(generation)) return;
      app.playback.remoteHandled = true;
      setVideoFailure("remote_expired", error.message);
    }
  }

  function switchToLocalFallback(generation) {
    if (!isCurrentGeneration(generation)) return;
    if (!app.state?.video?.local_ready) return;
    preservePendingResume();
    dom.video.pause();
    advancePlaybackGeneration();
    app.playback.mode = "local";
    app.playback.quality = "source";
    app.playback.revision += 1;
    app.playback.remoteHandled = false;
    clearVideoFailure();
    renderVideoState();
    showToast("已切换到本地文件，AI 处理不受影响", "success");
  }

  async function reloginTongjiForPlayback(generation) {
    if (!isCurrentGeneration(generation)) return;
    preservePendingResume();
    app.playback.remoteHandled = true;
    setVideoFailure("tongji_relogin");
    try {
      await requestJson("/api/tongji/login", {
        method: "POST",
        body: "{}",
      });
      if (!isCurrentGeneration(generation)) return;
      let loggedIn = false;
      const deadline = Date.now() + 120000;
      while (isCurrentGeneration(generation) && Date.now() <= deadline) {
        const status = await requestJson("/api/tongji/status");
        if (!isCurrentGeneration(generation)) return;
        if (status.logged_in) {
          loggedIn = true;
          break;
        }
        await new Promise((resolve) => setTimeout(resolve, 1000));
      }
      if (!isCurrentGeneration(generation)) return;
      if (!loggedIn) {
        throw new Error("等待同济登录超时，请完成登录后重试。");
      }
      await refreshRemotePreview({ showStatus: false, generation });
    } catch (error) {
      if (!isCurrentGeneration(generation)) return;
      app.playback.remoteHandled = true;
      setVideoFailure("tongji_expired", error.message);
    }
  }

  async function recoverNonTongjiPreview(generation) {
    try {
      await refreshRemotePreview({ showStatus: false, generation });
    } catch (error) {
      if (!isCurrentGeneration(generation)) return;
      app.playback.remoteHandled = true;
      setVideoFailure("remote_expired", error.message);
    }
  }

  function handleVideoFailure(resource = null) {
    if (
      resource &&
      (resource.generation !== app.playback.generation ||
        resource.token !== app.playback.resourceToken)
    ) {
      return;
    }
    const generation = app.playback.generation;
    const kind = app.playback.kind || app.playback.activeConfig?.kind || "";
    if (app.playback.mode === "local" || kind === "local") return;
    clearRemoteStallCheck();
    clearStablePlaybackCheck();
    preservePendingResume();
    dom.video.pause();
    disposePreviewAudio();
    releaseVideoResource();
    if (app.playback.failureMode) return;
    if (kind === "tongji") {
      app.playback.remoteHandled = true;
      setVideoFailure("tongji_expired");
      return;
    }
    if (app.playback.remoteHandled) {
      setVideoFailure("remote_expired");
      return;
    }
    app.playback.remoteHandled = true;
    setVideoFailure("remote_recovering");
    void recoverNonTongjiPreview(generation);
  }

  function scheduleRemoteStallCheck(resource) {
    clearRemoteStallCheck();
    if (
      app.playback.mode === "local" ||
      !dom.video.getAttribute("src") ||
      dom.video.paused ||
      dom.video.ended
    ) {
      return;
    }
    app.videoStallTimer = setTimeout(() => {
      if (
        isCurrentVideoResource(resource.token, resource.generation) &&
        app.playback.mode !== "local" &&
        !dom.video.paused &&
        !dom.video.ended &&
        dom.video.readyState < 3
      ) {
        handleVideoFailure(resource);
      }
    }, 15000);
  }

  function scheduleStablePlaybackReset(resource) {
    clearStablePlaybackCheck();
    if (!app.playback.remoteHandled || app.playback.mode === "local") return;
    app.playback.stableTimer = setTimeout(() => {
      if (
        isCurrentVideoResource(resource.token, resource.generation) &&
        !dom.video.paused &&
        !dom.video.ended
      ) {
        app.playback.remoteHandled = false;
      }
    }, REMOTE_STABLE_PLAY_MS);
  }

  function handleVideoLoadedMetadata(resource) {
    if (
      !isCurrentVideoResource(resource.token, resource.generation) ||
      dom.video.readyState < 1
    ) {
      return;
    }
    clearRemoteStallCheck();
    setVideoEmpty(false);
    applyPlaybackRate(app.playback.rate);
    updateSingleQualityLabelFromMedia();
    syncSeek();
    if (app.pendingResume) {
      const resume = app.pendingResume;
      app.pendingResume = null;
      try {
        dom.video.currentTime = Math.min(
          resume.time,
          Number.isFinite(dom.video.duration) ? dom.video.duration : resume.time,
        );
      } catch {
        // Keep the default playback position if the media cannot seek yet.
      }
      if (resume.play) {
        playMedia(dom.video).catch(() => {});
      }
    }
    syncPreviewAudio(!dom.video.paused);
  }

  function handleVideoPlaying(resource) {
    if (
      !isCurrentVideoResource(resource.token, resource.generation) ||
      dom.video.paused ||
      dom.video.readyState < 2
    ) {
      return;
    }
    clearRemoteStallCheck();
    applyPlaybackRate(app.playback.rate);
    syncPreviewAudio(true);
    if (app.playback.mode === "local") {
      clearStablePlaybackCheck();
      app.videoRetryCount = 0;
      app.playback.remoteHandled = false;
      return;
    }
    if (app.playback.remoteHandled) {
      scheduleStablePlaybackReset(resource);
    } else {
      clearStablePlaybackCheck();
    }
  }

  function handleVideoResourceError(resource) {
    if (!isCurrentVideoResource(resource.token, resource.generation)) return;
    const src = dom.video.getAttribute("src");
    const code = Number(dom.video.error?.code) || 0;
    if (!src || code === 0 || code === 1) return;
    if (app.playback.mode !== "local" && app.playback.kind !== "local") {
      console.warn("[video] remote playback failed", {
        code,
        message: dom.video.error?.message || "",
        src,
      });
      handleVideoFailure(resource);
      return;
    }
    if (app.videoRetryCount < 1) {
      app.videoRetryCount += 1;
      clearTimeout(app.videoRetryTimer);
      app.videoRetryTimer = setTimeout(() => {
        if (!isCurrentVideoResource(resource.token, resource.generation)) return;
        const current = dom.video.getAttribute("src");
        if (!current) return;
        const retryUrl = new URL(current, window.location.href);
        retryUrl.searchParams.set("_retry", String(Date.now()));
        attachVideoSource(`${retryUrl.pathname}${retryUrl.search}`, "", {
          preserve: true,
          resetRetries: false,
        });
      }, 700);
      return;
    }
    clearTimeout(app.videoRetryTimer);
    app.videoRetryTimer = null;
    const descriptions = {
      2: "网络读取中断，请确认视频仍在处理中。",
      3: "视频解码失败，文件可能尚未写完。",
      4: "当前浏览器不支持该视频编码。",
    };
    setVideoEmpty(
      true,
      "视频暂时无法播放",
      descriptions[code] || "文件可能正在处理，请稍后重新打开视频。",
    );
    console.warn("[video] playback failed", { code, message: dom.video.error?.message || "", src });
  }

  function switchQuality(qualityId) {
    const value = String(qualityId || "");
    if (!value || value === app.playback.quality) return;
    const active = app.playback.activeConfig;
    if (!active || active.kind === "local") return;
    if (!qualityOptions(active).some((item) => item.id === value)) return;
    preservePendingResume();
    advancePlaybackGeneration();
    app.playback.quality = value;
    app.playback.mode = "remote";
    app.playback.remoteHandled = false;
    app.playback.revision += 1;
    clearVideoFailure();
    renderVideoState();
  }

  function bindVideoEvents() {
    dom.video.addEventListener("durationchange", () => {
      if (app.playback.resourceStarted) syncSeek();
    });
    dom.video.addEventListener("timeupdate", () => {
      if (!app.playback.resourceStarted) return;
      clearRemoteStallCheck();
      syncSeek();
      syncPreviewAudio(!dom.video.paused);
    });
    dom.video.addEventListener("seeking", () => {
      if (!app.playback.resourceStarted) return;
      if (hasPreviewAudio()) {
        try {
          app.previewAudio.currentTime = Number(dom.video.currentTime) || 0;
        } catch {
          // Audio metadata may still be loading.
        }
        app.previewAudio.pause();
      }
    });
    dom.video.addEventListener("seeked", () => {
      if (app.playback.resourceStarted) syncPreviewAudio(!dom.video.paused);
    });
    dom.video.addEventListener("play", () => {
      if (!app.playback.resourceStarted) return;
      updatePlayIcon();
      applyPlaybackRate(app.playback.rate);
      syncPreviewAudio(true);
    });
    dom.video.addEventListener("pause", () => {
      clearRemoteStallCheck();
      clearStablePlaybackCheck();
      if (!app.playback.resourceStarted) {
        updatePlayIcon();
        return;
      }
      updatePlayIcon();
      syncPreviewAudio(false);
    });
    dom.video.addEventListener("volumechange", () => {
      if (hasPreviewAudio()) {
        app.previewAudio.volume = app.userVolume;
        app.previewAudio.muted = app.userMuted;
      } else if (!app.userMuted) {
        app.userVolume = dom.video.volume;
      }
      if (dom.volume && !app.userMuted) {
        dom.volume.value = String(app.userVolume);
      }
      updateVolumeIcon();
    });
    dom.playToggle.addEventListener("click", async () => {
      const resource = app.playback.activeResource;
      const remoteUnavailable =
        app.playback.mode !== "local" &&
        app.playback.kind !== "local" &&
        (!resource ||
          resource.token !== app.playback.resourceToken ||
          resource.generation !== app.playback.generation);
      if (
        (dom.video.error || remoteUnavailable) &&
        app.playback.mode !== "local" &&
        app.playback.kind !== "local"
      ) {
        handleVideoFailure();
        return;
      }
      if (dom.video.paused) {
        const activeResource = app.playback.activeResource;
        const audioPlay = hasPreviewAudio()
          ? playMedia(app.previewAudio)
          : Promise.resolve(false);
        try {
          const [videoStarted] = await Promise.all([playMedia(dom.video), audioPlay]);
          if (
            videoStarted &&
            activeResource === app.playback.activeResource &&
            activeResource?.token === app.playback.resourceToken &&
            activeResource?.generation === app.playback.generation
          ) {
            syncPreviewAudio(true);
          }
        } catch (error) {
          showToast(error.message, "error");
        }
      } else {
        dom.video.pause();
        syncPreviewAudio(false);
      }
    });
    dom.seek.addEventListener("input", () => {
      dom.video.currentTime = Number(dom.seek.value) || 0;
      syncSeek();
    });
    dom.volume.addEventListener("input", () => {
      applyVolume(dom.volume.value, { unmute: true });
    });
    dom.muteToggle.addEventListener("click", toggleMuted);
    dom.qualitySelect.addEventListener("change", () => {
      switchQuality(dom.qualitySelect.value);
    });
    dom.playbackRate.addEventListener("change", () => {
      applyPlaybackRate(dom.playbackRate.value);
      syncPreviewAudio(!dom.video.paused);
    });
    dom.fullscreen.addEventListener("click", async () => {
      try {
        if (document.fullscreenElement) await document.exitFullscreen();
        else await dom.videoStage.requestFullscreen();
      } catch (error) {
        showToast(error.message, "error");
      }
    });
  }

  function bindEvents() {
    dom.openFeedback.addEventListener("click", openFeedbackDialog);
    dom.closeFeedback.addEventListener("click", () => dom.feedbackDialog.close());
    dom.closeFeedbackLocal?.addEventListener("click", () => dom.feedbackDialog.close());
    dom.closeFeedbackLocalFooter?.addEventListener("click", () => dom.feedbackDialog.close());
    dom.feedbackQrImage?.addEventListener("load", () => {
      dom.feedbackQrImage.hidden = false;
      if (dom.feedbackQrPlaceholder) dom.feedbackQrPlaceholder.hidden = true;
    });
    dom.feedbackQrImage?.addEventListener("error", () => {
      dom.feedbackQrImage.hidden = true;
      if (dom.feedbackQrPlaceholder) dom.feedbackQrPlaceholder.hidden = false;
    });
    dom.cancelFeedback.addEventListener("click", () => dom.feedbackDialog.close());
    dom.feedbackForm.addEventListener("submit", submitFeedback);
    dom.feedbackContent.addEventListener("input", () => {
      setText(
        dom.feedbackContentCount,
        `${dom.feedbackContent.value.length} / 5000`,
      );
      clearFeedbackMessage();
    });
    dom.feedbackQq.addEventListener("input", clearFeedbackMessage);
    dom.feedbackImagePicker.addEventListener("click", () => {
      dom.feedbackImageInput.click();
    });
    dom.feedbackImageInput.addEventListener("change", () => {
      addFeedbackImages(dom.feedbackImageInput.files);
      dom.feedbackImageInput.value = "";
    });
    dom.feedbackDialog.addEventListener("paste", (event) => {
      const files = Array.from(event.clipboardData?.items || [])
        .filter((item) => item.kind === "file" && item.type.startsWith("image/"))
        .map((item) => item.getAsFile())
        .filter(Boolean);
      if (files.length) {
        event.preventDefault();
        addFeedbackImages(files);
      }
    });
    dom.feedbackDialog.addEventListener("click", (event) => {
      if (event.target === dom.feedbackDialog) dom.feedbackDialog.close();
    });
    dom.openMaterials.addEventListener("click", openMaterialsDialog);
    dom.closeMaterials.addEventListener("click", () => dom.materialsDialog.close());
    dom.closeMaterialsFooter.addEventListener("click", () => dom.materialsDialog.close());
    dom.materialPicker.addEventListener("click", () => {
      dom.materialInput.value = "";
      dom.materialInput.click();
    });
    dom.materialInput.addEventListener("change", () => {
      uploadMaterials(dom.materialInput.files);
    });
    dom.materialsDialog.addEventListener("click", (event) => {
      if (event.target === dom.materialsDialog) dom.materialsDialog.close();
    });
    dom.openVideo.addEventListener("click", () => dom.sourceDialog.showModal());
    dom.emptyOpenVideo.addEventListener("click", () => dom.sourceDialog.showModal());
    dom.browseLocal.addEventListener("click", chooseLocalVideo);
    dom.localVideoInput.addEventListener("change", () => {
      uploadLocalVideo(dom.localVideoInput.files?.[0]);
    });
    dom.videoUrl.addEventListener("input", showTongjiPanel);
    $("#tongji-login").addEventListener("click", () => updateTongji("login"));
    $("#tongji-refresh").addEventListener("click", () => updateTongji("status", true));
    $("#tongji-logout").addEventListener("click", () => updateTongji("logout"));
    dom.useUrl.addEventListener("click", useVideoUrl);
    dom.videoUrl.addEventListener("keydown", (event) => {
      if (event.key === "Enter") {
        event.preventDefault();
        useVideoUrl();
      }
    });
    dom.processVideo.addEventListener("click", startProcess);
    dom.askForm.addEventListener("submit", askQuestion);
    dom.apiToggle.addEventListener("click", toggleApiPanel);
    dom.modelMenuToggle.addEventListener("click", toggleModelMenu);
    dom.llmModel.addEventListener("click", openModelMenu);
    dom.llmModel.addEventListener("keydown", (event) => {
      if (event.key === "ArrowDown") {
        event.preventDefault();
        openModelMenu();
      } else if (event.key === "Escape") {
        setModelMenuOpen(false);
      }
    });
    dom.modelMenu.addEventListener("keydown", (event) => {
      if (event.key === "Escape") {
        setModelMenuOpen(false);
        dom.llmModel.focus();
      }
    });
    document.addEventListener("click", (event) => {
      const target = event.target;
      if (!(target instanceof Element) || !target.closest(".model-field")) {
        setModelMenuOpen(false);
      }
    });
    dom.llmBaseUrl.addEventListener("input", () => scheduleModelDiscovery());
    dom.llmBaseUrl.addEventListener("change", () => scheduleModelDiscovery(0));
    dom.llmApiKey.addEventListener("input", () => scheduleModelDiscovery());
    dom.llmApiKey.addEventListener("change", () => scheduleModelDiscovery(0, true));
    dom.llmMode.addEventListener("change", () => {
      app.discoveredModels = [];
      renderModelOptions([]);
      toggleModelSourceFields();
      scheduleModelDiscovery(100);
    });
    dom.asrMode.addEventListener("change", toggleModelSourceFields);
    dom.asrEngine.addEventListener("change", toggleModelSourceFields);
    dom.saveConfig.addEventListener("click", () => saveConfig(true));
    dom.testLlm.addEventListener("click", testLlm);
    dom.openPdf.addEventListener("click", async () => {
      try {
        const response = await fetch("/api/download-pdf", {
          credentials: "same-origin",
        });
        if (!response.ok) {
          let data = {};
          try {
            data = await response.json();
          } catch {
            data = {};
          }
          throw new Error(data.error || "PDF 尚未生成");
        }
        const blob = await response.blob();
        const url = URL.createObjectURL(blob);
        const anchor = document.createElement("a");
        anchor.href = url;
        anchor.download = "handout.pdf";
        anchor.click();
        setTimeout(() => URL.revokeObjectURL(url), 1000);
      } catch (error) {
        showToast(error.message, "error");
      }
    });
    dom.sourceDialog.addEventListener("click", (event) => {
      if (event.target === dom.sourceDialog) dom.sourceDialog.close();
    });
    bindFileDropZone(dom.materialsCard, (files) => uploadMaterials(files));
    bindFileDropZone(dom.notesPanel, (files) => uploadMaterials(files));
    bindFileDropZone(dom.sourceCard, (files) => {
      if (files[0]) uploadLocalVideo(files[0]);
    });
    window.addEventListener("dragover", (event) => {
      if (event.dataTransfer?.types && Array.from(event.dataTransfer.types).includes("Files")) {
        event.preventDefault();
      }
    });
    window.addEventListener("drop", (event) => {
      if (event.dataTransfer?.types && Array.from(event.dataTransfer.types).includes("Files")) {
        event.preventDefault();
      }
    });
    bindVideoEvents();
  }

  async function init() {
    bindEvents();
    refreshIcons();
    updatePlayIcon();
    updateVolumeIcon();
    try {
      await loadState();
      await Promise.all([loadConfig(), loadTimeline(), loadNote(), loadMaterials()]);
    } catch (error) {
      showToast(error.message || "应用加载失败", "error");
      setJobStatus("连接失败", "error");
    }
    refreshIcons();
  }

  document.addEventListener("DOMContentLoaded", init);
})();
