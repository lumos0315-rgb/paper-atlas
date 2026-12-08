"""Scoped Paper Atlas discovery and transient reading of public scholarly sources."""

from __future__ import annotations

from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import date
from functools import lru_cache
import re
import sqlite3
from urllib.parse import quote, urlencode, urljoin, urlsplit

from bs4 import BeautifulSoup
import io
from pypdf import PdfReader
from pypdf.errors import PyPdfError
import requests

from . import scholarly_sources as sources


AGENT = (
    "PaperAtlasResearch/1.0 (+https://huggingface.co/spaces/lynchjames0315/paper-atlas)"
)
STOP = set(
    "the of in on for with to and from by using via at or a an based how can data".split()
)
METADATA_HOSTS = {"api.crossref.org", "api.openalex.org"}
PUBLISHERS = {
    "www.nature.com",
    "nature.com",
    "www.science.org",
    "science.org",
    "academic.oup.com",
    "journals.sagepub.com",
    "onlinelibrary.wiley.com",
    "link.springer.com",
    "www.sciencedirect.com",
    "www.computer.org",
    "dl.acm.org",
    "doi.org",
    "www.jmlr.org",
    "jmlr.org",
    "www.jair.org",
    "aclanthology.org",
    "ojs.aaai.org",
    "www.ijcai.org",
    "www.ecva.net",
    "eccv.ecva.net",
    "papers.nips.cc",
    "iclr.cc",
    "neurips.cc",
    "datasets-benchmarks-proceedings.neurips.cc",
    "www.openaccess.thecvf.com",
    "api2.openreview.net",
    "openreview.net",
    "www.roboticsproceedings.org",
    "roboticsproceedings.org",
    "arxiv.org",
    "www.annualreviews.org",
    "direct.mit.edu",
    "pubmed.ncbi.nlm.nih.gov",
    "pmc.ncbi.nlm.nih.gov",
    "ieeexplore.ieee.org",
    "proceedings.neurips.cc",
    "proceedings.mlr.press",
    "openaccess.thecvf.com",
    "raw.githubusercontent.com",
}


@lru_cache(maxsize=1)
def paper_hosts():
    return frozenset(
        PUBLISHERS
        | {h for entry in sources.registry().values() for h in entry["hosts"]}
    )


def normal(text):
    return sources.norm(str(text or ""))


def words(text):
    return list(
        dict.fromkeys(
            x for x in re.findall(r"[a-z\d]{2,}", str(text).lower()) if x not in STOP
        )
    )


def clean(text):
    return " ".join(str(text or "").split())


def public(url):
    value = str(url or "")
    if value.startswith("http://"):
        value = "https://" + value[7:]
    if re.search(r'[\s\x00-\x1f\x7f<>"\\]', value):
        return ""
    if not sources.allowed(value, paper_hosts()):
        return ""
    parts = urlsplit(value)
    if parts.hostname == "raw.githubusercontent.com" and not (
        not parts.query
        and re.fullmatch(
            r"/mlresearch/v[1-9]\d{0,3}/(?:main|gh-pages)/assets/[\w-]+/[\w.-]+\.pdf",
            parts.path,
        )
    ):
        return ""
    return value


def same_work(left, right):
    if left.get("id") and left.get("id") == right.get("id"):
        return True
    ld, rd = clean(left.get("doi")).casefold(), clean(right.get("doi")).casefold()
    if ld and rd:
        return ld == rd
    if normal(left["title"]) != normal(right["title"]):
        return False
    if (
        left.get("year")
        and right.get("year")
        and abs(int(left["year"]) - int(right["year"])) > 1
    ):
        return False
    left_authors, right_authors = (
        set(words(left.get("authors", ""))),
        set(words(right.get("authors", ""))),
    )
    return not left_authors or not right_authors or bool(left_authors & right_authors)


def get(url, hosts, *, limit, json_data=False):
    # Validate every redirect before connecting. Do not forward credentials or cookies.
    for _ in range(6):
        if not sources.allowed(url, hosts) or (
            urlsplit(url).hostname == "raw.githubusercontent.com" and not public(url)
        ):
            raise ValueError("来源地址超出已登记学术站点")
        with requests.get(
            url,
            headers={"User-Agent": AGENT},
            auth=lambda request: request,
            stream=True,
            allow_redirects=False,
            timeout=(5, 10),
        ) as response:
            if response.is_redirect:
                url = urljoin(url, response.headers["Location"])
                continue
            response.raise_for_status()
            if int(response.headers.get("Content-Length") or 0) > limit:
                raise ValueError("文献文件超出本次阅读容量")
            data = bytearray()
            for part in response.iter_content(65536):
                data.extend(part)
                if len(data) > limit:
                    raise ValueError("文献文件超出本次阅读容量")
            if json_data:
                import json

                return json.loads(data)
            return bytes(data), url, response.headers.get("Content-Type", "").lower()
    raise ValueError("学术资料页重定向次数过多")


def field(columns, *names):
    return next(("p." + name for name in names if name in columns), "''")


def scope_label(database, venue, year, node):
    label = "全部主题"
    if node != "root":
        with closing(
            sqlite3.connect(database.as_uri() + "?mode=ro&immutable=1", uri=True)
        ) as db:
            cols = {r[1] for r in db.execute("pragma table_info(nodes)")}
            row = (
                db.execute("select label from nodes where id=?", (node,)).fetchone()
                if "label" in cols
                else None
            )
        label = row[0] if row else node
    return " · ".join(
        [
            venue or "全部刊会",
            str(year) + " 年" if year is not None else "所有年份",
            label,
        ]
    )


def atlas_hits(database, queries, venue="", year=None, node="root"):
    """Reciprocal rank fusion across distinct topic and mechanism searches."""
    ranks, hits = defaultdict(float), {}
    with closing(
        sqlite3.connect(database.as_uri() + "?mode=ro&immutable=1", uri=True)
    ) as db:
        db.row_factory = sqlite3.Row
        if (
            venue
            and not db.execute(
                "select 1 from volumes where venue=? limit 1", (venue,)
            ).fetchone()
        ):
            raise ValueError("所选刊会不在这个版本的目录中")
        if not db.execute("select 1 from nodes where id=?", (node,)).fetchone():
            raise ValueError("所选主题不在这个版本的目录中")
        columns = {r[1] for r in db.execute("pragma table_info(papers)")}
        projection = (
            f"p.id,p.title,p.venue,p.year,p.authors,p.url,p.doi,p.arxiv,p.abstract,"
            f"p.text_kind,{field(columns, 'open_url', 'oa_url', 'pdf_url')} as open_url,"
            f"{field(columns, 'evidence_source')} as evidence_source"
        )
        filters, params = [], []
        if venue:
            filters.append("p.venue=?")
            params.append(venue)
        if year is not None:
            filters.append("p.year=?")
            params.append(year)
        if node != "root":
            filters.append("p.leaf in (select leaf from paths where node=?)")
            params.append(node)
        where = "".join(" and " + expression for expression in filters)
        for q in list(dict.fromkeys(queries)):
            terms = words(q)[:9]
            if not terms:
                continue
            escaped = ['"' + w + '"' for w in terms]
            for join, weight in ((" AND ", 1.7), (" OR ", 0.5)):
                results = db.execute(
                    f"""select {projection} from search_fts join papers p on p.ordinal=search_fts.rowid
                        where search_fts match ? {where} order by bm25(search_fts,6,1),p.id limit 12""",
                    (join.join(escaped), *params),
                )
                for pos, row in enumerate(results):
                    title = normal(row["title"])
                    found_url = public(row["url"])
                    if not found_url and row["doi"]:
                        found_url = public("https://doi.org/" + row["doi"])
                    if not found_url and re.fullmatch(
                        r"\d{4}\.\d{4,5}(?:v\d+)?", row["arxiv"] or ""
                    ):
                        found_url = "https://arxiv.org/abs/" + row["arxiv"]
                    if not title:
                        continue
                    key = row["id"]
                    ranks[key] += weight / (6 + pos)
                    if key not in hits:
                        hits[key] = {
                            **dict(row),
                            "url": found_url,
                            "origin": "目录内",
                            "abstract": clean(row["abstract"]),
                            "open_url": public(row["open_url"]),
                        }
    return [hits[key] for key in sorted(hits, key=lambda k: (-ranks[k], k))[:17]]


def crossref(params, path="works"):
    endpoint = "https://api.crossref.org/" + path
    if params:
        endpoint += "?" + urlencode(params)
    return get(endpoint, METADATA_HOSTS, limit=2_000_000, json_data=True)["message"]


def scholarly_row(item):
    if item.get("type") and item["type"] not in {
        "journal-article",
        "proceedings-article",
        "posted-content",
        "book-chapter",
    }:
        return None
    dates = (item.get("published") or item.get("issued") or {}).get("date-parts", [[]])[
        0
    ]
    title = clean(sources.clean(next(iter(item.get("title") or []), "")))
    doi = item.get("DOI") or ""
    if not title or not dates or not re.fullmatch(r"10\.\d{4,9}/[^\s?#]+", doi, re.I):
        return None
    return {
        "id": "doi:" + doi,
        "title": title,
        "venue": next(iter(item.get("container-title") or []), ""),
        "year": dates[0],
        "authors": ", ".join(
            clean(a.get("given", "") + " " + a.get("family", ""))
            for a in item.get("author") or []
        ),
        "doi": doi,
        "arxiv": "",
        "abstract": clean(sources.clean(item.get("abstract") or "")),
        "url": "https://doi.org/" + doi,
        "open_url": "",
        "text_kind": "abstract" if item.get("abstract") else "title",
        "origin": "在线补查（待与地图匹配）",
    }


def openalex_hits(query):
    result = sources.get(
        "openalex",
        "/works",
        {
            "search": query,
            "per_page": 4,
            "filter": "to_publication_date:" + date.today().isoformat(),
        },
    )
    found = []
    for item in result.get("results", []):
        location = item.get("primary_location") or {}
        doi = re.sub(
            r"^https?://(?:dx\.)?doi\.org/", "", item.get("doi") or "", flags=re.I
        )
        url = (
            public("https://doi.org/" + doi)
            if doi
            else public(location.get("landing_page_url"))
        )
        title, year = clean(item.get("display_name")), item.get("publication_year")
        if not url or not title or not year:
            continue
        positions = item.get("abstract_inverted_index") or {}
        abstract = " ".join(
            word
            for _, word in sorted(
                (n, word) for word, ns in positions.items() for n in ns
            )
        )
        oa = item.get("best_oa_location") or {}
        found.append(
            {
                "id": item["id"],
                "title": title,
                "venue": (location.get("source") or {}).get("display_name", ""),
                "year": year,
                "authors": ", ".join(
                    a["author"].get("display_name", "")
                    for a in item.get("authorships", ())
                ),
                "doi": doi,
                "arxiv": "",
                "url": url,
                "abstract": abstract,
                "open_url": public(oa.get("pdf_url")),
                "origin": "在线补查（待与地图匹配）",
                "text_kind": "abstract" if abstract else "title",
            }
        )
    return found


def discover(queries):
    def lookup(q):
        try:
            records = crossref(
                {
                    "query.bibliographic": q,
                    "rows": 4,
                    "filter": "until-pub-date:" + date.today().isoformat(),
                }
            )
            found = [r for item in records["items"] if (r := scholarly_row(item))]
            return found, [
                {"query": q, "source": "Crossref", "matches": len(found), "error": None}
            ]
        except (OSError, requests.RequestException, ValueError, KeyError) as e:
            trace = [
                {
                    "query": q,
                    "source": "Crossref",
                    "matches": 0,
                    "error": type(e).__name__,
                }
            ]
        try:
            found = openalex_hits(q)
            trace.append(
                {"query": q, "source": "OpenAlex", "matches": len(found), "error": None}
            )
            return found, trace
        except (OSError, sources.SiteUnavailable, ValueError, KeyError) as e:
            trace.append(
                {
                    "query": q,
                    "source": "OpenAlex",
                    "matches": 0,
                    "error": type(e).__name__,
                }
            )
            return [], trace

    rows, logs = [], []
    with ThreadPoolExecutor(max_workers=2) as executor:
        for found, trace in executor.map(lookup, queries):
            logs.extend(trace)
            rows.extend(found)
    return rows, logs


def citation_neighbors(papers, queries):
    """Follow published DOI references of nearest papers for task-specific prior art."""
    rows, logs = [], []
    terms = set(words(" ".join(queries)))
    for p in papers[:4]:
        try:
            doi = p.get("doi")
            if not doi:
                params = {"query.title": p["title"], "rows": 2}
                author = clean(p.get("authors")).split(",")[0][:80]
                if author:
                    params["query.author"] = author
                response = crossref(params)
                compatible = [
                    r
                    for x in response.get("items", ())
                    if (r := scholarly_row(x)) and same_work(p, r)
                ]
                doi = compatible[0]["doi"] if len(compatible) == 1 else ""
                logs.append(
                    {
                        "source": "Crossref 题名与作者核验",
                        "paper": p["title"],
                        "doi": doi or None,
                    }
                )
            if not doi:
                continue
            work = crossref({}, "works/" + quote(doi, safe=""))
            links = []
            for item in work.get("reference", []):
                cited_doi = item.get("DOI", "")
                text = " ".join(
                    str(item.get(k) or "")
                    for k in ("article-title", "unstructured", "series-title")
                )
                if re.fullmatch(r"10\.\d{4,9}/[^\s?#]+", cited_doi, re.I):
                    links.append((len(terms.intersection(words(text))), cited_doi))
            relevant = sorted(links, key=lambda pair: -pair[0])[:2]
            for overlap, cited_doi in relevant:
                if overlap:
                    nearby = scholarly_row(
                        crossref({}, "works/" + quote(cited_doi, safe=""))
                    )
                    if nearby:
                        rows.append(nearby)
            logs.append(
                {
                    "source": "Crossref references",
                    "doi": doi,
                    "registered": len(links),
                    "followed": len(rows),
                }
            )
            if rows:
                break
        except (OSError, requests.RequestException, ValueError, KeyError) as e:
            logs.append(
                {
                    "source": "Crossref references",
                    "paper": p["title"],
                    "error": type(e).__name__,
                }
            )
    return rows, logs


def reconcile_external(database, records):
    with closing(
        sqlite3.connect(database.as_uri() + "?mode=ro&immutable=1", uri=True)
    ) as db:
        # A bulk scan avoids unindexed DOI/title lookups for every outside candidate.
        titles = {normal(r["title"]) for r in records}
        dois = {(r.get("doi") or "").casefold() for r in records} - {""}
        by_doi, by_title = {}, defaultdict(list)
        if titles:
            for pid, title, doi, year, authors in db.execute(
                "select id,title,doi,year,authors from papers"
            ):
                d = (doi or "").casefold()
                n = normal(title)
                if d in dois:
                    by_doi[d] = pid
                if n in titles:
                    by_title[n].append(
                        dict(id=pid, title=title, doi=doi, year=year, authors=authors)
                    )
        for r in records:
            found = by_doi.get((r.get("doi") or "").casefold())
            if not found:
                matches = [
                    p["id"] for p in by_title[normal(r["title"])] if same_work(p, r)
                ]
                found = matches[0] if len(matches) == 1 else None
            r["origin"] = "地图收录，在线补查" if found else "地图外近邻"
            if found:
                r["id"] = found
    return records


def title_agrees(title, observed):
    a, b = normal(title), normal(observed)
    return len(a) >= 7 and (a in b or (len(b) >= len(a) * 0.80 and b in a))


def segments(text):
    clean_text = clean(text)
    chunks = re.split(r"(?<=[.!?。！？])\s+(?=[A-Z0-9(])", clean_text)
    return [s.strip() for s in chunks if 38 <= len(s.strip()) <= 1400]


def select_passages(texts, terms, limit=3):
    ranked, seen = [], set()
    for where, text in texts:
        for i, s in enumerate(segments(text)):
            if s in seen or re.match(
                r"^(References|Copyright|Bibliography)\b", s, re.I
            ):
                continue
            seen.add(s)
            tokens = set(words(s))
            score = len(terms & tokens) + 0.7 * bool(
                tokens
                & {
                    "propose",
                    "introduce",
                    "results",
                    "method",
                    "evaluate",
                    "experiments",
                }
            )
            ranked.append((score, -i, where, s))
    ranked.sort(key=lambda r: (-r[0], -r[1]))
    return [{"location": where, "text": text} for _, _, where, text in ranked[:limit]]


def html_evidence(data, final_url, title):
    soup = BeautifulSoup(data, "lxml")
    meta = {}
    for tag in soup.select("meta[content]"):
        tag_name = str(tag.get("name") or tag.get("property") or "").lower()
        meta.setdefault(tag_name, tag["content"])
    observed = [meta.get("citation_title"), meta.get("dc.title"), meta.get("og:title")]
    observed += [
        n.get_text(" ", strip=True)
        for n in soup.select("h1, #papertitle, h2.title")[:4]
    ]
    if not any(title_agrees(title, text) for text in observed if text):
        return [], "", []
    for part in soup.select(
        "nav, footer, script, style, aside, .ltx_bibliography, [id^=bibliograph], section.references"
    ):
        part.decompose()
    full, abstract_sections = [], []
    for paragraph in soup.select(
        "article section p, section.ltx_section p, div.article__body p, div.c-article-body p"
    ):
        section = paragraph.find_parent("section") or paragraph.find_parent(
            "div", class_=re.compile(r"article__body|c-article-body")
        )
        heading = paragraph.find_previous(["h2", "h3"])
        if (
            not section
            or not heading
            or not any(parent is section for parent in heading.parents)
        ):
            continue
        heading_text = clean(heading.get_text(" "))
        text = paragraph.get_text(" ", strip=True)
        if re.fullmatch(r"(?:\d+[.\s]*)?(abstract|summary|résumé)", heading_text, re.I):
            abstract_sections.append(clean(text))
            continue
        if re.search(
            r"references|acknowledge|supplement|funding|disclosures?|affiliations?|author information|related articles|data availability|competing interests",
            heading_text,
            re.I,
        ):
            continue
        if len(text) > 65:
            full.append((heading_text, text))
    abstract = ""
    for sel in (
        "#abstract",
        "div.abstract",
        "blockquote.abstract",
        "section.abstract",
        "#Abs1",
    ):
        block = soup.select_one(sel)
        if block:
            abstract = clean(block.get_text(" "))
            break
    if not abstract:
        abstract = " ".join(s for s in abstract_sections if s) or clean(
            meta.get("citation_abstract") or meta.get("dc.description") or ""
        )
    links = (
        [urljoin(final_url, meta["citation_pdf_url"])]
        if meta.get("citation_pdf_url")
        else []
    )
    for a in soup.find_all("a", href=True):
        label = clean(a.get_text(" ")).casefold().strip("[]")
        file_path = urlsplit(a["href"]).path.lower()
        linked_paper_pdf = file_path.endswith(".pdf") and not re.search(
            r"appendix|supplem|poster|slides|errat|presentation|checklist",
            label + " " + file_path,
        )
        if linked_paper_pdf or label in {
            "pdf",
            "download pdf",
            "paper",
            "download paper",
            "full text pdf",
        }:
            links.append(urljoin(final_url, a["href"]))
    return full, abstract, list(dict.fromkeys(url for v in links if (url := public(v))))


def read_one(paper, queries):
    terms = set(words(" ".join(queries) + " " + paper["title"]))
    evidence, attempts = [], []
    source_url = public(paper["url"])
    if not source_url:
        # A record with an unregistered or missing link is still searchable in the full catalogue.
        try:
            params = {"query.title": paper["title"], "rows": 3}
            if paper.get("authors"):
                params["query.author"] = clean(paper["authors"]).split(",")[0][:80]
            matches = [
                r
                for i in crossref(params)["items"]
                if (r := scholarly_row(i)) and same_work(r, paper)
            ]
            if len(matches) == 1:
                verified = matches[0]
                source_url = public(verified["url"])
                paper = {**paper, "url": source_url, "doi": verified["doi"]}
                if verified.get("abstract") and paper.get("text_kind") != "abstract":
                    paper.update(abstract=verified["abstract"], text_kind="abstract")
                attempts.append({"url": source_url, "result": "通过题名与作者核实 DOI"})
        except (OSError, ValueError, requests.RequestException, KeyError) as e:
            attempts.append({"source": "Crossref", "result": type(e).__name__})
        if not source_url:
            return {
                **paper,
                "basis": "仅题名",
                "passages": [],
                "reading_url": "",
                "attempts": attempts,
            }
    abstract = paper["abstract"] if paper.get("text_kind") == "abstract" else ""
    abstract_basis, abstract_url = "摘要（题录）", source_url
    open_url = public(paper.get("open_url"))
    open_pdf = [open_url] if open_url else []
    arxiv = paper.get("arxiv") or ""
    if not arxiv and urlsplit(source_url).hostname == "arxiv.org":
        arxiv = urlsplit(source_url).path.split("/")[-1]
    html_pages = []
    if source_url:
        if re.search(r"(?:\.pdf(?:/|$)|^/pdf/)", urlsplit(source_url).path, re.I):
            open_pdf.append(source_url)
        else:
            html_pages.append(source_url)
    if open_url and not re.search(
        r"/pdf(?:/|$)|\.pdf(?:/|$)", urlsplit(open_url).path, re.I
    ):
        html_pages.append(open_url)
    if re.fullmatch(r"\d{4}\.\d{4,5}(?:v\d+)?", arxiv):
        html_pages.insert(0, "https://arxiv.org/html/" + arxiv)
        open_pdf.append("https://arxiv.org/pdf/" + arxiv)
    for url in dict.fromkeys(html_pages):
        try:
            data, final, mime = get(url, paper_hosts(), limit=3_000_000)
            if "html" not in mime:
                continue
            text, online_abstract, pdfs = html_evidence(data, final, paper["title"])
            if online_abstract:
                abstract = online_abstract
                abstract_basis, abstract_url = "摘要（公开论文页）", final
            open_pdf.extend(pdfs)
            evidence = select_passages(text, terms)
            attempts.append(
                {"url": url, "result": "HTML 全文片段" if evidence else "题录页"}
            )
            if evidence:
                return {
                    **paper,
                    "basis": "HTML 全文片段",
                    "passages": evidence,
                    "reading_url": final,
                    "attempts": attempts,
                }
        except (OSError, ValueError, requests.RequestException) as e:
            attempts.append({"url": url, "result": type(e).__name__})
    for pdf in list(dict.fromkeys(open_pdf))[:2]:
        try:
            data, final, _ = get(pdf, paper_hosts(), limit=20_000_000)
            if not data.startswith(b"%PDF"):
                continue
            # Bytes live only in memory; a failed task cannot leave a full-text archive behind.
            doc = PdfReader(io.BytesIO(data))
            first_page = (doc.pages[0].extract_text() or "") if doc.pages else ""
            if not title_agrees(paper["title"], first_page[:2300]):
                attempts.append({"url": final, "result": "首页题名未核实"})
                continue
            pages = []
            for i in range(min(18, len(doc.pages))):
                page = first_page if i == 0 else (doc.pages[i].extract_text() or "")
                body = re.split(
                    r"\n\s*(?:References|Bibliography)\s*\n",
                    page,
                    maxsplit=1,
                    flags=re.I,
                )
                text = body[0].replace("-\n", "")
                if text.strip():
                    pages.append((f"PDF 第 {i + 1} 页", text))
                if len(body) > 1:
                    break
            evidence = select_passages(pages, terms)
            attempts.append({"url": final, "result": "开放 PDF 原文片段"})
            if evidence:
                return {
                    **paper,
                    "basis": "开放 PDF 原文片段",
                    "passages": evidence,
                    "reading_url": final,
                    "attempts": attempts,
                }
        except (
            OSError,
            ValueError,
            RuntimeError,
            PyPdfError,
            requests.RequestException,
        ) as e:
            attempts.append({"url": pdf, "result": type(e).__name__})
    if abstract:
        evidence = select_passages([("摘要", abstract)], terms)
    return {
        **paper,
        "basis": "摘要" if evidence else "仅题名",
        "passages": evidence,
        "basis_detail": abstract_basis if evidence else "仅题名",
        "reading_url": abstract_url if evidence else source_url,
        "attempts": attempts,
    }
