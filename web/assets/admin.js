(() => {
  "use strict";

  const $ = (selector, root = document) => root.querySelector(selector);
  const $$ = (selector, root = document) => Array.from(root.querySelectorAll(selector));

  const statusLabels = {
    new: "待处理",
    processed: "已处理",
    rewarded: "已奖励",
  };

  const dom = {
    authState: $("#auth-state"),
    refresh: $("#refresh-feedback"),
    logout: $("#logout"),
    loginPanel: $("#login-panel"),
    loginHint: $("#login-hint"),
    loginForm: $("#login-form"),
    adminToken: $("#admin-token"),
    loginButton: $("#login-button"),
    loginMessage: $("#login-message"),
    dashboard: $("#dashboard"),
    feedbackList: $("#feedback-list"),
    emptyState: $("#empty-state"),
    lastRefreshed: $("#last-refreshed"),
    toast: $("#admin-toast"),
    counts: {
      all: $("#count-all"),
      new: $("#count-new"),
      processed: $("#count-processed"),
      rewarded: $("#count-rewarded"),
    },
  };

  const state = {
    items: [],
    counts: { all: 0, new: 0, processed: 0, rewarded: 0 },
    filter: "",
    toastTimer: null,
  };

  function setText(element, value) {
    if (element) element.textContent = value == null ? "" : String(value);
  }

  function showToast(message, kind = "info") {
    setText(dom.toast, message);
    dom.toast.dataset.kind = kind;
    dom.toast.hidden = false;
    clearTimeout(state.toastTimer);
    state.toastTimer = setTimeout(() => {
      dom.toast.hidden = true;
    }, 3600);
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
    let data = {};
    try {
      data = await response.json();
    } catch {
      data = {};
    }
    if (!response.ok) {
      const error = new Error(data.error || `请求失败（${response.status}）`);
      error.status = response.status;
      error.data = data;
      throw error;
    }
    return data;
  }

  function formatDate(value) {
    const date = new Date(value);
    if (Number.isNaN(date.getTime())) return value || "";
    return new Intl.DateTimeFormat("zh-CN", {
      year: "numeric",
      month: "2-digit",
      day: "2-digit",
      hour: "2-digit",
      minute: "2-digit",
    }).format(date);
  }

  function renderCounts() {
    for (const key of ["all", "new", "processed", "rewarded"]) {
      setText(dom.counts[key], state.counts[key] || 0);
    }
    $$(".stat-card").forEach((button) => {
      button.classList.toggle("is-active", button.dataset.filter === state.filter);
    });
  }

  function createButton(label, className, onClick) {
    const button = document.createElement("button");
    button.type = "button";
    button.className = `button ${className || ""}`.trim();
    button.textContent = label;
    button.addEventListener("click", onClick);
    return button;
  }

  function renderFeedbackCard(item) {
    const card = document.createElement("article");
    card.className = "feedback-card";

    const main = document.createElement("div");
    main.className = "feedback-main";
    const meta = document.createElement("div");
    meta.className = "feedback-meta";
    const badge = document.createElement("span");
    badge.className = "status-badge";
    badge.dataset.status = item.status;
    setText(badge, statusLabels[item.status] || item.status);
    const qq = document.createElement("span");
    qq.className = "qq";
    setText(qq, `QQ：${item.qq}`);
    const createdAt = document.createElement("span");
    createdAt.className = "created-at";
    setText(createdAt, formatDate(item.created_at));
    meta.append(badge, qq, createdAt);

    const content = document.createElement("p");
    content.className = "feedback-content";
    setText(content, item.content || "（用户只提交了图片）");
    main.append(meta, content);

    if (Array.isArray(item.images) && item.images.length) {
      const images = document.createElement("div");
      images.className = "feedback-images";
      item.images.forEach((image, index) => {
        const link = document.createElement("a");
        link.href = image.url;
        link.target = "_blank";
        link.rel = "noopener";
        link.setAttribute("aria-label", `查看反馈图片 ${index + 1}`);
        const img = document.createElement("img");
        img.src = image.url;
        img.alt = image.name || `反馈图片 ${index + 1}`;
        img.loading = "lazy";
        link.appendChild(img);
        images.appendChild(link);
      });
      main.appendChild(images);
    }

    const side = document.createElement("aside");
    side.className = "feedback-side";
    const label = document.createElement("label");
    setText(label, "奖励备注");
    const note = document.createElement("textarea");
    note.className = "reward-note";
    note.maxLength = 500;
    note.placeholder = "例如：已发放 10 元红包";
    note.value = item.reward_note || "";
    const actions = document.createElement("div");
    actions.className = "side-actions";

    const update = async (status) => {
      const buttons = $$("button", actions);
      buttons.forEach((button) => {
        button.disabled = true;
      });
      try {
        await requestJson("/api/admin/feedback/status", {
          method: "POST",
          body: JSON.stringify({
            id: item.id,
            status,
            reward_note: note.value.trim(),
          }),
        });
        showToast("反馈状态已更新", "success");
        await loadFeedback();
      } catch (error) {
        showToast(error.message, "error");
        buttons.forEach((button) => {
          button.disabled = false;
        });
      }
    };

    actions.append(
      createButton("保存备注", "secondary", () => update(item.status)),
      createButton("标记已处理", "secondary", () => update("processed")),
      createButton("标记已奖励", "primary", () => update("rewarded")),
    );
    side.append(label, note, actions);
    card.append(main, side);
    return card;
  }

  function renderFeedback() {
    dom.feedbackList.replaceChildren();
    const items = state.filter
      ? state.items.filter((item) => item.status === state.filter)
      : state.items;
    dom.emptyState.hidden = items.length > 0;
    items.forEach((item) => {
      dom.feedbackList.appendChild(renderFeedbackCard(item));
    });
    renderCounts();
  }

  async function loadFeedback() {
    dom.refresh.disabled = true;
    try {
      const data = await requestJson("/api/admin/feedback");
      state.items = Array.isArray(data.items) ? data.items : [];
      state.counts = data.counts || state.counts;
      renderFeedback();
      setText(
        dom.lastRefreshed,
        `更新于 ${new Intl.DateTimeFormat("zh-CN", {
          hour: "2-digit",
          minute: "2-digit",
          second: "2-digit",
        }).format(new Date())}`,
      );
    } catch (error) {
      if (error.status === 401) {
        await loadSession();
        return;
      }
      showToast(error.message, "error");
    } finally {
      dom.refresh.disabled = false;
    }
  }

  function showLogin(session = {}) {
    dom.dashboard.hidden = true;
    dom.loginPanel.hidden = false;
    dom.refresh.hidden = true;
    dom.logout.hidden = true;
    setText(dom.authState, "需要验证");
    if (!session.token_configured) {
      setText(
        dom.loginHint,
        "服务器还没有配置 JIJI_ADMIN_TOKEN。当前只能从服务器本机直接访问 /admin。",
      );
      dom.adminToken.disabled = true;
      dom.loginButton.disabled = true;
    } else {
      setText(dom.loginHint, "请输入服务器环境变量 JIJI_ADMIN_TOKEN 中配置的令牌。");
      dom.adminToken.disabled = false;
      dom.loginButton.disabled = false;
    }
  }

  function showDashboard() {
    dom.loginPanel.hidden = true;
    dom.dashboard.hidden = false;
    dom.refresh.hidden = false;
    dom.logout.hidden = false;
    setText(dom.authState, "管理员已验证");
  }

  async function loadSession() {
    try {
      const session = await requestJson("/api/admin/session");
      if (session.authorized) {
        showDashboard();
        await loadFeedback();
      } else {
        showLogin(session);
      }
    } catch (error) {
      showLogin({});
      showToast(error.message, "error");
    }
  }

  dom.loginForm.addEventListener("submit", async (event) => {
    event.preventDefault();
    setText(dom.loginMessage, "");
    dom.loginButton.disabled = true;
    try {
      await requestJson("/api/admin/login", {
        method: "POST",
        body: JSON.stringify({ token: dom.adminToken.value.trim() }),
      });
      dom.adminToken.value = "";
      showDashboard();
      await loadFeedback();
    } catch (error) {
      setText(dom.loginMessage, error.message);
    } finally {
      dom.loginButton.disabled = false;
    }
  });

  dom.logout.addEventListener("click", async () => {
    try {
      await requestJson("/api/admin/logout", {
        method: "POST",
        body: "{}",
      });
    } finally {
      await loadSession();
    }
  });

  dom.refresh.addEventListener("click", loadFeedback);
  $$(".stat-card").forEach((button) => {
    button.addEventListener("click", () => {
      state.filter = button.dataset.filter || "";
      renderFeedback();
    });
  });

  loadSession();
})();
