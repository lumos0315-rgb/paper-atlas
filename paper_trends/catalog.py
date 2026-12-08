"""Resolve a venue-year using the local archive and versioned catalogue."""

from __future__ import annotations

import collections
import json
import re
from contextlib import closing
from pathlib import Path
from urllib.parse import unquote

# PyMuPDF must initialize its SWIG types before FAISS loads its own bindings.
from pypdf import PdfReader
from pypdf.errors import PyPdfError

from .common import (
    ARCHIVE_DB,
    CATALOG_DB,
    DAILY_DB,
    PAPER_ROOT,
    digest,
    normal_key,
    one_line,
    open_readonly,
)


ALIASES = {
    "NeurIPS": (
        "NIPS",
        "Neural Information Processing Systems",
        "Advances in Neural Information Processing Systems",
    ),
    "CVPR": (
        "Computer Vision and Pattern Recognition",
        "IEEE CVPR",
        "IEEE/CVF CVPR",
        "IEEE Computer Society Conference on Computer Vision and Pattern Recognition/Proceedings - IEEE Computer Society Conference on Computer Vision and Pattern Recognition/Proceedings",
    ),
    "ICLR": ("International Conference on Learning Representations",),
    "ICML": ("International Conference on Machine Learning",),
    "AAAI": ("AAAI Conference on Artificial Intelligence",),
    "IJCAI": ("International Joint Conference on Artificial Intelligence",),
    "CoRL": ("CORL", "Conference on Robot Learning"),
    "RSS": ("Robotics Science and Systems", "Robotics: Science and Systems"),
    "ICCV": ("International Conference on Computer Vision",),
    "ECCV": ("European Conference on Computer Vision",),
    "ACM MM": (
        "MM",
        "ACMMM",
        "ACM Multimedia",
        "ACM International Conference on Multimedia",
    ),
    "KDD": (
        "ACM SIGKDD",
        "ACM SIGKDD Conference on Knowledge Discovery and Data Mining",
    ),
}
VENUE_KEYS = {
    normal_key(name): canonical
    for canonical, names in ALIASES.items()
    for name in (canonical, *names)
}
EXTRA_TRACK = re.compile(
    r"workshop|tutorial|doctoral|demo(?:nstration)?|position[ _-]?paper|"
    r"evaluations?[ _-]?(?:and[ _-]?)?datasets?|datasets?[ _-]?and[ _-]?benchmarks?",
    re.I,
)
MAIN_TRACK = re.compile(r"main|conference|poster|oral|spotlight|proceedings", re.I)


def canonical_venue(label: str) -> str:
    value = one_line(label)
    return VENUE_KEYS.get(normal_key(value), value)


def matches_venue(label, venue) -> bool:
    return bool(label) and normal_key(canonical_venue(label)) == normal_key(venue)


def classify_track(track: str | None) -> str:
    track = one_line(track)
    if EXTRA_TRACK.search(track):
        return "secondary"
    return "main" if MAIN_TRACK.search(track) else "unspecified"


def normalize_doi(value: str | None) -> str:
    cleaned = unquote(one_line(value)).lower()
    return re.sub(r"^(?:https?://(?:dx\.)?doi\.org/|doi:\s*)", "", cleaned).rstrip(
        ".,;"
    )


def arxiv_id(value: str | None) -> str:
    value = re.sub(
        r"^(?:https?://arxiv\.org/abs/|arxiv:\s*)", "", one_line(value).lower()
    )
    return re.sub(r"v\d+$", "", value)


def first_author(value: str | None) -> str:
    if not value:
        return ""
    try:
        values = json.loads(value)
        if isinstance(values, list) and values:
            item = values[0]
            return normal_key(
                str(item.get("name", "")) if isinstance(item, dict) else str(item)
            )
    except (TypeError, ValueError):
        pass
    return normal_key(re.split(r";|,|\band\b", value, maxsplit=1)[0])


def local_pdf(value: str | Path) -> str:
    if not value:
        return ""
    path = Path(value)
    if not path.is_absolute():
        path = PAPER_ROOT / path
    actual = path.resolve()
    return (
        str(actual)
        if actual.is_relative_to(PAPER_ROOT.resolve()) and actual.is_file()
        else ""
    )


def pdf_front(path: str) -> str:
    if not path:
        return ""
    try:
        with open(path, "rb") as stream:
            doc = PdfReader(stream)
            return "\n".join(
                (doc.pages[i].extract_text() or "")
                for i in range(min(2, len(doc.pages)))
            )[:4500].strip()
    except (OSError, RuntimeError, ValueError, PyPdfError):
        return ""


def matching_passages(path: str, patterns) -> list[tuple[int, str]]:
    if not path:
        return []
    try:
        best = []
        with open(path, "rb") as stream:
            doc = PdfReader(stream)
            for index in range(min(14, len(doc.pages))):
                text = one_line((doc.pages[index].extract_text() or ""))
                if re.match(r"(?i)^(references|bibliography)\b", text):
                    continue
                hits = [
                    match for pattern in patterns if (match := pattern.search(text))
                ]
                if hits:
                    match = max(hits, key=lambda m: len(m.group()))
                    excerpt = text[max(0, match.start() - 170) : match.end() + 320]
                    density = sum(bool(pattern.search(excerpt)) for pattern in patterns)
                    best.append((density, index + 1, excerpt))
        best.sort(key=lambda row: (-row[0], row[1]))
        return [(page, text) for _, page, text in best[:2]]
    except (OSError, RuntimeError, ValueError, PyPdfError):
        return []


def text_source(abstract: str, front: str, path: str) -> tuple[str, str]:
    if one_line(abstract):
        return abstract.strip(), "abstract"
    if len(one_line(front)) >= 100:
        return front[:4500].strip(), "front_text"
    text = pdf_front(path)
    return (text, "pdf_front") if len(one_line(text)) >= 100 else ("", "title")


def deduplicate(rows: list[dict]) -> tuple[list[dict], list[dict]]:
    """Keep a source identity per publication within one venue-year."""
    groups = collections.defaultdict(list)
    identifiers = {}
    removed = []
    approved = []
    for paper in rows:
        title_key = normal_key(paper["title"])
        doi = normalize_doi(paper["doi"])
        preprint = arxiv_id(paper["arxiv"])
        author = first_author(paper["authors"])
        linked = [
            identifiers[(kind, value)]
            for kind, value in (("doi", doi), ("arxiv", preprint))
            if value and (kind, value) in identifiers
        ]
        for old in groups[title_key]:
            if title_key and author and author == first_author(old["authors"]):
                linked.append(old)
            elif title_key and paper["pdf"] and old["pdf"] == paper["pdf"]:
                linked.append(old)
        match = next(
            (
                old
                for old in linked
                if not (doi and old["doi"] and doi != normalize_doi(old["doi"]))
            ),
            None,
        )
        if match is not None:
            removed.append(
                {"id": paper["id"], "kept": match["id"], "title": paper["title"]}
            )
            for key, value in (("doi", doi), ("arxiv", preprint)):
                if value:
                    identifiers.setdefault((key, value), match)
                    if not match[key]:
                        match[key] = value
            if paper["pdf"] and not match["pdf"]:
                match["pdf"] = paper["pdf"]
            if paper["text_kind"] == "abstract" and match["text_kind"] != "abstract":
                match["text"], match["text_kind"] = paper["text"], paper["text_kind"]
                match["text_paper_id"], match["text_url"] = (
                    paper["text_paper_id"],
                    paper["text_url"],
                )
                match["index_id"], match["index_text"] = None, None
            continue
        groups[title_key].append(paper)
        approved.append(paper)
        for kind, value in (("doi", doi), ("arxiv", preprint)):
            if value:
                identifiers.setdefault((kind, value), paper)
    return approved, removed


def make_record(row, *, archive=None, path="", source="local_catalogue") -> dict:
    p = dict(row or {})
    a = dict(archive or {})
    title = p.get("title") or a.get("title") or ""
    abstract = p.get("abstract") or ""
    front = p.get("front_text") or ""
    text, kind = text_source(abstract, front, path)
    intended = ("A" + str(a["id"])) if a else p["id"]
    origin = p.get("url") or a.get("landing") or a.get("url") or ""
    return {
        "id": intended,
        "title": title,
        "authors": p.get("authors") or a.get("authors") or "",
        "doi": normalize_doi(p.get("doi")),
        "arxiv": arxiv_id(p.get("arxiv_id")),
        "year": a.get("year", p.get("year")),
        "venue": canonical_venue(a.get("venue", p.get("venue", ""))),
        "track": one_line(a.get("track")),
        "source": source,
        "url": origin,
        "pdf": path,
        "text_kind": kind,
        "text": text,
        "text_paper_id": p.get("id", intended),
        "text_url": origin,
        "index_id": p.get("id") if kind in {"abstract", "front_text"} else None,
        "index_text": title + "\n" + (abstract or front[:4500])
        if kind in {"abstract", "front_text"}
        else None,
    }


def catalogue_paths(db, ids) -> dict:
    found = {}
    ids = sorted(ids)
    for start in range(0, len(ids), 500):
        subset = ids[start : start + 500]
        marks = ",".join("?" for _ in subset)
        for row in db.execute(
            f"SELECT paper_id,path FROM files WHERE present=1 AND valid=1 AND paper_id IN ({marks}) ORDER BY path",
            subset,
        ):
            if row["paper_id"] not in found:
                path = local_pdf(row["path"])
                if path:
                    found[row["paper_id"]] = path
    return found


def daily_records(year: int, venue: str, existing: set[str]) -> list[dict]:
    result = []
    if not DAILY_DB.is_file():
        return result
    with closing(open_readonly(DAILY_DB)) as db:
        rows = db.execute("""SELECT p.id,p.metadata,d.path FROM papers p JOIN downloads d ON p.id=d.id
                             WHERE d.path<>'' ORDER BY p.id""")
        for row in rows:
            data = json.loads(row["metadata"])
            publication = (
                data.get("venue") or data.get("journal_ref") or data.get("journal")
            )
            candidate_year = data.get("year")
            if isinstance(publication, dict):
                publication = publication.get("name") or publication.get("display_name")
            if not isinstance(publication, str) or not matches_venue(
                publication, venue
            ):
                continue
            if (
                str(candidate_year) != str(year)
                or "X" + arxiv_id(row["id"]) in existing
            ):
                continue
            path = local_pdf(row["path"])
            if not path or not data.get("title"):
                continue
            data.update(id="X" + arxiv_id(row["id"]), venue=publication, year=year)
            if isinstance(data.get("authors"), list):
                data["authors"] = json.dumps(data["authors"], ensure_ascii=False)
            result.append(make_record(data, path=path, source="daily_archive"))
    return result


def orphan_pdfs(year: int, venue: str, seen_names: set[str]) -> list[dict]:
    parent = PAPER_ROOT / str(year)
    result = []
    if not parent.is_dir():
        return result
    for folder in sorted(parent.iterdir()):
        if not folder.is_dir() or not matches_venue(
            re.sub(rf"{year}$", "", folder.name), venue
        ):
            continue
        for path in sorted(folder.glob("*.pdf")):
            if path.name in seen_names or not local_pdf(path):
                continue
            identifier = "PDF-" + digest(str(path.relative_to(PAPER_ROOT)))[:18]
            row = {
                "id": identifier,
                "title": path.stem.replace("_", " "),
                "year": year,
                "venue": venue,
            }
            result.append(
                make_record(row, path=str(path.resolve()), source="folder_only")
            )
    return result


def collect(year: int, requested_venue: str, domain: str, detail: bool) -> dict:
    venue = canonical_venue(requested_venue)
    with (
        closing(open_readonly(ARCHIVE_DB)) as archive,
        closing(open_readonly(CATALOG_DB)) as corpus,
    ):
        archive.execute("BEGIN")
        corpus.execute("BEGIN")
        years = {
            row["year"]
            for row in archive.execute("SELECT venue,year FROM editions")
            if matches_venue(row["venue"], venue)
        }
        if years or venue in ALIASES:
            years.update(
                row["year"]
                for row in corpus.execute("SELECT DISTINCT venue,year FROM papers")
                if row["year"] is not None and matches_venue(row["venue"], venue)
            )
        editions = [
            dict(row)
            for row in archive.execute("SELECT * FROM editions WHERE year=?", (year,))
            if matches_venue(row["venue"], venue)
        ]
        originals = [
            row
            for row in archive.execute(
                "SELECT * FROM papers WHERE year=? ORDER BY id", (year,)
            )
            if matches_venue(row["venue"], venue)
        ]
        accepted = [
            row for row in originals if row["catalogued"] and row["state"] != "excluded"
        ]
        primary = [
            row for row in accepted if classify_track(row["track"]) != "secondary"
        ]
        a_ids = {"A" + str(row["id"]) for row in originals}
        records = (
            {
                row["id"]: row
                for row in corpus.execute(
                    "SELECT * FROM papers WHERE year=? ORDER BY id", (year,)
                )
                if row["id"] in a_ids or matches_venue(row["venue"], venue)
            }
            if years or a_ids
            else {}
        )
        # An archive identifier is stronger than conflicting refreshed venue metadata.
        for start in range(0, len(primary), 400):
            ids = [
                "A" + str(row["id"])
                for row in primary[start : start + 400]
                if "A" + str(row["id"]) not in records
            ]
            if ids:
                marks = ",".join("?" for _ in ids)
                for row in corpus.execute(
                    f"SELECT * FROM papers WHERE id IN ({marks})", ids
                ):
                    records[row["id"]] = row
        paths = catalogue_paths(corpus, set(records))
    rows = []
    for entry in primary:
        did = "A" + str(entry["id"])
        path = paths.get(did) or local_pdf(
            PAPER_ROOT / str(year) / f"{entry['venue']}{year}" / entry["filename"]
        )
        rows.append(
            make_record(
                records.get(did), archive=entry, path=path, source="accepted_catalogue"
            )
        )
    extra = [
        make_record(row, path=paths[did])
        for did, row in records.items()
        if did not in a_ids and did in paths and matches_venue(row["venue"], venue)
    ]
    filed = extra + (
        daily_records(year, venue, set(records)) if years or venue in ALIASES else []
    )
    names = {entry["filename"] for entry in originals} | {
        Path(path).name for path in paths.values()
    }
    if years or venue in ALIASES:
        filed.extend(orphan_pdfs(year, venue, names))
    # For a registered main-conference edition keep its authoritative population.
    # Exact matches enrich existing entries. Other local files remain visible separately.
    joined, duplicates = deduplicate(rows + filed)
    if accepted:
        papers = [r for r in joined if r["source"] == "accepted_catalogue"]
        local_outside = [r for r in joined if r["source"] != "accepted_catalogue"]
    else:
        papers, local_outside = joined, []
    if papers:
        years.add(year)
    coverage = {
        "catalogue_rows": len(accepted) if accepted else len(filed),
        "secondary_tracks": len(accepted) - len(primary),
        "unverified_scope_rows": len(originals) - len(accepted),
        "unlabelled_main_track": sum(
            classify_track(row["track"]) == "unspecified" for row in primary
        ),
        "local_files_outside_catalogue": len(local_outside),
        "unique_papers": len(papers),
        "abstracts": sum(p["text_kind"] == "abstract" for p in papers),
        "front_texts": sum(
            p["text_kind"] in {"front_text", "pdf_front"} for p in papers
        ),
        "title_only": sum(p["text_kind"] == "title" for p in papers),
        "pdfs": sum(bool(p["pdf"]) for p in papers),
    }
    return {
        "year": year,
        "venue": venue,
        "domain": one_line(domain),
        "detail": detail,
        "available_years": sorted(years),
        "editions": editions,
        "coverage": coverage,
        "papers": papers,
        "duplicates": duplicates,
        "outside_catalogue": local_outside,
    }
