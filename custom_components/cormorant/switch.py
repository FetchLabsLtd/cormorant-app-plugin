"""Turns a rule on and off."""

from __future__ import annotations

from typing import Any

from homeassistant.components.switch import SwitchEntity
from homeassistant.const import STATE_OFF
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.restore_state import RestoreEntity

from . import CormorantConfigEntry
from .entity import RuleEntity


async def async_setup_entry(
    hass: HomeAssistant,
    entry: CormorantConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add one for each rule."""
    for rule in entry.runtime_data.rules:
        async_add_entities([RuleSwitch(rule, "on")], config_subentry_id=rule.id)


class RuleSwitch(RuleEntity, SwitchEntity, RestoreEntity):
    """Whether the rule plays anything."""

    async def async_added_to_hass(self) -> None:
        """Stay off if it was left off."""
        await super().async_added_to_hass()
        if last := await self.async_get_last_state():
            self.rule.enabled = last.state != STATE_OFF

    @property
    def is_on(self) -> bool:
        """Whether the rule is on."""
        return self.rule.enabled

    async def async_turn_on(self, **kwargs: Any) -> None:
        """Turn the rule on, even if it was stopped for the night."""
        self.rule.enabled = True
        self.rule.resume()
        self.async_write_ha_state()

    async def async_turn_off(self, **kwargs: Any) -> None:
        """Turn the rule off, stopping anything it's playing again."""
        self.rule.enabled = False
        self.rule.stop()
        self.async_write_ha_state()
