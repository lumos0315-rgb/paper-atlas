"""Exercise the static worker with title shards produced by the real exporter."""

import json
import os
import shutil
import sqlite3
import subprocess
from contextlib import closing

import pytest

from paper_trends.public import export, main

NODE = os.environ.get("ATLAS_NODE") or shutil.which("node")

# The sample covers several venues and years. Replace only its titles, retaining
# real catalogue layouts, taxonomy aliases, edition filters and stable paper IDs.
TITLES = [
    "Incremental Sheet Forming",
    "Force prediction for Single‑Point Incremental Forming",
    "Thickness in Two-Point Incremental Sheet Forming",
    "Double-sided incremental forming of titanium sheets",
    "Incremental forming of aluminum sheets with cyclic loading",
    "SPIF toolpaths for thin walls",
    "薄板渐进成形的成形力分析",
    "板料渐进成形的回弹预测",
    "Springback in incremental sheet metal forming",
    "Incremental metal sheet forming using a robot",
    "A thermal model of incremental sheet forming",
    "Deformation in incremental sheet forming under cyclic loading",
    "Quality control for incremental sheet forming",
    "Incremental learning for sheet metal forming",
    "Mid-Holocene retreat of the Greenland Ice Sheet",
    "Mapping the Antarctic ice sheets",
    "Networks that form connections in a graph",
    "Prediction with graph neural networks",
    "A graph representation with neural network refinement",
    "Interstitial fluid (ISF) accumulation in muscle",
    "Phased array beamforming for remote sensing",
    "Rainfall over Greenland",
]

WORKER = """
const fs = require("node:fs/promises");
const path = require("node:path");
const {fileURLToPath, pathToFileURL} = require("node:url");
const site = process.argv[1];
global.self = {location: {href: pathToFileURL(path.join(site, "search-worker.js")).href}};
global.fetch = async url => {
  const data = await fs.readFile(fileURLToPath(url));
  return {ok: true, json: () => JSON.parse(data),
          arrayBuffer: () => data.buffer.slice(data.byteOffset, data.byteOffset + data.length)};
};
require(path.join(site, "venues.js"));
require(path.join(site, "static.js"));
(async () => {
  const results = {};
  for (const [name, params] of Object.entries(JSON.parse(process.argv[2]))) {
    const result = await PaperAtlasStatic.get("search", params);
    const ids = await PaperAtlasStatic.get("ids", params);
    results[name] = {...result, ids};
  }
  process.stdout.write(JSON.stringify(results));
})().catch(err => {console.error(err); process.exitCode = 1;});
"""


@pytest.mark.skipif(not NODE, reason="Node.js is needed to execute the public search worker")
def test_compound_terms_scopes_and_selection(tmp_path):
    main(["demo", "--snapshot-only", "--output", str(tmp_path / "demo")])
    snapshot = tmp_path / "demo" / "snapshot"
    with closing(sqlite3.connect(snapshot / "atlas.sqlite")) as db:
        rows = db.execute("select id,year from papers order by year desc,id").fetchall()
        assert len(rows) == len(TITLES)
        db.executemany(
            "update papers set title=? where id=?",
            [(title, ident) for title, (ident, _) in zip(TITLES, rows, strict=True)],
        )
        db.commit()
    site = tmp_path / "site"
    site.mkdir()
    export(snapshot, site)
    query = "Incremental sheet forming"
    params = {
        "family": {"q": query},
        "page2": {"q": query, "page": 2},
        "chinese": {"q": "请帮我检索关于板料渐进成形的论文"},
        "year": {"q": query, "year": "2026"},
        "absent": {"q": query, "year": "1990"},
        "single": {"q": "single point incremental forming"},
        "initials": {"q": "SPIF"},
        "single_cn": {"q": "板料单点渐进成形"},
        "english_question": {"q": "Please find me papers about sheet metal incremental forming"},
        "qualified": {"q": "force prediction for incremental sheet forming"},
        "quoted": {"q": '"incremental sheet forming"'},
        "graph": {"q": "graph neural networks"},
        "singular": {"q": '"network"'},
        "exact_graph": {"q": '“graph neural networks”'},
        "learning": {"q": "incremental learning"},
        "ice": {"q": "ice sheet"},
        "unmatched": {"q": "sheet turbine mismatch"},
    }
    results = json.loads(
        subprocess.check_output([NODE, "-e", WORKER, str(site), json.dumps(params)], text=True)
    )
    valid = {ident for ident, _ in rows[:13]}
    family = results["family"]
    assert set(family["ids"]) == valid == set(results["chinese"]["ids"])
    assert family["total"] == 13 and len(family["papers"]) == 12
    second = results["page2"]["papers"]
    assert len(second) == 1 and "题名" in second[0]["reason"]
    assert [p["id"] for p in family["papers"] + second] == family["ids"]
    assert all(p["matched"] > 0 for p in family["topics"])
    assert set(results["year"]["ids"]) == {i for i, y in rows[:13] if y == 2026}
    assert results["absent"]["ids"] == results["absent"]["topics"] == []
    assert set(results["initials"]["ids"]) == set(results["single"]["ids"])
    assert set(results["single"]["ids"]) == {rows[i][0] for i in (1, 5)}
    assert set(results["single_cn"]["ids"]) == set(results["single"]["ids"])
    assert set(results["english_question"]["ids"]) == valid
    assert results["singular"]["ids"] == [rows[18][0]]
    assert results["qualified"]["ids"] == [rows[1][0]]
    assert set(results["quoted"]["ids"]) == {rows[i][0] for i in (0, 2, 10, 11, 12)}
    assert {p["title"] for p in results["graph"]["papers"]} == set(TITLES[17:19])
    assert results["graph"]["papers"][0]["title"] == TITLES[17]
    assert results["exact_graph"]["ids"] == [rows[17][0]]
    assert results["learning"]["ids"] == [rows[13][0]]
    assert set(results["ice"]["ids"]) == {rows[i][0] for i in (14, 15)}
    assert results["unmatched"]["ids"] == results["unmatched"]["topics"] == []
    assert results["chinese"]["externalQuery"] == "incremental sheet forming"


@pytest.mark.skipif(not NODE, reason="Node.js is needed to execute the public search worker")
def test_external_results_require_title_year_and_doi():
    from paper_trends.common import ROOT

    script = """
const assert = require("node:assert/strict");
global.self = {location: {href:"https://paper-atlas.example/"}};
require(process.argv[1]);
const params = {q:"Incremental sheet forming",year:"2026"};
const titles = [
  "Thermal effects in incremental sheet forming",
  "Springback in single-point incremental forming",
  "Incremental forming of steel sheets",
  "Incremental learning for sheet metal forming",
  "Loss from a Greenland ice sheet",
];
const rows = titles.map((title,i) => ({
  title: [title], DOI: "10.1234/test" + i, type: "journal-article",
  published: {"date-parts": [[2026]]}, "container-title": ["Fixture Journal"]
}));
rows.push({...rows[0]}, {...rows[0],DOI:"10.1234/old",published:{"date-parts":[[2024]]}},
          {...rows[0],DOI:null}, {...rows[0],type:"dataset",DOI:"10.1234/data"},
          {...rows[0],type:"book-chapter",DOI:"10.1234/book"},
          {...rows[0],type:"patent",DOI:"10.1234/patent"});
const calls = [];
let unavailable = new Set();
global.fetch = async (url, options) => {
  calls.push(url.hostname);
  assert.equal(options.credentials,"omit");
  if (unavailable.has(url.hostname)) return {ok:false, status:429};
  if (url.hostname==="api.crossref.org") {
    assert.equal(url.searchParams.get("query.title"),"incremental sheet forming");
    assert.match(url.searchParams.get("filter"),/until-pub-date:2026-12-31/);
    return {ok:true, json:async()=>({message:{items:rows}})};
  }
  assert.equal(url.hostname,"api.openaire.eu");
  assert.equal(url.searchParams.get("fromPublicationDate"),"2026-01-01");
  assert.equal(url.searchParams.get("toPublicationDate"),"2026-12-31");
  return {ok:true,json:async()=>({results:rows.map(r=>({
    mainTitle:r.title[0], pids:[{scheme:"doi",value:r.DOI}], type:r.type==="dataset"?"dataset":"publication",
    instances:[{type:{"journal-article":"Article","book-chapter":"Part of book or chapter of book",patent:"Patent"}[r.type]}],
    publicationDate:String(r.published["date-parts"][0][0]), container:{name:"Fixture Journal"}
  }))})};
};
(async () => {
  for (const provider of ["Crossref","OpenAIRE"]) {
    const result = await PaperAtlasStatic.get("externalSearch",params);
    assert.deepEqual(result.sources,[provider]);
    assert.deepEqual(result.papers.map(p=>p.title),titles.slice(0,3));
    assert.ok(result.papers.every(p=>p.source===provider));
    unavailable.add("api.crossref.org");
  }
  assert.deepEqual(calls,["api.crossref.org","api.crossref.org","api.openaire.eu"]);
  unavailable.add("api.openaire.eu");
  await assert.rejects(PaperAtlasStatic.get("externalSearch",params),/限流/);
  const controller = new AbortController();
  controller.abort();
  const before = calls.length;
  await assert.rejects(PaperAtlasStatic.get("externalSearch",params,controller.signal),{name:"AbortError"});
  assert.equal(calls.length,before);
})().catch(err=>{console.error(err);process.exitCode=1;});
"""
    subprocess.run([NODE, "-e", script, str(ROOT / "huggingface-space/static.js")], check=True)
