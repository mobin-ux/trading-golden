from fastapi.testclient import TestClient

from goldarb.backtest.engine import run_backtest
from goldarb.backtest.synthetic import generate_synthetic
from goldarb.session import persist_backtest
from goldarb.storage.sqlite_repo import Repository
from goldarb.web.app import create_app


def test_dashboard_empty_state(tmp_path):
    client = TestClient(create_app(Repository(tmp_path / "empty.sqlite")))
    page = client.get("/")
    assert page.status_code == 200
    assert "/static/chart.umd.min.js" in page.text
    assert "cdn" not in page.text.lower()
    script = client.get("/static/chart.umd.min.js")
    assert script.status_code == 200
    assert "Chart" in script.text
    icon = client.get("/favicon.ico")
    assert icon.status_code == 200
    css = client.get("/static/style.css")
    assert "min-width: 0" in css.text
    body = client.get("/api/dashboard").json()
    assert body["kpis"] is None
    assert body["signals"] == []
    assert body["trades"] == []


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
    assert "goldarb" in page.text
