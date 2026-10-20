"""ntfy through aimm's engine: a demo marketplace and AI, notified through ntfy (faked).

The base config has the ``[notification.ntfy]`` section with the server and the token; each
tenant's own file has its items and its ``[user]`` with its topic.
"""

from __future__ import annotations

from typing import Any, Dict

import pytest
from ai_marketplace_monitor.engine import Engine, EngineOptions, MemorySource
from ai_marketplace_monitor.evaluations import NOTIFIED, iter_evaluations
from ai_marketplace_monitor.seller import Seller
from ai_marketplace_monitor.testing import (
    DemoMarketplace,
    MemoryStore,
    demo_listing,
    install_demo_providers,
)

from tests.conftest import TOKEN, TOPIC, FakeNtfy

OTHER_TOPIC = "aimm-bob-p3m8z1"
SERVER = "https://ntfy.example.com"
FAST: Dict[str, Any] = {
    "poll_interval": 0,
    "notify_settle": 0.005,
    "retry_delay": 0.005,
    "idle_wait": 0.02,
}


def base() -> Dict[str, Any]:
    return {
        "monitor": {"tenant_sections": ["item", "notification", "user"]},
        "marketplace": {"demo": {"search_city": "houston"}},
        "ai": {"demo": {}},
        "notification": {"ntfy": {"ntfy_server": SERVER, "ntfy_token": TOKEN}},
    }


def tenant(topic: str, **sections: Any) -> Dict[str, Any]:
    return {
        "item": {"bike": {"search_phrases": "bike"}},
        "user": {"ntfy_topic": topic},
        **sections,
    }


def stock(engine: Engine) -> None:
    for marketplace in engine.instances(DemoMarketplace):
        found = demo_listing("1", "Trek road bike", image="https://demo.example/1.jpg")
        marketplace.results = {"bike": [found]}
        marketplace.details[found.id] = demo_listing(
            found.id, found.title, image=found.image, description="Good.", seller_id="s1"
        )
        marketplace.sellers["s1"] = Seller(id="s1", name="Pat")


async def test_each_tenant_is_notified_on_its_topic(
    ntfy: FakeNtfy, monkeypatch: pytest.MonkeyPatch
) -> None:
    install_demo_providers(monkeypatch)
    source = MemorySource(base())
    source.set("alice", tenant(TOPIC))
    source.set("bob", tenant(OTHER_TOPIC))
    engine = Engine(source, EngineOptions(**FAST), store=MemoryStore())
    engine.open()
    assert engine.errors == {}
    stock(engine)
    await engine.start()
    await engine.drain()

    for user in ("alice", "bob"):
        records = {r.id: r.stage for r in iter_evaluations(engine.tenants[user].store)}
        assert records == {"1": NOTIFIED}
    assert sorted(m["topic"] for m in ntfy.messages) == sorted([TOPIC, OTHER_TOPIC])
    for post in ntfy.posts:
        assert post["url"] == SERVER
        assert post["headers"] == {"Authorization": f"Bearer {TOKEN}"}
        body = post["json"]
        assert body["title"] == "Found 1 new bike from demo"
        assert "[**Trek road bike**](https://demo.example/item/1)" in body["message"]
        assert body["click"] == "https://demo.example/item/1"
        assert body["attach"] == "https://demo.example/1.jpg"
    await engine.stop()


async def test_a_tenant_file_cannot_set_the_token(
    ntfy: FakeNtfy, monkeypatch: pytest.MonkeyPatch
) -> None:
    install_demo_providers(monkeypatch)
    source = MemorySource(base())
    source.set("mine", tenant(TOPIC, notification={"ntfy": {"ntfy_token": TOKEN}}))
    engine = Engine(source, EngineOptions(**FAST), store=MemoryStore())
    engine.open()
    assert engine.tenants == {}
    assert "a secret" in engine.errors["mine"][1]
    assert TOKEN not in engine.errors["mine"][1]
    engine.close()


async def test_a_tenant_gets_each_listing_with_its_buttons(
    ntfy: FakeNtfy, monkeypatch: pytest.MonkeyPatch
) -> None:
    install_demo_providers(monkeypatch)
    config = base()
    config["notification"]["ntfy"]["ntfy_actions"] = [
        {"action": "view", "label": "Open", "url": "{url}"}
    ]
    source = MemorySource(config)
    source.set("alice", tenant(TOPIC))
    engine = Engine(source, EngineOptions(**FAST), store=MemoryStore())
    engine.open()
    assert engine.errors == {}
    stock(engine)
    await engine.start()
    await engine.drain()

    records = {r.id: r.stage for r in iter_evaluations(engine.tenants["alice"].store)}
    assert records == {"1": NOTIFIED}
    (post,) = ntfy.posts
    assert post["headers"] == {"Authorization": f"Bearer {TOKEN}"}
    body = post["json"]
    assert body["topic"] == TOPIC and body["title"] == "Trek road bike"
    assert body["actions"] == [
        {"action": "view", "label": "Open", "url": "https://demo.example/item/1"}
    ]
    assert body["attach"] == "https://demo.example/1.jpg" and "Good." in body["message"]
    await engine.stop()
