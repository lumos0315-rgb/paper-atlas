(() => {
  "use strict";
  const $ = (s) => document.querySelector(s);
  const panel = $("#ideas-panel"), modes = $("#idea-modes"), search = $("#search-form"), content = $("#content");
  if (!panel || !modes || !search) return;
  const key = "paper-atlas.accepted-ideas.v1";
  const receipts = new Map();
  let active = false, current = null, submitting = false, importing = false, revision = 0, timer = 0;
  let mode = "checking", lastTopic = null, lastReport = "", lastPublished = false;
  let originalHeading;

  panel.innerHTML = '<h2>查找可验证的创新点</h2><p class="idea-intro">输入关键词或研究问题，查看近邻论文、可尝试的改动和最小验证实验。</p>' +
    '<div class="idea-status" aria-live="polite"><span data-availability>正在检查实验室服务…</span>' +
    '<button type="button" class="text-action" data-refresh>重新检查</button></div>' +
    '<form id="idea-form" class="idea-form" autocomplete="off" hidden><label class="idea-field">研究方向或问题' +
    '<textarea id="idea-question" required maxlength="1200" rows="3" placeholder="例如：双臂协作时发生遮挡，怎样恢复物体与手的接触状态？"></textarea></label>' +
    '<p class="idea-intro">最多 1,200 字。提交后，Codex 会复核你的问题和检索到的公开论文片段。</p>' +
    '<div class="idea-fields"><label class="idea-field">课题组邀请码<input id="idea-invite" required type="password" maxlength="512" autocomplete="off" spellcheck="false" /></label>' +
    '<label class="idea-field">查新起点<select id="idea-where"><option value="current">当前范围</option><option value="all">全库</option></select></label>' +
    '<button class="action primary" id="idea-submit" type="submit" disabled>开始查新</button></div></form>' +
    '<p class="idea-help" role="status" data-feedback></p>' +
    '<details class="idea-receipts"><summary>用任务回执查看进度</summary><label class="idea-field idea-saved" hidden>本机已受理的任务<select id="idea-history"></select></label>' +
    '<form class="idea-import" autocomplete="off"><label class="idea-field">任务回执<input id="idea-receipt" type="password" required autocomplete="off" spellcheck="false" placeholder="粘贴已受理任务的回执" /></label>' +
    '<button type="submit" class="action ghost">查看任务</button></form><p class="idea-help" role="status" data-import-note></p></details>' +
    '<section class="idea-task" hidden><div class="idea-task-head"><h3 data-task-title>研究任务</h3><button class="action ghost" type="button" data-download hidden>下载报告</button></div>' +
    '<p class="idea-task-info" aria-live="polite" data-task-info></p><p class="idea-run-id" data-run-id></p><div class="idea-receipt-line">' +
    '<button class="text-action" type="button" data-copy>复制任务回执</button><button class="text-action" type="button" data-forget>移除本机回执</button></div>' +
    '<input class="idea-copy-value" aria-label="可复制的任务回执" readonly hidden /><p class="idea-receipt-notice" role="status"></p><article class="idea-report"></article></section>';

  const form = $("#idea-form"), submit = $("#idea-submit"), invite = $("#idea-invite"), question = $("#idea-question");
  const task = panel.querySelector(".idea-task"), report = panel.querySelector(".idea-report");
  const availability = panel.querySelector("[data-availability]"), refreshButton = panel.querySelector("[data-refresh]");
  const feedback = panel.querySelector("[data-feedback]"), importNote = panel.querySelector("[data-import-note]");
  const history = $("#idea-history"), where = $("#idea-where");
  const scopeForm = $("#scope-form");
  const validID = (id) => typeof id === "string" && /^[a-zA-Z0-9_-]{1,160}$/.test(id);
  const validSecret = (value) => typeof value === "string" && /^[!-~]{1,2048}$/.test(value);
  const labelStatus = {
    running: "研究进行中", done: "研究已完成", error: "本次研究未完成", interrupted: "本次研究已中断",
  };
  const reportKinds = { approved: "已审查研究方案", research_decision: "选题查新结论", evidence_limited: "当前证据下的研究报告" };
  try {
    const saved = JSON.parse(localStorage.getItem(key) || "[]");
    for (const r of Array.isArray(saved) ? saved : []) {
      if (validID(r.id) && validSecret(r.receipt) && typeof r.server === "string") receipts.set(r.id, r);
    }
    current = [...receipts.values()].at(-1) || null;
  } catch (_) {}

  function remember() {
    try { localStorage.setItem(key, JSON.stringify([...receipts.values()])); return true; }
    catch (_) { return false; }
  }
  function updateHistory() {
    history.replaceChildren();
    for (const r of [...receipts.values()].reverse()) {
      history.append(new Option((r.date || "") + " · " + r.id, r.id));
    }
    if (current) history.value = current.id;
    history.closest("label").hidden = !receipts.size;
  }
  function inspectScope() {
    const p = new URL(location.href).searchParams;
    const venue = p.get("venue") || "", year = p.get("year") || "";
    const searchView = p.get("view") === "search" || p.has("q");
    let node = p.get("node") || "root";
    let topicLabel = node !== "root" ? content.querySelector('.crumbs [aria-current="page"]')?.textContent || "当前主题" : "";
    if (searchView && lastTopic && lastTopic.venue === venue && lastTopic.year === year) {
      node = lastTopic.node; topicLabel = lastTopic.topicLabel;
    } else if (!searchView) {
      lastTopic = { venue, year, node, topicLabel };
    }
    const label = [venue, year && (year === "0" ? "年份待核" : year + " 年"), topicLabel].filter(Boolean).join(" · ");
    where.options[0].textContent = label || "全库";
    where.options[0].hidden = !label;
    if (!label) where.value = "all";
    return { venue, year, node };
  }

  function setMode(value) {
    mode = value;
    const statuses = {
      checking: "正在检查实验室服务…",
      ready: "实验室服务在线，可以提交研究问题",
      busy: "正在处理其他研究任务，稍后再试",
      offline: "创新点功能暂不可用",
    };
    availability.textContent = statuses[value];
    availability.parentElement.dataset.mode = value;
    form.hidden = value !== "ready";
    submit.disabled = value !== "ready" || submitting;
    if (value === "offline" || value === "busy") { invite.value = ""; question.value = ""; }
  }
  function markResearchView() {
    const heading = $("#page-title"), browse = $("#browse-nav"), searchNav = $("#search-nav");
    if (heading.textContent !== "研究创新点") {
      originalHeading = { text: heading.textContent, title: document.title, map: browse.hasAttribute("aria-current") };
    }
    heading.textContent = "研究创新点"; document.title = "研究创新点 · Paper Atlas";
    browse.removeAttribute("aria-current"); searchNav.setAttribute("aria-current", "page");
  }
  function markURL(on) {
    const u = new URL(location.href);
    if (on && u.hash !== "#ideas") u.hash = "ideas";
    else if (!on && u.hash === "#ideas") u.hash = "";
    else return;
    window.history.replaceState(window.history.state, "", u);
  }
  function modeTabs(ideas, updateURL = true) {
    active = ideas;
    if (updateURL) markURL(ideas);
    revision++;
    clearTimeout(timer);
    panel.hidden = !ideas;
    search.hidden = ideas;
    content.hidden = ideas;
    const pt = $("#idea-paper-tab"), it = $("#idea-tab");
    for (const [tab, selected] of [[pt, !ideas], [it, ideas]]) {
      tab.tabIndex = selected ? 0 : -1;
      tab.setAttribute("aria-selected", String(selected));
    }
    if (!ideas) {
      if (originalHeading && $("#page-title").textContent === "研究创新点") {
        $("#page-title").textContent = originalHeading.text; document.title = originalHeading.title;
        $("#browse-nav").removeAttribute("aria-current"); $("#search-nav").removeAttribute("aria-current");
        $(originalHeading.map ? "#browse-nav" : "#search-nav").setAttribute("aria-current", "page");
      }
      originalHeading = null;
      invite.value = ""; question.value = ""; $("#idea-receipt").value = "";
      const copy = panel.querySelector(".idea-copy-value"); copy.value = ""; copy.hidden = true;
      return;
    }
    markResearchView();
    const s = inspectScope();
    where.value = (s.venue || s.year || s.node !== "root") ? "current" : "all";
    feedback.textContent = ""; importNote.textContent = "";
    setMode("checking");
    renderReceipt();
    refresh();
  }
  for (const [idx, id] of ["idea-paper-tab", "idea-tab"].entries()) {
    const tab = document.getElementById(id);
    tab.onclick = () => modeTabs(idx === 1);
    tab.onkeydown = (e) => {
      if (!["ArrowLeft", "ArrowRight", "Home", "End"].includes(e.key)) return;
      const next = e.key === "Home" ? 0 : e.key === "End" ? 1 : 1 - idx;
      e.preventDefault(); modeTabs(next === 1);
      document.getElementById(next === 1 ? "idea-tab" : "idea-paper-tab").focus();
    };
  }
  document.addEventListener("click", (e) => {
    if (e.target.closest("#browse-nav,#brand,#search-nav")) {
      if (!active) inspectScope();
      else modeTabs(false);
    }
  }, true);
  window.addEventListener("popstate", () => {
    if (active || location.hash === "#ideas") modeTabs(location.hash === "#ideas", false);
  });
  new MutationObserver(() => {
    if (content.getAttribute("aria-busy") === "false") {
      inspectScope();
      if (active) markResearchView();
    }
  }).observe(content, { attributes: true, attributeFilter: ["aria-busy"] });
  if (scopeForm) scopeForm.addEventListener("submit", () => queueMicrotask(() => {
    const s = inspectScope();
    if (active) {
      markURL(true);
      where.value = (s.venue || s.year || s.node !== "root") ? "current" : "all";
    }
  }));

  function unavailable() { return new Error("创新点功能暂不可用"); }
  async function fetchJSON(url, options = {}, timeout = 6500) {
    const controller = new AbortController();
    const timeoutID = setTimeout(() => controller.abort(), timeout);
    try {
      const res = await fetch(url, { ...options, signal: controller.signal, credentials: "omit",
        cache: "no-store", redirect: "error", referrerPolicy: "no-referrer" });
      if (!res.ok) {
        const err = new Error("请求失败"); err.status = res.status; throw err;
      }
      const json = await res.json();
      return { json, status: res.status };
    } finally { clearTimeout(timeoutID); }
  }
  const loopback = (host) => ["localhost", "127.0.0.1", "[::1]"].includes(host);
  function receiver(config) {
    const target = config?.endpoint;
    if (typeof target !== "string" || !target.trim()) throw unavailable();
    const url = new URL(target, document.baseURI);
    const local = loopback(location.hostname) && loopback(url.hostname);
    if (!(url.protocol === "https:" || (local && url.protocol === "http:")) ||
        url.username || url.password || url.hash || url.search) throw unavailable();
    return url.href.replace(/\/+$/, "");
  }
  function url64(bytes) {
    return btoa(String.fromCharCode(...bytes)).replaceAll("+", "-").replaceAll("/", "_").replace(/=+$/g, "");
  }
  async function verifiedService() {
    const { json: config } = await fetchJSON(new URL("./ideas-config.json", document.baseURI));
    const endpoint = receiver(config);
    const url = new URL(endpoint + "/api/ideas/health");
    const signing = Object.hasOwn(config, "publicKey");
    let nonce = "";
    if (signing) {
      nonce = url64(crypto.getRandomValues(new Uint8Array(24)));
      url.searchParams.set("nonce", nonce);
    }
    const { json: status } = await fetchJSON(url);
    let identity = endpoint;
    if (signing) {
      const pub = config.publicKey;
      if (!pub || pub.kty !== "EC" || pub.crv !== "P-256" || !pub.x || !pub.y || pub.d ||
          status.nonce !== nonce || typeof status.signature !== "string" || !/^[\w-]{86}$/.test(status.signature)) throw unavailable();
      const signature = Uint8Array.from(atob(status.signature.replaceAll("-", "+").replaceAll("_", "/") + "=="), (c) => c.charCodeAt(0));
      const key = await crypto.subtle.importKey("jwk", pub, { name: "ECDSA", namedCurve: "P-256" }, false, ["verify"]);
      const ok = await crypto.subtle.verify({ name: "ECDSA", hash: "SHA-256" }, key, signature, new TextEncoder().encode(nonce));
      if (!ok) throw unavailable();
      identity = "P-256:" + pub.x + "." + pub.y;
    }
    if (status.available !== true || typeof status.busy !== "boolean") throw unavailable();
    return { endpoint, identity, busy: status.busy };
  }
  function schedule(next) {
    clearTimeout(timer);
    if (active && !document.hidden) timer = setTimeout(refresh, next);
  }
  async function readJob(remote, r) {
    if (r.server && r.server !== remote.identity) throw new Error("回执所属的研究服务与当前服务不同");
    const { json } = await fetchJSON(remote.endpoint + "/api/ideas/jobs/" + encodeURIComponent(r.id),
      { headers: { Authorization: "Bearer " + r.receipt } }, 10000);
    if (json.id !== r.id || !Object.hasOwn(labelStatus, json.status)) throw new Error("研究任务状态暂时无法核对");
    return json;
  }
  async function refresh() {
    if (!active || submitting || importing) return;
    const mark = ++revision;
    clearTimeout(timer);
    let remote;
    try { remote = await verifiedService(); }
    catch (_) {
      if (mark !== revision || !active) return;
      setMode("offline");
      if (current && !lastPublished) panel.querySelector("[data-task-info]").textContent = "服务暂时离线，可凭回执稍后查看。";
      schedule(45000);
      return;
    }
    if (mark !== revision || !active) return;
    setMode(remote.busy ? "busy" : "ready");
    let next = 35000;
    if (current) {
      try {
        const job = await readJob(remote, current);
        if (mark !== revision || !active) return;
        showJob(job);
        if (job.status === "running") next = 8000;
      } catch (e) {
        if (mark !== revision || !active) return;
        showReadError(e);
      }
    }
    schedule(next);
  }
  function errorForReceipt(e) {
    if ([401, 403, 404].includes(e.status)) return "回执无效或这项任务已失效。";
    if (e.message === "回执所属的研究服务与当前服务不同") return e.message;
    return "暂时无法读取任务，请稍后凭回执重试。";
  }
  function showReadError(e) { panel.querySelector("[data-task-info]").textContent = errorForReceipt(e); }
  function renderReceipt() {
    updateHistory();
    task.hidden = !current;
    const copy = panel.querySelector(".idea-copy-value"); copy.value = ""; copy.hidden = true;
    panel.querySelector(".idea-receipt-notice").textContent = "";
    panel.querySelector("[data-task-title]").textContent = "研究任务";
    panel.querySelector("[data-run-id]").textContent = current ? "任务号 " + current.id : "";
    panel.querySelector("[data-task-info]").textContent = current ? "正在读取已受理的任务…" : "";
    report.replaceChildren();
    lastReport = ""; lastPublished = false;
    panel.querySelector("[data-download]").hidden = true;
  }
  function accept(id, receipt, server) {
    current = { id, receipt, server, date: new Intl.DateTimeFormat("zh-CN", { dateStyle: "medium" }).format(Date.now()) };
    receipts.set(id, current);
    const persisted = remember();
    renderReceipt();
    if (!persisted) panel.querySelector(".idea-receipt-notice").textContent = "此浏览器未保存回执，请复制后妥善保留。";
  }
  function validQuestion() {
    return question.value.trim() && invite.value.trim();
  }
  form.onsubmit = async (event) => {
    event.preventDefault();
    if (!active || mode !== "ready" || submitting || importing || !validQuestion()) return;
    if ([...question.value.trim()].length > 1200) { feedback.textContent = "研究问题请控制在 1,200 字以内。"; return; }
    submitting = true;
    submit.disabled = true; submit.textContent = "正在提交…"; feedback.textContent = "";
    clearTimeout(timer); const start = ++revision;
    let sent = false;
    try {
      const remote = await verifiedService();
      if (start !== revision || !active) return;
      if (remote.busy) { setMode("busy"); return; }
      const s = where.value === "all" ? { venue: "", year: "", node: "root" } : inspectScope();
      const value = question.value.trim(), invitation = invite.value.trim();
      if (!value || !invitation) return;
      sent = true;
      const { json, status } = await fetchJSON(remote.endpoint + "/api/ideas/jobs", {
        method: "POST", headers: { "Content-Type": "application/json", Authorization: "Bearer " + invitation },
        body: JSON.stringify({ question: value, venue: s.venue, year: s.year, node: s.node }),
      }, 15000);
      if (status !== 201 || !validID(json.id) || !validSecret(json.receipt)) throw new Error("未收到有效回执");
      accept(json.id, json.receipt, remote.identity);
      invite.value = ""; question.value = "";
      feedback.textContent = "已受理，可以凭任务回执回来查看。";
    } catch (e) {
      if (e.status === 409) setMode("busy");
      else if (e.status === 401 || e.status === 403) { invite.value = ""; feedback.textContent = "邀请码无效，请重新输入。"; invite.focus(); }
      else if (e.status === 400 || e.status === 422) feedback.textContent = "研究问题或所选范围无效，请修改后重试。";
      else {
        setMode("offline");
        if (sent && e.status !== 503) feedback.textContent = "未收到任务回执，本次提交状态无法确认。";
      }
    } finally {
      submitting = false; submit.textContent = "开始查新"; submit.disabled = mode !== "ready";
      if (active) schedule(current ? 700 : 12000);
    }
  };
  history.onchange = () => {
    current = receipts.get(history.value) || null;
    renderReceipt(); refresh();
  };
  panel.querySelector(".idea-import").onsubmit = async (event) => {
    event.preventDefault();
    if (importing || submitting) return;
    const input = $("#idea-receipt");
    const match = /^([a-zA-Z0-9_-]{1,160})\s*:\s*(\S+)$/.exec(input.value.trim());
    input.value = "";
    if (!match || !validSecret(match[2])) { importNote.textContent = "请粘贴完整的任务号和回执。"; return; }
    const r = { id: match[1], receipt: match[2] };
    importing = true; clearTimeout(timer); const mark = ++revision;
    try {
      const remote = await verifiedService();
      if (!active || mark !== revision) return;
      setMode(remote.busy ? "busy" : "ready");
      const job = await readJob(remote, r);
      if (!active || mark !== revision) return;
      accept(r.id, r.receipt, remote.identity); showJob(job);
      importNote.textContent = "已打开对应研究任务。";
    } catch (e) {
      if (active && mark === revision) importNote.textContent = errorForReceipt(e);
    } finally {
      importing = false; schedule(8000);
    }
  };
  panel.querySelector("[data-copy]").onclick = async () => {
    if (!current) return;
    const value = current.id + ":" + current.receipt;
    const note = panel.querySelector(".idea-receipt-notice");
    try { await navigator.clipboard.writeText(value); note.textContent = "任务回执已复制。"; }
    catch (_) {
      const field = panel.querySelector(".idea-copy-value"); field.value = value; field.hidden = false;
      field.focus(); field.select(); note.textContent = "请复制已选中的回执。";
    }
  };
  panel.querySelector("[data-forget]").onclick = () => {
    if (!current) return;
    receipts.delete(current.id); remember();
    current = [...receipts.values()].at(-1) || null;
    renderReceipt(); refresh();
  };
  // A report is untrusted text. Only ordinary web links create clickable elements.
  function inline(parent, text) {
    const tokens = /\[([^\]\n]+)\]\((?:<([^<>\n]+)>|([^()\s]+))\)|<(https?:\/\/[^<>\s]+)>|\*\*([^*\n]+)\*\*|\x60([^\x60\n]+)\x60|https?:\/\/[^\s<>《》「」，。]+/g;
    let at = 0;
    for (const m of text.matchAll(tokens)) {
      parent.append(text.slice(at, m.index)); at = m.index + m[0].length;
      if (m[5] || m[6]) {
        const node = document.createElement(m[5] ? "strong" : "code"); node.textContent = m[5] || m[6]; parent.append(node); continue;
      }
      const bare = !m[1] && !m[4];
      const href = m[2] || m[3] || m[4] || m[0].replace(/[.,;]+$/, "");
      try {
        const u = new URL(href);
        if (!["https:", "http:"].includes(u.protocol) || u.username || u.password) throw new Error();
        const a = document.createElement("a"); a.href = u.href; a.target = "_blank"; a.rel = "noopener noreferrer";
        a.textContent = m[1] || href; parent.append(a);
        if (bare) parent.append(m[0].slice(href.length));
      } catch (_) { parent.append(m[1] || m[0]); }
    }
    parent.append(text.slice(at));
  }
  function renderMarkdown(markdown) {
    report.replaceChildren();
    let para = [], list = null, fence = null;
    function flush() {
      if (!para.length) return;
      const p = document.createElement("p"); inline(p, para.join(" ")); report.append(p); para = [];
    }
    for (const line of markdown.split(/\r?\n/)) {
      const s = line.trim();
      if (/^\x60{3}/.test(s)) {
        flush(); list = null;
        if (fence) fence = null;
        else { fence = document.createElement("pre"); report.append(fence); }
        continue;
      }
      if (fence) { fence.append(line + "\n"); continue; }
      if (!s) { flush(); list = null; continue; }
      const heading = /^(#{1,6})\s+(.+)$/.exec(s);
      if (heading) {
        flush(); list = null; const h = document.createElement("h" + Math.min(5, heading[1].length + 2)); inline(h, heading[2]); report.append(h); continue;
      }
      const item = /^([-*+]|\d+[.)])\s+(.+)$/.exec(s);
      if (item) {
        flush(); const type = /^\d/.test(item[1]) ? "OL" : "UL";
        if (!list || list.tagName !== type) { list = document.createElement(type); report.append(list); }
        const li = document.createElement("li"); inline(li, item[2]); list.append(li); continue;
      }
      list = null; para.push(s);
    }
    flush();
  }
  function showJob(job) {
    panel.querySelector("[data-task-title]").textContent = labelStatus[job.status];
    const kind = reportKinds[job.report_kind] || "";
    panel.querySelector("[data-task-info]").textContent = [job.stage, kind, job.message].filter((x) => typeof x === "string" && x).join(" · ");
    const markdown = typeof job.report === "string" ? job.report : "";
    if (markdown !== lastReport) renderMarkdown(markdown);
    lastReport = markdown; lastPublished = job.status === "done" && Boolean(markdown);
    panel.querySelector("[data-download]").hidden = !markdown;
  }
  panel.querySelector("[data-download]").onclick = () => {
    if (!current || !lastReport) return;
    const a = document.createElement("a");
    const u = URL.createObjectURL(new Blob([lastReport], { type: "text/markdown;charset=utf-8" }));
    a.href = u; a.download = "研究报告-" + current.id + ".md"; document.body.append(a); a.click(); a.remove();
    setTimeout(() => URL.revokeObjectURL(u), 30000);
  };
  refreshButton.onclick = refresh;
  document.addEventListener("visibilitychange", () => {
    clearTimeout(timer);
    if (active && !document.hidden) refresh();
  });
  window.addEventListener("pagehide", () => {
    question.value = ""; invite.value = ""; $("#idea-receipt").value = "";
    const copy = panel.querySelector(".idea-copy-value"); copy.value = ""; copy.hidden = true;
  });
  modes.hidden = false;
  if (location.hash === "#ideas") modeTabs(true, false);
})();
