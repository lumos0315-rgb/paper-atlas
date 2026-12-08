"""Restore a versioned public directory to a local, searchable metadata snapshot."""

from __future__ import annotations

import json
import re
import sqlite3
import struct
import time
from collections import Counter
from contextlib import closing
from html.parser import HTMLParser
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from .atlas_bibliography import author_names, doi_value, open_full_text_url, public_url
from .atlas_store import SCHEMA
from .common import write_json

SPACE = "lynchjames0315/paper-atlas"
CATALOG_FIELDS = (
    "generation",
    "updated",
    "total",
    "domains",
    "tasks",
    "leaves",
    "signals",
)


class EditionMeta(HTMLParser):
    def __init__(self):
        super().__init__()
        self.locations = []

    def handle_starttag(self, tag, attrs):
        attributes = dict(attrs)
        if tag == "meta" and attributes.get("name") == "atlas-data-root":
            self.locations.append(attributes.get("content", ""))


def fetch_bytes(url):
    for attempt in range(4):
        try:
            request = Request(
                url, headers={"User-Agent": "PaperAtlas/1.0 catalogue reader"}
            )
            with urlopen(request, timeout=40) as response:
                return response.read()
        except (HTTPError, URLError, TimeoutError) as error:
            status = getattr(error, "code", 503)
            if attempt == 3 or (status != 429 and status < 500):
                raise
            time.sleep(2**attempt)


def hosted_reader(revision=None):
    if revision is None:
        revision = json.loads(
            fetch_bytes("https://huggingface.co/api/spaces/" + SPACE)
        )["sha"]
    if not re.fullmatch("[0-9a-f]{40}", revision):
        raise ValueError("The revision must be a full Hugging Face commit SHA.")
    base = f"https://huggingface.co/spaces/{SPACE}/resolve/{revision}/"
    parser = EditionMeta()
    parser.feed(fetch_bytes(base + "index.html").decode("utf-8"))
    if len(parser.locations) != 1 or not re.fullmatch(
        r"\./data/edition-[0-9]+/", parser.locations[0]
    ):
        raise ValueError("The public Space did not declare a versioned catalogue.")
    data = base + parser.locations[0][2:]
    return lambda name: fetch_bytes(data + name), {"space": SPACE, "revision": revision}


def local_reader(directory):
    location = Path(directory)
    return lambda name: (location / name).read_bytes()


def restore(read, snapshot, provenance):
    snapshot.mkdir()
    catalog = json.loads(read("catalog.json"))
    directory = read("directory.bin")
    total, chunk = catalog["total"], catalog["chunk"]
    if total <= 0 or chunk <= 0 or len(directory) != total * 4:
        raise ValueError(
            "The binary directory disagrees with the published paper count."
        )
    nodes, volumes = catalog["nodes"], catalog["venues"]
    by_id = {n["id"]: n for n in nodes}
    if len(by_id) != len(nodes) or by_id["root"]["level"] != 0:
        raise ValueError("Invalid catalogue taxonomy.")
    paths, rows, leaf_ids = [], [], []
    for leaf in nodes:
        if leaf["level"] != 3:
            continue
        path = [leaf]
        for level in (2, 1, 0):
            parent = by_id[path[-1]["parent"]]
            if parent["level"] != level:
                raise ValueError("Incomplete taxonomy path for " + leaf["id"])
            path.append(parent)
        if path[-1]["id"] != "root":
            raise ValueError("Unreachable taxonomy root.")
        paths.extend((leaf["id"], node["id"]) for node in path)
        rows.append(
            [path[2]["label"], path[1]["label"], leaf["label"], leaf.get("aliases", "")]
        )
        leaf_ids.append(leaf["id"])
    observed = [Counter() for _ in volumes]
    sql = """insert into papers(ordinal,id,title,abstract,venue,year,leaf,url,signal,tags,authors,doi,
             arxiv,open_url,article_kind,evidence_source,text_kind,scope_status,track,pdf,evidence)
             values(?,?,?,'',?,?,?,?,?,?,?,?,'',?,?,?,'title','','','','公开题录')"""
    with closing(sqlite3.connect(snapshot / "atlas.sqlite")) as db, db:
        db.executescript(
            SCHEMA
            + """
            alter table papers add column open_url text;
            alter table papers add column article_kind text;
            alter table papers add column evidence_source text;
            pragma foreign_keys=on;
        """
        )
        db.executemany(
            "insert into nodes values(:id,:parent,:label,:level,:description)", nodes
        )
        db.executemany("insert into paths values(?,?)", paths)
        for offset in range(0, total, chunk):
            batch = json.loads(read(f"papers-{offset // chunk}.json"))
            if len(batch) != min(chunk, total - offset):
                raise ValueError(f"Incorrect paper count in shard {offset // chunk}.")
            records = []
            for i, row in enumerate(batch, offset):
                vol, leaf = struct.unpack_from("<HH", directory, i * 4)
                venue, node = volumes[vol], nodes[leaf]
                (
                    ident,
                    title,
                    landing,
                    signal,
                    tags,
                    authors,
                    doi,
                    oa,
                    kind,
                    source,
                    _,
                ) = row
                if node["level"] != 3 or not title.strip() or not ident:
                    raise ValueError(f"Invalid paper or topic at ordinal {i}.")
                observed[vol][leaf] += 1
                records.append(
                    (
                        i,
                        ident,
                        title,
                        venue["venue"],
                        venue["year"],
                        node["id"],
                        public_url(landing, doi),
                        signal,
                        json.dumps([nodes[k]["id"] for k in tags]),
                        json.dumps(author_names(authors), ensure_ascii=False),
                        doi_value(doi),
                        open_full_text_url(oa),
                        kind,
                        source,
                    )
                )
            db.executemany(sql, records)
        for volume, counts in zip(volumes, observed, strict=True):
            if (
                dict(counts) != dict(volume["leaves"])
                or sum(counts.values()) != volume["count"]
            ):
                raise ValueError(
                    "Published volume and topic counts disagree: " + volume["venue"]
                )
        db.executemany(
            "insert into volumes values(:venue,:year,:count,:coverage)", volumes
        )
        db.execute("""insert into totals select p.venue,p.year,t.node,count(*) from papers p
                      join paths t on t.leaf=p.leaf group by p.venue,p.year,t.node""")
        db.execute("insert into search_fts(search_fts) values('rebuild')")
    for extension in catalog.get("coverage_files", []):
        if extension in ("json", "csv"):
            name = "coverage." + extension
            (snapshot / name).write_bytes(read(name))
    write_json(
        snapshot / "taxonomy.json",
        {"version": catalog["generation"], "rows": rows, "leaf_ids": leaf_ids},
    )
    manifest = {key: catalog[key] for key in CATALOG_FIELDS}
    manifest.update(
        text_kinds={"title": total},
        classified=total,
        volumes=len(volumes),
        unassigned=0,
        provenance=provenance,
        published_classification_text_kinds=catalog["text_kinds"],
    )
    write_json(snapshot / "manifest.json", manifest)
    return manifest
