"""The tools and playbook text this channel adds to aimm's configure chat.

aimm-configure calls ``NtfyNotificationConfig.configure_tools`` and ``playbook``; the tools are
plain dicts, so this module needs no import of aimm-configure. Each ``run`` gets the values in
effect of the section (with ``[user]``'s values under it, ``${VAR}`` read) and finds values for
the AI to set; it never changes the configuration.
"""

import re
import secrets
import string
from dataclasses import fields
from typing import TYPE_CHECKING, Any, Dict, List, Mapping, Type

import requests  # type: ignore

if TYPE_CHECKING:
    from .channel import NtfyNotificationConfig

TIMEOUT = 10
# the random part of a suggested topic: 12 of 36 letters and digits, about 62 bits
RANDOM_LENGTH = 12
TEST_TITLE = "AI Marketplace Monitor test"
TEST_MESSAGE = (
    "This is a test message from AI Marketplace Monitor. If you can read it, ntfy "
    "notifications work."
)


def _cls() -> Type["NtfyNotificationConfig"]:
    from .channel import NtfyNotificationConfig

    return NtfyNotificationConfig


def channel(section: Mapping[str, Any], **override: Any) -> "NtfyNotificationConfig":
    """The channel of a section's values (the public server if it names none)."""
    cls = _cls()
    allowed = {f.name for f in fields(cls)} - {"name"}
    values = {k: v for k, v in section.items() if k in allowed and v is not None}
    values.update({k: v for k, v in override.items() if v})
    return cls.from_section("ntfy", values)


def suggest_topic(section: Mapping[str, Any], name: str = "") -> Dict[str, Any]:
    """A topic name that is hard to guess: on a public server, the topic is the password."""
    word = re.sub(r"[^a-z0-9]+", "-", str(name or "").lower()).strip("-")[:20].strip("-")
    alphabet = string.ascii_lowercase + string.digits
    tail = "".join(secrets.choice(alphabet) for _ in range(RANDOM_LENGTH))
    topic = "-".join(x for x in ("aimm", word, tail) if x)
    return {
        "topic": topic,
        "hint": (
            "Anyone who knows a topic of a public server can read it and send to it: keep the "
            "random part. The user subscribes to it in the ntfy app (+, then the topic name); "
            "set it as ntfy_topic in [user]."
        ),
    }


def _get(push: "NtfyNotificationConfig", path: str) -> requests.Response:
    assert push.ntfy_server is not None
    headers = {"Authorization": f"Bearer {push.ntfy_token}"} if push.ntfy_token else {}
    try:
        return requests.get(f"{push.ntfy_server}/{path}", headers=headers, timeout=TIMEOUT)
    except requests.RequestException as e:
        text = str(e).replace(push.ntfy_token, "***") if push.ntfy_token else str(e)
        raise RuntimeError(f"Could not reach {push.ntfy_server}: {text[:200]}") from None


def check_server(section: Mapping[str, Any], topic: str = "") -> Dict[str, Any]:
    """Whether the server answers, takes the access token, and lets the topic be read.

    Read-only: it publishes nothing.
    """
    from .channel import error_detail

    push = channel(section, ntfy_topic=topic)
    result: Dict[str, Any] = {"server": push.ntfy_server}
    health = _get(push, "v1/health")
    if health.ok:
        try:
            result["healthy"] = bool(health.json().get("healthy"))
        except (ValueError, AttributeError):
            result["healthy"] = False
    elif health.status_code in (401, 403) and push.ntfy_token:
        # ntfy refuses every request with a token it does not know
        result["healthy"] = "unknown: the server refused the access token"
        result["login"] = "refused: the access token is wrong or expired"
        return result
    elif health.status_code == 404:
        # an older server, or not an ntfy server: the topic check below tells
        result["healthy"] = "unknown (no /v1/health)"
    else:
        raise RuntimeError(
            f"{push.ntfy_server} answered {health.status_code}: "
            f"{error_detail(health, push.ntfy_token)}"
        )
    if push.ntfy_token:
        account = _get(push, "v1/account")
        if account.status_code in (401, 403):
            result["login"] = "refused: the access token is wrong or expired"
        elif account.ok:
            result["login"] = "accepted"
        else:
            result["login"] = f"unknown ({account.status_code})"
    if push.ntfy_topic:
        auth = _get(push, f"{push.ntfy_topic}/auth")
        result["topic"] = push.ntfy_topic
        if auth.ok:
            result["topic_access"] = "readable" + (
                " with the access token" if push.ntfy_token else " without a login"
            )
        elif auth.status_code in (401, 403):
            result["topic_access"] = (
                "refused: the topic needs a login (ntfy_token)"
                if not push.ntfy_token
                else "refused: the access token may not use this topic"
            )
        else:
            result["topic_access"] = (
                f"unknown ({auth.status_code}): {error_detail(auth, push.ntfy_token)}"
            )
    return result


def send_test(section: Mapping[str, Any]) -> Dict[str, Any]:
    """Publish a test message to ntfy_topic, through the channel's own code."""
    push = channel(section)
    if not push.ntfy_topic:
        raise ValueError(
            "There is no ntfy_topic to publish to: suggest one with ntfy.suggest_topic and set "
            "it in [user]."
        )
    push.send_message(TEST_TITLE, TEST_MESSAGE)
    return {"sent": True, "server": push.ntfy_server, "topic": push.ntfy_topic}


def tools(provider: str) -> List[Dict[str, Any]]:
    return [
        {
            "name": "suggest_topic",
            "help": (
                "A random, hard-to-guess topic name for ntfy_topic in [user] (no network): on "
                "a public server, whoever knows the topic reads the messages."
            ),
            "args": {"name": "(optional) a word to put in the name, e.g. the user's name"},
            "run": suggest_topic,
        },
        {
            "name": "check_server",
            "help": (
                "Check the ntfy server, read-only: whether it answers, whether it takes "
                "ntfy_token, and whether the topic can be used without a login."
            ),
            "args": {"topic": "(optional) the topic to check; by default ntfy_topic of [user]"},
            "run": check_server,
        },
        {
            "name": "send_test",
            "help": "Publish a test message to ntfy_topic, to check the setup.",
            "args": {},
            "run": send_test,
            "confirm": "Publish a test message to your ntfy topic?",
        },
    ]


def playbook(kind: str) -> str:
    from .channel import DEFAULT_SERVER

    if kind != "notification":
        return ""
    return (
        f"- ntfy needs no account on the public server ({DEFAULT_SERVER}, the default): the "
        "section needs no option but its type. For the user's own server, set ntfy_server; "
        "for a protected or reserved topic, an access token (ntfy web app > Account > Access "
        'tokens) as ntfy_token = "${NTFY_TOKEN}" in the base config.\n'
        "- Who receives is ntfy_topic in [user]: the topic the user subscribes to in the ntfy "
        "app. Do not invent one: get a hard-to-guess name from ntfy.suggest_topic (the topic "
        "is the only protection on a public server), and tell the user to subscribe to it.\n"
        "- ntfy.check_server checks the server, the token and the topic without publishing; "
        "offer ntfy.send_test once the user has subscribed.\n"
        "- On a phone, ntfy_per_listing = true sends each listing as a notification of its own, "
        "with its photo, opening the listing when tapped. ntfy_actions adds up to three "
        "buttons to each (and turns ntfy_per_listing on); suggest them only when the user asks "
        "for buttons, e.g. one that hands the listing ({url}) to a script of theirs."
    )
