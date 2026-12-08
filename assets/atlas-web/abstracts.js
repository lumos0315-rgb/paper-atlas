(() => {
  "use strict";
  const plain = (value) => {
    const doc = new DOMParser().parseFromString(String(value || ""), "text/html");
    for (const el of doc.querySelectorAll("script,style")) el.remove();
    return (doc.body.textContent || "").replace(/\s+/g, " ").trim();
  };
  const firstURL = (value) => {
    try {
      const u = new URL(value);
      return u.protocol === "https:" && !u.username && !u.password ? u.href : "";
    } catch {
      return "";
    }
  };
  const norm = (s) =>
    (s || "")
      .normalize("NFKC")
      .toLowerCase()
      .replace(/[^\p{L}\p{N}]/gu, "");
  const doiOf = (p) =>
    String(p.doi || p.url?.match(/doi\.org\/(10\..+)/i)?.[1] || "")
      .replace(/^https?:\/\/(?:dx\.)?doi\.org\//i, "")
      .trim()
      .toLowerCase();
  const agree = (p, title, year) =>
    norm(p.title) === norm(title) && (!year || !p.year || Math.abs(Number(year) - Number(p.year)) <= 1);
  function abstract(text, source, landing, provider) {
    const value = plain(text);
    if (
      value.length < 20 ||
      /(?:contents? unavailable due to conflicting licenses|abstract (?:has been |is )?(?:elided|withheld)|^international audience[. ]*$|^metadata only[. ]*$)/i.test(
        value,
      ) ||
      /^(?:no abstract (?:available|provided)|abstract (?:is )?(?:unavailable|not available)|abstract withdrawn)\b/i.test(
        value,
      )
    )
      throw new Error("来源未提供摘要");
    return {
      text: value,
      source: firstURL(source),
      landing: firstURL(landing) || firstURL(source),
      provider,
    };
  }
  const limited = new Map();
  async function fetchText(url, signal, timeout = 9000) {
    const target = new URL(url),
      route =
        target.origin + (target.search ? target.pathname : "/" + target.pathname.split("/")[1] + "/item");
    if ((limited.get(route) || 0) > Date.now()) throw Error("来源 HTTP 429");
    const controller = new AbortController(),
      abort = () => controller.abort();
    signal?.addEventListener("abort", abort, { once: true });
    if (signal?.aborted) abort();
    const timer = setTimeout(abort, timeout);
    try {
      const res = await fetch(url, {
        credentials: "omit",
        referrerPolicy: "no-referrer",
        signal: controller.signal,
      });
      if (res.status === 429) {
        const after = res.headers.get("Retry-After");
        const wait = after && /^\d+$/.test(after) ? Number(after) * 1000 : Date.parse(after) - Date.now();
        limited.set(route, Date.now() + (wait > 0 ? wait : 30000));
      }
      if (!res.ok) throw new Error("来源 HTTP " + res.status);
      if (/application\/pdf/i.test(res.headers.get("content-type") || ""))
        throw new Error("该链接指向全文");
      return await res.text();
    } finally {
      clearTimeout(timer);
      signal?.removeEventListener("abort", abort);
    }
  }
  async function crossref(p, doi, signal, remember) {
    const url = doi
      ? "https://api.crossref.org/works/" + encodeURIComponent(doi)
      : "https://api.crossref.org/works?rows=3&select=DOI,title,abstract,published&query.bibliographic=" +
        encodeURIComponent(p.title);
    const data = JSON.parse(await fetchText(url, signal)).message;
    const row = doi
      ? data
      : data.items?.find((r) => agree(p, r.title?.[0], r.published?.["date-parts"]?.[0]?.[0]));
    if (!row?.DOI || (doi && row.DOI.toLowerCase() !== doi)) throw new Error("未核对到该题录");
    remember(row.DOI);
    return abstract(
      row.abstract,
      "https://api.crossref.org/works/" + encodeURIComponent(row.DOI),
      "https://doi.org/" + row.DOI,
      "Crossref 出版方登记摘要",
    );
  }
  async function europe(p, doi, signal) {
    const query = doi
      ? 'DOI:"' + doi.replace(/"/g, "") + '"'
      : 'TITLE:"' + p.title.replace(/"/g, " ") + '"';
    const url =
      "https://www.ebi.ac.uk/europepmc/webservices/rest/search?" +
      new URLSearchParams({ query, format: "json", resultType: "core", pageSize: "3" });
    const rows = JSON.parse(await fetchText(url, signal)).resultList?.result || [];
    const row = rows.find((r) =>
      doi ? (r.doi || "").toLowerCase() === doi : agree(p, r.title, r.pubYear),
    );
    if (!row?.abstractText) throw new Error("来源未提供摘要");
    return abstract(
      row.abstractText,
      url,
      "https://europepmc.org/article/" +
        encodeURIComponent(row.source) +
        "/" +
        encodeURIComponent(row.id),
      "Europe PMC 摘要",
    );
  }
  async function pubmed(p, doi, signal) {
    const base = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/";
    const search =
      base +
      "esearch.fcgi?" +
      new URLSearchParams({ db: "pubmed", term: doi + "[doi]", retmode: "json", retmax: "2" });
    const ids = JSON.parse(await fetchText(search, signal)).esearchresult?.idlist || [];
    if (!ids.length) throw Error("PubMed 未收录这个 DOI");
    const url =
      base + "efetch.fcgi?" + new URLSearchParams({ db: "pubmed", id: ids.join(","), retmode: "xml" });
    const doc = new DOMParser().parseFromString(await fetchText(url, signal), "application/xml");
    for (const row of doc.querySelectorAll("PubmedArticle")) {
      const pid = row.querySelector("MedlineCitation > PMID")?.textContent;
      if (
        !pid ||
        ![...row.querySelectorAll('ArticleId[IdType="doi"]')].some(
          (el) => doiOf({ doi: el.textContent }) === doi,
        )
      )
        continue;
      const parts = [...row.querySelectorAll("Article > Abstract > AbstractText")]
        .map((el) => el.textContent.trim())
        .filter(Boolean);
      if (parts.length)
        return abstract(
          parts.join(" "),
          url,
          "https://pubmed.ncbi.nlm.nih.gov/" + pid + "/",
          "PubMed 登记摘要",
        );
    }
    throw Error("PubMed 未返回匹配的摘要");
  }
  async function arxiv(p, id, signal) {
    const url = "https://export.arxiv.org/api/query?id_list=" + encodeURIComponent(id);
    const doc = new DOMParser().parseFromString(await fetchText(url, signal), "application/xml");
    const entry = doc.getElementsByTagNameNS("*", "entry")[0];
    if (
      !entry ||
      (!entry.getElementsByTagNameNS("*", "id")[0]?.textContent.endsWith("/" + id) &&
        !agree(p, entry.getElementsByTagNameNS("*", "title")[0]?.textContent))
    )
      throw new Error("题录身份不匹配");
    return abstract(
      entry.getElementsByTagNameNS("*", "summary")[0]?.textContent,
      url,
      "https://arxiv.org/abs/" + id,
      "arXiv 摘要",
    );
  }
  async function openreview(p, id, signal) {
    for (const host of ["api2.openreview.net", "api.openreview.net"]) {
      const url = "https://" + host + "/notes?id=" + encodeURIComponent(id);
      try {
        const response = JSON.parse(await fetchText(url, signal));
        const note = (response.notes || []).find((n) => n.id === id || n.forum === id);
        const txt = (k) => note?.content?.[k]?.value || note?.content?.[k];
        if (!note || !agree(p, txt("title"))) continue;
        return abstract(
          txt("abstract"),
          url,
          "https://openreview.net/forum?id=" + encodeURIComponent(id),
          "OpenReview 作者摘要",
        );
      } catch (e) {
        if (signal?.aborted) throw e;
      }
    }
    throw new Error("OpenReview 未返回匹配的公开摘要");
  }
  async function indexedArxiv(p, id, signal) {
    const bare = id.replace(/v\d+$/, ""),
      url = "https://huggingface.co/api/papers/" + encodeURIComponent(bare);
    const row = JSON.parse(await fetchText(url, signal));
    if (row.id !== bare || !agree(p, row.title)) throw new Error("预印本标识不匹配");
    return abstract(
      row.summary,
      url,
      "https://arxiv.org/abs/" + id,
      "Hugging Face Papers 收录的 arXiv 摘要",
    );
  }
  async function semantic(p, id, doi, signal) {
    const lookup = id ? "ARXIV:" + id.replace(/v\d+$/, "") : "DOI:" + doi;
    const url =
      "https://api.semanticscholar.org/graph/v1/paper/" +
      encodeURIComponent(lookup) +
      "?fields=title,year,abstract,externalIds,url";
    const row = JSON.parse(await fetchText(url, signal)),
      names = row.externalIds || {};
    if (
      !(
        (doi && names.DOI?.toLowerCase() === doi) ||
        (id && names.ArXiv?.toLowerCase() === id.toLowerCase().replace(/v\d+$/, ""))
      )
    )
      throw new Error("来源身份不匹配");
    return abstract(row.abstract, url, p.url || row.url, "Semantic Scholar 登记摘要");
  }
  async function openalex(p, doi, signal) {
    const target = doi
      ? "https://api.openalex.org/works/https://doi.org/" + encodeURI(doi)
      : "https://api.openalex.org/works?per_page=3&search=" + encodeURIComponent(p.title);
    const data = JSON.parse(await fetchText(target, signal));
    const row = doi
      ? data
      : (data.results || []).find((r) => agree(p, r.display_name, r.publication_year));
    if (!row?.abstract_inverted_index || (doi && doiOf({ url: row.doi }) !== doi))
      throw new Error("来源未提供匹配摘要");
    const words = [];
    for (const [word, offsets] of Object.entries(row.abstract_inverted_index))
      for (const i of offsets) words[i] = word;
    return abstract(words.join(" "), target, row.doi || row.id, "OpenAlex 摘要");
  }
  async function datacite(p, id, signal) {
    const url = id
      ? "https://api.datacite.org/dois/10.48550/arxiv." + encodeURIComponent(id.replace(/v\d+$/i, ""))
      : "https://api.datacite.org/dois?" +
        new URLSearchParams({
          query: 'titles.title:"' + p.title.replace(/["\\]/g, " ") + '"',
          "page[size]": "5",
        });
    const data = JSON.parse(await fetchText(url, signal)).data;
    for (const item of Array.isArray(data) ? data : [data]) {
      const a = item?.attributes;
      if (
        !a ||
        (a.types?.resourceTypeGeneral &&
          !["Text", "JournalArticle", "ConferencePaper", "Preprint", "ConferenceProceeding"].includes(
            a.types.resourceTypeGeneral,
          )) ||
        !a.titles?.some((v) => agree(p, v.title, a.publicationYear))
      )
        continue;
      const description = a.descriptions?.find((v) => v.descriptionType === "Abstract" && v.description);
      if (!description) continue;
      const doi = String(item.id);
      return abstract(
        description.description,
        "https://api.datacite.org/dois/" + doi,
        a.url || "https://doi.org/" + doi,
        /^10\.48550\/arxiv\./i.test(doi) ? "DataCite 收录的 arXiv 作者摘要" : "DataCite 登记摘要",
      );
    }
    throw Error("DataCite 未返回匹配摘要");
  }
  async function openaire(p, signal, remember, doi = "") {
    const url =
      "https://api.openaire.eu/graph/v2/researchProducts?" +
      new URLSearchParams({ ...(doi ? { pid: doi } : { mainTitle: p.title }), pageSize: "5" });
    const data = JSON.parse(await fetchText(url, signal));
    for (const row of data.results || []) {
      const registered = (row.pids || [])
        .filter((item) => item.scheme?.toLowerCase() === "doi")
        .map((item) => doiOf({ doi: item.value }));
      if (
        row.type !== "publication" ||
        (doi ? !registered.includes(doi) : !agree(p, row.mainTitle, row.publicationDate?.slice(0, 4)))
      )
        continue;
      registered.forEach(remember);
      const body = (row.descriptions || [])
        .filter((text) => typeof text === "string" && plain(text).length >= 60)
        .sort((a, b) => b.length - a.length)[0];
      if (body && row.id) {
        try {
          return abstract(
            body,
            "https://api.openaire.eu/graph/v2/researchProducts/" + encodeURIComponent(row.id),
            registered.length ? "https://doi.org/" + (doi || registered[0]) : p.url,
            "OpenAIRE 收录摘要",
          );
        } catch {
          /* A repository may supply a rights statement instead of an abstract. */
        }
      }
    }
    throw Error("OpenAIRE 未返回匹配摘要");
  }
  const conferences = {
    ECCV: ["eccv.ecva.net", "eccv"],
    NeurIPS: ["neurips.cc", "neurips"],
    NIPS: ["neurips.cc", "neurips"],
    ICLR: ["iclr.cc", "iclr"],
    ICML: ["icml.cc", "icml"],
    CVPR: ["cvpr.thecvf.com", "cvpr"],
    ICCV: ["iccv.thecvf.com", "iccv"],
  };
  const programmes = new Map();
  async function programmeFile(url, signal) {
    if (programmes.has(url)) return programmes.get(url);
    const data = JSON.parse(await fetchText(url, signal, 35000));
    const rows = Array.isArray(data) ? data : data.results;
    const value = Array.isArray(rows)
      ? rows.map((r) => ({
          id: String(r.id),
          title: r.name || r.title,
          body: r.abstract || "",
          paper: r.paper_url || r.openreview_url || "",
          type: r.eventtype || "Poster",
        }))
      : data;
    if (programmes.size >= 4) programmes.delete(programmes.keys().next().value);
    programmes.set(url, value);
    return value;
  }
  async function programme(p, signal) {
    const spec = conferences[p.venue],
      year = String(p.year || "");
    if (!spec || !/^\d{4}$/.test(year)) throw Error("无对应会议日程");
    const [host, slug] = spec,
      base = "https://" + host,
      prefix = base + "/static/virtual/data/" + slug + "-" + year + "-";
    const official = new URL(p.url);
    const event =
      official.hostname === host &&
      official.pathname.match(/^\/virtual\/(\d{4})\/(?:poster|oral|spotlight)\/(\d+)\/?$/);
    if (event && event[1] !== year) throw Error("会议年份不符");
    const list = await programmeFile(prefix + "orals-posters.json", signal);
    if (!Array.isArray(list)) throw Error("日程未提供论文索引");
    const matches = list.filter((r) => agree(p, r.title) && (!event || r.id === event[2]));
    const row =
      matches.find((r) => r.paper && firstURL(r.paper) === firstURL(p.url)) ||
      matches.find((r) => /poster/i.test(r.type)) ||
      matches[0];
    if (!row || !/^\d+$/.test(row.id)) throw Error("日程未收录匹配的论文");
    const text = row.body || (await programmeFile(prefix + "abstracts.json", signal))[row.id];
    const type = /^(poster|oral|spotlight)$/i.test(row.type) ? row.type.toLowerCase() : "poster";
    const landing = base + "/virtual/" + year + "/" + type + "/" + row.id;
    return abstract(text, landing, p.url || landing, p.venue + " 官方日程摘要");
  }
  async function elsevier(doi, signal) {
    const url =
      "https://api.elsevier.com/content/article/doi/" +
      encodeURI(doi) +
      "?view=META_ABS&httpAccept=application%2Fjson";
    const data = JSON.parse(await fetchText(url, signal))["full-text-retrieval-response"]?.coredata;
    if (doiOf({ doi: data?.["prism:doi"] }) !== doi) throw Error("出版方 DOI 不匹配");
    return abstract(data["dc:description"], url, "https://doi.org/" + doi, "Elsevier 登记摘要");
  }
  function paperPage(value) {
    try {
      const u = new URL(firstURL(value));
      if (
        u.hostname === "openaccess.thecvf.com" &&
        /^\/content[^?]+\/(?:papers\/.+\.pdf|html\/.+\.html)$/i.test(u.pathname)
      ) {
        u.pathname = u.pathname.replace("/papers/", "/html/").replace(/\.pdf$/i, ".html");
      } else if (
        !(
          (/^(?:www\.)?roboticsproceedings\.org$/.test(u.hostname) &&
            /^\/rss\d+\/p\d+\.html$/i.test(u.pathname)) ||
          ([
            "eccv.ecva.net",
            "neurips.cc",
            "iclr.cc",
            "icml.cc",
            "cvpr.thecvf.com",
            "iccv.thecvf.com",
          ].includes(u.hostname) &&
            /^\/virtual\/\d{4}\/(?:poster|oral|spotlight)\/\d+\/?$/.test(u.pathname)) ||
          (["proceedings.neurips.cc", "papers.nips.cc"].includes(u.hostname) &&
            /\/hash\/[\da-f]+-Abstract(?:-Conference)?\.html$/i.test(u.pathname)) ||
          (u.hostname === "proceedings.mlr.press" && /^\/v\d+\/[\w-]+\.html$/.test(u.pathname)) ||
          (["www.jmlr.org", "jmlr.org"].includes(u.hostname) &&
            /^\/papers\/(?:v\d+|volume\d+)\/[\w-]+\.html$/i.test(u.pathname)) ||
          (u.hostname === "aclanthology.org" && /^\/[\w.-]+\/?$/.test(u.pathname))
        )
      )
        return "";
      u.search = "";
      u.hash = "";
      return u.href;
    } catch {
      return "";
    }
  }
  async function publisherAbstract(p, url, signal) {
    const doc = new DOMParser().parseFromString(await fetchText(url, signal), "text/html");
    const title =
      doc.querySelector('meta[name="citation_title"]')?.content ||
      doc.querySelector("#papertitle,.paper-title")?.textContent ||
      doc.title.replace(/^(?:ECCV|ICCV|CVPR|ICLR|ICML|NeurIPS)\s+(?:Poster|Oral|Spotlight)\s+/i, "");
    if (!agree(p, plain(title))) throw Error("会议或出版社摘要页题名未匹配");
    const section =
      doc.querySelector("#abstractText") ||
      doc.querySelector(
        ".abstract-content, #abstract, #Abs1-content, blockquote.abstract, .acl-abstract",
      ) ||
      [...doc.querySelectorAll("h3,h4,b,strong")].find((el) =>
        /^abstract\s*:?$/i.test(el.textContent.trim()),
      )?.nextElementSibling;
    const rss =
      /roboticsproceedings\.org\//.test(url) &&
      [...doc.querySelectorAll(".content p")].find((el) => /^abstract\s*:/i.test(el.textContent.trim()));
    const body =
      doc.querySelector('meta[name="citation_abstract"]')?.content ||
      rss?.textContent ||
      section?.textContent ||
      "";
    return abstract(body.replace(/^\s*Abstract\s*:?\s*/i, ""), url, url, "论文来源摘要页");
  }
  async function read(p, signal) {
    const doi = doiOf(p),
      discovered = new Set(),
      failed = new Set();
    const remember = (value) => {
      const normalized = doiOf({ doi: value });
      if (normalized !== doi && /^10\.\d{4,9}\/\S+$/i.test(normalized)) discovered.add(normalized);
    };
    const locations = [p.url, p.open_url].filter(Boolean);
    const id =
      p.arxiv ||
      locations
        .map((u) =>
          u.match(/arxiv\.org\/(?:abs|pdf)\/([\w.-]+(?:\/[\d.]+)?)/i)?.[1]?.replace(/\.pdf$/i, ""),
        )
        .find(Boolean) ||
      doi.match(/^10\.48550\/arxiv\.(.+)$/i)?.[1];
    const page = paperPage(p.url) || paperPage(p.open_url);
    let forum;
    try {
      const u = new URL(p.url);
      if (u.hostname === "openreview.net") forum = u.searchParams.get("id");
    } catch {}
    async function attempt(provider, fn) {
      if (signal?.aborted) throw new DOMException("已暂停", "AbortError");
      try {
        return await fn();
      } catch (e) {
        if (signal?.aborted) throw e;
        if (e.name === "TypeError" || e.name === "AbortError" || /HTTP (?:429|5\d\d)/.test(e.message))
          failed.add(provider);
      }
    }
    const routes = [];
    const hasProgramme = Boolean(conferences[p.venue] && (page || forum));
    if (hasProgramme && !doi && !forum) routes.push(["会议日程", () => programme(p, signal)]);
    if (page) routes.push(["论文来源页", () => publisherAbstract(p, page, signal)]);
    if (doi && !id)
      routes.push(
        ["Crossref", () => crossref(p, doi, signal, remember)],
        ["OpenAlex", () => openalex(p, doi, signal)],
      );
    if (id)
      routes.push(
        ["DataCite", () => datacite(p, id, signal)],
        ["arXiv", () => arxiv(p, id, signal)],
        ["Hugging Face Papers", () => indexedArxiv(p, id, signal)],
      );
    routes.push(["DataCite 题名", () => datacite(p, "", signal)]);
    if (hasProgramme && (doi || forum)) routes.push(["会议日程", () => programme(p, signal)]);
    if (forum) routes.push(["OpenReview", () => openreview(p, forum, signal)]);
    if (!doi) routes.push(["Crossref", () => crossref(p, "", signal, remember)]);
    if (doi) routes.push(["OpenAIRE DOI", () => openaire(p, signal, remember, doi)]);
    routes.push(["OpenAIRE", () => openaire(p, signal, remember)]);
    for (const [name, fn] of routes) {
      const result = await attempt(name, fn);
      if (result) return result;
    }
    for (const known of discovered) {
      const result =
        (await attempt("Crossref DOI", () => crossref(p, known, signal, remember))) ||
        (await attempt("OpenAlex DOI", () => openalex(p, known, signal))) ||
        (await attempt("Semantic Scholar DOI", () => semantic(p, "", known, signal)));
      if (result) return result;
    }
    const other = [];
    if (doi.startsWith("10.1016/")) other.push(["Elsevier", () => elsevier(doi, signal)]);
    if (/^10\.1038\/[a-z0-9-]+$/.test(doi))
      other.push([
        "Nature 来源页",
        () => publisherAbstract(p, "https://www.nature.com/articles/" + doi.split("/")[1], signal),
      ]);
    other.push(["Europe PMC", () => europe(p, doi, signal)]);
    if (doi) other.push(["PubMed", () => pubmed(p, doi, signal)]);
    if (!doi) other.push(["OpenAlex", () => openalex(p, "", signal)]);
    if (id)
      other.push(["arXiv 来源页", () => publisherAbstract(p, "https://arxiv.org/abs/" + id, signal)]);
    if (id || doi) other.push(["Semantic Scholar", () => semantic(p, id, doi, signal)]);
    for (const [name, fn] of other) {
      const result = await attempt(name, fn);
      if (result) return result;
    }
    throw Error(
      failed.size
        ? "已返回的记录中没有可核对的摘要。部分来源连接受限或超时（" +
            [...failed].join("、") +
            "），可重新查来源或补充摘要。"
        : "公开来源未提供与这篇论文匹配的摘要。",
    );
  }
  window.AtlasAbstracts = { read, plain, url: firstURL };
})();
