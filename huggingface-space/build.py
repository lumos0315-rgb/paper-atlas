"""Export the published Paper Atlas snapshot as an independent static Space."""

import argparse
import base64
import ipaddress
import json
import re
import shutil
import sqlite3
import struct
import sys
import tempfile
import unicodedata
from collections import Counter, defaultdict
from contextlib import closing
from pathlib import Path
from urllib.parse import urlsplit

HERE = Path(__file__).resolve().parent
PROJECT = HERE.parent
sys.path.insert(0, str(PROJECT))
from paper_trends.atlas_bibliography import (
    author_names,
    doi_value,
    open_full_text_url,
    public_url,
)

CHUNK = 256
BUCKETS = 32
TOKEN = re.compile(r"[a-z0-9]+|[\u3400-\u9fff]+")
ASSETS = (
    "legacy-study.js",
    "venues.js", "study.js", "abstracts.js", "selection.js", "search-worker.js",
    "index.html",
    "atlas.js",
    "cloud.js",
    "atlas.css",
    "source-view.js",
    "source-view.css",
    "ideas.js",
    "ideas.css",
    "atlas-cjk.woff2",
    "atlas-inter.woff2",
    "vendor/d3.layout.cloud.js",
    "vendor/d3-cloud-LICENSE",
    "vendor/d3-dispatch-LICENSE",
    "vendor/Inter-OFL.txt",
    "vendor/NotoSansCJK-OFL.txt",
)


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def dump(path, obj):
    path.write_text(
        json.dumps(obj, ensure_ascii=False, separators=(",", ":")), encoding="utf-8"
    )


def public_ideas_config(value):
    raw = read(Path(value)) if isinstance(value, (str, Path)) else value
    if raw is None:
        return {"endpoint": ""}
    if not isinstance(raw, dict) or raw.keys() - {"endpoint", "publicKey"}:
        raise ValueError("Ideas configuration may contain only endpoint and publicKey")
    endpoint = raw.get("endpoint")
    if not isinstance(endpoint, str):
        raise ValueError("Missing ideas endpoint")
    if not endpoint and "publicKey" not in raw:
        return {"endpoint": ""}
    p = urlsplit(endpoint)
    host = (p.hostname or "").lower()
    if (
        p.scheme != "https"
        or not host
        or p.username is not None
        or p.password is not None
        or p.query
        or p.fragment
        or not re.fullmatch(r"(?:/[A-Za-z0-9._~-]+)*/?", p.path)
        or re.search(r"[\x00-\x20\x7f\\]", endpoint)
        or any(s in {".", ".."} for s in p.path.split("/"))
    ):
        raise ValueError(
            "Ideas endpoint must be a public HTTPS URL without credentials or query parameters"
        )
    # urlsplit accepts out-of-range/non-numeric ports until .port is read.
    _ = p.port
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        labels = host.split(".")
        if (
            len(labels) < 2
            or not all(
                re.fullmatch(r"[a-z0-9](?:[a-z0-9-]*[a-z0-9])?", s) for s in labels
            )
            or labels[-1]
            in {
                "localhost",
                "local",
                "lan",
                "internal",
                "home",
                "invalid",
                "test",
                "onion",
            }
            or not re.fullmatch(r"[a-z]{2,63}", labels[-1])
        ):
            raise ValueError("Ideas endpoint must use a public host")
    else:
        if not ip.is_global:
            raise ValueError("Ideas endpoint cannot be on a private network")
    result = {"endpoint": endpoint.rstrip("/")}
    if "publicKey" in raw:
        key = raw["publicKey"]
        if (
            not isinstance(key, dict)
            or key.get("kty") != "EC"
            or key.get("crv") != "P-256"
            or "d" in key
        ):
            raise ValueError("Expected a public P-256 JWK")
        for axis in ("x", "y"):
            term = key.get(axis)
            if (
                not isinstance(term, str)
                or not re.fullmatch(r"[A-Za-z0-9_-]{43}", term)
                or len(base64.urlsafe_b64decode(term + "=")) != 32
            ):
                raise ValueError("Invalid public P-256 coordinate")
        result["publicKey"] = {k: key[k] for k in ("kty", "crv", "x", "y")}
    return result


def title_words(title):
    text = "".join(
        ch
        for ch in unicodedata.normalize("NFKD", title).lower()
        if not unicodedata.combining(ch)
    )
    words = set()
    for word in TOKEN.findall(text):
        if ord(word[0]) >= 0x3400:
            words.update(word[i : i + 2] for i in range(max(1, len(word) - 1)))
        elif len(word) >= 2:
            words.add(word)
    return words


def build(snapshot, output, ideas_config=None):
    config = public_ideas_config(ideas_config)
    snapshot = Path(snapshot).resolve()
    output = Path(output)
    manifest = read(snapshot / "manifest.json")
    taxonomy = read(snapshot / "taxonomy.json")
    with closing(
        sqlite3.connect(
            (snapshot / "atlas.sqlite").as_uri() + "?mode=ro&immutable=1", uri=True
        )
    ) as db:
        db.row_factory = sqlite3.Row
        nodes = [
            dict(r)
            for r in db.execute(
                "select id,parent,label,level,description from nodes order by level,id"
            )
        ]
        ids = {n["id"]: i for i, n in enumerate(nodes)}
        paths = {
            n["id"]: ([i] + paths_so_far(n, nodes, ids)) for i, n in enumerate(nodes)
        }
        for key, row in zip(taxonomy["leaf_ids"], taxonomy["rows"], strict=True):
            nodes[ids[key]]["aliases"] = row[3]
        venues = [
            dict(r)
            for r in db.execute(
                "select venue,year,count,coverage from volumes order by venue,year desc"
            )
        ]
        editions = {(v["venue"], v["year"]): i for i, v in enumerate(venues)}
        counts = [Counter() for _ in venues]
        if max(len(venues), len(nodes)) > 65535:
            raise ValueError("Snapshot exceeds the directory format's 16-bit indices")
        data = output / "data"
        data.mkdir()
        index = [defaultdict(list) for _ in range(BUCKETS)]
        stable_ids = []
        chunk = []
        n_papers = 0
        columns = {r["name"] for r in db.execute("pragma table_info(papers)")}
        extended = ", ".join(
            k if k in columns else "''"
            for k in (
                "authors",
                "open_url",
                "article_kind",
                "evidence_source",
                "text_kind",
            )
        )
        with (data / "directory.bin").open("wb") as stream:
            for row in db.execute(f"""select id,title,year,venue,leaf,tags,signal,url,doi,arxiv,{extended}
                                      from papers order by year desc,id"""):
                (
                    ident,
                    title,
                    year,
                    venue,
                    leaf,
                    tags,
                    signal,
                    url,
                    doi,
                    arxiv,
                    authors,
                    oa,
                    kind,
                    source,
                    evidence,
                ) = row
                stable_ids.append(ident)
                vol = editions[venue, year]
                counts[vol].update(paths[leaf])
                stream.write(struct.pack("<HH", vol, ids[leaf]))
                for word in title_words(title):
                    bucket = (ord(word[0]) * 31 + ord(word[-1]) + len(word)) % BUCKETS
                    index[bucket][word].append(n_papers)
                chunk.append(
                    [
                        ident,
                        title,
                        public_url(url, doi, arxiv),
                        signal,
                        [ids[t] for t in json.loads(tags)],
                        author_names(authors),
                        doi_value(doi) or doi_value(url),
                        open_full_text_url(oa),
                        kind or "",
                        source or "",
                        evidence or "",
                    ]
                )
                n_papers += 1
                if len(chunk) == CHUNK:
                    dump(data / f"papers-{(n_papers - 1) // CHUNK}.json", chunk)
                    dump(data / f"titles-{(n_papers - 1) // CHUNK}.json", [row[1] for row in chunk])
                    chunk = []
        if chunk:
            dump(data / f"papers-{(n_papers - 1) // CHUNK}.json", chunk)
            dump(data / f"titles-{(n_papers - 1) // CHUNK}.json", [row[1] for row in chunk])
        dump(data / "identity.json", stable_ids)
        for i, words in enumerate(index):
            dump(data / f"words-{i}.json", dict(sorted(words.items())))
        if n_papers != manifest["total"]:
            raise ValueError("Paper count differs from the frozen edition")
        expected = [Counter() for _ in venues]
        for venue, year, key, num in db.execute("select venue,year,node,n from totals"):
            expected[editions[venue, year]][ids[key]] = num
        if counts != expected or any(
            v["count"] != c[ids["root"]] for v, c in zip(venues, counts)
        ):
            raise ValueError("The public topic counts differ from the source database")
        for volume, counter in zip(venues, counts):
            volume["leaves"] = [
                [i, n] for i, n in sorted(counter.items()) if nodes[i]["level"] == 3
            ]
    catalog = {
        k: manifest[k]
        for k in (
            "generation",
            "total",
            "updated",
            "domains",
            "tasks",
            "leaves",
            "text_kinds",
            "signals",
        )
    }
    quality_path = snapshot.parent.parent / "atlas-quality/taxonomy-summary.json"
    if quality_path.exists():
        quality = read(quality_path)
        if (
            quality["edition"]["generation"] == snapshot.name
            and quality["edition"]["taxonomy_version"] == taxonomy["version"]
        ):
            catalog["classification_check"] = dict(
                sample=quality["paper_sample"],
                fields=quality["by_level"]["field"]["support"],
                leaves=quality["by_level"]["leaf"]["support"],
            )
    catalog["selection_index"] = 1
    published_coverage = []
    for ext in ("csv", "json"):
        file = snapshot / ("coverage." + ext)
        if file.is_file():
            shutil.copyfile(file, output / file.name)
            shutil.copyfile(file, data / file.name)
            published_coverage.append(ext)
    dump(
        data / "catalog.json",
        dict(
            catalog,
            venues=venues,
            nodes=nodes,
            chunk=CHUNK,
            buckets=BUCKETS,
            coverage_files=published_coverage,
        ),
    )
    dump(output / "ideas-config.json", config)
    for asset in ASSETS:
        dest = output / asset
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(PROJECT / "assets/atlas-web" / asset, dest)
    entry = output / "index.html"
    tag = '<script defer src="./atlas.js"></script>'
    html = entry.read_text(encoding="utf-8")
    if html.count(tag) != 1:
        raise ValueError("The public adapter must load before the Atlas UI")
    entry.write_text(
        html.replace(tag, '<script defer src="./static.js"></script>\n    ' + tag),
        encoding="utf-8",
    )
    for filename in ("static.js", "README.md"):
        shutil.copyfile(HERE / filename, output / filename)
    return n_papers


def paths_so_far(node, nodes, ids):
    parents = []
    while node["parent"] is not None:
        i = ids[node["parent"]]
        parents.append(i)
        node = nodes[i]
    return parents


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--snapshot", type=Path)
    parser.add_argument(
        "--output", type=Path, help="A new or empty folder for public assets only"
    )
    parser.add_argument(
        "--ideas-config",
        type=Path,
        help="Public HTTPS endpoint and optional public P-256 JWK",
    )
    args = parser.parse_args()
    from paper_trends.atlas_store import active_snapshot

    snapshot = (args.snapshot or active_snapshot()).resolve()
    if args.output:
        out = args.output.resolve()
        out.mkdir(parents=True, exist_ok=True)
        if any(out.iterdir()):
            parser.error("--output must be empty")
    else:
        base = PROJECT / "runs/huggingface"
        base.mkdir(parents=True, exist_ok=True)
        out = Path(tempfile.mkdtemp(prefix=snapshot.name + "-", dir=base))
    print(
        f"{build(snapshot, out, args.ideas_config):,} papers exported to {out}",
        flush=True,
    )
