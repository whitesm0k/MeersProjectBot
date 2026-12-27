"""Offline checks for actual Discord component payloads; no bot login required."""
import asyncio
import os
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

ROOT = Path(__file__).resolve().parents[1]
os.chdir(ROOT)
sys.path.insert(0, str(ROOT))

import discord
from cogs import prices, tickets
from services.product_catalog import (
    PRODUCTS, ACCENT, DISCORD_SUPPORT_URL, WEBSITE_SUPPORT_URL,
    product_panel, status_panel,
)


def walk(items):
    for item in items:
        yield item
        yield from walk(item.get("components", []))


def check_public(view, key):
    expected = PRODUCTS[key]
    container, = view.to_components()
    assert container["type"] == 17
    assert container["accent_color"] == ACCENT
    assert container["components"][0]["items"][0]["media"]["url"] == "attachment://crest.png"
    assert container["components"][1]["accessory"]["media"]["url"] == f"attachment://{key}_icon.png"
    components = list(walk([container]))
    text = "\n".join(item["content"] for item in components if item["type"] == 10)
    assert expected.name in text
    assert expected.status in text
    for label, amounts in expected.prices:
        assert label in text
        for amount in amounts:
            assert f"{amount:,} ₽".replace(",", " ") in text
    buttons = [item for item in components if item["type"] == 2]
    assert all(item["style"] == 5 for item in buttons)
    assert [item["url"] for item in buttons] == [
        expected.url, DISCORD_SUPPORT_URL, WEBSITE_SUPPORT_URL]
    assert "Telegram" not in str(components)
    assert "funpay" not in str(components).lower()


def check_ticket_view(view, key, *, has_select=True):
    components = list(walk(view.to_components()))
    buttons = [item for item in components if item["type"] == 2]
    assert len(buttons) == 1 and buttons[0]["style"] == 5
    assert buttons[0]["url"] == PRODUCTS[key].url
    selects = [item for item in components if item["type"] == 3]
    assert bool(selects) == has_select
    if selects:
        assert selects[0]["custom_id"] == "meers:subscription:select"


class Channel:
    def __init__(self, *, topic=""):
        self.topic = topic
        self.mention = "<#42>"
        self.sent = []

    async def send(self, *args, **kwargs):
        self.sent.append((args, kwargs))
        return SimpleNamespace(id=42)


class User:
    id = 123
    mention = "<@123>"


def fake_response():
    return SimpleNamespace(defer=AsyncMock(), send_message=AsyncMock(),
                           edit_message=AsyncMock())


async def main():
    for key in PRODUCTS:
        check_public(product_panel(PRODUCTS[key]), key)
        check_ticket_view(tickets.SubscriptionView(PRODUCTS[key].name), key)
        print(key, "public panel and purchase selector OK")

    # Call the actual admin commands, including the double-publication command.
    cog = prices.Prices(None)
    commands = [(cog.setup_robrun_price, ["robrun"]),
                (cog.setup_rust_price, ["rust"]),
                (cog.setup_prices, ["robrun", "rust"])]
    for command, keys in commands:
        channel = Channel()
        interaction = SimpleNamespace(user=User(), channel=channel, response=fake_response(),
                                      followup=SimpleNamespace(send=AsyncMock()))
        with patch.object(prices, "is_admin", return_value=True):
            await command.callback(cog, interaction)
        assert len(channel.sent) == len(keys)
        for (_, kwargs), key in zip(channel.sent, keys):
            check_public(kwargs["view"], key)
            assert {f.filename for f in kwargs["files"]} == {"crest.png", f"{key}_icon.png"}
        assert interaction.response.defer.await_count == 1
    denied = SimpleNamespace(user=User(), channel=Channel(), response=fake_response())
    with patch.object(prices, "is_admin", return_value=False):
        await cog.setup_prices.callback(cog, denied)
    assert not denied.channel.sent and denied.response.send_message.await_count == 1
    print("admin commands and separate publication OK")

    # Independent status card contains both supplied icons, no pricing,
    # and all three files are actually attached to the outbound message.
    channel = Channel()
    interaction = SimpleNamespace(user=User(), channel=channel, response=fake_response(),
                                  followup=SimpleNamespace(send=AsyncMock()))
    with patch.object(prices, "is_admin", return_value=True):
        await cog.setup_statuses.callback(cog, interaction)
    assert len(channel.sent) == 1
    kwargs = channel.sent[0][1]
    assert {f.filename for f in kwargs["files"]} == {"crest.png", "robrun_icon.png", "rust_icon.png"}
    container, = kwargs["view"].to_components()
    components = list(walk([container]))
    sections = [c for c in components if c["type"] == 9]
    assert [c["accessory"]["media"]["url"] for c in sections] == [
        "attachment://robrun_icon.png", "attachment://rust_icon.png"]
    text = "\n".join(c["content"] for c in components if c["type"] == 10)
    assert "On Update" in text and "Undetected" in text and "₽" not in text
    denied = SimpleNamespace(user=User(), channel=Channel(), response=fake_response())
    with patch.object(prices, "is_admin", return_value=False):
        await cog.setup_statuses.callback(cog, denied)
    assert not denied.channel.sent and denied.response.send_message.await_count == 1
    print("separate status panel and attachments OK")

    # Simulate actual ticket creation for both products.
    for selected_name, key in [("Robrun", "robrun"), ("Rust", "rust")]:
        channel = Channel(topic=f"ticket|owner=123|theme=Покупка|product={selected_name}")
        category = SimpleNamespace(name=tickets.TICKET_CATEGORY_NAME, text_channels=[],
                                   create_text_channel=AsyncMock(return_value=channel))
        guild = SimpleNamespace(default_role=object(), categories=[category], get_role=lambda _: None)
        client = SimpleNamespace(ticket_sessions={123: {"theme": "Покупка", "product": selected_name}})
        interaction = SimpleNamespace(guild=guild, user=User(), client=client, response=fake_response())
        with patch.object(tickets, "_notify_purchase", new=AsyncMock()):
            await tickets.ConfirmTicketButton().callback(interaction)
        selection_view = channel.sent[-1][1]["view"]
        check_ticket_view(selection_view, key)
        assert {f.filename for f in channel.sent[-1][1]["files"]} == {"crest.png", f"{key}_icon.png"}
        assert selection_view.to_components()[0]["components"][1]["accessory"]["media"]["url"] == f"attachment://{key}_icon.png"
        assert not client.ticket_sessions

        # After restart a persistent view was registered with a default Rust product;
        # the callback must determine the correct link from the channel topic.
        select = tickets.SubscriptionView("Rust").children[0]
        select._values = ["14 дней"]
        interaction = SimpleNamespace(channel=channel, user=User(), response=fake_response(),
                                      followup=SimpleNamespace(send=AsyncMock()))
        await select.callback(interaction)
        args, kwargs = channel.sent[-1]
        assert PRODUCTS[key].url in args[0]
        check_ticket_view(kwargs["view"], key, has_select=False)
        print(key, "ticket creation and post-restart selection OK")


if __name__ == "__main__":
    asyncio.run(main())
