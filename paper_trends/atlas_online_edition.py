"""Merge online bibliographies into an isolated edition of the published topic atlas."""

from __future__ import annotations

import argparse
import collections
import csv
import hashlib
import itertools
import json
import os
import re
import shutil
import sqlite3
import tempfile
from contextlib import closing
from pathlib import Path
from urllib.parse import parse_qsl, unquote, urlencode, urlsplit

import numpy as np

from .atlas_journals import HOME, clean, doi_value, eligible, sources, today
from .atlas_store import ATLAS
from .catalog import arxiv_id, canonical_venue
from .atlas_topics import (
    ALGORITHM,
    Lexicon,
    TAXONOMY,
    excerpt,
    node_id,
    read_taxonomy,
    terms,
)
from .common import (
    DAILY_DB,
    PAPER_ROOT,
    ROOT,
    digest,
    normal_key,
    now,
    open_readonly,
    read_json,
    write_json,
)
from .models import Embeddings, model_configuration


def authors(value):
    if isinstance(value, str):
        try:
            parsed = json.loads(value)
            if isinstance(parsed, list):
                value = parsed
        except ValueError:
            pass
    if isinstance(value, list):
        return [
            s
            for item in value
            if (s := clean(item.get("name", "") if isinstance(item, dict) else item))
        ]
    return [s.strip() for s in str(value or "").split(";") if s.strip()]


def normalized_doi(row):
    raw = doi_value(row.get("doi"))
    if raw:
        return raw
    u = urlsplit(row.get("url") or "")
    return (
        doi_value(unquote(u.path.lstrip("/")))
        if u.hostname in ("doi.org", "dx.doi.org")
        else ""
    )


def linksame(url):
    if not url:
        return ""
    u = urlsplit(url)
    if not u.hostname:
        return ""
    host = u.hostname.lower().removeprefix("www.")
    path = unquote(u.path).rstrip("/")
    keys = {"id", "arnumber", "article", "articleid", "pii", "doi", "number"}
    query = urlencode(
        sorted((k.lower(), v) for k, v in parse_qsl(u.query) if k.lower() in keys)
    )
    if not path or (path.endswith((".php", ".jsp", ".aspx")) and not query):
        return ""
    return host + path + ("?" + query if query else "")


def year_range(s, start=2017):
    return range(max(start, s["start"]), today().year + 1)


def journal_rows(folder):
    registry = sources()
    review_path = ROOT / "assets/atlas-reviewed-journals.tsv"
    with review_path.open(encoding="utf-8") as stream:
        reviewed = {r["doi"].lower(): r for r in csv.DictReader(stream, delimiter="\t")}
    dbpath = folder / "journals.sqlite"
    if not dbpath.exists():
        return
    with closing(open_readonly(dbpath)) as db:
        ordered = db.execute(
            "select venue,doi,provider,payload from records order by venue,doi,provider"
        )
        for (venue, _), group in itertools.groupby(
            ordered, lambda r: (r["venue"], r["doi"])
        ):
            if venue not in registry:
                continue
            rows = {r["provider"]: json.loads(r["payload"]) for r in group}
            official = rows.get("Publisher TOC", {})
            pmc = rows.get("Europe PMC", {})
            cross = rows.get("Crossref", {})
            base = dict(cross or pmc or official or rows.get("DBLP", {}))
            if not base:
                continue
            # Issue year wins over online-first when it is known.
            base["year"] = (official or rows.get("DBLP") or cross or pmc)["year"]
            base["title"] = next(
                (r["title"] for r in (official, cross, pmc, base) if r.get("title")), ""
            )
            base["abstract"] = max(
                (r.get("abstract", "") for r in rows.values()), key=len, default=""
            )
            base["authors"] = max(
                (r.get("authors", "") for r in rows.values()), key=len, default=""
            )
            base["open_url"] = next(
                (
                    r["open_url"]
                    for r in (official, pmc, rows.get("DBLP", {}))
                    if r.get("open_url")
                ),
                "",
            )
            base["url"] = next(
                (r["url"] for r in (official, base, pmc) if r.get("url")), ""
            )
            base["source_name"] = " + ".join(sorted(rows))
            d = registry[venue]
            kind = eligible(
                d["scope"],
                base["title"],
                base["abstract"] or official.get("description", ""),
                pmc.get("publication_types", []),
            )
            news_doi = venue == "Nature" and normalized_doi(base).startswith(
                "10.1038/d41586-"
            )
            if (
                news_doi
                or official.get("publisher_type") == "excluded_type"
                or (
                    not official.get("publisher_type")
                    and "excluded_type" in (pmc.get("kind"), cross.get("kind"))
                )
            ):
                kind = "excluded_type"
            if kind not in ("excluded_type", "outside_focus") and (
                official.get("publisher_type") == "review"
                or pmc.get("kind") == "review"
            ):
                kind = "review"
            correction = reviewed.get(normalized_doi(base))
            if correction and correction["venue"] == venue:
                kind = (
                    correction["kind"]
                    if correction["decision"] == "include"
                    else "excluded_type"
                )
                base["source_name"] += " + 出版页复核"
            base.update(kind=kind, source_url=d["official"])
            if d["start"] <= base["year"] <= today().year:
                yield base


def all_rows(folder):
    yield from journal_rows(folder)
    for path in sorted((folder / "conferences/records").glob("*.jsonl")):
        with path.open(encoding="utf-8") as f:
            for line in f:
                if line.strip():
                    yield json.loads(line)
    yield from daily_additions(baseline(folder))


def daily_additions(base):
    if not DAILY_DB.exists():
        return
    with closing(open_readonly(base / "atlas.sqlite")) as old:
        known = {
            arxiv_id(r[0])
            for r in old.execute("select arxiv from papers where arxiv<>''")
        }
        known.update(
            arxiv_id(r[0].partition("/")[0])
            for r in old.execute(
                "select source_id from sources where source='每日更新'"
            )
        )
    root = (PAPER_ROOT / "daily update").resolve()
    with closing(open_readonly(DAILY_DB)) as db:
        files = collections.defaultdict(list)
        for key, raw, sha in db.execute(
            "select id,path,sha256 from downloads where coalesce(path,'')<>''"
        ):
            loc = (root / raw).resolve()
            if loc.is_relative_to(root) and loc.is_file():
                files[key].append((str(loc), sha or ""))
        for key, meta in db.execute("select id,metadata from papers order by id"):
            ident = arxiv_id(key)
            if ident in known:
                continue
            record = json.loads(meta)
            raw_year = record.get("year") or str(record.get("published") or "")[:4]
            if not str(raw_year).isdigit() or not record.get("title"):
                continue
            v = record.get("venue") or record.get("journal") or ""
            if isinstance(v, dict):
                v = v.get("display_name") or v.get("name") or ""
            venue = (
                canonical_venue(v)
                if v and v.lower() not in ("arxiv", "arxiv.org")
                else "预印本"
            )
            yield dict(
                venue=venue,
                year=int(raw_year),
                title=record["title"],
                abstract=record.get("abstract") or "",
                authors=record.get("authors") or [],
                arxiv=ident,
                doi=record.get("doi") or "",
                url="https://arxiv.org/abs/" + ident,
                open_url="https://arxiv.org/pdf/" + ident,
                kind="research",
                source_name="每日更新",
                source_id=ident,
                local_files=files[key],
            )


class Identity:
    def __init__(self):
        self.by_doi = {}
        self.by_url = {}
        self.by_arxiv = {}
        self.by_title = collections.defaultdict(list)
        self.info = {}

    def add(self, id, r):
        doi = normalized_doi(r)
        url = linksame(r.get("url"))
        title = normal_key(r["title"])
        if doi:
            self.by_doi.setdefault(doi, id)
        if url:
            self.by_url.setdefault(url, id)
        if r.get("arxiv"):
            self.by_arxiv.setdefault(arxiv_id(r["arxiv"]), id)
        if id not in self.by_title[title]:
            self.by_title[title].append(id)
        public = urlsplit(r.get("url") or "")
        forum = (
            dict(parse_qsl(public.query)).get("id", "")
            if public.hostname == "openreview.net"
            else ""
        )
        prior = self.info.get(id, ("", 0, "", [], ""))
        self.info[id] = (
            r["venue"],
            int(r["year"]),
            doi or prior[2],
            authors(r.get("authors", []))[:1] or prior[3],
            forum or prior[4],
        )

    def lookup(self, r):
        doi = normalized_doi(r)
        url = linksame(r.get("url"))
        if doi and doi in self.by_doi:
            return self.by_doi[doi]
        if r.get("arxiv") and arxiv_id(r["arxiv"]) in self.by_arxiv:
            return self.by_arxiv[arxiv_id(r["arxiv"])]
        if url and url in self.by_url:
            hit = self.by_url[url]
            prior = self.info[hit][2]
            if not (doi and prior and doi != prior):
                return hit
        title = normal_key(r["title"])
        if len(title) < 14:
            return None
        same = []
        public = urlsplit(r.get("url") or "")
        forum = (
            dict(parse_qsl(public.query)).get("id", "")
            if public.hostname == "openreview.net"
            else ""
        )
        new = authors(r.get("authors", []))
        for hit in self.by_title.get(title, ()):
            venue, year, prior, old_authors, old_forum = self.info[hit]
            if prior and doi and prior != doi:
                continue
            if old_forum and forum and old_forum != forum:
                continue
            if abs(year - int(r["year"])) > 2:
                continue
            if old_authors and new:
                a = set(re.findall(r"[^\W\d_]{2,}", old_authors[0].casefold()))
                b = set(re.findall(r"[^\W\d_]{2,}", new[0].casefold()))
                if a and b and not a.intersection(b):
                    continue
            if venue == r["venue"]:
                same.append(hit)
            elif venue in ("预印本", "出处待核") or r["venue"] == "预印本":
                if old_authors and new:
                    a = set(re.findall(r"\w{2,}", old_authors[0].casefold()))
                    b = set(re.findall(r"\w{2,}", new[0].casefold()))
                    if a & b:
                        same.append(hit)
        return same[0] if len(same) == 1 else None


def baseline(folder):
    pointer = folder / "baseline.json"
    if pointer.exists():
        return ATLAS / read_json(pointer)["generation"]
    current = read_json(ATLAS / "current.json")["generation"]
    write_json(pointer, {"generation": current})
    return ATLAS / current


def advance_native_baseline(folder):
    """Adopt a newer, compatible native inventory without losing existing local paper IDs."""
    old = baseline(folder)
    new = ATLAS / read_json(ATLAS / "current.json")["generation"]
    if new == old:
        return
    manifest = read_json(new / "manifest.json")
    prior = read_json(old / "manifest.json")
    if (
        manifest["taxonomy"]["version"] != prior["taxonomy"]["version"]
        or manifest["total"] < prior["total"]
    ):
        return
    with closing(open_readonly(new / "atlas.sqlite")) as db:
        db.execute(
            "attach database ? as previous",
            ((old / "atlas.sqlite").resolve().as_uri() + "?mode=ro",),
        )
        if db.execute(
            "select 1 from previous.papers a where not exists(select 1 from papers b where b.id=a.id) limit 1"
        ).fetchone():
            return
    write_json(
        folder / "baseline.json",
        {"generation": new.name, "previous": old.name, "updated": now()},
    )


def prepare(folder):
    folder.mkdir(parents=True, exist_ok=True)
    base = baseline(folder)
    outfolder = Path(tempfile.mkdtemp(prefix="merge-", dir=folder))
    out = outfolder / "candidates.sqlite"
    write_json(outfolder / "base.json", {"generation": base.name})
    from .atlas_online_snapshot import freeze_coverage

    freeze_coverage(folder, outfolder)
    audit = collections.defaultdict(collections.Counter)
    with (
        closing(open_readonly(base / "atlas.sqlite")) as orig,
        closing(sqlite3.connect(out)) as db,
    ):
        db.row_factory = sqlite3.Row
        db.executescript("""pragma journal_mode=off;create table selected(id text primary key,base integer,
           reclass integer,sig text,payload text);create index selected_sig on selected(sig);
           create table seen(venue text,year integer,id text,primary key(venue,year,id));
           create table linked(id text,source text,source_id text,primary key(id,source,source_id));
           create table local_files(path text primary key,id text,sha text);""")
        identity = Identity()
        for r in orig.execute(
            "select id,title,year,venue,authors,url,doi,arxiv from papers"
        ):
            identity.add(r["id"], dict(r))
        for r in all_rows(folder):
            venue = r["venue"]
            year = int(r["year"])
            tally = audit[venue, year]
            tally["observations"] += 1
            kind = r.get("kind") or "research"
            if kind not in ("review", "research"):
                tally[kind] += 1
                continue
            title = clean(r.get("title"))
            r["title"] = title
            if not title:
                tally["empty_title"] += 1
                continue
            r["doi"] = normalized_doi(r)
            hit = identity.lookup(r)
            row = (
                db.execute("select * from selected where id=?", (hit,)).fetchone()
                if hit
                else None
            )
            old = (
                orig.execute("select * from papers where id=?", (hit,)).fetchone()
                if hit and not row
                else None
            )
            ident = (
                hit
                or "M"
                + hashlib.sha256(
                    (
                        r["doi"]
                        or venue
                        + "\n"
                        + str(year)
                        + "\n"
                        + normal_key(title)
                        + "\n"
                        + str(r.get("source_id", ""))
                    ).encode()
                ).hexdigest()[:24]
            )
            db.executemany(
                "insert or ignore into local_files values(?,?,?)",
                ((path, ident, sha) for path, sha in r.get("local_files", [])),
            )
            was_base = bool(row["base"]) if row else bool(old)
            previous = json.loads(row["payload"]) if row else dict(old) if old else {}
            body = previous.get("abstract") or ""
            has_new_abstract = bool(r.get("abstract")) and (
                not body or previous.get("text_kind") in ("title", "front")
            )
            if has_new_abstract:
                body = clean(r["abstract"])
            fields = {
                k: previous.get(k) or r.get(k, "")
                for k in ("title", "url", "doi", "arxiv", "open_url", "track")
            }
            if not previous or previous.get("venue") in ("预印本", "出处待核"):
                fields.update(venue=venue, year=year, url=r.get("url") or fields["url"])
            else:
                fields.update(venue=previous["venue"], year=previous["year"])
                if previous["venue"] == venue:
                    fields.update(
                        year=year,
                        url=r.get("url") or fields["url"],
                        track=r.get("track") or fields["track"],
                    )
            # T-RO / RA-L papers presented at a meeting retain their journal attribution.
            if r["doi"] and (
                r["doi"].startswith("10.1109/lra.")
                and venue == "RA-L"
                or r["doi"].startswith("10.1109/tro.")
                and venue == "IEEE T-RO"
            ):
                fields.update(venue=venue, year=year, url=r.get("url") or fields["url"])
            author_list = authors(previous.get("authors")) or authors(r.get("authors"))
            source_name = r.get("source_name") or "官方论文集"
            provenance = set(
                filter(None, (previous.get("evidence_source") or "").split(" + "))
            )
            provenance.update(source_name.split(" + "))
            typ = (
                "review"
                if "review" in (previous.get("article_kind"), kind)
                else "research"
            )
            fields.update(
                id=ident,
                abstract=body,
                authors=json.dumps(author_list, ensure_ascii=False),
                article_kind=typ,
                text_kind="abstract"
                if has_new_abstract
                else previous.get("text_kind") or ("abstract" if body else "title"),
                evidence_source=" + ".join(sorted(provenance)),
                scope_status=r.get("scope_status")
                or previous.get("scope_status")
                or "online_bibliography",
            )
            reclass = bool(row["reclass"] if row else not was_base) or has_new_abstract
            sig = (
                digest([fields["title"], fields["abstract"], fields["text_kind"]])
                if reclass
                else ""
            )
            db.execute(
                "insert or replace into selected values(?,?,?,?,?)",
                (
                    ident,
                    int(was_base),
                    int(reclass),
                    sig,
                    json.dumps(fields, ensure_ascii=False),
                ),
            )
            db.execute(
                "insert or ignore into linked values(?,?,?)",
                (
                    ident,
                    source_name,
                    str(r.get("source_id") or r["doi"] or r.get("url") or ident),
                ),
            )
            new = db.execute(
                "insert or ignore into seen values(?,?,?)", (venue, year, ident)
            ).rowcount
            if new:
                tally["existing" if was_base else "added"] += 1
            else:
                tally["duplicate"] += 1
            identity.add(ident, fields)
        db.commit()
    write_json(
        outfolder / "audit.json",
        [dict(venue=v, year=y, **nums) for (v, y), nums in sorted(audit.items())],
    )
    write_json(
        folder / "prepared.json",
        {"path": str(outfolder), "base": base.name, "checked": now()},
    )
    print("Prepared", outfolder, flush=True)
    return outfolder


def frozen_classifier(folder, base=None):
    taxonomy = read_json((base or baseline(folder)) / "taxonomy.json")
    # Stable leaf IDs retain their original path even after display-name changes.
    known = {
        node_id(r[:3]): r
        for file in (
            TAXONOMY,
            TAXONOMY.with_name("atlas-supplement.tsv"),
            TAXONOMY.with_name("atlas-reviewed-discoveries.tsv"),
        )
        for r in read_taxonomy(file)
    }
    rows = [known[i] for i in taxonomy["leaf_ids"]]
    rev = model_configuration()["embedding_revision"]
    fitted = ATLAS / ("grounded-" + digest(["grounded-2", rows, rev])[:20] + ".npz")
    with np.load(fitted) as f:
        matrix = f["prototypes"]
    version = digest(
        [
            ALGORITHM,
            taxonomy["version"],
            rev,
            hashlib.sha256(matrix.tobytes()).hexdigest(),
        ]
    )
    return rows, taxonomy["leaf_ids"], matrix, version


def labels_db(folder):
    c = sqlite3.connect(folder / "online-labels.sqlite", timeout=90)
    c.execute("pragma journal_mode=WAL")
    c.execute("""create table if not exists labels(version text,sig text,leaf text,signal text,evidence text,
              score real,margin real,tags text,vector blob,primary key(version,sig))""")
    return c


def embed(folder, staged):
    base_info = staged / "base.json"
    base = (
        ATLAS / read_json(base_info)["generation"]
        if base_info.exists()
        else baseline(folder)
    )
    rows, ids, probes, version = frozen_classifier(folder, base)
    lex = Lexicon(rows)
    enc = Embeddings()
    with (
        closing(open_readonly(staged / "candidates.sqlite")) as src,
        closing(labels_db(folder)) as dest,
    ):
        done = {
            r[0]
            for r in dest.execute("select sig from labels where version=?", (version,))
        }
        todo = src.execute(
            "select sig,payload from selected where reclass=1 order by length(payload)"
        )

        def missing():
            for sig, raw in todo:
                if sig not in done:
                    done.add(sig)
                    yield sig, json.loads(raw)

        stream = missing()
        n = 0
        while batch := list(itertools.islice(stream, 192)):
            bodies = [p["title"] + "\n" + p["abstract"] for _, p in batch]
            values = enc.encode(bodies)
            scores = values @ probes.T
            additions = []
            for (sig, p), vec, s in zip(batch, values, scores, strict=True):
                th, ah = lex.adjust(s, p["title"], p["abstract"])
                i = int(s.argmax())
                gap = float(s[i] - np.partition(s, -2)[-2])
                strength = float(s[i])
                signal = (
                    "较弱"
                    if p["text_kind"] == "title" or gap < 0.015
                    else "明确"
                    if gap >= 0.065
                    else "一般"
                )
                names = {rows[i][0]}
                tags = []
                for j in sorted(set(th) | set(ah), key=lambda k: -s[k]):
                    if rows[j][0] not in names and s[j] >= strength - 0.10:
                        names.add(rows[j][0])
                        tags.append(ids[j])
                        if len(tags) == 2:
                            break
                additions.append(
                    (
                        version,
                        sig,
                        ids[i],
                        signal,
                        excerpt(p, rows[i][3]),
                        strength,
                        gap,
                        json.dumps(tags),
                        vec.astype("<f4").tobytes(),
                    )
                )
            with dest:
                dest.executemany(
                    "insert or ignore into labels values(?,?,?,?,?,?,?,?,?)", additions
                )
            n += len(batch)
            if n % 1920 == 0:
                print("Classified", n, flush=True)
    print("New classifications", n, flush=True)
    return version


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("action", choices=("prepare", "classify", "materialize"))
    p.add_argument("--folder", type=Path, default=HOME)
    p.add_argument("--stage", type=Path)
    a = p.parse_args()
    if a.action == "prepare":
        prepare(a.folder)
    else:
        stage = a.stage or Path(read_json(a.folder / "prepared.json")["path"])
        if a.action == "classify":
            embed(a.folder, stage)
        else:
            from .atlas_online_snapshot import materialize

            materialize(a.folder, stage)
