"""The stand-in browser itself."""

import pytest

from jobrescue.apply.browser import BrowserError
from jsdom_browser import JsdomBrowser


@pytest.mark.parametrize("url", ["http://example.com/", "http://localhost:1/", "https://127.0.0.1/", "file:///etc/hostname"])
async def test_opens_only_this_computer(url):
    browser = JsdomBrowser()
    await browser.start()
    try:
        with pytest.raises(BrowserError, match="only opens 127.0.0.1"):
            await browser.goto(url)
    finally:
        await browser.close()
