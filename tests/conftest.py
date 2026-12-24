import httpx
import pytest

from osintpeek import browser, notify, providers


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    """Tests use MockTransport. Anything else fails at once instead of going out."""
    async def refuse(self, request):
        raise httpx.ConnectError("tests must not use the network")

    async def no_browser(self):
        raise browser.BrowserUnavailable("tests must not use the network")

    monkeypatch.setattr(browser.BrowserFetcher, "__aenter__", no_browser)
    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", refuse)
    monkeypatch.setattr(providers, "SOURCE_DEADLINE", 0.05)
    monkeypatch.setattr(providers, "RETRY_DELAY", 0.01)
    monkeypatch.setattr(notify, "PROGRAM", "no-such-program")  # no notifications on the desktop
