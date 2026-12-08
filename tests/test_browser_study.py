"""Browser-level regression for the public site. Set ATLAS_CHROME to a Chromium binary to run it."""

import contextlib
import http.server
import itertools
import json
import os
import subprocess
import threading
import time
import urllib.parse
import urllib.request

import pytest

from paper_trends.public import main

CHROME = os.getenv("ATLAS_CHROME")
pytestmark = pytest.mark.skipif(not CHROME, reason="ATLAS_CHROME is not configured")


class Page:
    def __init__(self, info):
        import websocket

        self.socket = websocket.create_connection(
            info["webSocketDebuggerUrl"], suppress_origin=True, timeout=30
        )
        self.serial = itertools.count()
        self.errors = []
        self.command("Page.enable")
        self.command("Runtime.enable")

    def command(self, method, **params):
        ident = next(self.serial)
        self.socket.send(json.dumps({"id": ident, "method": method, "params": params}))
        while True:
            value = json.loads(self.socket.recv())
            if value.get("method") == "Runtime.exceptionThrown":
                self.errors.append(
                    value["params"]["exceptionDetails"]
                    .get("exception", {})
                    .get("description", "JS error")
                )
            if value.get("id") == ident:
                if "error" in value:
                    raise AssertionError(value["error"])
                return value["result"]

    def js(self, expression):
        value = self.command(
            "Runtime.evaluate",
            expression=expression,
            awaitPromise=True,
            returnByValue=True,
            userGesture=True,
        )
        if "exceptionDetails" in value:
            raise AssertionError(value["exceptionDetails"])
        return value["result"].get("value")

    def wait(self, expression, timeout=20):
        until = time.monotonic() + timeout
        while time.monotonic() < until:
            if self.js(expression):
                return
            time.sleep(0.07)
        raise AssertionError(
            (expression, self.errors, self.js("document.body.innerText.slice(-1600)"))
        )

    def click(self, target):
        self.js("document.querySelector(" + json.dumps(target) + ").click()")


@contextlib.contextmanager
def serve(handler):
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield "http://127.0.0.1:" + str(server.server_port)
    finally:
        server.shutdown()
        server.server_close()


def point_examples(index):
    examples = [
        [
            (
                "遮挡改变视觉外观。",
                "用前后帧复核。",
                "相比 P1 的单帧估计，加入时序一致性。",
            ),
        ],
        [
            (
                "同一目标在不同视角和遮挡下可能产生相似的观测，但实际的可见区域不同，需要在多个视角之间找到有效对照。"
                * 3,
                "对齐可见区域。",
                "在 P1 的观测基础上只在重叠区域比较。",
            ),
            (
                "视角切换后姿态不确定。",
                "利用前一视角预测。",
                "相比 P1，增加跨视角验证。",
            ),
            ("预测置信度难以校准。", "将置信度分段检验。", ""),
        ],
        [
            (
                "极小目标的边界模糊。",
                "对局部区域重新取样。",
                "相比 P1，在原分辨率复查。",
            ),
            (
                "多种误差影响同一个指标。",
                "分别检验位置误差与角度误差。",
                "在 P1 基础上分开比较角度 | 位置。",
            ),
        ],
    ]
    return [
        {
            "挑战": challenge,
            "创新点": method,
            "与现有研究的区别": difference,
            "说明": f"用匹配的观测检查第 {n} 项假设，保留 P1 的对照条件。",
        }
        for n, (challenge, method, difference) in enumerate(
            examples[(index - 1) % len(examples)], 1
        )
    ]


def check_paper_picker(page, origin):
    volume = page.js(
        "PaperAtlasStatic.get('catalog').then(c=>c.venues.find(v=>v.count>0))"
    )
    source_type = page.js("AtlasVenues.kind(" + json.dumps(volume["venue"]) + ")")
    scope = {"type": source_type, "venue": volume["venue"], "year": str(volume["year"])}
    page.command(
        "Page.navigate",
        url=origin + "/?" + urllib.parse.urlencode(scope) + "&view=search#ideas",
    )
    page.wait(
        "document.querySelector('#choose-papers') && !document.querySelector('#ideas-panel').hidden && !!document.querySelector('#content[aria-busy=false]')"
    )
    assert page.js(
        "document.querySelector('#study-task').hidden && !document.querySelector('#study-history').open"
    )
    assert page.js("AtlasSelection.size()") == 0
    hint = page.js("document.querySelector('#study-pick-hint').textContent")
    page.click("#choose-papers")
    page.wait("!!document.querySelector('.cloud-link')")
    params = dict(
        urllib.parse.parse_qsl(urllib.parse.urlsplit(page.js("location.href")).query)
    )
    assert params == scope
    for _ in range(3):
        page.wait("!!document.querySelector('.cloud-link')")
        assert (
            page.js(
                "document.querySelector('.cloud-title-line .selection-hint').textContent"
            )
            == hint
        )
        page.js(
            "document.querySelector('.cloud-link').dispatchEvent(new MouseEvent('click',{bubbles:true,cancelable:true}))"
        )
        page.wait("!!document.querySelector('#content[aria-busy=false]')")
    page.wait("!!document.querySelector('.list-pick-hint')")
    leaf_url = page.js("location.href")
    page.click(".papers-panel input[data-pick]")
    page.wait("AtlasSelection.size()===1")
    page.click("#search-nav")
    page.click("#idea-tab")
    page.js(
        "document.querySelector('#model-key').value='tab-only'; document.querySelector('#study-focus').value='选文返回'"
    )
    page.click("#choose-papers")
    page.wait(
        "!!document.querySelector('.list-pick-hint') && !!document.querySelector('.papers-panel input[data-pick]:checked')"
    )
    assert page.js("location.href") == leaf_url
    page.click(".papers-panel input[data-pick]:checked")
    page.wait("AtlasSelection.size()===0")
    page.click("#search-nav")
    page.click("#idea-tab")
    assert page.js("document.querySelector('#model-key').value") == "tab-only"
    assert page.js("document.querySelector('#study-focus').value") == "选文返回"
    page.command("Page.navigate", url=origin)
    page.wait(
        "!!document.querySelector('.cloud-link') && !!document.querySelector('.pick-bar input')"
    )


def check_abstract_sources(page):
    actual = page.js("""(async()=>{
      const code=await (await fetch("./abstracts.js")).text();
      const env={}, paths=[], title="Two robotic grasping methods", text="The authors compare two grasping mechanisms using a controlled experiment.";
      const traced=async(input,opts)=>{
        const u=new URL(input); paths.push(u.href);
        if(opts.credentials!=="omit" || opts.headers?.Authorization || /[.]pdf$/i.test(u.pathname)) throw Error("unexpected request");
        if(u.hostname==="proceedings.mlr.press") return new Response('<html><head><meta name="citation_title" content="Abstract page"></head><body><div class="abstract-content"><p id="abstractText">'+text+'</p><button>Show more</button></div></body></html>',{headers:{"content-type":"text/html"}});
        let body={},status=200;
        if(u.pathname.endsWith("orals-posters.json")) body={results:[{id:11,name:title},{id:12,name:"Another experiment"}]};
        else if(u.pathname.endsWith("-abstracts.json")) body={"11":text,"12":text+" Second."};
        else if(u.hostname==="api.crossref.org" && u.searchParams.get("query.bibliographic")==="Exact title with DOI")
          body={message:{items:[{title:["Exact title with DOI"],DOI:"10.1234/discovered"}]}};
        else if(u.hostname==="api.openalex.org" && u.pathname.endsWith("/10.1234/discovered"))
          body={doi:"https://doi.org/10.1234/discovered",abstract_inverted_index:{An:[0],author:[1],summary:[2],records:[3],this:[4],experiment:[5]}};
        else if(u.hostname==="api.openaire.eu") body={results:[{type:"publication",mainTitle:"Unverified item",descriptions:["zbMATH Open Web Interface contents unavailable due to conflicting licenses."]}]};
        else if(u.hostname==="api.datacite.org") body={data:[{id:"10.5432/dataset",attributes:{types:{resourceTypeGeneral:"Dataset"},titles:[{title:"Unverified item"}],descriptions:[{descriptionType:"Abstract",description:"Research data associated with a different scholarly output."}]}}]};
        else status=404;
        return new Response(JSON.stringify(body),{status,headers:{"content-type":"application/json"}});
      };
      new Function("window","fetch",code)(env,traced);
      const read=env.AtlasAbstracts.read;
      const conference={title,year:2026,venue:"ECCV",url:"https://eccv.ecva.net/virtual/2026/poster/11"};
      const one=await read(conference), two=await read({...conference,title:"Another experiment",url:conference.url.replace("11","12")});
      const discovered=await read({title:"Exact title with DOI",year:2023,url:"https://example.org/paper"});
      const invalid=await read({...conference,title:"Unverified item"}).then(()=>false,()=>true);
      const rendered=await read({title:"Abstract page",year:2021,venue:"AISTATS",url:"https://proceedings.mlr.press/v100/example21.html"});
      return [one.text,two.text,rendered.text,paths.filter(p=>p.endsWith("-abstracts.json")).length,discovered.provider,invalid];
    })()""")
    assert actual[0].startswith("The authors compare")
    assert actual[1] == actual[0] + " Second."
    assert actual[2] == actual[0]
    assert actual[3:] == [1, "OpenAlex 摘要", True]


def check_comparison(page):
    rows = page.js("""[...document.querySelector('.comparison-table').tBodies].map(b=>({
      label:b.querySelector('th').textContent, span:b.querySelector('th').rowSpan,
      items:[...b.rows].map(r=>[...r.querySelectorAll('.comparison-copy')].map(c=>[c.querySelector('.point-index')?.textContent || '',c.lastChild.textContent]))
    }))""")
    assert [r["span"] for r in rows] == [1, 3, 2]
    for index, group in enumerate(rows, 1):
        assert group["label"] == "创新点 " + str(index)
        expected = point_examples(index)
        assert len(group["items"]) == len(expected)
        for n, (cells, point) in enumerate(
            zip(group["items"], expected, strict=True), 1
        ):
            assert [number for number, _ in cells] == (
                [f"{n}."] if len(expected) > 1 else [""]
            ) * 3
            assert [value for _, value in cells] == [
                point["挑战"],
                point["创新点"],
                point["与现有研究的区别"] or "所选论文未提供明确对照",
            ]
    assert page.js(
        "!!(document.querySelector('#study-cards').compareDocumentPosition(document.querySelector('#study-summary')) & 4) && !!(document.querySelector('#study-summary').compareDocumentPosition(document.querySelector('#study-ideas')) & 4)"
    )
    for width in (1440, 390):
        page.command(
            "Emulation.setDeviceMetricsOverride",
            width=width,
            height=850,
            deviceScaleFactor=1,
            mobile=width < 500,
        )
        layout = page.js("""(() => {
            const box=document.querySelector('.comparison-scroll');
            return {aligned:[...box.querySelectorAll('tbody tr')].every(r=>{
                const top=[...r.querySelectorAll('.comparison-copy')].map(c=>c.getBoundingClientRect().top);
                return Math.max(...top)-Math.min(...top)<2;
            }), overflow:box.scrollWidth>box.clientWidth, fits:document.documentElement.scrollWidth<=innerWidth};
        })()""")
        assert layout == {"aligned": True, "overflow": width < 500, "fits": True}, (
            layout
        )
    page.click("[aria-controls='report-2-point-3']")
    assert page.js("document.activeElement.id") == "report-2-point-3"
    assert page.js("document.activeElement.closest('details').open")
    assert (
        page.js("document.activeElement.nextElementSibling.lastChild.textContent")
        == "所选论文未提供明确对照"
    )
    page.command("Emulation.clearDeviceMetricsOverride")


class Model(http.server.BaseHTTPRequestHandler):
    quote = "A controlled evaluation compares visual estimates under occlusion."
    calls = []
    source_headers = []
    block_after = 1
    block_draft = 0
    fail = False
    no_abstract = False
    offline_models = False

    def log_message(self, *_):
        pass

    def send(self, data, status=200):
        body = json.dumps(data, ensure_ascii=False).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Access-Control-Allow-Origin", self.headers.get("Origin", "*"))
        self.send_header("Access-Control-Allow-Headers", "authorization,content-type")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.end_headers()
        self.wfile.write(body)

    def do_OPTIONS(self):
        self.send({})

    def do_GET(self):
        if self.path == "/v1/models":
            assert self.headers.get("Authorization") == "Bearer browser-test-only"
            if Model.offline_models:
                self.send({}, 503)
                return
            self.send({"data": [{"id": "qwen3.8-27b-5090"}]})
            return
        if self.path.startswith("/source?"):
            Model.source_headers.append(self.headers.get("Authorization"))
            url = urllib.parse.urlsplit(
                urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query)["url"][0]
            )
            if Model.no_abstract or url.hostname != "api.crossref.org":
                self.send({}, 404)
                return
            title = urllib.parse.parse_qs(url.query).get("query.bibliographic", [""])[0]
            doi = (
                urllib.parse.unquote(url.path.split("/works/")[-1])
                if "/works/" in url.path
                else "10.1234/sample"
            )
            row = {"DOI": doi, "title": [title], "abstract": self.quote}
            self.send({"message": {"items": [row]}} if title else {"message": row})
            return
        self.send({}, 404)

    def do_POST(self):
        assert self.path == "/v1/chat/completions"
        assert self.headers.get("Authorization") == "Bearer browser-test-only"
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        assert body["model"] == "qwen3.8-27b-5090"
        text = body["messages"][-1]["content"]
        if text == "回复 OK":
            if Model.offline_models or Model.fail:
                self.send({}, 503)
            else:
                self.send({"choices": [{"message": {"content": "OK"}}]})
            return
        if Model.fail:
            self.send({}, 503)
            return
        if body.get("tools"):
            Model.calls.append(("tool", text))
            msg = {
                "role": "assistant",
                "content": None,
                "tool_calls": [
                    {
                        "id": "batch_tool",
                        "type": "function",
                        "function": {
                            "name": "read_selected_abstracts",
                            "arguments": "{}",
                        },
                    }
                ],
            }
        elif "制作阅读卡" in text:
            fields = [
                "研究任务",
                "输入与输出",
                "核心机制",
                "主要贡献",
                "实验与指标",
                "局限",
                "资源",
                "实现细节",
            ]
            Model.calls.append(("card", body["messages"]))
            result = {k: "摘要未说明" for k in fields}
            result["摘要原句"] = self.quote
            msg = {"content": json.dumps(result, ensure_ascii=False)}
            if (
                Model.block_after
                and sum(k == "card" for k, _ in Model.calls) == Model.block_after
            ):
                Model.fail = True
        elif "比较这些" in text:
            Model.calls.append(("compare", text))
            msg = {
                "content": json.dumps(
                    {"比较": "机制比较与反例记录", "证据": ["P1", "P2"]},
                    ensure_ascii=False,
                )
            }
        else:
            if "作为科学复核者" in text:
                result = json.JSONDecoder().raw_decode(text.split("\n", 1)[1])[0][
                    "候选"
                ]
                if result["标题"] in ("研究方案2", "研究方案4"):
                    result.pop("对应项", None)
            else:
                index = sum(k == "draft" for k, _ in Model.calls) + 1
                if Model.block_draft == index:
                    Model.fail = True
                    self.send({}, 503)
                    return
                Model.calls.append(("draft", index))
                result = {
                    k: (
                        "基于所选摘要中的遮挡实验，明确采用匹配样本及控制变量，以独立重复测量检验差异。"
                        + str(index)
                    )
                    for k in [
                        "具体挑战",
                        "已有工作的边界",
                        "创新性",
                        "实现路线",
                        "对照实验",
                        "评价指标",
                        "可证伪条件",
                    ]
                }
                assert "对应项" in text and "同一个问题" in text
                result.update(
                    标题="研究方案" + str(index),
                    证据=["P1"],
                    对应项=point_examples(index),
                )
                if index == 4:
                    result.pop("对应项")
            msg = {"content": json.dumps(result, ensure_ascii=False)}
        self.send({"choices": [{"message": msg}]})


def test_selected_abstracts_navigation_resume_and_download(tmp_path, monkeypatch):
    main(["demo", "--output", str(tmp_path / "demo")])
    site = tmp_path / "demo/site"

    class Files(http.server.SimpleHTTPRequestHandler):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, directory=str(site), **kwargs)

        def log_message(self, *_):
            pass

    Model.calls = []
    Model.source_headers = []
    Model.fail = False
    Model.no_abstract = False
    Model.block_after = 1
    Model.block_draft = 2
    Model.offline_models = False
    monkeypatch.setenv("NO_PROXY", "127.0.0.1,localhost")
    monkeypatch.setenv("no_proxy", "127.0.0.1,localhost")
    profile = tmp_path / "profile"
    downloads = tmp_path / "downloads"
    downloads.mkdir()
    env = dict(os.environ)
    with serve(Files) as origin, serve(Model) as api:
        proc = subprocess.Popen(
            [
                CHROME,
                "--headless",
                "--no-sandbox",
                "--disable-dev-shm-usage",
                "--disable-gpu",
                "--disable-background-networking",
                "--remote-debugging-port=0",
                "--user-data-dir=" + str(profile),
                "about:blank",
            ],
            env=env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        try:
            for _ in range(180):
                if (profile / "DevToolsActivePort").is_file():
                    break
                time.sleep(0.05)
            port = (profile / "DevToolsActivePort").read_text().splitlines()[0]
            tabs = json.load(
                urllib.request.urlopen("http://127.0.0.1:" + port + "/json/list")
            )
            page = Page(tabs[0])
            page.command(
                "Browser.setDownloadBehavior",
                behavior="allow",
                downloadPath=str(downloads),
            )
            page.command(
                "Page.addScriptToEvaluateOnNewDocument",
                source="""const nativeFetch=fetch.bind(window);
                window.fetch=(input,opts)=>{const u=new URL(typeof input==="string"?input:input.url||input,document.baseURI);
                if(u.protocol==="https:")return nativeFetch(%s+"/source?url="+encodeURIComponent(u.href),opts);
                return nativeFetch(input,opts);};"""
                % json.dumps(api),
            )
            page.command("Page.navigate", url=origin)
            page.wait(
                "!!document.querySelector('.cloud-link') && !!document.querySelector('.pick-bar input')"
            )
            check_abstract_sources(page)
            check_paper_picker(page, origin)
            assert page.js("document.querySelector('#idea-modes').hidden")
            page.click(".pick-bar input")
            page.wait("AtlasSelection.size()===22")
            page.click(".directory-papers summary")
            page.wait(
                "document.querySelectorAll('.directory-rows input[data-pick]').length===20"
            )
            page.click(".directory-papers nav button:nth-child(2)")
            page.wait(
                "document.querySelectorAll('.directory-rows input[data-pick]:checked').length===2"
            )
            page.click(".pick-bar input")
            page.wait("AtlasSelection.size()===0")
            page.click(".directory-rows input[data-pick]")
            page.wait("AtlasSelection.size()===1")
            page.click(".directory-rows li:nth-child(2) input[data-pick]")
            page.wait("AtlasSelection.size()===2")
            page.click("#search-nav")
            page.click("#idea-tab")

            def config():
                page.js(
                    "document.querySelector('#model-url').value="
                    + json.dumps(api + "/v1")
                    + ";document.querySelector('#model-key').value='browser-test-only'"
                )

            submitted = page.js("AtlasSelection.ids()")
            extra = page.js(
                "AtlasSelection.get('ids',{}).then(ids=>ids.find(x=>!AtlasSelection.has(x)))"
            )
            assert extra
            config()
            page.click("#study-start")
            page.wait(
                "(async()=>{const j=await AtlasStudy.current();return j?.status==='paused'&&j.cursor===1})()"
            )
            page.click("#choose-papers")
            page.wait("document.querySelector('#idea-modes').hidden")
            page.click("#search-nav")
            page.click("#idea-tab")
            page.wait(
                "document.querySelector('#study-count').textContent.includes('共 2 篇')"
            )
            page.command("Page.reload")
            page.wait(
                "!!window.AtlasStudy && !document.querySelector('#ideas-panel').hidden"
            )
            assert page.js("document.querySelector('#model-key').value") == ""
            assert (
                page.js("AtlasSelection.ready().then(()=>AtlasSelection.size())") == 2
            )
            Model.fail = False
            config()
            page.wait("!document.querySelector('#study-resume').hidden")
            page.click("#study-resume")
            page.wait(
                "AtlasStudy.current().then(j=>j?.status==='paused' && j.ideas.length===1)"
            )
            page.wait(
                "document.querySelectorAll('.comparison-table tbody').length===3 && document.querySelectorAll('.point-pending').length===2"
            )
            assert sum(k == "compare" for k, _ in Model.calls) == 1
            page.command("Page.reload")
            page.wait(
                "!!window.AtlasStudy && !document.querySelector('#ideas-panel').hidden"
            )
            assert page.js("document.querySelector('#model-key').value") == ""
            # A paper picked after the freeze belongs to the next run.
            page.js("AtlasSelection.select(" + json.dumps([extra]) + ",true)")
            Model.block_draft = 0
            Model.fail = False
            config()
            page.wait("!document.querySelector('#study-resume').hidden")
            page.click("#study-resume")
            page.wait(
                "(async()=>{const j=await AtlasStudy.current();return j?.status==='done' && j.ideas.length===3})()"
            )
            assert sum(k == "compare" for k, _ in Model.calls) == 1
            assert [v for k, v in Model.calls if k == "draft"] == [1, 2, 3]
            page.wait("document.querySelectorAll('.idea-result').length===3")
            page.wait("AtlasSelection.size()===1")
            assert page.js("AtlasSelection.ids()") == [extra]
            check_comparison(page)
            page.click("#study-download")
            for _ in range(100):
                if list(downloads.glob("*.md")):
                    break
                time.sleep(0.05)
            report = next(downloads.glob("*.md")).read_text()
            assert all(
                x in report
                for x in [
                    "研究方案1",
                    "研究方案2",
                    "研究方案3",
                    "具体挑战",
                    "创新性",
                    "P2",
                ]
            )
            for idx in range(1, 4):
                for n, point in enumerate(point_examples(idx), 1):
                    delta = point["与现有研究的区别"] or "所选论文未提供明确对照"
                    label = "创新点 " + str(idx) if n == 1 else ""
                    cells = [
                        (f"{n}. " if len(point_examples(idx)) > 1 else "")
                        + text.replace("|", "\\|")
                        for text in (point["挑战"], point["创新点"], delta)
                    ]
                    assert "| " + " | ".join([label, *cells]) + " |" in report
                    section = report.split(
                        f"### 创新点 {idx} · 第 {n} 项\n"
                        if len(point_examples(idx)) > 1
                        else "### 方案说明\n",
                        1,
                    )[1].split("\n### ", 1)[0]
                    assert all(
                        value in section
                        for value in (
                            point["挑战"],
                            point["创新点"],
                            delta,
                            point["说明"],
                        )
                    )
            assert sum(k == "card" for k, _ in Model.calls) == 2
            assert any(
                m["role"] == "tool" for k, v in Model.calls if k == "card" for m in v
            )
            assert all(v is None for v in Model.source_headers)
            before_legacy = list(Model.calls)
            page.click("#study-history > summary")
            page.wait("!!document.querySelector('#study-history .history-entry')")
            page.click("#study-history .history-entry > summary")
            page.wait(
                "document.querySelectorAll('#study-history .idea-result').length===3"
            )
            assert (
                page.js(
                    "document.querySelectorAll('#study-history .study-card').length"
                )
                == 2
            )
            assert page.js(
                "!!document.querySelector('#study-history button[aria-controls^=history-]')"
            )
            page.click("#study-history .history-entry button[aria-controls]")
            assert page.js("document.activeElement.id.startsWith('history-')")
            page.click("#study-history > summary")
            page.wait("!document.querySelector('#study-history .history-entry')")

            old_reports = [
                {
                    "具体挑战": "遮挡容易导致误差。还有其他原因。",
                    "创新性": "1. 增加时序检查。相比 P1，本方案检查前后帧的一致性。",
                    "已有工作的边界": "P1 记录了遮挡。",
                },
                {
                    "具体挑战": "挑战1：强光反射。\n挑战2：暗部噪声。",
                    "创新性": "针对挑战2：降低噪声。\n针对挑战1：识别反光。",
                    "已有工作的边界": "针对挑战1：相比 P1，加入光照复核。",
                },
                {
                    "具体挑战": "1. 光照。\n2. 噪声。",
                    "创新性": "1. 独立列出的步骤。\n2. 不明确的次序。",
                    "已有工作的边界": "缺少配对说明。",
                },
            ]
            page.js(
                """(async(oldReports)=>{
                const j=await AtlasStudy.current();
                j.ideas.forEach((idea,i)=>{delete idea.对应项;Object.assign(idea,oldReports[i]);});
                await AtlasSelection.put('runs',j.id,j);
            })("""
                + json.dumps(old_reports, ensure_ascii=False)
                + ")"
            )
            page.command("Page.reload")
            page.wait("document.querySelectorAll('.comparison-table tbody').length===3")
            legacy = page.js(
                "[...document.querySelector('.comparison-table').tBodies].map(b=>[...b.rows].map(r=>[...r.querySelectorAll('.comparison-copy')].map(c=>c.lastChild.textContent)))"
            )
            assert legacy[0] == [
                [
                    "遮挡容易导致误差。",
                    "增加时序检查。",
                    "相比 P1，本方案检查前后帧的一致性。",
                ]
            ]
            assert legacy[1] == [
                ["强光反射。", "识别反光。", "相比 P1，加入光照复核。"],
                ["暗部噪声。", "降低噪声。", "所选论文未提供明确对照"],
            ]
            assert all(row[1] == "原报告未标明此项对应的具体做法" for row in legacy[2])
            assert Model.calls == before_legacy
            assert page.js("document.querySelector('#model-key').value") == ""
            config()
            previous = page.js("AtlasStudy.current().then(x=>x.id)")
            page.js("AtlasSelection.select(" + json.dumps([extra]) + ",false)")
            page.js("AtlasSelection.select(" + json.dumps(submitted) + ",true)")

            Model.offline_models = True
            page.wait("!document.querySelector('#study-start').disabled")
            page.click("#study-start")
            page.wait(
                "document.querySelector('#study-notice').textContent.includes('503')"
            )
            failed_id = page.js("AtlasStudy.current().then(x=>x.id)")
            assert failed_id != previous
            assert page.js("AtlasSelection.size()") == 2
            page.click("#study-archive")
            page.wait("AtlasStudy.current().then(x=>!x)")
            Model.offline_models = False

            other_id = page.command(
                "Target.createTarget", url=origin + "/?view=search#ideas"
            )["targetId"]
            targets = json.load(
                urllib.request.urlopen("http://127.0.0.1:" + port + "/json/list")
            )
            other = Page(next(t for t in targets if t["id"] == other_id))
            other.wait("!!window.AtlasStudy")
            other.js(
                "void navigator.locks.request('paper-atlas-active-research',()=>new Promise(r=>window.releaseTestLock=r))"
            )
            other.wait("!!window.releaseTestLock")
            page.click("#study-start")
            page.wait(
                "document.querySelector('#study-notice').textContent.includes('另一个标签页')"
            )
            assert page.js("AtlasStudy.current()") is None
            other.js("releaseTestLock()")
            # Hold an actual browser request at the model boundary; stopping must abort it
            # across tabs, survive online events and release the lock for explicit resume.
            page.js("""window.savedFetch = window.fetch;
                window.blocks = 0; window.aborts = 0;
                window.fetch = (input,opts) => {
                  if (String(input).endsWith('/chat/completions')) {
                    window.blocks++;
                    return new Promise((resolve,reject)=>opts.signal.addEventListener('abort',()=>{
                      window.aborts++;reject(new DOMException('aborted','AbortError'));
                    },{once:true}));
                  }
                  return savedFetch(input,opts);
                }""")
            page.click("#study-start")
            page.wait("window.blocks===1")
            other.wait("!document.querySelector('#study-stop').hidden")
            other.click("#study-stop")
            page.wait(
                "AtlasStudy.current().then(j=>j?.status==='stopped' && !AtlasStudy.isRunning() && window.aborts===1)"
            )
            stopped = page.js("AtlasStudy.current().then(j=>j.id)")
            page.js("window.dispatchEvent(new Event('online'))")
            assert page.js("AtlasStudy.current().then(j=>[j.status,blocks])") == [
                "stopped",
                1,
            ]
            page.wait("!document.querySelector('#study-resume').hidden")
            page.click("#study-resume")
            page.wait("window.blocks===2")
            other.wait("!document.querySelector('#study-archive').hidden")
            other.click("#study-archive")
            page.wait(
                "AtlasStudy.current().then(j=>!j && window.aborts===2 && !AtlasStudy.isRunning())"
            )
            assert page.js(
                "AtlasSelection.read('runs',"
                + json.dumps(stopped)
                + ").then(j=>[j.status,j.cursor])"
            ) == ["archived", 0]
            assert set(page.js("AtlasSelection.ids()")) == set(submitted)
            page.js("window.fetch=window.savedFetch")
            page.command("Target.closeTarget", targetId=other_id)
            Model.no_abstract = True
            Model.block_after = 0
            page.click("#study-start")
            page.wait("AtlasStudy.current().then(x=>x?.status==='needs_abstract')")
            assert page.js("AtlasStudy.current().then(x=>x.ideas.length)") == 0
            page.wait("!document.querySelector('#supplement-form').hidden")
            page.js(
                "document.querySelector('#supplement-index').value='1';document.querySelector('#supplement-url').value='https://example.org/abstract';document.querySelector('#supplement-text').value="
                + json.dumps(Model.quote)
                + ";document.querySelector('#supplement-form').requestSubmit()"
            )
            page.wait(
                "AtlasStudy.current().then(x=>x?.status==='done'&&x.read===1&&x.missing===1)"
            )
            assert (
                page.js("AtlasStudy.current().then(j=>j.ideas[0].对应项.length)") == 1
            )
            assert [v for k, v in Model.calls if k == "draft"] == [1, 2, 3, 4, 5, 6]
            page.js("window.fetch=()=>Promise.reject(new TypeError('Failed to fetch'))")
            page.js("document.querySelector('#model-config').requestSubmit()")
            page.wait(
                "document.querySelector('#connection-note').textContent.includes('OPTIONS')"
            )
            note = page.js("document.querySelector('#connection-note').textContent")
            assert api + "/v1/models" in note and "401" in note and "HTTPS" in note
            assert not page.errors, page.errors
        finally:
            proc.terminate()
            proc.wait(timeout=10)
