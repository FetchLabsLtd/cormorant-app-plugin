"""Puts the blueprints that come with Cormorant where Home Assistant looks."""

from __future__ import annotations

from hashlib import sha256
from pathlib import Path

from homeassistant.core import HomeAssistant
from homeassistant.helpers.storage import Store

from .const import DOMAIN

SOURCE = Path(__file__).parent / "blueprints"


def copy_blueprints(target: Path, installed: dict[str, str]) -> dict[str, str]:
    """Add new blueprints and update old ones.

    One that's been changed or deleted since it was added is left alone.
    """
    result = dict(installed)
    for source in sorted(SOURCE.glob("*.yaml")):
        content = source.read_bytes()
        file = target / source.name
        there = sha256(file.read_bytes()).hexdigest() if file.exists() else None
        if there != installed.get(source.name):
            continue
        digest = sha256(content).hexdigest()
        if there != digest:
            target.mkdir(parents=True, exist_ok=True)
            file.write_bytes(content)
        result[source.name] = digest
    return result


async def async_install_blueprints(hass: HomeAssistant) -> None:
    """Add the blueprints, remembering which version of each was added."""
    store: Store[dict[str, str]] = Store(hass, 1, f"{DOMAIN}.blueprints")
    installed = await store.async_load() or {}
    target = Path(hass.config.path("blueprints", "automation", DOMAIN))
    result = await hass.async_add_executor_job(copy_blueprints, target, installed)
    if result != installed:
        await store.async_save(result)
