"""Telling phones how it went.

An alert goes the way Frigate's own do: locked with a key the app was given by
its alert service, and sent there to be passed on through Apple.
"""

from __future__ import annotations

import json
import logging
import os
import re
from base64 import urlsafe_b64decode
from typing import Any

import probatio
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.hashes import SHA256
from cryptography.hazmat.primitives.kdf.hkdf import HKDF
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .memory import Memory

_LOGGER = logging.getLogger(__name__)
# Nothing is ever sent anywhere else.
SERVICE = re.compile(
    r"https://cormorant-push\.fetchlabs\.co\.uk/v1/push/[A-Za-z0-9_-]{10,80}"
)
GONE = (404, 410)


def _decode(text: str) -> bytes:
    return urlsafe_b64decode(text + "=" * (-len(text) % 4))


def _subscription(value: Any) -> dict[str, str]:
    try:
        endpoint, keys = value["endpoint"], value["keys"]
        if not SERVICE.fullmatch(endpoint) or len(_decode(keys["auth"])) != 16:
            raise ValueError
        ec.EllipticCurvePublicKey.from_encoded_point(
            ec.SECP256R1(), _decode(keys["p256dh"])
        )
    except (KeyError, TypeError, ValueError) as err:
        raise probatio.Invalid("not an alert service") from err
    return {"endpoint": endpoint, "p256dh": keys["p256dh"], "auth": keys["auth"]}


SUBSCRIPTION = _subscription


def seal(message: bytes, p256dh: str, auth: str) -> bytes:
    """Lock a message as Web Push does (RFC 8291, one aes128gcm record)."""
    theirs = _decode(p256dh)
    mine = ec.generate_private_key(ec.SECP256R1())
    sender = mine.public_key().public_bytes(
        Encoding.X962, PublicFormat.UncompressedPoint
    )
    shared = mine.exchange(
        ec.ECDH(),
        ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), theirs),
    )

    def derive(secret: bytes, salt: bytes, info: bytes, length: int) -> bytes:
        return HKDF(SHA256(), length, salt, info).derive(secret)

    secret = derive(shared, _decode(auth), b"WebPush: info\0" + theirs + sender, 32)
    salt = os.urandom(16)
    key = derive(secret, salt, b"Content-Encoding: aes128gcm\0", 16)
    nonce = derive(secret, salt, b"Content-Encoding: nonce\0", 12)
    header = salt + (4096).to_bytes(4) + bytes([len(sender)]) + sender
    return header + AESGCM(key).encrypt(nonce, message + b"\x02", None)


async def async_tell(
    hass: HomeAssistant, memory: Memory, event: dict[str, Any]
) -> None:
    """Tell every phone that wants to know."""
    moved = event.get("moved")
    if moved is None:
        message = "Still there after the sound played."
    else:
        seconds = max(1, round(moved))
        message = f"Moved after {seconds} second{'' if seconds == 1 else 's'}."
    server, camera = event.get("server") or "", event.get("camera") or ""
    alert = json.dumps(
        {
            "title": event["name"][:80],
            "message": message,
            "type": "sound",
            "id": event["id"],
            "direct_url": f"/#{camera}",
            # The app reads this. It isn't a picture's address.
            "image": f"sound/{event['rule']}/{server}/{event['at']}",
        }
    ).encode()
    for phone, wants in list(memory.phones.items()):
        if not (to := wants.get("alerts")):
            continue
        try:
            async with async_get_clientsession(hass).post(
                to["endpoint"],
                data=seal(alert, to["p256dh"], to["auth"]),
                headers={"Content-Encoding": "aes128gcm", "TTL": "3600"},
                allow_redirects=False,
                timeout=15,
            ) as answer:
                status = answer.status
        except (OSError, TimeoutError, ValueError) as err:
            _LOGGER.warning("Couldn't send an alert: %s", type(err).__name__)
            continue
        if status in GONE and phone in memory.phones:
            memory.phones[phone]["alerts"] = None
            memory.save()
