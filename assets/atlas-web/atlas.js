(() => {
  "use strict";
  const $ = (selector) => document.querySelector(selector);
  const fmt = new Intl.NumberFormat("zh-CN");
  const plus = (n) => Math.max(0, Number(n) || 0);
  const count = (n) => fmt.format(plus(n));
  const entities = { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" };
  const esc = (value) => String(value ?? "").replace(/[&<>"']/g, (ch) => entities[ch]);
  const icon = (name) => '<svg class="icon" aria-hidden="true"><use href="#i-' + name + '"/></svg>';
  const content = $("#content"),
    query = $("#query"),
    yearSelect = $("#year"),
    venueSelect = $("#venue");
  const state = { catalog: null, route: null, controller: null, cloud: null, lastMap: null };
  const publicAtlas = window.PaperAtlasStatic;
  const positions = new Map();
  function announce(message) {
    $("#live-note").textContent = message;
  }
  function parseRoute(url = window.location.href) {
    const p = new URL(url, document.baseURI).searchParams;
    const term = (p.get("q") || "").trim().slice(0, 300);
    return {
      venue: AtlasVenues.label((p.get("venue") || "").slice(0, 220)),
      sourceType: ["conference","journal","other"].includes(p.get("type")) ? p.get("type") : "",
      year: (p.get("year") || "").slice(0, 8),
      node: (p.get("node") || "root").slice(0, 160),
      page: Math.max(1, parseInt(p.get("page"), 10) || 1),
      view: p.get("view") === "search" || term ? "search" : "map",
      q: term,
      where: p.get("where") === "all" ? "all" : "current",
    };
  }
  function href(route) {
    const p = new URLSearchParams();
    if (route.sourceType) p.set("type",route.sourceType);
    if (route.venue) p.set("venue", route.venue);
    if (route.year) p.set("year", route.year);
    if (route.view === "search") {
      p.set("view", "search");
      if (route.page > 1) p.set("page",route.page);
      if (route.q) p.set("q", route.q);
      if (route.where === "all") p.set("where", "all");
    } else {
      if (route.node && route.node !== "root") p.set("node", route.node);
      if (route.page > 1) p.set("page", route.page);
    }
    const output = p.toString();
    return location.pathname + (output ? "?" + output : "");
  }
  function endpoint(name, params = {}) {
    const url = new URL("api/" + name, new URL(".", document.baseURI));
    for (const [key, value] of Object.entries(params))
      if (value !== "" && value !== null && value !== undefined) url.searchParams.set(key, value);
    return url;
  }
  async function getJSON(name, params = {}, signal) {
    if (publicAtlas) return publicAtlas.get(name, params, signal);
    const response = await fetch(endpoint(name, params), {
      signal,
      headers: { Accept: "application/json" },
    });
    if (!response.ok) {
      let why = "";
      try {
        const body = await response.json();
        why =
          typeof body.error === "string"
            ? body.error
            : typeof body.detail === "string"
              ? body.detail
              : "";
      } catch (_) {}
      throw new Error(why || "读取数据失败（HTTP " + response.status + "）");
    }
    return response.json();
  }
  function navigate(route, { replace = false, focus = false } = {}) {
    rememberView();
    const next = href(route);
    if (next !== location.pathname + location.search || location.hash)
      window.history[replace ? "replaceState" : "pushState"](null, "", next);
    renderRoute();
    if (focus) query.focus();
  }
  function rememberView() {
    if (!state.route || content.getAttribute("aria-busy") === "true") return;
    positions.set(href(state.route), {
      scroll: window.scrollY,
      filter: $("#detail-filter")?.value || "",
      sideScroll: $("#detail-list")?.scrollTop || 0,
      cloudEntry: state.cloud?.position(),
    });
  }
  function mapRoute(node, scope = state.route, page = 1) {
    return {
      venue: scope?.venue || "",
      sourceType: scope?.sourceType || "",
      year: scope?.year || "",
      view: "map",
      node: String(node || "root"),
      page,
    };
  }
  function paperPickerRoute(route) {
    const last = state.lastMap;
    return last && last.venue === route.venue && last.year === route.year && last.sourceType === route.sourceType
      ? last
      : mapRoute("root", route);
  }
  function contextTitle(scope) {
    const year = String(scope?.year ?? "") === "0" ? "年份待核" : scope?.year;
    const parts = [scope?.venue || ({conference:"会议",journal:"期刊",other:"其他来源"}[scope?.sourceType]), year].filter(Boolean);
    return parts.join(" ") || "全库";
  }
  function scopedHeading(scope, caption) {
    const name = contextTitle(scope);
    return name + (/[A-Za-z0-9)]$/.test(name) ? " " : "") + caption;
  }
  function filters(scope) {
    return { venue: scope.venue || "", year: scope.year || "", sourceType:scope.sourceType || "" };
  }
  function setControls(route) {
    const rows = state.catalog?.venues || [];
    $("#venue-kind").value=route.sourceType || (route.venue ? AtlasVenues.kind(route.venue) : "");
    const years = [
      ...new Set(
        rows
          .filter((r) => r.year !== null && r.year !== undefined && String(r.year) !== "")
          .map((r) => String(r.year))
      ),
    ].sort((a, b) => Number(b) - Number(a));
    if (route.year && !years.includes(route.year)) years.unshift(route.year);
    yearSelect.replaceChildren(
      new Option("全部年份", ""),
      ...years.map((y) => new Option(y === "0" ? "年份待核" : y, y))
    );
    yearSelect.value = route.year;
    setVenues(route.year, route.venue, true);
    const searchWhere = $("#search-where");
    searchWhere.value = route.where;
    searchWhere.options[0].textContent = route.venue
      ? (["预印本", "出处待核"].includes(route.venue) ? "所选来源" : "所选刊会")
      : route.sourceType ? "所选来源类型" : "所选年份";
    searchWhere.title = "选择检索范围，当前筛选为" + contextTitle(route);
    searchWhere.closest("label").hidden = !route.year && !route.venue && !route.sourceType;
    if (query !== document.activeElement || route.view === "search") query.value = route.q;
  }
  function setVenues(year, chosen = "", keepInvalid = false) {
    const rows = state.catalog?.venues || [];
    const venues = [
      ...new Set(
        rows
          .filter((r) => (!year || String(r.year) === year) && AtlasVenues.matches(r.venue,$("#venue-kind").value))
          .map((r) => String(r.venue || ""))
          .filter(Boolean)
      ),
    ].sort((a, b) => a.localeCompare(b, "en", { sensitivity: "base" }));
    if (keepInvalid && chosen && !venues.includes(chosen)) venues.push(chosen);
    venueSelect.replaceChildren(
      new Option("全部来源", ""),
      ...venues.map((v) => new Option(v === "arXiv" ? "预印本（arXiv）" : v, v))
    );
    venueSelect.value = venues.includes(chosen) ? chosen : "";
  }
  function scopeCount(scope) {
    if (!scope.venue && !scope.year && !scope.sourceType) return state.catalog?.total;
    return (state.catalog?.venues || [])
      .filter(
        (r) =>
          AtlasVenues.matches(r.venue,scope.sourceType) && (!scope.venue || r.venue === scope.venue) &&
          (!scope.year || String(r.year) === scope.year)
      )
      .reduce((n, r) => n + plus(r.count), 0);
  }
  function coverageText(raw) {
    if (typeof raw === "string") return raw;
    if (raw && typeof raw === "object") {
      for (const key of ["label", "note", "message", "description", "status"])
        if (typeof raw[key] === "string") return raw[key];
    }
    return "";
  }
  function scopeCoverage(route, raw) {
    const direct = coverageText(raw);
    if (route.node === "root" && !route.venue && !route.year && !route.sourceType && Number.isFinite(Number(state.catalog?.pdfs)))
      return (
        "全库有 " +
        count(state.catalog.pdfs) +
        " 篇可打开本地 PDF，其余论文可查看已收录的题名或摘要。"
      );
    if (direct) return direct;
    if (!route.venue || !route.year) return "";
    const edition = (state.catalog?.venues || []).find(
      (r) => r.venue === route.venue && String(r.year) === route.year
    );
    return coverageText(edition?.coverage);
  }
  function updateHeader(route, paperCount, fields) {
    const name = contextTitle(route),
      search = route.view === "search";
    $("#page-title").textContent = search
      ? "研究方向检索"
      : scopedHeading(route, "研究主题");
    const effective = search && route.where === "all" ? {} : route;
    const sourceLabel = search
      ? esc(scopedHeading(effective, "可检索"))
      : name === "全库"
        ? "收录"
        : "本库收录";
    const items = [
      sourceLabel + " <strong>" + count(paperCount ?? scopeCount(effective)) + "</strong> 篇论文",
    ];
    if (!search && route.node === "root" && fields !== undefined)
      items.push(count(fields) + " 个一级领域");
    if (!search && !route.venue && !route.year && !route.sourceType && route.node === "root" && state.catalog?.leaves)
      items.push(count(state.catalog.leaves) + " 个细主题");
    $("#scope-summary").innerHTML = items.join(" &nbsp;·&nbsp; ");
    $("#browse-nav").toggleAttribute("aria-current", !search);
    $("#search-nav").toggleAttribute("aria-current", search);
    if (!search) $("#browse-nav").setAttribute("aria-current", "page");
    else $("#search-nav").setAttribute("aria-current", "page");
    $("#browse-nav").href = href(paperPickerRoute(route));
    $("#search-nav").href = href({ ...route, view: "search", node: "root", page: 1 });
    document.title = (search ? "研究方向检索" : name + "研究主题") + " · Paper Atlas";
  }
  function derivedPath(value) {
    if (Array.isArray(value))
      return value
        .map((a) => (typeof a === "string" ? { label: a } : a))
        .filter((p) => p && p.label && p.id !== "root");
    if (typeof value === "string" && value.trim())
      return value
        .split(/\s*(?:›|→|\s\/\s)\s*/)
        .map((label) => ({ label }))
        .filter((p) => p.label);
    return [];
  }
  function trail(data, route) {
    const items = derivedPath(data.ancestors).filter((a) => a.id !== data.node?.id);
    if (data.node?.id && data.node.id !== "root") items.push(data.node);
    const rootLabel = scopedHeading(route, "总览");
    const nodes = [{ id: "root", label: rootLabel }, ...items];
    if (nodes.length === 1) return { html: "", items, branch: null };
    const parts = nodes.map((node, i) => {
      if (i === nodes.length - 1) return '<span aria-current="page">' + esc(node.label) + "</span>";
      return (
        '<a data-route href="' +
        esc(href(mapRoute(node.id, route))) +
        '">' +
        esc(node.label) +
        "</a>"
      );
    });
    return {
      html: '<nav class="crumbs" aria-label="分类路径">' + parts.join(icon("right")) + "</nav>",
      items,
      branch: items[0] || null,
    };
  }
  function shareText(n, total) {
    const v = total > 0 ? (plus(n) / total) * 100 : 0;
    return v > 0 && v < 0.1
      ? "<0.1%"
      : new Intl.NumberFormat("zh-CN", { maximumFractionDigits: 1 }).format(v) + "%";
  }
  function exportHref(scope, node, kind) {
    if (publicAtlas) return esc(publicAtlas.exportHref({ ...filters(scope), node, kind }));
    return esc(endpoint("export", { ...filters(scope), node: node || "root", kind }).toString());
  }
  function safeLink(value, local = false) {
    if (typeof value !== "string" || !value.trim()) return "";
    try {
      let cleaned = value;
      if (local && /^\/(?:paper|api)\//.test(value))
        cleaned = new URL(value.slice(1), new URL(".", document.baseURI)).href;
      if (!local && !/^https?:\/\//i.test(value)) return "";
      const u = new URL(cleaned, document.baseURI);
      if (u.username || u.password) return "";
      if (local) return u.origin === location.origin && /^https?:$/.test(u.protocol) ? u.href : "";
      return /^https?:$/.test(u.protocol) ? u.href : "";
    } catch (_) {
      return "";
    }
  }
  function empty(title, detail = "", action = "") {
    return (
      '<div class="empty"><strong>' +
      esc(title) +
      "</strong>" +
      (detail ? "<p>" + esc(detail) + "</p>" : "") +
      action +
      "</div>"
    );
  }
  function note(text) {
    if (!text) return "";
    const kinds = state.catalog?.text_kinds;
    const all = state.route?.node === "root" && !state.route.venue && !state.route.year && !state.route.sourceType;
    const weak = state.catalog?.signals?.["较弱"];
    const check = state.catalog?.classification_check;
    const assessment = check
      ? "<p>全库抽查 " + count(check.sample) + " 篇，本地 Qwen 从原文直接确认了 " +
        count(check.fields) + " 篇的一级领域、" + count(check.leaves) + " 篇的细主题。" +
        (publicAtlas ? "可通过逐篇列表中的来源链接核对论文。</p>" : "逐篇列表可查看归类依据。</p>")
      : "";
    const sources = all && kinds
      ? "<p>全库归类依据包括摘要 " + count(kinds.abstract) + " 篇、原文前页 " +
        count(kinds.front ?? kinds.front_text) + " 篇、仅有题名 " + count(kinds.title) + " 篇。" +
        (typeof weak === "number" ? "全库有 " + count(weak) + " 篇归类信号较弱" +
          (publicAtlas ? "。" : "，可在逐篇记录中核对依据。") : "") + "</p>"
      : "";
    const formats = state.catalog?.coverage_files || [];
    const checks = ["csv", "json"].filter((ext) => formats.includes(ext)).map((ext) => (
      '<a class="text-action" href="' + esc(publicAtlas?.coverageHref?.(ext) || "./coverage." + ext) +
      '" download>下载 ' + ext.toUpperCase() + "</a>"));
    return '<details class="module-notice"><summary>' + icon("info") + esc(text) +
      '<span class="coverage-open">统计口径 ' + icon("down") + '</span></summary>' +
      '<p>每篇唯一论文只计入一条主分类路径。列表中的占比以当前层的全部论文为分母。跨领域标签可在逐篇记录中查看。全文链接的访问条件由出版方决定。</p>' +
      sources + assessment + (checks.length ? "<p>逐年来源核对清单　" + checks.join("　") + "</p>" : "") + "</details>";
  }
  function showError(message, route) {
    const back =
      route.node !== "root"
        ? '<a class="text-action" data-route href="' +
          esc(href(mapRoute("root", route))) +
          '">返回范围总览</a>'
        : "";
    content.innerHTML =
      '<section class="panel">' +
      empty(
        "暂时无法显示数据",
        message,
        '<button type="button" class="action ghost" id="retry">重试</button>' + back
      ) +
      "</section>";
    $("#retry").onclick = () => {
      if (state.catalog) renderRoute();
      else boot();
    };
    content.setAttribute("aria-busy", "false");
  }
  function attachSourceView(data, route) {
    window.AtlasSources?.mount({
      content, node: data.node, route, catalog: state.catalog, getJSON, esc, icon, announce,
      signal: state.controller.signal, paperItem,
      mapHref: (venue) => href(mapRoute(data.node.id, { venue, year: route.year })),
      openMap: (venue) => navigate(mapRoute(data.node.id, { venue, year: route.year })),
    });
  }
  function renderMap(data, route, position) {
    const children = window.AtlasCloud.sorted(data.children || []),
      node = data.node || { id: route.node, label: "主题", count: 0 };
    const { html: breadcrumbs, items, branch } = trail(data, route),
      total = plus(node.count);
    let sourceDefinition = String(node.description || "");
    if (node.id === "root") sourceDefinition = "";
    const subTitle = node.id === "root" ? "领域词云" : node.label + " · 主题词云";
    const detailTitle = node.id === "root" ? "领域明细" : "子类明细";
    const prefix = esc(href(mapRoute("root", route)));
    content.innerHTML =
      breadcrumbs +
      (sourceDefinition ? '<p class="archive-definition">' + esc(sourceDefinition) + "</p>" : "") +
      '<div class="workspace"><section class="panel map-panel" aria-labelledby="cloud-title"><div class="panel-head"><div class="panel-head-left">' +
      icon("cloud") +
      '<div class="branch-heading"><div class="cloud-title-line"><h2 id="cloud-title">' +
      esc(subTitle) +
      '</h2><span class="selection-hint">' + esc($("#paper-pick-hint").content.textContent) + '</span></div>' +
      (node.id !== "root" ? '<p class="branch-metrics">本类 ' + count(total) + ' 篇，占' +
        esc(contextTitle(route)) + '的 ' + esc(shareText(total, data.total)) + '</p>' : "") +
      '</div></div><div class="panel-actions"><button class="action ghost" type="button" id="png">' +
      icon("image") +
      "导出 PNG</button></div></div>" +
      '<div id="board" class="board"><i aria-hidden="true" class="registration reg-tl"></i><i aria-hidden="true" class="registration reg-tr"></i><i aria-hidden="true" class="registration reg-bl"></i><i aria-hidden="true" class="registration reg-br"></i></div>' +
      '<div class="cloud-foot"><span class="legend-note">' +
      icon("focus") +
      '字号表示该分类的论文篇数</span><div id="cloud-page" class="cloud-page" hidden><button type="button" class="page-btn" data-page-by="-1" aria-label="上一页词云">' +
      icon("left") +
      '</button><span data-position></span><button type="button" class="page-btn" data-page-by="1" aria-label="下一页词云">' +
      icon("right") +
      "</button></div></div></section>" +
      '<aside class="panel side-panel" aria-labelledby="detail-title"><div class="side-intro"><div class="side-title"><h2 id="detail-title">' +
      detailTitle +
      '</h2><span class="side-amount" id="detail-count">' +
      count(children.length) +
      ' 类</span></div><label class="side-filter">' +
      icon("search") +
      '<input id="detail-filter" type="search" aria-label="筛选本层分类" placeholder="筛选本层分类"></label></div>' +
      '<ul id="detail-list" class="detail-list"></ul><div class="side-footer"><span>占本层论文的比例</span><span class="side-exports"><a class="text-action" download href="' +
      exportHref(route, node.id, "topics") +
      '">' +
      icon("download") +
      '分类 CSV</a><a class="text-action" download href="' +
      exportHref(route, node.id, "papers") +
      '">' +
      icon("papers") +
      "逐篇 CSV</a></span></div></aside></div>" +
      note(scopeCoverage(route, data.coverage));
    attachSourceView(data, route);
    if (!children.length) {
      $("#png").disabled = true;
      $("#board").innerHTML = '<div class="cloud-message">当前范围没有论文</div>';
      $("#detail-filter").disabled = true;
      $("#detail-list").innerHTML =
        "<li>" +
        empty(
          "没有可显示的分类",
          "可切换刊会或年份。",
          route.node !== "root"
            ? '<a class="text-action" data-route href="' + prefix + '">返回总览</a>'
            : ""
        ) +
        "</li>";
      return;
    }
    const detailList = $("#detail-list"),
      filter = $("#detail-filter");
    function row(entry) {
      const color = window.AtlasCloud.tone(entry, branch);
      const width = Math.max(1, Math.round((plus(entry.count) / Math.max(1, total)) * 100));
      const desc = entry.description ? ' title="' + esc(entry.description) + '"' : "";
      return (
        '<li><a class="topic-row" data-topic="' +
        esc(entry.id) +
        '" data-route href="' +
        esc(href(mapRoute(entry.id, route))) +
        '"' +
        desc +
        '><span class="list-label"><i class="swatch" style="background:' +
        color +
        '"></i><span class="list-name">' +
        esc(entry.label) +
        '</span><span class="list-value">' +
        count(entry.count) +
        '<small>篇</small></span></span><span class="share-line"><span aria-hidden="true" class="sharebar"><i style="width:' +
        Math.min(100, width) +
        "%;background:" +
        color +
        '"></i></span><span class="share-text">' +
        esc(shareText(entry.count, total)) +
        "</span></span></a></li>"
      );
    }
    function drawList() {
      const v = filter.value.trim().toLocaleLowerCase();
      const selected = v
        ? children.filter((w) =>
            (String(w.label) + " " + String(w.description || "")).toLocaleLowerCase().includes(v)
          )
        : children;
      detailList.innerHTML =
        selected.map(row).join("") ||
        "<li>" + empty("没有匹配的分类", "可以缩短关键词。") + "</li>";
      $("#detail-count").textContent =
        selected.length === children.length
          ? count(children.length) + " 类"
          : count(selected.length) + " / " + count(children.length) + " 类";
    }
    filter.value = position?.filter || "";
    filter.addEventListener("input", drawList);
    drawList();
    if (position) detailList.scrollTop = position.sideScroll;
    let highlighted = null;
    function highlight(id) {
      highlighted?.classList.remove("linked-focus");
      highlighted = null;
      if (id == null) return;
      highlighted = Array.from(detailList.querySelectorAll(".topic-row")).find(
        (el) => el.dataset.topic === String(id)
      );
      highlighted?.classList.add("linked-focus");
    }
    state.cloud = window.AtlasCloud.mount({
      board: $("#board"),
      pager: $("#cloud-page"),
      entries: children,
      branch,
      nodeId: node.id,
      href: (entry) => href(mapRoute(entry.id, route)),
      navigate: (entry) => navigate(mapRoute(entry.id, route)),
      highlight,
      announce,
      initialEntry: position?.cloudEntry,
    });
    $("#png").addEventListener("click", async (event) => {
      const button = event.currentTarget;
      button.disabled = true;
      try {
        const title =
          node.id === "root"
            ? scopedHeading(route, "研究主题")
            : node.label + "研究主题";
        const caption = items.length
          ? [contextTitle(route), ...items.map((i) => i.label)].join("  ›  ")
          : "一级领域  ·  按已收录论文篇数统计";
        const updated = String(state.catalog?.updated || "").slice(0, 10);
        const metrics =
          count(total) +
          " 篇论文  ·  " +
          count(children.length) +
          " 个分类" +
          (updated ? "  ·  数据更新 " + updated : "");
        await state.cloud.download({ title, caption, metrics });
        announce("已导出词云 PNG");
      } catch (_) {
        announce("PNG 导出失败");
        button.textContent = "重试导出";
      } finally {
        button.disabled = false;
      }
    });
  }
  function signalText(value) {
    if (typeof value !== "string") return "";
    const raw = value.toLowerCase();
    if (/weak|low|title.only|较弱|证据弱|仅题名|仅标题/.test(raw)) return "归类依据较弱";
    return "";
  }
  function pathMarkup(value, scope) {
    const items = derivedPath(value);
    if (!items.length) return "";
    const last = items[items.length - 1],
      text = esc(items.map((i) => i.label).join(" › "));
    return last.id
      ? '<a class="path-link" data-route href="' +
          esc(href(mapRoute(last.id, scope))) +
          '">' +
          text +
          "</a>"
      : "<span>" + text + "</span>";
  }
  function evidenceMarkup(value, source) {
    if (!value) return "";
    const txt =
      typeof value === "string" ? value : typeof value.text === "string" ? value.text : "";
    if (!txt) return "";
    const kinds = {
      title: "题名依据",
      abstract: "摘要依据",
      front: "原文前页",
      front_text: "原文前页",
      pdf_front: "原文前页",
    };
    const key = '<span class="evidence-key">' + (kinds[source] || "论文依据") + "</span>";
    if (txt.length < 320) return '<div class="paper-evidence">' + key + esc(txt) + "</div>";
    const at = txt.indexOf(" ", 260),
      cut = at >= 260 && at < 315 ? at : 280;
    return (
      '<div class="paper-evidence">' +
      key +
      esc(txt.slice(0, cut)) +
      "<details><summary>展开完整片段</summary><span>" +
      esc(txt.slice(cut)) +
      "</span></details></div>"
    );
  }
  function paperItem(p, scope) {
    const url = safeLink(p.url),
      pdf = safeLink(p.pdf, true),
      open = safeLink(p.open_url),
      doi = typeof p.doi === "string" && /^10\.\d{4,9}\/[^\s?#\\]+$/i.test(p.doi) ? p.doi : "",
      doiURL = doi ? "https://doi.org/" + doi.split("/").map(encodeURIComponent).join("/") : "";
    const meta = [[p.venue, p.year].filter(Boolean).join(" · "), signalText(p.signal)]
      .filter(Boolean)
      .map((a, i) => "<span" + (i ? ' class="signal-weak"' : "") + ">" + esc(a) + "</span>");
    const path = pathMarkup(p.path, scope);
    if (path) meta.push('<span class="meta-divider">' + path + "</span>");
    const kinds = { research: "研究论文", review: "综述", "journal-article": "期刊文章", "proceedings-article": "会议论文" };
    if (p.article_kind) meta.push('<span>' + esc(Object.hasOwn(kinds, p.article_kind) ? kinds[p.article_kind] : p.article_kind) + '</span>');
    const authors = Array.isArray(p.authors) ? p.authors.filter((a) => typeof a === "string" && a) : [];
    const names = authors.map(esc);
    const authorLine = names.length > 4
      ? '<details class="paper-tags"><summary>作者　' + names.slice(0, 3).join("、") + " 等 " + count(names.length) +
        " 位</summary><p>" + names.join("、") + "</p></details>"
      : names.length ? '<p class="paper-tags">作者　' + names.join("、") + "</p>" : "";
    const evidenceKinds = { abstract: "摘要", front: "原文前页", front_text: "原文前页", pdf_front: "原文前页", title: "题名" };
    const metadata = [p.evidence_source && "题录来源　" + p.evidence_source,
      Object.hasOwn(evidenceKinds, p.source) && "归类依据　" + evidenceKinds[p.source]].filter(Boolean);
    function link(href, label, symbol) {
      return '<a class="paper-link" target="_blank" rel="noopener noreferrer" href="' + esc(href) + '">' +
        icon(symbol) + esc(label) + "</a>";
    }
    const tags = Array.isArray(p.tags)
      ? [...new Set(p.tags.map((tag) => typeof tag === "string" ? tag : tag?.label).filter(Boolean))]
      : [];
    const why = typeof p.reason === "string" ? p.reason : "";
    return (
      '<li class="paper-item" data-id="' +
      esc(p.id) +
      '"><article><label class="pick-paper"><input type="checkbox" data-pick value="' + esc(p.id) + '" aria-label="勾选 ' + esc(p.title||p.id) + '" ' +
      (window.AtlasSelection?.has(p.id) ? "checked" : "") + '> 选入研究</label><h3>' +
      esc(p.title || p.id) +
      '</h3><div class="paper-meta">' +
      meta.join("") +
      "</div>" +
      authorLine +
      (metadata.length ? '<p class="paper-tags">' + metadata.map(esc).join("　·　") + "</p>" : "") +
      (tags.length ? '<p class="paper-tags">相关标签　' + tags.map(esc).join(" · ") + "</p>" : "") +
      (why ? '<p class="paper-reason"><strong>推荐理由</strong> ' + esc(why) + "</p>" : "") +
      evidenceMarkup(p.evidence, p.evidence_kind || (p.evidence === p.title ? "title" : p.source)) +
      '<div class="paper-links">' +
      (pdf
        ? '<a class="paper-link" target="_blank" rel="noopener" href="' +
          esc(pdf) +
          '">' +
          icon("papers") +
          "本地 PDF</a>"
        : publicAtlas ? "" : '<span class="section-note">本地暂无 PDF</span>') +
      (url && url !== open && !(doi && /^https:\/\/doi\.org\//i.test(url)) ? link(url, "来源页面", "link") : "") +
      (doiURL ? link(doiURL, "DOI " + doi, "link") : "") +
      (open ? link(open, "全文链接", "papers") : "") +
      (!url && !doiURL && !open ? link("https://search.crossref.org/?q=" + encodeURIComponent(p.title), "按题名查找出处", "link") : "") +
      "</div></article></li>"
    );
  }
  function renderLeaf(data, papersData, route) {
    const node = data.node,
      { html: breadcrumbs } = trail(data, route),
      rows = papersData.papers || [],
      total = plus(papersData.total);
    const page = plus(papersData.page) || route.page,
      size = plus(papersData.page_size) || Math.max(1, rows.length || 20),
      pages = Math.max(1, Math.ceil(total / size));
    function pager(direction) {
      const back = direction < 0,
        bound = back ? page <= 1 : page >= pages;
      const label = back ? "上一页论文" : "下一页论文",
        svg = icon(back ? "left" : "right");
      return bound
        ? '<button class="page-btn" aria-label="' + label + '" disabled>' + svg + "</button>"
        : '<a class="page-btn" data-route aria-label="' +
            label +
            '" href="' +
            esc(href(mapRoute(node.id, route, page + direction))) +
            '">' +
            svg +
            "</a>";
    }
    content.innerHTML =
      breadcrumbs +
      (node.description ? '<p class="archive-definition">' + esc(node.description) + "</p>" : "") +
      '<section class="panel papers-panel"><div class="section-head"><h2 class="section-title">' +
      icon("papers") +
      esc(node.label) +
      ' <span class="section-note">' +
      count(total) +
      ' 篇论文</span></h2><a class="action ghost" download href="' +
      exportHref(route, node.id, "papers") +
      '">' +
      icon("download") +
      '逐篇 CSV</a></div><p class="selection-hint list-pick-hint">勾选论文后，前往「方向检索 → 找创新点」开始分析。</p>' +
      (rows.length
        ? '<ol class="list-papers">' + rows.map((p) => paperItem(p, route)).join("") + "</ol>"
        : empty("当前页没有论文", "可以切换范围或返回上一页。")) +
      (pages > 1
        ? '<nav class="pagination" aria-label="论文列表分页">' +
          pager(-1) +
          "<span>第 " +
          count(page) +
          " / " +
          count(pages) +
          " 页</span>" +
          pager(1) +
          "</nav>"
        : "") +
      "</section>" +
      note(scopeCoverage(route, data.coverage));
    attachSourceView(data, route);
  }
  const examples = [
    "只有几张工业缺陷照片，怎样合成更多训练样本？",
    "如何用卫星图像预测台风强度？",
    "机器人如何学习双臂协作？",
  ];
  function searchFormIntro() {
    content.innerHTML =
      '<section class="panel search-intro"><h2 class="section-title">' +
      icon("search") +
      '按研究问题找论文</h2><p>' +
      (publicAtlas ? '输入中文方向、英文术语或论文题名。多词英文检索会核对关键词组合，给短语加双引号可精确匹配题名。' : '写下研究对象、任务或实际限制。结果会列出相关分类和支持推荐理由的论文原文。') +
      '</p><div class="suggested">' +
      examples
        .map(
          (e, i) =>
            '<button class="example" type="button" data-example="' + i + '">' + esc(e) + "</button>"
        )
        .join("") +
      "</div></section>";
    content.querySelectorAll("[data-example]").forEach((b) =>
      b.addEventListener("click", () => {
        query.value = examples[Number(b.dataset.example)];
        $("#search-form").requestSubmit();
      })
    );
  }
  function renderSearch(data, route, scope) {
    const topics = data.topics || [],
      papers = data.papers || [];
    const links = topics
      .map((t) => {
        const path = derivedPath(t.path),
          label = t.label || path.at(-1)?.label || "分类";
        const breadcrumb = path
          .filter((p, i) => i < path.length - 1 || p.label !== label)
          .map((p) => p.label)
          .join(" › ");
        return (
          '<li><a class="related-link" data-route href="' +
          esc(href(mapRoute(t.id, scope))) +
          '"><strong>' +
          esc(label) +
          "</strong>" +
          (breadcrumb ? "<small>" + esc(breadcrumb) + "</small>" : "") +
          (t.count !== undefined
            ? "<small>" +
              (t.matched !== undefined ? "本次匹配 " + count(t.matched) + " 篇 · " : "") +
              "该分类共 " +
              count(t.count) +
              " 篇</small>"
            : "") +
          "</a></li>"
        );
      })
      .join("");
    const expandScope =
      route.where !== "all" && (route.venue || route.year || route.sourceType)
        ? '<a class="action ghost" data-route href="' +
          esc(href({ ...route, where: "all", page: 1 })) +
          '">在全库检索</a>'
        : "";
    const externalQuery = publicAtlas && (data.externalQuery || route.q).trim();
    const externalSearch = externalQuery
      ? '<button type="button" class="action ghost" id="external-search" aria-controls="external-results">查库外论文</button>'
      : "";
    const emptyActions = [expandScope, externalSearch].filter(Boolean).join(" ");
    const explanation = typeof data.message === "string" ? data.message : "";
    content.innerHTML =
      '<div class="search-overview"><h2>' +
      esc(route.q) +
      "</h2><p>检索范围　" +
      esc(contextTitle(scope)) +
      (data.mode ? "　·　" + esc(data.mode) : "") +
      (explanation ? "　·　" + esc(explanation) : "") +
      "</p></div>" +
      '<div class="results-layout"><section class="panel topics-intro"><h2 class="section-title">' +
      icon("map") +
      '相关分类 <span class="section-note">' +
      count(topics.length) +
      " 类</span></h2>" +
      (links ? '<ul class="related-list">' + links + "</ul>" : empty("暂无相关分类")) +
      "</section>" +
      '<section class="panel results-panel"><div class="section-head"><h2 class="section-title">' +
      icon("papers") +
      '推荐论文 <span class="section-note">本次返回 ' +
      count(papers.length) +
      " 篇</span></h2></div>" +
      (papers.length
        ? '<ol class="list-papers">' + papers.map((p) => paperItem(p, scope)).join("") + "</ol>"
        : empty(
            "当前范围未找到能确认匹配的论文",
            publicAtlas ? "公开检索覆盖已收录的题名和主题分类。可调整范围、换用同义术语，或查询其他刊会。" :
              "可换用更具体的任务词，或调整搜索范围。",
            emptyActions
          )) +
      (externalSearch && !papers.length
        ? '<section class="external-results" id="external-results" aria-label="库外论文" hidden>' +
          '<h3>库外论文</h3><p role="status"></p><ol></ol></section>' : "") +
      "</section></div>";
    const lookup = content.querySelector("#external-search");
    if (lookup) attachExternalSearch(lookup, route, scope, externalQuery);
  }

  function attachExternalSearch(button, route, scope, term) {
    const signal = state.controller.signal;
    const panel = content.querySelector("#external-results");
    const status = panel.querySelector('[role="status"]'), list = panel.querySelector("ol");
    const scopeText = (scope.year ? scope.year + " 年" : "全部年份") + " · 全部刊会";
    button.addEventListener("click", async () => {
      panel.hidden = false;
      button.disabled = true;
      status.textContent = "正在查询公共书目并核对题名…";
      list.replaceChildren();
      panel.querySelector(".external-browse")?.remove();
      try {
        const result = await publicAtlas.get("externalSearch", {q: route.q, year: scope.year}, signal);
        if (signal.aborted) return;
        const source = result.sources.join("、");
        status.textContent = scopeText + (source ? " · " + source : "") + " · " +
          (result.papers.length ? "展示 " + result.papers.length + " 篇题名匹配的论文" :
            "本次返回的题名中未找到可靠匹配。");
        list.innerHTML = result.papers.map(p => {
          const url = "https://doi.org/" + p.doi.split("/").map(encodeURIComponent).join("/");
          const meta = [p.venue, p.year, "DOI " + p.doi].filter(Boolean).join(" · ");
          return '<li><a href="' + esc(url) + '" target="_blank" rel="noopener noreferrer">' +
            esc(p.title) + '</a><small>' + esc(meta) + '</small></li>';
        }).join("");
        if (result.papers.length) {
          button.hidden = true;
          return;
        }
      } catch (err) {
        if (signal.aborted) return;
        status.textContent = err.message || "暂时无法查询公共书目，可重试。";
      } finally {
        if (!signal.aborted) button.disabled = false;
      }
      const link = document.createElement("a");
      link.className = "external-browse";
      link.href = "https://search.crossref.org/?q=" + encodeURIComponent(term);
      link.target = "_blank";
      link.rel = "noopener noreferrer";
      link.textContent = "在 Crossref 网站继续查询 ↗";
      panel.append(link);
    });
  }

  function attachPickList(data,route,signal) {
    if (!window.AtlasSelection || !data.node) return;
    const params={...filters(route),node:data.node.id};
    const total=Number(data.node.count)||0;
    const existing=content.querySelector(".papers-panel");
    const bar=document.createElement("div");
    if(existing) existing.querySelector(".list-pick-hint").after(bar);
    else {
      const panel=document.createElement("section");panel.className="panel directory-papers";
      const detail=document.createElement("details");
      detail.innerHTML='<summary>浏览本分类论文</summary><div class="directory-rows"></div><nav class="pick-pages"></nav>';
      panel.append(bar,detail);content.append(panel);
      const body=detail.querySelector(".directory-rows"),nav=detail.querySelector("nav");
      let page=1,mark=0,filled=false;
      async function show() {
        const turn=++mark;body.textContent="正在读取论文…";
        try{const result=await getJSON("papers",{...params,page},signal);
          if(signal.aborted||turn!==mark)return;
          body.innerHTML='<ol class="list-papers">'+result.papers.map(p=>paperItem(p,route)).join("")+'</ol>';
          filled=true;nav.replaceChildren();
          const pages=Math.ceil(result.total/result.page_size);
          for(const [name,by] of [["上一页",-1],["下一页",1]]){const el=document.createElement("button");
            el.type="button";el.className="page-btn";el.textContent=name;el.disabled=page+by<1||page+by>pages;
            el.onclick=()=>{page+=by;show();};nav.append(el);}
          nav.append(document.createTextNode("第 "+page+" / "+Math.max(1,pages)+" 页"));
        }catch(e){if(!signal.aborted)body.textContent=e.message;}
      }
      detail.ontoggle=()=>{if(detail.open&&!filled)show();};
    }
    AtlasSelection.scopeControl(bar,[params],total);
  }
  async function renderRoute() {
    const route = parseRoute();
    state.route = route;
    window.dispatchEvent(new CustomEvent("atlas-route",{detail:route}));
    const position = positions.get(href(route));
    if (route.view === "map") state.lastMap = { ...route };
    state.controller?.abort();
    state.cloud?.destroy();
    state.cloud = null;
    const controller = new AbortController();
    state.controller = controller;
    setControls(route);
    updateHeader(route);
    content.setAttribute("aria-busy", "true");
    if (route.view === "search" && !route.q) {
      searchFormIntro();
      content.setAttribute("aria-busy", "false");
      window.scrollTo(0, position?.scroll || 0);
      return;
    }
    const loading = route.view === "search" ? "正在查找相关分类和论文…" : "正在读取主题数据…";
    content.innerHTML =
      '<div class="status-view" role="status"><span class="spinner"></span>' + loading + "</div>";
    try {
      if (route.view === "search") {
        const scope = route.where === "all" ? { venue: "", year: "" } : route;
        const data = await getJSON("search", { ...filters(scope), q: route.q, page:route.page }, controller.signal);
        if (controller.signal.aborted) return;
        renderSearch(data, route, scope);
        const parent=content.querySelector(".results-panel");
        if(parent && window.AtlasSelection && (data.total ?? data.papers.length) > 0) {
          const params={...filters(scope),q:route.q};
          const bar=document.createElement("div");parent.querySelector(".section-head").after(bar);
          AtlasSelection.scopeControl(bar,[params],data.total??data.papers.length);
          const total=data.total??data.papers.length, pages=Math.ceil(total/(data.page_size||12));
          if(pages>1){
            const nav=document.createElement("nav");nav.className="pick-pages";
            for(const [label,page] of [["上一页",route.page-1],["下一页",route.page+1]]) {
              if(page<1||page>pages)continue;const link=document.createElement("a");link.className="page-btn";
              link.href=href({...route,page});link.dataset.route="";link.textContent=label;nav.append(link);}
            nav.append(document.createTextNode("第 "+route.page+" / "+pages+" 页"));parent.append(nav);
          }
        }
        announce("已返回 " + count(data.papers?.length) + " 篇推荐论文");
      } else {
        const params = { ...filters(route), node: route.node };
        const data = await getJSON("topics", params, controller.signal);
        if (controller.signal.aborted) return;
        updateHeader(
          route,
          data.total ?? scopeCount(route),
          route.node === "root" ? (data.children || []).length : undefined
        );
        if ((data.children || []).length || data.node?.id === "root" || !data.node)
          renderMap(data, route, position);
        else {
          const result = await getJSON(
            "papers",
            { ...params, page: route.page },
            controller.signal
          );
          if (controller.signal.aborted) return;
          renderLeaf(data, result, route);
        }
        attachPickList(data,route,controller.signal);
        announce(
          contextTitle(route) +
            "，" +
            (data.node?.label || "全部领域") +
            "，" +
            count(data.node?.count) +
            " 篇"
        );
      }
      content.setAttribute("aria-busy", "false");
      window.scrollTo(0, position?.scroll || 0);
    } catch (err) {
      if (!controller.signal.aborted) showError(err.message, route);
    }
  }
  function handleRouteClick(event) {
    const a = event.target.closest("a[data-route],#browse-nav,#search-nav,#choose-papers,#brand");
    if (
      !a ||
      event.button !== 0 ||
      event.metaKey ||
      event.shiftKey ||
      event.ctrlKey ||
      event.altKey
    )
      return;
    event.preventDefault();
    const target = a.id === "choose-papers" ? paperPickerRoute(parseRoute()) : parseRoute(a.href);
    navigate(target, { focus: a.id === "search-nav" && !target.q });
  }
  $("#venue-kind").addEventListener("change",()=>setVenues(yearSelect.value,venueSelect.value));
  yearSelect.addEventListener("change", () => setVenues(yearSelect.value, venueSelect.value));
  $("#scope-form").addEventListener("submit", (event) => {
    event.preventDefault();
    const route = state.route || parseRoute();
    navigate({
      ...route,
      sourceType: $("#venue-kind").value,
      year: yearSelect.value,
      venue: venueSelect.value,
      node: "root",
      page: 1,
      where: "current",
    });
  });
  $("#search-form").addEventListener("submit", (event) => {
    event.preventDefault();
    const value = query.value.trim();
    if (!value) {
      query.setCustomValidity("请输入想调研的具体方向");
      query.reportValidity();
      return;
    }
    query.setCustomValidity("");
    const route = state.route || parseRoute();
    navigate({
      ...route,
      view: "search",
      q: value,
      where: $("#search-where").value,
      node: "root",
      page: 1,
    });
  });
  query.addEventListener("input", () => query.setCustomValidity(""));
  document.addEventListener("click", handleRouteClick);
  if (publicAtlas) document.addEventListener("click", async (event) => {
    const link = event.target.closest("a[download]");
    if (!link || !link.hash.startsWith("#csv?")) return;
    event.preventDefault();
    if (link.getAttribute("aria-busy") === "true") return;
    link.setAttribute("aria-busy", "true");
    const label = link.lastChild;
    const originalLabel = label.textContent;
    label.textContent = "准备 CSV…";
    try {
      await publicAtlas.download(new URLSearchParams(link.hash.slice(5)));
      announce("已导出 CSV");
    } catch (err) {
      announce("CSV 导出失败，" + err.message);
    } finally {
      link.removeAttribute("aria-busy");
      label.textContent = originalLabel;
    }
  });
  if ("scrollRestoration" in history) history.scrollRestoration = "manual";
  window.addEventListener("popstate", () => {
    if (state.catalog) {
      rememberView();
      renderRoute();
    }
  });
  async function boot() {
    $("#scope-apply").disabled = true;
    try {
      state.catalog = await getJSON("catalog", { quality: "1" });
      for (const volume of state.catalog.venues) volume.venue=AtlasVenues.label(volume.venue);
      const raw = state.catalog.updated;
      if (raw) {
        const timestamp = new Date(raw),
          text = Number.isNaN(timestamp.getTime())
            ? String(raw).slice(0, 10)
            : new Intl.DateTimeFormat("zh-CN", {
                year: "numeric",
                month: "2-digit",
                day: "2-digit",
                timeZone: "Asia/Shanghai",
              }).format(timestamp);
        $("#updated span").textContent = "数据更新 " + text;
        $("#updated").hidden = false;
      }
      $("#scope-apply").disabled = false;
      await renderRoute();
    } catch (err) {
      showError(err.message, parseRoute());
    }
  }
  boot();
})();
