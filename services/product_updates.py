"""Track public What's New entries by product and published version."""
from contextlib import ExitStack, closing
import json
import re

import discord
from services.panels import ASSETS, branded_card

SIGNATURE = "С уважением команда MeersProject"


def entries(data):
    result = {}
    for product in data["products"]:
        pid = product["id"]
        versions = product.get("devblogs") or []
        variants = {v["devblog"]: v for v in product.get("variants", [])}
        for version in ["", *versions]:
            item = variants.get(version, {}) if version else {}
            notes = (item.get("releaseNotes", product.get("releaseNotes")) or "").strip()
            date = item.get("lastUpdate", product.get("lastUpdate")) or ""
            key = json.dumps([pid, version], ensure_ascii=False)
            result[key] = [date, notes.replace("\r\n", "\n")]
    return result


def changes(data, previous, current):
    for product in data["products"]:
        pid = product["id"]
        versions = product.get("devblogs") or []
        game = product.get("game") or pid
        title = product.get("name") or game
        if game.casefold() not in title.casefold():
            title = f"{game} · {title}"
        groups = {}
        for version in ["", *versions]:
            key = json.dumps([pid, version], ensure_ascii=False)
            date, notes = current[key]
            if not notes or previous.get(key) == current[key]:
                continue
            groups.setdefault((date, notes), {})[version] = key
        for (_, notes), group in groups.items():
            labels = [v for v in group if v]
            if not labels:
                labels = versions
            suffix = " · " + ", ".join(labels) if labels else ""
            yield list(group.values()), title + suffix, notes


def update_views(title, notes):
    title = discord.utils.escape_markdown(" ".join(title.split()))
    header = f"## NEW UPDATE {title}!\n\n**Что было изменено:**\n"
    lines = [re.sub(r"^[-*•]\s+", "", line.strip()) for line in notes.splitlines() if line.strip()]
    body = "\n".join("- " + discord.utils.escape_markdown(line) for line in lines)
    # The website accepts 4000 characters before formatting. Split oversized posts.
    limit = 3900 - len(header.encode("utf-16-le")) // 2
    if limit < 100:
        raise ValueError("Update title too long")
    while body:
        end = min(limit, len(body))
        while len(body[:end].encode("utf-16-le")) // 2 > limit:
            end -= 1
        if end < len(body):
            end = max(body.rfind("\n", 0, end), 0) or end
        part, body = body[:end], body[end:].lstrip("\n")
        card = branded_card()
        card.add_item(discord.ui.TextDisplay(header + part))
        if not body:
            card.add_item(discord.ui.Separator())
            card.add_item(discord.ui.MediaGallery().add_item(
                media="attachment://update_signature.png", description=SIGNATURE))
        yield discord.ui.LayoutView(timeout=None).add_item(card), not body


async def announce(channel, title, notes):
    for view, final in update_views(title, notes):
        with ExitStack() as stack:
            files = [stack.enter_context(closing(discord.File(ASSETS / "crest.png")))]
            if final:
                files.append(stack.enter_context(closing(discord.File(ASSETS / "update_signature.png"))))
            await channel.send(view=view, files=files, allowed_mentions=discord.AllowedMentions.none())
