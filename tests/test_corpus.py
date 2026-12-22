from runbook_assistant.corpus import blob_base_url, parse_markdown, slugify

KW = {"source": "s", "path": "a/b.md", "base_url": "https://x/blob/c", "licence": "MIT"}
FILLER = "This sentence is long enough to be kept as the body of a section."


def test_sections_follow_headings_and_keep_the_heading_path():
    doc = (
        f"---\ntitle: Doc Title\n---\n# H1\n\n## Meaning\n\n{FILLER}\n\n## Fix\n\n### Step one\n\n{FILLER}\n"
    )
    sections = parse_markdown(doc, **KW)
    assert [s.id for s in sections] == ["s:a/b.md#meaning", "s:a/b.md#step-one"]
    assert sections[1].heading == "Doc Title > H1 > Fix > Step one"
    assert sections[0].url == "https://x/blob/c/a/b.md#meaning"
    assert sections[0].doc_id == "s:a/b.md"


def test_heading_inside_code_fence_is_not_a_heading():
    doc = f"# T\n\n## Run\n\n{FILLER}\n\n```\n# not a heading\necho hi\n```\n"
    sections = parse_markdown(doc, **KW)
    assert len(sections) == 1
    assert "# not a heading" in sections[0].text


def test_repeated_headings_get_distinct_ids():
    doc = f"# T\n\n## Check\n\n{FILLER}\n\n## Check\n\n{FILLER} Again.\n"
    assert [s.id for s in parse_markdown(doc, **KW)] == ["s:a/b.md#check", "s:a/b.md#check-1"]


def test_long_section_is_split_at_paragraphs_with_stable_part_ids():
    body = "\n\n".join(f"Paragraph {n}. {FILLER * 3}" for n in range(20))
    sections = parse_markdown(f"# T\n\n## Long\n\n{body}\n", **KW, max_chars=600)
    assert len(sections) > 3
    assert sections[0].id == "s:a/b.md#long" and sections[1].id == "s:a/b.md#long~1"
    assert all(len(s.text) <= 600 for s in sections)
    assert parse_markdown(f"# T\n\n## Long\n\n{body}\n", **KW, max_chars=600) == sections


def test_shortcodes_comments_and_empty_sections_are_dropped():
    doc = f"# T\n\n## Empty\n\n## Note\n\n{{{{< note >}}}}\n{FILLER}\n{{{{< /note >}}}}\n<!-- hidden -->\n"
    sections = parse_markdown(doc, **KW)
    assert [s.id for s in sections] == ["s:a/b.md#note"]
    assert "{{" not in sections[0].text and "hidden" not in sections[0].text


def test_hash_changes_with_text_only():
    a = parse_markdown(f"# T\n\n## A\n\n{FILLER}\n", **KW)[0]
    b = parse_markdown(f"# T\n\n## A\n\n{FILLER} More.\n", **KW)[0]
    assert a.id == b.id and a.content_hash != b.content_hash


def test_slug_and_urls():
    assert slugify("Check `kubectl` (v1.2) & [docs](http://x)") == "check-kubectl-v12--docs"
    assert blob_base_url("https://github.com/o/r.git", "abc") == "https://github.com/o/r/blob/abc"
    assert blob_base_url("https://gitlab.com/o/r.git", "abc") == "https://gitlab.com/o/r/-/blob/abc"
