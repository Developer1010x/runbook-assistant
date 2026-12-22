"""Turn the Markdown files under data/corpus into sections with stable ids.

A section is the text under one heading. Sections longer than `max_chars` are cut at
paragraph boundaries into parts. Ids depend only on the source, the file path, the
heading text and the part number, so re-reading an unchanged file gives the same ids.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Iterator
from dataclasses import asdict, dataclass
from pathlib import Path

MAX_CHARS = 1400
MIN_CHARS = 40

_FRONT_MATTER = re.compile(r"\A---\n(.*?)\n---\n", re.S)
_TITLE = re.compile(r"^title:\s*(.+?)\s*$", re.M)
_HEADING = re.compile(r"^(#{1,4})\s+(.+?)\s*#*\s*$")
_SHORTCODE = re.compile(r"\{\{[<%].*?[%>]\}\}", re.S)
_HTML_COMMENT = re.compile(r"<!--.*?-->", re.S)
_FENCE = re.compile(r"^\s*(```|~~~)")
_SLUG_DROP = re.compile(r"[^a-z0-9 _-]")
_LINK = re.compile(r"\[([^\]]+)\]\([^)]*\)")


@dataclass(frozen=True)
class Section:
    id: str
    doc_id: str
    source: str
    path: str
    title: str
    heading: str
    text: str
    url: str
    licence: str

    @property
    def content_hash(self) -> str:
        blob = json.dumps(asdict(self), sort_keys=True).encode()
        return hashlib.sha256(blob).hexdigest()

    @property
    def index_text(self) -> str:
        """What the embedder and the reranker read."""
        return f"{self.heading}\n{self.text}"


def slugify(heading: str) -> str:
    """Anchor slug in the style GitHub and GitLab use for headings."""
    plain = _LINK.sub(r"\1", heading).replace("`", "").lower()
    return re.sub(r"\s", "-", _SLUG_DROP.sub("", plain).strip())


def _split_long(body: str, max_chars: int) -> list[str]:
    """Cut at blank lines outside code fences so that no part exceeds max_chars (when possible)."""
    blocks: list[str] = []
    current: list[str] = []
    in_fence = False
    for line in body.split("\n"):
        if _FENCE.match(line):
            in_fence = not in_fence
        if not line.strip() and not in_fence:
            if current:
                blocks.append("\n".join(current))
                current = []
        else:
            current.append(line)
    if current:
        blocks.append("\n".join(current))

    parts: list[str] = []
    buf = ""
    for block in blocks:
        if buf and len(buf) + len(block) + 2 > max_chars:
            parts.append(buf)
            buf = block
        else:
            buf = f"{buf}\n\n{block}" if buf else block
    if buf:
        parts.append(buf)
    # A single block larger than the limit (a long code listing or table) is cut by lines.
    out: list[str] = []
    for part in parts:
        while len(part) > max_chars * 2:
            cut = part.rfind("\n", 0, max_chars * 2)
            cut = cut if cut > 0 else max_chars * 2
            out.append(part[:cut])
            part = part[cut:].lstrip("\n")
        out.append(part)
    return out


def parse_markdown(
    raw: str, *, source: str, path: str, base_url: str, licence: str, max_chars: int = MAX_CHARS
) -> list[Section]:
    title = ""
    fm = _FRONT_MATTER.match(raw)
    if fm:
        found = _TITLE.search(fm.group(1))
        if found:
            title = found.group(1).strip("\"'")
        raw = raw[fm.end() :]
    raw = _HTML_COMMENT.sub("", _SHORTCODE.sub("", raw))

    # Walk the lines, tracking the heading stack; headings inside code fences are text.
    stack: list[tuple[int, str]] = []
    pieces: list[tuple[list[str], list[str]]] = [([], [])]
    in_fence = False
    for line in raw.split("\n"):
        if _FENCE.match(line):
            in_fence = not in_fence
        found = None if in_fence else _HEADING.match(line)
        if found:
            level, text = len(found.group(1)), _LINK.sub(r"\1", found.group(2)).strip()
            stack = [h for h in stack if h[0] < level] + [(level, text)]
            if not title and level == 1:
                title = text
            pieces.append(([h[1] for h in stack], []))
        else:
            pieces[-1][1].append(line)

    if not title:
        title = Path(path).stem
    doc_id = f"{source}:{path}"
    seen: dict[str, int] = {}
    sections: list[Section] = []
    for headings, lines in pieces:
        body = "\n".join(lines).strip()
        if len(body) < MIN_CHARS:
            continue
        slug = slugify(headings[-1]) if headings else "top"
        seen[slug] = seen.get(slug, 0) + 1
        anchor = slug if seen[slug] == 1 else f"{slug}-{seen[slug] - 1}"
        path_words = [title] + [h for h in headings if h.lower() != title.lower()]
        heading = " > ".join(path_words)
        for n, part in enumerate(_split_long(body, max_chars)):
            sections.append(
                Section(
                    id=f"{doc_id}#{anchor}" + (f"~{n}" if n else ""),
                    doc_id=doc_id,
                    source=source,
                    path=path,
                    title=title,
                    heading=heading,
                    text=part,
                    url=f"{base_url}/{path}" + (f"#{anchor}" if headings else ""),
                    licence=licence,
                )
            )
    return sections


def blob_base_url(repo: str, commit: str) -> str:
    base = repo.removesuffix(".git")
    return f"{base}/-/blob/{commit}" if "gitlab.com" in base else f"{base}/blob/{commit}"


def iter_corpus(corpus_dir: Path, sources_file: Path) -> Iterator[Section]:
    """All sections of every source listed in sources.json, in a stable order."""
    for source in json.loads(sources_file.read_text())["corpus"]:
        root = corpus_dir / source["name"]
        base_url = blob_base_url(source["repo"], source["commit"])
        for file in sorted(root.rglob("*.md")):
            rel = file.relative_to(root).as_posix()
            yield from parse_markdown(
                file.read_text(encoding="utf-8", errors="replace"),
                source=source["name"],
                path=rel,
                base_url=base_url,
                licence=source["licence"],
            )
