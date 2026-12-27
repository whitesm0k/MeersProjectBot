import os
from pathlib import Path

if __name__ == "__main__":
    os.chdir(Path(__file__).resolve().parent)

import logging
import re
import discord
from discord.ext import commands
from config import (
    TOKEN, DISCORD_GUILD_ID, ROLE_UNVERIFIED_ID, ROLE_VERIFIED_ID,
    SPAM_LIMIT_PER_WINDOW, SPAM_WINDOW_SECONDS, OWNER_USER_IDS, OWNER_MENTION_TIMEOUT_SECONDS,
)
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

if __name__ == "__main__":
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] [%(name)s] %(message)s",
        handlers=[logging.FileHandler("bot.log", encoding="utf-8"), logging.StreamHandler()]
    )
log = logging.getLogger("meersproject")

class MeersBot(commands.Bot):
    def __init__(self):
        intents = discord.Intents.default()
        intents.guilds = True
        intents.members = True
        intents.voice_states = True
        intents.message_content = True
        intents.moderation = True
        intents.webhooks = True
        super().__init__(command_prefix="!", intents=intents)
        self.spam_guard = SpamGuard()
        self.webhook_guard = WebhookGuard(self)
        self.audit_guard = AuditGuard(self)
        self._guild_sync_started = False

    async def setup_hook(self):
        for extension in (
            "cogs.tickets",
            "cogs.prices",
            "cogs.server_stats",
            "cogs.vacancies",
            "cogs.reports",
            "cogs.verification",
            "cogs.security_events",
            "cogs.welcome",
            "cogs.reviews",
            "cogs.rust_workshop",
        ):
            await self.load_extension(extension)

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

        try:
            synced = await self.tree.sync()
        except discord.HTTPException:
            log.exception("Не удалось синхронизировать глобальные slash-команды")
        else:
            log.info("Глобальные команды (%s) приложения %s: %s", len(synced),
                     self.application_id, ", ".join(f"/{cmd.name}" for cmd in synced))

    async def sync_panel_commands(self):
        # The guild cache is available at READY, which can fire again on reconnect.
        if self._guild_sync_started:
            return
        if DISCORD_GUILD_ID:
            guild = next((g for g in self.guilds if str(g.id) == DISCORD_GUILD_ID), None)
            if guild is None:
                log.warning("Бот не нашёл сервер из DISCORD_GUILD_ID. Проверьте ID и приглашение бота.")
                return
        elif len(self.guilds) == 1:
            guild = self.guilds[0]
        else:
            log.info("Для регистрации панелей на конкретном сервере укажите DISCORD_GUILD_ID.")
            return

        self._guild_sync_started = True
        registered = []
        for cog_name in ("Prices", "ServerStats"):
            for command in self.get_cog(cog_name).get_app_commands():
                # A guild-wide bulk sync would delete unrelated guild commands.
                payload = command.to_dict(self.tree)
                for field in ("contexts", "integration_types", "dm_permission"):
                    payload.pop(field, None)
                try:
                    result = await self.http.upsert_guild_command(
                        self.application_id, guild.id, payload=payload)
                except discord.Forbidden:
                    log.exception("Сервер %s отклонил /%s. Проверьте доступ applications.commands.",
                                  guild.id, command.name)
                    return
                except discord.HTTPException:
                    log.exception("Сервер %s не принял /%s", guild.id, command.name)
                    continue
                self.tree.add_command(command, guild=guild, override=True)
                registered.append("/" + result["name"])
        log.info("Сервер %s подтвердил команды (%s): %s",
                 guild.id, len(registered), ", ".join(registered))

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
    await bot.sync_panel_commands()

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
    bot.run(TOKEN)
