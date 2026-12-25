import asyncio
from datetime import datetime, timezone
from pathlib import Path

from fastapi.testclient import TestClient

from goldarb.backtest.engine import run_backtest
from goldarb.backtest.synthetic import generate_synthetic
from goldarb.session import persist_backtest
from goldarb.storage.sqlite_repo import Repository
from goldarb.web.app import create_app


def test_settings_load_from_the_package_when_the_project_tree_is_absent(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr("goldarb.config.ROOT", tmp_path)
    monkeypatch.delenv("GOLDARB_CONFIG_DIR", raising=False)
    from goldarb.config import load_settings

    settings = load_settings()
    assert settings.refresh_seconds > 0


def test_packaged_files_match_the_project_copies():
    package = Path(__file__).parents[1] / "src" / "goldarb"
    root = Path(__file__).parents[1]
    for name in ("default.yaml", "symbols.yaml"):
        assert (package / "config_files" / name).read_bytes() == (root / "config" / name).read_bytes()
    for name in ("001_goldarb.sql", "002_mandate.sql", "003_prices.sql"):
        assert (package / "migrations" / name).read_bytes() == (root / "migrations" / name).read_bytes()


def test_startup_does_not_open_postgres_and_the_page_still_loads(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr("goldarb.config.ROOT", tmp_path)
    monkeypatch.delenv("GOLDARB_CONFIG_DIR", raising=False)
    monkeypatch.setenv("DATABASE_URL", "postgresql://127.0.0.1:1/goldarb")
    monkeypatch.setenv("GOLDARB_DB", str(tmp_path / "hosted.sqlite"))
    opened: list[str] = []

    def refuse(dsn: str):
        opened.append(dsn)
        raise OSError("postgres is down")

    async def no_fetch(self):
        return {}

    monkeypatch.setattr("goldarb.storage.postgres_repo.connect", refuse)
    monkeypatch.setattr("goldarb.session.Session.fetch_once", no_fetch)
    from app import build_app

    client = TestClient(build_app())
    assert opened == []
    assert client.get("/favicon.ico").status_code == 200
    assert opened == []
    page = client.get("/")
    assert page.status_code == 200
    assert "گلدآرب" in page.text
    assert client.get("/nope").status_code == 404


def test_hosted_entrypoint_is_the_fastapi_app():
    from fastapi import FastAPI

    from app import app

    assert isinstance(app, FastAPI)
    text = Path(__file__).parents[1].joinpath("pyproject.toml").read_text(encoding="utf-8")
    assert 'entrypoint = "app:app"' in text


def test_refresh_runs_only_for_the_dashboard(tmp_path):
    calls = {"n": 0}

    async def refresh():
        calls["n"] += 1

    client = TestClient(create_app(Repository(tmp_path / "refresh.sqlite"), refresh=refresh))
    assert client.get("/").status_code == 200
    assert client.get("/api/health").status_code == 200
    assert client.get("/static/style.css").status_code == 200
    assert calls["n"] == 0
    assert client.get("/api/dashboard").status_code == 200
    assert calls["n"] == 1


def test_a_failed_refresh_does_not_start_another_paid_fetch(tmp_path, monkeypatch):
    monkeypatch.setenv("GOLDARB_DB", str(tmp_path / "hosted.sqlite"))
    calls = {"n": 0}

    async def fail(self):
        calls["n"] += 1
        raise TimeoutError("upstream took too long")

    monkeypatch.setattr("goldarb.session.Session.step", fail)
    from app import build_app

    client = TestClient(build_app())
    for _ in range(12):
        assert client.get("/").status_code == 200
        assert client.get("/api/dashboard").status_code == 200
    assert calls["n"] == 1


def test_rate_limiter_drops_idle_clients():
    from goldarb.web.app import _Window

    window = _Window(per_minute=5, max_keys=8)
    for i in range(40):
        assert window.allow(f"client-{i}")
    assert len(window.hits) <= 8


def test_head_probes_get_an_empty_success(tmp_path):
    client = TestClient(create_app(Repository(tmp_path / "head.sqlite")))
    page = client.head("/")
    assert page.status_code == 200
    assert page.content == b""
    health = client.head("/api/health")
    assert health.status_code == 200
    assert health.content == b""
    style = client.head("/static/style.css")
    assert style.status_code == 200


def test_health_counts_ticks_and_reports_the_last_stamp(tmp_path):
    repo = Repository(tmp_path / "health.sqlite")
    repo.save_tick(datetime(2026, 12, 4, 12, tzinfo=timezone.utc), "live", {"gold_18k": 26_000_000})
    client = TestClient(create_app(repo))
    body = client.get("/api/health").json()
    assert body["ok"] is True
    assert body["ticks"] == 1
    assert body["ts"]


async def test_a_slow_refresh_keeps_saving_after_the_page_returns():
    from app import finish_step

    done = asyncio.Event()

    async def work():
        await asyncio.sleep(0.05)
        done.set()
        return "saved"

    task = asyncio.create_task(work())
    assert await finish_step(task, wait_seconds=0.01) is None
    await asyncio.wait_for(done.wait(), timeout=1)
    assert task.result() == "saved"


def test_dashboard_empty_state(tmp_path):
    client = TestClient(create_app(Repository(tmp_path / "empty.sqlite")))
    page = client.get("/")
    assert page.status_code == 200
    assert 'lang="fa"' in page.text and 'dir="rtl"' in page.text
    assert "گلدآرب" in page.text
    assert 'id="status"' in page.text
    assert "/static/chart.umd.min.js" in page.text
    assert "cdn" not in page.text.lower()
    script = client.get("/static/chart.umd.min.js")
    assert script.status_code == 200
    assert "Chart" in script.text
    icon = client.get("/favicon.ico")
    assert icon.status_code == 200
    css = client.get("/static/style.css")
    assert "min-width: 0" in css.text
    assert "/static/vazirmatn.woff2" in css.text
    body = client.get("/api/dashboard").json()
    assert body["kpis"] is None
    assert body["prices"] == []
    assert body["signals"] == []
    assert body["trades"] == []
    assert body["books"]["ready"] is False
    assert "نمای کلی" in page.text
    assert "سرمایه آزمایشی" in page.text
    assert 'id="arb"' in page.text
    assert 'id="scan"' in page.text
    assert "scan-board" in page.text
    script = client.get("/static/app.js")
    assert script.status_code == 200
    cheaper = script.text.index("already in (.+), the cheaper pure gram")
    held = script.text.index("already in (gold_18k|paxg|xaut|usdt|cash)")
    assert cheaper < held
    assert "xaut_toman" in script.text
    assert "awaiting_confirmation" in script.text


def test_visitors_behind_one_proxy_do_not_share_a_limit(tmp_path):
    app = create_app(Repository(tmp_path / "split.sqlite"), rate_per_minute=1)
    one = TestClient(app, client=("10.0.0.8", 50000))
    two = TestClient(app, client=("10.0.0.8", 50000))
    assert one.get("/api/health", headers={"x-forwarded-for": "1.2.3.4, 1.1.1.1"}).status_code == 200
    assert two.get("/api/health", headers={"x-forwarded-for": "9.9.9.9"}).status_code == 200
    blocked = one.get("/api/health", headers={"x-forwarded-for": "8.8.4.4, 1.1.1.1"})
    assert blocked.status_code == 429
    direct = TestClient(app, client=("8.8.8.8", 50000))
    assert direct.get("/api/health", headers={"x-forwarded-for": "1.0.0.1"}).status_code == 200
    assert direct.get("/api/health", headers={"x-forwarded-for": "9.9.9.9"}).status_code == 429


def test_api_rate_limit_answers_in_persian(tmp_path):
    client = TestClient(create_app(Repository(tmp_path / "limited.sqlite"), rate_per_minute=2))
    assert client.get("/api/health").status_code == 200
    assert client.get("/api/health").status_code == 200
    blocked = client.get("/api/health")
    assert blocked.status_code == 429
    assert "درخواست بیش از حد" in blocked.json()["error"]


def test_dashboard_reads_a_seeded_book(settings, tmp_path):
    repo = Repository(tmp_path / "book.sqlite")
    result = run_backtest(generate_synthetic(50, seed=9), settings)
    persist_backtest(repo, result, settings)
    client = TestClient(create_app(repo))
    body = client.get("/api/dashboard").json()
    assert body["origin"] == "synthetic"
    assert body["kpis"]["pure_grams"] == result.pure_grams[-1]
    assert body["series"]["gold"][-1] == result.bars[-1].gold_18k
    assert body["series"]["x"]
    assert body["signals"]
    assert body["books"]["ready"] is True
    assert isinstance(body["arb"], dict)
    assert "cross_pct" in body["arb"]
    assert body["arb"]["hurdle_bps"] >= body["arb"]["hold_margin_bps"]
    assert body["scan"]["venues"]
    assert body["scan"]["plan"]["hurdle_bps"] == body["arb"]["hurdle_bps"]
    assert "awaiting_confirmation" in body["arb"]
    assert "awaiting_confirmation" in body["scan"]["plan"]
    assert body["kpis"]["xaut_toman"]
    assert body["kpis"]["gold_18k_bid"]
    assert body["kpis"]["xaut_ask"]
    assert body["storage"]["counts"]["ticks"] > 0
    assert body["storage"]["counts"]["prices"] > 0
    assert any(row["instrument"] == "gold_18k" and row["mid"] == body["kpis"]["gold_18k"] for row in body["prices"])
    held = []
    if float(body["kpis"].get("grams_18k") or 0) > 1e-12:
        held.append("gold_18k")
    if float(body["kpis"].get("paxg_oz") or 0) > 1e-12:
        held.append("paxg")
    if float(body["kpis"].get("xaut_oz") or 0) > 1e-12:
        held.append("xaut")
    assert body["arb"]["held"] == held
    assert body["scan"]["held"] == held
    if held:
        assert body["scan"]["action"] != "deploy"
    assert body["books"]["mandate"]["cash_toman"] == 100_000_000
    assert body["books"]["mandate"]["initial_pure_grams"] > 0
    assert [row["key"] for row in body["books"]["periods"]] == ["day", "week", "month", "year"]
    assert body["books"]["performance"]["ticks"] > 0
    page = client.get("/")
    assert "گلدآرب" in page.text
    assert 'id="scan"' in page.text
    assert body["score"] is None or isinstance(body["score"], float)
