"""Refresh bibliographies and atomically switch the public Atlas to a validated edition."""

from __future__ import annotations

import argparse
import gzip
import os
import importlib.util
import logging
import re
import sqlite3
import subprocess
import sys
import tempfile
import time
from contextlib import closing
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo
import requests

from .atlas_journals import HOME, sources
from .common import ROOT, exclusive_run, now, read_json, write_json

REPO = os.environ.get("PAPER_ATLAS_HF_REPO", "")
CN = ZoneInfo("Asia/Shanghai")


def cutoff_time(moment):
    due = moment.replace(hour=6, minute=20, second=0, microsecond=0)
    return due if moment >= due else due - timedelta(days=1)


def public_builder():
    path = ROOT / "huggingface-space/build.py"
    spec = importlib.util.spec_from_file_location("public_atlas", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def public_bundle(snapshot, config):
    export_root = HOME / "public"
    export_root.mkdir(exist_ok=True)
    public = Path(tempfile.mkdtemp(dir=export_root, prefix=snapshot.name + "-"))
    builder = public_builder()
    builder.build(snapshot, public, ideas_config=config)
    index = public / "index.html"
    index.write_text(
        index.read_text().replace(
            "<head>",
            '<head>\n    <meta name="atlas-data-root" content="./data/'
            + snapshot.name
            + '/">',
            1,
        )
    )
    if 'name="atlas-data-root"' not in index.read_text():
        raise ValueError("Unable to pin public data version")
    return public


def publish(snapshot, public, folder=HOME):
    from huggingface_hub import HfApi, CommitOperationAdd

    api = HfApi(endpoint="https://huggingface.co")
    if not re.fullmatch(r"[A-Za-z0-9_-]+/[A-Za-z0-9_.-]+", REPO):
        raise ValueError(
            "Set PAPER_ATLAS_HF_REPO to your own Hugging Face Space before publishing."
        )
    api.whoami()
    manifest = read_json(snapshot / "manifest.json")
    catalog = read_json(public / "data/catalog.json")
    assert (
        manifest["total"]
        == catalog["total"]
        == sum(v["count"] for v in catalog["venues"])
    )
    assert (public / "data/directory.bin").stat().st_size == catalog["total"] * 4
    pattern = re.compile(
        r"(?:catalog\.json|identity\.json|directory\.bin|coverage\.(?:csv|json)|(?:papers|words|titles)-\d+\.json)"
    )
    data = sorted((public / "data").iterdir())
    if not all(p.is_file() and pattern.fullmatch(p.name) for p in data):
        raise ValueError("Unexpected public data")
    allowed = set(public_builder().ASSETS) | {
        "static.js",
        "README.md",
        "ideas-config.json",
        "coverage.json",
        "coverage.csv",
    }
    assets = [
        p for p in public.rglob("*") if p.is_file() and p.parent != public / "data"
    ]
    if not all(str(p.relative_to(public)) in allowed for p in assets):
        raise ValueError("Unexpected public file")
    if (
        len({p.name for p in data if p.name.startswith("papers-")})
        != (catalog["total"] + catalog["chunk"] - 1) // catalog["chunk"]
    ):
        raise ValueError("Missing paper shards")
    # Browsers with the old HTML keep reading their original data while new batches upload.
    head = api.space_info(REPO).sha
    local = public / "data"
    prefix = "data/" + snapshot.name + "/"

    def commit(files, extra, title):
        nonlocal head
        ops = [
            CommitOperationAdd(
                path_in_repo=extra + str(p.relative_to(local)), path_or_fileobj=str(p)
            )
            for p in files
        ]
        info = api.create_commit(
            repo_id=REPO,
            repo_type="space",
            operations=ops,
            commit_message=title,
            parent_commit=head,
        )
        head = info.oid

    stamp = folder / "upload-state.json"
    pending = folder / "publication-pending.json"
    write_json(
        pending, {"snapshot": str(snapshot), "bundle": str(public), "started": now()}
    )
    state = read_json(stamp) if stamp.exists() else {}
    done = (
        set(state.get("files", [])) if state.get("snapshot") == snapshot.name else set()
    )
    batch = []
    size = 0

    def upload():
        if not batch:
            return
        commit(batch, prefix, "Add bibliography data for " + snapshot.name)
        done.update(p.name for p in batch)
        write_json(stamp, {"snapshot": snapshot.name, "files": sorted(done)})
        print("Uploaded bibliography files", len(done), "of", len(data), flush=True)

    for p in data:
        if p.name in done:
            continue
        if batch and (size + p.stat().st_size > 12_000_000 or len(batch) >= 65):
            upload()
            batch = []
            size = 0
        batch.append(p)
        size += p.stat().st_size
    upload()
    local = public
    commit(
        sorted(assets),
        "",
        "Publish validated Paper Atlas with " + str(catalog["total"]) + " papers",
    )
    write_json(
        folder / "live.json",
        {
            "snapshot": str(snapshot),
            "bundle": str(public),
            "commit": head,
            "published": now(),
            "total": catalog["total"],
            "url": "https://huggingface.co/spaces/" + REPO,
        },
    )
    if pending.exists() and read_json(pending).get("snapshot") == str(snapshot):
        pending.unlink()
    schedule_state = folder / "schedule.json"
    if not schedule_state.exists():
        due = cutoff_time(datetime.now(CN)).date()
        sunday = due - timedelta(days=(due.weekday() + 1) % 7)
        write_json(
            schedule_state,
            dict(
                success=due.isoformat(),
                weekly=sunday.isoformat(),
                phase="已发布",
                daily_at="06:20 Asia/Shanghai",
                finished=now(),
                commit=head,
            ),
        )
    else:
        state = read_json(schedule_state)
        if state.get("phase") == "已发布":
            write_json(schedule_state, dict(state, commit=head, finished=now()))
    return head


def command(module, *args):
    subprocess.run(
        [sys.executable, "-Bu", "-m", "paper_trends." + module, *map(str, args)],
        cwd=ROOT,
        check=True,
    )


def dated_dblp(folder, day):
    archive = folder / "sources"
    archive.mkdir(exist_ok=True)
    latest = archive / ("dblp-" + day.replace(day=1).isoformat() + ".xml.gz")
    if latest.exists():
        return latest
    prior = sorted(archive.glob("dblp-????-??-??.xml.gz"))
    try:
        with requests.get(
            "https://dblp.org/xml/release/" + latest.name,
            stream=True,
            timeout=(15, 100),
        ) as response:
            response.raise_for_status()
            with tempfile.NamedTemporaryFile(dir=archive, delete=False) as f:
                temp = Path(f.name)
                try:
                    for block in response.iter_content(1024 * 1024):
                        f.write(block)
                    f.close()
                    with gzip.open(temp, "rb") as raw:
                        while raw.read(4 * 1024 * 1024):
                            pass
                    os.replace(temp, latest)
                finally:
                    temp.unlink(missing_ok=True)
        return latest
    except (OSError, requests.RequestException, EOFError) as error:
        print("Latest DBLP release unavailable:", type(error).__name__, flush=True)
        return prior[-1] if prior else None


def update(folder, day, weekly, last):
    from .atlas_online_edition import advance_native_baseline, prepare, embed
    from .atlas_online_snapshot import materialize
    from .atlas_idea_service import PRIVATE

    pending = folder / "publication-pending.json"
    if pending.exists():
        recovery = read_json(pending)
        saved = Path(recovery["snapshot"])
        head = publish(saved, Path(recovery["bundle"]), folder)
        if read_json(saved / "manifest.json")["updated"][:10] >= day.isoformat():
            return head
    start = max(2017, day.year - 9)
    since = (
        (min(day, datetime.fromisoformat(last).date()) - timedelta(days=3)).isoformat()
        if last
        else ""
    )
    for provider in ("Crossref", "Europe PMC"):
        args = [
            "--folder",
            folder,
            "--provider",
            provider,
            "--start-year",
            start,
            "--end",
            day.isoformat(),
        ]
        if since:
            args += ["--since", since]
        command("atlas_journals", *args)
        # Continue any unfinished baseline pages using each source's original date checkpoint.
        if (folder / "journals.sqlite").exists():
            with closing(sqlite3.connect(folder / "journals.sqlite")) as db:
                incomplete = list(
                    db.execute(
                        """select distinct venue, year,substr(window,10) from sync
                        where provider=? and complete=0 and window like 'backfill:%' and venue!='TMLR'""",
                        (provider,),
                    )
                )
            from .atlas_journals import repair_year

            registry = sources()
            for venue, y, end in incomplete:
                if venue in registry:
                    repair_year(folder, provider, registry[venue], y, end)
    years = range(2016, day.year + 1) if weekly else [day.year]
    release = dated_dblp(folder, day) if weekly else None
    extra = ["--dblp", str(release)] if release else []
    if release:
        command(
            "atlas_journal_catalogues",
            "--folder",
            folder,
            "--dblp",
            release,
            "--until",
            day.isoformat(),
        )
    cmd = [
        sys.executable,
        "-Bu",
        "-m",
        "paper_trends.atlas_conferences",
        "--since",
        str(min(years)),
        "--until",
        str(max(years)),
        "--out",
        str(folder / "conferences"),
        "--verify-legacy",
        "--refresh",
        *extra,
    ]
    result = subprocess.run(cmd, cwd=ROOT)
    if result.returncode != 0:
        records = folder / "conferences/records"
        if (
            result.returncode != 1
            or not records.exists()
            or not any(records.glob("*.jsonl"))
        ):
            result.check_returncode()
        print(
            "Some conference catalogues remain partial; retained items and coverage are included.",
            flush=True,
        )
    command(
        "atlas_journal_catalogues",
        "--folder",
        folder,
        "--from-year",
        start if weekly else day.year,
        "--until",
        day.isoformat(),
        *(["--refresh"] if weekly else []),
    )
    command("atlas_tmlr", "--folder", folder, "--until", day.isoformat())
    advance_native_baseline(folder)
    stage = prepare(folder)
    embed(folder, stage)
    snapshot = materialize(folder, stage)
    from .atlas_catalogue_repairs import apply_verified

    snapshot = apply_verified(snapshot, folder)
    config = PRIVATE / "public-config.json"
    public = public_bundle(snapshot, config if config.is_file() else None)
    return publish(snapshot, public, folder)


def schedule(folder):
    statepath = folder / "schedule.json"
    while True:
        state = read_json(statepath) if statepath.exists() else {}
        current = datetime.now(CN)
        due = cutoff_time(current).date()
        # The last missed Sunday is reconciled as soon as the machine next starts.
        sunday = due - timedelta(days=(due.weekday() + 1) % 7)
        if state.get("success", "") < due.isoformat():
            weekly = state.get("weekly", "") < sunday.isoformat()
            try:
                with exclusive_run(folder):
                    write_json(
                        statepath,
                        dict(
                            state,
                            phase="更新中",
                            started=now(),
                            daily_at="06:20 Asia/Shanghai",
                        ),
                    )
                    sha = update(folder, due, weekly, state.get("success"))
                    state.update(
                        success=due.isoformat(),
                        phase="已发布",
                        finished=now(),
                        commit=sha,
                    )
                    if weekly:
                        state["weekly"] = sunday.isoformat()
                    write_json(statepath, state)
            except Exception as exc:
                logging.exception("Metadata update deferred")
                write_json(
                    statepath,
                    dict(
                        state, phase="下次重试", checked=now(), error=type(exc).__name__
                    ),
                )
                time.sleep(900)
                continue
        time.sleep(45)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("action", choices=["schedule", "publish"])
    p.add_argument("--snapshot", type=Path)
    p.add_argument("--bundle", type=Path)
    p.add_argument("--config", type=Path)
    p.add_argument("--folder", type=Path, default=HOME)
    args = p.parse_args()
    if args.action == "schedule":
        schedule(args.folder)
    elif args.snapshot:
        package = args.bundle or public_bundle(args.snapshot, args.config)
        print("Published", publish(args.snapshot, package, args.folder), flush=True)
    else:
        p.error("publish needs --snapshot")
