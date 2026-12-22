"""Answer generation: numbered steps, each citing a retrieved section, or a refusal.

Two generators share one contract:

* `ollama`: a local chat model writes the steps and cites sections as [1], [2], ...
* `extractive`: no model; the steps are command and list lines copied from the top
  sections. Deterministic, used as the fallback and in tests.

Whatever the generator returns goes through `check_steps`. A step is kept only if

1. it cites a section that was actually retrieved,
2. every command it shows in backticks occurs verbatim in a cited section, and
3. enough of its words occur in the cited sections.

If nothing survives, the answer is a refusal.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

import httpx

from .retrieve import Hit
from .text import content_words, stem

NOT_COVERED = "NOT_COVERED"
MAX_STEPS = 8
CONTEXT_CHARS = 1100

SYSTEM = (
    "You are an on-call assistant. You answer only from the numbered runbook sections you are given. "
    "Reply with a numbered list of concrete steps to take, at most 6. End every step with the number of "
    "the section it came from in square brackets, like [2]. Keep commands exactly as written in the "
    "section. Do not add advice that is not in the sections. If the sections do not describe this "
    f"problem, reply with exactly {NOT_COVERED} and nothing else."
)

_STEP = re.compile(r"^\s*(?:\d+[.)]|[-*])\s+(.*\S)\s*$")
_CITE = re.compile(r"\[\s*S?(\d+)(?:\s*,\s*S?(\d+))*\s*\]")
_NUM = re.compile(r"\d+")
_CODE = re.compile(r"`([^`]+)`")
_LIST_ITEM = re.compile(r"^\s*(?:[-*+]|\d+[.)])\s+(.*\S)\s*$")
_ACTION_HEADING = re.compile(
    r"mitigat|diagnos|resol|troubleshoot|fix|remed|recover|step|action|procedure|how to|debug|check|verif|"
    r"investigat",
    re.I,
)
_FENCE = re.compile(r"^\s*(```|~~~)")


@dataclass(frozen=True)
class Step:
    text: str
    citations: tuple[str, ...]  # section ids
    support: float  # share of the step's content words found in the cited sections


@dataclass(frozen=True)
class Answer:
    covered: bool
    steps: tuple[Step, ...] = ()
    refusal_reason: str = ""
    generator: str = "extractive"
    fallback_reason: str = ""
    dropped_steps: int = 0  # steps the generator wrote that failed a check
    altered_commands: int = 0  # of those, steps dropped because a command was not in the cited section
    invalid_citations: int = 0  # citations that pointed outside the retrieved set
    raw: str = field(default="", repr=False)


def support(step_text: str, cited_texts: list[str]) -> float:
    """Share of the step's content words (crudely stemmed) that occur in the cited sections."""
    words = {stem(w) for w in content_words(step_text)}
    if not words:
        return 0.0
    cited = {stem(w) for text in cited_texts for w in content_words(text)}
    return len(words & cited) / len(words)


def commands_copied(step_text: str, cited_texts: list[str]) -> bool:
    """True if every `code span` of the step occurs verbatim (whitespace aside) in a cited section."""
    haystack = " ".join(" ".join(text.split()) for text in cited_texts)
    return all(" ".join(code.split()) in haystack for code in _CODE.findall(step_text))


def parse_steps(raw: str) -> list[tuple[str, list[int]]]:
    """(step text without citation marks, cited numbers) for every list item of a model reply.

    Indented lines, fenced code and a bare citation that follow a list item belong to it, so
    a step whose command or citation is on its own line is still read as one step. Lines
    inside a code fence are turned into `code spans`. Unindented prose after the list is ignored.
    """
    items: list[list[str]] = []
    in_fence = False
    for line in raw.splitlines():
        if _FENCE.match(line):
            in_fence = not in_fence
            continue
        found = None if in_fence else _STEP.match(line)
        if found:
            items.append([found.group(1)])
        elif items and line.strip() and (in_fence or line[:1].isspace() or _CITE.fullmatch(line.strip())):
            items[-1].append(f"`{line.strip()}`" if in_fence else line.strip())
    steps = []
    for parts in items:
        body = " ".join(parts)
        numbers = [int(n) for cite in _CITE.finditer(body) for n in _NUM.findall(cite.group(0))]
        text = " ".join(_CITE.sub("", body).split()).strip(" .:") + "."
        steps.append((text, numbers))
    return steps


def check_steps(
    candidates: list[tuple[str, list[int]]], hits: list[Hit], min_support: float
) -> tuple[list[Step], int, int, int]:
    """Keep the grounded steps. Returns (kept, dropped, invalid citations, dropped for a command)."""
    kept: list[Step] = []
    dropped = invalid = altered = 0
    for text, numbers in candidates:
        valid = list(dict.fromkeys(n for n in numbers if 1 <= n <= len(hits)))
        invalid += len(set(numbers)) - len(valid)
        if not valid:
            dropped += 1
            continue
        cited = [hits[n - 1].section.index_text for n in valid]
        if not commands_copied(text, cited):
            dropped += 1
            altered += 1
            continue
        score = support(text, cited)
        if score < min_support:
            dropped += 1
            continue
        kept.append(
            Step(text=text, citations=tuple(hits[n - 1].section.id for n in valid), support=round(score, 3))
        )
    return kept[:MAX_STEPS], dropped, invalid, altered


def build_prompt(problem: str, hits: list[Hit]) -> str:
    blocks = [
        f"[{n}] {hit.section.heading}\n{hit.section.text[:CONTEXT_CHARS]}"
        for n, hit in enumerate(hits, start=1)
    ]
    return "Runbook sections:\n\n" + "\n\n".join(blocks) + f"\n\nProblem:\n{problem}\n\nSteps:"


def extractive_candidates(hits: list[Hit], limit: int = 6) -> list[tuple[str, list[int]]]:
    """Actionable lines from the retrieved sections, in rank order.

    Sections whose heading looks procedural (mitigation, diagnosis, ...) are read first.
    From each section: list items and the first lines of code blocks. If a section has
    neither, its first sentence is used.
    """
    order = sorted(range(len(hits)), key=lambda i: (not _ACTION_HEADING.search(hits[i].section.heading), i))
    out: list[tuple[str, list[int]]] = []
    seen: set[str] = set()
    for i in order:
        lines: list[str] = []
        in_fence = False
        for line in hits[i].section.text.splitlines():
            if _FENCE.match(line):
                in_fence = not in_fence
                continue
            item = _LIST_ITEM.match(line)
            if in_fence and line.strip() and not line.lstrip().startswith("#"):
                lines.append(f"Run `{line.strip()[:200]}`")
            elif item and len(item.group(1)) > 15:
                lines.append(item.group(1)[:300])
        if not lines:
            first = re.split(r"(?<=[.!?])\s+", " ".join(hits[i].section.text.split()))[0]
            lines = [first[:300]] if len(first) > 20 else []
        for line in lines[:3]:
            key = line.lower()
            if key not in seen:
                seen.add(key)
                out.append((line, [i + 1]))
        if len(out) >= limit:
            break
    return out[:limit]


class OllamaError(RuntimeError):
    pass


def ollama_chat(host: str, model: str, system: str, prompt: str, timeout_s: float) -> str:
    try:
        reply = httpx.post(
            f"{host.rstrip('/')}/api/chat",
            json={
                "model": model,
                "stream": False,
                "messages": [{"role": "system", "content": system}, {"role": "user", "content": prompt}],
                "options": {"temperature": 0, "seed": 7, "num_predict": 400, "num_ctx": 4096},
            },
            timeout=timeout_s,
        )
        reply.raise_for_status()
        return reply.json()["message"]["content"]
    except (httpx.HTTPError, KeyError, ValueError) as exc:
        raise OllamaError(f"{type(exc).__name__}: {exc}") from exc


def ollama_has_model(host: str, model: str, timeout_s: float = 2.0) -> bool:
    try:
        reply = httpx.get(f"{host.rstrip('/')}/api/tags", timeout=timeout_s)
        reply.raise_for_status()
        return any(m.get("name") == model for m in reply.json().get("models", []))
    except (httpx.HTTPError, ValueError):
        return False


def answer(
    problem: str,
    hits: list[Hit],
    *,
    llm: str = "none",
    ollama_host: str = "",
    ollama_model: str = "",
    llm_timeout_s: float = 60.0,
    refuse_below: float | None = None,
    min_support: float = 0.5,
) -> Answer:
    """Steps with citations, or a refusal.

    `refuse_below` is a threshold on the top hit's score (meaningful for the reranked
    mode, where the score is a cross-encoder logit): below it, nothing is generated.
    `llm` is `none` (extractive only), `ollama` (fail over to extractive on error) .
    """
    if not hits:
        return Answer(covered=False, refusal_reason="no_results")
    if refuse_below is not None and hits[0].score < refuse_below:
        return Answer(covered=False, refusal_reason="low_retrieval_score")

    fallback_reason = ""
    if llm == "ollama":
        try:
            raw = ollama_chat(ollama_host, ollama_model, SYSTEM, build_prompt(problem, hits), llm_timeout_s)
        except OllamaError as exc:
            fallback_reason = str(exc)[:200]
        else:
            if NOT_COVERED in raw:
                return Answer(covered=False, refusal_reason="model_declined", generator="ollama", raw=raw)
            steps, dropped, invalid, altered = check_steps(parse_steps(raw), hits, min_support)
            counts = {"dropped_steps": dropped, "invalid_citations": invalid, "altered_commands": altered}
            if not steps:
                return Answer(
                    covered=False, refusal_reason="ungrounded", generator="ollama", raw=raw, **counts
                )
            return Answer(covered=True, steps=tuple(steps), generator="ollama", raw=raw, **counts)

    steps, dropped, invalid, altered = check_steps(extractive_candidates(hits), hits, min_support)
    counts = {"dropped_steps": dropped, "invalid_citations": invalid, "altered_commands": altered}
    if not steps:
        return Answer(covered=False, refusal_reason="ungrounded", fallback_reason=fallback_reason, **counts)
    return Answer(covered=True, steps=tuple(steps), fallback_reason=fallback_reason, **counts)
