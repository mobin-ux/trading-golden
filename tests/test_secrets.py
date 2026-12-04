import logging
from dataclasses import replace

from goldarb.logging_setup import configure_logging
from goldarb.providers.hub import ProviderHub


def test_http_client_logs_stay_below_info():
    configure_logging("INFO")
    assert logging.getLogger("httpx").level >= logging.WARNING
    assert logging.getLogger("httpcore").level >= logging.WARNING


async def test_provider_errors_redact_the_key(settings):
    secret = "super-secret-key"
    hidden = replace(settings, secrets={**settings.secrets, "BRSAPI_KEY": secret})
    hub = ProviderHub(hidden)

    async def boom():
        raise RuntimeError(f"GET https://example.test/latest/?api_key={secret} failed")

    _quotes, status = await hub._run("brsapi", boom())
    assert secret not in status.detail
    assert "***" in status.detail
