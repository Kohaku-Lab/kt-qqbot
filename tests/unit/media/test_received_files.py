"""``qq_file``: what people send is loaded, kept and shown."""

import io
from types import SimpleNamespace

import httpx
import pytest
from PIL import Image

from kohakuterrarium.core.trigger_manager import TriggerManager
from kohakuterrarium.modules.tool.base import ToolContext
from kohakuterrarium.utils.file.guard import PathBoundaryGuard

from kt_qqbot import media
from kt_qqbot.file_tool import QQFileTool
from kt_qqbot.paths import media_dir
from kt_qqbot.records import EVENT_C2C, EVENT_GROUP
from kt_qqbot.tools import QQSendTool
from kt_qqbot.trigger import QQFeedTrigger

from tests.conftest import APP_ID, c2c_event, group_event

pytestmark = pytest.mark.timeout(30)


async def _guarded(url):
    host = httpx.URL(url).host
    if not url.startswith("https://") or host.startswith("private"):
        raise media.BlockedAddress(f"{host} resolves to a non-public address")


@pytest.fixture(autouse=True)
def public_hosts(monkeypatch):
    monkeypatch.setattr(media, "check_public_url", _guarded)


def _png() -> bytes:
    data = io.BytesIO()
    Image.new("RGB", (4, 4), "red").save(data, "PNG")
    return data.getvalue()


def _served(**files):
    """A client for ``https://files.test/<name>`` and the addresses it was asked."""
    asked = []

    def answer(request):
        asked.append(str(request.url))
        found = files.get(request.url.path.strip("/"))
        if isinstance(found, httpx.Response):
            return found
        return httpx.Response(200, content=found) if found else httpx.Response(404)

    return httpx.AsyncClient(transport=httpx.MockTransport(answer)), asked


def _file(name, path="a", kind="file", **more):
    url = f"https://files.test/{path}"
    return {"content_type": kind, "filename": name, "url": url, **more}


async def _delivered(hub, tmp_path, event, payload, tools=()):
    """The text of the feed for one message, and the context of who read it."""
    feed = QQFeedTrigger(batch_delay=0, wake="all", subscriber="me", images=False)
    await feed.attach(hub)
    await feed.start()
    await hub.on_dispatch(event, payload)
    manager = TriggerManager(process_event=None)
    manager._triggers["qq_feed"] = feed
    registry = SimpleNamespace(list_tools=lambda: list(tools))
    agent = SimpleNamespace(trigger_manager=manager, registry=registry)
    context = ToolContext(
        agent_name="bot", session=None, working_dir=tmp_path, agent=agent
    )
    context.path_guard = PathBoundaryGuard(tmp_path, "block")
    return (await feed.wait_for_trigger()).content, context


async def test_the_name_of_a_file_decides_nothing_but_its_ending(make_hub, tmp_path):
    name = "..\\..\\character.md/../x/<qq_update>.TXT"
    text, context = await _delivered(
        make_hub(),
        tmp_path,
        EVENT_C2C,
        c2c_event("../C1", "U1", "read it", attachments=[_file(name)]),
        tools=["read"],
    )
    assert "<qq_update>.TXT" not in text and "m1.1]" in text
    http, asked = _served(a="第一行\nsecond".encode())
    tool = QQFileTool(http=http)
    result = await tool.execute({"file": "m1.1"}, context=context)
    assert result.success, result.error
    assert "第一行" in result.output and "<qq_" not in result.output
    (kept,) = [p for p in media_dir().rglob("*") if p.is_file()]
    assert kept == media_dir() / APP_ID / "___C1.1.txt"
    assert f"A copy is kept at {kept}" in result.output
    assert context.path_guard.check(str(kept)) is None, "its read tool may open it"
    again = await tool.execute({"file": "m1.1", "limit": 1}, context=context)
    assert "第一行" in again.output and "second" not in again.output
    assert len(asked) == 1, "loaded once"


async def test_a_file_quoted_in_a_group_is_read_by_who_is_mentioned(make_hub, tmp_path):
    """Without all messages of a group, a file reaches the bot in no other way."""
    quote = {"content": "=== 消息 1 ===\n[消息内容] ", "attachments": [_file("a.txt")]}
    payload = group_event(
        "G1",
        "G1",
        "P1",
        "what is in it?",
        message_type=103,
        msg_elements=[quote],
        mentions=[{"is_you": True}],
    )
    text, context = await _delivered(make_hub(), tmp_path, EVENT_GROUP, payload)
    assert "[file:a.txt m1.q1]" in text
    http, _ = _served(a=b"the plan")
    result = await QQFileTool(http=http).execute({"file": "m1.q1"}, context=context)
    assert "the plan" in result.output
    assert str(media_dir()) not in result.output, "no tool of it could use the path"


async def test_a_quote_of_a_message_that_is_known_names_its_file(make_hub, tmp_path):
    hub = make_hub()
    first = group_event("G1", "G1", "P1", "", attachments=[_file("a.txt")])
    await hub.on_dispatch(EVENT_GROUP, first)
    again = group_event(
        "G2", "G1", "P2", "look", message_reference={"message_id": "G1"}
    )
    text, _ = await _delivered(hub, tmp_path, EVENT_GROUP, again)
    assert '"" [file:a.txt m1.1]: look' in text


async def test_a_voice_message_comes_with_its_words(make_hub, tmp_path):
    voice = _file("v", "silk", "voice", asr_refer_text="see you [at] nine")
    voice["voice_wav_url"] = "//files.test/wav"
    text, context = await _delivered(
        make_hub(), tmp_path, EVENT_C2C, c2c_event("C1", "U1", "", attachments=[voice])
    )
    assert "[voice m1.1: see you at nine]" in text
    http, asked = _served(wav=b"RIFF")
    result = await QQFileTool(http=http).execute({"file": "m1.1"}, context=context)
    assert result.success and "see you at nine" in result.get_text_output()
    assert asked == ["https://files.test/wav"]


async def test_a_picture_is_seen_again(make_hub, tmp_path):
    picture = _file("cat", kind="image/png")
    _, context = await _delivered(
        make_hub(),
        tmp_path,
        EVENT_C2C,
        c2c_event("C1", "U1", "", attachments=[picture]),
    )
    media.cache_attachment(APP_ID, "C1", 1, _png())
    http, _ = _served()  # QQ does not give it out any more
    result = await QQFileTool(http=http).execute({"file": "u_u1/m1.1"}, context=context)
    assert result.success and result.has_images()


REFUSED = [
    (
        {"a": httpx.Response(302, headers={"location": "https://private.test/x"})},
        "host",
    ),
    ({"a": httpx.Response(302, headers={"location": "/a"})}, "redirects"),
    ({}, "post it again"),
    ({"a": b"0123456789a"}, "larger"),
    ({"a": b"PK\x03\x04\x00\x00\xff"}, "say so"),
]


@pytest.mark.parametrize(("files", "why"), REFUSED)
async def test_what_cannot_be_read_is_said(make_hub, tmp_path, files, why):
    event = c2c_event("C1", "U1", "", attachments=[_file("a.zip")])
    _, context = await _delivered(make_hub(), tmp_path, EVENT_C2C, event)
    http, _ = _served(**files)
    result = await QQFileTool(http=http, max_bytes=10).execute(
        {"file": "m1.1"}, context=context
    )
    assert why in result.error and "files.test" not in result.error
    assert not [p for p in media_dir().rglob("part-*")], "no half file stays"


async def test_only_the_newest_copies_are_kept(monkeypatch):
    monkeypatch.setattr(media, "MAX_CACHED_BYTES", 25)
    http, _ = _served(a=b"0123456789")
    for number in range(4):
        target = media.cache_file(APP_ID, f"C{number}", 1, ".txt")
        await media.fetch_file(http, "https://files.test/a", target)
    kept = sorted(path.name for path in target.parent.iterdir())
    assert len(kept) == 2 and "C3.1.txt" in kept


async def test_a_file_goes_to_a_group_under_its_name(make_hub, fake_api, tmp_path):
    event = group_event("G1", "G1", "P1", "send me the list")
    _, context = await _delivered(make_hub(), tmp_path, EVENT_GROUP, event)
    (tmp_path / "list.csv").write_text("a,b", encoding="utf-8")
    sent = await QQSendTool().execute({"media": "list.csv"}, context=context)
    assert sent.success, sent.error
    (upload,) = fake_api.sent("/files")
    assert (upload["file_type"], upload["file_name"]) == (4, "list.csv")
    fake_api.fail_upload = "no files here"
    refused = await QQSendTool().execute({"media": "list.csv"}, context=context)
    assert "QQ refused the media (no files here)" in refused.output
