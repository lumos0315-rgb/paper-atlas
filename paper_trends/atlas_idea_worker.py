"""Connect the lab's research skill to its fixed online-only gateway."""

from __future__ import annotations

import json
import sys
import time
from contextlib import closing
from urllib.parse import urlsplit

import websocket

from .atlas_idea_service import ID, PRIVATE, Research

from .common import RESEARCH, read_json


def dispatch(research, msg):
    op = msg.get("op")
    if op == "health":
        return 200, research.health(msg.get("nonce", ""))
    if op == "submit" and isinstance(msg.get("body"), dict):
        return research.submit(msg["body"], msg.get("token", ""))
    if op == "result" and ID.fullmatch(msg.get("id", "")):
        return research.result(msg["id"], msg.get("token", ""))
    raise ValueError("Unsupported request")


def run():
    research = Research()
    token = (PRIVATE / "relay-secret.txt").read_text().strip()
    endpoint = urlsplit(read_json(PRIVATE / "public-config.json")["endpoint"])
    if (
        endpoint.scheme != "https"
        or not endpoint.hostname
        or endpoint.username
        or endpoint.path not in ("", "/")
    ):
        raise ValueError("Invalid research endpoint")
    retry = 2
    while True:
        try:
            with closing(
                websocket.create_connection(
                    "wss://" + endpoint.netloc + "/worker",
                    timeout=12,
                    suppress_origin=True,
                    header=["Authorization: Bearer " + token],
                )
            ) as ws:
                print("Research worker connected", flush=True)
                retry = 2
                awaiting_pong = False
                while True:
                    try:
                        msg = json.loads(ws.recv())
                    except websocket.WebSocketTimeoutException:
                        if awaiting_pong:
                            raise
                        ws.send('{"ping":1}')
                        awaiting_pong = True
                        continue
                    awaiting_pong = False
                    if msg.get("pong"):
                        continue
                    try:
                        code, data = dispatch(research, msg)
                    except (ValueError, TypeError, KeyError):
                        code, data = 400, {"message": "研究问题或范围格式无效"}
                    except Exception:
                        code, data = 503, {"message": "创新点功能暂不可用"}
                    ws.send(
                        json.dumps(
                            {"ref": msg["ref"], "code": code, "data": data},
                            ensure_ascii=False,
                        )
                    )
        except (OSError, ValueError, websocket.WebSocketException) as exc:
            print("Research worker reconnecting", type(exc).__name__, flush=True)
            time.sleep(retry)
            retry = min(60, retry * 2)


if __name__ == "__main__":
    run()
