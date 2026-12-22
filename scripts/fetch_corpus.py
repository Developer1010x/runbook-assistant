#!/usr/bin/env python3
"""Rebuild data/corpus from the public sources pinned in data/sources.json.

Each source is a git repository pinned to a commit. Only the listed paths are
checked out (sparse, blob-filtered clone), so the Kubernetes website and the GitLab
runbooks repository are not downloaded in full. The licence file of every source is
copied next to its documents and a manifest with per-file SHA-256 is written.

    python scripts/fetch_corpus.py                # corpus sources only
    python scripts/fetch_corpus.py --eval-sources # also the alert-rule sources

Standard library only. Needs `git` on PATH and network access.
"""

from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import re
import shutil
import subprocess
from pathlib import Path, PurePosixPath

ROOT = Path(__file__).resolve().parent.parent
SOURCES = ROOT / "data" / "sources.json"
CORPUS = ROOT / "data" / "corpus"
UPSTREAM = ROOT / ".cache" / "upstream"


def git(*args: str, cwd: Path) -> str:
    done = subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True, timeout=600)
    return done.stdout.strip()


def sparse_dirs(patterns: list[str]) -> list[str]:
    """Directory prefixes (the part of each glob before the first wildcard)."""
    dirs = set()
    for pat in patterns:
        parts = []
        for part in PurePosixPath(pat).parts:
            if any(ch in part for ch in "*?["):
                break
            parts.append(part)
        prefix = "/".join(parts)
        # A pattern with no wildcard names a file: check out its directory.
        if prefix == pat:
            prefix = str(PurePosixPath(pat).parent)
        dirs.add(prefix)
    return sorted(dirs)


def checkout(source: dict) -> Path:
    dest = UPSTREAM / source["name"]
    if not (dest / ".git").exists():
        dest.mkdir(parents=True, exist_ok=True)
        git("init", "-q", cwd=dest)
        git("remote", "add", "origin", source["repo"], cwd=dest)
    git(
        "sparse-checkout",
        "set",
        "--no-cone",
        f"/{source['licence_file']}",
        *[f"/{d}/" for d in sparse_dirs(source["include"])],
        cwd=dest,
    )
    if not _has_head(dest) or git("rev-parse", "HEAD", cwd=dest) != source["commit"]:
        git("fetch", "-q", "--depth", "1", "--filter=blob:none", "origin", source["commit"], cwd=dest)
        git("checkout", "-q", "--detach", "FETCH_HEAD", cwd=dest)
    else:
        git("checkout", "-q", "--detach", "HEAD", cwd=dest)
    head = git("rev-parse", "HEAD", cwd=dest)
    if head != source["commit"]:
        raise SystemExit(f"{source['name']}: expected {source['commit']}, got {head}")
    return dest


def _has_head(repo: Path) -> bool:
    done = subprocess.run(["git", "rev-parse", "--verify", "-q", "HEAD"], cwd=repo, capture_output=True)
    return done.returncode == 0


def selected(repo: Path, source: dict) -> list[Path]:
    files: set[Path] = set()
    for pat in source["include"]:
        files.update(p for p in repo.glob(pat) if p.is_file() and not p.is_symlink())
    for pat in source.get("exclude", []):
        files.difference_update(repo.glob(pat))
    return sorted(files)


SLACK_WEBHOOK = re.compile(rb"hooks\.slack\.com/services/[A-Za-z0-9/]+")


def redact(data: bytes) -> bytes:
    """Replace secret-like strings that upstream runbooks contain, so they are not republished."""
    return SLACK_WEBHOOK.sub(b"hooks.slack.com/services/REDACTED", data)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--eval-sources", action="store_true", help="also fetch the alert-rule sources")
    args = ap.parse_args()
    cfg = json.loads(SOURCES.read_text())
    today = dt.date.today().isoformat()
    manifest = {"retrieved": today, "sources": []}

    for source in cfg["corpus"]:
        repo = checkout(source)
        out = CORPUS / source["name"]
        if out.exists():
            shutil.rmtree(out)
        out.mkdir(parents=True)
        shutil.copyfile(repo / source["licence_file"], out / "LICENSE")
        entries = []
        for path in selected(repo, source):
            rel = path.relative_to(repo)
            target = out / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            data = redact(path.read_bytes())
            target.write_bytes(data)
            entries.append({"path": rel.as_posix(), "sha256": hashlib.sha256(data).hexdigest()})
        manifest["sources"].append(
            {
                "name": source["name"],
                "repo": source["repo"],
                "commit": source["commit"],
                "licence": source["licence"],
                "homepage": source["homepage"],
                "files": entries,
            }
        )
        print(f"{source['name']}: {len(entries)} files at {source['commit'][:12]}")

    (CORPUS / "MANIFEST.json").write_text(json.dumps(manifest, indent=1) + "\n")

    if args.eval_sources:
        for source in cfg["eval_only"]:
            repo = checkout(source)
            print(
                f"{source['name']}: {len(selected(repo, source))} files at {source['commit'][:12]} "
                f"(in {repo})"
            )


if __name__ == "__main__":
    main()
