"""Synchronise the TMLR publisher's accepted-paper list using OpenReview forum IDs."""

import argparse
import calendar
import csv
import io
import json
import re
from collections import Counter
from contextlib import closing
from datetime import date
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import requests
from bs4 import BeautifulSoup

from .atlas_journals import HOME, SCHEMA, UA, clean, database, eligible, today
from .common import now, write_text

URL = "https://www.jmlr.org/tmlr/papers/"
PROVIDER = "Publisher TOC"
START = 2022
MONTHS = {month: i for i, month in enumerate(calendar.month_name) if month}
DATE_RE = re.compile(r"\b(" + "|".join(MONTHS) + r")\s+(20\d{2})\b")


def forum_id(url, path=None):
    try:
        link = urlsplit(url or "")
        if (
            link.scheme not in {"http", "https"}
            or link.netloc.lower() != "openreview.net"
        ):
            return ""
        if link.path.rstrip("/") not in ({path} if path else {"/forum", "/pdf"}):
            return ""
        ids = parse_qs(link.query, max_num_fields=20).get("id", [])
        return (
            ids[0]
            if len(ids) == 1 and re.fullmatch(r"[A-Za-z0-9_-]{1,160}", ids[0])
            else ""
        )
    except (ValueError, TypeError):
        return ""


def parse(html):
    soup = BeautifulSoup(html, "lxml")
    heading = soup.find("h1")
    listing = soup.select_one("ul.list-papers")
    if (
        not heading
        or heading.get_text(strip=True).lower() != "accepted papers"
        or not listing
    ):
        raise ValueError("Missing TMLR accepted-paper list")
    records = {}
    for index, item in enumerate(listing.find_all("li", recursive=False), start=1):
        title_tag = item.select_one("h4")
        info = item.find("p", recursive=False)
        author_tag = info.find("i", recursive=False) if info else None
        if "item" not in item.get("class", []) or not title_tag or not author_tag:
            raise ValueError(f"Unrecognized TMLR entry {index}")
        # The publisher gives a month, with no day. Links, certificate badges, and author names are separate elements.
        stamp = DATE_RE.search(" ".join(info.find_all(string=True, recursive=False)))
        links = {
            a.get_text(strip=True).lower(): a["href"] for a in info.select("a[href]")
        }
        key = forum_id(links.get("openreview"), "/forum")
        pdf_id = forum_id(links.get("pdf"), "/pdf")
        title = clean(title_tag.get_text(" ", strip=True))
        names = clean(author_tag.get_text(" ", strip=True))
        if not (stamp and title and names and key and pdf_id == key):
            raise ValueError(
                f"Incomplete or conflicting TMLR paper identifiers in entry {index}"
            )
        year = int(stamp[2])
        survey = "survey" in item.get("class", [])
        article = dict(
            venue="TMLR",
            year=year,
            publisher_month=f"{year}-{MONTHS[stamp[1]]:02d}",
            title=title,
            authors="; ".join(
                s.strip()
                for s in re.split(r",(?!\s*(?:Jr\.|Sr\.)(?:\s*[,;]|$))\s*", names)
                if s.strip()
            ),
            abstract="",
            doi="",
            url="https://openreview.net/forum?id=" + key,
            open_url="https://openreview.net/pdf?id=" + key,
            kind="review" if survey else eligible("full", title, ""),
            source_name=PROVIDER,
            source_url=URL,
            source_id="openreview:" + key,
            forum_id=key,
        )
        if survey:
            article["publisher_type"] = "review"
        if key in records and records[key] != article:
            raise ValueError("Conflicting entries for OpenReview forum " + key)
        records[key] = article
    if not records:
        raise ValueError("The publisher list contained zero recognizable papers")
    return records


def window(year, cutoff):
    return "toc:" + min(date(year, 12, 31), cutoff).isoformat()


def ingest(db, papers, start, cutoff, observed):
    cutoff = min(cutoff, observed)
    start = max(start, START)
    # Retrospective mid-month cutoffs cannot be reconstructed from month-only dates.
    partial = (
        cutoff < observed
        and cutoff.day < calendar.monthrange(cutoff.year, cutoff.month)[1]
    )
    end_month = cutoff.strftime("%Y-%m")

    def in_window(paper):
        month = paper["publisher_month"]
        return start <= paper["year"] <= cutoff.year and (
            month < end_month if partial else month <= end_month
        )

    selected = [p for p in papers.values() if in_window(p)]
    counts = Counter(p["year"] for p in selected)
    matched = Counter()
    with db:
        db.execute("begin immediate")
        # The shared records schema calls its physical key 'doi', including for DBLP entries without DOIs.
        # Keep each provider's source_id in its payload. Match only the exact forum ID, irrespective of title spelling.
        dblp = {}
        for key, payload in db.execute(
            "select doi,payload from records where venue='TMLR' and provider='DBLP' order by doi"
        ):
            record = json.loads(payload)
            ident = forum_id(record.get("url")) or forum_id(record.get("open_url"))
            if ident:
                if ident in dblp and dblp[ident] != key:
                    raise ValueError("Conflicting DBLP records for forum " + ident)
                dblp[ident] = key
        # Replace only the covered date interval, so replaying an older cutoff preserves subsequent accepted papers.
        cmp = "<" if partial else "<="
        db.execute(
            f"""delete from records where venue='TMLR' and provider=? and year between ? and ?
                       and json_extract(payload,'$.publisher_month') {cmp} ?""",
            (PROVIDER, start, cutoff.year, cutoff.strftime("%Y-%m")),
        )
        for paper in selected:
            ident = paper["forum_id"]
            key = dblp.get(ident, paper["source_id"])
            if ident in dblp:
                matched[paper["year"]] += 1
            db.execute(
                "insert or replace into records values(?,?,?,?,?)",
                (
                    "TMLR",
                    key,
                    PROVIDER,
                    paper["year"],
                    json.dumps(paper, ensure_ascii=False),
                ),
            )
        for year in range(start, cutoff.year + 1):
            count = counts[year]
            ambiguous = partial and year == cutoff.year
            db.execute(
                "insert or replace into sync values(?,?,?,?,?,?,?,?,?,?)",
                (
                    PROVIDER,
                    "TMLR",
                    year,
                    window(year, cutoff),
                    "",
                    count,
                    count,
                    int(not ambiguous),
                    "官方日期精确到月，此历史月内截止日只能核对之前月份。"
                    if ambiguous
                    else "",
                    now(),
                ),
            )
    return selected, counts, matched


def sync(folder, start=START, cutoff=None):
    observed = today()
    cutoff = min(cutoff or observed, observed)
    with closing(database(folder)) as db:
        db.executescript(SCHEMA)
        try:
            response = requests.get(URL, headers={"User-Agent": UA}, timeout=(12, 65))
            response.raise_for_status()
            if urlsplit(response.url).netloc not in {"www.jmlr.org", "jmlr.org"}:
                raise ValueError("Unexpected publisher host")
            if b"</html>" not in response.content[-8192:].lower():
                raise ValueError(
                    "The publisher response ended before the TMLR page footer"
                )
            selected, counts, matched = ingest(
                db, parse(response.content), start, cutoff, observed
            )
        except (requests.RequestException, ValueError) as error:
            with db:
                for year in range(max(start, START), cutoff.year + 1):
                    db.execute(
                        """insert into sync values(?,?,?,?,?,?,?,?,?,?)
                        on conflict(provider,venue,year,window) do update set error=excluded.error,
                        checked=excluded.checked where sync.complete=0""",
                        (
                            PROVIDER,
                            "TMLR",
                            year,
                            window(year, cutoff),
                            "",
                            0,
                            None,
                            0,
                            str(error)[:200],
                            now(),
                        ),
                    )
            raise
    target = folder / "sources" / "tmlr-accepted.csv"
    target.parent.mkdir(parents=True, exist_ok=True)
    out = io.StringIO(newline="")
    writer = csv.writer(out)
    writer.writerow(
        ["OpenReview ID", "录用月份", "题名", "作者", "文章类型", "出处", "开放全文"]
    )
    for paper in sorted(
        selected, key=lambda p: (p["publisher_month"], p["forum_id"]), reverse=True
    ):
        cells = (
            paper[k]
            for k in (
                "forum_id",
                "publisher_month",
                "title",
                "authors",
                "kind",
                "url",
                "open_url",
            )
        )
        writer.writerow(
            "'" + v if v.lstrip().startswith(("=", "+", "-", "@")) else v for v in cells
        )
    write_text(target, "\ufeff" + out.getvalue())
    print(
        json.dumps(
            {
                "publisher": URL,
                "through": cutoff.isoformat(),
                "papers": len(selected),
                "years": dict(sorted(counts.items())),
                "matched_dblp": dict(sorted(matched.items())),
                "csv": str(target),
            },
            ensure_ascii=False,
        ),
        flush=True,
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--folder", type=Path, default=HOME)
    parser.add_argument("--from-year", type=int, default=START)
    parser.add_argument("--until", type=date.fromisoformat, default=today())
    args = parser.parse_args()
    sync(args.folder, args.from_year, args.until)


if __name__ == "__main__":
    main()
