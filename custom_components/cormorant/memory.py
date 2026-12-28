"""What Cormorant remembers: recordings, what played, and what phones asked for."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import timedelta
from typing import Any

from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from .const import DOMAIN
from .quiet import async_learn_zones

KEEP = timedelta(days=60)
MOST_EVENTS = 500
SAVE_AFTER = 2


@dataclass
class Memory:
    """Kept in one file, between restarts."""

    hass: HomeAssistant
    # By id: name, seconds, and the ending of its file.
    messages: dict[str, dict[str, Any]] = field(default_factory=dict)
    # What played, oldest first.
    events: list[dict[str, Any]] = field(default_factory=list)
    # By rule: when it may play again, in seconds since 1970.
    stopped: dict[str, float] = field(default_factory=dict)
    # By phone: its quiet times, and where to send its alerts.
    phones: dict[str, dict[str, Any]] = field(default_factory=dict)

    def __post_init__(self) -> None:
        """Find the file."""
        self._store: Store[dict[str, Any]] = Store(
            self.hass, 1, f"{DOMAIN}.memory", private=True
        )

    async def async_load(self) -> None:
        """Read what was kept."""
        saved = await self._store.async_load() or {}
        self.messages = saved.get("messages", {})
        self.events = saved.get("events", [])
        self.stopped = saved.get("stopped", {})
        self.phones = saved.get("phones", {})
        for phone in self.phones.values():
            await async_learn_zones(phone.get("pauses", []))

    @callback
    def save(self) -> None:
        """Keep it, soon."""
        oldest = (dt_util.utcnow() - KEEP).timestamp()
        self.events = [e for e in self.events if e["at"] > oldest][-MOST_EVENTS:]
        self._store.async_delay_save(self._contents, SAVE_AFTER)

    async def async_save(self) -> None:
        """Keep it now."""
        await self._store.async_save(self._contents())

    async def async_remove(self) -> None:
        """Forget all of it."""
        await self._store.async_remove()

    @callback
    def _contents(self) -> dict[str, Any]:
        return {
            "messages": self.messages,
            "events": self.events,
            "stopped": self.stopped,
            "phones": self.phones,
        }
