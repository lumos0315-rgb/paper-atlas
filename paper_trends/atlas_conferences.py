"""Collect conference bibliographies without requesting paper files.

Run from paper-trends with python -m paper_trends.atlas_conferences --since 2016
--until 2026. Per-edition outputs and coverage survive partial/network failures.
"""

from __future__ import annotations
from .common import RUNS, ARCHIVE_DB


import argparse
import collections
import concurrent.futures
import gzip
import hashlib
import html
import importlib.util
import json
import os
import re
import sqlite3
import tempfile
import threading
import time
import unicodedata
from contextlib import closing
from datetime import datetime, timezone
from functools import lru_cache
from pathlib import Path
from urllib.parse import urlencode, urljoin, urlsplit

import requests
import yaml
from bs4 import BeautifulSoup
from lxml import etree

DEFAULT_OUT = RUNS / "online-metadata/conferences"
ARCHIVE = ARCHIVE_DB
LEGACY = {
    "NeurIPS": "NIPS",
    "AAAI": "AAAI",
    "CVPR": "CVPR",
    "ICML": "ICML",
    "ICLR": "ICLR",
    "ECCV": "ECCV",
    "IJCAI": "IJCAI",
    "ACM MM": "MM",
    "ICCV": "ICCV",
    "KDD": "KDD",
    "CoRL": "CORL",
    "RSS": "RSS",
}
ACL = ("ACL", "EMNLP", "Findings of ACL", "Findings of EMNLP")
NEW = (
    "ACL",
    "EMNLP",
    "ICRA",
    "IROS",
    "AISTATS",
    "UAI",
    "Findings of ACL",
    "Findings of EMNLP",
)
PUB = "IEEE 出版商题录已收，官方目录待交叉核对"
CHECKED = "已核对官方论文集"
NOT_HELD = "当年无此届或轨道"
PENDING = "官方目录待核"
ARCHIVE_COVERAGE = {
    "official_accepted_list_scope_checked": "已核对官方录用清单（原库）",
    "official_proceedings_index_checked": "已核对官方论文集（原库）",
    "official_proceedings_volumes_checked": "已核对官方卷目（原库）",
    "official_programme_scope_checked": "已核对官方会议节目（原库）",
    "official_track_lists_checked": "已核对官方轨道（原库）",
    "official_programme_html_scope_unverified": "已收官方节目，轨道范围待核",
    "publisher_deposited_metadata": "出版商登记题录，范围待核",
    "publisher_metadata_scope_needs_crosscheck": "出版商登记题录，范围待核",
}
HEADERS = {
    "User-Agent": "PaperAtlas/1.2 (https://huggingface.co/spaces/lynchjames0315/paper-atlas; bibliographic metadata)"
}
PUBLIC_PDF_HOSTS = {
    "aclanthology.org",
    "proceedings.mlr.press",
    "openreview.net",
    "openaccess.thecvf.com",
    "proceedings.neurips.cc",
    "papers.neurips.cc",
    "papers.nips.cc",
    "datasets-benchmarks-proceedings.neurips.cc",
    "www.ecva.net",
    "www.ijcai.org",
    "ojs.aaai.org",
    "cdn.aaai.org",
    "www.roboticsproceedings.org",
    "roboticsproceedings.org",
    "auai.org",
    "www.auai.org",
    "arxiv.org",
}


def stamp():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def slug(name):
    return name.lower().replace(" ", "-")


def write(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(
        "w", encoding="utf-8", dir=path.parent, delete=False
    ) as f:
        partial = Path(f.name)
        try:
            f.write(text)
            f.close()
            os.replace(partial, path)
        finally:
            partial.unlink(missing_ok=True)


def jsonfile(path, data):
    write(path, json.dumps(data, ensure_ascii=False, indent=2) + "\n")


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def plain(text):
    return " ".join(html.unescape(str(text or "")).split())


def title_key(title):
    return "".join(
        c
        for c in unicodedata.normalize("NFKD", html.unescape(title)).casefold()
        if c.isalnum()
    )


def http(url):
    try:
        p = urlsplit(url or "")
        if (
            p.scheme not in {"http", "https"}
            or not p.hostname
            or p.username
            or p.password
        ):
            return ""
        return p._replace(scheme="https").geturl()
    except ValueError:
        return ""


def open_pdf(url):
    url = http(url)
    p = urlsplit(url)
    if p.hostname not in PUBLIC_PDF_HOSTS:
        return ""
    return (
        url
        if (
            p.path.lower().endswith(".pdf")
            or (
                p.hostname in {"openreview.net", "arxiv.org"}
                and p.path.startswith("/pdf")
            )
            or (
                p.hostname == "ojs.aaai.org"
                and re.search(r"/article/(?:download|view)/\d+/\d+", p.path)
            )
        )
        else ""
    )


def doi_from(url):
    m = re.search(
        r"(?:doi\.org/|/doi/(?:abs/|full/|pdf/)?)" r"(10\.\d{4,9}/[^?#\s]+)",
        url or "",
        re.I,
    )
    return m[1].lower() if m else ""


def nonpaper(title):
    return not title or bool(
        re.fullmatch(
            r"(?:\[*\s*)?(?:(?:conference|proceedings) )?(?:front matter|back matter|front cover|cover|"
            r"author index|table of contents|copyright(?: information)?|organizing committee|"
            r"programme committee|program committee|preface|welcome message|list of reviewers)"
            r"(?:\s*\]*)?[.:!]?",
            title.strip(),
            re.I,
        )
    )


def author_list(raw):
    if isinstance(raw, str):
        if raw.startswith("["):
            try:
                return author_list(json.loads(raw))
            except ValueError:
                pass
        return [plain(raw)] if plain(raw) else []
    result = []
    for a in raw or []:
        if isinstance(a, dict):
            a = " ".join(filter(None, (a.get("given"), a.get("family")))) or a.get(
                "name", ""
            )
        if plain(a):
            result.append(plain(a))
    return result


def record(
    venue, year, title, authors, url, pdf, doi, abstract, ident, source, loc, track=""
):
    return dict(
        venue=venue,
        year=year,
        title=plain(title),
        authors=author_list(authors),
        url=http(url),
        open_url=open_pdf(pdf),
        doi=(doi or "").strip().lower(),
        abstract=plain(abstract),
        kind="research",
        source_id=ident,
        source_name=source,
        source_url=loc,
        track=plain(track),
    )


def programme_key(entry):
    key = entry.get("identity")
    if isinstance(key, (list, tuple)) and len(key) == 3 and key[0] == "submission":
        return json.dumps(key, ensure_ascii=False, separators=(",", ":"))
    return ""


class Unpublished(Exception):
    """The relevant bibliography was unavailable, as distinct from zero papers."""


class Metadata:
    def __init__(self, folder, refresh=False):
        self.folder, self.refresh = folder, refresh
        self.condition = threading.Lock()
        self.last = {}
        self.locks = collections.defaultdict(threading.Lock)

    def get(self, url):
        parsed = urlsplit(url)

        def file_route(path):
            return bool(
                re.search(r"\.pdf(?:$|/)|/pdf(?:/|$)|/article/download/", path, re.I)
            )

        if parsed.scheme != "https" or file_route(parsed.path):
            raise ValueError("metadata requests require HTTPS and cannot target a PDF")
        key = hashlib.sha256(url.encode()).hexdigest()
        path = self.folder / (key + ".body")
        meta = self.folder / (key + ".json")
        with self.locks[key]:
            old = read(meta) if path.is_file() and meta.is_file() else {}
            if old and (not self.refresh or time.time() - old.get("at", 0) < 60):
                return path.read_bytes()
            headers = dict(HEADERS)
            if old.get("etag"):
                headers["If-None-Match"] = old["etag"]
            if old.get("modified"):
                headers["If-Modified-Since"] = old["modified"]
            for attempt in range(3):
                while True:
                    with self.condition:
                        pause = self.last.get(parsed.hostname, 0) - time.monotonic()
                        if pause <= 0:
                            self.last[parsed.hostname] = time.monotonic() + (
                                0.8 if "crossref" in parsed.hostname else 0.16
                            )
                            break
                    time.sleep(pause)
                try:
                    with requests.get(
                        url, headers=headers, timeout=(12, 60), stream=True
                    ) as res:
                        if res.status_code == 304 and old:
                            jsonfile(meta, dict(old, at=time.time()))
                            return path.read_bytes()
                        if res.status_code == 404:
                            raise Unpublished(f"来源尚未提供目录：{url}")
                        if res.status_code == 429:
                            wait = res.headers.get("Retry-After", "")
                            delay = max(
                                3 * 2**attempt, int(wait) if wait.isdigit() else 5
                            )
                            with self.condition:
                                self.last[parsed.hostname] = max(
                                    self.last[parsed.hostname], time.monotonic() + delay
                                )
                            if delay > 60 or attempt == 2:
                                raise Unpublished(
                                    f"来源限流，需稍后重试：{parsed.hostname}"
                                )
                            continue
                        if res.status_code != 200:
                            res.raise_for_status()
                            raise Unpublished(
                                f"HTTP {res.status_code}：{parsed.hostname}"
                            )
                        if (
                            file_route(urlsplit(res.url).path)
                            or "application/pdf"
                            in res.headers.get("Content-Type", "").lower()
                            or re.search(
                                r"\.pdf[\"']?(?:;|$)",
                                res.headers.get("Content-Disposition", ""),
                                re.I,
                            )
                        ):
                            raise ValueError(
                                "publisher returned a paper instead of metadata"
                            )
                        chunks = res.iter_content(64 * 1024)
                        head = next(chunks, b"")
                        if head.lstrip().startswith(b"%PDF-"):
                            raise ValueError(
                                "publisher returned a paper instead of metadata"
                            )
                        content = head + b"".join(chunks)
                        path.parent.mkdir(parents=True, exist_ok=True)
                        with tempfile.NamedTemporaryFile(
                            dir=path.parent, delete=False
                        ) as f:
                            partial = Path(f.name)
                            try:
                                f.write(content)
                                f.close()
                                os.replace(partial, path)
                            finally:
                                partial.unlink(missing_ok=True)
                        jsonfile(
                            meta,
                            dict(
                                url=url,
                                etag=res.headers.get("ETag"),
                                modified=res.headers.get("Last-Modified"),
                                at=time.time(),
                            ),
                        )
                        return content
                except requests.RequestException as e:
                    if attempt == 2 or (
                        getattr(e, "response", None) is not None
                        and e.response.status_code < 500
                    ):
                        raise
                    time.sleep(2**attempt)
            raise Unpublished("目录接口稍后重试")

    def fetch(self, url, route="metadata", json_data=False, cache=True):
        body = self.get(http(url))
        return json.loads(body) if json_data else BeautifulSoup(body, "lxml")


def summary(venue, year, status, loc, rows, excluded=None, **extra):
    excluded = dict(excluded or {})
    return dict(
        venue=venue,
        year=year,
        status=status,
        source_url=loc,
        candidates=len(rows) + sum(excluded.values()),
        included=len(rows),
        excluded=sum(excluded.values()),
        exclusions=excluded,
        checked_at=stamp(),
        **extra,
    )


def text_at(node, name):
    item = node.find(name)
    return plain("".join(item.itertext())) if item is not None else ""


def anthology(venue, year, net):
    host = venue.split()[-1]
    findings = venue.startswith("Findings")
    if findings and (year < 2020 or year == 2020 and host == "ACL"):
        return [], summary(
            venue, year, NOT_HELD, "https://aclanthology.org/venues/findings/", []
        )
    coll = (
        f"{year}.findings"
        if findings
        else f"{year}.{host.lower()}"
        if year >= 2020
        else ("P" if host == "ACL" else "D") + str(year)[-2:]
    )
    loc = f"https://raw.githubusercontent.com/acl-org/acl-anthology/master/data/xml/{coll}.xml"
    tree = etree.fromstring(
        net.get(loc), parser=etree.XMLParser(resolve_entities=False, no_network=True)
    )
    if tree.get("id") != coll:
        raise ValueError("ACL collection identity mismatch")
    rows, excluded, scopes = [], collections.Counter(), []
    for vol in tree.findall("volume"):
        vid = vol.get("id", "")
        if findings and vid != host.lower():
            continue
        name = text_at(vol, "meta/booktitle")
        papers = vol.findall("paper")
        if not findings and re.search(
            r"workshop|tutorial|invited talk|student research", name, re.I
        ):
            excluded["独立 Workshop、教程或学生研究活动"] += len(papers)
            continue
        if not findings and not re.search(
            r"annual meeting of the association for computational linguistics|"
            r"empirical methods in natural language processing|"
            r"association for computational linguistics",
            name,
            re.I,
        ):
            excluded["其他卷"] += len(papers)
            continue
        scopes.append(name)
        for p in papers:
            num = p.get("id", "")
            if not num.isdigit():
                raise ValueError(f"unrecognized ACL paper ID {coll}/{vid}/{num}")
            title = text_at(p, "title")
            if num == "0" or nonpaper(title) or p.find("withdrawn") is not None:
                excluded["卷前材料或撤稿"] += 1
                continue
            ident = (
                f"{coll}-{vid}.{num}" if year >= 2020 else f"{coll}-{vid}{int(num):03}"
            )
            page = f"https://aclanthology.org/{ident}/"
            pdf = p.find("pdf")
            href = "" if pdf is None else (pdf.get("href") or page.rstrip("/") + ".pdf")
            authors = [
                plain(text_at(a, "first") + " " + text_at(a, "last"))
                or text_at(a, "name")
                for a in p.findall("author")
            ]
            rows.append(
                record(
                    venue,
                    year,
                    title,
                    authors,
                    page,
                    href,
                    text_at(p, "doi"),
                    text_at(p, "abstract"),
                    ident,
                    "ACL Anthology",
                    loc,
                    name,
                )
            )
    if not rows or not scopes:
        raise Unpublished(f"ACL 官方集合尚无 {venue} {year} 的目标卷")
    return rows, summary(
        venue,
        year,
        CHECKED,
        f"https://aclanthology.org/venues/{'findings' if findings else host.lower()}/",
        rows,
        excluded,
        metadata_url=loc,
        volumes=scopes,
    )


def legacy(venue, year):
    if not ARCHIVE.is_file():
        no_edition = (
            (venue == "ICCV" and year % 2 == 0)
            or (venue == "ECCV" and year % 2 == 1)
            or (venue == "CoRL" and year < 2017)
        )
        if no_edition:
            return [], summary(venue, year, NOT_HELD, "", [])
        return [], summary(venue, year, PENDING, "", [], notes=["等待核对在线会议目录"])
    with closing(
        sqlite3.connect(ARCHIVE.resolve().as_uri() + "?mode=ro", uri=True)
    ) as db:
        db.row_factory = sqlite3.Row
        db.execute("pragma query_only=on")
        code = LEGACY[venue]
        edition = db.execute(
            "select * from editions where venue=? and year=?", (code, year)
        ).fetchone()
        if not edition:
            if (
                venue == "ICCV"
                and year % 2 == 0
                or venue == "ECCV"
                and year % 2 == 1
                or venue == "CoRL"
                and year < 2017
            ):
                return [], summary(venue, year, NOT_HELD, "", [])
            return [], summary(
                venue, year, PENDING, "", [], notes=["原库没有当年题录，须核对在线来源"]
            )
        locs = [u for u in edition["source"].split(";") if http(u)]
        loc = locs[0] if locs else ""
        if (
            edition["state"] in {"not_held", "not-held"}
            or not loc
            and (
                venue == "ICCV"
                and year % 2 == 0
                or venue == "ECCV"
                and year % 2 == 1
                or venue == "CoRL"
                and year < 2017
            )
        ):
            return [], summary(venue, year, NOT_HELD, loc, [])
        rows, excluded = [], collections.Counter()
        original = ARCHIVE.parent / "catalogues" / f"{code}{year}.json"
        official = (
            {p.get("filename"): p for p in read(original).get("papers", [])}
            if original.is_file()
            else {}
        )
        for r in db.execute(
            "select id,filename,title,authors,landing,url,track,state,catalogued from papers where venue=? and year=? order by id",
            (code, year),
        ):
            if not r["catalogued"] or r["state"] == "excluded" or nonpaper(r["title"]):
                excluded["原库排除或不属论文"] += 1
                continue
            entry = official.get(r["filename"], {})
            if entry and title_key(entry.get("title", "")) != title_key(r["title"]):
                entry = {}
            landing = http(entry.get("landing")) or http(r["landing"])
            # The archive's mutable download URL can point to an unverified
            # recovery candidate. Only the publisher's bibliography is evidence.
            pdf = open_pdf(entry.get("url", ""))
            doi = doi_from(landing)
            key_doi = re.fullmatch(
                r"(10\.\d{4,9})_([^ ]+)\.pdf", r["filename"] or "", re.I
            )
            if not doi and key_doi:
                doi = key_doi[1] + "/" + key_doi[2]
            if not landing:
                landing = "https://doi.org/" + doi if doi else pdf
            row = record(
                venue,
                year,
                r["title"],
                entry.get("authors") or r["authors"],
                landing,
                pdf,
                doi,
                "",
                f"archive:{r['id']}",
                "既有会议目录",
                loc,
                r["track"],
            )
            if key := programme_key(entry):
                row["programme_key"] = key
            row["local_id"] = f"A{r['id']}"
            rows.append(row)
    raw = edition["coverage"]
    if not rows:
        raise Unpublished("原有目录尚无已纳入题录")
    return rows, summary(
        venue,
        year,
        ARCHIVE_COVERAGE.get(raw, PENDING),
        loc,
        rows,
        excluded,
        additional_sources=locs[1:],
        evidence_kind=raw,
        source_checked_at="原始目录最近核对于 2026-11，在线卷目后续交叉核对",
    )


def old_uai(year, net):
    loc = f"https://www.auai.org/uai{year}/accepted.php"
    doc = BeautifulSoup(net.get(loc), "lxml")
    rows = []
    for tr in doc.select("tr"):
        link = next(
            (
                a
                for a in tr.select("a[href]")
                if re.search(r"/proceedings/papers/[^/]+\.pdf$", a["href"], re.I)
            ),
            None,
        )
        if not tr.select_one("div.collapse[id^=paper]"):
            continue
        cells = tr.find_all("td", recursive=False)
        info = next((c for c in cells if c.select_one("div.collapse")), None)
        if info is None:
            raise ValueError("UAI paper metadata row lacks its abstract panel")
        abstract_node = info.select_one("div.collapse")
        title_el = info.select_one("h4,b,strong")
        if title_el is None:
            raise ValueError("UAI title markup changed")
        title = title_el.get_text(" ", strip=True)
        abstract = abstract_node.get_text(" ", strip=True)
        panel = abstract_node.get("id", "")
        pdf = urljoin(loc, link["href"]) if link else ""
        ident = panel.removeprefix("paper")
        names = " ".join(
            plain(x) for x in info.find_all(string=True, recursive=False) if plain(x)
        )
        authors = [s.strip() for s in re.split(r"\s*;\s*|\s*,\s*", names) if s.strip()]
        rows.append(
            record(
                "UAI",
                year,
                title,
                authors,
                loc + "#" + panel,
                pdf,
                "",
                abstract,
                f"uai{year}:{ident}",
                "AUAI 官方录用清单",
                loc,
            )
        )
    if not rows:
        raise ValueError("AUAI official list has no parseable papers")
    return rows, summary("UAI", year, "已核对官方录用清单", loc, rows)


def pmlr(venue, year, net):
    if venue == "UAI" and year <= 2018:
        return old_uai(year, net)
    base = "https://proceedings.mlr.press/"
    index = BeautifulSoup(net.get(base), "lxml")
    matches = []
    for li in index.select("ul.proceedings-list > li"):
        text = li.get_text(" ", strip=True)
        anchor = li.select_one("a[href]")
        main_volume = rf"Volume\s+[A-Z]?\d+\s+(?:Proceedings of\s+)?{re.escape(venue)}\s+{year}(?:\s+Proceedings)?"
        if anchor and re.fullmatch(main_volume, text, re.I):
            matches.append(urljoin(base, anchor["href"].strip("/") + "/"))
    if not matches:
        raise Unpublished(f"PMLR 总目录暂无 {venue} {year} 卷次")
    rows, excluded, notes = [], collections.Counter(), []
    for loc in dict.fromkeys(matches):
        doc = BeautifulSoup(net.get(loc), "lxml")
        boxes = doc.select("div.paper")
        if not boxes:
            raise ValueError("empty PMLR volume " + loc)
        bib = next(
            (
                a["href"]
                for a in doc.select("a[href]")
                if a["href"].endswith("citeproc.yaml")
            ),
            "",
        )
        abstracts = {}
        if bib:
            try:
                citations = yaml.load(
                    net.get(urljoin(loc, bib)),
                    Loader=getattr(yaml, "CSafeLoader", yaml.SafeLoader),
                )
                abstracts = {
                    title_key(x.get("title", "")): x
                    for x in citations
                    if x.get("title")
                }
            except (
                ValueError,
                yaml.YAMLError,
                requests.RequestException,
                Unpublished,
            ) as err:
                notes.append("官方卷目可用，摘要补充待重试: " + type(err).__name__)
        for box in boxes:
            title_node = box.select_one(".title")
            title = title_node.get_text(" ", strip=True) if title_node else ""
            if nonpaper(title) or re.match(
                r"^(?:Preface|Proceedings of (?:the |The )?\d+)", title
            ):
                excluded["卷前材料"] += 1
                continue
            page = pdf = ""
            for a in box.select("a[href]"):
                link = urljoin(loc, a["href"])
                if a.get_text(" ", strip=True).lower() in {"abs", "abstract"}:
                    page = link
                elif open_pdf(link):
                    pdf = link
            if not page:
                raise ValueError("PMLR official paper missing landing link: " + title)
            b = abstracts.get(title_key(title), {})
            names = box.select_one(".authors")
            rows.append(
                record(
                    venue,
                    year,
                    title,
                    b.get("author")
                    or (names.get_text(" ", strip=True) if names else ""),
                    page,
                    pdf,
                    b.get("DOI"),
                    b.get("abstract"),
                    page,
                    "PMLR 官方卷目",
                    loc,
                )
            )
    return rows, summary(
        venue,
        year,
        CHECKED,
        matches[0],
        rows,
        excluded,
        additional_sources=matches[1:],
        notes=notes,
    )


def ieee_match(container, venue, year):
    ct = plain(container).lower()
    full = (
        "conference on robotics and automation"
        if venue == "ICRA"
        else "conference on intelligent robots and systems"
    )
    return (
        str(year) in ct
        and full in ct
        and not re.search(
            r"workshop|companion|tutorial|symposium|industrial conference", ct
        )
    )


def ieee_frontmatter(title):
    text = plain(title).strip("[].: ").lower()
    text = re.sub(r"^(?:\d+\.\s*|(?:icra|iros)\s+20\d{2}\s+)", "", text)
    if re.match(
        r"^(?:index of papers(?: presented)?\b|(?:ram|ra-?l|tase|t-?ro) papers presented at\b)",
        text,
    ):
        return True
    return bool(
        re.fullmatch(
            r"(?:plenary|plenaries and keynotes|plenary and keynote (?:talks|speakers)|"
            r"workshops?(?: (?:and|&) tutorials)?|(?:technical )?program(?:me)?(?: at (?:a )?glance)?|"
            r"youtube channel|digest final|organizations|statistics|conference editorial board|foreword|exhibitors|"
            r"competitions|forums|top menu|(?:contributor|content announcement|breaker|subject index|author information|title) page|"
            r"commentary|social events of the conference|conference application|about madrid|"
            r"content list(?: of (?:icra|iros) 20\d{2})?|ieee/rsj international conference on intelligent robots and systems|"
            r"ieee international conference on robotics and automation|preface|toc)",
            text,
        )
    )


def ieee(venue, year, net):
    endpoint = "https://api.crossref.org/works?"
    name = (
        "IEEE International Conference on Robotics and Automation (ICRA)"
        if venue == "ICRA"
        else "IEEE/RSJ International Conference on Intelligent Robots and Systems (IROS)"
    )
    seed = "10.1109/icra" if venue == "ICRA" else "10.1109/iros"
    params = {
        "query.container-title": f"{year} {name}",
        "filter": f"prefix:10.1109,type:proceedings-article,from-pub-date:{year}-01-01,until-pub-date:{year + 1}-12-31",
        "rows": 8,
        "select": "DOI,container-title,event",
    }
    found = json.loads(net.get(endpoint + urlencode(params)))["message"]["items"]
    containers = sorted(
        {
            name
            for item in found
            if item.get("DOI", "").lower().startswith(seed)
            for name in item.get("container-title", [])
            if ieee_match(name, venue, year)
        }
    )
    if not containers:
        raise Unpublished(f"IEEE 出版商题录暂无可验证的 {venue} {year} 论文集")
    rows = []
    seen = set()
    excluded = collections.Counter()
    locs = []
    for container in containers:
        q = {
            "filter": "type:proceedings-article,prefix:10.1109,container-title:"
            + container,
            "rows": 400,
            "select": "DOI,title,author,abstract,container-title,type,event",
        }
        loc = endpoint + urlencode({"filter": q["filter"]})
        locs.append(loc)
        cursor = "*"
        count, declared = 0, None
        identifiers = set()
        while cursor:
            message = json.loads(net.get(endpoint + urlencode(dict(q, cursor=cursor))))[
                "message"
            ]
            batch = message["items"]
            declared = message["total-results"] if declared is None else declared
            count += len(batch)
            for p in batch:
                doi = plain(p.get("DOI")).lower()
                if doi in identifiers or not doi:
                    raise ValueError(
                        "Crossref repeated/missing DOI in paginated edition "
                        + str(year)
                    )
                identifiers.add(doi)
                if doi in seen:
                    continue
                seen.add(doi)
                ct = p.get("container-title", [])
                title = plain(" ".join(p.get("title", [])))
                # Journal-only ICRA/IROS presentations do not have the conference DOI namespace.
                if not doi.startswith(seed) or not any(
                    ieee_match(s, venue, year) for s in ct
                ):
                    excluded["非该会议正式出版条目"] += 1
                    continue
                if (
                    nonpaper(title)
                    or ieee_frontmatter(title)
                    or not p.get("author")
                    and re.search(
                        r"chair|committee|organizer|conference information|contents|cover|welcome|unlock|"
                        r"session|copyright|sponsors|author index|call for papers|proceedings|reviewers|awards",
                        title,
                        re.I,
                    )
                ):
                    excluded["卷前或事务性材料"] += 1
                    continue
                abstract = (
                    BeautifulSoup(p["abstract"], "html.parser").get_text(
                        " ", strip=True
                    )
                    if p.get("abstract")
                    else ""
                )
                rows.append(
                    record(
                        venue,
                        year,
                        title,
                        p.get("author"),
                        "https://doi.org/" + doi,
                        "",
                        doi,
                        abstract,
                        doi,
                        "IEEE 出版商登记（Crossref）",
                        loc,
                    )
                )
            if count >= declared or not batch:
                break
            cursor = message.get("next-cursor", "")
            if not cursor:
                break
        if count != declared:
            raise ValueError(f"Crossref edition incomplete: {count}/{declared}")
    if not rows:
        raise Unpublished("尚无符合会议 DOI 范围的出版记录")
    return rows, summary(
        venue,
        year,
        PUB,
        locs[0],
        rows,
        excluded,
        additional_sources=locs[1:],
        containers=containers,
    )


def cvf(venue, year, net):
    base = f"https://openaccess.thecvf.com/{venue}{year}"
    all_days = base + "?day=all"
    page = BeautifulSoup(net.get(all_days), "lxml")
    pages = [(all_days, page)]
    if not page.select_one("dt.ptitle"):
        index = BeautifulSoup(net.get(base), "lxml")
        if index.select_one("dt.ptitle"):
            pages = [(base, index)]
        else:
            urls = dict.fromkeys(
                urljoin(base, a["href"])
                for a in index.select('a[href*="?day="]')
                if "all" not in a["href"].lower()
            )
            pages = [(u, BeautifulSoup(net.get(u), "lxml")) for u in urls]
    papers = {}
    for loc, doc in pages:
        for heading in doc.select("dt.ptitle"):
            a = heading.find("a", href=True)
            if not a or not a.get_text(" ", strip=True):
                raise ValueError("CVF 正式目录的论文标题或页面链接缺失")
            title = a.get_text(" ", strip=True)
            landing = urljoin(loc, a["href"])
            authors, pdf = [], ""
            for sibling in heading.next_siblings:
                if getattr(sibling, "name", None) == "dt":
                    break
                if getattr(sibling, "name", None) != "dd":
                    continue
                for link in sibling.select("a[href]"):
                    if link.get_text(" ", strip=True).lower() == "pdf":
                        pdf = urljoin(loc, link["href"])
                    elif "author" in link["href"].lower():
                        authors.append(link.get_text(" ", strip=True))
            papers.setdefault(
                landing,
                record(
                    venue,
                    year,
                    title,
                    authors,
                    landing,
                    pdf,
                    "",
                    "",
                    landing,
                    "CVF 官方论文集",
                    loc,
                ),
            )
    if not papers:
        raise Unpublished("CVF 尚未发布可识别的正式目录：" + base)
    rows = list(papers.values())
    return rows, summary(
        venue,
        year,
        CHECKED,
        pages[0][0],
        rows,
        additional_sources=[u for u, _ in pages[1:]],
    )


def ijcai(year, net, scope):
    loc = f"https://www.ijcai.org/proceedings/{year}/"
    doc = BeautifulSoup(net.get(loc), "lxml")
    rows, excluded = [], collections.Counter()
    for box in doc.select(".paper_wrapper"):
        a = box.select_one("a.title[href]")
        if a is None:
            raise ValueError("IJCAI 官方目录的论文链接字段变动")
        title = a.get_text(" ", strip=True)
        header = box.find_previous(["h2", "h3"])
        track = header.get_text(" ", strip=True) if header else ""
        if (
            nonpaper(title)
            or scope.EXCLUDE.search(track)
            or scope.TITLE_EXCLUDE.search(title)
        ):
            excluded["非原定研究轨道或卷前材料"] += 1
            continue
        landing = urljoin(loc, a["href"])
        pdf = next(
            (
                urljoin(loc, l["href"])
                for l in box.select("a[href]")
                if urlsplit(l["href"]).path.endswith(".pdf")
            ),
            "",
        )
        authors_el = box.select_one(".authors")
        authors = authors_el.get_text(" ", strip=True).split(",") if authors_el else []
        rows.append(
            record(
                "IJCAI",
                year,
                title,
                authors,
                landing,
                pdf,
                "",
                "",
                landing,
                "IJCAI 官方论文集",
                loc,
                track,
            )
        )
    if not rows:
        raise Unpublished("IJCAI 尚未发布可识别的正式目录：" + loc)
    return rows, summary("IJCAI", year, CHECKED, loc, rows, excluded)


def paths(out, venue, year):
    name = f"{slug(venue)}-{year}"
    return out / "records" / (name + ".jsonl"), out / "editions" / (name + ".json")


def archive_parsers():
    from . import conference_programmes

    return conference_programmes


def merge_formal(original, incoming):
    by_doi = {r["doi"]: r for r in original if r["doi"]}
    by_title = collections.defaultdict(list)
    by_url = collections.defaultdict(list)
    by_submission = {r["programme_key"]: r for r in original if r.get("programme_key")}
    for r in original:
        by_title[title_key(r["title"])].append(r)
        if r["url"] and r["url"] != r.get("source_url"):
            by_url[r["url"]].append(r)
    matched, added = set(), []
    incoming_urls = collections.Counter(r["url"] for r in incoming if r["url"])
    for r in incoming:
        old = by_doi.get(r["doi"]) if r["doi"] else None
        if old is None and r.get("programme_key"):
            old = by_submission.get(r["programme_key"])
        if (
            old is None
            and incoming_urls[r["url"]] == 1
            and r["url"] != r.get("source_url")
        ):
            same_url = by_url.get(r["url"], [])
            if len(same_url) == 1 and (
                not r["doi"] or not same_url[0]["doi"] or r["doi"] == same_url[0]["doi"]
            ):
                old = same_url[0]
        if old is None:
            same = by_title.get(title_key(r["title"]), [])
            if len(same) == 1 and (
                not r["doi"] or not same[0]["doi"] or r["doi"] == same[0]["doi"]
            ):
                old = same[0]
        if old is None:
            added.append(r)
            continue
        matched.add(old["source_id"])
        if old["url"] == old.get("source_url") and r["doi"]:
            old["url"] = "https://doi.org/" + r["doi"]
        for k in ("doi", "url", "open_url", "abstract", "authors", "track"):
            if r[k] and not old[k]:
                old[k] = r[k]
    return matched, added


def crossref_acm(venue, year, net, index):
    if not index.exists():
        raise Unpublished("缺少用于识别正式 ACM 卷名的 DBLP 快照")
    with closing(
        sqlite3.connect(index.resolve().as_uri() + "?mode=ro", uri=True)
    ) as con:
        examples = con.execute(
            "select min(doi) from entry where venue=? and year=? and doi like '10.1145/%' group by volume",
            (venue, year),
        ).fetchall()
    containers = set()
    for (doi,) in examples:
        data = json.loads(net.get("https://api.crossref.org/works/" + doi))["message"]
        for container in data.get("container-title", []):
            if not re.search(r"workshop|companion|symposium|tutorial", container, re.I):
                containers.add(container)
    if not containers:
        raise Unpublished("DBLP 正式会议卷尚无可核对的出版商卷名")
    rows, excluded, urls = [], collections.Counter(), []
    seen = set()
    for container in sorted(containers):
        query = {
            "filter": "type:proceedings-article,prefix:10.1145,container-title:"
            + container
        }
        endpoint = "https://api.crossref.org/works?"
        loc = endpoint + urlencode(query)
        urls.append(loc)
        cursor = "*"
        total = observed = 0
        counted = set()
        while True:
            data = json.loads(
                net.get(
                    endpoint
                    + urlencode(
                        dict(
                            query,
                            rows=400,
                            cursor=cursor,
                            select="DOI,title,author,abstract,page,container-title",
                        )
                    )
                )
            )["message"]
            batch = data["items"]
            total = data["total-results"]
            observed += len(batch)
            for p in batch:
                doi = p["DOI"].lower()
                if doi in counted:
                    raise ValueError("ACM publisher pagination repeated a DOI")
                counted.add(doi)
                if doi in seen:
                    continue
                seen.add(doi)
                title = plain(" ".join(p.get("title", [])))
                pages = re.fullmatch(r"(\d+)[-–](\d+)", p.get("page", ""))
                if (
                    nonpaper(title)
                    or not p.get("author")
                    or re.search(
                        r"\((?:demonstration|extended abstract|abstract reprint|demo)\)|^keynote",
                        title,
                        re.I,
                    )
                    or pages
                    and int(pages[2]) - int(pages[1]) < 2
                ):
                    excluded["卷前材料、短摘要或非研究项目"] += 1
                    continue
                body = BeautifulSoup(p.get("abstract", ""), "html.parser").get_text(
                    " ", strip=True
                )
                rows.append(
                    record(
                        venue,
                        year,
                        title,
                        p.get("author"),
                        "https://doi.org/" + doi,
                        "",
                        doi,
                        body,
                        doi,
                        "ACM 出版商登记（Crossref）",
                        loc,
                    )
                )
            if observed >= total or not batch:
                break
            cursor = data.get("next-cursor")
            if not cursor:
                break
        if observed != total:
            raise ValueError(f"ACM 正式卷记录不完整 {observed}/{total}")
    return rows, summary(
        venue,
        year,
        "出版商逐卷题录，录用轨道范围待核",
        urls[0],
        rows,
        excluded,
        additional_sources=urls[1:],
    )


def aaai_issues(year, out, net):
    """Identify pure technical issues and explicitly label mixed proceedings."""
    target, audit_path = paths(out, "AAAI", year)
    if not target.is_file() or not audit_path.is_file():
        return
    volume = year - 1986
    loc = f"https://aaai.org/proceeding/aaai-{volume}-{year}/"
    audit = read(audit_path)
    try:
        doc = BeautifulSoup(net.get(loc), "lxml")
        issues = {}
        for a in doc.select('a[href*="/issue/view/"]'):
            href = a["href"]
            title = a.get_text(" ", strip=True)
            m = re.match(rf"Vol\.?\s*{volume}\s*[,;:]?\s*No\.?\s*(\d+)\b", title, re.I)
            if not m or "#" in href or urlsplit(href).hostname != "ojs.aaai.org":
                continue
            mixed = re.search(
                r"\b(?:IAAI|EAAI|ICWSM)\b|senior member|student|emerging|invited|journal track|consortium|demonstration|highlight",
                title,
                re.I,
            )
            regular = not mixed and re.search(
                r"technical track|special track", title, re.I
            )
            issues[int(m[1])] = dict(
                title=title, url=http(href), pure_research=bool(regular)
            )
        if not issues:
            raise Unpublished("未能从官方总目录识别该届分卷")
        counts = collections.Counter()
        rows = []
        with target.open(encoding="utf-8") as stream:
            for line in stream:
                row = json.loads(line)
                m = re.fullmatch(
                    rf"10\.1609/aaai\.v{volume}i(\d+)\.\d+", row.get("doi", ""), re.I
                )
                issue = issues.get(int(m[1])) if m else None
                if issue:
                    row["track"] = row.get("track") or issue["title"]
                    row["issue_url"] = issue["url"]
                    key = (
                        "pure_research"
                        if issue["pure_research"]
                        else "mixed_or_unverified"
                    )
                    counts[key] += 1
                    row["scope_status"] = (
                        "AAAI 官方研究分卷与出版 DOI 已核对"
                        if issue["pure_research"]
                        else "AAAI 合订分卷，具体轨道待逐篇核对"
                    )
                else:
                    counts["unmapped"] += 1
                rows.append(row)
        write(
            target,
            "".join(
                json.dumps(r, ensure_ascii=False, separators=(",", ":")) + "\n"
                for r in rows
            ),
        )
        jsonfile(
            out / "issues" / f"aaai-{year}.json", dict(source_url=loc, issues=issues)
        )
        audit["official_issue_check"] = dict(
            source_url=loc, issues=len(issues), counts=counts, checked_at=stamp()
        )
        audit.pop("official_issue_attempt", None)
    except (ValueError, requests.RequestException, Unpublished) as err:
        audit["official_issue_attempt"] = dict(
            source_url=loc, detail=str(err)[:300], checked_at=stamp()
        )
    jsonfile(audit_path, audit)


def verify_legacy(venue, year, out, net):
    records_path, audit_path = paths(out, venue, year)
    if not records_path.exists():
        return
    prior, prior_cov = legacy(venue, year)
    if prior_cov["status"] == NOT_HELD:
        return
    old = archive_parsers()
    # Catalogue readers take this metadata-only transport. No archive Store or
    # downloader is ever constructed; all network traffic goes through Metadata.
    cat = old.Catalogues(None, net)
    try:
        if venue in {"ICML", "CoRL"}:
            try:
                rows, audit = pmlr(venue, year, net)
            except Unpublished:
                if venue != "CoRL" or year != 2026:
                    raise
                # CoRL's 2026 final list, submitted by the organisers to OpenReview,
                # is recorded in the original archive. Its PMLR issue may arrive later.
                raise Unpublished("PMLR 卷目待公布，保留已核对的官方录用清单")
        elif (
            venue == "KDD"
            and year not in {2025, 2026}
            or venue == "ACM MM"
            and year < 2026
        ):
            rows, audit = crossref_acm(
                venue, year, net, out / "metadata-cache/dblp-conferences.sqlite"
            )
        elif venue in {"CVPR", "ICCV"}:
            rows, audit = cvf(venue, year, net)
        elif venue == "IJCAI":
            rows, audit = ijcai(year, net, old)
        else:
            if venue == "NeurIPS":
                raw, loc, kind = cat.nips(year, "metadata")
            elif venue == "ICLR":
                raw, loc, kind = cat.virtual(
                    "ICLR", year, "metadata", "https://iclr.cc"
                )
            elif venue == "ECCV":
                raw, loc, kind = (
                    cat.eccv(year, "metadata")
                    if year != 2016
                    else cat.springer_eccv(year, "metadata")
                )
            else:
                reader = {
                    "RSS": cat.rss,
                    "AAAI": cat.aaai,
                    "KDD": cat.kdd_official,
                    "ACM MM": cat.mm_programme,
                }[venue]
                raw, loc, kind = reader(year, "metadata")
            locs = loc.split(";")
            unique = {}
            excluded = collections.Counter()
            for r in raw:
                title, track = plain(r.get("title")), plain(r.get("track"))
                if (
                    nonpaper(title)
                    or old.EXCLUDE.search(track)
                    or old.TITLE_EXCLUDE.search(title)
                ):
                    excluded["非原定研究轨道或卷前材料"] += 1
                    continue
                url, pdf = http(r.get("landing")), open_pdf(r.get("url"))
                doi = doi_from(url)
                if not doi:
                    m = re.fullmatch(
                        r"(10\.\d{4,9})_([^ ]+)\.pdf", r.get("filename", ""), re.I
                    )
                    doi = m[1] + "/" + m[2] if m else ""
                if not url and doi:
                    url = "https://doi.org/" + doi
                ident = doi or r.get("filename") or url or title_key(title)
                row = record(
                    venue,
                    year,
                    title,
                    r.get("authors"),
                    url,
                    pdf,
                    doi,
                    "",
                    "live:" + ident,
                    "当前会议目录",
                    locs[0],
                    track,
                )
                if key := programme_key(r):
                    row["programme_key"] = key
                unique.setdefault(row["source_id"], row)
            rows = list(unique.values())
            status = ARCHIVE_COVERAGE.get(
                kind, CHECKED if kind == "official" else "已收正式来源，出版范围待核"
            ).replace("（原库）", "")
            audit = summary(
                venue,
                year,
                status,
                locs[0],
                rows,
                excluded,
                additional_sources=locs[1:],
            )
        if not rows:
            raise ValueError("源目录返回空清单")
        pre = len(prior)
        matched, added = merge_formal(prior, rows)
        unmatched = [p["source_id"] for p in prior if p["source_id"] not in matched]
        for p in added:
            if not p["source_id"].startswith("live:"):
                p["source_id"] = "live:" + p["source_id"]
        allrows = [*prior, *added]
        if len({p["source_id"] for p in allrows}) != len(allrows):
            raise ValueError("正式来源的逐篇编号冲突")
        prior_cov.update(
            official_live=dict(
                candidates=audit["candidates"],
                included=audit["included"],
                exclusions=audit["exclusions"],
                source_url=audit["source_url"],
                matched=len(matched),
                previously_listed=pre,
                new_records=len(added),
                archive_only=len(unmatched),
                checked_at=stamp(),
            ),
            status=audit["status"],
            source_url=audit["source_url"],
            additional_sources=audit.get("additional_sources", []),
            included=len(allrows),
            excluded=audit["excluded"],
            exclusions=audit["exclusions"],
            candidates=len(allrows) + audit["excluded"],
            checked_at=stamp(),
        )
        if unmatched:
            prior_cov["status"] += "；原清单另有记录待逐条复核"
        write(
            records_path,
            "".join(
                json.dumps(
                    {**r, "scope_status": prior_cov["status"]},
                    ensure_ascii=False,
                    separators=(",", ":"),
                )
                + "\n"
                for r in allrows
            ),
        )
        jsonfile(
            out / "differences" / (records_path.stem + "-live.json"),
            dict(archive_only=unmatched, live_only=[p["source_id"] for p in added]),
        )
    except (
        ValueError,
        RuntimeError,
        requests.RequestException,
        Unpublished,
        TimeoutError,
    ) as err:
        before = read(audit_path)
        # Preserve a previously checked edition and record why today's check was incomplete.
        prior_cov = before
        prior_cov["official_live_attempt"] = dict(
            checked_at=stamp(), detail=str(err)[:400]
        )
    jsonfile(audit_path, prior_cov)
    print(
        "live",
        venue,
        year,
        prior_cov["status"],
        prior_cov.get("official_live", {}).get("new_records"),
        prior_cov.get("official_live_attempt", {}).get("detail", "")[:90],
        flush=True,
    )


DBLP_PREFIX = {
    "icra": "ICRA",
    "iros": "IROS",
    "nips": "NeurIPS",
    "aaai": "AAAI",
    "cvpr": "CVPR",
    "icml": "ICML",
    "iclr": "ICLR",
    "eccv": "ECCV",
    "ijcai": "IJCAI",
    "mm": "ACM MM",
    "iccv": "ICCV",
    "kdd": "KDD",
    "corl": "CoRL",
    "rss": "RSS",
    "acl": "ACL",
    "emnlp": "EMNLP",
    "aistats": "AISTATS",
    "uai": "UAI",
    "findings": "Findings",
}
DBLP_START = re.compile(
    rb'<(inproceedings|proceedings)\s[^>]*\bkey="conf/('
    + b"|".join(p.encode() for p in DBLP_PREFIX)
    + rb')/[^"]+"[^>]*>'
)
DBLP_ENTITY = re.compile(r"&([A-Za-z][A-Za-z0-9]+);")


def _dblp_chunks(stream):
    # Ignore unrelated records before XML decoding. The bulk file places record
    # boundaries beside each other and also permits tags split across read blocks.
    carry = b""
    while True:
        block = stream.read(1024 * 1024)
        if not block:
            if DBLP_START.search(carry):
                raise ValueError("truncated DBLP record")
            break
        data = carry + block
        pos = 0
        while True:
            start = DBLP_START.search(data, pos)
            if not start:
                partial = data.rfind(b"<", pos)
                carry = (
                    data[partial:]
                    if partial >= 0 and b">" not in data[partial:]
                    else b""
                )
                break
            close = b"</" + start[1] + b">"
            end = data.find(close, start.end())
            if end < 0:
                carry = data[start.start() :]
                break
            pos = end + len(close)
            yield start[2].decode(), data[start.start() : pos]


def dblp_cache(source, target):
    stat = source.stat()
    signature = f"v2:{source.name}:{stat.st_size}:{stat.st_mtime_ns}"
    if target.exists():
        with closing(sqlite3.connect(target)) as c:
            if c.execute("select value from info").fetchone() == (signature,):
                return
    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=target.parent, delete=False) as f:
        partial = Path(f.name)
    try:
        with closing(sqlite3.connect(partial)) as c, gzip.open(source, "rb") as stream:
            c.executescript("""create table info(value text);
               create table entry(id text primary key, venue text, year integer, volume text,
                   title text, authors text, doi text, url text, open_url text, book text, pages text);
               create table volume(id text primary key,title text,url text);""")
            for prefix, buf in _dblp_chunks(stream):
                decoded = buf.decode("latin-1")
                decoded = DBLP_ENTITY.sub(
                    lambda m: m[0]
                    if m[1] in {"amp", "lt", "gt", "quot", "apos"}
                    else html.unescape(m[0]),
                    decoded,
                )
                el = etree.fromstring(
                    decoded.encode("utf-8"),
                    parser=etree.XMLParser(no_network=True, resolve_entities=False),
                )
                ident = el.get("key")
                ref = text_at(el, "crossref")
                which = ref if el.tag == "inproceedings" else ident
                match = re.search(r"/(20\d\d)(?:-\d+)?$", which)
                if not match or int(match[1]) < 2016:
                    continue
                year = int(match[1])
                v = DBLP_PREFIX[prefix]
                book = text_at(el, "booktitle")
                if re.search(
                    r"workshop|tutorial|companion|student research", book, re.I
                ):
                    continue
                if v == "Findings":
                    if re.search(r"\bemnlp\b", book, re.I):
                        v = "Findings of EMNLP"
                    elif re.search(r"\bacl\b", book, re.I):
                        v = "Findings of ACL"
                    else:
                        continue
                ees = [http("".join(n.itertext())) for n in el.findall("ee")]
                doi = next((d for u in ees if (d := doi_from(u))), "")
                url = (
                    next((u for u in ees if u and not open_pdf(u)), "")
                    or f"https://dblp.org/rec/{ident}"
                )
                if el.tag == "proceedings":
                    c.execute(
                        "insert or replace into volume values(?,?,?)",
                        (ident, text_at(el, "title"), url),
                    )
                    continue
                title = text_at(el, "title").removesuffix(".")
                if nonpaper(title):
                    continue
                authors = [
                    re.sub(r" \d{4}$", "", plain("".join(a.itertext())))
                    for a in el.findall("author")
                ]
                c.execute(
                    "insert or replace into entry values(?,?,?,?,?,?,?,?,?,?,?)",
                    (
                        ident,
                        v,
                        year,
                        ref,
                        title,
                        json.dumps(authors, ensure_ascii=False),
                        doi,
                        url,
                        next((u for u in ees if open_pdf(u)), ""),
                        book,
                        text_at(el, "pages"),
                    ),
                )
            c.execute("create index edition on entry(venue,year)")
            c.execute("insert into info values(?)", (signature,))
            c.commit()
        os.replace(partial, target)
    finally:
        partial.unlink(missing_ok=True)


def crosscheck(venue, year, out, index, release):
    target, audit_path = paths(out, venue, year)
    if not target.is_file() or not audit_path.is_file():
        return
    audit = read(audit_path)
    if audit["status"] == NOT_HELD:
        return
    with target.open(encoding="utf-8") as existing:
        primary = [json.loads(line) for line in existing if line.strip()]
    # Prior DBLP-only rows are recomputed from the new snapshot on every run.
    primary = [r for r in primary if not r["source_id"].startswith("dblp:")]
    with closing(
        sqlite3.connect(index.resolve().as_uri() + "?mode=ro", uri=True)
    ) as con:
        con.row_factory = sqlite3.Row
        entries = list(
            con.execute(
                "select * from entry where venue=? and year=? order by id",
                (venue, year),
            )
        )
    candidates = []
    books = {}
    for p in entries:
        loc = "https://dblp.org/rec/" + p["volume"]
        row = record(
            venue,
            year,
            p["title"],
            json.loads(p["authors"]),
            p["url"],
            p["open_url"],
            p["doi"],
            "",
            "dblp:" + p["id"],
            "DBLP 正式会议卷",
            loc,
            p["book"],
        )
        candidates.append(row)
        books[row["source_id"]] = p["pages"] or ""
    before_doi = sum(bool(r["doi"]) for r in primary)
    before_pdf = sum(bool(r["open_url"]) for r in primary)
    matched, additional = merge_formal(primary, candidates)
    safe_add, unresolved = [], []
    issue_lookup = out / "issues" / f"aaai-{year}.json"
    pure_issues = (
        read(issue_lookup)["issues"]
        if venue == "AAAI" and issue_lookup.is_file()
        else {}
    )
    for r in additional:
        # ICRA/IROS journal presentations carry a different DOI namespace.
        # Bibliographic differences at other conferences often represent a
        # separately published track, so an index alone cannot admit them.
        pages = re.fullmatch(r"(\d+)[-–](\d+)", books[r["source_id"]])
        ieee_doi = venue in {"ICRA", "IROS"} and r["doi"].startswith(
            "10.1109/" + venue.lower()
        )
        aaai_match = re.fullmatch(
            rf"10\.1609/aaai\.v{year - 1986}i(\d+)\.\d+", r["doi"]
        )
        issue = pure_issues.get(aaai_match[1]) if aaai_match else None
        conference_paper = (
            (ieee_doi or issue and issue["pure_research"])
            and r["authors"]
            and pages
            and int(pages[2]) - int(pages[1]) >= 2
        )
        if conference_paper and issue:
            r.update(
                track=issue["title"],
                issue_url=issue["url"],
                scope_status="AAAI 官方研究分卷与出版 DOI 已核对",
            )
        (safe_add if conference_paper else unresolved).append(r)
    for r in safe_add:
        r.setdefault("scope_status", "DBLP 正式会议卷及 IEEE 会议论文 DOI 已核对")
    live_source_only = [
        p["source_id"] for p in primary if p["source_id"] not in matched
    ]
    extra_volume = sorted({r["source_url"] for r in candidates})
    cross = dict(
        source_url=release,
        volume_urls=extra_volume,
        entries=len(entries),
        matched=len(matched),
        primary_only=len(live_source_only) if candidates else None,
        added=len(safe_add),
        unresolved_index_only=len(unresolved),
        primary_count=len(primary),
        doi_enriched=sum(bool(r["doi"]) for r in primary) - before_doi,
        open_urls_enriched=sum(bool(r["open_url"]) for r in primary) - before_pdf,
        comparison_status="已比对已有题录，索引可能滞后或包含其他轨道"
        if candidates
        else "该快照暂无可比的正式卷记录",
    )
    prior_check = audit.get("dblp_check", {})
    if prior_check.get("source_url") == release and prior_check.get(
        "primary_count"
    ) == len(primary):
        for count_key in ("doi_enriched", "open_urls_enriched"):
            cross[count_key] += prior_check.get(count_key, 0)
    diffs = dict(
        primary_only=live_source_only if candidates else [],
        index_only=[
            {
                "id": r["source_id"],
                "doi": r["doi"],
                "title": r["title"],
                "url": r["url"],
            }
            for r in unresolved
        ],
        admitted=[r["source_id"] for r in safe_add],
    )
    rows = [*primary, *safe_add]
    write(
        target,
        "".join(
            json.dumps(p, ensure_ascii=False, separators=(",", ":")) + "\n"
            for p in rows
        ),
    )
    jsonfile(out / "differences" / (target.stem + "-dblp.json"), diffs)
    audit.update(
        dblp_check=cross,
        included=len(rows),
        candidates=len(rows) + audit.get("excluded", 0),
    )
    jsonfile(audit_path, audit)


def collect(venue, year, out, net, reparse=False):
    target, audit = paths(out, venue, year)
    if audit.exists() and target.exists():
        prev = read(audit)
        if (
            not net.refresh
            and not reparse
            and not prev.get("error")
            and prev["status"] != PENDING
            or venue in LEGACY
            and prev.get("official_live")
            and prev.get("included")
        ):
            return prev
    try:
        if venue in LEGACY:
            rows, cov = legacy(venue, year)
        elif venue in ACL:
            rows, cov = anthology(venue, year, net)
        elif venue in {"ICRA", "IROS"}:
            rows, cov = ieee(venue, year, net)
        else:
            rows, cov = pmlr(venue, year, net)
        ids = [r["source_id"] for r in rows]
        if len(set(ids)) != len(ids):
            raise ValueError("来源记录编号重复")
        write(
            target,
            "".join(
                json.dumps(
                    {**r, "scope_status": cov["status"]},
                    ensure_ascii=False,
                    separators=(",", ":"),
                )
                + "\n"
                for r in rows
            ),
        )
    except Exception as exc:
        if audit.exists() and target.exists() and read(audit).get("included"):
            cov = read(audit)
            cov["last_refresh_error"] = str(exc)[:450]
            cov["last_attempt_at"] = stamp()
        else:
            cov = summary(
                venue,
                year,
                PENDING,
                "",
                [],
                error=type(exc).__name__ + ": " + str(exc)[:450],
            )
    jsonfile(audit, cov)
    print(
        venue,
        year,
        cov["status"],
        cov["included"],
        (cov.get("error") or cov.get("last_refresh_error") or "")[:150],
        flush=True,
    )
    return cov


def write_coverage(out):
    audits = sorted(
        (read(p) for p in (out / "editions").glob("*.json")),
        key=lambda a: (a["venue"], a["year"]),
    )
    jsonfile(out / "coverage.json", audits)
    return audits


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--since", type=int, default=2016)
    parser.add_argument("--until", type=int, default=datetime.now().year)
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT)
    parser.add_argument("--venues", nargs="+", choices=(*NEW, *LEGACY))
    parser.add_argument(
        "--refresh",
        action="store_true",
        help="Revalidate cached metadata and existing editions",
    )
    parser.add_argument(
        "--reparse",
        action="store_true",
        help="Rebuild source-year rows using checkpointed metadata responses",
    )
    parser.add_argument(
        "--verify-legacy",
        action="store_true",
        help="Check prior archive records against the current formal catalogue",
    )
    parser.add_argument(
        "--dblp",
        type=Path,
        help="Official local DBLP XML gzip release to compare after primary sources",
    )
    parser.add_argument(
        "--reconcile-only",
        action="store_true",
        help="Compare existing outputs only, without collecting online catalogues",
    )
    parser.add_argument("--workers", type=int, default=4)
    args = parser.parse_args(argv)
    if args.until < args.since or args.since < 2016:
        parser.error("use 2016 <= --since <= --until")
    if args.reconcile_only and (not args.dblp or args.verify_legacy):
        parser.error("--reconcile-only needs --dblp and cannot use --verify-legacy")
    net = Metadata(args.out / "metadata-cache", args.refresh)
    venues = args.venues or (*NEW, *LEGACY)
    jobs = [
        (venue, year)
        for year in range(args.until, args.since - 1, -1)
        for venue in venues
        if year >= 2017 or venue in LEGACY
    ]
    index = args.out / "metadata-cache/dblp-conferences.sqlite"
    if args.dblp:
        dblp_cache(args.dblp, index)
        release = (
            "https://dblp.org/xml/release/" + args.dblp.name
            if re.fullmatch(r"dblp-\d{4}-\d\d-\d\d\.xml\.gz", args.dblp.name)
            else "https://dblp.org/xml/dblp.xml.gz"
        )

    def edition(v, y):
        if not args.reconcile_only:
            collect(v, y, args.out, net, args.reparse)
        if args.verify_legacy and v in LEGACY:
            verify_legacy(v, y, args.out, net)
            if v == "AAAI":
                aaai_issues(y, args.out, net)
        if args.dblp:
            crosscheck(v, y, args.out, index, release)

    with concurrent.futures.ThreadPoolExecutor(
        max_workers=max(1, min(args.workers, 8))
    ) as pool:
        futures = [pool.submit(edition, v, y) for v, y in jobs]
        for future in concurrent.futures.as_completed(futures):
            future.result()
    audits = write_coverage(args.out)
    return (
        1
        if any(
            a.get("error") or a.get("last_refresh_error") or a["status"] == PENDING
            for a in audits
            if (a["venue"], a["year"]) in jobs
        )
        else 0
    )


if __name__ == "__main__":
    raise SystemExit(main())
