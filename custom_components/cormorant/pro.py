"""Keeps hold of whether Pro is paid for, and hears from the app about it."""

from __future__ import annotations

from datetime import datetime
from http import HTTPStatus
from urllib.parse import urlencode

from aiohttp import hdrs, web
from homeassistant.components import webhook
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_WEBHOOK_ID
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.network import get_url
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from .commands import MOST_BYTES as MOST_COMMAND_BYTES
from .commands import Commands, Refused
from .const import CONF_KEY, DOMAIN
from .handoff import PATH
from .purchase import Purchase, read_purchase

LAPSED = "pro_lapsed"
# A purchase is a few thousand characters.
MOST_BYTES = 32 * 1024
MOST_PURCHASES = 10


def _store(hass: HomeAssistant) -> Store[dict[str, dict[str, str | None]]]:
    return Store(hass, 1, f"{DOMAIN}.purchases", private=True)


async def async_forget_purchases(hass: HomeAssistant) -> None:
    """Forget every purchase, and anything said about them in Repairs."""
    ir.async_delete_issue(hass, DOMAIN, LAPSED)
    await _store(hass).async_remove()


class Pro:
    """The purchases phones have shown."""

    def __init__(
        self, hass: HomeAssistant, entry: ConfigEntry, commands: Commands
    ) -> None:
        """Start with none."""
        self.hass = hass
        self._webhook_id: str = entry.data[CONF_WEBHOOK_ID]
        self._key: str = entry.data[CONF_KEY]
        self._commands = commands
        self._store = _store(hass)
        self._purchases: dict[str, Purchase] = {}

    async def async_load(self) -> None:
        """Remember what's been shown."""
        for key, saved in (await self._store.async_load() or {}).items():
            signed = dt_util.parse_datetime(saved["signed"] or "")
            until = saved["until"]
            ends = dt_util.parse_datetime(until) if until else None
            if signed and (ends or until is None):
                self._purchases[key] = Purchase(key, ends, signed)

    @callback
    def start(self, entry: ConfigEntry) -> None:
        """Listen to the app."""
        webhook.async_register(
            self.hass,
            DOMAIN,
            "Cormorant",
            self._webhook_id,
            self._received,
            local_only=True,
            allowed_methods=[hdrs.METH_POST],
        )
        entry.async_on_unload(
            lambda: webhook.async_unregister(self.hass, self._webhook_id)
        )
        self._report()

    @property
    def link(self) -> str:
        """What the app opens to connect. Raises if there's no address to give."""
        return f"cormorant://homeassistant?{self._query}"

    @property
    def page(self) -> str:
        """The page that opens the same link, for this Home Assistant's own pages."""
        return f"{PATH}#{self._query}"

    @property
    def _query(self) -> str:
        address = get_url(self.hass, allow_external=False, allow_cloud=False)
        return urlencode({"url": address, "id": self._webhook_id, "key": self._key})

    @property
    def is_active(self) -> bool:
        """Whether Pro is paid for."""
        now = dt_util.utcnow()
        return any(p.until is None or p.until > now for p in self._purchases.values())

    @callback
    def require(self) -> None:
        """Raise if Pro isn't paid for."""
        if not self.is_active:
            self._report()
            raise HomeAssistantError(
                translation_domain=DOMAIN, translation_key="needs_pro"
            )

    async def _received(
        self, hass: HomeAssistant, webhook_id: str, request: web.Request
    ) -> web.Response:
        signature = request.headers.get("X-Cormorant-Signature")
        most = MOST_COMMAND_BYTES if signature else MOST_BYTES
        body = await _read(request, most)
        if body is None:
            return web.Response(status=HTTPStatus.REQUEST_ENTITY_TOO_LARGE)
        if signature:
            return await self._command(request, signature, body)
        purchase = read_purchase(
            body.decode(errors="replace").strip(), dt_util.utcnow()
        )
        if purchase is None:
            return web.json_response({"active": self.is_active}, status=400)
        known = self._purchases.get(purchase.id)
        # An old one sent again says nothing new.
        if known is None or purchase.signed > known.signed:
            self._purchases[purchase.id] = purchase
            await self._save()
        self._report()
        return web.json_response({"active": self.is_active})

    async def _command(
        self, request: web.Request, signature: str, body: bytes
    ) -> web.Response:
        try:
            self._commands.guard.check(
                request.headers.get("X-Cormorant-Time", ""),
                request.headers.get("X-Cormorant-Nonce", ""),
                signature,
                body,
            )
            return web.json_response(await self._commands.async_do(body))
        except Refused as err:
            return web.json_response({"error": str(err)}, status=HTTPStatus.BAD_REQUEST)

    async def _save(self) -> None:
        latest = sorted(self._purchases.values(), key=lambda p: p.signed)
        self._purchases = {p.id: p for p in latest[-MOST_PURCHASES:]}
        await self._store.async_save(
            {
                p.id: {"signed": _text(p.signed), "until": _text(p.until)}
                for p in self._purchases.values()
            }
        )

    @callback
    def _report(self) -> None:
        """Say so in Repairs if Pro was here and has run out."""
        if self.is_active or not self._purchases:
            ir.async_delete_issue(self.hass, DOMAIN, LAPSED)
            return
        ir.async_create_issue(
            self.hass,
            DOMAIN,
            LAPSED,
            is_fixable=False,
            severity=ir.IssueSeverity.WARNING,
            translation_key=LAPSED,
        )


async def _read(request: web.Request, most: int) -> bytes | None:
    """Read all of it, or stop once it's too long."""
    parts, length = [], 0
    async for part in request.content.iter_chunked(64 * 1024):
        length += len(part)
        if length > most:
            return None
        parts.append(part)
    return b"".join(parts)


def _text(value: datetime | None) -> str | None:
    return value.isoformat() if value else None
