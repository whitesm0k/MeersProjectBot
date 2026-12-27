"""Read-only Discord voice-channel counters for each configured guild."""
import asyncio
import logging
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import discord
from discord import app_commands
from discord.ext import commands, tasks

from config import SERVER_STATS_TIMEZONE
from services.permissions import is_admin
from services.storage import load_json, save_json

log = logging.getLogger(__name__)
STATE_FILE = "server_stats.json"
KEYS = ("members", "online", "voice", "date")


def stats_timezone():
    try:
        return ZoneInfo(SERVER_STATS_TIMEZONE)
    except (ZoneInfoNotFoundError, ValueError):
        log.warning("Не удалось загрузить SERVER_STATS_TIMEZONE=%s; используется UTC+3.",
                    SERVER_STATS_TIMEZONE)
        return timezone(timedelta(hours=3))


def number(value: int | None) -> str:
    return f"{value:,}" if value is not None else "—"


def channel_names(*, members: int | None, online: int | None,
                  voice: int, date: datetime) -> dict[str, str]:
    return {
        "members": f"│ 👤・members: {number(members)}",
        "online": f"│ 🌐・online: {number(online)}",
        "voice": f"│ 🔊・voice: {number(voice)}",
        "date": f"│ 📅・{date:%d/%m/%Y}",
    }


def voice_count(guild: discord.Guild) -> int:
    # The public voice_states property also counts users not in the member cache.
    # Union the IDs to avoid counting any member twice during a channel move.
    connected = set()
    for channel in (*guild.voice_channels, *guild.stage_channels):
        connected.update(channel.voice_states)
    return len(connected)


class ServerStats(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        data = load_json(STATE_FILE, {})
        self.settings = data if isinstance(data, dict) else {}
        self.lock = asyncio.Lock()
        self.timezone = stats_timezone()

    async def cog_load(self):
        self.update_stats.start()

    def cog_unload(self):
        self.update_stats.cancel()

    async def collect(self, guild: discord.Guild) -> dict[str, str]:
        members = guild.member_count
        online = None
        try:
            fresh = await self.bot.fetch_guild(guild.id, with_counts=True)
            # Discord supplies approximate presence counts without Presence Intent.
            online = fresh.approximate_presence_count
            if members is None:
                members = fresh.approximate_member_count
        except discord.HTTPException:
            log.warning("Не удалось получить онлайн сервера %s.", guild.id, exc_info=True)
        return channel_names(
            members=members, online=online, voice=voice_count(guild),
            date=datetime.now(self.timezone),
        )

    async def refresh_guild(self, guild: discord.Guild, cfg: dict) -> list[str]:
        """Rename configured counters only when their displayed value changes."""
        names = await self.collect(guild)
        failed = []
        for key in KEYS:
            channel_id = cfg.get(key)
            if not isinstance(channel_id, int):
                failed.append(key)
                continue
            channel = guild.get_channel(channel_id)
            if not isinstance(channel, discord.VoiceChannel):
                failed.append(key)
                continue
            if channel.name == names[key]:
                continue
            try:
                await channel.edit(name=names[key], reason="MeersProject: обновление статистики")
            except discord.HTTPException:
                failed.append(key)
                log.warning("Не удалось обновить счётчик %s в сервере %s.",
                            key, guild.id, exc_info=True)
        return failed

    @tasks.loop(minutes=10)
    async def update_stats(self):
        async with self.lock:
            if not self.bot.is_ready():
                return
            for guild_key, cfg in list(self.settings.items()):
                if not str(guild_key).isdecimal() or not isinstance(cfg, dict):
                    continue
                guild = self.bot.get_guild(int(guild_key))
                if guild is None or guild.unavailable:
                    continue
                try:
                    failed = await self.refresh_guild(guild, cfg)
                    if failed:
                        log.warning("Счётчики сервера %s требуют проверки: %s.",
                                    guild.id, ", ".join(failed))
                except Exception:
                    log.exception("Ошибка обновления статистики сервера %s.", guild.id)

    @update_stats.before_loop
    async def before_update_stats(self):
        await self.bot.wait_until_ready()

    @app_commands.command(name="setup_server_stats", description="Настроить четыре голосовых канала со статистикой сервера")
    @app_commands.guild_only()
    @app_commands.describe(
        members="Голосовой канал: число участников",
        online="Голосовой канал: текущий онлайн",
        voice="Голосовой канал: участники в голосовых",
        date="Голосовой канал: текущая дата",
    )
    async def setup_server_stats(
        self, interaction: discord.Interaction,
        members: discord.VoiceChannel, online: discord.VoiceChannel,
        voice: discord.VoiceChannel, date: discord.VoiceChannel,
    ):
        if not is_admin(interaction.user) or interaction.guild is None:
            return await interaction.response.send_message("Недостаточно прав.", ephemeral=True)
        guild = interaction.guild
        channels = (members, online, voice, date)
        if len({ch.id for ch in channels}) != 4 or any(ch.guild.id != guild.id for ch in channels):
            return await interaction.response.send_message(
                "Выберите четыре разных голосовых канала этого сервера.", ephemeral=True)
        me = guild.me
        if me is None or any(not ch.permissions_for(me).manage_channels or
                             not ch.permissions_for(me).view_channel for ch in channels):
            return await interaction.response.send_message(
                "Боту нужны права «Просматривать канал» и «Управлять каналами» во всех четырёх каналах.",
                ephemeral=True)
        cfg = dict(zip(KEYS, (ch.id for ch in channels)))
        await interaction.response.defer(ephemeral=True, thinking=True)
        async with self.lock:
            previous = self.settings.get(str(guild.id))
            self.settings[str(guild.id)] = cfg
            try:
                save_json(STATE_FILE, self.settings)
            except OSError:
                if previous is None:
                    self.settings.pop(str(guild.id), None)
                else:
                    self.settings[str(guild.id)] = previous
                log.exception("Не удалось сохранить конфигурацию статистики.")
                return await interaction.followup.send(
                    "Не удалось сохранить конфигурацию. Проверьте доступ к папке data.",
                    ephemeral=True)
            failed = await self.refresh_guild(guild, cfg)

        message = "✅ Статистика настроена. Названия обновляются автоматически каждые 10 минут."
        if failed:
            message += "\nНе удалось переименовать: " + ", ".join(failed) + ". Проверьте права и выбранные каналы."
        if any(ch.permissions_for(guild.default_role).connect for ch in channels):
            message += "\n🔒 Чтобы закрыть вход, запретите @everyone право «Подключаться» в этих каналах."
        await interaction.followup.send(message, ephemeral=True)

    @app_commands.command(name="disable_server_stats", description="Остановить автоматическое обновление счётчиков сервера")
    @app_commands.guild_only()
    async def disable_server_stats(self, interaction: discord.Interaction):
        if not is_admin(interaction.user) or interaction.guild is None:
            return await interaction.response.send_message("Недостаточно прав.", ephemeral=True)
        await interaction.response.defer(ephemeral=True)
        async with self.lock:
            key = str(interaction.guild.id)
            previous = self.settings.pop(key, None)
            if previous is None:
                return await interaction.followup.send("Статистика не настроена.", ephemeral=True)
            try:
                save_json(STATE_FILE, self.settings)
            except OSError:
                self.settings[key] = previous
                log.exception("Не удалось сохранить отключение статистики.")
                return await interaction.followup.send("Не удалось сохранить настройки.", ephemeral=True)
        await interaction.followup.send(
            "✅ Автообновление остановлено. Каналы не удалены.", ephemeral=True)


async def setup(bot):
    await bot.add_cog(ServerStats(bot))
