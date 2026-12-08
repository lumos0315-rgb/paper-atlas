(() => {
  "use strict";
  const database = new Promise((resolve, reject) => {
    const open = indexedDB.open("paper-atlas-workspace", 1);
    open.onupgradeneeded = () => {
      for (const name of ["picked", "settings", "runs", "lists", "cards", "steps", "supplements"])
        open.result.createObjectStore(name);
    };
    open.onsuccess = () => resolve(open.result);
    open.onerror = () => reject(new Error("浏览器未开放本机存储，请允许网站存储后重试"));
  });
  const request = (r) =>
    new Promise((resolve, reject) => {
      r.onsuccess = () => resolve(r.result);
      r.onerror = () => reject(r.error);
    });
  async function transaction(stores, mode, fn) {
    const db = await database,
      tx = db.transaction(stores, mode);
    const end = new Promise((ok, fail) => {
      tx.oncomplete = ok;
      tx.onabort = () => fail(tx.error || new Error("本机保存失败"));
      tx.onerror = () => {};
    });
    try {
      const value = await fn(tx);
      await end;
      return value;
    } catch (e) {
      try {
        tx.abort();
      } catch {}
      await end.catch(() => {});
      throw e;
    }
  }
  const read = (store, key) =>
    transaction([store], "readonly", (tx) => request(tx.objectStore(store).get(key)));
  const put = (store, key, value) =>
    transaction([store], "readwrite", (tx) => request(tx.objectStore(store).put(value, key)));
  const channel =
    typeof BroadcastChannel === "function" ? new BroadcastChannel("paper-atlas-changes") : null;
  const picked = new Set(),
    controls = new Set();
  let loaded,
    version = 0;
  async function load() {
    const rows = await transaction(["picked"], "readonly", (tx) =>
      request(tx.objectStore("picked").getAll()),
    );
    picked.clear();
    for (const bucket of rows) for (const id of bucket) picked.add(id);
    version++;
    paint();
  }
  const ready = () =>
    loaded ||
    (loaded = load().catch((e) => {
      loaded = null;
      throw e;
    }));
  const bucketOf = (id) => {
    let h = 0;
    for (let i = 0; i < id.length; i++) h = (Math.imul(h, 31) + id.charCodeAt(i)) | 0;
    return h & 127;
  };
  async function updatePicked(tx, ids, on) {
    const buckets = new Map();
    for (const id of ids) {
      const k = bucketOf(id);
      if (!buckets.has(k)) buckets.set(k, []);
      buckets.get(k).push(id);
    }
    const store = tx.objectStore("picked");
    await Promise.all(
      [...buckets].map(async ([k, changes]) => {
        const set = new Set((await request(store.get(k))) || []);
        for (const id of changes)
          if (on) set.add(id);
          else set.delete(id);
        await request(set.size ? store.put([...set], k) : store.delete(k));
      }),
    );
  }
  async function refreshPicked() {
    channel?.postMessage("selection");
    await load();
  }
  async function select(ids, on) {
    await ready();
    await transaction(["picked"], "readwrite", (tx) => updatePicked(tx, ids, on));
    for (const id of ids) {
      if (on) picked.add(id);
      else picked.delete(id);
    }
    version++;
    paint();
    channel?.postMessage("selection");
  }
  async function get(name, params = {}, signal) {
    if (window.PaperAtlasStatic) return PaperAtlasStatic.get(name, params, signal);
    const url = new URL("api/" + name, document.baseURI);
    for (const [k, v] of Object.entries(params))
      if (v !== "" && v != null)
        url.searchParams.set(k, Array.isArray(v) ? JSON.stringify(v) : String(v));
    const res = await fetch(url, { signal });
    if (!res.ok) throw new Error("目录读取失败（HTTP " + res.status + "）");
    return res.json();
  }
  function renderRows(root = document) {
    for (const box of root.querySelectorAll("input[data-pick]")) box.checked = picked.has(box.value);
  }
  function paint() {
    renderRows();
    for (const element of document.querySelectorAll("[data-picked-count]"))
      element.textContent = picked.size.toLocaleString("zh-CN");
    for (const control of [...controls])
      if (control.element.isConnected) control.refresh();
      else controls.delete(control);
    window.dispatchEvent(new Event("atlas-selection"));
  }
  channel?.addEventListener("message", (e) => {
    if (e.data === "selection") load().catch(() => {});
    else if (e.data?.control) dispatchControl(e.data.control);
    else window.dispatchEvent(new Event("atlas-study-progress"));
  });
  function dispatchControl(id) {
    window.dispatchEvent(new CustomEvent("atlas-study-control", { detail: id }));
    window.dispatchEvent(new Event("atlas-study-progress"));
  }
  function notifyControl(id) {
    channel?.postMessage({ control: id });
    dispatchControl(id);
  }
  function notify() {
    channel?.postMessage("study");
    window.dispatchEvent(new Event("atlas-study-progress"));
  }
  function scopeControl(element, scopes, total) {
    element.classList.add("pick-bar");
    element.innerHTML = '<label><input type="checkbox"> <span></span></label><small></small>';
    const box = element.querySelector("input"),
      label = element.querySelector("span"),
      note = element.querySelector("small");
    label.textContent = "全选本范围 " + total.toLocaleString("zh-CN") + " 篇";
    let members,
      serial = 0;
    const list = () =>
      members ||
      (members = (async () => {
        const unique = new Set();
        for (const scope of scopes) for (const id of await get("ids", scope)) unique.add(id);
        if (unique.size !== total) throw new Error("目录版本已变，请刷新后重新核对篇数");
        return [...unique];
      })().catch((e) => {
        members = null;
        throw e;
      }));
    async function refresh() {
      const turn = ++serial;
      if (!picked.size) {
        box.indeterminate = false;
        box.checked = false;
        note.textContent = "";
        return;
      }
      try {
        let n = 0;
        if (window.PaperAtlasStatic && !members)
          n = await get("pickedCount", { scopes, version: performance.timeOrigin + "-" + version });
        else for (const id of await list()) if (picked.has(id)) n++;
        if (turn !== serial || !element.isConnected) return;
        box.indeterminate = n > 0 && n < total;
        box.checked = total > 0 && n === total;
        note.textContent = "本范围已选 " + n.toLocaleString("zh-CN") + " 篇";
      } catch (e) {
        note.textContent = e.message;
      }
    }
    box.disabled = !total;
    box.onchange = async () => {
      const on = box.checked;
      box.disabled = true;
      note.textContent = "正在处理全部分页…";
      try {
        await select(await list(), on);
      } catch (e) {
        note.textContent = e.message;
      } finally {
        box.disabled = !total;
      }
    };
    const item = { element, refresh };
    controls.add(item);
    ready()
      .then(refresh)
      .catch((e) => {
        note.textContent = e.message;
      });
  }
  document.addEventListener("change", async (e) => {
    const box = e.target.closest("input[data-pick]");
    if (!box) return;
    const on = box.checked;
    box.disabled = true;
    try {
      await select([box.value], on);
    } catch (error) {
      box.checked = !on;
      document.querySelector("#live-note").textContent = error.message;
    } finally {
      box.disabled = false;
    }
  });
  window.AtlasSelection = {
    ready,
    get,
    select,
    scopeControl,
    renderRows,
    read,
    put,
    request,
    transaction,
    notify,
    notifyControl,
    updatePicked,
    refreshPicked,
    ids: () => [...picked],
    has: (id) => picked.has(id),
    size: () => picked.size,
  };
  window.dispatchEvent(new Event("atlas-selection-ready"));
  ready().catch(() => {});
})();
