import json
import sqlite3
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

import pytest

from paper_trends.common import ROOT
from paper_trends.public import main, new_directory
from paper_trends.public_catalogue import hosted_reader, local_reader, restore


def test_sample_roundtrip_and_title_search(tmp_path):
    output = tmp_path / "demo"
    main(["demo", "--output", str(output)])
    source = ROOT / "examples/catalogue"
    original = json.loads((source / "catalog.json").read_bytes())
    public = json.loads((output / "site/data/catalog.json").read_bytes())
    for key in ("total", "venues", "nodes", "generation"):
        assert public[key] == original[key]
    assert public["text_kinds"] == {"title": 22}
    assert not json.loads((output / "site/ideas-config.json").read_bytes())["endpoint"]
    with closing(sqlite3.connect(output / "snapshot/atlas.sqlite")) as db:
        hit = db.execute("""select papers.title, papers.abstract, papers.url from papers join search_fts
                         on papers.ordinal=search_fts.rowid where search_fts match 'CutPaste'""").fetchone()
        assert (
            hit[0].startswith("CutPaste")
            and hit[1] == ""
            and hit[2].startswith("https://")
        )
        assert db.execute("select sum(n) from totals where node='root'").fetchone() == (
            22,
        )
    with pytest.raises(FileExistsError):
        main(["demo", "--output", str(output)])


def test_bad_shard_leaves_no_published_directory(tmp_path):
    source = local_reader(ROOT / "examples/catalogue")

    def altered(filename):
        if filename == "papers-0.json":
            return b"[]"
        return source(filename)

    output = tmp_path / "bad"
    with pytest.raises(ValueError, match="paper count"):
        with new_directory(output) as work:
            restore(altered, work / "snapshot", {"test": True})
    assert not output.exists()


def test_downloads_bind_all_assets_to_one_immutable_revision():
    sha = "9" * 40

    def answer(url):
        if url.endswith("index.html"):
            return b'<meta name="atlas-data-root" content="./data/edition-123/">'
        return b"catalogue"

    with patch(
        "paper_trends.public_catalogue.fetch_bytes", side_effect=answer
    ) as fetch:
        read, source = hosted_reader(sha)
        assert read("catalog.json") == b"catalogue"
        assert source["revision"] == sha
        urls = [call.args[0] for call in fetch.call_args_list]
        assert all("/resolve/" + sha + "/" in url for url in urls)
        assert urls[-1].endswith("/data/edition-123/catalog.json")


def test_online_conference_collection_without_original_archive(tmp_path):
    from paper_trends import atlas_conferences as conferences

    with patch.object(conferences, "ARCHIVE", tmp_path / "no-local-archive.sqlite"):
        rows, pending = conferences.legacy("CVPR", 2025)
        assert rows == [] and pending["status"] == conferences.PENDING
        _, off_year = conferences.legacy("ICCV", 2024)
        assert off_year["status"] == conferences.NOT_HELD
