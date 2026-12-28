"""A rule: play a recording when something stays where it shouldn't."""

from __future__ import annotations

import asyncio
import logging
import secrets
from collections.abc import Callable
from datetime import datetime, time, timedelta
from typing import Any

from homeassistant.config_entries import ConfigEntry, ConfigSubentry
from homeassistant.const import STATE_OFF, STATE_ON
from homeassistant.core import Event, EventStateChangedData, HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.event import async_call_later, async_track_state_change_event
from homeassistant.util import dt as dt_util

from .alerts import async_tell
from .const import (
    CONF_AFTER,
    CONF_BEFORE,
    CONF_CAMERA,
    CONF_DWELL,
    CONF_GAP,
    CONF_PLAYS,
    CONF_QUIET,
    CONF_REST,
    CONF_SENSORS,
    CONF_SERVER,
    CONF_SPEAKERS,
    CONF_WHEN,
    DOMAIN,
)
from .memory import Memory
from .player import async_play, available
from .pro import Pro
from .quiet import is_quiet

_LOGGER = logging.getLogger(__name__)
# How long it has to move before the sound is said not to have worked.
WATCH = 60


def in_hours(now: time, after: time, before: time) -> bool:
    """Whether now is between two times, which may run past midnight."""
    if after == before:
        return True
    if after < before:
        return after <= now < before
    return now >= after or now < before


class Rule:
    """Watches a rule's sensors and plays its recording."""

    def __init__(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        subentry: ConfigSubentry,
        pro: Pro,
        memory: Memory,
    ) -> None:
        """Read the rule's settings."""
        self.hass = hass
        self.entry = entry
        self._pro = pro
        self._memory = memory
        self.id = subentry.subentry_id
        self.name = subentry.title
        self.enabled = True
        self.last_played: datetime | None = None
        self.played: Callable[[], None] | None = None
        self.data: dict[str, Any] = dict(subentry.data)
        self._when: dict[str, Any] = self.data.get(CONF_WHEN, {})
        self._waiting: dict[str, Callable[[], None]] = {}
        self._task: asyncio.Task[None] | None = None
        self._rest_until: datetime | None = None
        # What's played, and whether it worked isn't known yet.
        self._watching: dict[str, Any] | None = None
        self._decide: Callable[[], None] | None = None

    @callback
    def start(self) -> Callable[[], None]:
        """Start watching. Returns what stops it."""
        unsubscribe = async_track_state_change_event(
            self.hass, self.data[CONF_SENSORS], self._changed
        )

        @callback
        def stop() -> None:
            unsubscribe()
            self.stop()
            self._stop_watching()

        return stop

    @callback
    def stop(self) -> None:
        """Forget anything waiting, and stop playing again."""
        for cancel in self._waiting.values():
            cancel()
        self._waiting.clear()
        if self._task:
            self._task.cancel()

    @callback
    def _changed(self, event: Event[EventStateChangedData]) -> None:
        sensor = event.data["entity_id"]
        old, new = event.data["old_state"], event.data["new_state"]
        if new is not None and new.state == STATE_ON:
            # From off only: a sensor coming back online isn't an arrival.
            if old is None or old.state != STATE_OFF or sensor in self._waiting:
                return

            @callback
            def stayed(_now: datetime) -> None:
                self._waiting.pop(sensor, None)
                self._stayed(sensor)

            self._waiting[sensor] = async_call_later(
                self.hass, self.data[CONF_DWELL], stayed
            )
            return
        if cancel := self._waiting.pop(sensor, None):
            cancel()
        watching = self._watching
        if watching and watching["sensor"] == sensor:
            if new is not None and new.state == STATE_OFF:
                self._decided(dt_util.utcnow().timestamp() - watching["at"])
            else:
                # It's gone offline, so there's no telling.
                self._stop_watching()

    @callback
    def _stayed(self, sensor: str) -> None:
        resting = self._rest_until and dt_util.utcnow() < self._rest_until
        if self._task or resting or not self._allowed:
            return
        try:
            self._pro.require()
        except HomeAssistantError as err:
            _LOGGER.warning("%s: %s", self.name, err)
            return

        def still_there() -> bool:
            return self._allowed and self.hass.states.is_state(sensor, STATE_ON)

        self._begin(self.data[CONF_PLAYS], still_there, sensor)

    @property
    def _allowed(self) -> bool:
        return (
            self.enabled
            and self._memory.stopped.get(self.id, 0) < dt_util.utcnow().timestamp()
            and not is_quiet(self._memory.phones, self.data)
            and in_hours(
                dt_util.now().time(),
                time.fromisoformat(self._when.get(CONF_AFTER, "00:00:00")),
                time.fromisoformat(self._when.get(CONF_BEFORE, "00:00:00")),
            )
            and not any(
                self.hass.states.is_state(quiet, STATE_ON)
                for quiet in self._when.get(CONF_QUIET, [])
            )
        )

    @callback
    def resume(self) -> None:
        """Forget being stopped for the night."""
        if self._memory.stopped.pop(self.id, None):
            self._memory.save()

    async def async_test(self) -> None:
        """Play it once now, whatever the time."""
        self._pro.require()
        if self._task:
            raise HomeAssistantError(
                translation_domain=DOMAIN, translation_key="already_playing"
            )
        available(self.hass, self.data[CONF_SPEAKERS])
        self._begin(1, lambda: True)

    @callback
    def _begin(
        self, plays: int, still_wanted: Callable[[], bool], sensor: str | None = None
    ) -> None:
        self._task = self.entry.async_create_background_task(
            self.hass, self._play(plays, still_wanted, sensor), f"{DOMAIN} {self.name}"
        )

    async def _play(
        self, plays: int, still_wanted: Callable[[], bool], sensor: str | None
    ) -> None:
        @callback
        def heard() -> None:
            self._heard()
            if sensor and not self._watching:
                self._watch(sensor)

        try:
            await async_play(
                self.hass, {**self.data, CONF_PLAYS: plays}, still_wanted, heard
            )
        except HomeAssistantError as err:
            _LOGGER.warning("%s: %s", self.name, err)
        finally:
            self._rest_until = dt_util.utcnow() + timedelta(
                seconds=self._when.get(CONF_REST, 0)
            )
            self._task = None

    @callback
    def _heard(self) -> None:
        self.last_played = dt_util.utcnow()
        if self.played:
            self.played()

    @callback
    def _watch(self, sensor: str) -> None:
        """Note that it played, and see whether it works."""
        at = round(dt_util.utcnow().timestamp(), 3)
        event = {
            "id": f"{at:.3f}-{secrets.token_hex(3)}",
            "rule": self.id,
            "name": self.name,
            "server": self.data.get(CONF_SERVER),
            "camera": self.data.get(CONF_CAMERA),
            "sensor": sensor,
            "at": at,
            "moved": None,
            "decided": False,
        }
        self._watching = event
        self._memory.events.append(event)
        self._memory.save()

        @callback
        def over(_now: datetime) -> None:
            self._decide = None
            self._decided(None)

        # However long it plays for, plus a moment for the last one to work.
        playing = self.data[CONF_PLAYS] * self.data[CONF_GAP] + 10
        self._decide = async_call_later(self.hass, max(WATCH, playing), over)

    @callback
    def _decided(self, moved: float | None) -> None:
        """Keep how it went, and tell the phones."""
        event = self._watching
        self._stop_watching()
        if event is None:
            return
        event["moved"] = None if moved is None else round(moved, 1)
        event["decided"] = True
        self._memory.save()
        self.entry.async_create_background_task(
            self.hass, async_tell(self.hass, self._memory, event), f"{DOMAIN} alert"
        )

    @callback
    def _stop_watching(self) -> None:
        if self._decide:
            self._decide()
        self._decide = None
        self._watching = None
