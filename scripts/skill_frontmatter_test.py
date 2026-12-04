"""Characterization tests for scripts/skill_frontmatter.py, the SKILL.md frontmatter reading
that build.py and check-listing.py share.

Run: uv run --with pytest pytest -q scripts/skill_frontmatter_test.py

build.py splits the frontmatter into byte-preserved key blocks so it can rewrite one key
and leave the rest alone; check-listing.py reads one flag (disable-model-invocation,
user-invocable) to decide whether a skill is hidden from the model. Both are exercised
through the names each script calls, on the shapes upstream SKILL.md files really use.
"""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent


def load(name, file):
    spec = importlib.util.spec_from_file_location(name, HERE / file)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


build = load("build_under_test", "build.py")
check_listing = load("check_listing_under_test", "check-listing.py")
split = build.split_frontmatter
flag = check_listing.frontmatter_flag


def test_both_scripts_use_the_one_shared_reader():
    import skill_frontmatter
    assert split is skill_frontmatter.split_frontmatter
    assert flag is skill_frontmatter.frontmatter_flag

FOLDED = """---
name: better-layout
description: >
  Layout structure and adaptivity: container queries,
  logical properties.

  A second paragraph.
disable-model-invocation: true
---
# Body

text
"""

LITERAL = """---
name: lit
description: |-
  line one
    indented two
metadata:
  author: someone
  version: "1.0"
---
body
"""

QUOTED = """---
name: "quoted-name"
description: 'It''s single-quoted: with a colon'
user-invocable: "false"
argument-hint: "[path]"
---
"""

PLAIN_MULTILINE = """---
name: plain
description: A plain scalar that
  wraps onto a second line
  and a third.
disable-model-invocation: false
---

Body after a blank line.
"""


# ---------------------------------------------------------------- split (build.py)

def test_folded_description_keeps_every_line_and_the_blank_one_in_its_block():
    entries, body, had = split(FOLDED)
    assert had is True
    assert [k for k, _ in entries] == ["name", "description", "disable-model-invocation"]
    assert dict(entries)["description"] == (
        "description: >\n  Layout structure and adaptivity: container queries,\n"
        "  logical properties.\n\n  A second paragraph.")
    assert dict(entries)["disable-model-invocation"] == "disable-model-invocation: true"
    assert body == "\n# Body\n\ntext\n"


def test_literal_scalar_and_a_nested_map_stay_in_their_own_key_blocks():
    entries, body, _ = split(LITERAL)
    assert [k for k, _ in entries] == ["name", "description", "metadata"]
    assert dict(entries)["description"] == "description: |-\n  line one\n    indented two"
    assert dict(entries)["metadata"] == 'metadata:\n  author: someone\n  version: "1.0"'
    assert body == "\nbody\n"


def test_quoted_values_are_kept_raw_with_their_quotes():
    entries, body, _ = split(QUOTED)
    d = dict(entries)
    assert d["name"] == 'name: "quoted-name"'
    assert d["description"] == "description: 'It''s single-quoted: with a colon'"
    assert d["user-invocable"] == 'user-invocable: "false"'
    assert d["argument-hint"] == 'argument-hint: "[path]"'
    assert body == "\n"


def test_plain_multiline_description_and_the_body_after_a_blank_line():
    entries, body, _ = split(PLAIN_MULTILINE)
    assert dict(entries)["description"] == (
        "description: A plain scalar that\n  wraps onto a second line\n  and a third.")
    assert body == "\n\nBody after a blank line.\n"


@pytest.mark.parametrize("text", ["# no frontmatter\n", "---\nname: x\nno closing fence\n", ""])
def test_no_or_unterminated_frontmatter_is_reported_as_absent(text):
    assert split(text) == ([], text, False)


def test_rejoining_the_blocks_reproduces_the_file():
    for text in (FOLDED, LITERAL, QUOTED, PLAIN_MULTILINE):
        entries, body, _ = split(text)
        assert "---\n" + "\n".join(raw for _, raw in entries) + "\n---" + body == text


def test_apply_overrides_rewrites_only_the_named_key(tmp_path):
    p = tmp_path / "SKILL.md"
    p.write_text(FOLDED)
    rows = build.apply_overrides(str(p), {"description": "Short."}, "test/better-layout")
    assert p.read_text() == ("---\nname: better-layout\ndescription: \"Short.\"\n"
                             "disable-model-invocation: true\n---\n# Body\n\ntext\n")
    assert rows[0][0] == "description" and rows[0][2] == "Short."


# ---------------------------------------------------------------- flag (check-listing.py)

def write(tmp_path, text):
    p = tmp_path / "SKILL.md"
    p.write_text(text)
    return str(p)


def test_disable_model_invocation_is_read_lowercased(tmp_path):
    assert flag(write(tmp_path, FOLDED), "disable-model-invocation") == "true"
    assert flag(write(tmp_path, PLAIN_MULTILINE), "disable-model-invocation") == "false"
    assert flag(write(tmp_path, "---\ndisable-model-invocation: True\n---\n"), "disable-model-invocation") == "true"


def test_a_quoted_flag_loses_its_quotes(tmp_path):
    assert flag(write(tmp_path, QUOTED), "user-invocable") == "false"
    assert flag(write(tmp_path, "---\nuser-invocable: 'False'\n---\n"), "user-invocable") == "false"


def test_a_value_on_the_next_indented_line_is_read(tmp_path):
    assert flag(write(tmp_path, "---\ndisable-model-invocation:\n  true\n---\n"), "disable-model-invocation") == "true"


def test_a_key_inside_a_block_scalar_is_not_a_flag(tmp_path):
    text = "---\nname: x\ndescription: |\n  disable-model-invocation: true\n---\n"
    assert flag(write(tmp_path, text), "disable-model-invocation") is None


def test_a_flag_in_the_body_is_not_read(tmp_path):
    text = "---\nname: x\n---\ndisable-model-invocation: true\n"
    assert flag(write(tmp_path, text), "disable-model-invocation") is None


def test_absent_key_file_or_frontmatter_reads_as_none(tmp_path):
    assert flag(write(tmp_path, LITERAL), "disable-model-invocation") is None
    assert flag(write(tmp_path, "# no frontmatter\n"), "disable-model-invocation") is None
    assert flag(write(tmp_path, "---\ndisable-model-invocation: true\n"), "disable-model-invocation") is None
    assert flag(str(tmp_path / "missing.md"), "disable-model-invocation") is None
