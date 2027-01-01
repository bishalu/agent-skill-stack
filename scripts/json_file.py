"""Read a JSON file and check its top level before anything uses it."""
from __future__ import annotations

import json
from pathlib import Path


class ShapeError(ValueError):
    """The file is not JSON, or its top level is not what the caller needs."""


class Top:
    """The top level of a JSON document, checked."""

    @staticmethod
    def parse(value: object, kind: type, name: str) -> object:
        if not isinstance(value, kind):
            raise ShapeError(f"{name}: the top level is not {'an object' if kind is dict else 'a list'}")
        return value


def _read(path: Path, kind: type) -> object:
    try:
        return Top.parse(json.loads(path.read_text(encoding="utf-8")), kind, str(path))
    except json.JSONDecodeError as e:
        raise ShapeError(f"{path} is not valid JSON ({e})") from e


def read_object(path: str | Path) -> dict:
    value = _read(Path(path), dict)
    return value if isinstance(value, dict) else {}


def read_list(path: str | Path) -> list:
    value = _read(Path(path), list)
    return value if isinstance(value, list) else []
