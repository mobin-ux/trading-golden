from pathlib import Path

from fastapi.testclient import TestClient

from goldarb.backtest.engine import run_backtest
from goldarb.backtest.synthetic import generate_synthetic
from goldarb.session import persist_backtest
from goldarb.storage.sqlite_repo import Repository
from goldarb.web.app import create_app


def test_hosted_entrypoint_is_the_fastapi_app():
    from fastapi import FastAPI

    from app import app

    assert isinstance(app, FastAPI)
    text = Path(__file__).parents[1].joinpath("pyproject.toml").read_text(encoding="utf-8")
    assert 'entrypoint = "app:app"' in text


def test_refresh_runs_for_pages_and_not_for_static_files(tmp_path):
    calls = {"n": 0}

    async def refresh():
        calls["n"] += 1

    client = TestClient(create_app(Repository(tmp_path / "refresh.sqlite"), refresh=refresh))
    assert client.get("/").status_code == 200
    assert client.get("/api/health").status_code == 200
    assert client.get("/static/style.css").status_code == 200
    assert calls["n"] == 2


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
    assert body["signals"] == []
    assert body["trades"] == []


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
    page = client.get("/")
    assert "گلدآرب" in page.text
    assert body["score"] is None or isinstance(body["score"], float)
