"""Paper Atlas public catalogue, local browser and research entry points."""

from __future__ import annotations

import argparse
import importlib.util
import json
import tempfile
from contextlib import contextmanager
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

from .common import ROOT
from .public_catalogue import hosted_reader, local_reader, restore


@contextmanager
def new_directory(target):
    target = Path(target).expanduser().resolve()
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.exists():
        raise FileExistsError(f"Choose a new output directory: {target}")
    with tempfile.TemporaryDirectory(dir=target.parent, prefix=".paper-atlas-") as temp:
        work = Path(temp) / "output"
        work.mkdir()
        yield work
        work.rename(target)


def export(snapshot, site, config=None):
    spec = importlib.util.spec_from_file_location(
        "paper_atlas_export", ROOT / "huggingface-space/build.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.build(snapshot, site, ideas_config=config)


def prepare(args):
    if args.command == "demo":
        read = local_reader(ROOT / "examples/catalogue")
        source = {"sample": True}
    elif args.from_directory:
        read = local_reader(args.from_directory)
        source = {"local_public_directory": True}
    else:
        read, source = hosted_reader(args.revision)
    with new_directory(args.output) as work:
        manifest = restore(read, work / "snapshot", source)
        if not args.snapshot_only:
            site = work / "site"
            site.mkdir()
            export(work / "snapshot", site)
    print(
        f"{manifest['total']:,} papers | {manifest['generation']} | {args.output.resolve()}"
    )


class SiteHandler(SimpleHTTPRequestHandler):
    def list_directory(self, path):
        self.send_error(404)


def serve(args):
    base = args.output.resolve()
    site = base / "site"
    if not (site / "data/catalog.json").is_file():
        raise ValueError("Run demo or fetch first and pass its directory as --output.")
    handler = SiteHandler
    research = None
    if args.research:
        from .atlas_idea_service import API, Research

        research = Research(snapshot=base / "snapshot")

        class LocalSite(SiteHandler):
            route = API.route
            send_json = API.send_json
            do_POST = API.do_POST
            do_OPTIONS = API.do_OPTIONS

            def do_GET(self):
                path = urlsplit(self.path).path
                if path == "/ideas-config.json":
                    self.send_json(
                        200,
                        {
                            "endpoint": "./",
                            "publicKey": self.server.research.public_key(),
                        },
                    )
                elif path.startswith("/api/ideas/"):
                    self.route(False)
                else:
                    super().do_GET()

            def log_message(self, fmt, *values):
                pass

        handler = LocalSite
    with ThreadingHTTPServer(
        ("127.0.0.1", args.port), partial(handler, directory=site)
    ) as server:
        port = server.server_port
        server.research = research
        server.origins = {f"http://127.0.0.1:{port}", f"http://localhost:{port}"}
        print(f"http://127.0.0.1:{port}/", flush=True)
        if research:
            print(
                f"Local invitation file: {research.folder / 'invite.txt'}", flush=True
            )
        server.serve_forever()


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    for name, description in (
        ("demo", "Build a real-paper sample"),
        ("fetch", "Restore a public catalogue edition"),
    ):
        command = commands.add_parser(name, help=description)
        command.add_argument("--output", type=Path, default=Path(".atlas") / name)
        command.add_argument("--snapshot-only", action="store_true")
        if name == "fetch":
            inputs = command.add_mutually_exclusive_group()
            inputs.add_argument(
                "--revision", help="Pin a full public Hugging Face commit SHA"
            )
            inputs.add_argument(
                "--from-directory",
                type=Path,
                help="Local directory containing catalog.json",
            )
        command.set_defaults(action=prepare)
    browser = commands.add_parser("serve", help="Serve a prepared site on localhost")
    browser.add_argument("--output", type=Path, default=Path(".atlas/demo"))
    browser.add_argument("--port", type=int, default=8000)
    browser.add_argument(
        "--research",
        action="store_true",
        help="Enable your own invite-only research service",
    )
    browser.set_defaults(action=serve)
    build = commands.add_parser(
        "export", help="Export an existing snapshot as a static website"
    )
    build.add_argument("--snapshot", type=Path, required=True)
    build.add_argument("--output", type=Path, required=True)
    build.add_argument(
        "--ideas-config",
        type=Path,
        help="Public HTTPS endpoint and public verification key",
    )
    ideas = commands.add_parser(
        "atlas-ideas", help="Research a question using local Qwen and public literature"
    )
    ideas.add_argument("--snapshot", type=Path, required=True)
    ideas.add_argument("--question", required=True)
    ideas.add_argument("--output", type=Path, required=True)
    ideas.add_argument("--venue", default="")
    ideas.add_argument("--year", type=int)
    ideas.add_argument("--node", default="root")
    args = parser.parse_args(argv)
    if args.command == "export":
        with new_directory(args.output) as output:
            total = export(args.snapshot, output, args.ideas_config)
        print(f"{total:,} papers exported to {args.output.resolve()}")
    elif args.command == "atlas-ideas":
        from embodied_research.atlas_ideas import run

        print(json.dumps(run(args), ensure_ascii=False, indent=2))
    else:
        args.action(args)


if __name__ == "__main__":
    main()
