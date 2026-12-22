import re
import hashlib
import json

from runbook_assistant.config import ROOT

CORPUS = ROOT / "data" / "corpus"


def test_every_source_has_a_licence_and_a_pinned_commit():
    sources = json.loads((ROOT / "data" / "sources.json").read_text())
    for source in sources["corpus"] + sources["eval_only"]:
        assert source["licence"] in {"Apache-2.0", "MIT", "CC-BY-4.0"}
        assert len(source["commit"]) == 40 and source["repo"].startswith("https://")
    for source in sources["corpus"]:
        assert (CORPUS / source["name"] / "LICENSE").read_text().strip()


def test_corpus_files_match_the_manifest():
    manifest = json.loads((CORPUS / "MANIFEST.json").read_text())
    assert manifest["retrieved"]
    listed = 0
    for source in manifest["sources"]:
        for entry in source["files"]:
            data = (CORPUS / source["name"] / entry["path"]).read_bytes()
            assert hashlib.sha256(data).hexdigest() == entry["sha256"], entry["path"]
            listed += 1
    on_disk = sum(1 for _ in CORPUS.rglob("*.md"))
    assert listed == on_disk


def test_corpus_holds_no_slack_webhook():
    """Upstream runbooks can contain secret-like strings; the fetch script must redact them."""
    pattern = re.compile(rb"hooks\.slack\.com/services/(?!REDACTED)[A-Za-z0-9/]+")
    hits = [str(p) for p in CORPUS.rglob("*") if p.is_file() and pattern.search(p.read_bytes())]
    assert hits == []
