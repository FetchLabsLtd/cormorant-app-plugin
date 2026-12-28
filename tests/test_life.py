"""Adding Cormorant, and deleting it."""

from pathlib import Path

import pytest
from homeassistant.config_entries import FlowType
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.network import NoURLAvailableError

from custom_components.cormorant.const import DOMAIN

from .test_rule import setup


async def add(hass):
    flows = hass.config_entries.flow
    result = await flows.async_init(DOMAIN, context={"source": "user"})
    await hass.async_block_till_done()
    return result


async def test_adding_it_goes_on_to_connecting_a_phone(hass):
    await hass.config.async_update(internal_url="http://192.168.1.5:8123")
    kind, flow_id = (await add(hass))["next_flow"]
    assert kind is FlowType.OPTIONS_FLOW
    options = hass.config_entries.options
    assert options.async_get(flow_id)["step_id"] == "init"
    result = await options.async_configure(flow_id, {"next_step_id": "this_device"})
    # There's nothing to scan on the device that's showing it.
    assert not result["data_schema"].schema
    assert "/api/cormorant/open#url=" in result["description_placeholders"]["open"]
    result = await options.async_configure(flow_id, {})
    assert result["type"] == "create_entry"


@pytest.mark.parametrize("device", ["this_device", "another_device"])
async def test_it_says_if_theres_no_address(hass, device, monkeypatch):
    def none(*args, **kwargs):
        raise NoURLAvailableError

    _, flow_id = (await add(hass))["next_flow"]
    monkeypatch.setattr("custom_components.cormorant.pro.get_url", none)
    result = await hass.config_entries.options.async_configure(
        flow_id, {"next_step_id": device}
    )
    assert result["reason"] == "no_address"


def kept(hass):
    return sorted(p.name for p in Path(hass.config.path(".storage")).glob("cormorant*"))


async def test_deleting_it_leaves_nothing(hass, hass_storage):
    entry, _, _ = await setup(hass)
    folder = Path(hass.config.path(DOMAIN))
    folder.mkdir(exist_ok=True)
    (folder / "0123456789abcdef.wav").write_bytes(b"sound")
    blueprints = Path(hass.config.path("blueprints", "automation", DOMAIN))
    assert list(blueprints.glob("*.yaml"))
    entry.runtime_data.memory.events.append({"at": 0})
    await entry.runtime_data.memory.async_save()
    assert f"{DOMAIN}.memory" in hass_storage

    assert await hass.config_entries.async_remove(entry.entry_id)
    await hass.async_block_till_done()
    assert not [key for key in hass_storage if key.startswith(DOMAIN)]
    assert not kept(hass)
    assert not folder.exists()
    assert not blueprints.exists()
    assert not [d for d, _ in ir.async_get(hass).issues if d == DOMAIN]


async def test_deleting_it_keeps_what_is_yours(hass, monkeypatch):
    entry, _, _ = await setup(hass)
    folder = Path(hass.config.path(DOMAIN))
    folder.mkdir(exist_ok=True)
    (folder / "mine.wav").write_bytes(b"sound")
    blueprints = Path(hass.config.path("blueprints", "automation", DOMAIN))
    [blueprint] = blueprints.glob("*.yaml")
    monkeypatch.setattr(
        "custom_components.cormorant.blueprints.automations_with_blueprint",
        lambda hass, path: (
            ["automation.sofa"] if path == f"{DOMAIN}/{blueprint.name}" else []
        ),
    )
    try:
        assert await hass.config_entries.async_remove(entry.entry_id)
        assert (folder / "mine.wav").exists()
        assert blueprint.exists()
    finally:
        (folder / "mine.wav").unlink()
        folder.rmdir()
        blueprint.unlink()


async def test_adding_it_again_after_deleting_it(hass):
    entry, _, _ = await setup(hass)
    assert await hass.config_entries.async_remove(entry.entry_id)
    assert (await add(hass))["type"] == "create_entry"
    assert list(
        Path(hass.config.path("blueprints", "automation", DOMAIN)).glob("*.yaml")
    )
