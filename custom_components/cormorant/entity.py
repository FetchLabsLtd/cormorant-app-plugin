"""What a rule's switch, button and sensor have in common."""

from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.entity import Entity

from .const import DOMAIN
from .rule import Rule


class RuleEntity(Entity):
    """Part of a rule."""

    _attr_has_entity_name = True
    _attr_should_poll = False

    def __init__(self, rule: Rule, key: str) -> None:
        """Belong to the rule's own device."""
        self.rule = rule
        self._attr_translation_key = key
        self._attr_unique_id = f"{rule.id}_{key}"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, rule.id)},
            name=rule.name,
            manufacturer="Fetch Labs",
            model="Sound rule",
            entry_type=DeviceEntryType.SERVICE,
        )
