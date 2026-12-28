"""Pro: what counts as a purchase, and what it unlocks."""

import base64
import json
import shutil
import subprocess
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from urllib.parse import urlencode

import pytest
from cryptography import x509
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.utils import decode_dss_signature
from cryptography.hazmat.primitives.hashes import SHA256
from cryptography.hazmat.primitives.serialization import Encoding
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import issue_registry as ir

from custom_components.cormorant import purchase
from custom_components.cormorant.handoff import SCRIPT

from .test_rule import DOG, RULE, setup, wait

NOW = datetime.now(UTC)
PRO = "uk.co.fetchlabs.cormorant.pro."


def ms(when):
    return int(when.timestamp() * 1000)


def certificate(name, key, issuer=None, signer=None, marker=None, ca=True):
    subject = x509.Name([x509.NameAttribute(x509.NameOID.COMMON_NAME, name)])
    builder = (
        x509.CertificateBuilder()
        .subject_name(subject)
        .issuer_name(issuer.subject if issuer else subject)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(NOW - timedelta(days=100))
        .not_valid_after(NOW + timedelta(days=100))
        .add_extension(x509.BasicConstraints(ca=ca, path_length=None), critical=True)
    )
    if marker:
        builder = builder.add_extension(
            x509.UnrecognizedExtension(marker, b"\x05\x00"), critical=False
        )
    return builder.sign(signer or key, SHA256())


class Apple:
    """Signs the way Apple does."""

    def __init__(self, leaf_marker=purchase.APP_STORE_SIGNING, ca=True):
        keys = [ec.generate_private_key(ec.SECP256R1()) for _ in range(3)]
        root = certificate("Root", keys[0])
        middle = certificate(
            "Middle", keys[1], root, keys[0], purchase.APPLE_INTERMEDIATE, ca
        )
        leaf = certificate("Leaf", keys[2], middle, keys[1], leaf_marker, False)
        self.key = keys[2]
        self.chain = [c.public_bytes(Encoding.DER) for c in (leaf, middle, root)]
        self.root = sha256(self.chain[2]).hexdigest()

    def sign(self, **changes):
        payload = {
            "bundleId": "uk.co.fetchlabs.cormorant",
            "productId": PRO + "lifetime",
            "environment": "Production",
            "originalTransactionId": "1",
            "signedDate": ms(NOW),
            **changes,
        }
        header = {
            "alg": "ES256",
            "x5c": [base64.b64encode(der).decode() for der in self.chain],
        }
        text = ".".join(encode(json.dumps(part).encode()) for part in (header, payload))
        r, s = decode_dss_signature(self.key.sign(text.encode(), ec.ECDSA(SHA256())))
        return f"{text}.{encode(r.to_bytes(32, 'big') + s.to_bytes(32, 'big'))}"


def encode(raw):
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


@pytest.fixture
def apple(monkeypatch):
    signer = Apple()
    monkeypatch.setattr(purchase, "APPLE_ROOT_SHA256", signer.root)
    return signer


def subscription(ends, **changes):
    return {
        "productId": PRO + "yearly",
        "type": "Auto-Renewable Subscription",
        "expiresDate": ms(ends),
        **changes,
    }


def test_purchases_that_count(apple):
    assert purchase.read_purchase(apple.sign(), NOW).until is None
    ends = purchase.read_purchase(apple.sign(**subscription(NOW)), NOW).until
    assert abs(ends - NOW - purchase.RENEWAL_GRACE) < timedelta(seconds=1)
    refunded = purchase.read_purchase(apple.sign(revocationDate=ms(NOW)), NOW)
    assert refunded.until < NOW


@pytest.mark.parametrize(
    "changes",
    [
        {"bundleId": "com.example"},
        {"productId": "uk.co.fetchlabs.other"},
        {"environment": "Xcode"},
        {"isUpgraded": True},
        {"originalTransactionId": ""},
        {"type": "Auto-Renewable Subscription"},
        {"signedDate": ms(NOW + timedelta(days=2))},
        {"signedDate": ms(NOW - timedelta(days=200))},
        {"signedDate": "now"},
    ],
)
def test_purchases_that_dont(apple, changes):
    assert purchase.read_purchase(apple.sign(**changes), NOW) is None


def test_only_apple_counts(apple, monkeypatch):
    good = apple.sign()
    # Somebody else's root, and one signed with a different key.
    assert purchase.read_purchase(Apple().sign(), NOW) is None
    other = Apple()
    other.chain = apple.chain
    assert purchase.read_purchase(other.sign(), NOW) is None
    # What's inside changed after signing.
    head, _, signature = good.split(".")
    body = apple.sign(originalTransactionId="2").split(".")[1]
    assert purchase.read_purchase(f"{head}.{body}.{signature}", NOW) is None
    for junk in (None, 5, "", "a.b.c", "..", good[:-8], good + "."):
        assert purchase.read_purchase(junk, NOW) is None
    # Apple's, but not for the App Store, or issued by something that can't issue.
    for wrong in (Apple(leaf_marker=None), Apple(ca=False)):
        monkeypatch.setattr(purchase, "APPLE_ROOT_SHA256", wrong.root)
        assert purchase.read_purchase(wrong.sign(), NOW) is None


async def test_nothing_plays_without_pro(hass):
    _, plays, _ = await setup(hass, pro=False)
    hass.states.async_set(DOG, "on")
    await wait(hass, 4)
    for call in (
        ("button", "press", {"entity_id": "button.sofa_play_now"}),
        ("cormorant", "play", {k: RULE[k] for k in ("recording", "speakers")}),
    ):
        with pytest.raises(HomeAssistantError):
            await hass.services.async_call(*call, blocking=True)
    assert not plays


async def test_connecting_a_phone(hass, apple, hass_client_no_auth):
    await hass.config.async_update(internal_url="http://192.168.1.5:8123")
    entry, plays, _ = await setup(hass, pro=False)
    flows = hass.config_entries.subentries
    result = await flows.async_init(
        (entry.entry_id, "rule"), context={"source": "user"}
    )
    assert result["step_id"] == "connect"
    other = await flows.async_init((entry.entry_id, "rule"), context={"source": "user"})
    other = await flows.async_configure(
        other["flow_id"], {"next_step_id": "another_device"}
    )
    result = await flows.async_configure(
        result["flow_id"], {"next_step_id": "this_device"}
    )
    query = f"url=http%3A%2F%2F192.168.1.5%3A8123&id=w&key={entry.data['key']}"
    [code] = other["data_schema"].schema.values()
    assert code.config["data"] == f"cormorant://homeassistant?{query}"
    # Home Assistant's pages drop links that aren't to the web, and only open
    # this one in a browser if it asks for a new window.
    assert result["description_placeholders"]["open"] == (
        f'<a href="/api/cormorant/open#{query.replace("&", "&amp;")}" target="_blank"'
        ' title="Open Cormorant"><img src="/api/cormorant/open.svg"></a>'
    )
    result = await flows.async_configure(result["flow_id"], {})
    assert result["errors"] == {"base": "not_connected"}

    client = await hass_client_no_auth()
    page = await client.get("/api/cormorant/open")
    assert page.status == 200
    assert "cormorant://homeassistant?" in await page.text()
    button = await client.get("/api/cormorant/open.svg")
    assert button.content_type == "image/svg+xml"
    response = await client.post("/api/webhook/w", data="nonsense")
    assert response.status == 400
    assert (await client.post("/api/webhook/w", data="a" * 40000)).status == 413
    response = await client.post("/api/webhook/w", data=apple.sign())
    assert await response.json() == {"active": True}

    result = await flows.async_configure(result["flow_id"], {})
    assert result["step_id"] == "user"
    hass.states.async_set(DOG, "on")
    await wait(hass, 4)
    assert len(plays) == 2


async def test_lapsing_and_refunds(hass, apple, hass_client_no_auth):
    await setup(hass, pro=False)
    client = await hass_client_no_auth()

    async def send(**changes):
        response = await client.post("/api/webhook/w", data=apple.sign(**changes))
        return (await response.json())["active"]

    issue = ("cormorant", "pro_lapsed")
    over = subscription(NOW - timedelta(days=30), originalTransactionId="2")
    assert not await send(**over)
    assert ir.async_get(hass).async_get_issue(*issue)
    # Renewed, then the old one sent again.
    renewed = subscription(
        NOW + timedelta(days=30), originalTransactionId="2",
        signedDate=ms(NOW + timedelta(seconds=5)),
    )  # fmt: skip
    assert await send(**renewed)
    assert not ir.async_get(hass).async_get_issue(*issue)
    assert await send(**over)
    # Refunded.
    late = ms(NOW + timedelta(seconds=9))
    assert not await send(**{**renewed, "signedDate": late, "revocationDate": late})


@pytest.mark.skipif(not shutil.which("node"), reason="needs Node to run the page")
def test_the_page_passes_on_all_of_the_code():
    """What it opens is what the code to scan holds, with nothing left out."""
    query = urlencode({"url": "http://10.0.0.2:8123", "id": "a1", "key": "b2" * 32})
    browser = """
    const anchor = {};
    const location = { hash: process.argv[1] };
    const document = { querySelector: () => anchor };
    const addEventListener = () => {};
    """
    script = browser + SCRIPT + "process.stdout.write(location.href);"
    opened = subprocess.run(
        [shutil.which("node"), "-e", script, "#" + query],
        capture_output=True,
        check=True,
        text=True,
    ).stdout
    assert opened == f"cormorant://homeassistant?{query}"
