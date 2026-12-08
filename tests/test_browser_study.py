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
                result = json.loads(text.split("\n", 1)[1])["候选"]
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
                result.update(标题="研究方案" + str(index), 证据=["P1"])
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

            config()
            page.click("#study-start")
            page.wait(
                "(async()=>{const j=await AtlasStudy.current();return j?.status==='paused'&&j.cursor===1})()"
            )
            page.click("#browse-nav")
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
            assert sum(k == "compare" for k, _ in Model.calls) == 1
            page.command("Page.reload")
            page.wait(
                "!!window.AtlasStudy && !document.querySelector('#ideas-panel').hidden"
            )
            assert page.js("document.querySelector('#model-key').value") == ""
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
            assert sum(k == "card" for k, _ in Model.calls) == 2
            assert any(
                m["role"] == "tool" for k, v in Model.calls if k == "card" for m in v
            )
            assert all(v is None for v in Model.source_headers)
            previous = page.js("AtlasStudy.current().then(x=>x.id)")
            Model.offline_models = True
            page.click("#study-start")
            page.wait(
                "document.querySelector('#study-notice').textContent.includes('503')"
            )
            assert page.js("AtlasStudy.current().then(x=>x.id)") == previous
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
            assert page.js("AtlasStudy.current().then(x=>x.id)") == previous
            other.js("releaseTestLock()")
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
