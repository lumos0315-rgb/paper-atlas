"""Conference organizers' proceedings and programme metadata parsers."""

import collections
import csv
import hashlib
import io
import json
import re
import time
from pathlib import Path
from urllib.parse import (
    parse_qs,
    quote,
    urlencode,
    urljoin,
    urlparse,
    urlsplit,
    unquote,
)
from bs4 import BeautifulSoup
import requests

from .common import PAPER_ROOT


def folder(year, venue):
    return PAPER_ROOT / str(year) / f"{venue}{year}"


def safe_name(name):
    name = unquote(name).replace("/", "_").replace("\\", "_")
    name = re.sub(r'[\x00-\x1f:*?"<>|]', "_", name)
    if not name.lower().endswith(".pdf"):
        name += ".pdf"
    if len(name.encode()) > 230:
        name = hashlib.sha256(name.encode()).hexdigest()[:24] + ".pdf"
    return name


EXCLUDE = re.compile(
    r"demonstration|doctoral|dissertation|abstract reprint|extended abstract|front matter|preface|author index|table of contents|invited talk|journal track|sister conference",
    re.I,
)


TITLE_EXCLUDE = re.compile(
    r"^(?:preface|front matter|author index|table of contents)(?:$|[ :])|\((?:abstract reprint|extended abstract|demonstration|demo)\)",
    re.I,
)


def conference_programme_rows(venue, year, items, base, existing_files=None):
    """Scheduling events are not papers: filter provenance and merge signed IDs."""
    groups = {}
    excluded = {}
    unknown = 0
    existing_files = existing_files or set()
    slugs = {
        "ICLR": [f"ICLR.cc/{year}/Conference"],
        "ECCV": [f"thecvf.com/ECCV/{year}/Conference"],
        "NIPS": [
            f"NeurIPS.cc/{year}/" + x
            for x in [
                "Conference",
                "Evaluations_and_Datasets_Track",
                "Position_Paper_Track",
                "Datasets_and_Benchmarks_Track",
                "Creative_AI_Track",
            ]
        ],
    }.get(venue, [])
    allowed = {x.casefold() for x in slugs}
    for p in items:
        title = p.get("title") or p.get("name", "")
        pid = p.get("id")
        typ = str(p.get("eventtype", p.get("event_type", "")) or "").casefold()
        source = str(p.get("sourceurl") or "")
        if not title or pid is None:
            continue
        reason = None
        if re.search(r"withdraw|reject", str(p.get("decision", "")), re.I):
            reason = "withdrawn_or_rejected"
        elif re.search(
            r"journal|tmlr|jmlr|blogpost|bridging.the.future|workshop", source, re.I
        ):
            reason = "non_conference_source"
        elif typ and typ not in ["poster", "oral", "spotlight", "paper"]:
            reason = "non_paper_event"
        group = parse_qs(urlsplit(source).query).get("id", [""])[0] if source else ""
        if group:
            if group.casefold() not in allowed:
                reason = reason or "unverified_track"
        elif not (venue == "ICLR" and year <= 2021 and not source):
            reason = reason or "unverified_source"
        if reason:
            excluded[reason] = excluded.get(reason, 0) + 1
            if reason.startswith("unverified"):
                unknown += 1
            continue
        authors = p.get("authors", [])
        authors = [
            a.get("fullname", a.get("name", "")) if isinstance(a, dict) else str(a)
            for a in authors
        ]
        sid = p.get("sourceid")
        try:
            sid = abs(int(sid)) if sid is not None else None
        except (ValueError, TypeError):
            sid = str(sid)
        if sid is not None:
            key = ("submission", group.casefold(), str(sid))
        else:
            key = (
                "title_authors",
                re.sub(r"\W+", "", title).casefold(),
                tuple(re.sub(r"\W+", "", a).casefold() for a in authors),
            )
        groups.setdefault(key, []).append((p, authors))
    rows = []
    for key, events in groups.items():
        # Oral/spotlight entries can contain synthetic OpenReview IDs. Prefer posters.
        events.sort(
            key=lambda pair: (
                str(pair[0].get("id")) + ".pdf" not in existing_files,
                str(pair[0].get("eventtype", "")).casefold() != "poster",
                str(pair[0].get("id")),
            )
        )
        p, authors = events[0]
        title = p.get("title") or p.get("name", "")
        pid = p["id"]
        pdf = p.get("paper_pdf_url") or p.get("pdf_url") or ""
        if "openreview.net/forum?" in pdf:
            pdf = pdf.replace("/forum?", "/pdf?")
        landing = p.get("paper_url") or p.get("openreview_url") or ""
        if not landing and "openreview.net/pdf?" in pdf:
            landing = pdf.replace("/pdf?", "/forum?")
        if not landing:
            landing = base + f"/virtual/{year}/poster/{pid}"
        source = str(p.get("sourceurl") or "")
        group = parse_qs(urlsplit(source).query).get("id", [""])[0]
        rows.append(
            dict(
                title=title,
                authors=authors,
                url=pdf,
                landing=landing,
                filename=str(pid) + ".pdf",
                track=group or "Conference",
                identity=list(key[:3]),
                programme_event_ids=sorted({str(e.get("id")) for e, _ in events}),
                source_group=source,
            )
        )
    return rows, dict(
        raw_events=len(items),
        unique_papers=len(rows),
        excluded_events=excluded,
        unverified_source_events=unknown,
    )


class Catalogues:
    def __init__(self, store, net):
        self.store = store
        self.net = net

    def cvf(self, v, y, route):
        url = f"https://openaccess.thecvf.com/{v}{y}?day=all"
        so = self.net.fetch(url, route)
        rows = []
        pages = [(url, so)]
        if not so.select("dt.ptitle"):
            base = f"https://openaccess.thecvf.com/{v}{y}"
            index = self.net.fetch(base, route)
            day_urls = list(
                dict.fromkeys(
                    urljoin(base, a["href"])
                    for a in index.find_all("a", href=True)
                    if "?day=" in a["href"] and "all" not in a["href"]
                )
            )
            pages = (
                [(base, index)]
                if index.select("dt.ptitle")
                else [(u, self.net.fetch(u, route)) for u in day_urls]
            )
        for page_url, page in pages:
            for dt in page.select("dt.ptitle"):
                a = dt.find("a", href=True)
                if not a:
                    continue
                detail = urljoin(page_url, a["href"])
                pdf = None
                authors = []
                for sibling in dt.find_next_siblings():
                    if sibling.name == "dt":
                        break
                    for link in sibling.find_all("a", href=True):
                        h = link["href"]
                        if link.get_text(" ", strip=True).lower() == "pdf":
                            pdf = urljoin(page_url, h)
                        if "author" in h.lower():
                            authors.append(link.get_text(" ", strip=True))
                if pdf:
                    rows.append(
                        dict(
                            title=a.get_text(" ", strip=True),
                            authors=authors,
                            url=pdf,
                            landing=detail,
                            filename=Path(urlsplit(pdf).path).name,
                        )
                    )
        if not rows:
            raise RuntimeError("NO_MAIN_CONFERENCE_PAPERS " + url)
        return rows, ";".join(u for u, _ in pages), "official_proceedings_index_checked"

    def nips(self, y, route):
        if y == 2026:
            return self.virtual("NIPS", y, route, "https://neurips.cc")
        root = "https://proceedings.neurips.cc/"
        index = self.net.fetch(root, route)
        urls = []
        for a in index.find_all("a", href=True):
            u = urljoin(root, a["href"])
            if (
                re.search(r"/paper(?:_files/paper)?/" + str(y) + r"(?:/|$)", u)
                and "/hash/" not in u
            ):
                urls.append(u)
        if not urls:
            urls = [f"https://proceedings.neurips.cc/paper_files/paper/{y}"]
        if y == 2021:
            urls.append("https://datasets-benchmarks-proceedings.neurips.cc/paper/2021")
        urls = list(dict.fromkeys(urls))
        rows = []
        for url in urls:
            so = self.net.fetch(url, route)
            book_rows = []
            heading = so.find("h1")
            book_title = heading.get_text(" ", strip=True) if heading else ""
            for a in so.find_all("a", href=True):
                h = a["href"]
                if "/hash/" not in h or not h.endswith(".html"):
                    continue
                detail = urljoin(url, h)
                pdf = (
                    detail.replace("/hash/", "/file/")
                    .replace("-Abstract", "-Paper")
                    .replace(".html", ".pdf")
                )
                li = a.find_parent("li")
                badge = li.select_one(".paper-track-badge") if li else None
                track = (
                    badge.get_text(" ", strip=True)
                    if badge
                    else (
                        "Creative AI"
                        if "creative" in book_title.lower()
                        else "Datasets and Benchmarks"
                        if "datasets-benchmarks" in url
                        else "Main Conference"
                    )
                )
                authors = li.select_one(".paper-authors") if li else None
                book_rows.append(
                    dict(
                        title=a.get_text(" ", strip=True),
                        url=pdf,
                        landing=detail,
                        filename=Path(urlsplit(pdf).path).name,
                        track=track,
                        authors=authors.get_text(" ", strip=True).split(",")
                        if authors
                        else [],
                        book_url=url,
                        book_title=book_title,
                    )
                )
            counter = so.select_one(".paper-count")
            declared = (
                re.fullmatch(
                    r"\s*([\d,]+)\s+papers\s*", counter.get_text(" ", strip=True), re.I
                )
                if counter
                else None
            )
            if declared and int(declared[1].replace(",", "")) != len(book_rows):
                raise RuntimeError("PROCEEDINGS_COUNT_MISMATCH " + url)
            if not book_rows:
                raise RuntimeError("EMPTY_PROCEEDINGS_VOLUME " + url)
            rows.extend(book_rows)
        if not rows:
            raise RuntimeError("EMPTY_NIPS_CATALOGUE")
        rows = list({r["filename"]: r for r in rows}.values())
        return rows, ";".join(urls), "official_proceedings_volumes_checked"

    def ijcai(self, y, route):
        url = f"https://www.ijcai.org/proceedings/{y}/"
        so = self.net.fetch(url, route)
        rows = []
        for box in so.select(".paper_wrapper"):
            a = box.select_one("a.title")
            pdf = next(
                (
                    x
                    for x in box.find_all("a", href=True)
                    if urlsplit(x["href"]).path.endswith(".pdf")
                ),
                None,
            )
            heading = box.find_previous(["h2", "h3"])
            track = heading.get_text(" ", strip=True) if heading else ""
            authors = box.select_one(".authors")
            if a and pdf:
                u = urljoin(url, pdf["href"])
                rows.append(
                    dict(
                        title=a.get_text(" ", strip=True),
                        url=u,
                        landing=urljoin(url, a["href"]),
                        filename=Path(urlsplit(u).path).name,
                        authors=authors.get_text(" ", strip=True).split(",")
                        if authors
                        else [],
                        track=track,
                    )
                )
        if not rows:
            raise RuntimeError("EMPTY_IJCAI_CATALOGUE " + url)
        return rows, url, "official"

    def rss(self, y, route):
        vol = y - 2004
        url = f"https://www.roboticsproceedings.org/rss{vol:02d}/index.html"
        so = self.net.fetch(url, route)
        rows = []
        for a in so.find_all("a", href=True):
            if not re.search(r"/p\d+\.html$", urljoin(url, a["href"])):
                continue
            detail = urljoin(url, a["href"])
            pdf = detail[:-5] + ".pdf"
            rows.append(
                dict(
                    title=a.get_text(" ", strip=True),
                    url=pdf,
                    landing=detail,
                    filename=Path(urlsplit(pdf).path).name,
                )
            )
        if not rows:
            raise RuntimeError("EMPTY_RSS_CATALOGUE " + url)
        return rows, url, "official"

    def eccv(self, y, route):
        if y in [2018, 2020, 2022, 2024]:
            url = "https://www.ecva.net/papers.php"
            so = self.net.fetch(url, route)
            rows = []
            for dt in so.select("dt.ptitle"):
                a = dt.find("a", href=True)
                if not a:
                    continue
                pdf = None
                for sibling in dt.find_next_siblings():
                    if sibling.name == "dt":
                        break
                    for link in sibling.find_all("a", href=True):
                        if link.get_text(" ", strip=True).lower() == "pdf" and (
                            f"eccv_{y}" in link["href"].lower()
                            or f"ECCV{y}" in link["href"]
                        ):
                            pdf = urljoin(url, link["href"])
                if pdf:
                    rows.append(
                        dict(
                            title=a.get_text(" ", strip=True),
                            url=pdf,
                            landing=urljoin(url, a["href"]),
                            filename=Path(urlsplit(pdf).path).name,
                        )
                    )
            if rows:
                return rows, url, "official"
        if y == 2026:
            try:
                return self.cvf("ECCV", y, route)
            except Exception:
                return self.virtual("ECCV", y, route, "https://eccv.ecva.net")
        try:
            return self.dblp("ECCV", y, route)
        except Exception:
            return self.springer_eccv(y, route)

    def springer_eccv(self, y, route):
        base = "https://api.crossref.org/works"
        rows = []
        cursor = "*"
        seen = set()
        for page in range(8):
            q = {
                "filter": f"prefix:10.1007,type:book-chapter,from-pub-date:{y}-01-01,until-pub-date:{y + 1}-12-31",
                "query.container-title": f"Computer Vision ECCV {y}",
                "sort": "score",
                "order": "desc",
                "rows": 1000,
                "cursor": cursor,
                "select": "DOI,title,author,container-title,link,page,resource",
            }
            data = self.net.fetch(
                base + "?" + requests.compat.urlencode(q),
                route,
                json_data=True,
                cache=False,
            )["message"]
            matches = 0
            ids = tuple(p.get("DOI") for p in data.get("items", []))
            if ids in seen:
                raise RuntimeError("CROSSREF_CURSOR_REPEATED_PAGE")
            seen.add(ids)
            for p in data.get("items", []):
                ct = " ".join(p.get("container-title", []))
                if not re.search(r"ECCV\s*" + str(y), ct, re.I) or re.search(
                    r"workshop", ct, re.I
                ):
                    continue
                doi = p["DOI"]
                title = " ".join(p.get("title", []))
                rows.append(
                    dict(
                        title=title,
                        authors=[
                            (a.get("given", "") + " " + a.get("family", "")).strip()
                            for a in p.get("author", [])
                        ],
                        url="https://link.springer.com/content/pdf/" + doi + ".pdf",
                        landing="https://doi.org/" + doi,
                        filename=doi.replace("/", "_") + ".pdf",
                    )
                )
                matches += 1
            nxt = data.get("next-cursor")
            if not data.get("items") or not nxt or (page > 0 and matches == 0):
                break
            cursor = nxt
        if not rows:
            raise RuntimeError("EMPTY_ECCV_PUBLISHER_METADATA")
        return rows, base, "publisher_metadata_scope_needs_crosscheck"

    def virtual(self, v, y, route, base):
        errors = []
        api_rows = []
        api_url = ""
        structured_nonempty = False
        prefix = {"NIPS": "neurips", "ICLR": "iclr", "ECCV": "eccv"}.get(v, v.lower())
        for suffix in [
            f"/static/virtual/data/{prefix}-{y}-orals-posters.json",
            f"/api/{y}/orals-posters",
            f"/api/{y}/papers",
        ]:
            url = base + suffix
            try:
                data = self.net.fetch(url, route, json_data=True)
                items = list(
                    data
                    if isinstance(data, list)
                    else data.get("results", data.get("papers", []))
                )
                structured_nonempty = structured_nonempty or bool(items)
                if isinstance(data, dict):
                    nxt = data.get("next")
                    seen = {url}
                    while nxt:
                        nxt = urljoin(url, nxt)
                        if nxt in seen:
                            raise RuntimeError("PROGRAMME_PAGINATION_REPEATED")
                        seen.add(nxt)
                        page = self.net.fetch(nxt, route, json_data=True)
                        items += page.get("results", [])
                        nxt = page.get("next")
                    if data.get("count") is not None and data["count"] != len(items):
                        raise RuntimeError("PROGRAMME_COUNT_MISMATCH " + url)
                existing_files = {p.name for p in folder(y, v).glob("*.pdf")}
                rows, stats = conference_programme_rows(
                    v, y, items, base, existing_files
                )
                if rows:
                    return rows, url, "official_programme_scope_checked"
            except Exception as e:
                errors.append(str(e))
        if structured_nonempty:
            raise RuntimeError(
                "NO_VERIFIED_CONFERENCE_PAPERS_IN_PROGRAMME " + str(errors)[:500]
            )
        url = base + f"/virtual/{y}/papers.html"
        try:
            so = self.net.fetch(url, route)
            rows = []
            for a in so.find_all("a", href=True):
                h = a["href"]
                m = re.search(r"/virtual/" + str(y) + r"/(?:poster|oral)/(\d+)", h)
                if m:
                    rows.append(
                        dict(
                            title=a.get_text(" ", strip=True),
                            landing=urljoin(url, h),
                            filename=m[1] + ".pdf",
                        )
                    )
            if rows:
                by_title = {re.sub(r"\W+", "", r["title"]).lower(): r for r in api_rows}
                for row in rows:
                    extra = by_title.get(re.sub(r"\W+", "", row["title"]).lower())
                    if extra:
                        row["authors"] = extra.get("authors", [])
                        row["url"] = extra.get("url", "")
                        if "openreview" in extra.get("landing", ""):
                            row["landing"] = extra["landing"]
                return rows, url, "official_programme_html_scope_unverified"
        except Exception as e:
            errors.append(str(e))
        if api_rows:
            unique = {re.sub(r"\W+", "", r["title"]).lower(): r for r in api_rows}
            return (
                list(unique.values()),
                api_url,
                "official_api_without_html_crosscheck",
            )
        if v == "ICLR" and y == 2016:
            url = "https://iclr.cc/archive/www/2016.html"
            so = self.net.fetch(url, route)
            rows = []
            for a in so.find_all("a", href=True):
                if "arxiv.org/abs/" not in a["href"]:
                    continue
                h = a.find_previous(["h2", "h3"])
                track = h.get_text(" ", strip=True) if h else ""
                if "workshop" in track.lower():
                    continue
                u = a["href"].replace("http://", "https://").replace("/abs/", "/pdf/")
                aid = u.split("/pdf/")[-1]
                rows.append(
                    dict(
                        title=a.get_text(" ", strip=True),
                        url=u,
                        landing=a["href"],
                        filename=aid.replace("/", "_") + ".pdf",
                        track=track,
                    )
                )
            if rows:
                return rows, url, "official"
        if v == "ICLR":
            return self.openreview(v, y, route)
        raise RuntimeError("OFFICIAL_CATALOGUE_UNAVAILABLE " + str(errors)[:1000])

    def openreview(self, v, y, route):
        rows = []
        venue = f"ICLR.cc/{y}/Conference"
        offset = 0
        while True:
            url = "https://api2.openreview.net/notes?" + requests.compat.urlencode(
                {"content.venueid": venue, "limit": 1000, "offset": offset}
            )
            data = self.net.fetch(url, route, json_data=True)
            items = data.get("notes", [])
            for p in items:
                c = {
                    k: (
                        val.get("value")
                        if isinstance(val, dict) and "value" in val
                        else val
                    )
                    for k, val in p.get("content", {}).items()
                }
                if (
                    "withdraw" in str(c.get("venue", "")).lower()
                    or "reject" in str(c.get("venue", "")).lower()
                ):
                    continue
                pid = p["id"]
                rows.append(
                    dict(
                        title=c.get("title", ""),
                        authors=c.get("authors", []),
                        url="https://openreview.net/pdf?id=" + pid,
                        landing="https://openreview.net/forum?id=" + pid,
                        filename=pid + ".pdf",
                    )
                )
            if len(items) < 1000:
                break
            offset += 1000
        if not rows:
            raise RuntimeError("EMPTY_OPENREVIEW_ACCEPTED_LIST")
        return rows, venue, "official"

    def aaai(self, y, route):
        url = "https://api.crossref.org/journals/2374-3468/works"
        rows = []
        cursor = "*"
        seen = set()
        while True:
            q = {
                "filter": f"from-pub-date:{y - 1}-01-01,until-pub-date:{y + 1}-12-31",
                "rows": 1000,
                "cursor": cursor,
                "select": "DOI,title,author,link,volume,issue,page,resource",
            }
            data = self.net.fetch(
                url + "?" + requests.compat.urlencode(q),
                route,
                json_data=True,
                cache=False,
            )["message"]
            items = data.get("items", [])
            ids = tuple(p.get("DOI") for p in items)
            if ids in seen:
                raise RuntimeError("CROSSREF_CURSOR_REPEATED_PAGE")
            seen.add(ids)
            for p in items:
                doi = p.get("DOI", "")
                m = re.search(r"aaai\.v(\d+)i\d+\.(\d+)", doi, re.I)
                if not m or int(m[1]) + 1986 != y:
                    continue
                title = " ".join(p.get("title", []))
                pages = p.get("page", "")
                pr = re.match(r"^(\d+)[-–](\d+)$", pages)
                if pr and int(pr[2]) - int(pr[1]) < 2:
                    continue
                pdf = next(
                    (
                        x["URL"]
                        for x in p.get("link", [])
                        if ".pdf" in x.get("URL", "")
                        or "/article/download/" in x.get("URL", "")
                    ),
                    "",
                )
                landing = (
                    p.get("resource", {})
                    .get("primary", {})
                    .get("URL", "https://doi.org/" + doi)
                )
                rows.append(
                    dict(
                        title=title,
                        authors=[
                            (x.get("given", "") + " " + x.get("family", "")).strip()
                            for x in p.get("author", [])
                        ],
                        url=pdf,
                        landing=landing,
                        filename=doi.replace("/", "_") + ".pdf",
                    )
                )
            nxt = data.get("next-cursor")
            if not items or not nxt:
                break
            cursor = nxt
        if not rows:
            raise RuntimeError("EMPTY_AAAI_DOI_CATALOGUE")
        return rows, url, "publisher_deposited_metadata"

    def dblp(self, v, y, route):
        if v == "KDD" and y in [2025, 2026]:
            return self.kdd_official(y, route)
        if v == "MM" and y == 2026:
            return self.mm_programme(y, route)
        stream = {"KDD": "kdd", "MM": "mm", "ECCV": "eccv"}[v]
        url = f"https://dblp.org/db/conf/{stream}/{stream}{y}.html"
        try:
            so = self.net.fetch(url, route)
        except Exception:
            if v in ["KDD", "MM"]:
                return self.acm_crossref(v, y, route)
            raise
        rows = []
        for entry in so.select("li.entry.inproceedings"):
            title = entry.select_one(".title")
            links = [x.get("href", "") for x in entry.select("nav.publ a[href]")]
            ee = next(
                (
                    x
                    for x in links
                    if "doi.org/" in x
                    or "dl.acm.org/doi/" in x
                    or "link.springer.com/" in x
                ),
                "",
            )
            if not title or not ee:
                continue
            doi = ee.split("doi.org/")[-1] if "doi.org/" in ee else ""
            if doi.startswith("10.1145/"):
                pdf = "https://dl.acm.org/doi/pdf/" + doi
            elif doi.startswith("10.1007/"):
                pdf = "https://link.springer.com/content/pdf/" + doi + ".pdf"
            else:
                pdf = ""
            rows.append(
                dict(
                    title=title.get_text(" ", strip=True),
                    url=pdf,
                    landing=ee,
                    filename=(
                        doi.replace("/", "_") if doi else entry.get("id", "paper")
                    )
                    + ".pdf",
                )
            )
        if rows:
            return rows, url, "bibliographic_index"
        if v in ["KDD", "MM"]:
            return self.acm_crossref(v, y, route)
        raise RuntimeError("EMPTY_DBLP_CATALOGUE " + url)

    def kdd_official(self, y, route):
        rows = []
        sources = []
        if y == 2025:
            pages = [
                ("Research", "research-track-papers-2"),
                ("Applied Data Science", "applied-data-science-ads-track-papers-2"),
                ("Datasets and Benchmarks", "datasets-and-benchmarks-track-papers-2"),
            ]
            for track, slug in pages:
                u = "https://kdd2025.kdd.org/" + slug + "/"
                sources.append(u)
                so = self.net.fetch(u, route)
                found = 0
                for tr in so.find_all("tr"):
                    match = re.search(
                        r"10\.1145/\d+\.\d+", tr.get_text(" ", strip=True)
                    )
                    if not match:
                        continue
                    strong = tr.find("strong")
                    title = (
                        strong.get_text(" ", strip=True)
                        if strong
                        else tr.get_text(" ", strip=True).split("DOI:")[0].strip()
                    )
                    nxt = tr.find_next_sibling("tr")
                    authors = (
                        nxt.get_text(" ", strip=True).split(";")
                        if nxt and "10.1145/" not in nxt.get_text()
                        else []
                    )
                    doi = match[0]
                    rows.append(
                        dict(
                            title=title,
                            authors=authors,
                            url="https://dl.acm.org/doi/pdf/" + doi,
                            landing="https://doi.org/" + doi,
                            filename=doi.replace("/", "_") + ".pdf",
                            track=track,
                            book_url=u,
                        )
                    )
                    found += 1
                if not found:
                    raise RuntimeError("EMPTY_KDD_OFFICIAL_TRACK " + u)
        elif y == 2026:
            u = "https://kdd2026.kdd.org/papers/"
            sources.append(u)
            so = self.net.fetch(u, route)
            cycles = set()
            labels = {
                "rtp": "Research",
                "ads": "Applied Data Science",
                "dtb": "Datasets and Benchmarks",
                "ais": "AI for Sciences",
                "bsi": "Blue Sky Ideas",
            }
            for script in so.find_all("script"):
                text = script.get_text()
                for match in re.finditer(r"const\s+(cycle\d+Papers)\s*=\s*", text):
                    items, _ = json.JSONDecoder().raw_decode(text[match.end() :])
                    cycles.add(match[1])
                    for p in items:
                        if p.get("track") not in labels:
                            raise RuntimeError(
                                "UNKNOWN_KDD_OFFICIAL_TRACK " + str(p.get("track"))
                            )
                        link = p.get("url") or ""
                        doi = re.search(r"10\.1145/\d+\.\d+", link)
                        title = p.get("title", "")
                        filename = (
                            doi[0].replace("/", "_")
                            if doi
                            else "kdd2026-"
                            + hashlib.sha256(
                                (title + "|" + p.get("authors", "")).encode()
                            ).hexdigest()[:24]
                        ) + ".pdf"
                        rows.append(
                            dict(
                                title=title,
                                authors=p.get("authors", "").split(";"),
                                url="https://dl.acm.org/doi/pdf/" + doi[0]
                                if doi
                                else "",
                                landing=link or u,
                                filename=filename,
                                track=labels[p["track"]],
                                book_url=u,
                                review_cycle=match[1],
                            )
                        )
            if cycles != {"cycle1Papers", "cycle2Papers"}:
                raise RuntimeError("KDD_REVIEW_CYCLE_MISSING")
        if not rows:
            raise RuntimeError("EMPTY_KDD_OFFICIAL_CATALOGUE")
        rows = list({r["filename"]: r for r in rows}.values())
        return rows, ";".join(sources), "official_track_lists_checked"

    def mm_programme(self, y, route):
        url = f"https://{y}.acmmm.org/site/program-data.json"
        data = self.net.fetch(url, route, json_data=True)
        allowed = {
            "oral",
            "poster",
            "datasets",
            "bni",
            "grand_challenge",
            "open_source",
            "interactive_art",
            "reproducibility",
        }
        rows = {}
        for entry in data.get("entries", []):
            if entry.get("type") not in allowed:
                continue
            for p in entry.get("papers", []):
                pid = str(p.get("paper_id") or "")
                title = p.get("title", "")
                track = p.get("track") or entry.get("type", "")
                if not pid or not title:
                    raise RuntimeError("MM_PROGRAMME_PAPER_ID_MISSING")
                key = (track, pid)
                link = p.get("pdf_url") or p.get("paper_pdf_url") or ""
                rows[key] = dict(
                    title=title,
                    authors=p.get("authors", []),
                    url=link,
                    landing=f"https://{y}.acmmm.org/site/technical-programme.html#paper="
                    + pid,
                    filename="mm"
                    + str(y)
                    + "-"
                    + hashlib.sha256((track + "|" + pid).encode()).hexdigest()[:20]
                    + ".pdf",
                    track=track,
                    identity=[track, pid],
                    paper_id=pid,
                )
        if not rows:
            raise RuntimeError("EMPTY_MM_OFFICIAL_PROGRAMME")
        return list(rows.values()), url, "official_programme_scope_checked"

    def acm_crossref(self, v, y, route):
        query = (
            "ACM SIGKDD International Conference on Knowledge Discovery and Data Mining"
            if v == "KDD"
            else "ACM International Conference on Multimedia"
        )
        base = "https://api.crossref.org/works"
        cursor = "*"
        rows = []
        seen = set()
        for page in range(12):
            q = {
                "filter": f"prefix:10.1145,type:proceedings-article,from-pub-date:{y}-01-01,until-pub-date:{y + 1}-06-30",
                "query.container-title": query,
                "sort": "score",
                "order": "desc",
                "rows": 1000,
                "cursor": cursor,
                "select": "DOI,title,author,container-title,event,link,page,resource",
            }
            data = self.net.fetch(
                base + "?" + requests.compat.urlencode(q),
                route,
                json_data=True,
                cache=False,
            )["message"]
            matches = 0
            ids = tuple(p.get("DOI") for p in data.get("items", []))
            if ids in seen:
                raise RuntimeError("CROSSREF_CURSOR_REPEATED_PAGE")
            seen.add(ids)
            for p in data.get("items", []):
                ct = " ".join(p.get("container-title", []))
                low = ct.lower()
                if re.search(
                    r"workshop|companion|symposium|multimedia systems|multimedia retrieval",
                    low,
                ):
                    continue
                if v == "KDD" and not ("sigkdd" in low or "knowledge discovery" in low):
                    continue
                if v == "MM" and not re.search(
                    r"conference (?:on )?multimedia(?:\s*[,:-]?\s*(?:volume|vol\.|part).*|\s*)$",
                    low,
                ):
                    continue
                event = p.get("event", {})
                edates = event.get("start", {}).get("date-parts", [])
                if edates and edates[0][0] != y:
                    continue
                en = event.get("acronym", "") + " " + event.get("name", "") + " " + ct
                years = re.findall(r"20\d{2}", en)
                sy = re.search(r"(?:KDD|MM)\s*[’']\s*(\d{2})", en, re.I)
                if years and str(y) not in years:
                    continue
                if sy and int(sy[1]) + 2000 != y:
                    continue
                if not years and not sy and event.get("name"):
                    continue
                doi = p["DOI"]
                pr = re.match(r"^(\d+)[-–](\d+)$", p.get("page", ""))
                if pr and int(pr[2]) - int(pr[1]) < 2:
                    continue
                rows.append(
                    dict(
                        title=" ".join(p.get("title", [])),
                        authors=[
                            (x.get("given", "") + " " + x.get("family", "")).strip()
                            for x in p.get("author", [])
                        ],
                        url="https://dl.acm.org/doi/pdf/" + doi,
                        landing="https://doi.org/" + doi,
                        filename=doi.replace("/", "_") + ".pdf",
                    )
                )
                matches += 1
            nxt = data.get("next-cursor")
            if not data.get("items") or not nxt or (page > 0 and matches == 0):
                break
            cursor = nxt
        if not rows:
            raise RuntimeError("EMPTY_ACM_METADATA " + v + str(y))
        return rows, base, "publisher_metadata_scope_needs_crosscheck"
