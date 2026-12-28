"""What the app can ask for.

Each request is signed with a key that's only in the code the app scanned, so
it's never on the network by itself, and each works once.
"""

from __future__ import annotations

import asyncio
import binascii
import contextlib
import hmac
import json
import logging
import secrets
from base64 import b64decode
from collections.abc import Awaitable, Callable
from datetime import timedelta
from hashlib import sha256
from types import MappingProxyType
from typing import Any
from urllib.parse import urlsplit

import probatio
from homeassistant.components.media_player import DOMAIN as MEDIA_PLAYER
from homeassistant.components.media_player import MediaPlayerEntityFeature
from homeassistant.config_entries import ConfigEntry, ConfigEntryState, ConfigSubentry
from homeassistant.const import (
    ATTR_ENTITY_ID,
    ATTR_FRIENDLY_NAME,
    ATTR_RESTORED,
    ATTR_SUPPORTED_FEATURES,
    STATE_UNAVAILABLE,
)
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import area_registry as ar
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.util import dt as dt_util

from . import media_source as recordings
from .alerts import SUBSCRIPTION
from .const import (
    CONF_AFTER,
    CONF_BEFORE,
    CONF_CAMERA,
    CONF_DWELL,
    CONF_GAP,
    CONF_KEY,
    CONF_LABEL,
    CONF_PLAYS,
    CONF_QUIET,
    CONF_RECORDING,
    CONF_REST,
    CONF_SENSORS,
    CONF_SERVER,
    CONF_SPEAKERS,
    CONF_VOLUME,
    CONF_WHEN,
    CONF_ZONE,
    DOMAIN,
    RULE,
)
from .player import async_play, available
from .quiet import PAUSES, PLACES, async_learn_zones

_LOGGER = logging.getLogger(__name__)
FRIGATE = "frigate"
# Enough for a recording, in base64.
MOST_BYTES = 4 * 1024 * 1024 + 64 * 1024
CLOCKS_DIFFER = 5 * 60
MOST_RULES = 40
MOST_PHONES = 20
MORNING = 7


class Refused(Exception):
    """Why something wasn't done, as one word the app knows."""


class Guard:
    """Knows the app's requests from anyone else's."""

    def __init__(self, key: str) -> None:
        """Start with none seen."""
        self._key = key.encode()
        self._seen: dict[str, float] = {}

    def check(self, time: str, nonce: str, signature: str, body: bytes) -> None:
        """Raise unless it's signed, recent, and new."""
        expected = hmac.new(self._key, f"{time}.{nonce}.".encode() + body, sha256)
        if not hmac.compare_digest(
            expected.hexdigest().encode(), signature.encode(errors="replace")
        ):
            raise Refused("not_connected")
        now = dt_util.utcnow().timestamp()
        # It's signed, so it's a number the app wrote.
        if abs(now - float(time)) > CLOCKS_DIFFER:
            raise Refused("clock")
        self._seen = {
            seen: at for seen, at in self._seen.items() if now - at < 2 * CLOCKS_DIFFER
        }
        if nonce in self._seen:
            raise Refused("repeated")
        self._seen[nonce] = now


_name = probatio.All(cv.string, probatio.Strip, probatio.Length(min=1, max=60))
_id = probatio.All(str, probatio.Match(r"^[A-Za-z0-9-]{1,64}$"))
_place = probatio.All(str, probatio.Length(min=1, max=128))
_speakers = probatio.All(
    cv.entity_ids, probatio.Length(min=1, max=20), [cv.entity_domain(MEDIA_PLAYER)]
)


def _whole(low: int, high: int) -> probatio.All:
    return probatio.All(probatio.Coerce(int), probatio.Range(min=low, max=high))


def _time(value: Any) -> str:
    return cv.time(value).isoformat()


SCHEMAS: dict[str, dict[Any, Any]] = {
    "status": {},
    "save_message": {
        probatio.Required("name"): _name,
        probatio.Required("audio"): str,
    },
    "delete_message": {probatio.Required("message"): _id},
    "play": {
        probatio.Required("message"): _id,
        probatio.Required(CONF_SPEAKERS): _speakers,
        probatio.Required(CONF_VOLUME): _whole(5, 100),
    },
    "save_rule": {
        probatio.Optional("rule"): _id,
        probatio.Required("name"): _name,
        probatio.Required(CONF_SERVER): _id,
        probatio.Optional("host", default=""): cv.string,
        probatio.Required(CONF_CAMERA): _place,
        probatio.Optional(CONF_ZONE): probatio.Any(None, _place),
        probatio.Required(CONF_LABEL): _place,
        probatio.Required("message"): _id,
        probatio.Required(CONF_SPEAKERS): _speakers,
        probatio.Required(CONF_VOLUME): _whole(5, 100),
        probatio.Required(CONF_DWELL): _whole(0, 120),
        probatio.Required(CONF_PLAYS): _whole(1, 5),
        probatio.Required(CONF_GAP): _whole(2, 120),
        probatio.Required(CONF_AFTER): _time,
        probatio.Required(CONF_BEFORE): _time,
        probatio.Required(CONF_REST): _whole(0, 3600),
    },
    "delete_rule": {probatio.Required("rule"): _id},
    "turn": {probatio.Required("rule"): _id, probatio.Required("on"): bool},
    "try": {probatio.Required("rule"): _id},
    "stop": {probatio.Required("rule"): _id},
    "resume": {probatio.Required("rule"): _id},
    "phone": {
        probatio.Required("phone"): _id,
        probatio.Required("pauses"): PAUSES,
        probatio.Required("places"): PLACES,
        probatio.Required("alerts"): probatio.Any(None, SUBSCRIPTION),
    },
    "forget_phone": {probatio.Required("phone"): _id},
}
# Someone whose Pro has ended can still tidy up.
FREE = {
    "status", "delete_message", "delete_rule", "turn", "stop", "forget_phone",
}  # fmt: skip


class Commands:
    """Does what the app asks."""

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry) -> None:
        """Belong to the one entry there is."""
        self.hass = hass
        self.entry = entry
        self.guard = Guard(entry.data[CONF_KEY])
        self._changing = asyncio.Lock()

    async def async_do(self, body: bytes) -> dict[str, Any]:
        """Do one thing, and answer with how everything now is."""
        try:
            asked = json.loads(body)
            name = asked.pop("do")
            values = probatio.Schema(SCHEMAS[name])(asked)
        except (AttributeError, KeyError, TypeError, ValueError) as err:
            raise Refused("not_understood") from err
        except probatio.Invalid as err:
            _LOGGER.debug("Refused %s: %s", name, err)
            raise Refused("not_understood") from err
        if name not in FREE and not self._running.pro.is_active:
            raise Refused("needs_pro")
        if name != "status":
            do: Callable[..., Awaitable[None]] = getattr(self, f"_{name}")
            async with self._changing:
                await do(**values)
        return self._status()

    @property
    def _running(self) -> Any:
        return self.entry.runtime_data

    def _rule(self, rule: str) -> Any:
        for one in self._running.rules:
            if one.id == rule:
                return one
        raise Refused("no_rule")

    # What there is

    @callback
    def _status(self) -> dict[str, Any]:
        memory = self._running.memory
        now = dt_util.utcnow().timestamp()
        used = {s for rule in self._running.rules for s in rule.data[CONF_SPEAKERS]}
        return {
            "active": self._running.pro.is_active,
            "frigate": bool(self.hass.config_entries.async_loaded_entries(FRIGATE)),
            "messages": [
                {"id": key, "name": m["name"], "seconds": m["seconds"]}
                for key, m in memory.messages.items()
            ],
            "speakers": sorted(
                (
                    speaker
                    for state in self.hass.states.async_all(MEDIA_PLAYER)
                    if (speaker := self._speaker(state, used))
                ),
                key=lambda s: s["name"].lower(),
            ),
            "rules": [self._describe(rule, now) for rule in self._running.rules],
            "events": [
                {k: e.get(k) for k in ("id", "rule", "at", "moved", "decided")}
                for e in memory.events
            ],
        }

    def _speaker(self, state: Any, used: set[str]) -> dict[str, Any] | None:
        entity_id = state.entity_id
        can = state.attributes.get(ATTR_SUPPORTED_FEATURES, 0)
        there = state.state != STATE_UNAVAILABLE and bool(
            can & MediaPlayerEntityFeature.PLAY_MEDIA
        )
        if not there and entity_id not in used:
            return None
        area = None
        if entity := er.async_get(self.hass).async_get(entity_id):
            area = entity.area_id
            if not area and entity.device_id:
                device = dr.async_get(self.hass).async_get(entity.device_id)
                area = device.area_id if device else None
        room = ar.async_get(self.hass).async_get_area(area) if area else None
        return {
            "id": entity_id,
            "name": state.attributes.get(ATTR_FRIENDLY_NAME) or entity_id,
            "area": room.name if room else None,
            "available": there,
        }

    def _describe(self, rule: Any, now: float) -> dict[str, Any]:
        data, when = rule.data, rule.data.get(CONF_WHEN, {})
        media = data[CONF_RECORDING]["media_content_id"]
        ours = f"media-source://{DOMAIN}/"
        until = self._running.memory.stopped.get(rule.id, 0)
        return {
            "id": rule.id,
            "name": rule.name,
            "on": rule.enabled,
            "server": data.get(CONF_SERVER),
            "camera": data.get(CONF_CAMERA),
            "zone": data.get(CONF_ZONE),
            "label": data.get(CONF_LABEL),
            "message": media.removeprefix(ours) if media.startswith(ours) else None,
            "stopped": until if until > now else None,
            **{k: data[k] for k in (CONF_SPEAKERS,)},
            **{
                k: int(data[k]) for k in (CONF_VOLUME, CONF_DWELL, CONF_PLAYS, CONF_GAP)
            },
            "after": when.get(CONF_AFTER, "00:00:00"),
            "before": when.get(CONF_BEFORE, "00:00:00"),
            "rest": int(when.get(CONF_REST, 0)),
        }

    # Recordings

    async def _save_message(self, name: str, audio: str) -> None:
        memory = self._running.memory
        if len(memory.messages) >= recordings.MOST_MESSAGES:
            raise Refused("too_many")
        try:
            sound = b64decode(audio, validate=True)
            length = await self.hass.async_add_executor_job(recordings.seconds, sound)
        except (binascii.Error, ValueError) as err:
            raise Refused("not_a_recording") from err
        key = secrets.token_hex(8)
        path = recordings.file(self.hass, key)

        def write() -> None:
            path.parent.mkdir(exist_ok=True)
            path.write_bytes(sound)

        try:
            await self.hass.async_add_executor_job(write)
        except OSError as err:
            raise Refused("not_saved") from err
        memory.messages[key] = {"name": name, "seconds": round(length, 1)}
        await memory.async_save()

    def _known(self, message: str) -> dict[str, Any]:
        if found := self._running.memory.messages.get(message):
            return found
        raise Refused("no_message")

    async def _delete_message(self, message: str) -> None:
        self._known(message)
        media = recordings.recording(message)["media_content_id"]
        if any(
            r.data[CONF_RECORDING]["media_content_id"] == media
            for r in self._running.rules
        ):
            raise Refused("in_use")
        path = recordings.file(self.hass, message)
        with contextlib.suppress(OSError):
            await self.hass.async_add_executor_job(path.unlink, True)
        del self._running.memory.messages[message]
        await self._running.memory.async_save()

    async def _play(self, message: str, speakers: list[str], volume: int) -> None:
        length = self._known(message)["seconds"]
        try:
            available(self.hass, speakers)
        except HomeAssistantError as err:
            raise Refused("no_speakers") from err
        sound = {
            CONF_RECORDING: recordings.recording(message),
            CONF_SPEAKERS: speakers,
            CONF_VOLUME: volume,
            CONF_PLAYS: 1,
            # Long enough to fetch it and finish before the volume goes back.
            CONF_GAP: length + 3,
        }

        async def play() -> None:
            try:
                await async_play(self.hass, sound, lambda: False)
            except HomeAssistantError as err:
                _LOGGER.warning("Message not played: %s", err)

        self.entry.async_create_background_task(self.hass, play(), f"{DOMAIN} message")

    # Rules

    async def _save_rule(self, rule: str | None = None, **values: Any) -> None:
        self._known(values["message"])
        before = self._rule(rule).data if rule else {}
        same_place = before and all(
            before.get(k) == values.get(k)
            for k in (CONF_SERVER, CONF_CAMERA, CONF_ZONE, CONF_LABEL)
        )
        if same_place:
            sensors = before[CONF_SENSORS]
        else:
            place = values.get(CONF_ZONE) or values[CONF_CAMERA]
            sensors = [await self._sensor(place, values[CONF_LABEL], values["host"])]
        data = {
            **{
                k: values.get(k)
                for k in (
                    CONF_SERVER, CONF_CAMERA, CONF_ZONE, CONF_LABEL, CONF_SPEAKERS,
                    CONF_VOLUME, CONF_DWELL, CONF_PLAYS, CONF_GAP,
                )
            },
            CONF_SENSORS: sensors,
            CONF_RECORDING: recordings.recording(values["message"]),
            CONF_WHEN: {
                CONF_AFTER: values[CONF_AFTER],
                CONF_BEFORE: values[CONF_BEFORE],
                CONF_REST: values[CONF_REST],
                # Chosen in Home Assistant, where the app can't see it.
                CONF_QUIET: before.get(CONF_WHEN, {}).get(CONF_QUIET, []),
            },
        }  # fmt: skip
        entries = self.hass.config_entries
        if rule:
            subentry = self.entry.subentries[rule]
            await self._changed(
                lambda: entries.async_update_subentry(
                    self.entry, subentry, data=data, title=values["name"]
                )
            )
            return
        if len(self._running.rules) >= MOST_RULES:
            raise Refused("too_many")
        added = ConfigSubentry(
            data=MappingProxyType(data),
            subentry_type=RULE,
            title=values["name"],
            unique_id=None,
        )
        await self._changed(lambda: entries.async_add_subentry(self.entry, added))

    async def _delete_rule(self, rule: str) -> None:
        self._rule(rule)
        self._running.memory.stopped.pop(rule, None)
        await self._changed(
            lambda: self.hass.config_entries.async_remove_subentry(self.entry, rule)
        )

    async def _changed(self, change: Callable[[], bool]) -> None:
        """Change the rules, and wait for the new ones to be running."""
        before = self._running
        if not change():
            return
        for _ in range(100):
            await asyncio.sleep(0.1)
            if (
                self.entry.state is ConfigEntryState.LOADED
                and self._running is not before
            ):
                return
        raise Refused("not_running")

    async def _sensor(self, place: str, label: str, host: str) -> str:
        """Find what says something's in a place.

        Home Assistant learns of a new spot only as its Frigate integration
        starts, so it's started again if the sensor isn't there.
        """
        frigates = self.hass.config_entries.async_loaded_entries(FRIGATE)
        if not frigates:
            raise Refused("no_frigate")
        if len(frigates) > 1:
            frigates = [
                f for f in frigates if urlsplit(str(f.data.get("url"))).hostname == host
            ] or frigates
        if found := self._find(frigates, place, label):
            return found
        for frigate in frigates:
            await self.hass.config_entries.async_reload(frigate.entry_id)
        for _ in range(20):
            if found := self._find(frigates, place, label):
                return found
            await asyncio.sleep(0.5)
        raise Refused("no_sensor")

    def _find(self, frigates: list[ConfigEntry], place: str, label: str) -> str | None:
        registry = er.async_get(self.hass)
        for frigate in frigates:
            wanted = f"{frigate.entry_id}:occupancy_sensor:{place}_{label}"
            for entity in er.async_entries_for_config_entry(registry, frigate.entry_id):
                if entity.unique_id != wanted:
                    continue
                state = self.hass.states.get(entity.entity_id)
                # Home Assistant keeps showing one that Frigate no longer has.
                if state and not state.attributes.get(ATTR_RESTORED):
                    return entity.entity_id
        return None

    async def _turn(self, rule: str, on: bool) -> None:
        switch = er.async_get(self.hass).async_get_entity_id(
            "switch", DOMAIN, f"{self._rule(rule).id}_on"
        )
        if not switch:
            raise Refused("no_rule")
        await self.hass.services.async_call(
            "switch",
            "turn_on" if on else "turn_off",
            {ATTR_ENTITY_ID: switch},
            blocking=True,
        )

    async def _try(self, rule: str) -> None:
        try:
            await self._rule(rule).async_test()
        except HomeAssistantError as err:
            raise Refused(err.translation_key or "not_played") from err

    async def _stop(self, rule: str) -> None:
        """Until morning: seven o'clock where the house is."""
        found = self._rule(rule)
        now = dt_util.now()
        morning = now.replace(hour=MORNING, minute=0, second=0, microsecond=0)
        if morning <= now:
            morning += timedelta(days=1)
        self._running.memory.stopped[rule] = morning.timestamp()
        self._running.memory.save()
        found.stop()

    async def _resume(self, rule: str) -> None:
        self._running.memory.stopped.pop(self._rule(rule).id, None)
        self._running.memory.save()

    # Phones

    async def _phone(self, phone: str, **wants: Any) -> None:
        if not await async_learn_zones(wants["pauses"]):
            raise Refused("not_understood")
        phones = self._running.memory.phones
        if phone not in phones and len(phones) >= MOST_PHONES:
            del phones[min(phones, key=lambda p: phones[p]["heard"])]
        phones[phone] = {**wants, "heard": dt_util.utcnow().timestamp()}
        self._running.memory.save()

    async def _forget_phone(self, phone: str) -> None:
        self._running.memory.phones.pop(phone, None)
        self._running.memory.save()
