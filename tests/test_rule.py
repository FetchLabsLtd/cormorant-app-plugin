"""Rules, their switch and button, the forms and the blueprints."""

from datetime import time, timedelta
from pathlib import Path

import pytest
from homeassistant.components.automation import DOMAIN as AUTOMATION
from homeassistant.config_entries import ConfigSubentryData
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.storage import Store
from homeassistant.setup import async_setup_component
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_fire_time_changed,
    async_mock_service,
)

from custom_components.cormorant.blueprints import SOURCE, copy_blueprints
from custom_components.cormorant.rule import in_hours

DOG = "binary_sensor.sofa_dog_occupancy"
PERSON = "binary_sensor.sofa_person_occupancy"
SPEAKER = "media_player.kitchen"
SOUND = {
    "media_content_id": "media-source://media_source/local/off.mp3",
    "media_content_type": "audio/mpeg",
}
RULE = {
    "sensors": [DOG], "dwell": 3, "recording": SOUND, "speakers": [SPEAKER],
    "volume": 40, "plays": 2, "gap": 0.01,
    "when": {"after": "00:00:00", "before": "00:00:00", "quiet": [PERSON], "rest": 60},
}  # fmt: skip


async def setup(hass, pro=True, **changes):
    hass.states.async_set(DOG, "off")
    hass.states.async_set(PERSON, "off")
    hass.states.async_set(SPEAKER, "idle", {"volume_level": 0.2})
    if pro:
        store = Store(hass, 1, "cormorant.purchases")
        await store.async_save(
            {"a": {"signed": "2026-01-01T00:00:00+00:00", "until": None}}
        )
    entry = MockConfigEntry(
        domain="cormorant",
        data={"webhook_id": "w"},
        subentries_data=[
            ConfigSubentryData(
                data={**RULE, **changes},
                subentry_type="rule",
                title="Sofa",
                unique_id=None,
            )
        ],
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    plays = async_mock_service(hass, "media_player", "play_media")
    volumes = async_mock_service(hass, "media_player", "volume_set")
    return entry, plays, volumes


async def wait(hass, seconds):
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=seconds))
    await hass.async_block_till_done(wait_background_tasks=True)


async def test_plays_while_it_stays_then_puts_the_volume_back(hass):
    _, plays, volumes = await setup(hass)
    hass.states.async_set(DOG, "on")
    await hass.async_block_till_done()
    assert not plays
    await wait(hass, 4)
    assert len(plays) == 2
    assert plays[0].data["media_content_id"] == SOUND["media_content_id"]
    assert [v.data["volume_level"] for v in volumes] == [0.4, 0.2]
    assert hass.states.get("sensor.sofa_last_played").state != "unknown"


async def test_leaving_in_time_plays_nothing(hass):
    _, plays, _ = await setup(hass)
    hass.states.async_set(DOG, "on")
    await hass.async_block_till_done()
    hass.states.async_set(DOG, "off")
    await wait(hass, 4)
    assert not plays


async def test_leaving_part_way_stops_it(hass):
    _, plays, _ = await setup(hass, plays=5, gap=0.05)
    hass.states.async_set(DOG, "on")
    await hass.async_block_till_done()
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=4))
    await hass.async_block_till_done()
    hass.states.async_set(DOG, "off")
    await hass.async_block_till_done(wait_background_tasks=True)
    assert len(plays) == 1


async def test_quiet_sensor_switch_and_coming_back_online(hass):
    _, plays, _ = await setup(hass)
    hass.states.async_set(PERSON, "on")
    hass.states.async_set(DOG, "on")
    await wait(hass, 4)
    assert not plays

    hass.states.async_set(PERSON, "off")
    hass.states.async_set(DOG, "unavailable")
    hass.states.async_set(DOG, "on")
    await wait(hass, 4)
    assert not plays

    await hass.services.async_call(
        "switch", "turn_off", {"entity_id": "switch.sofa_on"}, blocking=True
    )
    hass.states.async_set(DOG, "off")
    hass.states.async_set(DOG, "on")
    await wait(hass, 4)
    assert not plays


async def test_rests_afterwards(hass):
    _, plays, _ = await setup(hass, plays=1)
    for _ in range(2):
        hass.states.async_set(DOG, "off")
        hass.states.async_set(DOG, "on")
        await wait(hass, 4)
    assert len(plays) == 1


async def test_button(hass):
    _, plays, _ = await setup(hass)
    hass.states.async_set(PERSON, "on")
    press = ("button", "press", {"entity_id": "button.sofa_play_now"})
    await hass.services.async_call(*press, blocking=True)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert len(plays) == 1
    hass.states.async_set(SPEAKER, "unavailable")
    with pytest.raises(HomeAssistantError):
        await hass.services.async_call(*press, blocking=True)


async def test_unloading_part_way_puts_the_volume_back(hass):
    entry, _, volumes = await setup(hass, gap=30)
    await hass.services.async_call(
        "button", "press", {"entity_id": "button.sofa_play_now"}, blocking=True
    )
    await hass.async_block_till_done()
    assert await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()
    assert [v.data["volume_level"] for v in volumes] == [0.4, 0.2]


@pytest.mark.parametrize(
    ("now", "after", "before", "expected"),
    [
        (12, 0, 0, True), (12, 9, 17, True), (8, 9, 17, False),
        (17, 9, 17, False), (23, 22, 6, True), (5, 22, 6, True), (12, 22, 6, False),
    ],
)  # fmt: skip
def test_hours(now, after, before, expected):
    assert in_hours(time(now), time(after), time(before)) is expected


async def test_forms(hass):
    await Store(hass, 1, "cormorant.purchases").async_save(
        {"a": {"signed": "2026-01-01T00:00:00+00:00", "until": None}}
    )
    result = await hass.config_entries.flow.async_init(
        "cormorant", context={"source": "user"}
    )
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    entry = result["result"]
    flows = hass.config_entries.subentries
    result = await flows.async_init(
        (entry.entry_id, "rule"), context={"source": "user"}
    )
    form = {"name": "Sofa", **RULE, "gap": 10}
    result = await flows.async_configure(result["flow_id"], {**form, "speakers": []})
    assert result["errors"] == {"speakers": "choose_one"}
    result = await flows.async_configure(result["flow_id"], form)
    assert result["type"] == "create_entry"
    await hass.async_block_till_done()
    assert hass.states.get("switch.sofa_on").state == "on"

    result = await flows.async_init(
        (entry.entry_id, "rule"),
        context={
            "source": "reconfigure",
            "subentry_id": next(iter(entry.subentries)),
        },
    )
    result = await flows.async_configure(result["flow_id"], {**form, "volume": 70})
    assert result["reason"] == "reconfigure_successful"
    await hass.async_block_till_done()
    assert next(iter(entry.subentries.values())).data["volume"] == 70


def test_blueprints_respect_changes(tmp_path, monkeypatch):
    name = "sound_when_seen.yaml"
    installed = copy_blueprints(tmp_path, {})
    assert (tmp_path / name).read_bytes() == (SOURCE / name).read_bytes()

    (tmp_path / name).write_text("mine")
    assert copy_blueprints(tmp_path, installed) == installed
    assert (tmp_path / name).read_text() == "mine"

    (tmp_path / name).unlink()
    copy_blueprints(tmp_path, installed)
    assert not (tmp_path / name).exists()


async def test_blueprint_works(hass):
    """The blueprint, installed by the integration, run by Home Assistant."""
    _, plays, volumes = await setup(hass, sensors=[PERSON])
    assert Path(hass.config.path("blueprints/automation/cormorant")).is_dir()
    assert await async_setup_component(
        hass,
        AUTOMATION,
        {
            AUTOMATION: {
                "use_blueprint": {
                    "path": "cormorant/sound_when_seen.yaml",
                    "input": {
                        "presence": [DOG], "recording": SOUND, "speakers": [SPEAKER],
                        "quiet": [PERSON], "plays": 1, "gap": 0, "rest": 0,
                    },
                }
            }
        },
    )  # fmt: skip
    await hass.async_block_till_done()
    hass.states.async_set(DOG, "on")
    await wait(hass, 4)
    assert len(plays) == 1
    assert plays[0].data["media_content_id"] == SOUND["media_content_id"]
    assert [v.data["volume_level"] for v in volumes] == [0.4, 0.2]

    hass.states.async_set(PERSON, "on")
    hass.states.async_set(DOG, "off")
    hass.states.async_set(DOG, "on")
    await wait(hass, 4)
    assert len(plays) == 1
