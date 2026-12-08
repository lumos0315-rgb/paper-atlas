"""Provision a fixed, account-owned research endpoint using a one-time terminal authorization."""

import getpass
import hashlib
import json
import os
import re
import secrets
import sys

import requests

from .atlas_idea_service import PRIVATE, Research, secret_file
from .common import ROOT, write_json

API = "https://api.cloudflare.com/client/v4"


def call(session, method, path, *, missing=False, **kw):
    r = session.request(
        method, API + path, allow_redirects=False, timeout=(12, 50), **kw
    )
    try:
        reply = r.json()
    except ValueError:
        raise RuntimeError(f"Cloudflare HTTP {r.status_code}") from None
    if missing and (
        r.status_code == 404
        or any(e.get("code") in (10007, 10090) for e in reply.get("errors", []))
    ):
        return None
    if not r.ok or not reply.get("success", False):
        details = " / ".join(
            str(e.get("message", ""))[:220] for e in reply.get("errors", [])
        )
        raise RuntimeError(f"Cloudflare HTTP {r.status_code} {details}")
    return reply.get("result")


def connect(token):
    origin = os.environ.get("PAPER_ATLAS_SITE_ORIGIN", "").rstrip("/")
    if not re.fullmatch(r"https://[a-zA-Z0-9.-]+", origin):
        raise ValueError(
            "Set PAPER_ATLAS_SITE_ORIGIN to the HTTPS origin of your atlas."
        )
    research = Research()
    pairing = secret_file(
        PRIVATE / "relay-secret.txt",
        lambda: (secrets.token_urlsafe(40) + "\n").encode(),
    ).strip()
    thumb = hashlib.sha256(pairing).hexdigest()
    name = "paper-atlas-research-" + thumb[:6]
    with requests.Session() as s:
        s.headers["Authorization"] = "Bearer " + token
        accounts = call(s, "GET", "/accounts", params={"per_page": 50})
        if not accounts:
            raise RuntimeError(
                "此令牌无法读取账户。请使用“编辑 Cloudflare Workers”模板并选择刚注册的账户。"
            )
        if len(accounts) > 1:
            for i, a in enumerate(accounts, 1):
                print(i, a["name"])
            choice = int(input("请输入要使用的账户编号：")) - 1
            if choice not in range(len(accounts)):
                raise ValueError("账户编号无效")
        else:
            choice = 0
        account = accounts[choice]
        if not re.fullmatch(r"[a-f0-9]{32}", account["id"]):
            raise ValueError("账户编号无效")
        base = "/accounts/" + account["id"] + "/workers"
        sub = call(s, "GET", base + "/subdomain", missing=True) or {}
        if not sub.get("subdomain"):
            label = (
                "paper-atlas-" + hashlib.sha256(account["id"].encode()).hexdigest()[:9]
            )
            sub = call(s, "PUT", base + "/subdomain", json={"subdomain": label})
        suffix = sub["subdomain"]
        if not re.fullmatch(r"[a-z0-9-]{1,63}", suffix):
            raise ValueError("Cloudflare 子域名格式无效")
        target = base + "/scripts/" + name
        old = call(s, "GET", target + "/settings", missing=True)
        if old is not None and not any(
            b.get("name") == "WORKER_KEY_SHA256" and b.get("text") == thumb
            for b in old.get("bindings", [])
        ):
            raise RuntimeError("目标 Worker 已被另一个应用使用，请保留原应用。")
        gateway = ROOT / "research-gateway"
        cfg = json.loads((gateway / "wrangler.jsonc").read_text())
        meta = {
            "main_module": "worker.mjs",
            "compatibility_date": cfg["compatibility_date"],
            "bindings": [
                {
                    "name": "LAB",
                    "type": "durable_object_namespace",
                    "class_name": "ResearchConnection",
                },
                {"name": "WORKER_KEY_SHA256", "type": "plain_text", "text": thumb},
                {"name": "ATLAS_ORIGIN", "type": "plain_text", "text": origin},
            ],
            "observability": {"enabled": False},
        }
        if old is None:
            meta["migrations"] = {
                "new_tag": "v1",
                "new_sqlite_classes": ["ResearchConnection"],
            }
        call(
            s,
            "PUT",
            target,
            files={
                "metadata": (None, json.dumps(meta), "application/json"),
                "worker.mjs": (
                    "worker.mjs",
                    (gateway / "worker.mjs").read_bytes(),
                    "application/javascript+module",
                ),
            },
        )
        call(
            s,
            "POST",
            target + "/subdomain",
            json={"enabled": True, "previews_enabled": False},
        )
    endpoint = "https://" + name + "." + suffix + ".workers.dev"
    write_json(
        PRIVATE / "public-config.json",
        {"endpoint": endpoint, "publicKey": research.public_key()},
    )
    print("固定入口已创建：" + endpoint + "\n授权完成。可以关闭这个终端。")


if __name__ == "__main__":
    token = os.environ.get("CLOUDFLARE_API_TOKEN", "")
    if not token:
        if not sys.stdin.isatty():
            sys.exit("请在你自己的服务器终端里运行此命令。")
        token = getpass.getpass(
            "粘贴 Cloudflare API 令牌后回车（输入不显示）："
        ).strip()
    if not token:
        sys.exit("没有输入令牌。")
    try:
        connect(token)
    except (OSError, ValueError, KeyError, RuntimeError) as e:
        sys.exit(str(e).replace(token, "[hidden]"))
