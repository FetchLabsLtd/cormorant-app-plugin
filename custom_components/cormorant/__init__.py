"""Cormorant for Home Assistant."""

from __future__ import annotations

import logging
import secrets
from dataclasses import dataclass

import probatio
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import STATE_ON, Platform
from homeassistant.core import HomeAssistant, ServiceCall
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.typing import ConfigType

from .blueprints import async_install_blueprints, async_remove_blueprints
from .commands import Commands
from .const import (
    CONF_GAP,
    CONF_KEY,
    CONF_PLAYS,
    CONF_RECORDING,
    CONF_SPEAKERS,
    CONF_VOLUME,
    DOMAIN,
    RULE,
)
from .handoff import ButtonView, OpenAppView
from .media_source import MessageView, delete_all
from .memory import Memory
from .player import async_play
from .pro import Pro, async_forget_purchases
from .rule import Rule

_LOGGER = logging.getLogger(__name__)
PLATFORMS = [Platform.BUTTON, Platform.SENSOR, Platform.SWITCH]
CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)

PLAY = "play"
CONF_WHILE_ON = "while_on"
PLAY_SCHEMA = probatio.Schema(
    {
        probatio.Required(CONF_RECORDING): probatio.Schema(
            {
                probatio.Required("media_content_id"): cv.string,
                probatio.Required("media_content_type"): cv.string,
            },
            extra=probatio.ALLOW_EXTRA,
        ),
        probatio.Required(CONF_SPEAKERS): cv.entity_ids,
        probatio.Optional(CONF_VOLUME, default=40): probatio.All(
            probatio.Coerce(float), probatio.Range(min=0, max=100)
        ),
        probatio.Optional(CONF_PLAYS, default=1): probatio.All(
            probatio.Coerce(int), probatio.Range(min=1, max=5)
        ),
        probatio.Optional(CONF_GAP, default=10): probatio.All(
            probatio.Coerce(float), probatio.Range(min=0, max=120)
        ),
        probatio.Optional(CONF_WHILE_ON): cv.entity_id,
    }
)


@dataclass
class Running:
    """What's running."""

    pro: Pro
    rules: list[Rule]
    memory: Memory


type CormorantConfigEntry = ConfigEntry[Running]


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """Add the action that blueprints and automations use."""

    async def play(call: ServiceCall) -> None:
        entries: list[CormorantConfigEntry] = hass.config_entries.async_loaded_entries(
            DOMAIN
        )
        if not entries:
            raise HomeAssistantError(
                translation_domain=DOMAIN, translation_key="not_set_up"
            )
        entries[0].runtime_data.pro.require()
        sensor = call.data.get(CONF_WHILE_ON)
        await async_play(
            hass,
            dict(call.data),
            lambda: sensor is None or hass.states.is_state(sensor, STATE_ON),
        )

    hass.http.register_view(ButtonView)
    hass.http.register_view(OpenAppView)
    hass.http.register_view(MessageView)
    hass.services.async_register(DOMAIN, PLAY, play, PLAY_SCHEMA)
    return True


async def async_setup_entry(hass: HomeAssistant, entry: CormorantConfigEntry) -> bool:
    """Start every rule."""
    try:
        await async_install_blueprints(hass)
    except OSError as err:
        # The rules work without them.
        _LOGGER.warning("Couldn't add the blueprints: %s", err)
    if CONF_KEY not in entry.data:
        hass.config_entries.async_update_entry(
            entry, data={**entry.data, CONF_KEY: secrets.token_hex(32)}
        )
    memory = Memory(hass)
    await memory.async_load()
    pro = Pro(hass, entry, Commands(hass, entry))
    await pro.async_load()
    rules = [
        Rule(hass, entry, subentry, pro, memory)
        for subentry in entry.get_subentries_of_type(RULE)
    ]
    entry.runtime_data = Running(pro, rules, memory)
    # The switches first: each one knows whether its rule was left off.
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    for rule in rules:
        entry.async_on_unload(rule.start())
    # Last, as the app can ask for anything the moment this is listening.
    pro.start(entry)
    entry.async_on_unload(entry.add_update_listener(_async_changed))
    return True


async def _async_changed(hass: HomeAssistant, entry: CormorantConfigEntry) -> None:
    await hass.config_entries.async_reload(entry.entry_id)


async def async_unload_entry(hass: HomeAssistant, entry: CormorantConfigEntry) -> bool:
    """Stop every rule."""
    if not await hass.config_entries.async_unload_platforms(entry, PLATFORMS):
        return False
    await entry.runtime_data.memory.async_save()
    return True


async def async_remove_entry(hass: HomeAssistant, entry: CormorantConfigEntry) -> None:
    """Leave nothing behind once Cormorant is deleted."""
    await Memory(hass).async_remove()
    await async_forget_purchases(hass)
    try:
        await hass.async_add_executor_job(delete_all, hass)
        await async_remove_blueprints(hass)
    except OSError as err:
        _LOGGER.warning("Couldn't delete all of Cormorant's files: %s", err)
