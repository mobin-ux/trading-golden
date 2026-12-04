"""Shared settings and fixture loading."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from goldarb.config import load_settings

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = Path(__file__).resolve().parent / "fixtures"


@pytest.fixture
def settings():
    return load_settings(ROOT / "config" / "default.yaml")


def load_fixture(name: str):
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))
