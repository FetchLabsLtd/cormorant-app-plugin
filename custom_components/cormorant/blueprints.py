"""Puts the blueprints that come with Cormorant where Home Assistant looks."""

from __future__ import annotations

from hashlib import sha256
from pathlib import Path

from homeassistant.components.automation import automations_with_blueprint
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
        digest = sha256(content).hexdigest()
        # The same as ours is ours, such as one kept when Cormorant was removed.
        if there not in (installed.get(source.name), digest):
            continue
        if there != digest:
            target.mkdir(parents=True, exist_ok=True)
            file.write_bytes(content)
        result[source.name] = digest
    return result


def delete_blueprints(target: Path, installed: dict[str, str]) -> None:
    """Delete what was added, other than any that's been changed since."""
    for name, digest in installed.items():
        file = target / name
        if file.is_file() and sha256(file.read_bytes()).hexdigest() == digest:
            file.unlink()
    if target.is_dir() and not any(target.iterdir()):
        target.rmdir()


def _store(hass: HomeAssistant) -> Store[dict[str, str]]:
    return Store(hass, 1, f"{DOMAIN}.blueprints")


def _target(hass: HomeAssistant) -> Path:
    return Path(hass.config.path("blueprints", "automation", DOMAIN))


async def async_remove_blueprints(hass: HomeAssistant) -> None:
    """Delete the blueprints, other than any an automation is made from."""
    store = _store(hass)
    unused = {
        name: digest
        for name, digest in (await store.async_load() or {}).items()
        if not automations_with_blueprint(hass, f"{DOMAIN}/{name}")
    }
    await hass.async_add_executor_job(delete_blueprints, _target(hass), unused)
    await store.async_remove()


async def async_install_blueprints(hass: HomeAssistant) -> None:
    """Add the blueprints, remembering which version of each was added."""
    store = _store(hass)
    installed = await store.async_load() or {}
    target = _target(hass)
    result = await hass.async_add_executor_job(copy_blueprints, target, installed)
    if result != installed:
        await store.async_save(result)
