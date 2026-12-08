(() => {
  "use strict";
  const inWorker = typeof document === "undefined";
  const requestedRoot = inWorker ? self.atlasDataRoot : document.querySelector('meta[name="atlas-data-root"]')?.content.trim();
  const base = new URL((requestedRoot || "./data").replace(/[/]+$/, "") + "/", inWorker ? self.location.href : document.baseURI);
  const cache = new Map(), queryCache = new Map(), scopes = new Map();
  let identities, positionsByID;
  const workers = new Map();
  function background(name, params, signal, root = base.href) {
    let channel = workers.get(root);
    if (!channel) {
      const worker = new Worker(new URL("./search-worker.js", document.baseURI));
      channel = {worker, pending: new Map(), next: 0};
      worker.onmessage = ({data}) => {
        const request = channel.pending.get(data.id);
        if (!request) return;
        channel.pending.delete(data.id);
        data.error ? request.reject(new Error(data.error)) : request.resolve(data.result);
      };
      worker.onerror = () => {
        for (const request of channel.pending.values()) request.reject(new Error("目录读取中断，可重试"));
        channel.pending.clear(); workers.delete(root); worker.terminate();
      };
      workers.set(root, channel);
    }
    return new Promise((resolve,reject) => {
      const id = ++channel.next;
      const abort = () => {channel.pending.delete(id);reject(new DOMException("已切换页面","AbortError"));};
      if (signal?.aborted) {abort();return;}
      signal?.addEventListener("abort",abort,{once:true});
      const finish = fn => value => {signal?.removeEventListener("abort",abort);fn(value);};
      channel.pending.set(id,{resolve:finish(resolve),reject:finish(reject)});
      channel.worker.postMessage({id,name,params,base:root});
    });
  }
  const compare = (a, b) => a.localeCompare(b, "zh-CN");
  const pageSize = 20;
  let catalog, nodes, byID, paths, profiles, frequencies, directory;

  function file(name, binary = false) {
    if (!cache.has(name)) {
      const result = fetch(new URL(name, base), { credentials: "omit" }).then((response) => {
        if (!response.ok) throw new Error("未能读取公开目录，请重试（HTTP " + response.status + "）");
        return binary ? response.arrayBuffer() : response.json();
      }).catch((err) => { cache.delete(name); throw err; });
      cache.set(name, result);
      if (cache.size > 160) {
        const oldest = [...cache.keys()].find(k => /^(papers|titles)-/.test(k));
        if (oldest && oldest !== name) cache.delete(oldest);
      }
    }
    return cache.get(name);
  }
  function check(signal) {
    if (signal?.aborted) throw new DOMException("已切换页面", "AbortError");
  }
  async function init() {
    if (catalog) return;
    const data = await file("catalog.json");
    if (catalog) return;
    catalog = data;
    for (const volume of catalog.venues) {
      volume.venue = AtlasVenues.label(volume.venue);
      volume.type = AtlasVenues.kind(volume.venue);
    }
    nodes = data.nodes;
    byID = new Map(nodes.map((node, i) => [node.id, i]));
    paths = nodes.map((node) => {
      const path = [];
      while (node.parent !== null) {
        path.unshift(byID.get(node.id));
        node = nodes[byID.get(node.parent)];
      }
      return path;
    });
  }
  async function loadDirectory() {
    if (directory) return directory;
    const bytes = await file("directory.bin", true);
    if (bytes.byteLength !== catalog.total * 4) throw new Error("公开目录数据不完整，请刷新");
    directory = new DataView(bytes);
    return directory;
  }
  const volumeOf = (doc) => directory.getUint16(doc * 4, true);
  const leafOf = (doc) => directory.getUint16(doc * 4 + 2, true);
  function scope(params) {
    const key = JSON.stringify([params.sourceType || "", params.venue || "", params.year || ""]);
    if (scopes.has(key)) return scopes.get(key);
    if (params.year && !/^\d+$/.test(String(params.year))) throw new Error("年份无效");
    if (params.venue && !catalog.venues.some((v) => v.venue === params.venue))
      throw new Error("选择的来源不在本库清单中");
    const volumes = new Set(), counts = new Uint32Array(nodes.length), coverage = new Set();
    for (const [i, v] of catalog.venues.entries()) {
      if (params.venue && v.venue !== params.venue || params.year && String(v.year) !== String(params.year)) continue;
      if (!AtlasVenues.matches(v.venue,params.sourceType)) continue;
      volumes.add(i);
      coverage.add(v.coverage);
      counts[byID.get("root")] += v.count;
      for (const [leaf, n] of v.leaves) for (const parent of paths[leaf]) counts[parent] += n;
    }
    const note = params.venue ? (coverage.size === 1 ? [...coverage][0] : "按本库所选来源统计") : "本库去重论文";
    if (scopes.size >= 48) scopes.delete(scopes.keys().next().value);
    const result = {counts,volumes,note};scopes.set(key,result);return result;
  }
  function position(id) {
    const i = byID.get(id || "root");
    if (i === undefined) throw new Error("分类不存在");
    return i;
  }
  const nodePath = (i) => paths[i].map((k) => ({ id: nodes[k].id, label: nodes[k].label }));
  function topics(s, i) {
    const node = nodes[i], count = s.counts[i];
    const children = [];
    for (const [k, child] of nodes.entries()) {
      if (child.parent === node.id && s.counts[k])
        children.push({ ...child, count: s.counts[k], share: s.counts[k] / count, leaf: child.level === 3 });
    }
    children.sort((a, b) => b.count - a.count || compare(a.label, b.label));
    return {
      node: { ...node, count }, total: s.counts[byID.get("root")], coverage: s.note, children,
      ancestors: i === byID.get("root") ? [] : [nodes[byID.get("root")], ...nodePath(i).slice(0, -1)],
    };
  }
  async function records(ids, signal) {
    const blocks = [...new Set(ids.map((id) => Math.floor(id / catalog.chunk)))];
    const loaded = new Map();
    for (let j = 0; j < blocks.length; j += 8) {
      check(signal);
      await Promise.all(blocks.slice(j, j + 8).map(async (block) => {
        loaded.set(block, await file("papers-" + block + ".json"));
      }));
    }
    check(signal);
    return ids.map((doc) => {
      const [id, title, url, signal, tags, authors = [], doi = "", open_url = "", article_kind = "",
        evidence_source = "", source = ""] = loaded.get(Math.floor(doc / catalog.chunk))[doc % catalog.chunk];
      const { venue, year } = catalog.venues[volumeOf(doc)];
      return { id, title, url, signal, year, venue, authors, doi, open_url, article_kind, evidence_source, source,
        path: nodePath(leafOf(doc)), tags: tags.map((k) => nodes[k].label) };
    });
  }
  const matchesByScope=new Map();
  function selectIDs(s,i,offset,limit) {
    const root=nodes[i].id==="root";
    if(root && s.volumes.size===catalog.venues.length) {
      const length=Math.max(0,Math.min(limit,catalog.total-offset));
      return Array.from({length},(_,j)=>offset+j);
    }
    const key=JSON.stringify([[...s.volumes],i]);
    let docs=matchesByScope.get(key);
    if(!docs){
      docs=[];
      for(let doc=0;doc<catalog.total;doc++)
        if(s.volumes.has(volumeOf(doc))&&(root||paths[leafOf(doc)].includes(i)))docs.push(doc);
      if(matchesByScope.size>=12)matchesByScope.delete(matchesByScope.keys().next().value);
      matchesByScope.set(key,docs);
    }
    return docs.slice(offset,offset+limit);
  }
  async function papers(s, i, page, signal) {
    const total = s.counts[i];
    page = Math.max(1, Math.min(Number(page) || 1, Math.max(1, Math.ceil(total / pageSize))));
    await loadDirectory();
    check(signal);
    const ids = selectIDs(s, i, (page - 1) * pageSize, pageSize);
    return { total, page, page_size: pageSize, papers: await records(ids, signal) };
  }

  const fold = (s) => s.normalize("NFKD").toLowerCase().replace(/\p{M}/gu, "");
  const stop = new Set(("the and for with from using based via into over that their this toward towards through our how can are what which learn paper papers research study 的是 如何 进行 研究 论文 方法 样的 哪些 我想 方向 可以 数据 训练").split(" "));
  function tokens(text) {
    const result = new Set();
    for (const word of fold(text).match(/[a-z0-9]+|[\u3400-\u9fff]+/g) || []) {
      if (/^[\u3400-\u9fff]/.test(word)) {
        for (let j = 0; j < Math.max(1, word.length - 1); j++) result.add(word.slice(j, j + 2));
      } else if (word.length >= 2) result.add(word);
    }
    return [...result].filter((w) => !stop.has(w));
  }
  function indexProfiles() {
    if (profiles) return;
    frequencies = new Map();
    profiles = nodes.map((node, i) => {
      if (node.level !== 3) return null;
      const words = new Map();
      function add(text, weight) {
        for (const t of tokens(text)) words.set(t, Math.max(words.get(t) || 0, weight));
      }
      for (const parent of paths[i]) add(nodes[parent].label, [0, 0.4, 0.7, 1.3][nodes[parent].level]);
      const aliases = (node.aliases || "").split("|").filter(Boolean).map(fold);
      for (const alias of aliases) add(alias, 0.9);
      for (const word of words.keys()) frequencies.set(word, 1 + (frequencies.get(word) || 0));
      return { words, aliases };
    });
  }
  // Colloquial question terms bridge Chinese topic labels and English paper titles.
  const bridges = [
    [/瑕疵|缺陷|质检/, "缺陷", "defect defects anomaly anomalous"],
    [/小样本|少样本|少量|几张|少数样本/, "少样本", "few shot"],
    [/生成|合成|造样本/, "生成", "generation synthesis synthetic generating", 2],
    [/台风|飓风|热带气旋/, "台风", "typhoon hurricane cyclone"],
    [/强度|风力/, "强度", "intensity", 2],
    [/降雨|降水|下雨/, "降水", "precipitation rainfall nowcasting"],
    [/预报|预测/, "预测", "forecasting prediction"],
    [/卫星|遥感/, "遥感", "satellite remote"],
    [/气象|天气/, "气象", "weather meteorological"],
    [/异常/, "异常", "anomaly anomalous"],
    [/双臂|双手协作|两只机械臂/, "双臂", "bimanual dual arm", 2],
    [/机器人|机械臂/, "机器人", "robot robotic manipulation"],
    [/灵巧手|多指/, "灵巧手", "dexterous dexterity"],
    [/抓取|抓握/, "抓取", "grasp grasping"],
    [/具身/, "具身智能", "embodied"],
    [/扩散/, "扩散", "diffusion ddpm ddim"],
    [/强化学习/, "强化学习", "reinforcement"],
    [/大语言模型|大模型|语言模型/, "语言模型", "llm llms language"],
    [/自动驾驶|无人车/, "自动驾驶", "autonomous driving"],
    [/点云/, "点云", "point cloud"],
    [/三维|3d/i, "三维", "3d"],
    [/分割/, "分割", "segmentation"],
    [/检索/, "检索", "retrieval"],
    [/重建/, "重建", "reconstruction"],
  ];
  function parseQuery(q) {
    const clean = fold(q.trim());
    const words = new Set(tokens(clean)), title = new Map([...words].map((w) => [w, 1]));
    const concepts = [];
    for (const [pattern, cn, en, weight = 1] of bridges) {
      if (!pattern.test(clean)) continue;
      for (const w of tokens(cn)) words.add(w);
      const terms = en.split(" ");
      concepts.push({ terms, weight });
      for (const w of terms) if (!title.has(w)) title.set(w, 0.6);
    }
    return { clean, words, title, concepts, chinese: /[\u3400-\u9fff]/.test(clean) };
  }
  function conceptCoverage(concepts, hasWord) {
    if (!concepts.length) return 1;
    let total = 0, matched = 0;
    for (const { terms, weight } of concepts) {
      total += weight;
      if (terms.some(hasWord)) matched += weight;
    }
    return matched / total;
  }
  function leafScores(query, s) {
    indexProfiles();
    const scores = new Float64Array(nodes.length);
    let best = 0;
    profiles.forEach((p, i) => {
      if (!p) return;
      let score = 0;
      for (const w of query.words) {
        const weight = p.words.get(w);
        if (weight) score += weight * Math.log(1 + catalog.leaves / (frequencies.get(w) || 1));
      }
      for (const parent of paths[i]) {
        if (query.clean.includes(fold(nodes[parent].label))) score += nodes[parent].level * 2;
      }
      if (p.aliases.some((a) => a.length >= 3 && (" " + query.clean + " ").includes(" " + a + " "))) score += 9;
      if (query.concepts.length >= 2) {
        const coverage = conceptCoverage(query.concepts, (w) => p.words.has(w));
        score = score * (0.2 + 0.8 * coverage) + 10 * coverage ** 2;
      }
      scores[i] = score;
      best = Math.max(best, score);
    });
    const related = [];
    for (let i = 0; i < scores.length; i++) {
      if (!s.counts[i] || scores[i] < Math.max(2.1, best * 0.48)) scores[i] = 0;
      else {
        scores[i] = scores[i] / best;
        related.push(i);
      }
    }
    related.sort((a, b) => scores[b] - scores[a] || s.counts[b] - s.counts[a] || compare(nodes[a].label, nodes[b].label));
    return { scores, related };
  }
  async function queryRanking(s, text, signal) {
    const query = parseQuery(text), { scores, related } = leafScores(query, s);
    const lexical = new Float32Array(catalog.total);
    const hits = new Uint16Array(catalog.total);
    const words = [...query.title.entries()].slice(0, 55);
    await loadDirectory();
    check(signal);
    const groups = new Map();
    for (const [word, weight] of words) {
      const b = (word.charCodeAt(0) * 31 + word.charCodeAt(word.length - 1) + word.length) % catalog.buckets;
      if (!groups.has(b)) groups.set(b, []);
      groups.get(b).push([word, weight]);
    }
    await Promise.all([...groups].map(async ([b, keys]) => {
      const index = await file("words-" + b + ".json");
      check(signal);
      for (const [w, weight] of keys) {
        const postings = Object.hasOwn(index, w) ? index[w] : [];
        const value = weight * Math.log(1 + catalog.total / (1 + postings.length));
        for (const doc of postings) {
          lexical[doc] += value;
          if (weight === 1) hits[doc]++;
        }
      }
    }));
    check(signal);
    const ranking = [];
    const topicWeight = query.chinese ? 18 : (words.length < 4 ? 7 : 2);
    const minWords = query.chinese || words.length < 3 ? 1 : Math.ceil(words.length * 0.30);
    for (let doc = 0; doc < catalog.total; doc++) {
      if (!s.volumes.has(volumeOf(doc))) continue;
      const leaf = leafOf(doc), topic = scores[leaf];
      if (!topic && (query.chinese ? lexical[doc] === 0 : hits[doc] < minWords)) continue;
      ranking.push({ doc, leaf, score: topic * topicWeight + lexical[doc] + hits[doc] * 1.8 });
    }
    ranking.sort((a, b) => b.score - a.score || a.doc - b.doc);
    const shortlist = ranking.slice(0, 36);
    const titles = await shortTitles(shortlist.map(r=>r.doc), signal);
    for (const [j, r] of shortlist.entries()) {
      const t = fold(titles[j]), titleTokens = new Set(tokens(t));
      const direct = [...titleTokens].filter((w) => query.title.has(w));
      if (query.concepts.length >= 2) {
        const coverage = conceptCoverage(query.concepts, (w) => titleTokens.has(w));
        r.score = r.score * (0.45 + 0.55 * coverage) + 12 * coverage;
      }
      if (t.includes(query.clean) && query.clean.length > 2) r.score += t === query.clean ? 800 : 80;
      r.reason = direct.length ? "题名匹配 " + direct.slice(0, 6).join("、") + "。"
                                 : "主分类为「" + nodes[r.leaf].label + "」，与输入的研究方向匹配。";
    }
    shortlist.sort((a, b) => b.score - a.score || a.doc - b.doc);
    const threshold = shortlist.length ? Math.min(32, shortlist[0].score * 0.55) : Infinity;
    const ordered = [...shortlist, ...ranking.slice(shortlist.length)].filter(r => r.score >= threshold);
    const top = ordered.slice(0,12), matched = new Map();
    for (const r of top) matched.set(r.leaf, (matched.get(r.leaf) || 0) + 1);
    const choices = [...new Set([...related.slice(0,3), ...matched.keys(), ...related])].slice(0,5);
    return {docs:ordered.map(r=>r.doc), reasons:new Map(shortlist.map(r=>[r.doc,r.reason])),
      topics:choices.map(i=>({id:nodes[i].id,label:nodes[i].label,path:nodePath(i),count:s.counts[i],matched:matched.get(i)||0}))};
  }
  async function shortTitles(docs, signal) {
    if (!catalog.selection_index) return (await records(docs, signal)).map(p=>p.title);
    return Promise.all(docs.map(async doc=>(await file("titles-"+Math.floor(doc/catalog.chunk)+".json"))[doc%catalog.chunk]));
  }
  function ranked(s, p, signal) {
    const key = JSON.stringify([p.q,p.venue||"",p.year||"",p.sourceType||""]);
    if (!queryCache.has(key)) {
      if (queryCache.size >= 6) queryCache.delete(queryCache.keys().next().value);
      queryCache.set(key,queryRanking(s,p.q,signal).catch(e=>{queryCache.delete(key);throw e;}));
    }
    return queryCache.get(key);
  }
  async function search(s, p, signal) {
    const result = await ranked(s,p,signal);
    const size=12, page=Math.max(1,Math.min(+p.page||1,Math.ceil(result.docs.length/size)||1));
    const docs=result.docs.slice((page-1)*size,page*size), rows=await records(docs,signal);
    rows.forEach((row,j)=>{row.reason=result.reasons.get(docs[j]) || "题名或研究主题与方向匹配。";});
    return {mode:"静态题录检索",message:"按题名和中英文分类词匹配",papers:rows,topics:result.topics,
      total:result.docs.length,page,page_size:size};
  }
  async function idList() {
    if (!identities) {
      if (catalog.selection_index) identities = await file("identity.json");
      else {
        const list=[];
        for (let start=0;start<catalog.total;start+=catalog.chunk) {
          const block=await file("papers-"+Math.floor(start/catalog.chunk)+".json");list.push(...block.map(r=>r[0]));
        }
        identities=list;
      }
      if (identities.length !== catalog.total) throw new Error("论文索引版本不符");
    }
    return identities;
  }
  async function members(s,p,i,signal) {
    const ids=await idList();await loadDirectory();check(signal);
    const docs=p.q ? (await ranked(s,p,signal)).docs : selectIDs(s,i,0,catalog.total);
    return docs.map(doc=>ids[doc]);
  }
  let pickedCache;
  async function pickedCount(p,signal) {
    if(!pickedCache||pickedCache.version!==p.version) {
      const selected=await new Promise((resolve,reject)=>{
        const open=indexedDB.open("paper-atlas-workspace",1);open.onerror=()=>reject(open.error);
        open.onsuccess=()=>{const db=open.result,tx=db.transaction("picked"),r=tx.objectStore("picked").getAll();
          r.onsuccess=()=>{const data=new Set();for(const bucket of r.result)for(const id of bucket)data.add(id);resolve(data);};
          r.onerror=()=>reject(r.error);tx.oncomplete=()=>db.close();};
      });
      pickedCache={version:p.version,selected};
    }
    const selected=pickedCache.selected, ids=await idList();await loadDirectory();
    if(!positionsByID)positionsByID=new Map(ids.map((id,i)=>[id,i]));
    const rules=[];
    for(const item of p.scopes){const s=scope(item),i=position(item.node);
      rules.push({s,i,docs:item.q?new Set((await ranked(s,item,signal)).docs):null});}
    let count=0;
    for(const id of selected){const doc=positionsByID.get(id);if(doc===undefined)continue;
      if(rules.some(({s,i,docs})=>docs?docs.has(doc):s.volumes.has(volumeOf(doc))&&
        (nodes[i].id==="root"||paths[leafOf(doc)].includes(i))))count++;}
    return count;
  }
  async function references(p,signal) {
    const ids=await idList();await loadDirectory();
    if (!positionsByID) positionsByID=new Map(ids.map((id,i)=>[id,i]));
    const docs=p.ids.map(id=>positionsByID.get(id)).filter(Number.isInteger);
    return records(docs,signal);
  }
  function csvLine(fields) {
    return fields.map((value) => {
      let text = String(value ?? "");
      if (/^\s*[=+@\t\r-]/.test(text)) text = "'" + text;
      return '"' + text.replaceAll('"', '""') + '"';
    }).join(",") + "\r\n";
  }
  async function download(params) {
    const p = Object.fromEntries(params), i = position(p.node), s = scope(p), parts = ["\uFEFF"];
    if (p.kind === "topics") {
      parts.push(csvLine(["分类路径", "篇数", "占当前分类比例", "当前范围总篇数"]));
      for (const n of topics(s, i).children)
        parts.push(csvLine([nodePath(position(n.id)).map((v) => v.label).join(" › "), n.count, n.share, s.counts[i]]));
    } else {
      await loadDirectory();
      const ids = selectIDs(s, i, 0, Infinity);
      parts.push(csvLine(["论文编号", "题名", "年份", "刊会或来源", "领域", "任务", "细主题", "归类信号", "交叉标签", "来源页面",
        "作者", "DOI", "全文链接", "文章类型", "题录来源", "证据来源"]));
      for (let j = 0; j < ids.length; j += 2048) {
        const batch = await records(ids.slice(j, j + 2048));
        parts.push(batch.map((r) => csvLine([r.id, r.title, r.year, r.venue, ...r.path.map((n) => n.label),
          r.signal, r.tags.join(" / "), r.url, r.authors.join("; "), r.doi, r.open_url, r.article_kind, r.evidence_source, r.source])).join(""));
      }
    }
    const url = URL.createObjectURL(new Blob(parts, { type: "text/csv;charset=utf-8" }));
    const a = document.createElement("a");
    a.href = url;
    a.download = [p.venue || "全库", p.year || "全部年份", nodes[i].label, p.kind === "topics" ? "分类" : "逐篇"].join("-") + ".csv";
    document.body.append(a);
    a.click();
    a.remove();
    setTimeout(() => URL.revokeObjectURL(url), 30000);
  }
  globalThis.PaperAtlasStatic = {
    dataRoot: base.href,
    async get(name, params = {}, signal) {
      params={...params,venue:AtlasVenues.label(params.venue)};
      if (!inWorker && typeof Worker !== "undefined" && ["search","ids","refs","pickedCount","papers"].includes(name))
        return background(name,params,signal,params.dataRoot || base.href);
      await init();
      check(signal);
      if (name === "catalog") return catalog;
      const s = scope(params), i = position(params.node);
      if (name === "topics") return topics(s, i);
      if (name === "papers") return papers(s, i, params.page, signal);
      if (name === "search") return search(s, params, signal);
      if (name === "pickedCount") return pickedCount(params,signal);
      if (name === "ids") return members(s,params,i,signal);
      if (name === "refs") return references(params,signal);
      throw new Error("未知目录请求");
    },
    exportHref: (params) => "#csv?" + new URLSearchParams(params).toString(),
    coverageHref: (ext) => new URL("coverage." + ext, requestedRoot ? base : document.baseURI).href,
    download,
  };
})();
