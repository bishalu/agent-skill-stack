"""Read SKILL.md frontmatter the one way build.py and check-listing.py both use.

Not a YAML parser, on purpose. build.py rewrites single keys and must leave every other
byte of an upstream file alone, so it works on raw key blocks: a key starts at column 0
and owns every following line up to the next one, which keeps folded, literal and plain
multi-line values whole. check-listing.py reads one flag from the same span.
"""
import os, re

KEY = re.compile(r"^([A-Za-z0-9_-]+):(.*)$")


def _end(text):
    """Index of the closing "\\n---", or None when the text has no complete frontmatter."""
    if not text.startswith("---"):
        return None
    end = text.find("\n---", 3)
    return end if end >= 0 else None


def split_frontmatter(text):
    """Return (list_of_(key, raw_block), body, had_fm). Blocks keep original bytes."""
    end = _end(text)
    if end is None:
        return [], text, False
    fm = text[3:end].lstrip("\n")
    body = text[end + 4:]
    entries, cur_key, cur = [], None, []
    for line in fm.split("\n"):
        m = KEY.match(line)
        if m and not line[:1].isspace():
            if cur_key is not None:
                entries.append((cur_key, "\n".join(cur)))
            cur_key, cur = m.group(1), [line]
        else:
            cur.append(line)
    if cur_key is not None:
        entries.append((cur_key, "\n".join(cur)))
    return entries, body, True


def frontmatter_flag(path, key):
    """The first word of a top-level key's value, unquoted and lowercased; None when the file,
    its frontmatter or the key is absent."""
    if not os.path.isfile(path):
        return None
    text = open(path, encoding="utf-8").read()
    end = _end(text)
    if end is None:
        return None
    m = re.search(r"^" + re.escape(key) + r":\s*(\S+)", text[3:end], re.M)
    return m.group(1).strip("\"'").lower() if m else None
