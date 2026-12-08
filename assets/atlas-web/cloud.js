/* d3-cloud supplies collision-aware anchors. The second pass reserves space for
   the smaller, always-visible paper counts and the keyboard focus rectangles. */
(() => {
  "use strict";
  const NS = "http://www.w3.org/2000/svg";
  const family = '"Atlas CJK","PingFang SC","Microsoft YaHei",sans-serif';
  const digits = 'Inter,Arial,"Atlas CJK",sans-serif';
  const colors = [
    "#246659",
    "#85552f",
    "#396c95",
    "#624f8d",
    "#77631d",
    "#486d35",
    "#9a4d58",
    "#325b78",
    "#087075",
    "#815679",
  ];
  const selectedColors = {
    工业检测: "#925326",
    气象: "#256b8d",
    具身智能: "#62478c",
    自动驾驶: "#245d75",
    医学影像: "#944c64",
    图像生成: "#2e725b",
  };
  const number = new Intl.NumberFormat("zh-CN");
  const measure = document.createElement("canvas").getContext("2d");
  const numeric = (n) => Math.max(0, Number(n) || 0);
  function hash(text) {
    let h = 2166136261;
    for (const ch of String(text)) h = Math.imul(h ^ ch.codePointAt(0), 16777619);
    return h >>> 0;
  }
  function rng(seed) {
    let value = hash(seed) || 1;
    return () => {
      value = (Math.imul(1664525, value) + 1013904223) >>> 0;
      return value / 4294967296;
    };
  }
  function tone(entry, branch) {
    if (branch) {
      const base = selectedColors[branch.label] || colors[hash(branch.id) % colors.length];
      const shift = [-13, -5, 0, 8][hash(entry.id) % 4];
      return (
        "#" +
        [1, 3, 5]
          .map((i) =>
            Math.min(255, Math.max(0, parseInt(base.slice(i, i + 2), 16) + shift))
              .toString(16)
              .padStart(2, "0")
          )
          .join("")
      );
    }
    return selectedColors[entry.label] || colors[hash(entry.id) % colors.length];
  }
  function svgElement(name, attrs) {
    const el = document.createElementNS(NS, name);
    Object.entries(attrs).forEach(([key, val]) => el.setAttribute(key, String(val)));
    return el;
  }
  function sorted(entries) {
    return [...entries].sort(
      (a, b) => numeric(b.count) - numeric(a.count) || String(a.id).localeCompare(String(b.id))
    );
  }
  const layoutCache = new Map();
  function makeAnchors(items, width, height, seed) {
    const phase = rng(seed)() * 2 * Math.PI;
    return new Map(items.map((item, i) => {
      const radius = Math.sqrt(i / Math.max(1, items.length - 1));
      const angle = phase + i * 2.399963;
      return [item.id, [width * (0.5 + 0.42 * radius * Math.cos(angle)),
                        height * (0.5 + 0.41 * radius * Math.sin(angle))]];
    }));
  }
  function measureWord(entry, size, width) {
    const label = String(entry.label);
    measure.font = "600 " + size + "px " + family;
    let textWidth = measure.measureText(label).width;
    if (textWidth > width - 34) {
      size = Math.max(11, Math.floor((size * (width - 34)) / textWidth));
      measure.font = "600 " + size + "px " + family;
      textWidth = measure.measureText(label).width;
    }
    const countSize = Math.max(12, Math.min(16, Math.round(size * 0.41)));
    const countLabel = number.format(numeric(entry.count)) + " 篇";
    measure.font = "500 " + countSize + "px " + digits;
    const clusterWidth = Math.ceil(Math.max(textWidth, measure.measureText(countLabel).width)) + 10;
    const clusterHeight = Math.ceil(size * 1.14 + countSize * 1.2) + 7;
    return { ...entry, label, size, countSize, countLabel, w: clusterWidth, h: clusterHeight };
  }
  function collides(x, y, item, places) {
    return places.some(
      (p) =>
        Math.abs(p.x - x) < (p.w + item.w) / 2 + 3 && Math.abs(p.y - y) < (p.h + item.h) / 2 + 4
    );
  }
  function place(items, width, height, seed) {
    const anchors = makeAnchors(items, width, height, seed);
    const placed = [];
    for (const item of items) {
      const [ax, ay] = anchors.get(item.id);
      const left = item.w / 2 + 10,
        right = width - left,
        top = item.h / 2 + 10,
        bottom = height - top;
      if (left > right || top > bottom) return null;
      const baseX = Math.min(right, Math.max(left, ax)),
        baseY = Math.min(bottom, Math.max(top, ay));
      let pos = null;
      if (!collides(baseX, baseY, item, placed)) pos = [baseX, baseY];
      if (!pos) {
        // Visit the neighbouring edges first. Each successful box becomes an anchor for the next.
        const candidates = [];
        for (const other of placed) {
          const dx = (other.w + item.w) / 2 + 5, dy = (other.h + item.h) / 2 + 6;
          for (const [x, y] of [[other.x - dx, other.y], [other.x + dx, other.y],
                 [other.x, other.y - dy], [other.x, other.y + dy],
                 [baseX, other.y - dy], [baseX, other.y + dy], [other.x - dx, baseY], [other.x + dx, baseY]]) {
            const cx = Math.max(left, Math.min(right, x)), cy = Math.max(top, Math.min(bottom, y));
            candidates.push([cx, cy, (cx-baseX)**2 + (cy-baseY)**2]);
          }
        }
        candidates.sort((a,b) => a[2]-b[2]);
        pos = candidates.find(([x,y]) => !collides(x,y,item,placed));
      }
      if (!pos) return null;
      placed.push({ ...item, x: Math.round(pos[0]), y: Math.round(pos[1]) });
    }
    return placed;
  }
  function computePage(entries, start, capacity, width, height, maximum, minimum, seed) {
    let take = Math.min(entries.length - start, capacity);
    const limit = width > 700 ? (take > 25 ? 51 : 63) : width > 490 ? 47 : 36;
    const floor = width > 700 ? 21 : width > 490 ? 19 : 17;
    while (take > 0) {
      const batch = entries.slice(start, start + take);
      for (const factor of [1, 0.86, 0.74, 0.64]) {
        const words = batch.map((entry) => {
          const span = Math.sqrt(maximum) - Math.sqrt(minimum);
          const fraction =
            span > 0 ? (Math.sqrt(numeric(entry.count)) - Math.sqrt(minimum)) / span : 0.48;
          return measureWord(
            entry,
            Math.max(15, Math.round((floor + (limit - floor) * fraction) * factor)),
            width
          );
        });
        const result = place(words, width, height, seed);
        if (result) return result;
      }
      take = Math.floor(take * 0.75);
    }
    const item = measureWord(entries[start], 16, width);
    return [{ ...item, x: width / 2, y: height / 2 }];
  }
  function drawWord(svg, entry, color, href, navigate, highlight) {
    const g = svgElement("a", {
      href: href(entry),
      tabindex: "0",
      class: "cloud-link",
      transform: "translate(" + entry.x + " " + entry.y + ")",
      "aria-label":
        entry.label + "，" + entry.countLabel + "，查看" + (entry.leaf ? "论文" : "细分主题"),
      "data-topic": entry.id,
    });
    g.style.color = color;
    const title = svgElement("title", {});
    title.textContent = entry.label + " · " + entry.countLabel;
    const box = svgElement("rect", {
      x: -entry.w / 2,
      y: -entry.h / 2,
      width: entry.w,
      height: entry.h,
      rx: 6,
      fill: "#e4ede3",
    });
    const label = svgElement("text", {
      "text-anchor": "middle",
      x: 0,
      y: (entry.size - entry.countSize) * 0.37,
      fill: color,
      "font-size": entry.size,
      "font-family": family,
      "font-weight": 600,
    });
    label.textContent = entry.label;
    const count = svgElement("text", {
      "text-anchor": "middle",
      x: 0,
      y: (entry.size - entry.countSize) * 0.37 + entry.countSize + 5,
      fill: "#4b6058",
      "font-family": digits,
      "font-size": entry.countSize,
      "font-weight": 500,
    });
    count.textContent = entry.countLabel;
    g.append(title, box, label, count);
    svg.append(g);
    g.addEventListener("click", (event) => {
      if (
        event.button === 0 &&
        !event.metaKey &&
        !event.ctrlKey &&
        !event.shiftKey &&
        !event.altKey
      ) {
        event.preventDefault();
        navigate(entry);
      }
    });
    g.addEventListener("keydown", (event) => {
      if (event.key === " ") {
        event.preventDefault();
        navigate(entry);
      }
    });
    if (highlight) {
      for (const type of ["focus", "mouseenter"])
        g.addEventListener(type, () => highlight(entry.id));
      for (const type of ["blur", "mouseleave"]) g.addEventListener(type, () => highlight(null));
    }
  }
  function exportImage({ entries, caption, metrics, nodeId, title, branch }) {
    if (!entries.length) return;
    const W = 1440,
      H = 810,
      gutter = 54,
      boardY = 128,
      pixels = 2;
    const width = W - 2 * gutter,
      height = H - boardY - 68,
      pages = [];
    const maximum = numeric(entries[0].count),
      minimum = numeric(entries[entries.length - 1].count);
    for (let start = 0; start < entries.length; ) {
      const page = computePage(
        entries,
        start,
        50,
        width,
        height,
        maximum,
        minimum,
        nodeId + "|export|" + start
      );
      pages.push(page);
      start += page.length;
    }
    const output = document.createElement("canvas");
    output.width = W * pixels;
    output.height = H * pixels * pages.length;
    const ctx = output.getContext("2d");
    ctx.scale(pixels, pixels);
    for (let i = 0; i < pages.length; i++) {
      ctx.save();
      ctx.translate(0, H * i);
      ctx.fillStyle = "#fff";
      ctx.fillRect(0, 0, W, H);
      ctx.fillStyle = "#163f39";
      ctx.font = "600 38px " + family;
      ctx.fillText(title, gutter, 57, W - 2 * gutter);
      ctx.fillStyle = "#50665f";
      ctx.font = "400 20px " + family;
      ctx.fillText(caption, gutter, 97, W - 2 * gutter - 100);
      ctx.save();
      ctx.translate(gutter, boardY);
      ctx.fillStyle = "#f6f9f5";
      ctx.fillRect(0, 0, width, height);
      ctx.fillStyle = "#cbd8ce";
      for (let x = 8; x < width; x += 16) {
        for (let y = 8; y < height; y += 16) {
          ctx.fillRect(x, y, 1, 1);
        }
      }
      ctx.textAlign = "center";
      for (const w of pages[i]) {
        const baseline = w.y + (w.size - w.countSize) * 0.37;
        ctx.font = "600 " + w.size + "px " + family;
        ctx.fillStyle = tone(w, branch);
        ctx.fillText(w.label, w.x, baseline);
        ctx.font = "500 " + w.countSize + "px " + digits;
        ctx.fillStyle = "#4b6058";
        ctx.fillText(w.countLabel, w.x, baseline + w.countSize + 5);
      }
      ctx.restore();
      ctx.fillStyle = "#50665f";
      ctx.font = "400 17px " + family;
      ctx.fillText(metrics, gutter, H - 31, W - 2 * gutter - 155);
      ctx.textAlign = "right";
      ctx.fillText(
        pages.length > 1 ? "第 " + (i + 1) + " / " + pages.length + " 页" : "Paper Atlas",
        W - gutter,
        H - 31
      );
      ctx.restore();
    }
    return new Promise((resolve, reject) =>
      output.toBlob((blob) => {
        if (!blob) {
          reject(new Error("图像导出失败"));
          return;
        }
        const objectUrl = URL.createObjectURL(blob);
        const download = document.createElement("a");
        download.href = objectUrl;
        download.download =
          (title + " " + caption).slice(0, 105).replace(/[\\/:*?"<>|]/g, "-") + ".png";
        document.body.append(download);
        download.click();
        download.remove();
        setTimeout(() => URL.revokeObjectURL(objectUrl), 30000);
        resolve();
      }, "image/png")
    );
  }
  function mount({
    board,
    pager,
    entries,
    branch,
    nodeId,
    href,
    navigate,
    highlight,
    announce,
    initialEntry,
  }) {
    const all = sorted(entries);
    let pages = [], entryOffset = 0, addPage,
      index = 0,
      frame = 0,
      width = 0,
      height = 0,
      alive = true;
    const svg = svgElement("svg", {
      class: "cloud-svg",
      role: "group",
      "aria-label": "按论文篇数排列的可点击主题词云",
    });
    board.append(svg);
    function change(event) {
      const control = event.target.closest("[data-page-by]");
      if (control && !control.disabled) {
        const target = index + Number(control.dataset.pageBy);
        if (target === pages.length && entryOffset < all.length) addPage();
        index = Math.max(0, Math.min(pages.length - 1, target));
        paint();
        announce("词云第 " + (index + 1) + " 页");
        (
          pager.querySelector(
            control.dataset.pageBy === "1"
              ? '[data-page-by="1"]:not(:disabled)'
              : '[data-page-by="-1"]:not(:disabled)'
          ) || pager.querySelector("button:not(:disabled)")
        )?.focus();
      }
    }
    function paint() {
      svg.replaceChildren();
      if (!pages.length) return;
      for (const item of pages[index])
        drawWord(svg, item, tone(item, branch), href, navigate, highlight);
      pager.hidden = pages.length <= 1 && entryOffset >= all.length;
      if (!pager.hidden) {
        const previous = pager.querySelector('[data-page-by="-1"]'),
          next = pager.querySelector('[data-page-by="1"]');
        previous.disabled = index === 0;
        next.disabled = index === pages.length - 1 && entryOffset >= all.length;
        pager.querySelector("[data-position]").textContent = entryOffset === all.length ? (index + 1) + " / " + pages.length : "第 " + (index + 1) + " 页";
      }
    }
    function layout() {
      if (!alive || !all.length) return;
      const w = Math.max(200, board.clientWidth),
        h = Math.max(130, board.clientHeight);
      if (w === width && h === height && pages.length) return;
      const prior = pages[index]?.[0]?.id || initialEntry;
      width = w;
      height = h;
      const capacity = Math.max(6, Math.min(50, Math.floor((w * h) / (w < 480 ? 8200 : 7800))));
      const seed = nodeId + "|" + w + "|" + h;
      const maximum = numeric(all[0].count),
        minimum = numeric(all[all.length - 1].count);
      const key = JSON.stringify([seed, document.fonts?.status, all.map(e => [e.id, e.label, e.count])]);
      pages = layoutCache.get(key) || [];
      layoutCache.delete(key); layoutCache.set(key, pages);
      if (layoutCache.size > 48) layoutCache.delete(layoutCache.keys().next().value);
      entryOffset = pages.reduce((n, p) => n + p.length, 0);
      addPage = () => {
        if (entryOffset >= all.length) return;
        const page = computePage(all, entryOffset, capacity, w, h, maximum, minimum, seed + "|" + entryOffset);
        pages.push(page); entryOffset += page.length;
      };
      if (!pages.length) addPage();
      index = Math.max(0, pages.findIndex(page => page.some(word => word.id === prior)));
      svg.setAttribute("viewBox", "0 0 " + w + " " + h);
      paint();
    }
    function schedule() {
      cancelAnimationFrame(frame);
      frame = requestAnimationFrame(layout);
    }
    const observer = typeof ResizeObserver !== "undefined" ? new ResizeObserver(schedule) : null;
    function observe() {
      if (observer) observer.observe(board);
      else window.addEventListener("resize", schedule);
      schedule();
    }
    pager.addEventListener("click", change);
    const ready = document.fonts
      ? Promise.all([
          document.fonts.load('600 22px "Atlas CJK"', "论文主题地图"),
          document.fonts.load("500 14px Inter", "0123456789"),
        ]).catch(() => {})
      : Promise.resolve();
    ready.then(() => {
      if (alive) observe();
    });
    return {
      position() {
        return pages[index]?.[0]?.id || null;
      },
      destroy() {
        alive = false;
        observer?.disconnect();
        window.removeEventListener("resize", schedule);
        cancelAnimationFrame(frame);
        pager.removeEventListener("click", change);
      },
      async download(text) {
        await ready;
        return exportImage({ ...text, entries: all, nodeId, branch });
      },
    };
  }
  window.AtlasCloud = { mount, tone, sorted };
})();
