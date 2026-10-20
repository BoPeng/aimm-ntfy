"""ntfy notifications: a channel that publishes to a topic on an ntfy server."""

import re
from dataclasses import dataclass
from logging import Logger
from typing import Any, ClassVar, Dict, List, Mapping, Type

import requests  # type: ignore
from ai_marketplace_monitor.notification import (
    CHANNEL,
    RECIPIENT,
    PushNotificationConfig,
    notification_field,
)

DEFAULT_SERVER = "https://ntfy.sh"
PROJECT_URL = "https://github.com/BoPeng/ai-marketplace-monitor"
# ntfy turns a longer message (in bytes) into an attached file
MAX_MESSAGE_BYTES = 4096
# the topic names ntfy accepts
TOPIC_PATTERN = re.compile(r"[-_A-Za-z0-9]{1,64}")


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

    @classmethod
    def starter_config(cls: Type["NtfyNotificationConfig"], name: str = "") -> str:
        return (
            f"[notification.{name or 'ntfy'}]\n"
            'type = "ntfy"\n'
            f'# ntfy_server = "{DEFAULT_SERVER}"\n'
            '# ntfy_token = "${NTFY_TOKEN}"\n'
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
                    "under Account > Access tokens."
                ),
                "format": 'A ${VAR} reference, e.g. "${NTFY_TOKEN}".',
                "default": "no login: the topic is public",
                "secret": True,
            },
            "ntfy_topic": {
                "determine": (
                    "The topic the user subscribes to in the ntfy app. On the public server "
                    "anyone who knows a topic can read it: suggest a name hard to guess, e.g. "
                    "aimm-<name>-<random letters>. Set in [user]."
                ),
                "format": "Up to 64 letters, digits, - and _.",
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

    def send_message(
        self: "NtfyNotificationConfig",
        title: str,
        message: str,
        logger: Logger | None = None,
    ) -> bool:
        assert self.ntfy_server is not None and self.ntfy_topic is not None
        # listings are separated by blank lines: a message too long for ntfy is sent in parts,
        # each with as many listings as fit
        signature = f"Sent by {PROJECT_URL}"
        parts = split_message([*message.split("\n\n"), signature], MAX_MESSAGE_BYTES)
        headers = {"Authorization": f"Bearer {self.ntfy_token}"} if self.ntfy_token else {}
        for idx, part in enumerate(parts):
            suffix = f" ({idx + 1}/{len(parts)})" if len(parts) > 1 else ""
            # published as JSON: titles and messages in any language
            body: Dict[str, Any] = {
                "topic": self.ntfy_topic,
                "title": title + suffix,
                "message": part,
                "markdown": self.message_format == "markdown",
            }
            if idx == 0:
                body.update(self._extras())
            response = requests.post(self.ntfy_server, json=body, headers=headers, timeout=10)
            if not response.ok:
                raise NtfyError(response, self.ntfy_token)
        # aimm logs the message it sent
        return True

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
