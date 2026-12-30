# MeersProject Discord catalog
"""Independent price and status panels backed by the public site catalog."""
import asyncio
from contextlib import closing, ExitStack
from io import BytesIO
import json
import re
from PIL import Image, ImageDraw, ImageFont
import logging
import math
import os
import aiohttp
import discord
from discord import app_commands
from discord.ext import commands, tasks
from cogs.tickets import StartTicketButton
from services.panels import branded_card, ASSETS
from services.permissions import is_admin
from services.storage import load_json, save_json

SITE = (os.getenv("MEERS_SITE_URL", "").strip() or "https://meersproject.xyz").rstrip("/")
TITLES = {"prices": "Цены и тарифы", "statuses": "Статусы продуктов", "combined": "Статусы и цены"}
COMMANDS = {"prices": "/прайс", "statuses": "/статусы"}
STATE = "product_panels.json"
log = logging.getLogger(__name__)



def signature_file():
    image = Image.new("RGBA", (1200, 82))
    draw = ImageDraw.Draw(image)
    font = ImageFont.truetype(str(ASSETS.parent / "fonts" / "DejaVuSans.ttf"), 36)
    draw.text((1180, 40), SIGNATURE, font=font, anchor="rm", fill="#53ACFF",
              stroke_width=1, stroke_fill="#174879")
    buffer = BytesIO()
    image.save(buffer, format="PNG")
    buffer.seek(0)
    return discord.File(buffer, filename="update_signature.png")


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
                files.append(stack.enter_context(closing(signature_file())))
            await channel.send(view=view, files=files, allowed_mentions=discord.AllowedMentions.none())


def clean(value):
    if not isinstance(value, str) or not value.strip():
        raise ValueError("Missing catalog label")
    return discord.utils.escape_markdown(" ".join(value.split()).replace(chr(96), "'"))


def status(item):
    code = item["status"]
    known = {"undetected": "🟢", "detected": "🔴", "update": "🟡"}
    labels = {"undetected": "Undetected", "detected": "Detected", "update": "On Update"}
    label = item.get("customStatus") if code == "custom" else labels.get(code, code)
    return f"{known.get(code, '🔵')} Статус: " + chr(96) + clean(label) + chr(96)


def tariffs(plans):
    lines = []
    for plan in plans:
        price = plan["price"]
        if type(price) not in (int, float) or not math.isfinite(price) or price < 0:
            raise ValueError("Некорректная цена на сайте.")
        amount = f"{price:,}".replace(",", " ").replace(".", ",")
        lines.append(f"{clean(plan['label'])}　—　**{amount} ₽**")
    return lines or ["Нет доступных тарифов"]


def catalog(data, mode):
    rows = []
    for product in data["products"]:
        key = product["id"]
        title = clean(product.get("name") or key)
        lines = [f"### {title}"]
        versions = product.get("devblogs") or []
        variants = {v["devblog"]: v for v in product.get("variants", [])}
        if mode != "prices":
            lines.append(status(product))
            if mode == "statuses" and versions:
                lines.append("Версии: " + ", ".join(clean(v) for v in versions))
        if versions:
            for name in versions:
                variant = variants.get(name, {})
                separate = mode != "prices" and variant.get("status") and status(variant) != status(product)
                if mode == "statuses" and not separate:
                    continue
                lines.append(f"**{clean(name)}**")
                if mode != "prices" and separate:
                    lines.append(status(variant))
                if mode != "statuses":
                    lines.extend(tariffs(variant.get("plans", product.get("plans", []))))
        elif mode != "statuses":
            lines.extend(tariffs(product["plans"]))
        rows.append((key, "\n".join(lines)))
    if not rows or sum(len(text) + 2 for _, text in rows) > 3800:
        raise ValueError("Каталог пуст или слишком большой для одного сообщения Discord.")
    if len(rows) > 8:
        # Use one text block to stay within Discord's component limit.
        return [("", "\n\n".join(text for _, text in rows))]
    return rows


async def fetch_catalog():
    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=12)) as client:
        async with client.get(SITE+"/api/products") as response:
            response.raise_for_status()
            return await response.json()


def panel(rows, mode):
    card = branded_card()
    card.add_item(discord.ui.TextDisplay("## " + TITLES[mode]))
    for key, text in rows:
        card.add_item(discord.ui.Separator())
        block = discord.ui.TextDisplay(text)
        if key in ("rust", "robrun"):
            block = discord.ui.Section(block, accessory=discord.ui.Thumbnail(
                SITE+"/img/fast-avatar-"+key+".webp"))
        card.add_item(block)
    card.add_item(discord.ui.Separator())
    card.add_item(discord.ui.ActionRow(
        discord.ui.Button(label="Магазин", emoji="🛒", url=SITE+"/#products"),
        StartTicketButton(),
        discord.ui.Button(label="Поддержка на сайте", emoji="🌐", url=SITE+"/profile#tickets")))
    view = discord.ui.LayoutView(timeout=None)
    view.add_item(card)
    return view


async def publish(channel, message_id, rows, bot_id, mode):
    params = dict(view=panel(rows, mode),
                  allowed_mentions=discord.AllowedMentions.none())
    with closing(discord.File(ASSETS / "crest.png")) as banner:
        if not message_id:
            return await channel.send(files=[banner], **params)
        try:
            msg = await channel.fetch_message(message_id)
        except discord.NotFound as exc:
            if exc.code == 10008:
                raise LookupError("Панель удалена") from exc
            raise
        if msg.author.id != bot_id:
            raise ValueError("Сообщение принадлежит другому боту.")
        return await msg.edit(content=None, embeds=[], attachments=[banner], **params)


class ProductPanel(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        self.targets = {}
        for guild, saved in load_json(STATE, {}).items():
            # Keep existing combined messages working until a separate status channel is set.
            if "channel" in saved:
                saved = {"prices": saved, "combined": True}
            self.targets[guild] = saved
        self.last = {}
        self.lock = asyncio.Lock()

    async def cog_load(self):
        self.refresh.start()

    def cog_unload(self):
        self.refresh.cancel()

    @app_commands.command(name="прайс", description="Показать все тарифы с сайта в этом канале")
    @app_commands.guild_only()
    async def configure(self, interaction: discord.Interaction):
        await self.bind(interaction, "prices")

    @app_commands.command(name="статусы", description="Показать статусы всех товаров с сайта в этом канале")
    @app_commands.guild_only()
    async def statuses(self, interaction: discord.Interaction):
        await self.bind(interaction, "statuses")

    @app_commands.command(name="апдейты", description="Публиковать новые записи «Что нового» с сайта в этом канале")
    @app_commands.guild_only()
    async def updates(self, interaction: discord.Interaction):
        if not is_admin(interaction.user):
            return await interaction.response.send_message("Недостаточно прав.", ephemeral=True)
        await interaction.response.defer(ephemeral=True)
        guild = str(interaction.guild_id)
        async with self.lock:
            settings = self.targets.get(guild, {})
            if any(settings.get(k, {}).get("channel") == interaction.channel_id for k in COMMANDS):
                return await interaction.followup.send("Выберите отдельный канал для обновлений.", ephemeral=True)
            saved = settings.get("updates")
            try:
                seen = saved["seen"] if saved else entries(await fetch_catalog())
                if not seen:
                    raise ValueError("Empty catalog")
                updated = dict(settings, updates=dict(channel=interaction.channel_id, seen=seen))
                save_json(STATE, {**self.targets, guild: updated})
                self.targets[guild] = updated
            except Exception:
                log.exception("Failed to configure updates")
                return await interaction.followup.send("Не удалось настроить обновления. Проверьте доступ к сайту и запись в data.", ephemeral=True)
        await interaction.followup.send(
            f"Новые записи «Что нового» будут появляться в <#{interaction.channel_id}>. Старые записи не публикую.",
            ephemeral=True)

    async def post_updates(self, guild, target, data):
        current = entries(data)
        if not current:
            return
        seen = target["seen"]
        for keys, title, notes in changes(data, seen, current):
            channel = self.bot.get_channel(target["channel"]) or await self.bot.fetch_channel(target["channel"])
            if str(channel.guild.id) != guild:
                return
            await announce(channel, title, notes)
            for key in keys:
                seen[key] = current[key]
            save_json(STATE, self.targets)
        if seen != current:
            target["seen"] = current
            save_json(STATE, self.targets)

    async def bind(self, interaction, mode):
        if not is_admin(interaction.user):
            return await interaction.response.send_message("Недостаточно прав.", ephemeral=True)
        await interaction.response.defer(ephemeral=True)
        async def reply(text):
            await interaction.followup.send(text, ephemeral=True)
        guild = str(interaction.guild_id)
        async with self.lock:
            settings = self.targets.get(guild, {})
            if settings.get("updates", {}).get("channel") == interaction.channel_id:
                return await reply("Здесь настроены апдейты. Выберите другой канал.")
            other = "prices" if mode == "statuses" else "statuses"
            if settings.get(other, {}).get("channel") == interaction.channel_id:
                return await reply(f"Здесь уже настроена команда {COMMANDS[other]}. Вызовите {COMMANDS[mode]} в другом канале.")
            old = settings.get(mode)
            if old and old["channel"] != interaction.channel_id:
                try:
                    previous = self.bot.get_channel(old["channel"]) or await self.bot.fetch_channel(old["channel"])
                    await previous.fetch_message(old["message"])
                except discord.NotFound:
                    old = None
                except discord.HTTPException:
                    return await reply("Не могу проверить старую панель. Проверьте доступ к каналу <#%s>." % old["channel"])
                else:
                    return await reply(f"Панель уже есть в <#{old['channel']}>. Для переноса удалите старое сообщение и повторите {COMMANDS[mode]} здесь.")
            try:
                rows = catalog(await fetch_catalog(), mode)
            except ValueError:
                log.exception("Invalid catalog")
                return await reply("Проверьте данные каталога на сайте и размер сообщения (до 3800 знаков).")
            except Exception:
                log.exception("Catalog fetch failed")
                return await reply("Не удалось получить каталог с сайта. Повторите команду через минуту.")
            try:
                mid = old["message"] if old else None
                try:
                    msg = await publish(interaction.channel, mid, rows, self.bot.user.id, mode)
                except LookupError:
                    mid = None
                    msg = await publish(interaction.channel, None, rows, self.bot.user.id, mode)
            except discord.Forbidden:
                return await reply("Разрешите боту видеть канал, читать историю, отправлять сообщения и прикреплять файлы.")
            except discord.HTTPException as exc:
                log.exception("Discord rejected product panel")
                return await reply(f"Discord отклонил сообщение. Код ошибки {exc.code}.")
            except OSError:
                return await reply("Не удалось прочитать баннер. Проверьте assets/crest.png.")
            except ValueError as exc:
                return await reply(str(exc))
            settings[mode] = dict(channel=interaction.channel_id, message=msg.id)
            settings.pop("combined", None)
            self.targets[guild] = settings
            self.last[guild, mode] = (mode, rows)
            try:
                save_json(STATE, self.targets)
            except OSError:
                return await reply("Панель опубликована, но привязка не сохранена. Проверьте права записи в папку data.")
        hint = "" if other in settings else f" В другом канале вызовите {COMMANDS[other]}."
        await reply(f"{TITLES[mode]} · {msg.jump_url}\nПроверяю сайт каждые 20 секунд.{hint}")

    @tasks.loop(seconds=20)
    async def refresh(self):
        if not self.targets:
            return
        async with self.lock:
            try:
                data = await fetch_catalog()
            except Exception:
                log.exception("Catalog unavailable; retaining previous panels")
                return
            for guild, settings in self.targets.items():
                for kind in COMMANDS:
                    target = settings.get(kind)
                    if not target:
                        continue
                    mode = "combined" if settings.get("combined") and kind == "prices" else kind
                    try:
                        rows = catalog(data, mode)
                        if self.last.get((guild, kind)) == (mode, rows):
                            continue
                        channel = self.bot.get_channel(target["channel"]) or await self.bot.fetch_channel(target["channel"])
                        if str(channel.guild.id) != guild:
                            continue
                        await publish(channel, target["message"], rows, self.bot.user.id, mode)
                        self.last[guild, kind] = (mode, rows)
                    except Exception:
                        log.exception("Could not refresh %s for guild %s", kind, guild)
                if "updates" in settings:
                    try:
                        await self.post_updates(guild, settings["updates"], data)
                    except Exception:
                        log.exception("Could not post updates for guild %s", guild)

    @refresh.before_loop
    async def wait(self):
        await self.bot.wait_until_ready()


async def setup(bot):
    await bot.add_cog(ProductPanel(bot))
