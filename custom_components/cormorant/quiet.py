"""The quiet times phones have asked for, in the app's own words for them.

The app says the same to its alert service, which holds back alerts by it.
Anything that isn't understood is refused as a whole.
"""

from __future__ import annotations

from datetime import datetime, timedelta, tzinfo
from typing import Any

import probatio
from homeassistant.util import dt as dt_util

# A phone that's gone for good doesn't keep the speakers quiet for ever.
HEARD_WITHIN = timedelta(days=30)
# A phone can't say it has left home, since by then it can't reach this. So
# what it says about where it is lapses.
PLACES_LAST = timedelta(hours=3)

_text = probatio.All(str, probatio.Length(min=1, max=128))
_minute = probatio.All(int, probatio.Range(min=0, max=1439))


# Reading one means opening a file, so it's done ahead of time.
_zones: dict[str, tzinfo] = {}


async def async_learn_zones(pauses: list[dict[str, Any]]) -> bool:
    """Look up the time zones in some pauses. Whether they all exist."""
    for name in {p["hours"]["timeZone"] for p in pauses if p.get("hours")}:
        if name not in _zones:
            if not (zone := await dt_util.async_get_time_zone(name)):
                return False
            _zones[name] = zone
    return True


PAUSES = probatio.All(
    [
        {
            probatio.Optional("serverId"): probatio.Any(None, _text),
            probatio.Optional("camera"): probatio.Any(None, _text),
            probatio.Optional("until"): probatio.All(
                probatio.Any(int, float), probatio.Range(min=0, max=1e11)
            ),
            probatio.Optional("hours"): {
                probatio.Required("from"): _minute,
                probatio.Required("to"): _minute,
                probatio.Required("days"): [
                    probatio.All(int, probatio.Range(min=1, max=7))
                ],
                probatio.Required("timeZone"): _text,
            },
        }
    ],
    probatio.Length(max=40),
)
PLACES = probatio.All(
    [
        {
            probatio.Required("serverId"): _text,
            probatio.Required("cameras"): probatio.All(
                [_text], probatio.Length(max=200)
            ),
            probatio.Required("labels"): probatio.Any(
                None, probatio.All([_text], probatio.Length(max=200))
            ),
        }
    ],
    probatio.Length(max=40),
)


def is_within(hours: dict[str, Any], now: datetime) -> bool:
    """Whether it's one of these hours. Days are when they start; Sunday is 1."""
    local = now.astimezone(_zones.get(hours["timeZone"]))
    today = local.isoweekday() % 7 + 1
    yesterday = (today - 2) % 7 + 1
    minute = local.hour * 60 + local.minute
    start, end, days = hours["from"], hours["to"], hours["days"]
    if start < end:
        return today in days and start <= minute < end
    return (today in days and minute >= start) or (yesterday in days and minute < end)


def is_quiet(
    phones: dict[str, dict[str, Any]], rule: dict[str, Any], now: datetime | None = None
) -> bool:
    """Whether any phone wants quiet from what this rule watches.

    A rule made in Home Assistant doesn't say which camera it's for, so only a
    pause of every camera counts for it.
    """
    now = now or dt_util.utcnow()
    server = (rule.get("server") or "").lower()
    camera, label = rule.get("camera"), rule.get("label")

    def is_server(wanted: str | None) -> bool:
        return wanted is None or wanted.lower() == server

    for phone in phones.values():
        heard = phone.get("heard", 0)
        if now.timestamp() - heard > HEARD_WITHIN.total_seconds():
            continue
        for pause in phone.get("pauses", []):
            paused = pause.get("camera")
            if not is_server(pause.get("serverId")) or paused not in (None, camera):
                continue
            hours = pause.get("hours")
            if (
                is_within(hours, now)
                if hours
                else pause.get("until", 0) > now.timestamp()
            ):
                return True
        if now.timestamp() - heard > PLACES_LAST.total_seconds():
            continue
        for place in phone.get("places", []):
            labels = place["labels"]
            if (
                camera
                and server == place["serverId"].lower()
                and camera in place["cameras"]
                and (labels is None or label in labels)
            ):
                return True
    return False
