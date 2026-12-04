"""Load YAML config and symbol maps. Keys come from the environment, never from YAML."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml
from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parents[2]


def config_dir() -> Path:
    """Find YAML even when the process working directory is not the project."""
    packaged = Path(__file__).resolve().parent / "config_files"
    candidates: list[Path] = []
    env = os.environ.get("GOLDARB_CONFIG_DIR")
    if env:
        candidates.append(Path(env))
    candidates.extend((Path.cwd() / "config", ROOT / "config", packaged))
    for folder in candidates:
        if (folder / "default.yaml").exists() and (folder / "symbols.yaml").exists():
            return folder
    return packaged


@dataclass(frozen=True)
class InstrumentRule:
    min: float
    max: float
    warn_seconds: int
    stale_seconds: int
    jump_log: float


@dataclass(frozen=True)
class Settings:
    raw: dict[str, Any]
    symbols: dict[str, Any]
    refresh_seconds: int
    db_path: str
    host: str
    port: int
    log_level: str
    cash_toman: float
    inflation_annual: float
    timezone: str
    session_open: str
    session_close: str
    weekdays: tuple[str, ...]
    strategy: dict[str, Any]
    costs: dict[str, Any]
    rules: dict[str, InstrumentRule]
    mad_z: float
    providers: dict[str, Any]
    http: dict[str, Any]
    history: dict[str, Any]
    secrets: dict[str, str] = field(default_factory=dict)

    def secret(self, env_name: str | None) -> str:
        if not env_name:
            return ""
        return self.secrets.get(env_name, "")


def _rules(block: dict[str, Any]) -> dict[str, InstrumentRule]:
    out: dict[str, InstrumentRule] = {}
    for name, row in block.items():
        out[name] = InstrumentRule(
            min=float(row["min"]),
            max=float(row["max"]),
            warn_seconds=int(row["warn_seconds"]),
            stale_seconds=int(row["stale_seconds"]),
            jump_log=float(row["jump_log"]),
        )
    return out


def load_settings(path: Path | None = None) -> Settings:
    load_dotenv(Path.cwd() / ".env")
    load_dotenv(ROOT / ".env")
    directory = config_dir()
    cfg_path = path or (directory / "default.yaml")
    raw = yaml.safe_load(cfg_path.read_text(encoding="utf-8"))
    symbols = yaml.safe_load((directory / "symbols.yaml").read_text(encoding="utf-8"))
    app = raw["app"]
    capital = raw["capital"]
    hours = raw["market_hours"]
    env_names = ["BRSAPI_KEY", "NAVASAN_KEY", "GOLDAPI_KEY", "METALS_DEV_KEY"]
    secrets = {name: os.environ.get(name, "") for name in env_names}
    return Settings(
        raw=raw,
        symbols=symbols,
        refresh_seconds=int(app["refresh_seconds"]),
        db_path=str(app["db_path"]),
        host=str(app["host"]),
        port=int(app["port"]),
        log_level=str(app.get("log_level", "INFO")),
        cash_toman=float(capital["cash_toman"]),
        inflation_annual=float(capital["inflation_annual"]),
        timezone=str(hours["timezone"]),
        session_open=str(hours["open"]),
        session_close=str(hours["close"]),
        weekdays=tuple(hours["weekdays"]),
        strategy=dict(raw["strategy"]),
        costs=dict(raw["costs"]),
        rules=_rules(raw["validation"]["instruments"]),
        mad_z=float(raw["validation"]["mad_z"]),
        providers=dict(raw["providers"]),
        http=dict(raw["http"]),
        history=dict(raw["history"]),
        secrets=secrets,
    )
