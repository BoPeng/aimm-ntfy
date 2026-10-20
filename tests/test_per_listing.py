"""ntfy_per_listing, ntfy_actions and the token: one notification per listing (posts faked)."""

from __future__ import annotations

import copy
import logging
from typing import Any, List

import pytest
from ai_marketplace_monitor.ai import AIResponse
from ai_marketplace_monitor.listing import Listing
from ai_marketplace_monitor.notification import NotificationStatus
from ai_marketplace_monitor.testing import demo_listing

from aimm_ntfy import NtfyNotificationConfig
from aimm_ntfy.channel import fill_placeholders
from tests.conftest import TOKEN, TOPIC, FakeNtfy, FakeResponse

PHOTO = "https://demo.example/photo/42.jpg"
COMMANDS = "https://ntfy.sh/my-commands"
NEW = NotificationStatus.NOT_NOTIFIED


def channel(**kwargs: Any) -> NtfyNotificationConfig:
    values = {"ntfy_topic": TOPIC, "max_retries": 1, "retry_delay": 0, **kwargs}
    return NtfyNotificationConfig(name="ntfy", **values)


def bike(listing_id: str = "42", **kwargs: Any) -> Listing:
    values = {"name": "bike", "image": PHOTO, "description": "A light road bike.", **kwargs}
    return demo_listing(listing_id, "Trek road bike", **values)


def notify(
    config: NtfyNotificationConfig,
    listings: List[Listing],
    status: List[NotificationStatus] | None = None,
    **kwargs: Any,
) -> bool:
    return config.notify(
        listings,
        [AIResponse(name="ai", score=5, comment="Great price.") for _ in listings],
        status or [NEW] * len(listings),
        **kwargs,
    )


def test_one_message_for_all_listings_by_default(ntfy: FakeNtfy) -> None:
    assert notify(channel(), [bike("1"), bike("2")])
    (message,) = ntfy.messages
    assert message["title"].startswith("Found 2 new bikes")
    assert "tags" not in message and "actions" not in message


def test_per_listing_sends_each_listing_with_its_photo_and_link(ntfy: FakeNtfy) -> None:
    listings = [bike("1"), bike("2")]
    assert notify(channel(ntfy_per_listing=True, with_description=7), listings)
    assert len(ntfy.posts) == 2
    assert [p["url"] for p in ntfy.posts] == ["https://ntfy.sh"] * 2
    message = ntfy.messages[1]
    assert message["topic"] == TOPIC and message["title"] == "Trek road bike"
    # the link without its query string, and the photo
    assert message["click"] == listings[1].post_url.split("?")[0]
    assert "?" not in message["click"] and message["attach"] == PHOTO
    lines = message["message"].splitlines()
    assert lines[0] == "$100, Houston, TX"
    assert lines[1].startswith("AI: ") and lines[1].endswith("(5) - Great price.")
    assert lines[2].startswith("Seller: ")
    # with_description cuts the description
    assert lines[3] == "A light..."
    assert message["tags"] == ["shopping_cart"] and "actions" not in message
    # no signature: the notification is the listing
    assert "Sent by" not in message["message"]


def test_the_description_follows_with_description(ntfy: FakeNtfy) -> None:
    assert notify(channel(ntfy_per_listing=True, with_description=0), [bike()])
    assert len(ntfy.messages[0]["message"].splitlines()) == 3
    assert notify(channel(ntfy_per_listing=True), [bike()])
    assert ntfy.messages[1]["message"].endswith("A light road bike.")


def test_titles_say_the_status_and_notified_listings_are_skipped(ntfy: FakeNtfy) -> None:
    config = channel(ntfy_per_listing=True)
    assert not notify(config, [bike()], [NotificationStatus.NOTIFIED])
    assert ntfy.posts == []
    statuses = [
        NotificationStatus.LISTING_DISCOUNTED,
        NotificationStatus.LISTING_CHANGED,
        NotificationStatus.EXPIRED,
        NotificationStatus.NOTIFIED,
    ]
    assert notify(config, [bike(str(i)) for i in range(4)], statuses)
    assert [m["title"] for m in ntfy.messages] == [
        "Price drop: Trek road bike",
        "Updated: Trek road bike",
        "Another look: Trek road bike",
    ]
    # forced, a notified listing is sent again
    assert notify(config, [bike()], [NotificationStatus.NOTIFIED], force=True)
    assert ntfy.messages[-1]["title"] == "Trek road bike"


def test_actions_are_filled_in_for_each_listing(ntfy: FakeNtfy) -> None:
    actions = [
        {"action": "view", "label": "Open", "url": "{url}"},
        {
            "action": "http",
            "label": "Ask seller",
            "url": COMMANDS,
            "body": '{"cmd": "ask", "url": "{url}", "id": "{id}", "x": "{other}"}',
            "headers": {"X-Title": "{title} for {price} in {location}"},
        },
    ]
    templates = copy.deepcopy(actions)
    listing = bike()
    url = listing.post_url.split("?")[0]
    # actions turn on per-listing notifications
    assert notify(channel(ntfy_actions=actions), [listing, bike("43")])
    assert len(ntfy.posts) == 2
    sent = ntfy.messages[0]["actions"]
    assert sent[0] == {"action": "view", "label": "Open", "url": url}
    assert sent[1]["body"] == f'{{"cmd": "ask", "url": "{url}", "id": "42", "x": "{{other}}"}}'
    assert sent[1]["headers"] == {"X-Title": "Trek road bike for $100 in Houston, TX"}
    assert ntfy.messages[1]["actions"][0]["url"] == bike("43").post_url.split("?")[0]
    # the configured templates are unchanged
    assert actions == templates


def test_placeholders_keep_other_braces() -> None:
    values = {"url": "https://x/1", "id": "1"}
    assert fill_placeholders('{"u": "{url}", "z": "{other}"}', values) == (
        '{"u": "https://x/1", "z": "{other}"}'
    )
    assert fill_placeholders({"a": ["{url}"], "b": 3, "c": {"d": "{id}"}}, values) == {
        "a": ["{url}"],
        "b": 3,
        "c": {"d": "1"},
    }


def test_the_token_is_sent_in_both_modes(ntfy: FakeNtfy) -> None:
    assert notify(channel(ntfy_token=TOKEN), [bike()])
    assert notify(channel(ntfy_token=TOKEN, ntfy_per_listing=True), [bike()])
    assert [p["headers"] for p in ntfy.posts] == [{"Authorization": f"Bearer {TOKEN}"}] * 2


def test_markdown_follows_message_format(ntfy: FakeNtfy) -> None:
    assert notify(channel(ntfy_per_listing=True), [bike()])
    assert notify(channel(ntfy_per_listing=True, message_format="plain_text"), [bike()])
    assert [m["markdown"] for m in ntfy.messages] == [True, False]


def test_a_refused_message_fails_without_a_retry(
    ntfy: FakeNtfy, caplog: pytest.LogCaptureFixture
) -> None:
    # ntfy refuses a bad request (4xx): sending it again would fail again
    refused = FakeResponse(400, {"error": "invalid action", "code": 40018})
    ntfy.responses = [refused] * 2
    logger = logging.getLogger("test")
    with caplog.at_level(logging.DEBUG):
        assert not notify(channel(ntfy_per_listing=True, max_retries=2), [bike()], logger=logger)
        assert len(ntfy.posts) == 1
        # in one message (by status) the same
        assert not notify(channel(max_retries=2, ntfy_token=TOKEN), [bike()], logger=logger)
        assert len(ntfy.posts) == 2
    # what ntfy refused is logged, never the token
    assert "invalid action" in caplog.text and "refused the message (400)" in caplog.text
    assert TOKEN not in caplog.text
    # a later listing is not sent once one fails
    ntfy.responses = [refused]
    assert not notify(channel(ntfy_per_listing=True), [bike("1"), bike("2")])
    assert len(ntfy.posts) == 3


def test_a_server_error_is_retried_then_fails(
    ntfy: FakeNtfy, caplog: pytest.LogCaptureFixture
) -> None:
    ntfy.responses = [FakeResponse(503, {"error": "unavailable", "code": 50301})] * 2
    with caplog.at_level(logging.DEBUG):
        assert not notify(
            channel(ntfy_per_listing=True, max_retries=2, retry_delay=0),
            [bike()],
            logger=logging.getLogger("test"),
        )
    assert len(ntfy.posts) == 2 and "Max retries reached" in caplog.text


def test_the_digest_is_one_message_in_per_listing_mode(ntfy: FakeNtfy) -> None:
    config = channel(
        ntfy_per_listing=True, ntfy_actions=[{"action": "view", "label": "Open", "url": "{url}"}]
    )
    assert config.send_message_with_retry("Daily digest", "a\n\nb")
    (message,) = ntfy.messages
    assert "actions" not in message and message["message"].endswith(
        "Sent by https://github.com/BoPeng/ai-marketplace-monitor"
    )


@pytest.mark.parametrize(
    "actions",
    [
        [{"label": "Open", "url": "{url}"}],
        [{"action": "dance", "label": "Open"}],
        [{"action": "view", "label": "", "url": "{url}"}],
        [{"action": "view", "label": "x", "url": "{url}"}] * 4,
        [{"action": "view", "label": "Open"}],
        [{"action": "http", "label": "Ask", "body": "{}"}],
        [{"action": "copy", "label": "Copy link"}],
        "view, Open, {url}",
    ],
)
def test_invalid_actions_are_rejected(actions: Any) -> None:
    with pytest.raises(ValueError, match="ntfy_actions"):
        channel(ntfy_actions=actions)


def test_valid_actions_and_per_listing() -> None:
    actions = [
        {"action": "view", "label": "Open", "url": "{url}"},
        {"action": "copy", "label": "Copy link", "value": "{url}"},
        {"action": "broadcast", "label": "Tell Tasker"},
    ]
    assert channel(ntfy_actions=actions).per_listing is True
    assert channel().per_listing is False
    with pytest.raises(ValueError, match="true or false"):
        channel(ntfy_per_listing="yes")


@pytest.mark.parametrize(
    "server",
    [
        "http://localhost:8080",
        "http://127.0.0.1",
        "http://[::1]:80",
        "http://[::1]",
        "https://ntfy.lan",
    ],
)
def test_a_token_goes_over_https_or_to_localhost(server: str) -> None:
    assert channel(ntfy_server=server, ntfy_token=TOKEN).ntfy_token == TOKEN


def test_a_token_is_refused_over_plain_http() -> None:
    with pytest.raises(ValueError, match="only over https") as e:
        channel(ntfy_server="http://ntfy.lan:80", ntfy_token=TOKEN)
    assert TOKEN not in str(e.value)
    # without a token, plain http stays allowed (e.g. a server on the local network)
    assert channel(ntfy_server="http://ntfy.lan").ntfy_server == "http://ntfy.lan"
