"""Command line: ingest, ask, alert, serve, eval."""

from __future__ import annotations

import argparse
import json
import sys
from dataclasses import asdict, replace
from pathlib import Path

from .config import Settings


def _print_result(result) -> None:
    a = result.answer
    if not a.covered:
        print(f"Not covered by the runbooks ({a.refusal_reason}).")
    for n, step in enumerate(a.steps, start=1):
        marks = " ".join(f"[{c}]" for c in step.citations)
        print(f"{n}. {step.text} {marks}")
    print(
        f"\nmode={result.mode} generator={a.generator}"
        + (f" fallback={a.fallback_reason}" if a.fallback_reason else "")
    )
    for hit in result.hits:
        print(f"  {hit.score:8.3f}  {hit.section.id}")


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(prog="runbook-assistant", description=__doc__)
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("ingest", help="index data/corpus (incremental)")
    p.add_argument("--embedder", choices=["fastembed", "hash", "none"], default=None)

    for name in ("ask", "alert"):
        p = sub.add_parser(name)
        p.add_argument("text", help="the question" if name == "ask" else "alert as JSON, or - for stdin")
        p.add_argument("--mode", default=None)
        p.add_argument("--llm", choices=["auto", "ollama", "none"], default=None)

    p = sub.add_parser("serve", help="run the HTTP service")
    p.add_argument("--host", default="127.0.0.1")
    p.add_argument("--port", type=int, default=8080)

    sub.add_parser("eval", help="run the evaluation: `runbook-assistant eval --help`")

    argv = sys.argv[1:] if argv is None else argv
    if argv[:1] == ["eval"]:  # the eval sub-command has its own parser
        from .evaluate import main as eval_main

        eval_main(argv[1:])
        return
    args = ap.parse_args(argv)
    settings = Settings()

    if args.cmd == "ingest":
        from .embed import load_embedder
        from .ingest import ingest
        from .store import Store

        backend = args.embedder or settings.embed_backend
        stats = ingest(
            Store(settings.index_path),
            Path(settings.corpus_dir),
            Path(settings.sources_file),
            load_embedder(backend, settings.model_cache),
        )
        print(json.dumps(asdict(stats) | {"index": settings.index_path, "embedder": backend}))
    elif args.cmd in ("ask", "alert"):
        from .pipeline import Pipeline
        from .query import Alert

        if args.llm:
            settings = replace(settings, llm=args.llm)
        pipeline = Pipeline.from_settings(settings)
        if args.cmd == "ask":
            _print_result(pipeline.ask(args.text, mode=args.mode))
        else:
            payload = json.loads(sys.stdin.read() if args.text == "-" else args.text)
            _print_result(pipeline.alert(Alert(**payload), mode=args.mode))
    elif args.cmd == "serve":
        import uvicorn

        uvicorn.run(
            "runbook_assistant.service:app_from_env",
            factory=True,
            host=args.host,
            port=args.port,
            log_level="warning",
        )


if __name__ == "__main__":
    main()
