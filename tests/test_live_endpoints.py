"""Optional checks against the unofficial endpoints. Skipped by the default pytest addopts."""

import pytest

from goldarb.providers.hub import ProviderHub

pytestmark = pytest.mark.live


@pytest.mark.asyncio
async def test_public_providers_parse(settings):
    hub = ProviderHub(settings)
    tgju, tgju_status = await hub.tgju()
    nobitex, nobitex_status = await hub.nobitex()
    swiss, swiss_status = await hub.swissquote()
    binance, binance_status = await hub.binance()
    assert tgju_status.state == "ok"
    assert any(quote.instrument == "gold_18k" and quote.last and quote.last > 1_000_000 for quote in tgju)
    assert nobitex_status.state == "ok"
    names = {quote.instrument for quote in nobitex}
    assert "paxg_toman" in names
    assert "usdt" in names
    assert swiss_status.state == "ok" and swiss[0].bid < swiss[0].ask
    assert binance_status.state == "ok"
    assert binance[0].basis == "paxg_proxy"
    yahoo, yahoo_status = await hub.yahoo()
    assert yahoo_status.state in {"ok", "error"}
    skipped, skipped_status = await hub.brsapi()
    assert skipped == []
    assert skipped_status.state == "skipped"
