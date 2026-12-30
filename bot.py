import os
from pathlib import Path

if __name__ == "__main__":
    os.chdir(Path(__file__).resolve().parent)

import logging
import re
import discord
from discord.ext import commands
from config import TOKEN, ROLE_UNVERIFIED_ID, ROLE_VERIFIED_ID, SPAM_LIMIT_PER_WINDOW, SPAM_WINDOW_SECONDS, OWNER_USER_IDS, OWNER_MENTION_TIMEOUT_SECONDS
from cogs.rust_workshop import PanelView as RustPanelView, ReviewView as RustReviewView
from cogs.tickets import TicketPanelView, TicketControls, PartnershipPanelView, SubscriptionView
from cogs.reviews import ReviewPanel
from cogs.vacancies import VacancyPanelView
from cogs.reports import ReportPanelView, ReportVerifyView
from cogs.verification import VerificationPanelView
from security.antispam import SpamGuard
from security.webhook_guard import WebhookGuard
from security.audit_guard import AuditGuard
from services.moderation import apply_timeout
from services.logs import send_security_alert

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] [%(name)s] %(message)s",
    handlers=[logging.FileHandler("bot.log", encoding="utf-8"), logging.StreamHandler()]
)
log = logging.getLogger("meersproject")

def make_catalog(client):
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


    return ProductPanel(client)


class MeersBot(commands.Bot):
    def __init__(self):
        intents = discord.Intents.default()
        intents.guilds = True
        intents.members = True
        intents.message_content = True
        intents.moderation = True
        intents.webhooks = True
        super().__init__(command_prefix="!", intents=intents)
        self.spam_guard = SpamGuard()
        self.webhook_guard = WebhookGuard(self)
        self.audit_guard = AuditGuard(self)

    async def setup_hook(self):
        log.info("Meers recovery R1: start")
        for extension in (
            "cogs.tickets",
            "cogs.vacancies",
            "cogs.reports",
            "cogs.verification",
            "cogs.security_events",
            "cogs.welcome",
            "cogs.reviews",
            "cogs.rust_workshop",
            "cogs.website",
        ):
            await self.load_extension(extension)

        try:
            await self.add_cog(make_catalog(self))
            log.info("Catalog recovery R1: OK")
        except Exception:
            log.exception("Каталог отключён. Продолжаю запуск остальных команд.")

        # Persistent views: their buttons remain active after restart.
        self.add_view(TicketPanelView())
        self.add_view(TicketControls())
        self.add_view(VacancyPanelView())
        self.add_view(ReportPanelView())
        self.add_view(ReportVerifyView())
        self.add_view(PartnershipPanelView())
        self.add_view(SubscriptionView("Rust"))
        self.add_view(ReviewPanel())
        self.add_view(RustPanelView())
        self.add_view(RustReviewView())
        if ROLE_VERIFIED_ID:
            self.add_view(VerificationPanelView())

        synced = await self.tree.sync()
        log.info("Синхронизировано slash-команд: %s", len(synced))

bot = MeersBot()

@bot.event
async def on_ready():
    log.info("Бот онлайн: %s (%s)", bot.user, bot.user.id if bot.user else "?")
    log.info("Anti-spam активен: %s сообщений / %s сек.; администраторы исключены", SPAM_LIMIT_PER_WINDOW, SPAM_WINDOW_SECONDS)
    for guild in bot.guilds:
        me = guild.me
        if not me:
            log.warning("Нет данных о правах бота на сервере %s", guild.id)
            continue
        permissions = me.guild_permissions
        for name in ("manage_messages", "manage_webhooks", "moderate_members", "view_audit_log", "send_messages"):
            if not getattr(permissions, name):
                log.warning("Сервер %s: отсутствует разрешение %s", guild.id, name)
        if not permissions.moderate_members:
            log.warning("Сервер %s: тайм-ауты не будут работать", guild.id)
    if not bot.intents.message_content or not bot.intents.members:
        log.error("Message Content и Server Members intents обязательны")

@bot.event
async def on_message(message: discord.Message):
    if message.guild and message.webhook_id:
        try:
            await bot.webhook_guard.check(message)
        except Exception:
            log.exception("Ошибка Webhook Anti-Raid в канале %s", message.channel.id)
        return
    if message.guild and not message.author.bot and not message.webhook_id:
        member = message.author
        if isinstance(member, discord.Member) and not bot.spam_guard.is_exempt(member):
            try:
                # Check explicit user-mention tokens, not role/everyone pings.
                # A reply may automatically ping the message author; ignore exactly
                # that one implicit reply mention, while still catching any extra ping.
                protected_ids = set(OWNER_USER_IDS)
                protected_ids.add(message.guild.owner_id)
                explicit_mention_ids = [
                    int(user_id)
                    for user_id in re.findall(r'<@!?(\d+)>', message.content)
                ]
                if message.reference and message.reference.message_id:
                    replied_message = message.reference.resolved
                    if replied_message is None and message.reference.channel_id == message.channel.id:
                        try:
                            replied_message = await message.channel.fetch_message(message.reference.message_id)
                        except (discord.NotFound, discord.Forbidden, discord.HTTPException):
                            replied_message = None
                    replied_author = getattr(replied_message, 'author', None)
                    replied_author_id = getattr(replied_author, 'id', None)
                    if replied_author_id in protected_ids and replied_author_id in explicit_mention_ids:
                        explicit_mention_ids.remove(replied_author_id)
                targeted = protected_ids & set(explicit_mention_ids)
                if targeted:
                    reason = "Упоминание владельца сервера: " + ", ".join(str(i) for i in sorted(targeted))
                    timed_out = await apply_timeout(member, OWNER_MENTION_TIMEOUT_SECONDS, reason, bot)
                    try:
                        await message.delete()
                    except (discord.Forbidden, discord.NotFound, discord.HTTPException) as exc:
                        log.warning("Не удалось удалить сообщение с упоминанием владельца: %s", exc)
                    embed = discord.Embed(
                        title="Упоминание владельца сервера",
                        description=f"Участник: {member.mention} (`{member.id}`)\nКанал: {message.channel.mention}\nТайм-аут на 1 час: {'выдан' if timed_out else 'НЕ выдан (проверьте права)'}",
                        color=discord.Color.red(), timestamp=discord.utils.utcnow()
                    )
                    await send_security_alert(bot, message.guild, embed=embed)
                    return
                detected, reason = bot.spam_guard.check(message)
                if detected:
                    await bot.spam_guard.handle(message, reason, bot)
                    return
            except Exception:
                log.exception("Ошибка проверки Anti-spam в канале %s", message.channel.id)
    await bot.process_commands(message)

@bot.event
async def on_member_join(member: discord.Member):
    await bot.audit_guard.record_join(member)

@bot.event
async def on_member_remove(member: discord.Member):
    from services.logs import send_mod_log
    embed = discord.Embed(
        title="Участник покинул сервер",
        description=f"{member.mention} (`{member.id}`)",
        color=discord.Color.dark_grey(),
        timestamp=discord.utils.utcnow()
    )
    await send_mod_log(bot, embed=embed)

@bot.event
async def on_guild_channel_create(channel: discord.abc.GuildChannel):
    await bot.audit_guard.record_channel_create(channel)

@bot.event
async def on_guild_role_create(role: discord.Role):
    await bot.audit_guard.record_role_create(role)

@bot.event
async def on_webhooks_update(channel: discord.abc.GuildChannel):
    await bot.audit_guard.inspect_webhooks(channel)

@bot.tree.error
async def on_app_command_error(interaction: discord.Interaction, error: discord.app_commands.AppCommandError):
    from services.permissions import is_admin
    message = "Произошла ошибка при выполнении команды."
    if isinstance(error, discord.app_commands.CheckFailure):
        message = "Недостаточно прав для этой команды."
    log.error("Ошибка slash-команды: %s", error, exc_info=(type(error), error, error.__traceback__))
    try:
        if interaction.response.is_done():
            await interaction.followup.send(message, ephemeral=True)
        else:
            await interaction.response.send_message(message, ephemeral=True)
    except discord.HTTPException:
        pass

if __name__ == "__main__":
    if not TOKEN:
        raise RuntimeError("BOT_TOKEN не найден. Создайте .env на основе bot.env.example")
    from services import review_bridge
    if review_bridge.enabled():
        review_bridge.validate()
    bot.run(TOKEN)
