(() => {
  "use strict";
  const $ = (s) => document.querySelector(s),
    panel = $("#ideas-panel"),
    tabs = $("#idea-modes");
  if (!panel || !tabs) return;
  const db = window.AtlasSelection,
    study = window.AtlasStudy;
  panel.innerHTML =
    '<div class="study-head study-intro"><div class="study-intro-title"><h2>从所选论文找创新点</h2><p>阅读摘要、比较方法，形成三条研究假设。</p></div>' +
    '<div class="study-picker"><span class="selection-hint" id="study-pick-hint"></span><button type="button" class="action ghost" id="choose-papers">选择论文</button></div>' +
    '<span class="picked-sum">已选 <b data-picked-count>0</b> 篇</span></div>' +
    '<details id="study-picks"><summary>查看勾选名单</summary><div id="pick-preview"></div><nav class="pick-pages" id="pick-pager"></nav></details>' +
    '<form id="model-config" autocomplete="off"><div class="model-grid"><label>模型 API 地址<input id="model-url" type="url" required placeholder="https://你的模型地址/v1"></label>' +
    '<label>个人 API Key<input id="model-key" type="password" required autocomplete="off" spellcheck="false" placeholder="仅在本次打开页面时使用"></label>' +
    '<label>模型 ID<input id="model-name" required></label></div><button type="submit" class="action ghost">测试连接</button> <span id="connection-note" role="status"></span></form>' +
    '<label class="idea-field">研究方向（可选）<input id="study-focus" maxlength="300" placeholder="可进一步限定想比较的问题"></label>' +
    '<div class="study-actions"><button id="study-start" type="button" class="action primary">从所选论文开始</button><button id="study-resume" type="button" class="action primary" hidden>从上一步继续</button>' +
    '<button id="study-stop" type="button" class="action ghost" hidden>停止</button><button id="study-archive" type="button" class="text-action" hidden>退出本次研究</button></div><p id="study-notice" role="status"></p>' +
    '<details id="study-history"><summary>历史使用记录</summary><div id="study-history-list"></div></details>' +
    '<section id="study-task" hidden><div class="study-head"><h3>阅读与研究进度</h3><span id="study-count"></span></div><progress id="study-progress" max="1" value="0"></progress><p id="study-stage" role="status"></p>' +
    '<section id="study-cards"><h3>论文阅读卡片</h3><div id="study-card-list"></div><nav id="card-pages" class="pick-pages"></nav></section>' +
    '<form id="supplement-form" hidden><label>论文编号（P 后的数字）<input id="supplement-index" type="number" min="1"></label><label>摘要来源网址<input id="supplement-url" type="url"></label>' +
    '<label>补充的摘要<textarea id="supplement-text" rows="3"></textarea></label><button class="action ghost">保存并续跑</button><button type="button" class="text-action" id="retry-sources">重新查来源</button></form>' +
    '<section id="study-summary" aria-labelledby="study-summary-title"><h3 id="study-summary-title">研究记录</h3>' +
    '<div class="comparison-scroll" role="region" aria-labelledby="study-summary-title" tabindex="0"><table class="comparison-table" aria-labelledby="study-summary-title">' +
    '<thead><tr><th scope="col">编号</th><th scope="col">挑战</th><th scope="col">创新点具体是什么</th><th scope="col">与现有研究的区别</th></tr></thead></table></div></section>' +
    '<div id="study-ideas"></div><button id="study-download" type="button" class="action primary" hidden>下载完整报告（Markdown）</button></section>';
  $("#study-pick-hint").append($("#paper-pick-hint").content.cloneNode(true));
  $("#model-name").value = study.defaultModel;
  const node = (tag, value) => {
    const n = document.createElement(tag);
    if (value != null) n.textContent = value;
    return n;
  };
  const note = (t) => ($("#study-notice").textContent = t);
  let showing = false,
    stamp = 0,
    pickPage = 0,
    cardPage = 0,
    last = null,
    drawing = false,
    pending = false,
    connectionBusy = false;
  function config() {
    return study.configure($("#model-url").value, $("#model-key").value, $("#model-name").value);
  }
  async function useConfig() {
    const values = config();
    await db.put("settings", "model", { base: values.base, model: values.model });
  }
  db.read("settings", "model")
    .then((v) => {
      if (v) {
        $("#model-url").value = v.base;
        $("#model-name").value = v.model;
      }
    })
    .catch(() => note("浏览器无法保存研究进度"));
  function mode() {
    const u = new URL(location.href),
      search = u.searchParams.get("view") === "search" || u.searchParams.has("q");
    showing = search && u.hash === "#ideas";
    tabs.hidden = !search;
    panel.hidden = !showing;
    $("#content").hidden = showing;
    $("#search-form").hidden = showing;
    for (const [sel, active] of [
      ["#idea-paper-tab", !showing],
      ["#idea-tab", showing],
    ]) {
      $(sel).setAttribute("aria-selected", String(active));
      $(sel).tabIndex = active ? 0 : -1;
    }
    if (showing) {
      $("#page-title").textContent = "研究创新点";
      document.title = "研究创新点 · Paper Atlas";
      queue();
    }
  }
  function change(on) {
    const u = new URL(location.href);
    u.hash = on ? "ideas" : "";
    history.pushState(null, "", u);
    if (!on) window.dispatchEvent(new PopStateEvent("popstate"));
    else mode();
  }
  $("#idea-tab").onclick = () => change(true);
  $("#idea-paper-tab").onclick = () => change(false);
  for (const [sel, on] of [
    ["#idea-tab", true],
    ["#idea-paper-tab", false],
  ])
    $(sel).onkeydown = (e) => {
      if (["ArrowLeft", "ArrowRight", "Home", "End"].includes(e.key)) {
        e.preventDefault();
        const next = e.key === "Home" ? false : e.key === "End" ? true : !on;
        change(next);
        $(next ? "#idea-tab" : "#idea-paper-tab").focus();
      }
    };
  window.addEventListener("atlas-route", () => queueMicrotask(mode));
  window.addEventListener("popstate", mode);
  window.addEventListener("hashchange", mode);
  new MutationObserver(() => {
    if (showing && $("#content").getAttribute("aria-busy") === "false")
      $("#page-title").textContent = "研究创新点";
  }).observe($("#content"), { attributes: true, attributeFilter: ["aria-busy"] });
  function pages(root, page, count, size, set) {
    root.replaceChildren();
    if (count <= size) return;
    const n = Math.ceil(count / size);
    for (const [label, delta] of [
      ["上一页", -1],
      ["下一页", 1],
    ]) {
      const b = node("button", label);
      b.type = "button";
      b.className = "page-btn";
      b.disabled = page + delta < 0 || page + delta >= n;
      b.onclick = () => set(page + delta);
      root.append(b);
    }
    root.append(node("span", page + 1 + " / " + n));
  }
  let previewMark = 0;
  async function preview() {
    if (!showing || !$("#study-picks").open) return;
    const turn = ++previewMark,
      ids = db.ids(),
      root = $("#pick-preview");
    pickPage = Math.min(pickPage, Math.max(0, Math.ceil(ids.length / 12) - 1));
    const rows = ids.length
      ? await db.get("refs", { ids: ids.slice(pickPage * 12, pickPage * 12 + 12) })
      : [];
    if (turn !== previewMark) return;
    root.replaceChildren();
    if (!rows.length) root.textContent = "请到论文列表勾选感兴趣的论文。";
    for (const p of rows) {
      const label = node("label");
      label.className = "picked-row";
      const box = node("input");
      box.type = "checkbox";
      box.checked = true;
      box.dataset.pick = "";
      box.value = p.id;
      label.append(box, node("span", p.title));
      root.append(label);
    }
    pages($("#pick-pager"), pickPage, ids.length, 12, (p) => {
      pickPage = p;
      preview().catch((e) => note(e.message));
    });
  }
  function link(label, url) {
    const safe = AtlasAbstracts.url(url);
    if (!safe) return node("span", label);
    const a = node("a", label);
    a.href = safe;
    a.target = "_blank";
    a.rel = "noopener noreferrer";
    return a;
  }
  function showCard(c, index) {
    const d = node("details");
    d.className = "study-card";
    const h = node("summary");
    h.append(
      node("span", "P" + (index + 1) + " · " + c.paper.title),
      node("small", c.status === "read" ? "已读摘要" : "跳过"),
    );
    d.append(h);
    if (c.status === "read") {
      const list = node("dl");
      for (const f of study.fields) list.append(node("dt", f), node("dd", c.fields[f]));
      d.append(node("blockquote", c.quote), link(c.provider, c.source), list);
    }
    if (c.status === "missing" && (c.paper.url || c.paper.doi))
      d.append(link("查看论文出处", c.paper.url || "https://doi.org/" + c.paper.doi));
    if (c.note) d.append(node("p", c.note));
    return d;
  }
  function pointId(ideaNumber, pointNumber, prefix) {
    return prefix + "report-" + ideaNumber + "-point-" + pointNumber;
  }
  function showPoint(id) {
    const heading = document.getElementById(id);
    if (!heading) return;
    heading.closest("details").open = true;
    heading.focus({ preventScroll: true });
    heading.scrollIntoView({ block: "start" });
  }
  function summaryBody(ideaNumber, points, prefix) {
    const group = node("tbody");
    const label = node("th", "创新点 " + ideaNumber);
    label.scope = "rowgroup";
    if (!points) {
      const row = node("tr"),
        pending = node("td", "待生成");
      pending.colSpan = 3;
      pending.className = "point-pending";
      row.append(label, pending);
      group.append(row);
      return group;
    }
    label.rowSpan = points.length;
    if (points.length === 1) {
      const open = node("button", label.textContent);
      open.type = "button";
      open.className = "point-index";
      const id = pointId(ideaNumber, 1, prefix);
      open.setAttribute("aria-controls", id);
      open.setAttribute("aria-label", "查看创新点 " + ideaNumber + " 详文");
      open.onclick = () => showPoint(id);
      label.replaceChildren(open);
    }
    points.forEach((point, i) => {
      const row = node("tr");
      if (i === 0) row.append(label);
      for (const [column, field] of study.pointFields.entries()) {
        const cell = node("td"),
          copy = node("div");
        copy.className = "comparison-copy";
        if (points.length > 1) {
          const number = node(column === 0 ? "button" : "span", i + 1 + ".");
          number.className = "point-index";
          if (column === 0) {
            const id = pointId(ideaNumber, i + 1, prefix);
            number.type = "button";
            number.setAttribute("aria-label", "查看创新点 " + ideaNumber + " 第 " + (i + 1) + " 项详文");
            number.setAttribute("aria-controls", id);
            number.onclick = () => showPoint(id);
          }
          copy.append(number);
        } else copy.classList.add("single-point");
        copy.append(node("span", point[field]));
        cell.append(copy);
        row.append(cell);
      }
      group.append(row);
    });
    return group;
  }
  function detailPoints(ideaNumber, points, prefix) {
    const details = node("details");
    details.className = "report-points";
    details.append(
      node("summary", points.length === 1 ? "方案说明" : "逐项说明（" + points.length + "）"),
    );
    points.forEach((point, i) => {
      const heading = node(
        "h4",
        points.length === 1
          ? "创新点 " + ideaNumber
          : "创新点 " + ideaNumber + " · 第 " + (i + 1) + " 项",
      );
      heading.id = pointId(ideaNumber, i + 1, prefix);
      heading.tabIndex = -1;
      const dl = node("dl");
      for (const field of study.pointFields) dl.append(node("dt", field), node("dd", point[field]));
      details.append(heading, dl);
      if (point.说明) details.append(node("p", point.说明));
    });
    return details;
  }
  async function draw() {
    if (!showing) return;
    const turn = ++stamp;
    await db.ready();
    const j = await study.current();
    if (turn !== stamp || !showing) return;
    last = j;
    $("#study-task").hidden = !j;
    const terminal = !j || ["done", "archived"].includes(j.status),
      running = study.isRunning();
    $("#study-start").hidden = !terminal;
    $("#study-start").disabled = running || !db.size();
    $("#study-resume").hidden = terminal || j.status === "needs_abstract" || running;
    $("#study-stop").hidden = !j || !["running", "paused"].includes(j.status);
    $("#study-archive").hidden = !j;
    if ($("#study-history").open) refreshHistory().catch((e) => note(e.message));
    if (!j) return;
    $("#study-stage").textContent =
      j.stage +
      (j.status === "running" && !running ? " · 进度已保存。可在本页续跑，或查看正在执行的标签页。" : "");
    $("#study-count").textContent =
      "已读摘要 " + j.read + " · 跳过 " + j.missing + " · 共 " + j.total + " 篇";
    $("#study-progress").max = j.total;
    $("#study-progress").value = j.cursor;
    $("#supplement-form").hidden = j.status !== "needs_abstract";
    $("#supplement-index").max = j.total;
    $("#study-download").hidden = j.status !== "done";
    cardPage = Math.min(cardPage, Math.max(0, Math.ceil(j.cursor / 8) - 1));
    const rows = await study.readCards(j.id, cardPage * 8, 8);
    if (turn !== stamp || !showing) return;
    const list = $("#study-card-list"),
      signature = [j.id, cardPage, ...rows.map((c) => c.status + c.paper.id)].join("|");
    if (list.dataset.version !== signature) {
      list.replaceChildren(...rows.map((c, i) => showCard(c, cardPage * 8 + i)));
      list.dataset.version = signature;
    }
    pages($("#card-pages"), cardPage, j.cursor, 8, (p) => {
      cardPage = p;
      queue();
    });
    await renderReport(
      j,
      $("#study-ideas"),
      $("#study-summary table"),
      "",
      () => turn === stamp && showing,
    );
  }
  async function renderReport(j, root, table, prefix, valid) {
    const version = j.id + "|" + j.ideas.length;
    if (root.dataset.version === version) return;
    const groups = j.ideas.map(study.reportPoints);
    const reports = document.createDocumentFragment();
    for (const [i, idea] of j.ideas.entries()) {
      const section = node("section");
      section.className = "idea-result";
      section.append(
        node("h3", "创新点 " + (i + 1) + " · " + idea.标题),
        detailPoints(i + 1, groups[i], prefix),
      );
      const dl = node("dl");
      for (const k of study.ideaFields.slice(1)) dl.append(node("dt", k), node("dd", idea[k]));
      section.append(dl);
      const sources = node("p", "摘要证据　");
      const cards = await Promise.all(
        idea.证据.map((ref) => db.read("cards", [j.id, Number(ref.slice(1)) - 1])),
      );
      if (!valid()) return;
      cards.forEach((card, n) => {
        if (card)
          sources.append(
            link(idea.证据[n] + " · " + card.paper.title, card.landing),
            document.createTextNode("　"),
          );
      });
      section.append(sources);
      reports.append(section);
    }
    if (!valid()) return;
    table.replaceChildren(
      table.tHead,
      ...Array.from({ length: 3 }, (_, i) => summaryBody(i + 1, groups[i], prefix)),
    );
    root.replaceChildren(reports);
    root.dataset.version = version;
  }
  const historyPanel = $("#study-history"),
    historyList = $("#study-history-list");
  let historyVersion = 0;
  async function showHistoryRun(box, j, page = 0) {
    const token = (box.renderToken || 0) + 1;
    box.renderToken = token;
    box.cardPage = page;
    const valid = () => box.open && historyPanel.open && box.isConnected && box.renderToken === token;
    const content = node("div"),
      list = node("div"),
      pager = node("nav");
    pager.className = "pick-pages";
    const cards = await study.readCards(j.id, page * 8, 8);
    if (!valid()) return;
    list.append(...cards.map((c, i) => showCard(c, page * 8 + i)));
    content.append(
      node("p", j.stage + " · 已读摘要 " + j.read + " · 跳过 " + j.missing + " · 共 " + j.total + " 篇"),
      node("h3", "论文阅读卡片"),
      list,
      pager,
    );
    pages(pager, page, j.cursor, 8, (n) => showHistoryRun(box, j, n).catch((e) => note(e.message)));
    if (j.ideas.length) {
      const wrap = node("div"),
        table = node("table"),
        reports = node("div");
      wrap.className = "comparison-scroll";
      table.className = "comparison-table";
      table.setAttribute("aria-label", "历史研究记录");
      table.append($("#study-summary thead").cloneNode(true));
      wrap.append(table);
      content.append(node("h3", "研究记录"), wrap, reports);
      await renderReport(j, reports, table, "history-" + j.id + "-", valid);
    }
    if (!valid()) return;
    if (j.status === "done" && j.ideas.length === 3) {
      const b = node("button", "下载完整报告（Markdown）");
      b.type = "button";
      b.className = "action ghost";
      b.onclick = () => action(() => study.download(j));
      content.append(b);
    }
    box.lastElementChild.replaceWith(content);
    box.displayed = j.updated || j.created;
  }
  async function refreshHistory() {
    if (!historyPanel.open) return;
    const version = ++historyVersion;
    const runs = await db.transaction(["runs"], "readonly", (tx) =>
      db.request(tx.objectStore("runs").getAll()),
    );
    if (!historyPanel.open || version !== historyVersion) return;
    const legacy = window.AtlasLegacy?.entries() || [];
    historyList.querySelector(".empty-history")?.remove();
    for (const j of runs.sort((a, b) => a.created - b.created)) {
      let box = document.getElementById("history-run-" + j.id);
      if (!box) {
        box = node("details");
        box.id = "history-run-" + j.id;
        box.className = "history-entry";
        box.append(node("summary"), node("div"));
        historyList.prepend(box);
        box.ontoggle = () => {
          if (box.open) showHistoryRun(box, box.study).catch((e) => note(e.message));
        };
      }
      box.study = j;
      box.firstElementChild.textContent =
        (j.focus || "所选论文") +
        " · " +
        j.total +
        " 篇 · " +
        new Date(j.created).toLocaleString("zh-CN") +
        " · " +
        j.stage;
      if (box.open && box.displayed !== (j.updated || j.created)) {
        showHistoryRun(box, j, box.cardPage || 0).catch((e) => note(e.message));
      }
    }
    for (const rec of legacy) {
      if (document.getElementById("history-legacy-" + rec.id)) continue;
      const box = node("details"),
        content = node("div");
      box.id = "history-legacy-" + rec.id;
      box.className = "history-entry";
      box.append(node("summary", "读取旧版材料 · " + (rec.date || "原浏览器记录")), content);
      box.ontoggle = async () => {
        if (!box.open || box.loaded) return;
        content.textContent = "正在读取旧版材料…";
        try {
          const key = ["legacy", rec.id],
            cached = await db.read("steps", key);
          const saved = cached || (await AtlasLegacy.read(rec));
          if (!cached && saved.text) await db.put("steps", key, saved);
          content.replaceChildren(
            node("p", saved.label + " · " + saved.stage),
            node("pre", saved.text || "暂未生成材料"),
          );
          box.loaded = Boolean(saved.text);
        } catch (e) {
          content.textContent = e.message;
        }
      };
      historyList.append(box);
    }
    if (!historyList.childElementCount) {
      const empty = node("p", "还没有研究记录。");
      empty.className = "empty-history";
      historyList.append(empty);
    }
  }
  historyPanel.ontoggle = () => {
    if (historyPanel.open) refreshHistory().catch((e) => note(e.message));
    else {
      ++historyVersion;
      historyList.replaceChildren();
    }
  };
  function queue() {
    if (!showing) return;
    if (drawing) {
      pending = true;
      return;
    }
    drawing = true;
    Promise.resolve()
      .then(draw)
      .catch((e) => note(e.message))
      .finally(() => {
        drawing = false;
        if (pending) {
          pending = false;
          queue();
        }
      });
  }
  async function action(work) {
    try {
      note("");
      await work();
    } catch (e) {
      note(e.message);
    } finally {
      queue();
    }
  }
  $("#model-config").onsubmit = (e) => {
    e.preventDefault();
    if (connectionBusy) return;
    connectionBusy = true;
    action(async () => {
      const out = $("#connection-note");
      out.textContent = "正在连接…";
      try {
        await useConfig();
        await study.test();
        out.textContent = "模型连接正常";
      } catch (e) {
        out.textContent = e.message;
      } finally {
        connectionBusy = false;
      }
    });
  };
  $("#study-start").onclick = () =>
    action(async () => {
      await useConfig();
      await study.start($("#study-focus").value);
    });
  $("#study-resume").onclick = () =>
    action(async () => {
      await useConfig();
      await study.resume();
    });
  $("#study-stop").onclick = () => action(() => study.stop(last?.id));
  $("#study-archive").onclick = () =>
    action(async () => {
      await study.archive(last?.id);
      note("已退出，可在下方历史使用记录中查看本次材料。");
    });
  $("#study-download").onclick = () => action(() => study.download(last));
  $("#study-picks").ontoggle = () => preview().catch((e) => note(e.message));
  $("#supplement-form").onsubmit = (e) => {
    e.preventDefault();
    action(async () => {
      const i = Number($("#supplement-index").value) - 1;
      if (
        !last ||
        !Number.isInteger(i) ||
        i < 0 ||
        i >= last.total ||
        !$("#supplement-text").value.trim()
      )
        throw Error("请选择论文编号并填写来源和摘要");
      await useConfig();
      await study.retryMissing(last.id, i, $("#supplement-text").value, $("#supplement-url").value);
      await study.resume();
    });
  };
  $("#retry-sources").onclick = () =>
    action(async () => {
      await useConfig();
      await study.retryMissing(last.id, 0, "", "");
      await study.resume();
    });
  window.addEventListener("atlas-study-progress", queue);
  window.addEventListener("atlas-selection", () => {
    if (showing) {
      queue();
      preview().catch((e) => note(e.message));
    }
  });
  document.addEventListener("visibilitychange", () => {
    if (!document.hidden) queue();
  });
  mode();
})();
