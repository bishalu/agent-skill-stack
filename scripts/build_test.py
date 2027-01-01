"""Tests for build.py's refusal to replace build/ while a running container mounts it.

Run: uv run --with pytest pytest -q scripts/build_test.py
"""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent


@pytest.fixture
def build(tmp_path, monkeypatch):
    spec = importlib.util.spec_from_file_location("build_under_test", HERE / "build.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    monkeypatch.setattr(mod, "LIVE", str(tmp_path / "build"))
    monkeypatch.setenv("PATH", str(tmp_path / "bin"))
    (tmp_path / "bin").mkdir()
    return mod


def fake_docker(tmp_path: Path, body: str) -> None:
    docker = tmp_path / "bin" / "docker"
    docker.write_text(f"#!/bin/sh\n{body}\n")
    docker.chmod(0o755)


def test_a_first_build_needs_no_docker(build) -> None:
    assert build.containers_mounting_build() == []


def test_a_first_build_ignores_a_stopped_docker(build, tmp_path) -> None:
    fake_docker(tmp_path, "exit 1")
    assert build.containers_mounting_build() == []


def test_a_rebuild_without_a_docker_command_goes_ahead(build, tmp_path) -> None:
    (tmp_path / "build").mkdir()
    assert build.containers_mounting_build() == []


def test_a_rebuild_is_refused_when_docker_does_not_answer(build, tmp_path) -> None:
    (tmp_path / "build").mkdir()
    fake_docker(tmp_path, "exit 1")
    assert build.containers_mounting_build()


def test_a_rebuild_is_refused_while_a_container_mounts_build(build, tmp_path) -> None:
    (tmp_path / "build").mkdir()
    mount = f"{tmp_path}/build/skills/grilling"
    fake_docker(tmp_path, f'case "$1" in ps) echo sandbox ;; inspect) echo "{mount}" ;; esac')
    assert build.containers_mounting_build() == [("sandbox", mount)]
