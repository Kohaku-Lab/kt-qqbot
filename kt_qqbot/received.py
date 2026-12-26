"""What people sent in a chat: find it by its handle and keep a copy of it."""

import asyncio
import re
from dataclasses import dataclass
from pathlib import Path

import httpx

from kohakuterrarium.utils.logging import get_logger

from kt_qqbot import media
from kt_qqbot.errors import MediaError
from kt_qqbot.render import media_kind
from kt_qqbot.store import ChatStore

logger = get_logger("kt_qqbot.received")

LOAD_TIMEOUT_S = 180.0
_SUFFIX = re.compile(r"\.[a-z0-9]{1,8}")
_SUFFIX_OF_TYPE = {
    "image/png": ".png",
    "image/jpeg": ".jpg",
    "image/gif": ".gif",
    "image/webp": ".webp",
    "video/mp4": ".mp4",
}


@dataclass(frozen=True)
class Received:
    """One attachment of a stored message, or of the message that one quotes."""

    record: dict
    attachment: dict
    key: str

    @property
    def msg_id(self) -> str:
        return str(self.record.get("msg_id"))

    @property
    def kind(self) -> str:
        return media_kind(self.attachment.get("content_type", ""))

    @property
    def suffix(self) -> str:
        """The ending that tells a reader what the file is; "" when nothing does."""
        if self.kind == "voice":
            return ".wav" if self.attachment.get("wav_url") else ".silk"
        known = _SUFFIX_OF_TYPE.get(self.attachment.get("content_type", ""))
        ending = Path(str(self.attachment.get("filename") or "")).suffix.lower()
        return known or (ending if _SUFFIX.fullmatch(ending) else "")


def find_received(store: ChatStore, cid: str, seq: int, key: str) -> Received:
    """Return attachment ``key`` (``1``, or ``q1`` in its quote) of message ``seq``."""
    record = store.get(cid, seq)
    if record is None:
        raise MediaError(f"m{seq} is no longer kept. Ask the sender to post it again.")
    holder, what = record, f"m{seq}"
    if key.startswith("q"):
        holder, what = record.get("quote"), f"the message that m{seq} quotes"
    attachments = (holder or {}).get("attachments") or []
    index = int(key.lstrip("q"))
    if not 1 <= index <= len(attachments):
        raise MediaError(
            f"m{seq}.{key}: {what} has no attachment {index}. Use a tag the feed "
            "shows, such as [image m12.1]."
        )
    return Received(record, attachments[index - 1], key)


async def load(
    app_id: str,
    found: Received,
    client: httpx.AsyncClient,
    max_bytes: int = media.MAX_FILE_BYTES,
) -> Path:
    """Return the kept copy of an attachment, downloaded now if there is none."""
    target = media.cache_file(app_id, found.msg_id, found.key, found.suffix)
    if target.is_file():
        return target
    if copy := media.cached_attachment(app_id, found.msg_id, found.key):
        # A picture the feed showed is kept without an ending.
        return copy.replace(target)
    url = str(found.attachment.get("wav_url") or found.attachment.get("url") or "")
    if not url:
        raise MediaError("QQ gave no address for it.")
    try:
        await asyncio.wait_for(
            media.fetch_file(client, url, target, max_bytes=max_bytes), LOAD_TIMEOUT_S
        )
    except media.BlockedAddress as exc:
        logger.warning("Attachment not loaded", error=type(exc).__name__)
        raise MediaError("its address does not lead to a public host.") from exc
    except httpx.HTTPStatusError as exc:
        raise MediaError(
            f"QQ does not give it out any more (HTTP {exc.response.status_code}). "
            "Ask the sender to post it again."
        ) from exc
    except (httpx.HTTPError, TimeoutError, asyncio.TimeoutError) as exc:
        raise MediaError(
            f"it could not be loaded ({type(exc).__name__}). Try once more in a minute."
        ) from exc
    except OSError as exc:
        raise MediaError(f"it could not be kept here ({exc.strerror}).") from exc
    except ValueError as exc:
        raise MediaError(f"{exc}.") from exc
    return target


__all__ = ["Received", "find_received", "load"]
