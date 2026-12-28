"""Says when a rule last played."""

from __future__ import annotations

from datetime import datetime

from homeassistant.components.sensor import RestoreSensor, SensorDeviceClass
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
        async_add_entities(
            [LastPlayedSensor(rule, "last_played")], config_subentry_id=rule.id
        )


class LastPlayedSensor(RuleEntity, RestoreSensor):
    """When the rule last played."""

    _attr_device_class = SensorDeviceClass.TIMESTAMP

    async def async_added_to_hass(self) -> None:
        """Remember the last time, and hear about the next."""
        await super().async_added_to_hass()
        last = await self.async_get_last_sensor_data()
        if last and isinstance(last.native_value, datetime):
            self.rule.last_played = last.native_value
        self.rule.played = self.async_write_ha_state

    async def async_will_remove_from_hass(self) -> None:
        """Stop listening."""
        self.rule.played = None

    @property
    def native_value(self) -> datetime | None:
        """When it last played."""
        return self.rule.last_played
