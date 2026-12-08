/* Both charts use the same counts of unique publications in a venue and topic. */
(() => {
  "use strict";
  const number = new Intl.NumberFormat("zh-CN");
  const collator = new Intl.Collator("zh-CN", { sensitivity: "base" });
  const svgNS = "http://www.w3.org/2000/svg";
  const chineseFont = 'Inter,"Atlas CJK","PingFang SC","Microsoft YaHei",sans-serif';
  const pageSize = 20;
  let preferredTab = "sources";

  function fromStatic(catalog, nodeID, year, sourceType) {
    const nodes = catalog.nodes, byID = new Map(nodes.map((n, i) => [n.id, i]));
    const children = nodes.filter((n) => n.parent === nodeID);
    const topics = (children.length ? children : [nodes[byID.get(nodeID)]]).map((n) => [n.id, n.label]);
    const branchOf = new Map();
    nodes.forEach((n, i) => {
      if (n.level !== 3) return;
      let parent = n;
      while (parent && parent.id !== nodeID && parent.parent !== nodeID) parent = nodes[byID.get(parent.parent)];
      if (parent) branchOf.set(i, parent.id);
    });
    const grouped = new Map();
    for (const volume of catalog.venues) {
      if (!AtlasVenues.matches(volume.venue,sourceType)) continue;
      if (year && String(volume.year) !== String(year)) continue;
      if (!grouped.has(volume.venue)) grouped.set(volume.venue, new Map());
      const counts = grouped.get(volume.venue);
      for (const [i, count] of volume.leaves) {
        const id = branchOf.get(i);
        if (id) counts.set(id, (counts.get(id) || 0) + count);
      }
    }
    const rows = [];
    for (const [venue, counts] of grouped) {
      for (const [id, n] of counts) rows.push([venue, id, n]);
    }
    return { topics, rows };
  }

  function ranked(totals, labels) {
    return [...totals].map(([id, count]) => ({ id, label: labels.get(id) || id, count }))
      .sort((a, b) => b.count - a.count || collator.compare(a.label, b.label));
  }
  function summarize(raw) {
    const labels = new Map(raw.topics), sources = new Map(), topics = new Map();
    const rows = [];
    let total = 0;
    for (const [venue, id, n] of raw.rows) {
      if (!Number.isSafeInteger(n) || n < 1 || !labels.has(id)) throw new Error("出处明细数据不完整");
      total += n;
      sources.set(venue, (sources.get(venue) || 0) + n);
      topics.set(id, (topics.get(id) || 0) + n);
      rows.push({ venue, id, count: n });
    }
    rows.sort((a, b) => collator.compare(a.venue, b.venue) || collator.compare(labels.get(a.id), labels.get(b.id)));
    return { sources: ranked(sources, new Map()), topics: ranked(topics, labels), rows, labels, total };
  }

  function saveBlob(blob, filename) {
    const u = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.download = filename.replace(/[\\/:*?"<>|]/g, "-").slice(0, 180);
    a.href = u;
    document.body.append(a);
    a.click();
    a.remove();
    setTimeout(() => URL.revokeObjectURL(u), 30000);
  }
  function csv(headers, rows, name) {
    function field(v) {
      let text = String(v ?? "");
      if (/^\s*[=+@\t\r-]/.test(text)) text = "'" + text;
      return '"' + text.replaceAll('"', '""') + '"';
    }
    const lines = [headers, ...rows].map((row) => row.map(field).join(","));
    saveBlob(new Blob(["\uFEFF", lines.join("\r\n"), "\r\n"], { type: "text/csv;charset=utf-8" }), name + ".csv");
  }
  function svgElement(name, attrs, text) {
    const el = document.createElementNS(svgNS, name);
    for (const [key, value] of Object.entries(attrs)) el.setAttribute(key, String(value));
    if (text !== undefined) el.textContent = text;
    return el;
  }
  function element(name, cls) {
    const el = document.createElement(name);
    if (cls) el.className = cls;
    return el;
  }
  const measure = document.createElement("canvas").getContext("2d");
  function shorten(label, width, size) {
    measure.font = "600 " + size + "px " + chineseFont;
    if (measure.measureText(label).width <= width) return label;
    let text = label;
    while (text && measure.measureText(text + "…").width > width) text = text.slice(0, -1);
    return text + "…";
  }

  // Long-tail bins retain their exact component cells for the paper list.
  function bins(ranking, limit, caption) {
    if (ranking.length <= limit) return ranking.map((r) => ({ ...r, ids: [r.id] }));
    const head = ranking.slice(0, limit - 1).map((r) => ({ ...r, ids: [r.id] }));
    const rest = ranking.slice(limit - 1);
    head.push({ id: null, label: caption + "（" + rest.length + "）", count: rest.reduce((s, r) => s + r.count, 0), ids: rest.map((r) => r.id) });
    return head;
  }
  function layout(data, width) {
    const compact = width < 560, limit = compact ? 5 : 7;
    const left = bins(data.sources, limit, "其余出处"), right = bins(data.topics, limit, "其余主题");
    const leftIndex = new Map(), rightIndex = new Map();
    left.forEach((n, i) => n.ids.forEach((id) => leftIndex.set(id, i)));
    right.forEach((n, i) => n.ids.forEach((id) => rightIndex.set(id, i)));
    const groups = left.map(() => right.map(() => ({ count: 0, cells: [] })));
    for (const row of data.rows) {
      const group = groups[leftIndex.get(row.venue)][rightIndex.get(row.id)];
      group.count += row.count;
      group.cells.push(row);
    }
    const gap = compact ? 8 : 10, minSlot = 36, top = 34;
    const height = Math.max(212, Math.max(left.length, right.length) * (minSlot + gap) + 104);
    const space = height - top - 12;
    const extent = (col, scale) => col.reduce((n, v) => n + Math.max(minSlot, v.count * scale), gap * (col.length - 1));
    let low = 0, high = space / data.total;
    for (let i = 0; i < 30; i++) {
      const mid = (low + high) / 2;
      if (Math.max(extent(left, mid), extent(right, mid)) > space) high = mid;
      else low = mid;
    }
    for (const col of [left, right]) {
      let y = top + (space - extent(col, low)) / 2;
      for (const node of col) {
        node.h = node.count * low;
        const slot = Math.max(minSlot, node.h);
        node.y = y + (slot - node.h) / 2;
        node.offset = node.y;
        y += slot + gap;
      }
    }
    const size = compact ? 13 : 15, labelSpace = Math.min(232, width * (compact ? 0.275 : 0.24));
    const x1 = labelSpace + 8, x2 = width - x1, mid = (x1 + x2) / 2;
    const links = [];
    left.forEach((l, i) => {
      right.forEach((r, j) => {
        const group = groups[i][j];
        if (!group.count) return;
        const a = l.offset, b = r.offset, w = group.count * low;
        const path = "M" + x1 + "," + a + " C" + mid + "," + a + " " + mid + "," + b + " " + x2 + "," + b +
          " L" + x2 + "," + (b + w) + " C" + mid + "," + (b + w) + " " + mid + "," + (a + w) + " " + x1 + "," + (a + w) + " Z";
        links.push({ ...group, source: l.label, topic: r.label, color: r.id ? window.AtlasCloud.tone(r) : "#80918b", path });
        l.offset += w;
        r.offset += w;
      });
    });
    return { left, right, links, x1, x2, height, width, size, labelSpace };
  }
  function paintSankey(box, data, showPapers) {
    const chart = layout(data, Math.max(230, box.clientWidth));
    const { width, height, size, x1, x2, labelSpace } = chart;
    const svg = svgElement("svg", { viewBox: [0, 0, width, height].join(" "), role: "group", "aria-label": "发表出处到研究方向的桑基图" });
    const label = (x, y, str, anchor, font, fill, weight) =>
      svgElement("text", { x, y, "text-anchor": anchor, "font-size": font, fill, "font-weight": weight }, str);
    svg.append(label(0, 16, "发表出处", "start", 14, "#536b65", 600), label(width, 16, "研究方向", "end", 14, "#536b65", 600));
    for (const flow of chart.links) {
      const caption = flow.source + " → " + flow.topic + "，" + number.format(flow.count) + " 篇论文";
      const path = svgElement("path", { d: flow.path, fill: flow.color, class: "sv-ribbon", tabindex: 0, role: "button", "aria-label": caption, "data-count": flow.count });
      path.append(svgElement("title", {}, caption + " · 查看论文"));
      path.addEventListener("click", () => showPapers(flow));
      path.addEventListener("keydown", (e) => {
        if (e.key === "Enter" || e.key === " ") { e.preventDefault(); showPapers(flow); }
      });
      svg.append(path);
    }
    for (const [side, col] of [["left", chart.left], ["right", chart.right]]) {
      const lhs = side === "left", anchor = lhs ? "end" : "start";
      const x = lhs ? x1 - 13 : x2 + 13;
      for (const n of col) {
        const group = svgElement("g", { class: "sv-sankey-node" });
        group.append(svgElement("title", {}, n.label + " · " + number.format(n.count) + " 篇"));
        const color = lhs ? "#397968" : n.id ? window.AtlasCloud.tone(n) : "#80918b";
        group.append(svgElement("rect", { x: lhs ? x1 - 6 : x2, y: n.y, width: 6, height: n.h, rx: 1, fill: color }));
        const center = n.y + n.h / 2;
        group.append(label(x, center - 2, shorten(n.label, labelSpace - 7, size), anchor, size, "#203d38", 600));
        group.append(label(x, center + 14, number.format(n.count) + " 篇", anchor, 12, "#506c62", 500));
        svg.append(group);
      }
    }
    box.replaceChildren(svg);
  }
  async function exportSankey(data, title, caption) {
    const chart = layout(data, 1232), height = chart.height + 169;
    const canvas = document.createElement("canvas");
    canvas.width = 2 * (chart.width + 100);
    canvas.height = 2 * height;
    const ctx = canvas.getContext("2d");
    ctx.scale(2, 2);
    ctx.fillStyle = "#fff"; ctx.fillRect(0, 0, chart.width + 100, height);
    ctx.translate(50, 0);
    ctx.fillStyle = "#173e37"; ctx.font = "600 28px " + chineseFont; ctx.fillText(title, 0, 48);
    ctx.fillStyle = "#52685f"; ctx.font = "17px " + chineseFont; ctx.fillText(caption, 0, 78);
    ctx.translate(0, 108);
    for (const flow of chart.links) {
      ctx.fillStyle = flow.color; ctx.globalAlpha = 0.42; ctx.fill(new Path2D(flow.path));
    }
    ctx.globalAlpha = 1;
    for (const [left, col] of [[true, chart.left], [false, chart.right]]) {
      ctx.fillStyle = "#52685f"; ctx.font = "600 15px " + chineseFont; ctx.textAlign = left ? "left" : "right";
      ctx.fillText(left ? "发表出处" : "研究方向", left ? 0 : chart.width, 16);
      ctx.textAlign = left ? "right" : "left";
      for (const n of col) {
        const x = left ? chart.x1 - 13 : chart.x2 + 13, center = n.y + n.h / 2;
        ctx.fillStyle = left ? "#397968" : n.id ? window.AtlasCloud.tone(n) : "#80918b";
        ctx.fillRect(left ? chart.x1 - 6 : chart.x2, n.y, 6, n.h);
        ctx.fillStyle = "#203d38"; ctx.font = "600 15px " + chineseFont;
        ctx.fillText(n.label, x, center - 2, chart.labelSpace - 7);
        ctx.fillStyle = "#506c62"; ctx.font = "13px " + chineseFont;
        ctx.fillText(number.format(n.count) + " 篇", x, center + 14);
      }
    }
    ctx.textAlign = "left"; ctx.font = "15px " + chineseFont; ctx.fillStyle = "#52685f";
    ctx.fillText("每篇论文按一个正式出处或来源、一条主分类路径计数。", 0, chart.height + 33);
    const blob = await new Promise((resolve) => canvas.toBlob(resolve, "image/png"));
    if (!blob) throw new Error("图像生成失败");
    saveBlob(blob, title + ".png");
  }

  async function paperPage(options, cells, page, signal) {
    // Grouped ribbons represent disjoint (venue, immediate topic) sets.
    // Request only the portions intersecting this page, in the same order on every retry.
    const start = (page - 1) * pageSize, end = start + pageSize, requests = [];
    let base = 0;
    for (const cell of cells) {
      const a = Math.max(0, start - base), b = Math.min(cell.count, end - base);
      for (let offset = a; offset < b;) {
        const p = Math.floor(offset / pageSize) + 1, skip = offset % pageSize;
        const take = Math.min(b - offset, pageSize - skip);
        requests.push({ cell, page: p, skip, take });
        offset += take;
      }
      base += cell.count;
      if (base >= end) break;
    }
    const papers = [];
    for (let j = 0; j < requests.length; j += 5) {
      const blocks = await Promise.all(requests.slice(j, j + 5).map(async ({ cell, page, skip, take }) => {
        const r = await options.getJSON("papers", { venue: cell.venue, year: options.route.year, node: cell.id, page }, signal);
        if (r.total !== cell.count || r.page_size !== pageSize || r.papers.length < skip + take)
          throw new Error("目录已更新，请刷新页面后重新打开连线。");
        return r.papers.slice(skip, skip + take);
      }));
      for (const block of blocks) papers.push(...block);
    }
    return papers;
  }
  function paperDialog(options, flow, date) {
    const { esc, icon, paperItem, route, signal } = options, pages = Math.ceil(flow.count / pageSize);
    const dialog = element("dialog", "sv-dialog");
    const abort = new AbortController();
    dialog.setAttribute("aria-labelledby", "sv-paper-title");
    dialog.innerHTML = '<header><div><p class="sv-eyebrow">' + esc(date) + ' · 来源与主题</p><h2 id="sv-paper-title">' +
      esc(flow.source) + " · " + esc(flow.topic) + '</h2></div><button type="button" class="page-btn" data-close aria-label="关闭论文清单">' +
      icon("close") + '</button></header><div class="sv-dialog-body" aria-live="polite"></div><footer><span>' +
      number.format(flow.count) + ' 篇论文</span><div class="sv-controls"><button type="button" class="page-btn" data-step="-1" aria-label="上一页关联论文">' +
      icon("left") + '</button><span data-page></span><button type="button" class="page-btn" data-step="1" aria-label="下一页关联论文">' + icon("right") + "</button></div></footer>";
    document.body.append(dialog);
    const body = dialog.querySelector(".sv-dialog-body");
    const selection=document.createElement("div");body.before(selection);
    window.AtlasSelection?.scopeControl(selection,flow.cells.map(cell=>({venue:cell.venue,year:route.year,node:cell.id})),flow.count);
    const before = dialog.querySelector('[data-step="-1"]'), after = dialog.querySelector('[data-step="1"]');
    let page = 1, loading = false;
    const close = () => { if (dialog.open) dialog.close(); };
    dialog.addEventListener("close", () => {
      abort.abort();
      signal.removeEventListener("abort", close);
      dialog.remove();
    }, { once: true });
    signal.addEventListener("abort", close, { once: true });
    dialog.querySelector("[data-close]").onclick = close;
    async function show() {
      if (loading || abort.signal.aborted) return;
      loading = true; before.disabled = after.disabled = true;
      body.innerHTML = '<p class="sv-status">正在读取对应论文…</p>';
      dialog.querySelector("[data-page]").textContent = page + " / " + number.format(pages);
      try {
        const rows = await paperPage(options, flow.cells, page, abort.signal);
        if (abort.signal.aborted) return;
        body.innerHTML = '<ol class="list-papers">' + rows.map((p) => paperItem(p, { year: route.year, venue: p.venue })).join("") + "</ol>";
        body.scrollTop = 0;
      } catch (err) {
        if (!abort.signal.aborted) {
          body.innerHTML = '<p class="sv-status">' + esc(err.message) + ' <button type="button" class="text-action">重试</button></p>';
          body.querySelector("button").onclick = show;
        }
      } finally {
        loading = false; before.disabled = page <= 1; after.disabled = page >= pages;
      }
    }
    before.onclick = () => { if (!loading && page > 1) { page--; show(); } };
    after.onclick = () => { if (!loading && page < pages) { page++; show(); } };
    dialog.showModal();
    show();
  }

  function tabs(aside, sourcePane) {
    const detailPane = element("div", "sv-detail-pane");
    detailPane.id = "sv-tab-detail";
    detailPane.setAttribute("role", "tabpanel");
    detailPane.setAttribute("aria-labelledby", "sv-detail");
    detailPane.append(...aside.childNodes);
    const strip = element("div", "sv-tabs");
    strip.setAttribute("role", "tablist");
    strip.setAttribute("aria-label", "主题与出处对照");
    strip.innerHTML = '<button id="sv-sources" role="tab" aria-controls="sv-tab-sources" type="button">出处词云</button>' +
      '<button id="sv-detail" role="tab" aria-controls="sv-tab-detail" type="button">分类明细</button>';
    sourcePane.id = "sv-tab-sources";
    sourcePane.setAttribute("role", "tabpanel");
    sourcePane.setAttribute("aria-labelledby", "sv-sources");
    aside.removeAttribute("aria-labelledby");
    aside.setAttribute("aria-label", "主题与出处对照");
    aside.append(strip, sourcePane, detailPane);
    const buttons = [...strip.querySelectorAll("button")];
    function select(name) {
      preferredTab = name;
      sourcePane.hidden = name !== "sources";
      detailPane.hidden = !sourcePane.hidden;
      for (const b of buttons) {
        const active = b.id === "sv-" + name;
        b.setAttribute("aria-selected", String(active)); b.tabIndex = active ? 0 : -1;
      }
    }
    for (const [i, button] of buttons.entries()) {
      const name = i === 0 ? "sources" : "detail";
      button.onclick = () => select(name);
      button.onkeydown = (e) => {
        if (!["ArrowLeft", "ArrowRight", "Home", "End"].includes(e.key)) return;
        const target = e.key === "Home" ? 0 : e.key === "End" ? 1 : 1 - i;
        e.preventDefault(); select(target === 0 ? "sources" : "detail"); buttons[target].focus();
      };
    }
    select(preferredTab);
  }
  function installFlow(options, data, holder, date, name) {
    const { esc, icon, signal } = options;
    holder.innerHTML = '<summary><span>' + icon("cloud") + '<strong>出处与主题的关系</strong><small>桑基图</small></span>' + icon("down") +
      '</summary><div class="sv-flow-body"><div class="sv-flow-head"><div><p class="sv-scope">' + esc(date + " · " + name + " · 全部出处") +
      '</p><p class="sv-meta">连线宽度表示篇数，点击可查看对应论文。</p></div><div class="sv-controls"><button class="action ghost" type="button" data-flow-png>' +
      icon("image") + '导出 PNG</button><button class="action ghost" type="button" data-flow-csv>' + icon("download") +
      '关系 CSV</button></div></div><div class="sv-sankey"></div><details class="sv-flow-table"><summary>逐项查看全部关系（' +
      number.format(data.rows.length) + '）</summary><div class="sv-flow-rows"></div></details></div>';
    const chart = holder.querySelector(".sv-sankey");
    const showPapers = (flow) => paperDialog(options, flow, date);
    let lastWidth = 0;
    function draw() {
      if (holder.open && chart.clientWidth && lastWidth !== chart.clientWidth) {
        lastWidth = chart.clientWidth;
        paintSankey(chart, data, showPapers);
      }
    }
    holder.addEventListener("toggle", draw);
    const observer = new ResizeObserver(draw);
    observer.observe(chart);
    signal.addEventListener("abort", () => observer.disconnect(), { once: true });
    holder.querySelector("[data-flow-csv]").onclick = () => {
      csv(["年份范围", "当前分类", "发表出处", "研究方向", "篇数"], data.rows.map((r) => [date, name, r.venue, data.labels.get(r.id), r.count]), date + "-" + name + "-出处与主题");
    };
    const exportButton = holder.querySelector("[data-flow-png]");
    exportButton.onclick = async () => {
      exportButton.disabled = true;
      try { await exportSankey(data, date + " · " + name + " · 出处与主题", "全部出处 · " + number.format(data.total) + " 篇论文"); }
      catch (err) { options.announce(err.message); }
      finally { exportButton.disabled = false; }
    };
    const table = holder.querySelector(".sv-flow-table"), rows = holder.querySelector(".sv-flow-rows");
    table.ontoggle = () => {
      if (!table.open || rows.childElementCount) return;
      rows.innerHTML = '<table><thead><tr><th>发表出处</th><th>研究方向</th><th>论文</th></tr></thead><tbody>' +
        data.rows.map((r, j) => '<tr><td>' + esc(r.venue) + "</td><td>" + esc(data.labels.get(r.id)) +
            '</td><td><button type="button" class="text-action" data-cell="' + j + '">' + number.format(r.count) + " 篇</button></td></tr>").join("") + "</tbody></table>";
    };
    rows.onclick = (event) => {
      const button = event.target.closest("[data-cell]");
      if (!button) return;
      const row = data.rows[Number(button.dataset.cell)];
      showPapers({ source: row.venue, topic: data.labels.get(row.id), count: row.count, cells: [row] });
    };
  }

  function showSourceCloud(options, data, pane, holder, date, name) {
    const { esc, icon, route, signal, announce, mapHref, openMap } = options;
    const current = data.sources.find((v) => v.id === route.venue);
    const caption = date + " · " + name + " · 全部出处";
    const metrics = number.format(data.total) + " 篇论文 · " + number.format(data.sources.length) + " 个出处";
    pane.innerHTML = '<div class="sv-cloud-head"><p class="sv-scope">' + esc(caption) + '</p><p class="sv-meta">' + esc(metrics) +
      (route.venue ? " · 当前 " + esc(route.venue) + " " + number.format(current?.count || 0) + " 篇" : "") +
      '</p></div><div class="sv-board"></div><div class="sv-cloud-actions"><span>点出处切换主题图</span><div class="cloud-page" hidden><button type="button" class="page-btn" data-page-by="-1" aria-label="上一页出处">' +
      icon("left") + '</button><span data-position></span><button type="button" class="page-btn" data-page-by="1" aria-label="下一页出处">' +
      icon("right") + '</button></div></div><details class="sv-all"><summary>全部出处（' + number.format(data.sources.length) +
      '）</summary><ul>' + data.sources.map((s) => '<li><a data-route href="' + esc(mapHref(s.id)) + '"' +
        (s.id === route.venue ? ' aria-current="true"' : "") + '><span>' + esc(s.label) + '</span><strong>' + number.format(s.count) +
        ' 篇</strong></a></li>').join("") + '</ul></details><div class="sv-exports"><button type="button" class="text-action" data-source-png>' +
      icon("image") + '出处 PNG</button><button type="button" class="text-action" data-source-csv>' + icon("download") + "出处 CSV</button></div>";
    const board = pane.querySelector(".sv-board");
    const cloud = window.AtlasCloud.mount({ board, pager: pane.querySelector(".cloud-page"), entries: data.sources,
      nodeId: "sources|" + date + "|" + options.node.id, href: (v) => mapHref(v.id), navigate: (v) => openMap(v.id),
      initialEntry: current?.id, announce });
    board.querySelector("svg").setAttribute("aria-label", "按篇数排列的发表出处词云");
    const decorate = () => {
      for (const el of board.querySelectorAll("a[data-topic]")) {
        el.classList.remove("cloud-link");
        el.classList.add("sv-word");
        if (el.dataset.topic === route.venue) el.setAttribute("aria-current", "true");
        el.setAttribute("aria-label", el.querySelector("title").textContent + "，筛选这个出处");
      }
    };
    const observer = new MutationObserver(decorate);
    observer.observe(board.querySelector("svg"), { childList: true });
    signal.addEventListener("abort", () => { observer.disconnect(); cloud.destroy(); }, { once: true });
    pane.querySelector("[data-source-csv]").onclick = () => {
      csv(["年份范围", "当前分类", "发表出处", "篇数", "占全部出处比例"], data.sources.map((s) => [date, name, s.label, s.count, s.count / data.total]), date + "-" + name + "-出处");
    };
    const exportButton = pane.querySelector("[data-source-png]");
    exportButton.onclick = async () => {
      exportButton.disabled = true;
      try { await cloud.download({ title: date + " · " + name + " · 发表出处", caption: "全部出处 · 按本库已收录论文篇数统计", metrics }); }
      catch (err) { announce("出处图像导出失败，" + err.message); }
      finally { exportButton.disabled = false; }
    };
    installFlow(options, data, holder, date, name);
    holder.hidden = false;
  }
  async function mount(options) {
    const { content, node, route, catalog, signal, getJSON } = options;
    if (!node || !window.AtlasCloud) return;
    let workspace = content.querySelector(".workspace"), aside = workspace?.querySelector(".side-panel");
    const pane = element("div", "sv-source-pane");
    if (aside) tabs(aside, pane);
    else {
      const papers = content.querySelector(".papers-panel");
      if (!papers) return;
      workspace = element("div", "workspace sv-leaf-workspace");
      papers.before(workspace); workspace.append(papers);
      aside = element("aside", "panel sv-leaf-sources");
      aside.innerHTML = '<h2>出处词云</h2>';
      workspace.append(aside); aside.append(pane);
    }
    const holder = element("details", "panel sv-flows");
    workspace.after(holder);
    holder.hidden = true;
    pane.innerHTML = '<p class="sv-status" role="status">正在读取各出处的篇数…</p>';
    const date = route.year ? (String(route.year) === "0" ? "年份待核" : route.year + " 年") : "全部年份";
    const name = node.id === "root" ? "全部主题" : node.label;
    async function load() {
      try {
        const raw = Array.isArray(catalog.nodes) && catalog.venues.every((v) => Array.isArray(v.leaves))
          ? fromStatic(catalog, node.id, route.year, route.sourceType)
          : await getJSON("source-relations", { year: route.year, node: node.id }, signal);
        if (signal.aborted) return;
        const data = summarize({...raw, rows:raw.rows.filter(r=>AtlasVenues.matches(r[0],route.sourceType)).map(([v,k,n])=>[AtlasVenues.label(v),k,n])});
        if (data.sources.length) showSourceCloud(options, data, pane, holder, date, name);
        else pane.innerHTML = '<p class="sv-status">当前年份和主题没有收录论文。</p>';
      } catch (err) {
        if (signal.aborted) return;
        pane.innerHTML = '<p class="sv-status">' + options.esc(err.message) + ' <button type="button" class="text-action">重新读取出处</button></p>';
        pane.querySelector("button").onclick = load;
      }
    }
    await load();
  }
  window.AtlasSources = { mount };
})();
