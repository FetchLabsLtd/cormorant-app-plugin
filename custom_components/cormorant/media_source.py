"""Recordings made in the app, among Home Assistant's own media."""

from __future__ import annotations

import io
import re
import wave
from http import HTTPStatus
from pathlib import Path

from aiohttp import web
from homeassistant.components.media_player import MediaClass, MediaType
from homeassistant.components.media_source import (
    BrowseMediaSource,
    MediaSource,
    MediaSourceItem,
    PlayMedia,
    Unresolvable,
)
from homeassistant.core import HomeAssistant
from homeassistant.helpers.http import HomeAssistantView

from .const import DOMAIN
from .memory import Memory

MIME = "audio/wav"
MOST_SECONDS = 16
MOST_BYTES = 3 * 1024 * 1024
MOST_MESSAGES = 20
ID = re.compile(r"[0-9a-f]{16}")


def recording(message_id: str) -> dict[str, str]:
    """What a rule calls a recording."""
    return {
        "media_content_id": f"media-source://{DOMAIN}/{message_id}",
        "media_content_type": MIME,
    }


def file(hass: HomeAssistant, message_id: str) -> Path:
    """Where a recording is kept. Only ever called with an id made here."""
    if not ID.fullmatch(message_id):
        raise ValueError("not a recording")
    return Path(hass.config.path(DOMAIN, f"{message_id}.wav"))


def delete_all(hass: HomeAssistant) -> None:
    """Delete every recording made in the app, and nothing else."""
    folder = Path(hass.config.path(DOMAIN))
    if not folder.is_dir():
        return
    for path in folder.glob("*.wav"):
        if ID.fullmatch(path.stem):
            path.unlink()
    if not any(folder.iterdir()):
        folder.rmdir()


def seconds(sound: bytes) -> float:
    """How long a recording is. Raises if it isn't one."""
    try:
        with wave.open(io.BytesIO(sound)) as wav:
            length = wav.getnframes() / wav.getframerate()
    except (EOFError, ValueError, ZeroDivisionError, wave.Error) as err:
        raise ValueError("not a recording") from err
    if not 0.2 <= length <= MOST_SECONDS or len(sound) > MOST_BYTES:
        raise ValueError("too long or too short")
    return length


async def async_get_media_source(hass: HomeAssistant) -> MediaSource:
    """Add Cormorant to the media browser."""
    return Messages(hass)


class Messages(MediaSource):
    """The recordings."""

    name = "Cormorant"

    def __init__(self, hass: HomeAssistant) -> None:
        """Belong to Cormorant."""
        super().__init__(DOMAIN)
        self.hass = hass

    @property
    def _memory(self) -> Memory | None:
        entries = self.hass.config_entries.async_loaded_entries(DOMAIN)
        return entries[0].runtime_data.memory if entries else None

    async def async_resolve_media(self, item: MediaSourceItem) -> PlayMedia:
        """Say where a recording can be played from."""
        if not self._memory or item.identifier not in self._memory.messages:
            raise Unresolvable("That recording has been deleted")
        return PlayMedia(
            f"/api/{DOMAIN}/message/{item.identifier}",
            MIME,
            path=file(self.hass, item.identifier),
        )

    async def async_browse_media(self, item: MediaSourceItem) -> BrowseMediaSource:
        """List them."""
        messages = self._memory.messages if self._memory else {}
        return BrowseMediaSource(
            domain=DOMAIN,
            identifier=None,
            media_class=MediaClass.DIRECTORY,
            media_content_type=MediaType.MUSIC,
            title=self.name,
            can_play=False,
            can_expand=True,
            children_media_class=MediaClass.MUSIC,
            children=[
                BrowseMediaSource(
                    domain=DOMAIN,
                    identifier=key,
                    media_class=MediaClass.MUSIC,
                    media_content_type=MIME,
                    title=message["name"],
                    can_play=True,
                    can_expand=False,
                )
                for key, message in messages.items()
            ],
        )


class MessageView(HomeAssistantView):
    """Gives a recording to a speaker.

    Home Assistant signs the address it hands to a speaker, and turns away any
    that isn't signed.
    """

    url = f"/api/{DOMAIN}/message/{{message_id}}"
    name = f"api:{DOMAIN}:message"

    async def get(self, request: web.Request, message_id: str) -> web.StreamResponse:
        """Send the file."""
        hass: HomeAssistant = request.app["hass"]
        if not ID.fullmatch(message_id):
            return web.Response(status=HTTPStatus.NOT_FOUND)
        path = file(hass, message_id)
        if not await hass.async_add_executor_job(path.is_file):
            return web.Response(status=HTTPStatus.NOT_FOUND)
        return web.FileResponse(path, headers={"Content-Type": MIME})
