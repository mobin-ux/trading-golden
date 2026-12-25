from datetime import datetime, timezone

import pytest

from goldarb.config import ROOT
from goldarb.models import Features, Observation, Portfolio
from goldarb.session import Session
from goldarb.storage.sqlite_repo import Repository
from goldarb.strategy.decide import decide

ASOF = datetime(2026, 12, 4, 12, tzinfo=timezone.utc)


def test_saved_ticks_keep_queryable_bid_ask_prices(tmp_path):
    repo = Repository(tmp_path / "book.sqlite")
    repo.save_tick(
        ASOF,
        "live",
        {
            "gold_18k": 26_000_000,
            "gold_18k_bid": 25_900_000,
            "gold_18k_ask": 26_100_000,
            "paxg_toman": 1_100_000_000,
            "paxg_bid": 1_098_000_000,
            "paxg_ask": 1_102_000_000,
            "xau_usd": 3638.64,
            "quality": {"gold_18k": "good", "paxg_toman": "degraded", "xau_usd": "degraded"},
            "xau_source": "tgju",
        },
    )
    latest = {row["instrument"]: row for row in repo.latest_prices()}
    assert latest["gold_18k"]["bid"] == 25_900_000
    assert latest["gold_18k"]["ask"] == 26_100_000
    assert latest["paxg_toman"]["ask"] == 1_102_000_000
    assert latest["xau_usd"]["source"] == "tgju"
    history = repo.price_history("gold_18k", 5)
    assert history[-1]["mid"] == 26_000_000
    from goldarb.observe import observation_from_payload

    restored = observation_from_payload(repo.ticks(1)[0])
    assert restored.gold_18k_bid == 25_900_000
    assert restored.paxg_ask == 1_102_000_000


def test_restart_keeps_rows_and_a_second_migrate_does_not_wipe_them(tmp_path):
    path = tmp_path / "book.sqlite"
    repo = Repository(path)
    repo.save_tick(ASOF, "live", {"gold_18k": 26_000_000, "cash": 1_000_000})
    repo.migrate()
    again = Repository(path)
    assert again.count_ticks() == 1
    assert again.ticks(5)[0]["gold_18k"] == 26_000_000
    report = again.integrity()
    assert report["ok"]
    assert report["counts"]["ticks"] == 1


def test_backup_restores_missing_rows_and_keeps_newer_ones(tmp_path):
    repo = Repository(tmp_path / "book.sqlite")
    repo.save_tick(ASOF, "live", {"gold_18k": 26_000_000})
    saved = repo.backup()
    with repo._connect() as conn:
        conn.execute("DELETE FROM ticks")
    assert repo.count_ticks() == 0
    restored = repo.restore(saved["id"])
    assert restored["ticks"] == 1
    assert repo.ticks(5)[0]["gold_18k"] == 26_000_000
    repo.save_tick(datetime(2026, 12, 4, 13, tzinfo=timezone.utc), "live", {"gold_18k": 26_100_000})
    repo.restore(saved["id"])
    prices = [row["gold_18k"] for row in repo.ticks(10)]
    assert prices == [26_000_000, 26_100_000]


def test_status_counts_ticks_without_changing_the_book(tmp_path):
    repo = Repository(tmp_path / "book.sqlite")
    repo.save_tick(ASOF, "live", {"gold_18k": 26_000_000})
    repo.save_tick(datetime(2026, 12, 4, 13, tzinfo=timezone.utc), "live", {"gold_18k": 26_100_000})
    status = repo.status()
    assert status["counts"]["ticks"] == 2
    assert status["ok"]
    assert repo.count_ticks() == 2
    repo.save_tick(datetime(2026, 12, 4, 14, tzinfo=timezone.utc), "live", {"gold_18k": 26_200_000})
    assert repo.status()["counts"]["ticks"] == 3


def test_backup_keeps_every_tick_when_the_book_is_read_in_pages(tmp_path):
    repo = Repository(tmp_path / "book.sqlite")
    for index in range(320):
        repo.save_tick(ASOF, "live", {"gold_18k": 26_000_000 + index, "n": index})
    saved = repo.backup()
    assert saved["ticks"] == 320
    assert repo.count_ticks() == 320
    assert repo.integrity()["ok"]


def test_a_bad_payload_fails_the_integrity_check(tmp_path):
    repo = Repository(tmp_path / "book.sqlite")
    with repo._connect() as conn:
        conn.execute(
            "INSERT INTO ticks (ts, origin, payload, row_key) VALUES (?, ?, ?, ?)",
            ("2026-12-04T12:00:00+00:00", "live", "{", "not-the-hash"),
        )
    report = repo.integrity()
    assert not report["ok"]
    assert report["problems"]


def test_durable_store_refuses_to_be_erased(tmp_path):
    repo = Repository(tmp_path / "book.sqlite")
    repo.durable = True
    with pytest.raises(RuntimeError):
        repo.clear()
    assert repo.count_ticks() == 0


def test_unreachable_postgres_falls_back_to_the_file_store(tmp_path, monkeypatch):
    monkeypatch.setenv("DATABASE_URL", "postgresql://127.0.0.1:1/goldarb")
    from goldarb.storage import open_repository

    repo = open_repository(tmp_path / "fallback.sqlite")
    assert repo.driver == "sqlite"
    repo.save_tick(ASOF, "live", {"gold_18k": 1})
    assert repo.count_ticks() == 1


def test_hosted_page_opens_when_postgres_cannot_be_reached(tmp_path, monkeypatch):
    monkeypatch.setenv("DATABASE_URL", "postgresql://127.0.0.1:1/goldarb")
    monkeypatch.setenv("GOLDARB_DB", str(tmp_path / "hosted.sqlite"))
    from fastapi.testclient import TestClient

    from app import build_app

    client = TestClient(build_app())
    assert client.get("/").status_code == 200
    assert client.get("/api/health").status_code == 200


def test_migration_files_are_found_from_the_project_root():
    from goldarb.storage.postgres_repo import migration_files

    names = [path.name for path in migration_files()]
    assert "001_goldarb.sql" in names
    assert "003_prices.sql" in names


def test_migration_files_do_not_delete_tables():
    files = list((ROOT / "migrations").glob("*.sql"))
    assert files
    text = "\n".join(path.read_text(encoding="utf-8").lower() for path in files)
    for token in ("drop table", "drop column", "truncate", "delete from"):
        assert token not in text


def test_a_new_session_continues_the_stored_book(settings, tmp_path):
    repo = Repository(tmp_path / "book.sqlite")
    repo.save_tick(
        ASOF,
        "live",
        {"gold_18k": 26_000_000, "cash": 800_000, "grams_18k": 0.01, "paxg_oz": 0, "xaut_oz": 0, "killed": False},
    )
    session = Session(settings, repo)
    assert session.index == 1
    assert session.portfolio.cash_toman == 100_000_000
    assert session.portfolio.grams_18k == 0.01
    assert session.repo.get_mandate()["initial_pure_grams"] is None
    assert len(session.history) == 1
    assert session.history[0].gold_18k == 26_000_000


def test_futures_reference_does_not_open_a_trade_without_a_token_book(settings):
    feat = Features(ready=True, x_proxy=True, z=-2.0, x=-0.04, theta=0.0, phi=0.8, half_life=4, sigma=0.01)
    obs = Observation(
        ts=ASOF,
        gold_18k=26_000_000,
        gold_18k_bid=25_900_000,
        gold_18k_ask=26_100_000,
        usd_free=300_000,
        usdt=305_000,
        xau_usd=3900,
        basis="futures",
        in_tehran_hours=True,
        quality={"gold_18k": "good", "xau_usd": "degraded", "paxg_toman": "bad", "xaut_toman": "bad"},
    )
    signal = decide(feat, obs, Portfolio(cash_toman=1_000_000), settings, 40)
    assert signal.action == "WAIT"
    assert signal.legs == ()
    assert any("futures" in reason for reason in signal.reasons)
