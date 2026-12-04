"""Logical snapshots shared by the file store and Postgres. A snapshot never deletes live rows."""

from __future__ import annotations

import base64
import gzip
import hashlib
import json
from typing import Any


def row_key(*parts: object) -> str:
    text = "|".join("" if part is None else str(part) for part in parts)
    return hashlib.sha256(text.encode()).hexdigest()


def encode_snapshot(payload: dict[str, Any]) -> str:
    raw = json.dumps(payload, separators=(",", ":"), default=str).encode()
    return base64.b64encode(gzip.compress(raw)).decode("ascii")


def decode_snapshot(text: str) -> dict[str, Any]:
    return json.loads(gzip.decompress(base64.b64decode(text)))


def snapshot_sha(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


def payload_problems(rows: list[dict[str, Any]]) -> list[str]:
    problems: list[str] = []
    for row in rows:
        raw = row.get("payload")
        if not isinstance(raw, str) or not raw:
            problems.append("tick payload missing")
            continue
        try:
            json.loads(raw)
        except json.JSONDecodeError:
            problems.append("tick payload is not json")
            continue
        expected = row_key(row.get("ts"), row.get("origin"), raw)
        if row.get("row_key") and row["row_key"] != expected:
            problems.append("tick row key does not match its body")
    return problems
