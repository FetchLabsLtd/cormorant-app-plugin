"""A page that opens the app.

Home Assistant only lets its pages link to web addresses, so a
`cormorant://` link does nothing there. This page is one it can link to, and
it opens the app from the browser.

What the app needs comes after the `#`, which browsers keep to themselves. The
page is the same for everyone and holds nothing private.
"""

from __future__ import annotations

from base64 import b64encode
from hashlib import sha256

from aiohttp import web
from homeassistant.components.http import HomeAssistantView

PATH = "/api/cormorant/open"
BUTTON_PATH = "/api/cormorant/open.svg"

# Home Assistant's pages can hold links and pictures, but not buttons.
BUTTON = """<svg xmlns="http://www.w3.org/2000/svg" width="280" height="56">
<rect width="280" height="56" rx="28" fill="#0a62c9"/>
<text x="140" y="35" fill="#fff" font-family="system-ui, sans-serif" font-size="19"
 font-weight="600" text-anchor="middle">Open Cormorant</text>
</svg>
"""

SCRIPT = """
function open() {
  const given = new URLSearchParams(location.hash.slice(1));
  const wanted = new URLSearchParams();
  // Only what the app's own code holds, whatever else is in the address.
  for (const name of ["url", "id", "key"]) wanted.set(name, given.get(name) ?? "");
  const link = "cormorant://homeassistant?" + wanted;
  document.querySelector("a").href = link;
  location.href = link;
}
// A tab that's already here is used again, without loading the page.
addEventListener("hashchange", open);
open();
"""

PAGE = f"""<!DOCTYPE html>
<html lang="en">
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Open Cormorant</title>
<style>
:root {{ color-scheme: light dark; }}
body {{ font: 17px/1.5 system-ui, sans-serif; max-width: 22em; margin: 20vh auto 0;
  padding: 0 1.5em; text-align: center; }}
a {{ display: block; margin: 1.5em 0; padding: .8em; border-radius: 2em;
  background: #0a62c9; color: #fff; font-weight: 600; text-decoration: none; }}
</style>
<h1>Open Cormorant</h1>
<p>Choose Connect in the app, then go back to Home Assistant.</p>
<a href="#">Open Cormorant</a>
<script>{SCRIPT}</script>
</html>
"""

POLICY = (
    "default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'; "
    "frame-ancestors 'none'; "
    f"script-src 'sha256-{b64encode(sha256(SCRIPT.encode()).digest()).decode()}'"
)


class ButtonView(HomeAssistantView):
    """Serves the picture of a button. Pictures are asked for without a sign-in."""

    url = BUTTON_PATH
    name = "api:cormorant:open:button"
    requires_auth = False

    async def get(self, request: web.Request) -> web.Response:
        """Give everyone the same picture."""
        return web.Response(text=BUTTON, content_type="image/svg+xml")


class OpenAppView(HomeAssistantView):
    """Serves the page. The browser it opens in isn't signed in."""

    url = PATH
    name = "api:cormorant:open"
    requires_auth = False

    async def get(self, request: web.Request) -> web.Response:
        """Give everyone the same page."""
        return web.Response(
            text=PAGE,
            content_type="text/html",
            headers={
                "Content-Security-Policy": POLICY,
                "Referrer-Policy": "no-referrer",
                # So that an update to it is seen straight away.
                "Cache-Control": "no-store",
            },
        )
