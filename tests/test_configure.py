"""The configure chat's ntfy tools: suggest a topic, check the server, send a test (faked)."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, List

import pytest

from aimm_ntfy import NtfyNotificationConfig
from aimm_ntfy import configure as cfg
from aimm_ntfy.channel import TOPIC_PATTERN
from tests.conftest import TOKEN, TOPIC, FakeNtfy, FakeResponse

HEALTHY = FakeResponse(200, {"healthy": True})


class FakeGets:
    """The server's answers to GETs, by path, and each request."""

    def __init__(self) -> None:
        self.answers: Dict[str, Any] = {}
        self.requests: List[Dict[str, Any]] = []

    def get(self, url: str, **kwargs: Any) -> FakeResponse:
        self.requests.append({"url": url, **kwargs})
        for path, answer in self.answers.items():
            if url.endswith(path):
                if isinstance(answer, Exception):
                    raise answer
                return answer
        return FakeResponse(404, {"error": "page not found"})

    @property
    def urls(self) -> List[str]:
        return [r["url"] for r in self.requests]


@pytest.fixture
def gets(monkeypatch: pytest.MonkeyPatch) -> FakeGets:
    fake = FakeGets()
    monkeypatch.setattr(cfg.requests, "get", fake.get)
    return fake


def test_the_tools_and_playbook_are_offered() -> None:
    tools = {t["name"]: t for t in NtfyNotificationConfig.configure_tools("ntfy")}
    assert set(tools) == {"suggest_topic", "check_server", "send_test"}
    assert tools["send_test"]["confirm"] and "confirm" not in tools["check_server"]
    text = NtfyNotificationConfig.playbook("notification")
    assert "ntfy.suggest_topic" in text and "NTFY_TOKEN" in text
    assert NtfyNotificationConfig.playbook("ai") == ""


def test_suggested_topics_are_valid_and_differ() -> None:
    first = cfg.suggest_topic({})["topic"]
    named = cfg.suggest_topic({}, name="Ann Lee!")["topic"]
    assert first.startswith("aimm-") and named.startswith("aimm-ann-lee-")
    assert first != cfg.suggest_topic({})["topic"]
    long = cfg.suggest_topic({}, name="x" * 100)["topic"]
    for topic in (first, named, long):
        assert TOPIC_PATTERN.fullmatch(topic)
        assert len(topic.rsplit("-", 1)[-1]) == cfg.RANDOM_LENGTH


def test_check_server_on_the_public_server(gets: FakeGets) -> None:
    gets.answers = {"/v1/health": HEALTHY, f"/{TOPIC}/auth": FakeResponse(200, {"success": True})}
    result = cfg.check_server({"ntfy_topic": TOPIC})
    assert result == {
        "server": "https://ntfy.sh",
        "healthy": True,
        "topic": TOPIC,
        "topic_access": "readable without a login",
    }
    assert gets.urls == ["https://ntfy.sh/v1/health", f"https://ntfy.sh/{TOPIC}/auth"]
    assert gets.requests[0]["headers"] == {}


def test_check_server_with_a_token_and_a_protected_topic(gets: FakeGets) -> None:
    gets.answers = {
        "/v1/health": HEALTHY,
        "/v1/account": FakeResponse(200, {"username": "ann", "role": "user"}),
        "/private/auth": FakeResponse(403, {"error": "forbidden"}),
    }
    section = {"ntfy_server": "https://ntfy.example.com/", "ntfy_token": TOKEN}
    result = cfg.check_server(section, topic="private")
    assert result["login"] == "accepted"
    assert result["topic_access"] == "refused: the access token may not use this topic"
    assert gets.requests[0]["headers"] == {"Authorization": f"Bearer {TOKEN}"}
    assert gets.urls[0] == "https://ntfy.example.com/v1/health"
    # the account's name is not returned
    assert "ann" not in str(result)

    # ntfy refuses every request with a token it does not know
    gets.answers["/v1/health"] = FakeResponse(401, {"error": "unauthorized"})
    result = cfg.check_server(section)
    assert result["login"].startswith("refused") and result["healthy"].startswith("unknown")
    gets.answers["/v1/health"] = HEALTHY
    gets.answers["/v1/account"] = FakeResponse(401, {"error": "unauthorized"})
    assert cfg.check_server(section)["login"].startswith("refused")
    assert cfg.check_server({}, topic="private")["topic_access"].startswith(
        "refused: the topic needs a login"
    )


def test_an_old_server_and_errors(gets: FakeGets) -> None:
    import requests  # type: ignore

    gets.answers = {f"/{TOPIC}/auth": FakeResponse(200, {"success": True})}
    result = cfg.check_server({"ntfy_server": "http://old.example", "ntfy_topic": TOPIC})
    assert result["healthy"].startswith("unknown") and result["topic_access"].startswith("read")

    gets.answers = {"/v1/health": FakeResponse(502, {"error": "bad gateway"})}
    with pytest.raises(RuntimeError, match="502: bad gateway"):
        cfg.check_server({})
    gets.answers = {"/v1/health": requests.ConnectionError(f"refused, token {TOKEN}")}
    with pytest.raises(RuntimeError, match=r"Could not reach https://ntfy\.sh") as e:
        cfg.check_server({"ntfy_token": TOKEN})
    assert TOKEN not in str(e.value)
    with pytest.raises(ValueError, match="ntfy_topic must be"):
        cfg.check_server({}, topic="no spaces allowed")


def test_send_test_publishes_through_the_channel(ntfy: FakeNtfy) -> None:
    with pytest.raises(ValueError, match="suggest_topic"):
        cfg.send_test({})
    result = cfg.send_test({"ntfy_topic": TOPIC})
    assert result == {"sent": True, "server": "https://ntfy.sh", "topic": TOPIC}
    assert ntfy.messages[0]["topic"] == TOPIC and "test message" in ntfy.messages[0]["message"]


# --- through aimm-configure -------------------------------------------------------------------


async def test_the_configure_chat_runs_the_tools(
    tmp_path: Path, gets: FakeGets, ntfy: FakeNtfy
) -> None:
    configure = pytest.importorskip("aimm_configure")
    path = tmp_path / "config.toml"
    path.write_text(f'[notification.ntfy]\ntype = "ntfy"\n[user]\nntfy_topic = "{TOPIC}"\n')

    class Yes:
        async def say(self, text: str, kind: str = "info") -> None:
            pass

        async def ask(self, prompt: str) -> str:
            raise EOFError

        async def confirm(self, prompt: str) -> bool:
            return True

    tools = configure.ConfigTools(path, ui=Yes())
    assert {"ntfy.suggest_topic", "ntfy.check_server", "ntfy.send_test"} <= set(tools.plugin_tools)
    assert (await tools.call("ntfy.suggest_topic", {"name": "bo"}))["topic"].startswith("aimm-bo-")
    gets.answers = {"/v1/health": HEALTHY, f"/{TOPIC}/auth": FakeResponse(200, {})}
    result = await tools.call("ntfy.check_server", {})
    assert result["healthy"] is True and result["topic"] == TOPIC

    assert (await tools.call("ntfy.send_test", {}))["sent"] is True
    assert (await configure.ConfigTools(path).call("ntfy.send_test", {}))["confirm_required"]
    assert len(ntfy.posts) == 1

    guide = tools.guide("notification")
    assert "ntfy.suggest_topic" in guide["tools"] and "ntfy.suggest_topic" in guide["playbook"]
