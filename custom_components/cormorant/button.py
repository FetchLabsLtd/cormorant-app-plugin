"""Plays a rule's recording now."""

from __future__ import annotations

from homeassistant.components.button import ButtonEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import CormorantConfigEntry
from .entity import RuleEntity


async def async_setup_entry(
    hass: HomeAssistant,
    entry: CormorantConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add one for each rule."""
    for rule in entry.runtime_data.rules:
        async_add_entities([TestButton(rule, "test")], config_subentry_id=rule.id)


class TestButton(RuleEntity, ButtonEntity):
    """Try the recording, speakers and volume."""

    async def async_press(self) -> None:
        """Play it once."""
        await self.rule.async_test()
