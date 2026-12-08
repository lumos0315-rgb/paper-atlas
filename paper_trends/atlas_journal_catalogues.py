"""Publisher tables of contents and the public DBLP bibliographic XML distribution."""

from __future__ import annotations

import argparse
import gzip
import json
import re
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import date
from pathlib import Path
from urllib.parse import urljoin, urlsplit

import requests
from bs4 import BeautifulSoup
from lxml import etree

from .atlas_journals import (
    HOME,
    SCHEMA,
    UA,
    clean,
    database,
    doi_value,
    eligible,
    sources,
    today,
)
from .common import now


def save(db, provider, records):
    db.executemany(
        "insert or replace into records values(?,?,?,?,?)",
        [
            (
                r["venue"],
                r["source_id"],
                provider,
                r["year"],
                json.dumps(r, ensure_ascii=False),
            )
            for r in records
        ],
    )


def dblp(folder, path, begin, until):
    src = sources()
    mapping = {s["series"]: s for s in src.values() if s["series"] != "-"}
    counts = Counter()
    with closing(database(folder)) as db, gzip.open(path, "rb") as stream:
        db.executescript(SCHEMA)
        session = path.name
        prior = db.execute(
            "select count(*) from sync where provider='DBLP' and window=? and complete=1",
            (session,),
        ).fetchone()[0]
        if prior == sum(
            max(0, until - max(begin, s["start"]) + 1) for s in mapping.values()
        ):
            return
        keys = (
            "article",
            "inproceedings",
            "proceedings",
            "book",
            "incollection",
            "phdthesis",
            "mastersthesis",
            "www",
            "person",
            "data",
        )

        # Only the locally downloaded official DTD is resolved; XML parsing has no network access.
        class LocalDTD(etree.Resolver):
            def resolve(self, url, public_id, context):
                if re.fullmatch(r"dblp(?:-\d{4}-\d{2}-\d{2})?\.dtd", Path(url).name):
                    return self.resolve_filename(
                        str(path.with_name("dblp.dtd").resolve()), context
                    )
                raise ValueError("Unexpected external reference in DBLP XML")

        rows = []
        parser = etree.iterparse(
            stream,
            events=("end",),
            tag=keys,
            load_dtd=True,
            no_network=True,
            resolve_entities=True,
            huge_tree=True,
        )
        parser.resolvers.add(LocalDTD())
        for _, doc in parser:
            key = doc.get("key", "")
            series = key.rsplit("/", 1)[0]
            if doc.tag == "article" and series in mapping:
                s = mapping[series]
                year = int(doc.findtext("year") or 0)
                if max(begin, s["start"]) <= year <= until:
                    title_node = doc.find("title")
                    title = (
                        clean("".join(title_node.itertext())).rstrip(".")
                        if title_node is not None
                        else ""
                    )
                    links = [e.text or "" for e in doc.findall("ee")]
                    doi = next(
                        (
                            doi_value(u.partition("doi.org/")[2])
                            for u in links
                            if "doi.org/" in u
                        ),
                        "",
                    )
                    url = next(
                        (u for u in links if u.startswith(("http://", "https://"))),
                        "https://dblp.org/rec/" + key,
                    )
                    oa = next(
                        (
                            e.text
                            for e in doc.findall("ee")
                            if e.get("type") == "oa"
                            and e.text
                            and e.text.lower().endswith(".pdf")
                        ),
                        "",
                    )
                    authors = "; ".join(
                        re.sub(r" \d{4}$", "", "".join(e.itertext()))
                        for e in doc.findall("author")
                    )
                    r = dict(
                        venue=s["venue"],
                        year=year,
                        title=title,
                        doi=doi,
                        url=url,
                        open_url=oa,
                        authors=authors,
                        kind=eligible(s["scope"], title, ""),
                        source_name="DBLP",
                        source_id=doi or key,
                        source_url="https://dblp.org/db/" + series,
                        abstract="",
                        catalogue_key=key,
                    )
                    rows.append(r)
                    counts[s["venue"], year] += 1
                    if len(rows) >= 2500:
                        with db:
                            save(db, "DBLP", rows)
                        rows = []
            doc.clear()
            while doc.getprevious() is not None:
                del doc.getparent()[0]
        with db:
            save(db, "DBLP", rows)
            for s in mapping.values():
                for year in range(max(begin, s["start"]), until + 1):
                    n = counts[s["venue"], year]
                    db.execute(
                        "insert or replace into sync values(?,?,?,?,?,?,?,?,?,?)",
                        ("DBLP", s["venue"], year, session, "", n, n, 1, "", now()),
                    )
        print(
            "DBLP articles examined in registered journals",
            sum(counts.values()),
            flush=True,
        )


def html_page(session, url):
    r = session.get(url, timeout=(12, 50))
    r.raise_for_status()
    return BeautifulSoup(r.content, "html.parser")


def jmlr_rows(soup, s, year, url):
    for dl in soup.select("dl"):
        title = dl.find("dt")
        info = dl.find("dd")
        if title is None or info is None:
            continue
        links = {
            a.get_text(strip=True).lower(): urljoin(url, a.get("href", ""))
            for a in info.select("a[href]")
        }
        if "abs" not in links:
            continue
        text = clean(title.get_text(" ", strip=True))
        yield dict(
            venue=s["venue"],
            title=text,
            year=year,
            authors="; ".join(a.get_text(" ", strip=True) for a in info.select("i")),
            doi="",
            url=links["abs"],
            open_url=links.get("pdf", ""),
            kind=eligible("full", text, ""),
            source_name="Publisher TOC",
            source_id=links["abs"].split("://")[-1],
            source_url=url,
            abstract="",
        )


def nature_rows(soup, s, year, url):
    for a in soup.select("article"):
        title = a.select_one("h3 a[href]")
        typ = a.select_one('[data-test="article.type"]')
        if not title or not typ:
            continue
        link = urljoin(url, title["href"])
        slug = urlsplit(link).path.rsplit("/", 1)[-1]
        if not re.fullmatch(r"[A-Za-z0-9.-]+", slug):
            continue
        kind = typ.get_text(" ", strip=True).lower()
        h = clean(title.get_text(" ", strip=True))
        desc = a.select_one('[data-test="article-description"]')
        evidence = desc.get_text(" ", strip=True) if desc else ""
        authors = "; ".join(
            v.get_text(" ", strip=True)
            for v in a.select('[data-test="author-list"] [itemprop="name"]')
        )
        if kind in {
            "review article",
            "review",
            "systematic review",
            "technical review",
        }:
            type_code = "review"
        elif kind in {
            "article",
            "letter",
            "research",
            "brief communication",
            "analysis",
            "resource",
            "registered report",
            "methods",
            "data descriptor",
            "research article",
            "technical report",
            "research briefing: research article",
        }:
            type_code = "research"
        else:
            type_code = "excluded_type"
        doi = "10.1038/" + slug.lower()
        yield dict(
            venue=s["venue"],
            title=h,
            year=year,
            doi=doi,
            url=link,
            open_url="",
            authors=authors,
            kind=type_code
            if type_code == "excluded_type" or s["scope"] == "full"
            else eligible("focus", h, evidence),
            publisher_type=type_code,
            orig_type=kind,
            abstract="",
            description=evidence,
            source_id=doi,
            source_name="Publisher TOC",
            source_url=url,
        )


def publisher_year(folder, name, year, cutoff, refresh=False):
    s = sources()[name]
    start = s["official"].replace("/volumes", "/articles") + f"?year={year}"
    if name == "JMLR":
        start = f"https://www.jmlr.org/papers/v{year - 1999}/"
    if name != "JMLR" and urlsplit(start).hostname != "www.nature.com":
        return
    window = "toc:" + min(f"{year}-12-31", cutoff)
    key = ("Publisher TOC", name, year, window)
    with closing(database(folder)) as db, requests.Session() as session:
        session.headers["User-Agent"] = UA
        state = db.execute(
            "select * from sync where provider=? and venue=? and year=? and window=?",
            key,
        ).fetchone()
        if state and state["complete"] and not refresh:
            return
        url, seen = (
            (state["cursor"], state["seen"])
            if state and not state["complete"]
            else (start, 0)
        )
        try:
            while url:
                tree = html_page(session, url)
                rows = list(
                    jmlr_rows(tree, s, year, url)
                    if name == "JMLR"
                    else nature_rows(tree, s, year, url)
                )
                if not rows:
                    raise ValueError("no recognizable publisher entries")
                link = next(
                    (
                        a.get("href")
                        for a in tree.select("nav a[href]")
                        if "next page" in a.get_text(" ", strip=True).lower()
                    ),
                    None,
                )
                nxt = urljoin(url, link) if link else ""
                if nxt == url or (
                    nxt and urlsplit(nxt).hostname != urlsplit(start).hostname
                ):
                    raise ValueError("invalid publisher pagination")
                seen += len(rows)
                with db:
                    save(db, "Publisher TOC", rows)
                    db.execute(
                        "insert or replace into sync values(?,?,?,?,?,?,?,?,?,?)",
                        (*key, nxt, seen, seen, int(not nxt), "", now()),
                    )
                url = nxt
                if url:
                    time.sleep(0.6)
        except Exception as exc:
            error = f"{type(exc).__name__}: {str(exc).split('?')[0][:160]}"
            with db:
                db.execute(
                    "insert or replace into sync values(?,?,?,?,?,?,?,?,?,?)",
                    (*key, url, seen, seen, 0, error, now()),
                )
            print(name, year, error, flush=True)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--folder", type=Path, default=HOME)
    p.add_argument("--dblp", type=Path)
    p.add_argument("--venue", action="append", default=[])
    p.add_argument("--from-year", type=int, default=2017)
    p.add_argument("--until", default=today().isoformat())
    p.add_argument("--refresh", action="store_true")
    p.add_argument("--workers", type=int, default=3)
    a = p.parse_args()
    end = date.fromisoformat(a.until).year
    with closing(database(a.folder)) as c:
        c.executescript(SCHEMA)
    if a.dblp:
        return dblp(a.folder, a.dblp, a.from_year, end)
    registry = sources()
    venues = a.venue or [
        n for n, s in registry.items() if n == "JMLR" or "nature.com" in s["official"]
    ]

    def run(name):
        for y in range(end, max(a.from_year, registry[name]["start"]) - 1, -1):
            publisher_year(a.folder, name, y, a.until, a.refresh)

    with ThreadPoolExecutor(max_workers=a.workers) as ex:
        list(ex.map(run, venues))


if __name__ == "__main__":
    main()
