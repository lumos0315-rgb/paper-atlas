"""Verified scholarly host registry and bounded metadata requests."""

from contextlib import contextmanager
from email.utils import parsedate_to_datetime
import html
import json
import os
from pathlib import Path
import re
import time
import unicodedata
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from . import core
from paper_trends.common import ROOT as PROJECT

REGISTRY = PROJECT / "assets" / "scholarly-sources.md"


def registry():
    sites = {}
    for line in REGISTRY.read_text().splitlines():
        if not line.startswith("|"):
            continue
        fields = [s.strip() for s in line.strip("|").split("|")]
        if len(fields) == 5 and re.fullmatch("[a-z]+", fields[0]):
            links = re.findall(r"\((https://[^)]+)\)", fields[4])
            sites[fields[0]] = {
                "name": fields[1],
                "role": fields[2],
                "hosts": fields[3].split(","),
                "url": links[0],
                "papers": [
                    u for u in links[1:] if u.startswith("https://arxiv.org/abs/")
                ],
            }
    if not {"arxiv", "openalex", "crossref"} <= sites.keys():
        raise ValueError("学术来源清单缺少综合检索来源")
    return sites


def allowed(url, hosts):
    try:
        u = urlsplit(url)
        return (
            u.scheme == "https"
            and u.hostname in hosts
            and u.username is None
            and u.password is None
            and u.port in (None, 443)
        )
    except ValueError:
        return False


class RestrictedRedirect(HTTPRedirectHandler):
    def __init__(self, hosts):
        self.hosts = hosts

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not allowed(newurl, self.hosts):
            raise ValueError("重定向超出本次来源范围")
        redirected = super().redirect_request(req, fp, code, msg, headers, newurl)
        if redirected and urlsplit(req.full_url).hostname != urlsplit(newurl).hostname:
            for key in ("Authorization", "X-api-key"):
                redirected.remove_header(key)
        return redirected


class SiteUnavailable(RuntimeError):
    def __init__(self, reason, retry_at=0):
        super().__init__(reason)
        self.retry_at = retry_at


def retry_time(value):
    try:
        return time.time() + max(1, float(value))
    except (ValueError, TypeError):
        try:
            return parsedate_to_datetime(value).timestamp()
        except (ValueError, TypeError, OverflowError):
            return time.time() + 60


@contextmanager
def response(url, hosts, headers=None):
    if not allowed(url, hosts):
        raise ValueError("地址未在学术来源清单中")
    host = urlsplit(url).hostname
    opener = build_opener(RestrictedRedirect(hosts))
    try:
        with core.resource_lock("scholarly-hosts/" + host):
            marker = core.ROOT / "runtime/scholarly-hosts" / (host + ".json")
            last = json.loads(marker.read_text()) if marker.exists() else {}
            if last.get("retry_at", 0) > time.time():
                raise SiteUnavailable("来源要求稍后重试", last["retry_at"])
            time.sleep(max(0, last.get("at", 0) + 1 - time.time()))
            core.atomic_json(marker, {"at": time.time()})
            req = Request(
                url,
                headers={
                    "User-Agent": "EmbodiedResearch/1.0 (academic discovery)",
                    **(headers or {}),
                },
            )
            try:
                with opener.open(req, timeout=15) as result:
                    yield result
            except HTTPError as error:
                if error.code == 429 or (
                    error.code == 503 and error.headers.get("Retry-After")
                ):
                    until = retry_time(error.headers.get("Retry-After"))
                    core.atomic_json(marker, {"at": time.time(), "retry_at": until})
                    raise SiteUnavailable("HTTP " + str(error.code), until) from error
                raise
    except HTTPError as error:
        raise SiteUnavailable("HTTP " + str(error.code)) from error
    except (TimeoutError, URLError, ConnectionError) as error:
        raise SiteUnavailable(type(error).__name__) from error


def get(site, path, params=None):
    sites = registry()
    hosts = sites[site]["hosts"]
    params = dict(params or {})
    headers = {}
    if site == "openalex" and os.getenv("OPENALEX_API_KEY"):
        params["api_key"] = os.environ["OPENALEX_API_KEY"]
    if site == "semanticscholar" and os.getenv("SEMANTIC_SCHOLAR_API_KEY"):
        headers["x-api-key"] = os.environ["SEMANTIC_SCHOLAR_API_KEY"]
    if site == "openreview" and os.getenv("OPENREVIEW_TOKEN"):
        headers["Authorization"] = "Bearer " + os.environ["OPENREVIEW_TOKEN"]
    url = "https://" + hosts[0] + path + ("?" + urlencode(params) if params else "")
    with response(url, hosts, headers) as result:
        data = result.read(4 * 1024 * 1024 + 1)
    if len(data) > 4 * 1024 * 1024:
        raise ValueError("学术元数据超出单次读取范围")
    return data if site == "arxiv" else json.loads(data)


def clean(text):
    return " ".join(html.unescape(re.sub("<[^>]+>", " ", str(text or ""))).split())


def norm(title):
    return "".join(
        ch for ch in unicodedata.normalize("NFKC", title).casefold() if ch.isalnum()
    )
