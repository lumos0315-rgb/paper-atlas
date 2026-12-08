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
    if (value.length < 20) throw new Error("来源未提供摘要");
    return {
      text: value,
      source: firstURL(source),
      landing: firstURL(landing) || firstURL(source),
      provider,
    };
  }
  async function fetchText(url, signal) {
    const controller = new AbortController(),
      abort = () => controller.abort();
    signal?.addEventListener("abort", abort, { once: true });
    if (signal?.aborted) abort();
    const timer = setTimeout(abort, 9000);
    try {
      const res = await fetch(url, {
        credentials: "omit",
        referrerPolicy: "no-referrer",
        signal: controller.signal,
      });
      if (!res.ok) throw new Error("来源 HTTP " + res.status);
      if (/application\/pdf/i.test(res.headers.get("content-type") || ""))
        throw new Error("该链接指向全文");
      return await res.text();
    } finally {
      clearTimeout(timer);
      signal?.removeEventListener("abort", abort);
    }
  }
  async function crossref(p, doi, signal) {
    const url = doi
      ? "https://api.crossref.org/works/" + encodeURIComponent(doi)
      : "https://api.crossref.org/works?rows=3&select=DOI,title,abstract,published&query.bibliographic=" +
        encodeURIComponent(p.title);
    const data = JSON.parse(await fetchText(url, signal)).message;
    const row = doi
      ? data
      : data.items?.find((r) => agree(p, r.title?.[0], r.published?.["date-parts"]?.[0]?.[0]));
    if (!row?.DOI || (doi && row.DOI.toLowerCase() !== doi)) throw new Error("未核对到该题录");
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
  async function publisherAbstract(p, url, signal) {
    const doc = new DOMParser().parseFromString(await fetchText(url, signal), "text/html");
    const title =
      doc.querySelector('meta[name="citation_title"]')?.content ||
      doc.querySelector("#papertitle")?.textContent;
    if (!title || !agree(p, title)) throw new Error("出版社摘要页题名未匹配");
    const body =
      doc.querySelector("#abstract,blockquote.abstract")?.textContent ||
      doc.querySelector('meta[name="citation_abstract"]')?.content;
    return abstract((body || "").replace(/^\\s*Abstract\\s*:?\\s*/i, ""), url, url, "论文来源摘要页");
  }
  async function read(p, signal) {
    const doi = doiOf(p);
    const locations = [p.url, p.open_url].filter(Boolean);
    const id =
      locations
        .map((u) =>
          u.match(/arxiv\.org\/(?:abs|pdf)\/([\w.-]+(?:\/[\d.]+)?)/i)?.[1]?.replace(/\.pdf$/i, ""),
        )
        .find(Boolean) || doi.match(/^10\.48550\/arxiv\.(.+)$/i)?.[1];
    const attempts = [
      () => crossref(p, doi, signal),
      () => europe(p, doi, signal),
      () => openalex(p, doi, signal),
    ];
    let page;
    try {
      page = new URL(p.url);
    } catch {}
    if (id)
      attempts.unshift(
        () => arxiv(p, id, signal),
        () => indexedArxiv(p, id, signal),
      );
    const forum = page?.hostname === "openreview.net" ? page.searchParams.get("id") : null;
    if (forum) attempts.unshift(() => openreview(p, forum, signal));
    for (const value of locations) {
      try {
        const u = new URL(value);
        if (
          u.protocol === "https:" &&
          u.hostname === "openaccess.thecvf.com" &&
          /^\/content[^?]+\/(?:papers\/.+\.pdf|html\/.+\.html)$/i.test(u.pathname)
        ) {
          u.pathname = u.pathname.replace("/papers/", "/html/").replace(/\.pdf$/i, ".html");
          u.search = "";
          u.hash = "";
          attempts.unshift(() => publisherAbstract(p, u.href, signal));
          break;
        }
      } catch {}
    }
    if (id) attempts.push(() => publisherAbstract(p, "https://arxiv.org/abs/" + id, signal));
    if (id || doi) attempts.push(() => semantic(p, id, doi, signal));
    for (const attempt of attempts) {
      if (signal?.aborted) throw new DOMException("已暂停", "AbortError");
      try {
        return await attempt();
      } catch (error) {
        if (signal?.aborted) throw error;
      }
    }
    throw new Error("公开来源未返回可核对的摘要，或本次来源连接失败");
  }
  window.AtlasAbstracts = { read, plain, url: firstURL };
})();
