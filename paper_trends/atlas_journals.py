"""Collect bibliographic metadata from publishers' Crossref deposits and Europe PMC."""

from __future__ import annotations

import argparse
import calendar
import csv
import html
import json
import os
import re
import sqlite3
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import date, datetime
from email.utils import parsedate_to_datetime
from pathlib import Path
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

import requests

from .common import ROOT, RUNS, now

HOME = RUNS / "online-metadata"
REGISTRY = ROOT / "assets/atlas-journals.tsv"
CROSS = "https://api.crossref.org/journals/{}/works"
PMC = "https://www.ebi.ac.uk/europepmc/webservices/rest/search"
FIELDS = "DOI,title,author,abstract,URL,resource,published-print,published-online,issued,volume,issue,type,relation,update-to"
UA = (
    "PaperAtlas-Metadata/1.0 (https://huggingface.co/spaces/lynchjames0315/paper-atlas)"
)
STRIP = re.compile(r"</?[\w:.-]+(?:\s[^>]*)?\s*/?>")
IGNORE = re.compile(
    r"^(?:publisher['’]?s? (?:note|correction)|author correction|corrigendum|errat(?:um|a)|correction(?: to|:)|retraction(?: note|:| of)|editorial(?:[: .]|$)|guest editorial|editor.s (?:note|choice|summary)|table of contents|front (?:cover|matter)|back (?:cover|matter)|issue information|masthead|in memoriam|acknowledg(?:e)?ment to reviewers|erratum|addendum[: ]|contents of volume|list of reviewers|about the cover|call for papers|index to volume|cover (?:image|artwork)|message from the|introduction to (?:the |this )?special issue)",
    re.I,
)
EXCLUDED_TYPES = {
    "editorial",
    "news",
    "comment",
    "published erratum",
    "retracted publication",
    "retraction of publication",
    "biography",
    "interview",
    "congress",
    "historical article",
}
REVIEW = re.compile(
    r"^(?:a |an )?(?:systematic |comprehensive |critical )?(?:survey|review|meta-analysis) (?:of|on)|\b(?:a (?:systematic |comprehensive )?(?:review|survey)|systematic review and meta-analysis)\b",
    re.I,
)
# A topic has to describe the contribution, rather than routine image processing or statistics.
AI = re.compile(
    r"\b(?:robot(?:s|ic|ics|ically)?|exoskeletons?|robot[- ]assisted|embodied (?:intelligence|agents?|ai)|machine learning|deep [-a-z ]{0,24}learning|reinforcement learning|artificial intelligence|neural networks?|foundation models?|large language models?|vision.language (?:models?|action)|machine intelligence|computer vision|generative (?:ai|models?|adversarial)|neural operators?|graph neural|self.supervised learning|neuromorphic|brain.machine interface|brain.computer interface|autonomous (?:vehicles?|driving|navigation|agents?|robots?)|human.machine (?:interaction|interfaces?)|transformer.based|diffusion models?|self.driving|tactile sensing|deep neural|neural decoding|prosthetic (?:hands?|limbs?)|alphafold|generative pre.training)\b",
    re.I,
)
CONTRIBUTION = re.compile(
    r"\b(?:we |here we |this (?:work|study|paper) |our (?:work|approach|system) )(?:have |also |here |first )?(?:present|develop|introduc|propos|demonstrat|design|train|evaluat|benchmark|validat|build|construct|assess|report|investigat|study|establish|compare|test)\w*",
    re.I,
)
OTHER_MATTER = re.compile(
    r"^(?:call for (?:special.issue proposals|submissions|nominations)|referees for |books? in brief\b|book review\b|books? received\b|reviewers for volume\b|distinguished reviewers\b)",
    re.I,
)
AI_SHORT = re.compile(
    r"\b(?:AI|LLMs?|VLMs?)\b|\b(?i:artificial (?:spiking |sensory )?neurons?)\b"
)
BOOK_REVIEW = re.compile(
    r"\b(?:reviews? (?:of )?(?:the |these |two |three )?books?|in (?:these|their) (?:two )?(?:new )?books|(?:two|both) (?:recent |new )?books (?:offer|examine|discuss|explore))\b",
    re.I,
)


def today():
    return datetime.now(ZoneInfo("Asia/Shanghai")).date()


def sources():
    with REGISTRY.open(encoding="utf-8") as stream:
        return {
            name: dict(
                venue=name,
                issn=issn,
                scope=scope,
                start=int(start),
                official=url,
                series=series,
            )
            for name, issn, scope, start, url, series in csv.reader(
                (line for line in stream if line.strip() and not line.startswith("#")),
                delimiter="\t",
            )
        }


def clean(s):
    return " ".join(html.unescape(STRIP.sub(" ", str(s or ""))).split())


def eligible(scope, title, abstract, types=()):
    terms = {v.lower() for v in types}
    if (
        not title
        or IGNORE.search(title)
        or OTHER_MATTER.search(title)
        or terms & EXCLUDED_TYPES
        or BOOK_REVIEW.search(abstract[:500])
    ):
        return "excluded_type"

    def ai(text):
        return AI.search(text) or AI_SHORT.search(text)

    if scope == "focus" and not ai(title):
        sentences = re.split(r"(?<=[.?!])\s+", abstract)
        method = re.compile(
            r"\b(?:framework|benchmark|training data|dataset|architectur\w*|algorithm|robot|learn\w* model|representation|test suite)\b",
            re.I,
        )
        linked = any(
            CONTRIBUTION.search(s)
            and (
                ai(s)
                or (
                    method.search(s)
                    and any(ai(other) for other in sentences[max(0, i - 1) : i + 2])
                )
            )
            for i, s in enumerate(sentences)
        )
        if not linked:
            return "outside_focus"
    if "review" in terms or "systematic review" in terms or REVIEW.search(title):
        return "review"
    return "research"


SCHEMA = """
create table if not exists records(venue text,doi text,provider text,year integer,payload text not null,
  primary key(venue,doi,provider));
create index if not exists rec_year on records(venue,year);
create table if not exists sync(provider text,venue text,year integer,window text,cursor text,seen integer,
 expected integer,complete integer not null,error text,checked text,primary key(provider,venue,year,window));
"""


def database(folder):
    folder.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(folder / "journals.sqlite", timeout=90)
    db.row_factory = sqlite3.Row
    db.execute("pragma busy_timeout=90000")
    return db


def doi_value(s):
    value = str(s or "").strip().lower()
    return value if re.fullmatch(r"10\.\d{4,9}/[^\s]+", value) else ""


def cr_year(item):
    for key in ("published-print", "issued", "published-online"):
        values = item.get(key, {}).get("date-parts", [[]])[0]
        if values:
            return int(values[0])
    return 0


def from_cross(item, source):
    doi = doi_value(item.get("DOI"))
    title = clean(next(iter(item.get("title") or []), ""))
    authors = [
        " ".join(filter(None, [a.get("given"), a.get("family")])) or a.get("name", "")
        for a in item.get("author", [])
    ]
    body = clean(item.get("abstract"))
    kind = eligible(source["scope"], title, body)
    landing = (item.get("resource") or {}).get("primary", {}).get("URL", "")
    if "/news/" in urlsplit(landing).path or (
        source["venue"] == "Nature" and doi.startswith("10.1038/d41586-")
    ):
        kind = "excluded_type"
    if any(
        str(u.get("type", "")).lower() in {"retraction", "correction", "erratum"}
        for u in item.get("update-to", [])
    ):
        kind = "excluded_type"
    return dict(
        venue=source["venue"],
        year=cr_year(item),
        title=title,
        authors="; ".join(filter(None, authors)),
        abstract=body,
        doi=doi,
        url="https://doi.org/" + doi if doi else "",
        open_url="",
        kind=kind,
        source_id=doi,
        source_name="Crossref",
        source_url=source["official"],
    )


def from_epmc(item, source):
    doi = doi_value(item.get("doi"))
    title = clean(item.get("title")).rstrip(".")
    body = clean(item.get("abstractText"))
    types = item.get("pubTypeList", {}).get("pubType", [])
    oa = next(
        (
            i["url"]
            for i in item.get("fullTextUrlList", {}).get("fullTextUrl", [])
            if i.get("availabilityCode") in ("OA", "F")
            and i.get("documentStyle", "").lower() == "pdf"
            and i.get("url", "").startswith("https://")
        ),
        "",
    )
    authors = [
        clean(a.get("fullName") or a.get("collectiveName"))
        for a in item.get("authorList", {}).get("author", [])
    ]
    pmcid = item.get("pmcid") or ""
    if pmcid and item.get("isOpenAccess") == "Y" and item.get("hasPDF") == "Y":
        oa = "https://europepmc.org/articles/" + pmcid + "?pdf=render"
    elif re.search(r"moesm\d|supplement(?:al|ary)?|suppinfo", urlsplit(oa).path, re.I):
        oa = ""
    return dict(
        venue=source["venue"],
        year=int(item.get("pubYear") or 0),
        title=title,
        authors="; ".join(filter(None, authors)) or item.get("authorString", ""),
        abstract=body,
        doi=doi,
        url="https://doi.org/" + doi
        if doi
        else "https://europepmc.org/article/" + item["source"] + "/" + item["id"],
        open_url=oa,
        kind=eligible(source["scope"], title, body, types),
        publication_types=types,
        source_id=doi or item["source"] + ":" + item["id"],
        source_name="Europe PMC",
        source_url=source["official"],
    )


_gate = threading.Lock()
_next = {}


def fetch(session, url, params):
    host = urlsplit(url).hostname
    for attempt in range(5):
        with _gate:
            scheduled = max(time.monotonic(), _next.get(host, 0))
            _next[host] = scheduled + (1.05 if host == "api.crossref.org" else 0.45)
        time.sleep(max(0, scheduled - time.monotonic()))
        try:
            r = session.get(url, params=params, timeout=(15, 90))
            if r.status_code not in {429, 500, 502, 503, 504}:
                r.raise_for_status()
                return r.json()
            wait = r.headers.get("Retry-After", "")
            try:
                delay = float(wait)
            except ValueError:
                try:
                    delay = parsedate_to_datetime(wait).timestamp() - time.time()
                except (TypeError, ValueError):
                    delay = 2 ** (attempt + 1)
            with _gate:
                _next[host] = max(_next[host], time.monotonic() + max(1, delay))
            if delay > 240:
                raise RuntimeError(
                    f"{host} HTTP {r.status_code}, retry after {int(delay)}s"
                )
        except (
            requests.Timeout,
            requests.ConnectionError,
            requests.exceptions.JSONDecodeError,
        ):
            if attempt == 4:
                raise
            time.sleep(2**attempt)
    raise RuntimeError(f"{host} did not return a complete metadata page")


def sync_one(
    folder,
    provider,
    src,
    year,
    start,
    end,
    since,
    refresh=False,
    checkpoint=None,
    index_end=None,
):
    # Publication years are stable checkpoints; an incremental query also fixes its index-date cutoff.
    index_end = index_end or today().isoformat()
    window = checkpoint or ((since + ".." + index_end) if since else "backfill:" + end)
    key = (provider, src["venue"], year, window)
    with closing(database(folder)) as db, requests.Session() as session:
        session.headers["User-Agent"] = UA
        state = db.execute(
            "select * from sync where provider=? and venue=? and year=? and window=?",
            key,
        ).fetchone()
        if state and state["complete"] and not refresh:
            return
        cursor, seen, expected = (
            (state["cursor"], state["seen"], state["expected"])
            if state and not state["complete"]
            else ("*", 0, 0)
        )

        def save(done, err=""):
            db.execute(
                "insert or replace into sync values(?,?,?,?,?,?,?,?,?,?)",
                (*key, cursor, seen, expected, int(done), err, now()),
            )

        try:
            while True:
                if provider == "Crossref":
                    filters = f"from-pub-date:{start},until-pub-date:{end},type:journal-article"
                    if since:
                        filters += (
                            f",from-index-date:{since},until-index-date:{index_end}"
                        )
                    url = CROSS.format(src["issn"])
                    params = dict(
                        filter=filters, rows=500, select=FIELDS, cursor=cursor
                    )
                    if os.environ.get("CROSSREF_MAILTO"):
                        params["mailto"] = os.environ["CROSSREF_MAILTO"]
                    result = fetch(session, url, params)["message"]
                    items = result["items"]
                    expected = result["total-results"]
                    nxt = result.get("next-cursor")
                    rows = [from_cross(i, src) for i in items]
                else:
                    q = f"ISSN:{src['issn']} AND FIRST_PDATE:[{start} TO {end}]"
                    if since:
                        q += f" AND UPDATE_DATE:[{since} TO {index_end}]"
                    result = fetch(
                        session,
                        PMC,
                        dict(
                            query=q,
                            resultType="core",
                            pageSize=400,
                            format="json",
                            cursorMark=cursor,
                        ),
                    )
                    items = result.get("resultList", {}).get("result", [])
                    expected = int(result["hitCount"])
                    nxt = result.get("nextCursorMark")
                    rows = [from_epmc(i, src) for i in items]
                seen += len(items)
                done = seen >= expected or not items
                if not done and not nxt:
                    raise ValueError("missing continuation for nonempty year")
                if not items and seen < expected:
                    raise ValueError("short metadata page count")
                cursor = nxt or cursor
                with db:
                    db.executemany(
                        "insert or replace into records values(?,?,?,?,?)",
                        [
                            (
                                src["venue"],
                                r["source_id"],
                                provider,
                                r["year"],
                                json.dumps(r, ensure_ascii=False),
                            )
                            for r in rows
                            if r["source_id"]
                        ],
                    )
                    save(done)
                if done:
                    return
        except Exception as e:
            # Crossref cursors expire after an interruption. Restart that bounded year on the next pass.
            message = f"{type(e).__name__}: {str(e).split('?')[0][:180]}"
            if (
                isinstance(e, requests.HTTPError)
                and e.response is not None
                and e.response.status_code == 400
                and cursor != "*"
            ) or "short metadata page count" in str(e):
                cursor, seen = "*", 0
            with db:
                save(False, message)
            print("journal pending", provider, src["venue"], year, message, flush=True)


def repair_year(folder, provider, src, year, end):
    limit = date.fromisoformat(end)
    parts = []
    for month in range(1, limit.month + 1):
        start = date(year, month, 1).isoformat()
        stop = min(
            limit, date(year, month, calendar.monthrange(year, month)[1])
        ).isoformat()
        checkpoint = "part:" + start + ".." + stop
        sync_one(folder, provider, src, year, start, stop, "", checkpoint=checkpoint)
        parts.append(checkpoint)
    with closing(database(folder)) as db:
        states = [
            db.execute(
                "select * from sync where provider=? and venue=? and year=? and window=?",
                (provider, src["venue"], year, key),
            ).fetchone()
            for key in parts
        ]
        if all(s and s["complete"] for s in states):
            with db:
                db.execute(
                    """update sync set cursor='',seen=?,expected=?,complete=1,error='',checked=?
                    where provider=? and venue=? and year=? and window=?""",
                    (
                        sum(s["seen"] for s in states),
                        sum(s["expected"] for s in states),
                        now(),
                        provider,
                        src["venue"],
                        year,
                        "backfill:" + end,
                    ),
                )


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--folder", type=Path, default=HOME)
    p.add_argument("--source", action="append", default=[])
    p.add_argument("--provider", choices=("Crossref", "Europe PMC"), default="Crossref")
    p.add_argument("--start-year", type=int, default=2017)
    p.add_argument("--end", default=today().isoformat())
    p.add_argument("--since", default="")
    p.add_argument("--workers", type=int, default=3)
    p.add_argument("--refresh", action="store_true")
    a = p.parse_args(argv)
    until = date.fromisoformat(a.end)
    registry = sources()
    selected = [registry[k] for k in a.source] if a.source else list(registry.values())
    if a.provider == "Crossref":
        selected = [s for s in selected if s["venue"] != "TMLR"]
    if a.provider == "Europe PMC" and not a.source:
        selected = [
            s
            for s in selected
            if s["scope"] == "focus"
            or s["venue"]
            in (
                "Science Robotics",
                "Nature Machine Intelligence",
                "npj Robotics",
                "Science Bulletin",
                "Nature Geoscience",
                "AGU-GRL",
            )
        ]
    with closing(database(a.folder)) as db:
        db.execute("pragma journal_mode=WAL")
        db.executescript(SCHEMA)
    jobs = []
    for year in range(until.year, a.start_year - 1, -1):
        for src in selected:
            if year < src["start"]:
                continue
            end = min(date(year, 12, 31), until).isoformat()
            jobs.append(
                (
                    a.folder,
                    a.provider,
                    src,
                    year,
                    f"{year}-01-01",
                    end,
                    a.since,
                    a.refresh,
                    None,
                    a.end,
                )
            )
    with ThreadPoolExecutor(max_workers=a.workers) as pool:
        list(pool.map(lambda args: sync_one(*args), jobs))
    with closing(database(a.folder)) as db:
        print(
            a.provider,
            dict(
                db.execute(
                    "select complete,count(*) from sync where provider=? group by complete",
                    (a.provider,),
                )
            ),
            flush=True,
        )


if __name__ == "__main__":
    main()
