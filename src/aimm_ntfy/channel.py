"""ntfy notifications: a channel that publishes to a topic on an ntfy server."""

import re
from dataclasses import dataclass
from logging import Logger
from typing import Any, ClassVar, Dict, List, Mapping, Type
from urllib.parse import urlsplit

import requests  # type: ignore
from ai_marketplace_monitor.ai import AIResponse
from ai_marketplace_monitor.listing import Listing
from ai_marketplace_monitor.notification import (
    CHANNEL,
    RECIPIENT,
    NotificationStatus,
    PushNotificationConfig,
    notification_field,
)
from ai_marketplace_monitor.seller import seller_status

DEFAULT_SERVER = "https://ntfy.sh"
PROJECT_URL = "https://github.com/BoPeng/ai-marketplace-monitor"
# ntfy turns a longer message (in bytes) into an attached file
MAX_MESSAGE_BYTES = 4096
# the topic names ntfy accepts
TOPIC_PATTERN = re.compile(r"[-_A-Za-z0-9]{1,64}")
# ntfy shows at most three action buttons (https://docs.ntfy.sh/publish/#action-buttons)
MAX_ACTIONS = 3
ACTION_TYPES = ("view", "http", "broadcast", "copy")
# the option each action type needs besides its label
ACTION_REQUIRED = {"view": "url", "http": "url", "copy": "value"}
# the listing's values ntfy_actions may use, as {name}
ACTION_PLACEHOLDERS = ("url", "id", "title", "price", "location")
# where a token may go over plain http://: this machine
LOCAL_HOSTS = ("localhost", "127.0.0.1", "::1")
# the title of a listing's notification, by its status
STATUS_PREFIX = {
    NotificationStatus.LISTING_DISCOUNTED: "Price drop: ",
    NotificationStatus.LISTING_CHANGED: "Updated: ",
    NotificationStatus.EXPIRED: "Another look: ",
}


class NtfyError(RuntimeError):
    """A message the ntfy server did not accept.

    It has the response's ``status_code``. Its message never includes the token.
    """

    def __init__(self: "NtfyError", response: requests.Response, token: str | None) -> None:
        super().__init__(f"ntfy returned {response.status_code}: {error_detail(response, token)}")
        self.status_code = response.status_code


def error_detail(response: requests.Response, token: str | None) -> str:
    """The server's ``error``, else the start of the body, without the token."""
    try:
        data: Any = response.json()
    except ValueError:
        data = response.text
    detail = str(data.get("error") or data) if isinstance(data, dict) else str(data)
    return (detail.replace(token, "***") if token else detail)[:200]


def listing_values(listing: Listing) -> Dict[str, str]:
    """The values of a listing that ntfy_actions may use: the link without its query."""
    return {
        "url": listing.post_url.split("?")[0],
        "id": str(listing.id),
        "title": listing.title,
        "price": listing.price,
        "location": listing.location,
    }


def fill_placeholders(value: Any, values: Mapping[str, str]) -> Any:
    """A copy of ``value`` with each ``{name}`` of ``values`` replaced; other braces are kept.

    Plain replacement, not ``str.format``: a JSON body needs no doubled braces. The strings of a
    table (and of the tables in it) are filled; other values are kept as they are.
    """
    if isinstance(value, str):
        for name, replacement in values.items():
            value = value.replace(f"{{{name}}}", replacement)
        return value
    if isinstance(value, Mapping):
        return {k: fill_placeholders(v, values) for k, v in value.items()}
    return value


def _size(text: str) -> int:
    return len(text.encode("utf-8"))


def _shorten(text: str, size: int) -> str:
    """The text cut to at most ``size`` bytes, with an ellipsis."""
    if _size(text) <= size:
        return text
    cut = text.encode("utf-8")[: size - _size("…")].decode("utf-8", errors="ignore")
    return cut + "…"


def split_message(pieces: List[str], size: int) -> List[str]:
    """The pieces (listings) joined into as few messages of at most ``size`` bytes as can be."""
    messages: List[str] = []
    for piece in pieces:
        piece = _shorten(piece, size)
        if messages and _size(messages[-1]) + 2 + _size(piece) <= size:
            messages[-1] += "\n\n" + piece
        else:
            messages.append(piece)
    return messages


@dataclass
class NtfyNotificationConfig(PushNotificationConfig):
    """Send notifications to a topic of an ntfy server (https://ntfy.sh, or your own).

    The section has the server (and an access token for a protected topic); ``[user]`` has the
    topic the user subscribes to in the ntfy app.
    """

    notify_method = "ntfy"
    display_name = "ntfy"
    type_description = "ntfy: push notifications to a topic you subscribe to in the ntfy app"
    required_fields: ClassVar[List[str]] = ["ntfy_server", "ntfy_topic"]

    ntfy_server: str | None = notification_field(CHANNEL)
    ntfy_token: str | None = notification_field(CHANNEL)
    ntfy_topic: str | None = notification_field(RECIPIENT)
    # one notification per listing, with its photo, opening the listing when tapped
    ntfy_per_listing: bool | None = notification_field(CHANNEL)
    # the action buttons of each listing's notification (implies ntfy_per_listing)
    ntfy_actions: List[Dict[str, Any]] | None = notification_field(CHANNEL)

    def handle_ntfy_server(self: "NtfyNotificationConfig") -> None:
        if self.ntfy_server is None:
            self.ntfy_server = DEFAULT_SERVER
            return
        if not isinstance(self.ntfy_server, str) or not self.ntfy_server.strip().startswith(
            ("https://", "http://")
        ):
            raise ValueError("ntfy_server must start with https:// or http://")
        self.ntfy_server = self.ntfy_server.strip().rstrip("/")

    def handle_ntfy_token(self: "NtfyNotificationConfig") -> None:
        if self.ntfy_token is None:
            return
        # never echo the value: it is a credential
        if not isinstance(self.ntfy_token, str) or not re.fullmatch(
            r"\S+", self.ntfy_token.strip()
        ):
            raise ValueError("ntfy_token must be an ntfy access token, e.g. tk_...")
        self.ntfy_token = self.ntfy_token.strip()
        # a token is a password: never sent unencrypted, but to this machine (the server is
        # handled first: it is the field before)
        server = self.ntfy_server or DEFAULT_SERVER
        if server.startswith("http://") and urlsplit(server).hostname not in LOCAL_HOSTS:
            raise ValueError(
                "ntfy_token is sent only over https:// (or to localhost): use an https:// "
                f"ntfy_server instead of {server}."
            )

    def handle_ntfy_topic(self: "NtfyNotificationConfig") -> None:
        if self.ntfy_topic is None:
            return
        if not isinstance(self.ntfy_topic, str) or not TOPIC_PATTERN.fullmatch(
            self.ntfy_topic.strip()
        ):
            raise ValueError(
                "ntfy_topic must be a topic name of up to 64 letters, digits, - and _."
            )
        self.ntfy_topic = self.ntfy_topic.strip()

    def handle_ntfy_per_listing(self: "NtfyNotificationConfig") -> None:
        if self.ntfy_per_listing is not None and not isinstance(self.ntfy_per_listing, bool):
            raise ValueError("ntfy_per_listing must be true or false.")

    def handle_ntfy_actions(self: "NtfyNotificationConfig") -> None:
        if self.ntfy_actions is None:
            return
        if not isinstance(self.ntfy_actions, list) or len(self.ntfy_actions) > MAX_ACTIONS:
            raise ValueError(f"ntfy_actions must be a list of at most {MAX_ACTIONS} actions.")
        for action in self.ntfy_actions:
            if (
                not isinstance(action, Mapping)
                or action.get("action") not in ACTION_TYPES
                or not isinstance(action.get("label"), str)
                or not action["label"].strip()
            ):
                raise ValueError(
                    f"Each of ntfy_actions needs an action ({', '.join(ACTION_TYPES)}) and a "
                    'label, e.g. { action = "view", label = "Open", url = "{url}" }.'
                )
            required = ACTION_REQUIRED.get(action["action"])
            if required and not isinstance(action.get(required), str):
                raise ValueError(
                    f'The {action["action"]} action "{action["label"]}" of ntfy_actions needs '
                    f"a {required}."
                )

    @property
    def per_listing(self: "NtfyNotificationConfig") -> bool:
        """Whether each listing is a notification of its own (ntfy_actions implies it)."""
        return bool(self.ntfy_per_listing or self.ntfy_actions)

    @classmethod
    def starter_config(cls: Type["NtfyNotificationConfig"], name: str = "") -> str:
        return (
            f"[notification.{name or 'ntfy'}]\n"
            'type = "ntfy"\n'
            f'# ntfy_server = "{DEFAULT_SERVER}"\n'
            '# ntfy_token = "${NTFY_TOKEN}"\n'
            "# ntfy_per_listing = true   # a notification for each listing, with its photo\n"
        )

    @classmethod
    def option_help(cls: Type["NtfyNotificationConfig"]) -> Mapping[str, Any]:
        return {
            "ntfy_server": {
                "determine": "The ntfy server: the public one, or the user's own.",
                "format": "A URL starting with https:// or http://.",
                "default": f"{DEFAULT_SERVER}",
            },
            "ntfy_token": {
                "determine": (
                    "An access token, only for a topic that needs a login (a reserved topic on "
                    "ntfy.sh, or a protected server): the user creates it in the ntfy web app, "
                    "under Account > Access tokens. It is sent only to an https:// server (or "
                    "localhost)."
                ),
                "format": 'A ${VAR} reference, e.g. "${NTFY_TOKEN}".',
                "default": "no login: the topic is public",
                "secret": True,
            },
            "ntfy_topic": {
                "determine": (
                    "The topic the user subscribes to in the ntfy app. On the public server "
                    "anyone who knows a topic can read it: suggest a name hard to guess, e.g. "
                    "aimm-<name>-<random letters>, with ntfy.suggest_topic. Set in [user]."
                ),
                "format": "Up to 64 letters, digits, - and _.",
            },
            "ntfy_per_listing": {
                "determine": (
                    "Whether each listing is a notification of its own, titled with the "
                    "listing (with 'Price drop:', 'Updated:' or 'Another look:' when that "
                    "applies), with its photo attached, the price, rating, seller and "
                    "description, and opening the listing when tapped. Otherwise one "
                    "notification lists every listing found at a time."
                ),
                "format": "true or false.",
                "default": "false: one notification for the listings found together",
            },
            "ntfy_actions": {
                "determine": (
                    "Up to three action buttons on each listing's notification (it turns on "
                    "ntfy_per_listing), as ntfy actions (https://docs.ntfy.sh/publish/"
                    "#action-buttons): view (opens a url), http (sends a request, e.g. to a "
                    "script of the user's), broadcast (Android) or copy (a value). In their "
                    "values {url}, {id}, {title}, {price} and {location} are replaced by the "
                    "listing's; other braces are kept, so a JSON body needs no escaping."
                ),
                "format": (
                    'A list of tables, e.g. [{ action = "view", label = "Open", url = "{url}" '
                    '}, { action = "http", label = "Save", url = "https://ntfy.sh/my-commands", '
                    'body = \'{"url": "{url}"}\' }]. view and http need a url, copy a value.'
                ),
                "default": "no buttons",
            },
        }

    @classmethod
    def configure_tools(
        cls: Type["NtfyNotificationConfig"], provider: str
    ) -> List[Dict[str, Any]]:
        """The tools of aimm's configure chat: suggest a topic, check the server, send a test."""
        from .configure import tools

        return tools(provider)

    @classmethod
    def playbook(cls: Type["NtfyNotificationConfig"], kind: str) -> str:
        """What the configure chat's playbook says about setting up ntfy."""
        from .configure import playbook

        return playbook(kind)

    # --- sending ----------------------------------------------------------------------------

    def notify(
        self: "NtfyNotificationConfig",
        listings: List[Listing],
        ratings: List[AIResponse],
        notification_status: List[NotificationStatus],
        force: bool = False,
        logger: Logger | None = None,
    ) -> bool:
        """Send the listings: in one message (by status), or with ntfy_per_listing one each."""
        if not self.per_listing:
            return super().notify(listings, ratings, notification_status, force, logger)
        if not self._has_required_fields():
            if logger:
                logger.debug(
                    f"Missing required fields {', '.join(self.required_fields)}. "
                    "No ntfy notification sent."
                )
            return False
        sent = False
        for listing, rating, status in zip(listings, ratings, notification_status, strict=False):
            if status == NotificationStatus.NOTIFIED and not force:
                continue
            title = STATUS_PREFIX.get(status, "") + listing.title
            # the listing whose link, photo and actions the message has
            self.message_listings = (listing,)
            try:
                # the core's retries and rate limits; a message the server refuses fails
                if not self.send_message_with_retry(
                    title, self.listing_text(listing, rating), logger=logger
                ):
                    return False
            finally:
                self.message_listings = ()
            sent = True
        if not sent and logger:
            logger.debug("No new listings to notify.")
        return sent

    def listing_text(self: "NtfyNotificationConfig", listing: Listing, rating: AIResponse) -> str:
        """The text of a listing's own notification: price, rating, seller and description."""
        lines = [f"{listing.price}, {listing.location}"]
        if rating.comment != AIResponse.NOT_EVALUATED:
            lines.append(f"AI: {rating.conclusion} ({rating.score}) - {rating.comment}")
        lines.append(f"Seller: {seller_status(listing.seller_info)}")
        desc = listing.description
        if self.with_description == 0:
            desc = ""
        elif self.with_description not in (None, 1) and len(desc) > self.with_description:
            desc = desc[: self.with_description] + "..."
        if desc:
            lines.append(desc)
        return "\n".join(lines)

    def send_message(
        self: "NtfyNotificationConfig",
        title: str,
        message: str,
        logger: Logger | None = None,
    ) -> bool:
        assert self.ntfy_server is not None and self.ntfy_topic is not None
        headers = {"Authorization": f"Bearer {self.ntfy_token}"} if self.ntfy_token else {}
        for body in self.messages(title, message):
            response = requests.post(self.ntfy_server, json=body, headers=headers, timeout=10)
            if not response.ok:
                # raised, so that the core tries again, then reports the message failed
                raise NtfyError(response, self.ntfy_token)
        # aimm logs the message it sent
        return True

    def messages(self: "NtfyNotificationConfig", title: str, message: str) -> List[Dict[str, Any]]:
        """The JSON messages (https://docs.ntfy.sh/publish/#publish-as-json) of a message."""
        markdown = self.message_format == "markdown"
        if self.per_listing and len(self.message_listings) == 1:
            # a listing's own notification: one message, with its actions
            body: Dict[str, Any] = {
                "topic": self.ntfy_topic,
                "title": title,
                "message": _shorten(message, MAX_MESSAGE_BYTES),
                "markdown": markdown,
                "tags": ["shopping_cart"],
                **self._extras(),
            }
            if self.ntfy_actions:
                values = listing_values(self.message_listings[0])
                body["actions"] = [fill_placeholders(a, values) for a in self.ntfy_actions]
            return [body]
        # listings are separated by blank lines: a message too long for ntfy is sent in parts,
        # each with as many listings as fit
        signature = f"Sent by {PROJECT_URL}"
        parts = split_message([*message.split("\n\n"), signature], MAX_MESSAGE_BYTES)
        bodies = []
        for idx, part in enumerate(parts):
            suffix = f" ({idx + 1}/{len(parts)})" if len(parts) > 1 else ""
            # published as JSON: titles and messages in any language
            body = {
                "topic": self.ntfy_topic,
                "title": title + suffix,
                "message": part,
                "markdown": markdown,
            }
            if idx == 0:
                body.update(self._extras())
            bodies.append(body)
        return bodies

    def _extras(self: "NtfyNotificationConfig") -> Dict[str, str]:
        """The first listing's link (opened by tapping the notification) and its photo."""
        extras: Dict[str, str] = {}
        if not self.message_listings:
            return extras
        first = self.message_listings[0]
        if first.post_url:
            extras["click"] = first.post_url.split("?")[0]
        if first.image and first.image.startswith(("https://", "http://")):
            extras["attach"] = first.image
        return extras
