"""What the app asks for, over the webhook as it does."""

import asyncio
import base64
import hmac
import io
import json
import secrets
import time
import wave
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from http import HTTPStatus

import pytest
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.hashes import SHA256
from cryptography.hazmat.primitives.kdf.hkdf import HKDF
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
from homeassistant.components.media_player import MediaPlayerEntityFeature
from homeassistant.components.media_source import async_resolve_media
from homeassistant.config_entries import HANDLERS, ConfigFlow
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.network import NoURLAvailableError
from homeassistant.setup import async_setup_component
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    MockModule,
    mock_integration,
    mock_platform,
)

from custom_components.cormorant import quiet

from .test_rule import DOG, SPEAKER, setup, wait

SERVER = "0C2BA9A1-7A0E-4E33-9D5B-3E0E3E6D9B11"
SERVICE = "https://cormorant-push.fetchlabs.co.uk/v1/push/abcdefghijklmnop"


def recording(seconds=1.0):
    out = io.BytesIO()
    with wave.open(out, "wb") as wav:
        wav.setparams((1, 2, 8000, 0, "NONE", None))
        wav.writeframes(bytes(int(8000 * seconds) * 2))
    return base64.b64encode(out.getvalue()).decode()


def encode(raw):
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


class App:
    """A phone that has scanned the code."""

    def __init__(self, client, entry):
        self.client = client
        self.entry = entry

    async def send(self, body, key=None, at=None, nonce=None):
        at, nonce = str(at or int(time.time())), nonce or secrets.token_hex(12)
        key = (key or self.entry.data["key"]).encode()
        signed = hmac.new(key, f"{at}.{nonce}.".encode() + body, sha256).hexdigest()
        answer = await self.client.post(
            "/api/webhook/w",
            data=body,
            headers={
                "X-Cormorant-Time": at,
                "X-Cormorant-Nonce": nonce,
                "X-Cormorant-Signature": signed,
            },
        )
        return answer.status, await answer.json()

    async def do(self, command, /, **values):
        status, answer = await self.send(json.dumps({"do": command, **values}).encode())
        assert (status == HTTPStatus.OK) == ("error" not in answer)
        return answer


async def start(hass, hass_client_no_auth, **changes):
    assert await async_setup_component(hass, "media_source", {})
    entry, plays, volumes = await setup(hass, **changes)
    hass.states.async_set(
        SPEAKER,
        "idle",
        {
            "volume_level": 0.2,
            "friendly_name": "Kitchen",
            "supported_features": MediaPlayerEntityFeature.PLAY_MEDIA,
        },
    )
    return App(await hass_client_no_auth(), entry), plays, volumes


async def add_frigate(hass, monkeypatch, *places):
    """Frigate's integration, which adds sensors only as it starts."""
    entry = MockConfigEntry(domain="frigate", data={"url": "http://10.0.0.5:5000"})
    starts = []

    async def begin(hass, entry):
        starts.append(entry)
        # A new spot is there from the second time on.
        for place in places if len(starts) > 1 else []:
            sensor = er.async_get(hass).async_get_or_create(
                "binary_sensor",
                "frigate",
                f"{entry.entry_id}:occupancy_sensor:{place}_dog",
                suggested_object_id=f"{place}_dog_occupancy",
                config_entry=entry,
            )
            hass.states.async_set(sensor.entity_id, "off")
        return True

    async def end(hass, entry):
        return True

    mock_integration(
        hass, MockModule("frigate", async_setup_entry=begin, async_unload_entry=end)
    )
    mock_platform(hass, "frigate.config_flow", None)
    entry.add_to_hass(hass)
    monkeypatch.setitem(HANDLERS, "frigate", type("Flow", (ConfigFlow,), {}))
    assert await hass.config_entries.async_setup(entry.entry_id)
    return starts


def rule(message, **changes):
    return {
        "name": "Ernie on the sofa", "server": SERVER, "host": "10.0.0.5",
        "camera": "living_room", "zone": "the_sofa", "label": "dog",
        "message": message, "speakers": [SPEAKER], "volume": 60, "dwell": 3,
        "plays": 1, "gap": 2, "after": "00:00", "before": "00:00", "rest": 0,
        **changes,
    }  # fmt: skip


async def test_only_a_phone_with_the_code_is_listened_to(hass, hass_client_no_auth):
    app, *_ = await start(hass, hass_client_no_auth)
    status = json.dumps({"do": "status"}).encode()
    assert (await app.send(status))[0] == HTTPStatus.OK

    assert (await app.send(status, key="wrong"))[1] == {"error": "not_connected"}
    old = int(time.time()) - 600
    assert (await app.send(status, at=old))[1] == {"error": "clock"}
    await app.send(status, nonce="once")
    assert (await app.send(status, nonce="once"))[1] == {"error": "repeated"}

    # Without a signature it's a purchase, and not one that counts.
    answer = await app.client.post("/api/webhook/w", data=status)
    assert "rules" not in await answer.json()


@pytest.mark.parametrize(
    "body",
    [
        b"{", b"[]", b'"status"', b"{}", b'{"do": 1}', b'{"do": "async_do"}',
        b'{"do": "status", "more": 1}', b'{"do": "phone", "phone": "../x"}',
        b'{"do": "delete_message", "message": "../secrets"}',
    ],
)  # fmt: skip
async def test_nonsense_is_refused(hass, hass_client_no_auth, body):
    app, *_ = await start(hass, hass_client_no_auth)
    assert (await app.send(body))[1] == {"error": "not_understood"}


async def test_a_spot_and_a_recording_become_a_rule(
    hass, hass_client_no_auth, monkeypatch
):
    app, plays, _ = await start(hass, hass_client_no_auth)
    starts = await add_frigate(hass, monkeypatch, "the_sofa")
    message = (await app.do("save_message", name="Off!", audio=recording()))[
        "messages"
    ][0]
    assert (message["name"], message["seconds"]) == ("Off!", 1.0)

    answer = await app.do("save_rule", **rule(message["id"]))
    assert len(starts) == 2
    made = answer["rules"][1]
    assert (made["zone"], made["message"]) == ("the_sofa", message["id"])
    assert made["speakers"] == [SPEAKER]

    hass.states.async_set("binary_sensor.the_sofa_dog_occupancy", "on")
    await wait(hass, 4)
    assert plays[0].data["media_content_id"].endswith(message["id"])

    # Changing it keeps the sensor, so Frigate's left alone.
    changed = rule(message["id"], rule=made["id"], volume=30)
    answer = await app.do("save_rule", **changed)
    assert [r["volume"] for r in answer["rules"]] == [40, 30]
    assert len(starts) == 2

    assert await app.do("delete_message", message=message["id"]) == {"error": "in_use"}
    answer = await app.do("turn", rule=made["id"], on=False)
    assert [r["on"] for r in answer["rules"]] == [True, False]
    answer = await app.do("delete_rule", rule=made["id"])
    assert len(answer["rules"]) == 1
    answer = await app.do("delete_message", message=message["id"])
    assert answer["messages"] == []


async def test_a_spot_frigate_does_not_have(hass, hass_client_no_auth, monkeypatch):
    async def no_wait(_):
        pass

    app, *_ = await start(hass, hass_client_no_auth)
    made = await app.do("save_message", name="Off!", audio=recording())
    message = made["messages"][0]["id"]
    assert await app.do("save_rule", **rule(message)) == {"error": "no_frigate"}
    await add_frigate(hass, monkeypatch)
    monkeypatch.setattr("custom_components.cormorant.commands.asyncio.sleep", no_wait)
    assert await app.do("save_rule", **rule(message)) == {"error": "no_sensor"}


async def test_a_spot_frigate_used_to_have(hass, hass_client_no_auth, monkeypatch):
    async def no_wait(_):
        pass

    app, *_ = await start(hass, hass_client_no_auth)
    made = await app.do("save_message", name="Off!", audio=recording())
    values = rule(made["messages"][0]["id"])
    await add_frigate(hass, monkeypatch)
    [frigate] = hass.config_entries.async_entries("frigate")
    # Home Assistant keeps it, as unavailable, once Frigate has stopped adding it.
    er.async_get(hass).async_get_or_create(
        "binary_sensor",
        "frigate",
        f"{frigate.entry_id}:occupancy_sensor:{values['zone']}_dog",
        suggested_object_id="old",
        config_entry=frigate,
    )
    hass.states.async_set("binary_sensor.old", "unavailable", {"restored": True})
    monkeypatch.setattr("custom_components.cormorant.commands.asyncio.sleep", no_wait)
    assert await app.do("save_rule", **values) == {"error": "no_sensor"}


async def test_recordings(hass, hass_client_no_auth, hass_client):
    app, plays, volumes = await start(hass, hass_client_no_auth)
    for audio in ("!!", base64.b64encode(b"<script>").decode(), recording(20)):
        answer = await app.do("save_message", name="x", audio=audio)
        assert answer == {"error": "not_a_recording"}

    answer = await app.do("save_message", name="Hello", audio=recording())
    message = answer["messages"][0]["id"]
    found = await async_resolve_media(
        hass, f"media-source://cormorant/{message}", SPEAKER
    )
    assert found.path.read_bytes() == base64.b64decode(recording())
    # A speaker needs the address Home Assistant signs for it.
    assert (await app.client.get(found.url)).status == HTTPStatus.UNAUTHORIZED
    heard = await (await hass_client()).get(found.url)
    assert await heard.read() == base64.b64decode(recording())
    assert heard.headers["Content-Type"] == "audio/wav"

    await app.do("play", message=message, speakers=[SPEAKER], volume=70)
    for _ in range(50):
        await asyncio.sleep(0)
    assert plays[0].data["media_content_id"].endswith(message)
    assert volumes[0].data["volume_level"] == 0.7
    missing = ["media_player.none"]
    answer = await app.do("play", message=message, speakers=missing, volume=70)
    assert answer == {"error": "no_speakers"}
    # Stopping part way puts the volume back.
    await hass.config_entries.async_unload(app.entry.entry_id)
    await hass.async_block_till_done()
    assert volumes[-1].data["volume_level"] == 0.2


async def test_without_pro_it_only_tidies_up(hass, hass_client_no_auth):
    app, *_ = await start(hass, hass_client_no_auth, pro=False)
    answer = await app.do("status")
    assert not answer["active"]
    made = answer["rules"][0]["id"]
    assert await app.do("try", rule=made) == {"error": "needs_pro"}
    assert (await app.do("delete_rule", rule=made))["rules"] == []


async def test_stopping_for_the_night(hass, hass_client_no_auth):
    app, plays, _ = await start(hass, hass_client_no_auth)
    made = (await app.do("status"))["rules"][0]["id"]
    until = (await app.do("stop", rule=made))["rules"][0]["stopped"]
    morning = datetime.fromtimestamp(until, dt_util.get_default_time_zone())
    assert morning.hour == 7
    assert 0 < until - time.time() <= 24 * 3600

    hass.states.async_set(DOG, "on")
    await wait(hass, 4)
    assert not plays
    assert (await app.do("resume", rule=made))["rules"][0]["stopped"] is None
    hass.states.async_set(DOG, "off")
    hass.states.async_set(DOG, "on")
    await wait(hass, 4)
    assert plays


def opened(sealed, key, auth):
    """Open an alert as the relay does, following RFC 8291."""
    salt, sender, locked = sealed[:16], sealed[21:86], sealed[86:]
    mine = key.public_key().public_bytes(Encoding.X962, PublicFormat.UncompressedPoint)
    shared = key.exchange(
        ec.ECDH(), ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), sender)
    )
    secret = HKDF(SHA256(), 32, auth, b"WebPush: info\0" + mine + sender).derive(shared)
    aes = HKDF(SHA256(), 16, salt, b"Content-Encoding: aes128gcm\0").derive(secret)
    nonce = HKDF(SHA256(), 12, salt, b"Content-Encoding: nonce\0").derive(secret)
    plain = AESGCM(aes).decrypt(nonce, locked, None)
    assert plain[-1] == 2
    return json.loads(plain[:-1])


async def test_says_whether_it_worked(hass, hass_client_no_auth, aioclient_mock):
    app, plays, _ = await start(
        hass, hass_client_no_auth, plays=1, server=SERVER, camera="kitchen",
        when={"rest": 0},
    )  # fmt: skip
    key, auth = ec.generate_private_key(ec.SECP256R1()), secrets.token_bytes(16)
    public = key.public_key().public_bytes(
        Encoding.X962, PublicFormat.UncompressedPoint
    )
    wants = {
        "phone": "a", "pauses": [], "places": [],
        "alerts": {
            "endpoint": SERVICE, "expirationTime": None,
            "keys": {"p256dh": encode(public), "auth": encode(auth)},
        },
    }  # fmt: skip
    for elsewhere in ("https://example.com/v1/push/abcdefghijklmnop", SERVICE + "/../"):
        bad = {**wants, "alerts": {**wants["alerts"], "endpoint": elsewhere}}
        assert await app.do("phone", **bad) == {"error": "not_understood"}
    await app.do("phone", **wants)
    aioclient_mock.post(SERVICE, status=HTTPStatus.CREATED)

    hass.states.async_set(DOG, "on")
    await wait(hass, 4)
    assert plays
    assert not aioclient_mock.mock_calls
    hass.states.async_set(DOG, "off")
    await hass.async_block_till_done(wait_background_tasks=True)
    alert = opened(aioclient_mock.mock_calls[0][2], key, auth)
    assert (alert["title"], alert["type"]) == ("Sofa", "sound")
    assert alert["message"] == "Moved after 1 second."
    event = (await app.do("status"))["events"][0]
    assert alert["id"] == event["id"]
    assert alert["image"].split("/")[1:3] == [event["rule"], SERVER]
    assert event["decided"]
    assert event["moved"] is not None

    # The next one stays put, and the phone has since gone.
    aioclient_mock.clear_requests()
    aioclient_mock.post(SERVICE, status=HTTPStatus.GONE)
    hass.states.async_set(DOG, "on")
    await wait(hass, 4)
    await wait(hass, 70)
    alert = opened(aioclient_mock.mock_calls[0][2], key, auth)
    assert alert["message"].startswith("Still there")
    events = (await app.do("status"))["events"]
    assert [e["moved"] is None for e in events] == [False, True]
    assert app.entry.runtime_data.memory.phones["a"]["alerts"] is None


async def test_a_sensor_going_offline_says_nothing(hass, hass_client_no_auth):
    app, *_ = await start(hass, hass_client_no_auth, plays=1)
    hass.states.async_set(DOG, "on")
    await wait(hass, 4)
    hass.states.async_set(DOG, "unavailable")
    await wait(hass, 70)
    assert [e["decided"] for e in (await app.do("status"))["events"]] == [False]


async def test_a_phones_quiet_times(hass, hass_client_no_auth):
    app, plays, _ = await start(
        hass, hass_client_no_auth, server=SERVER, camera="kitchen", label="dog"
    )
    phone = {"phone": "a", "places": [], "alerts": None}
    soon = time.time() + 3600
    await app.do("phone", pauses=[{"camera": "kitchen", "until": soon}], **phone)
    hass.states.async_set(DOG, "on")
    await wait(hass, 4)
    assert not plays
    hours = {"from": 0, "to": 1, "days": [1], "timeZone": "Nowhere/Here"}
    answer = await app.do("phone", pauses=[{"hours": hours}], **phone)
    assert answer == {"error": "not_understood"}

    await app.do("forget_phone", phone="a")
    hass.states.async_set(DOG, "off")
    hass.states.async_set(DOG, "on")
    await wait(hass, 4)
    assert plays


NOW = datetime(2026, 12, 28, 21, 30, tzinfo=UTC)  # A Monday.
WATCHED = {"server": SERVER, "camera": "kitchen", "label": "dog"}


@pytest.mark.parametrize(
    ("wants", "expected"),
    [
        ({"pauses": [{"until": NOW.timestamp() + 1}]}, True),
        ({"pauses": [{"until": NOW.timestamp() - 1}]}, False),
        ({"pauses": [{"camera": "office", "until": 9e10}]}, False),
        ({"pauses": [{"serverId": SERVER.lower(), "until": 9e10}]}, True),
        ({"pauses": [{"serverId": "another", "until": 9e10}]}, False),
        ({"pauses": [{"hours": (1290, 420, [2])}]}, True),
        ({"pauses": [{"hours": (1290, 420, [1])}]}, False),
        ({"pauses": [{"hours": (1200, 1290, [2])}]}, False),
        ({"pauses": [{"hours": (1200, 1291, [2])}]}, True),
        ({"places": [(SERVER, ["kitchen"], None)]}, True),
        ({"places": [(SERVER, ["kitchen"], ["person"])]}, False),
        ({"places": [(SERVER, ["kitchen"], None)], "hours_ago": 4}, False),
        ({"pauses": [{"until": 9e10}], "hours_ago": 24 * 40}, False),
    ],
)
async def test_quiet(wants, expected):
    pauses = [
        {**p, "hours": dict(zip(("from", "to", "days"), p["hours"], strict=True))
         | {"timeZone": "Europe/London"}} if "hours" in p else p
        for p in wants.get("pauses", [])
    ]  # fmt: skip
    places = [
        {"serverId": s, "cameras": c, "labels": kinds}
        for s, c, kinds in wants.get("places", [])
    ]
    heard = NOW - timedelta(hours=wants.get("hours_ago", 0))
    assert await quiet.async_learn_zones(pauses)
    phone = {"pauses": pauses, "places": places, "heard": heard.timestamp()}
    assert quiet.is_quiet({"a": phone}, WATCHED, NOW) is expected


async def test_the_code_carries_the_key(hass):
    entry, *_ = await setup(hass)
    hass.config.internal_url = "http://10.0.0.2:8123"
    try:
        link = entry.runtime_data.pro.link
    except NoURLAvailableError:
        pytest.fail("no address")
    assert link.endswith(f"&key={entry.data['key']}")
    assert len(entry.data["key"]) == 64


async def test_showing_the_code_again(hass):
    entry, *_ = await setup(hass)
    await hass.config.async_update(internal_url="http://10.0.0.2:8123")
    flows = hass.config_entries.options
    result = await flows.async_init(entry.entry_id)
    result = await flows.async_configure(
        result["flow_id"], {"next_step_id": "another_device"}
    )
    [code] = result["data_schema"].schema.values()
    assert code.config["data"] == entry.runtime_data.pro.link
    result = await flows.async_configure(result["flow_id"], {})
    assert result["type"] == "create_entry"
