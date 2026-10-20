"""ntfy notifications: [notification.*] sections, and posts to an ntfy server (faked)."""

from __future__ import annotations

import logging
from typing import Any, List

import pytest
from ai_marketplace_monitor.ai import AIResponse
from ai_marketplace_monitor.channels import notification_section, supported_channels
from ai_marketplace_monitor.digest import Digest, DigestListing, ItemDigest
from ai_marketplace_monitor.listing import Listing
from ai_marketplace_monitor.notification import NotificationStatus
from ai_marketplace_monitor.testing import demo_listing
from ai_marketplace_monitor.utils import is_sensitive_key

from aimm_ntfy import NtfyError, NtfyNotificationConfig
from aimm_ntfy.channel import MAX_MESSAGE_BYTES, split_message
from tests.conftest import TOKEN, TOPIC, FakeNtfy, FakeResponse

PHOTO = "https://demo.example/photo/1.jpg"


def channel(**kwargs: Any) -> NtfyNotificationConfig:
    return NtfyNotificationConfig(name="ntfy", **{"ntfy_topic": TOPIC, "max_retries": 1, **kwargs})


def notify(config: NtfyNotificationConfig, listings: List[Listing]) -> bool:
    return config.notify(
        listings,
        [AIResponse(name="ai", score=5, comment="A good deal.") for _ in listings],
        [NotificationStatus.NOT_NOTIFIED for _ in listings],
    )


# ------------------------------------------------------------------------------ sections


def test_the_plugin_is_registered() -> None:
    assert supported_channels["ntfy"] is NtfyNotificationConfig


@pytest.mark.parametrize(
    ("name", "values"),
    [
        ("ntfy", {}),  # by its name
        ("phone", {"type": "ntfy"}),
        ("phone", {"ntfy_server": "https://ntfy.example.com"}),  # by its options
    ],
)
def test_the_sections_of_ntfy(name: str, values: Any) -> None:
    assert isinstance(notification_section(name, values), NtfyNotificationConfig)


def test_the_server_is_ntfy_sh_by_default() -> None:
    assert channel().ntfy_server == "https://ntfy.sh"
    assert channel(ntfy_server=" https://ntfy.example.com/ ").ntfy_server == (
        "https://ntfy.example.com"
    )
    with pytest.raises(ValueError, match="https://"):
        channel(ntfy_server="ntfy.example.com")


def test_the_token_is_a_secret_and_the_topic_is_not() -> None:
    assert is_sensitive_key("ntfy_token")
    assert not is_sensitive_key("ntfy_topic")


def test_the_token_from_the_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("NTFY_TOKEN", TOKEN)
    assert channel(ntfy_token="${NTFY_TOKEN}").ntfy_token == TOKEN


def test_a_wrong_token_is_refused_without_its_value() -> None:
    with pytest.raises(ValueError, match="access token") as error:
        channel(ntfy_token="tk_secret value")
    assert "tk_secret" not in str(error.value)


@pytest.mark.parametrize("topic", ["", "has space", "a/b", "x" * 65])
def test_a_wrong_topic_is_refused(topic: str) -> None:
    with pytest.raises(ValueError, match="ntfy_topic"):
        channel(ntfy_topic=topic)


def test_without_a_topic_the_channel_is_left_out(ntfy: FakeNtfy) -> None:
    config = channel(ntfy_topic=None)
    assert not config._has_required_fields()
    assert config.send_message_with_retry("t", "m") is False
    assert ntfy.posts == []


def test_guidance() -> None:
    assert NtfyNotificationConfig.display_name == "ntfy"
    assert "ntfy" in NtfyNotificationConfig.type_description
    starter = NtfyNotificationConfig.starter_config("phone")
    assert starter.startswith("[notification.phone]\n")
    assert 'type = "ntfy"' in starter
    guide = NtfyNotificationConfig.option_help()
    assert guide["ntfy_token"]["secret"] is True
    assert set(guide) == {
        "ntfy_server",
        "ntfy_token",
        "ntfy_topic",
        "ntfy_per_listing",
        "ntfy_actions",
    }


# ------------------------------------------------------------------------------ messages


def test_a_markdown_message(ntfy: FakeNtfy) -> None:
    listing = demo_listing("1", "Trek road bike", name="bike", image=PHOTO)
    assert notify(channel(), [listing, demo_listing("2", "Other bike", name="bike")])
    (post,) = ntfy.posts
    # published as JSON to the server, without a login
    assert post["url"] == "https://ntfy.sh"
    assert post["headers"] == {}
    assert post["timeout"] == 10
    body = post["json"]
    assert body["topic"] == TOPIC
    assert body["title"] == "Found 2 new bikes from demo"
    assert body["markdown"] is True
    assert "[**Trek road bike**](https://demo.example/item/1)" in body["message"]
    assert "**AI**: A good deal." in body["message"]
    assert body["message"].endswith("Sent by https://github.com/BoPeng/ai-marketplace-monitor")
    # the first listing: tapping opens it, its photo is attached
    assert body["click"] == "https://demo.example/item/1"
    assert body["attach"] == PHOTO


def test_a_plain_text_message_with_a_token(ntfy: FakeNtfy) -> None:
    config = channel(message_format="plain_text", ntfy_token=TOKEN)
    assert notify(config, [demo_listing("1", "Vélo de route 🚲", name="bike")])
    post = ntfy.posts[0]
    assert post["headers"] == {"Authorization": f"Bearer {TOKEN}"}
    assert post["json"]["markdown"] is False
    assert "Vélo de route 🚲" in post["json"]["message"]
    # no photo, nothing attached
    assert "attach" not in post["json"]


def test_a_long_message_is_sent_in_parts_of_whole_listings(ntfy: FakeNtfy) -> None:
    listings = [
        demo_listing(str(i), f"Bike {i}", name="bike", description="é" * 1000) for i in range(1, 6)
    ]
    assert notify(channel(), listings)
    parts = ntfy.messages
    n = len(parts)
    assert n > 1
    assert [p["title"] for p in parts] == [
        f"Found 5 new bikes from demo ({i}/{n})" for i in range(1, n + 1)
    ]
    assert all(len(p["message"].encode()) <= MAX_MESSAGE_BYTES for p in parts)
    text = "".join(p["message"] for p in parts)
    for i in range(1, 6):
        assert text.count(f"[**Bike {i}**]") == 1
    assert parts[0]["click"] == "https://demo.example/item/1"
    assert all("click" not in p for p in parts[1:])


def test_a_listing_too_long_for_ntfy_is_cut() -> None:
    (part,) = split_message(["é" * 5000], MAX_MESSAGE_BYTES)
    assert len(part.encode()) <= MAX_MESSAGE_BYTES
    assert part.endswith("é…")


def test_the_digest_is_the_short_one(ntfy: FakeNtfy) -> None:
    found = DigestListing(
        title="Trek road bike",
        price="$100",
        url="https://demo.example/item/1",
        location="Houston",
        item="bike",
        time=0,
        rating=5,
    )
    total = ItemDigest(name="Total", searches=3, notified=[found])
    digest = Digest(since=0, until=24 * 3600, total=total, items=[ItemDigest(name="bike")])
    assert channel().send_digest(digest) is True
    body = ntfy.messages[0]
    assert body["title"] == "AI Marketplace Monitor daily digest: 1 match"
    assert "[Trek road bike](https://demo.example/item/1)" in body["message"]
    assert "click" not in body


# ------------------------------------------------------------------------------ errors


def test_an_error_never_shows_the_token(ntfy: FakeNtfy, caplog: pytest.LogCaptureFixture) -> None:
    ntfy.responses = [FakeResponse(401, {"code": 40101, "http": 401, "error": f"bad {TOKEN}"})]
    with pytest.raises(NtfyError) as error:
        channel(ntfy_token=TOKEN).send_message("t", "m")
    assert error.value.status_code == 401
    assert str(error.value) == "ntfy returned 401: bad ***"

    ntfy.responses = [FakeResponse(429, f"limit {TOKEN}")] * 2
    config = channel(ntfy_token=TOKEN, max_retries=2, retry_delay=0)
    with caplog.at_level(logging.DEBUG):
        assert config.send_message_with_retry("t", "m", logging.getLogger("test")) is False
    assert "429" in caplog.text
    assert TOKEN not in caplog.text
