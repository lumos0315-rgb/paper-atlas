"""Reconcile publication records and physical files, retaining every source identity."""

from __future__ import annotations

import collections
import csv
import hashlib
import json
import os
import re
import sqlite3
from contextlib import closing
from pathlib import Path

from pypdf import PdfReader
from pypdf.errors import PyPdfError

from .catalog import arxiv_id, canonical_venue, first_author, normalize_doi
from .common import (
    ARCHIVE_DB,
    CATALOG_DB,
    DAILY_DB,
    PAPER_ROOT,
    normal_key,
    one_line,
    open_readonly,
)

VENUES = {
    "transactions on machine learning research": "TMLR",
    "arxiv cornell university": "预印本",
    "proceedings of the acm on software engineering": "PACMSE",
    "ieee transactions on neural networks and learning systems": "IEEE TNNLS",
    "2022 international conference on robotics and automation icra": "ICRA",
}
PAPER_FIELDS = (
    "id",
    "title",
    "abstract",
    "year",
    "venue",
    "authors",
    "url",
    "doi",
    "arxiv",
    "pdf",
    "text_kind",
    "catalog_key",
    "index_hash",
    "scope_status",
    "track",
)


def venue_label(value):
    text = one_line(value)
    if text.lower().startswith("arxiv") or text == "预印本":
        return "预印本"
    key = re.sub(r"[^\w]+", " ", text.lower()).strip()
    return VENUES.get(key, canonical_venue(text)) or "出处待核"


def publication_rank(venue):
    return 0 if venue == "出处待核" else 1 if venue == "预印本" else 2


def doc_identity(value):
    doi = normalize_doi(value)
    return doi if doi.startswith("10.") else ""


def url_identifiers(url):
    doi = re.search(r"(?:doi\.org/|^doi:)(10\.\d{4,9}/[^?#\s]+)", url, re.I)
    ax = re.search(r"arxiv\.org/(?:pdf|abs)/([\w./-]+)", url, re.I)
    return doc_identity(doi.group(1)) if doi else "", arxiv_id(
        ax.group(1).removesuffix(".pdf")
    ) if ax else ""


def paper_paths():
    paths = set()

    def scan(root, skip_hidden):
        for directory, dirs, names in os.walk(root):
            if skip_hidden:
                dirs[:] = [d for d in dirs if not d.startswith(".")]
            for name in names:
                if name.lower().endswith(".pdf"):
                    p = Path(directory, name)
                    if p.is_file() and (
                        not p.is_symlink() or p.resolve().is_relative_to(PAPER_ROOT)
                    ):
                        paths.add(str(p))

    scan(PAPER_ROOT, True)
    scan(PAPER_ROOT / ".state/scholarly-pdfs", False)
    return paths


def pdf_description(path):
    try:
        with open(path, "rb") as stream:
            doc = PdfReader(stream)
            text = "\n".join(
                (doc.pages[i].extract_text() or "")
                for i in range(min(len(doc.pages), 2))
            )[:4500]
            title = one_line((doc.metadata or {}).get("/Title"))
            if len(title) < 8 or title.lower() in ("untitled", "microsoft word"):
                lines = [
                    one_line(line)
                    for line in text.splitlines()
                    if len(one_line(line)) >= 14
                ]
                title = next(
                    (
                        x
                        for x in lines[:12]
                        if not re.search(
                            r"copyright|proceedings|preprint|arxiv|conference", x, re.I
                        )
                    ),
                    "",
                )
            return title, text
    except (OSError, RuntimeError, ValueError, PyPdfError):
        return "", ""


class Inventory:
    def __init__(self, present):
        self.present = present
        self.items = {}
        self.keys = {}
        self.file_ids = {}
        self.aliases = {}
        self.ledger = []
        self.files = {}
        self.editions = {}
        self._author = {}

    def resolve(self, identity):
        seen = []
        while identity in self.aliases:
            seen.append(identity)
            identity = self.aliases[identity]
        for key in seen:
            self.aliases[key] = identity
        return identity

    def register_file(self, path, identity, sha=""):
        if path in self.present:
            self.files[path] = (identity, sha)
            self.file_ids[path] = identity
            if sha:
                self.keys.setdefault(("sha", sha), identity)
            p = self.items[self.resolve(identity)]
            if not p["pdf"]:
                p["pdf"] = path

    @staticmethod
    def enrich(base, other):
        for name in ("title", "authors", "url", "pdf", "doi", "arxiv", "track"):
            if not base[name] and other[name]:
                base[name] = other[name]
        levels = {"title": 0, "front": 1, "abstract": 2}
        if (levels[other["text_kind"]], len(other["abstract"])) > (
            levels[base["text_kind"]],
            len(base["abstract"]),
        ):
            base["abstract"], base["text_kind"] = other["abstract"], other["text_kind"]
            base["catalog_key"], base["index_hash"] = (
                other["catalog_key"],
                other["index_hash"],
            )
        if not base["catalog_key"] and other["catalog_key"]:
            base["catalog_key"], base["index_hash"] = (
                other["catalog_key"],
                other["index_hash"],
            )
        if (
            publication_rank(other["venue"]),
            int(other["scope_status"] == "目录收录"),
        ) > (
            publication_rank(base["venue"]),
            int(base["scope_status"] == "目录收录"),
        ):
            base["year"], base["venue"], base["scope_status"] = (
                other["year"],
                other["venue"],
                other["scope_status"],
            )
        if not base["year"]:
            base["year"] = other["year"]

    def add(self, source, source_id, record, sha=""):
        item = {k: record.get(k) or "" for k in PAPER_FIELDS}
        identifier = item["id"]
        item["title"] = one_line(item["title"])
        item["venue"] = venue_label(item["venue"])
        item["year"] = int(item["year"]) if str(item["year"]).isdigit() else 0
        item["text_kind"] = item["text_kind"] or "title"
        item["pdf"] = item["pdf"] if item["pdf"] in self.present else ""
        item["doi"] = doc_identity(item["doi"])
        title = normal_key(item["title"])
        author = first_author(item["authors"])
        udoi, uax = url_identifiers(item["url"])
        item["doi"], item["arxiv"] = item["doi"] or udoi, arxiv_id(item["arxiv"] or uax)
        tokens = [("id", identifier)]
        for kind, val in (
            ("doi", item["doi"]),
            ("arxiv", item["arxiv"]),
            ("sha", sha),
            ("pdf", item["pdf"]),
        ):
            if val:
                tokens.append((kind, val))
        if title and author:
            tokens.append(("title_author", (title, author)))
        # Full titles unique within an edition also recover preexisting index-only and orphan copies.
        if len(title) >= 24 and item["year"] and publication_rank(item["venue"]) == 2:
            tokens.append(("title_edition", (title, item["year"], item["venue"])))
        candidates = []
        for tok in tokens:
            existing = self.keys.get(tok)
            if existing:
                candidate = self.resolve(existing)
                old = self.items[candidate]
                if (
                    old["doi"]
                    and item["doi"]
                    and old["doi"] != item["doi"]
                    and tok[0] not in ("id", "pdf", "sha")
                ):
                    continue
                if (
                    tok[0] == "title_edition"
                    and author
                    and old["authors"]
                    and author != first_author(old["authors"])
                ):
                    continue
                if candidate not in candidates:
                    candidates.append(candidate)
        if candidates:
            kept = candidates[0]
            base = self.items[kept]
            for other in candidates[1:]:
                if (
                    base["doi"]
                    and self.items[other]["doi"]
                    and base["doi"] != self.items[other]["doi"]
                ):
                    continue
                self.enrich(base, self.items.pop(other))
                self.aliases[other] = kept
            self.enrich(base, item)
        else:
            kept = identifier
            self.items[kept] = item
        for token in tokens:
            self.keys.setdefault(token, kept)
        self.register_file(item["pdf"], kept, sha)
        self.ledger.append((source, str(source_id), kept))
        return kept


def gather(folder, progress):
    present = paper_paths()
    inv = Inventory(present)
    progress("scan", pdf_files=len(present))
    with closing(open_readonly(ARCHIVE_DB)) as db:
        db.execute("begin")
        inv.editions = {
            (venue_label(r["venue"]), r["year"]): r["coverage"]
            for r in db.execute("select * from editions")
        }
        for r in db.execute("select * from papers order by id"):
            folder_name = f"{r['venue']}{r['year']}"
            filename = str(PAPER_ROOT / str(r["year"]) / folder_name / r["filename"])
            # Excluded source rows can still identify real papers; keep them without claiming acceptance.
            official = bool(r["catalogued"] and r["state"] != "excluded")
            inv.add(
                "会议目录",
                r["id"],
                dict(
                    id=f"A{r['id']}",
                    title=r["title"],
                    authors=r["authors"],
                    url=r["landing"] or r["url"],
                    year=r["year"],
                    venue=r["venue"] if official or filename in present else "",
                    pdf=filename,
                    track=r["track"],
                    scope_status="目录收录" if official else "出版范围待核",
                ),
                r["sha256"],
            )
    progress("archive", records=len(inv.items))
    with closing(open_readonly(CATALOG_DB)) as db:
        db.execute("begin")
        files = collections.defaultdict(list)
        for r in db.execute(
            "select path,paper_id,sha256 from files where present=1 and valid=1 order by path"
        ):
            if r["path"] in present:
                files[r["paper_id"]].append((r["path"], r["sha256"]))
        for r in db.execute(
            "select id,title,abstract,substr(front_text,1,4500) as front,authors,venue,year,url,doi,arxiv_id from papers order by id"
        ):
            listing = files.get(r["id"], [])
            old = inv.keys.get(("id", r["id"]))
            if not old and not listing:
                # Linked metadata without a PDF is still a paper in the local catalogue.
                if not one_line(r["title"]):
                    continue
            abstract = r["abstract"] or ""
            rawtext = abstract or r["front"] or ""
            ikey = hashlib.sha256(
                ((r["title"] or "") + "\n" + rawtext).encode()
            ).hexdigest()
            path, sha = listing[0] if listing else ("", "")
            kept = inv.add(
                "全库元数据",
                r["id"],
                dict(
                    id=r["id"],
                    title=r["title"],
                    authors=r["authors"],
                    year=r["year"],
                    venue=r["venue"]
                    if not old or inv.items[inv.resolve(old)]["venue"] != "出处待核"
                    else "",
                    abstract=rawtext,
                    text_kind="abstract"
                    if abstract
                    else "front"
                    if rawtext
                    else "title",
                    doi=r["doi"],
                    arxiv=r["arxiv_id"],
                    url=r["url"],
                    pdf=path,
                    catalog_key=r["id"],
                    index_hash=ikey,
                    scope_status="本库收录",
                ),
                sha,
            )
            for path, sha in listing[1:]:
                inv.register_file(path, kept, sha)
    progress("metadata", records=len(inv.items))
    daily = PAPER_ROOT / "daily update"
    with closing(open_readonly(DAILY_DB)) as db:
        db.execute("begin")
        for r in db.execute(
            "select p.id,p.metadata,d.topic,d.path,d.sha256 from papers p left join downloads d on p.id=d.id order by p.id,d.topic"
        ):
            data = json.loads(r["metadata"])
            pub = data.get("venue") or data.get("journal")
            if isinstance(pub, dict):
                pub = pub.get("display_name") or pub.get("name")
            yr = data.get("year") or (data.get("published") or "")[:4]
            path = str(daily / (r["path"] or ""))
            inv.add(
                "每日更新",
                r["id"] + "/" + (r["topic"] or ""),
                dict(
                    id="X" + arxiv_id(r["id"]),
                    title=data.get("title"),
                    abstract=data.get("abstract"),
                    text_kind="abstract" if data.get("abstract") else "title",
                    authors=json.dumps(data.get("authors") or [], ensure_ascii=False),
                    url=data.get("url"),
                    venue=pub or "预印本",
                    year=yr,
                    pdf=path,
                    arxiv=r["id"],
                    doi=data.get("doi"),
                    scope_status="本库收录",
                ),
                r["sha256"],
            )
    manifest = PAPER_ROOT / "具身智能/收录清单.csv"
    if manifest.is_file():
        with manifest.open(encoding="utf-8-sig", newline="") as f:
            for r in csv.DictReader(f):
                path = r.get("副本位置", "")
                if path not in present:
                    continue
                raw = r["论文编号"]
                source_file = r.get("原始文件", "")
                existing = inv.file_ids.get(source_file)
                yr = r["年份"]
                place = r["会议或期刊"] or re.sub(
                    rf"{re.escape(yr)}$", "", Path(path).parent.name
                )
                kept = inv.add(
                    "专题副本",
                    path,
                    dict(
                        id=existing or raw,
                        title=r["标题"],
                        year=yr,
                        venue=place,
                        pdf=path,
                        scope_status="本库收录",
                    ),
                    r["SHA256"],
                )
                inv.register_file(source_file, kept, r["SHA256"])
    orphan_count = 0
    for path in sorted(present - inv.files.keys()):
        p = Path(path)
        title, body = pdf_description(path)
        yr = next(
            (
                int(part)
                for part in p.relative_to(PAPER_ROOT).parts
                if re.fullmatch(r"(19|20)\d\d", part)
            ),
            0,
        )
        place = (
            re.sub(str(yr) + "$", "", p.parent.name)
            if yr and p.parent.name.endswith(str(yr))
            else ""
        )
        if p.is_relative_to(daily):
            place = "预印本"
        prelim = re.match(r"(\d{4}\.\d{4,5})", p.name)
        h = hashlib.sha256()
        with p.open("rb") as stream:
            for block in iter(lambda: stream.read(2**20), b""):
                h.update(block)
        sha = h.hexdigest()
        inv.add(
            "目录外 PDF",
            path,
            dict(
                id="F" + sha[:21],
                title=title or p.stem.replace("_", " "),
                year=yr,
                venue=place,
                pdf=path,
                abstract=body,
                text_kind="front" if body else "title",
                arxiv=prelim.group(1) if prelim else "",
                scope_status="本库收录",
            ),
            sha,
        )
        orphan_count += 1
    # Fill usable evidence on any physically present papers missed by the older index.
    for p in inv.items.values():
        if p["pdf"] and not p["abstract"]:
            _, body = pdf_description(p["pdf"])
            if len(one_line(body)) >= 80:
                p["abstract"], p["text_kind"] = body, "front"
    dest = folder / "inventory.next"
    with closing(sqlite3.connect(dest)) as c:
        c.executescript(
            "drop table if exists records; drop table if exists sources; drop table if exists files; drop table if exists editions;"
        )
        c.execute(
            "create table records("
            + ",".join(
                k + (" integer" if k == "year" else " text") for k in PAPER_FIELDS
            )
            + ",primary key(id))"
        )
        c.executemany(
            "insert into records values(" + ",".join("?" for _ in PAPER_FIELDS) + ")",
            (tuple(p[k] for k in PAPER_FIELDS) for p in inv.items.values()),
        )
        c.execute("create table sources(source text,source_id text,paper_id text)")
        c.executemany(
            "insert into sources values(?,?,?)",
            ((s, i, inv.resolve(k)) for s, i, k in inv.ledger),
        )
        c.execute("create table files(path text primary key,paper_id text,sha text)")
        c.executemany(
            "insert into files values(?,?,?)",
            ((p, inv.resolve(v[0]), v[1]) for p, v in inv.files.items()),
        )
        c.execute(
            "create table editions(venue text,year integer,coverage text,primary key(venue,year))"
        )
        c.executemany(
            "insert into editions values(?,?,?)",
            ((v, y, t) for (v, y), t in inv.editions.items()),
        )
        c.commit()
    dest.replace(folder / "inventory.sqlite")
    stats = {
        "physical_files": len(present),
        "linked_files": len(inv.files),
        "unique": len(inv.items),
        "source_rows": len(inv.ledger),
        "orphan_pdfs": orphan_count,
        "sources": dict(collections.Counter(s for s, _, _ in inv.ledger)),
    }
    if stats["physical_files"] != stats["linked_files"]:
        raise ValueError("PDF 对账不完整")
    progress("inventory", **stats)
    return stats
