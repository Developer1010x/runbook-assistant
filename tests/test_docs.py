import re

from runbook_assistant.config import ROOT


def test_readme_results_block_is_the_generated_results_file():
    """The README shows results/results.md with headings two levels deeper and no title line."""
    readme = (ROOT / "README.md").read_text()
    block = re.search(r"<!-- RESULTS:BEGIN -->\n(.*?)\n<!-- RESULTS:END -->", readme, re.S).group(1)
    promoted = "\n".join(line[2:] if line.startswith("###") else line for line in block.split("\n"))
    results = (ROOT / "results" / "results.md").read_text().split("\n", 2)[2].strip()
    assert promoted == results


def test_readme_states_the_gate_threshold_the_makefile_uses():
    gate = re.search(r"^GATE_MIN \?= ([0-9.]+)$", (ROOT / "Makefile").read_text(), re.M).group(1)
    assert f"recall@5 on dev < {gate}" in (ROOT / "README.md").read_text()
