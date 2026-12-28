"""Whether a phone has Cormorant Pro, which is what pays for this.

The App Store signs every purchase, and the app passes that on. It's checked
here with nothing but Apple's root certificate: nobody else is asked or told.
https://developer.apple.com/documentation/storekit/transaction
"""

from __future__ import annotations

import base64
import json
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from typing import Any

from cryptography import x509
from cryptography.exceptions import InvalidSignature, UnsupportedAlgorithm
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.utils import encode_dss_signature
from cryptography.hazmat.primitives.hashes import SHA256

# Apple Root CA - G3, from https://www.apple.com/certificateauthority/
APPLE_ROOT_SHA256 = "63343abfb89a6a03ebb57e9b3f5fa7be7c4f5c756f3017b3a8c488c3653e9179"
# What marks the certificate that signs for the App Store, and the one above it.
APP_STORE_SIGNING = x509.ObjectIdentifier("1.2.840.113635.100.6.11.1")
APPLE_INTERMEDIATE = x509.ObjectIdentifier("1.2.840.113635.100.6.2.1")

BUNDLE_ID = "uk.co.fetchlabs.cormorant"
PRODUCT_IDS = {f"{BUNDLE_ID}.pro.{plan}" for plan in ("monthly", "yearly", "lifetime")}

# A renewal only gets here once the app's opened, and Apple itself gives a
# failed payment up to 16 days.
RENEWAL_GRACE = timedelta(days=16)


@dataclass(frozen=True)
class Purchase:
    """A purchase that gives Pro."""

    # Stands for the purchase, without being Apple's number for it.
    id: str
    # None for one that's for life.
    until: datetime | None
    # When Apple signed it. The latest is what counts.
    signed: datetime


def read_purchase(signed: Any, now: datetime) -> Purchase | None:
    """Read what the app sent. None if it isn't Pro, or isn't from Apple."""
    try:
        payload = _verified(signed, now)
        return _purchase(payload) if payload else None
    except (
        ValueError, TypeError, KeyError, OverflowError, OSError,
        InvalidSignature, UnsupportedAlgorithm, x509.ExtensionNotFound,
    ):  # fmt: skip
        return None


def _purchase(payload: dict[str, Any]) -> Purchase | None:
    if payload["bundleId"] != BUNDLE_ID or payload["productId"] not in PRODUCT_IDS:
        return None
    # TestFlight and App Review buy in the sandbox, from the released app.
    if payload["environment"] not in ("Production", "Sandbox"):
        return None
    # Swapped for a dearer plan, which has a transaction of its own.
    if payload.get("isUpgraded") is True:
        return None
    original = payload["originalTransactionId"]
    if not isinstance(original, str) or not original:
        return None
    signed = _time(payload["signedDate"])
    until = None
    if "revocationDate" in payload:
        until = datetime.fromtimestamp(0, UTC)
    elif "expiresDate" in payload:
        until = _time(payload["expiresDate"]) + RENEWAL_GRACE
    elif payload.get("type") == "Auto-Renewable Subscription":
        return None
    name = f"{payload['environment']}:{original}"
    return Purchase(sha256(name.encode()).hexdigest(), until, signed)


def _verified(signed: Any, now: datetime) -> dict[str, Any] | None:
    """Read something Apple signed (a JWS). None if Apple didn't."""
    if not isinstance(signed, str):
        return None
    head, body, signature = signed.split(".")
    header, payload = json.loads(_decode(head)), json.loads(_decode(body))
    if not isinstance(header, dict) or not isinstance(payload, dict):
        return None
    chain = header["x5c"]
    if header["alg"] != "ES256" or not isinstance(chain, list) or len(chain) != 3:
        return None
    at = _time(payload["signedDate"])
    if at > now + timedelta(days=1):
        return None
    ders = [base64.b64decode(part, validate=True) for part in chain]
    if sha256(ders[2]).hexdigest() != APPLE_ROOT_SHA256:
        return None
    leaf, intermediate, root = (x509.load_der_x509_certificate(der) for der in ders)
    # Both raise if the one above didn't sign it.
    leaf.verify_directly_issued_by(intermediate)
    intermediate.verify_directly_issued_by(root)
    if not intermediate.extensions.get_extension_for_class(
        x509.BasicConstraints
    ).value.ca:
        return None
    leaf.extensions.get_extension_for_oid(APP_STORE_SIGNING)
    intermediate.extensions.get_extension_for_oid(APPLE_INTERMEDIATE)
    if not all(
        cert.not_valid_before_utc <= at <= cert.not_valid_after_utc
        for cert in (leaf, intermediate, root)
    ):
        return None
    key, raw = leaf.public_key(), _decode(signature)
    if not isinstance(key, ec.EllipticCurvePublicKey) or len(raw) != 64:
        return None
    if not isinstance(key.curve, ec.SECP256R1):
        return None
    key.verify(
        encode_dss_signature(
            int.from_bytes(raw[:32], "big"), int.from_bytes(raw[32:], "big")
        ),
        f"{head}.{body}".encode(),
        ec.ECDSA(SHA256()),
    )
    return payload


def _decode(part: str) -> bytes:
    return base64.b64decode(
        part + "=" * (-len(part) % 4), altchars=b"-_", validate=True
    )


def _time(milliseconds: Any) -> datetime:
    if isinstance(milliseconds, bool) or not isinstance(milliseconds, (int, float)):
        raise TypeError("not a time")
    return datetime.fromtimestamp(milliseconds / 1000, UTC)
