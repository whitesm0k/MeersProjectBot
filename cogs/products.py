"""One persistent Components V2 catalog panel per Discord server."""
import asyncio
from contextlib import closing
import logging
import math
import aiohttp
import discord
from discord import app_commands
from discord.ext import commands, tasks
from services.panels import branded_card, ASSETS
from services.permissions import is_admin
from services.storage import load_json, save_json

SITE = "https://meersproject.xyz"
STATE = "product_panels.json"
log = logging.getLogger(__name__)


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


def catalog(data):
    products = {p["id"]: p for p in data["products"]}
    rows = []
    for key, title in (("robrun", "RobRun"), ("rust", "Rust")):
        if key not in products:
            continue
        product = products[key]
        rows.append((key, f"### {title}\n{status(product)}"))
        if key != "rust":
            continue
        variants = {v["devblog"]: v for v in product["variants"]}
        for name in ("Alkad", "Devblog"):
            if name not in product["devblogs"]:
                continue
            variant = variants[name]
            lines = [f"### Rust · {name}"]
            if variant.get("status") and variant["status"] != product["status"]:
                lines.append(status(variant))
            for plan in variant["plans"]:
                price = plan["price"]
                if type(price) not in (int, float) or not math.isfinite(price) or price < 0:
                    raise ValueError("Invalid price")
                amount = f"{price:,}".replace(",", " ").replace(".", ",")
                lines.append(f"{clean(plan['label'])}　—　**{amount} ₽**")
            rows.append((name, "\n".join(lines) if len(lines)>1 else lines[0]+"\nНет доступных тарифов"))
    if not rows or sum(len(text) for _, text in rows) > 3800:
        raise ValueError("Invalid catalog size")
    return rows


async def fetch_catalog():
    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=12)) as client:
        async with client.get(SITE+"/api/products") as response:
            response.raise_for_status()
            return catalog(await response.json())


def panel(rows, guild_id, support_id):
    card = branded_card()
    card.add_item(discord.ui.TextDisplay("## Статусы и цены"))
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
        discord.ui.Button(label="Поддержка Discord", emoji="🎫",
                          url=f"https://discord.com/channels/{guild_id}/{support_id}"),
        discord.ui.Button(label="Поддержка на сайте", emoji="🌐", url=SITE+"/profile#tickets")))
    view = discord.ui.LayoutView(timeout=None)
    view.add_item(card)
    return view


async def publish(channel, message_id, rows, support_id, bot_id):
    params = dict(view=panel(rows, channel.guild.id, support_id),
                  allowed_mentions=discord.AllowedMentions.none())
    with closing(discord.File(ASSETS / "crest.png")) as banner:
        if not message_id:
            return await channel.send(files=[banner], **params)
        msg = await channel.fetch_message(message_id)
        if msg.author.id != bot_id:
            raise ValueError("Сообщение принадлежит другому боту.")
        return await msg.edit(content=None, embeds=[], attachments=[banner], **params)


class ProductPanel(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        self.targets = load_json(STATE, {})
        self.last = {}
        self.lock = asyncio.Lock()

    async def cog_load(self):
        self.refresh.start()

    def cog_unload(self):
        self.refresh.cancel()

    @app_commands.command(name="setup_products", description="Подключить статусы и цены сайта к сообщению в этом канале")
    @app_commands.guild_only()
    @app_commands.describe(support="Канал поддержки Discord", message_id="ID старой панели этого бота в текущем канале")
    async def configure(self, interaction: discord.Interaction, support: discord.TextChannel, message_id: str = ""):
        if not is_admin(interaction.user):
            return await interaction.response.send_message("Недостаточно прав.", ephemeral=True)
        await interaction.response.defer(ephemeral=True)
        guild = str(interaction.guild_id)
        async with self.lock:
            old = self.targets.get(guild)
            if message_id and not (message_id.isascii() and message_id.isdigit() and 15 <= len(message_id) <= 20):
                return await interaction.followup.send("Укажите числовой ID сообщения.", ephemeral=True)
            if old and not message_id and old["channel"] != interaction.channel_id:
                return await interaction.followup.send("Панель уже есть в другом канале. Для переноса укажите ID сообщения в этом канале.", ephemeral=True)
            mid = int(message_id) if message_id else (old or {}).get("message")
            try:
                rows = await fetch_catalog()
                msg = await publish(interaction.channel, mid, rows, support.id, self.bot.user.id)
                self.targets[guild] = dict(channel=interaction.channel_id, message=msg.id, support=support.id)
                save_json(STATE, self.targets)
                self.last[guild] = rows
            except Exception:
                log.exception("Could not configure product panel")
                return await interaction.followup.send("Не удалось подключить панель. Проверьте сайт, ID сообщения и права бота в канале.", ephemeral=True)
        await interaction.followup.send("Панель подключена. Проверка каждую минуту. "+msg.jump_url, ephemeral=True)

    @tasks.loop(seconds=60)
    async def refresh(self):
        if not self.targets:
            return
        async with self.lock:
            try:
                rows = await fetch_catalog()
            except Exception:
                log.exception("Catalog unavailable; retaining previous prices")
                return
            for guild, target in self.targets.items():
                if self.last.get(guild) == rows:
                    continue
                try:
                    channel = self.bot.get_channel(target["channel"]) or await self.bot.fetch_channel(target["channel"])
                    if str(channel.guild.id) != guild:
                        continue
                    await publish(channel, target["message"], rows, target["support"], self.bot.user.id)
                    self.last[guild] = rows
                except Exception:
                    log.exception("Could not refresh panel for guild %s", guild)

    @refresh.before_loop
    async def wait(self):
        await self.bot.wait_until_ready()


async def setup(bot):
    await bot.add_cog(ProductPanel(bot))

