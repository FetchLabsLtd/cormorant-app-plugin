"""Playing a recording on some speakers, and putting them back afterwards."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from typing import Any

from homeassistant.components.media_player import (
    ATTR_MEDIA_CONTENT_ID,
    ATTR_MEDIA_CONTENT_TYPE,
    ATTR_MEDIA_VOLUME_LEVEL,
    SERVICE_PLAY_MEDIA,
)
from homeassistant.components.media_player import DOMAIN as MEDIA_PLAYER
from homeassistant.const import ATTR_ENTITY_ID, SERVICE_VOLUME_SET, STATE_UNAVAILABLE
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError

from .const import (
    CONF_GAP,
    CONF_PLAYS,
    CONF_RECORDING,
    CONF_SPEAKERS,
    CONF_VOLUME,
    DOMAIN,
)

_LOGGER = logging.getLogger(__name__)
PLAYING = f"{DOMAIN}_playing"


@callback
def available(hass: HomeAssistant, speakers: list[str]) -> list[str]:
    """Which speakers can play. Raises if none can."""
    found = [
        speaker
        for speaker in speakers
        if (state := hass.states.get(speaker)) and state.state != STATE_UNAVAILABLE
    ]
    if not found:
        raise HomeAssistantError(
            translation_domain=DOMAIN, translation_key="no_speakers"
        )
    return found


async def async_play(
    hass: HomeAssistant,
    sound: dict[str, Any],
    still_wanted: Callable[[], bool],
    heard: Callable[[], None] | None = None,
) -> None:
    """Play it, and again while it's wanted, then put the volume back."""
    speakers = available(hass, sound[CONF_SPEAKERS])
    playing: set[str] = hass.data.setdefault(PLAYING, set())
    # A second would take the first's volume for the speaker's own.
    if playing.intersection(speakers):
        raise HomeAssistantError(
            translation_domain=DOMAIN, translation_key="already_playing"
        )
    playing.update(speakers)
    before = {
        speaker: level
        for speaker in speakers
        if (state := hass.states.get(speaker))
        and (level := state.attributes.get(ATTR_MEDIA_VOLUME_LEVEL)) is not None
    }
    media = {
        key: sound[CONF_RECORDING][key]
        for key in (ATTR_MEDIA_CONTENT_ID, ATTR_MEDIA_CONTENT_TYPE)
    }
    try:
        await _set_volumes(hass, dict.fromkeys(speakers, sound[CONF_VOLUME] / 100))
        for _ in range(int(sound[CONF_PLAYS])):
            played = await asyncio.gather(
                *(_call(hass, SERVICE_PLAY_MEDIA, s, media) for s in speakers)
            )
            if heard and any(played):
                heard()
            await asyncio.sleep(sound[CONF_GAP])
            if not still_wanted():
                break
    finally:
        # On its own, so stopping part way still puts the volume back.
        hass.async_create_task(_finish(hass, before, speakers))


async def _finish(
    hass: HomeAssistant, before: dict[str, float], speakers: list[str]
) -> None:
    try:
        await _set_volumes(hass, before)
    finally:
        hass.data[PLAYING].difference_update(speakers)


async def _set_volumes(hass: HomeAssistant, levels: dict[str, float]) -> None:
    await asyncio.gather(
        *(
            _call(hass, SERVICE_VOLUME_SET, speaker, {ATTR_MEDIA_VOLUME_LEVEL: level})
            for speaker, level in levels.items()
        )
    )


async def _call(
    hass: HomeAssistant, service: str, speaker: str, data: dict[str, Any]
) -> bool:
    """Ask one speaker. One that fails doesn't stop the others."""
    try:
        await hass.services.async_call(
            MEDIA_PLAYER, service, {ATTR_ENTITY_ID: speaker, **data}, blocking=True
        )
    except Exception as err:  # noqa: BLE001 - speakers raise all sorts
        _LOGGER.warning("%s didn't %s: %s", speaker, service, err)
        return False
    return True
