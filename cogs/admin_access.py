"""Answer short-lived admin login challenges only for the configured Discord guild."""
import asyncio
import logging
import os
from urllib.parse import urlsplit

import aiohttp
import discord
from discord.ext import commands, tasks


def founder_ids(name):
    raw = os.getenv(name, "").strip()
    values = [value.strip() for value in raw.split(",")]
    if not all(value.isascii() and value.isdecimal() and not value.startswith("0")
               and 17 <= len(value) <= 20 and int(value) < 2**64 for value in values):
        logging.error("Проверьте %s. Доступ к панели владельцев закрыт.", name)
        return set()
    return {int(value) for value in values}


async def check_member(bot, guild_id, discord_id, founders, founder_roles):
    if discord_id not in founders or not founder_roles:
        return "denied"
    guild = bot.get_guild(guild_id)
    if not guild:
        return "unavailable"
    try:
        member = await guild.fetch_member(discord_id)
    except discord.NotFound:
        return "denied"
    if member.id != discord_id or member.bot or member.pending:
        return "denied"
    if any(not role.is_default() and role.id in founder_roles for role in member.roles):
        return "allowed"
    return "denied"


class AdminAccess(commands.Cog):
    def __init__(self, bot):
        self.bot = bot

    @commands.Cog.listener()
    async def on_ready(self):
        if self.worker.is_running():
            return
        base = os.getenv("MEERS_SITE_URL", "").strip().rstrip("/")
        token = os.getenv("ADMIN_BRIDGE_TOKEN", "").strip()
        guild = os.getenv("DISCORD_GUILD_ID", "").strip()
        url = urlsplit(base)
        if (len(token) < 32 or token == os.getenv("REVIEW_BRIDGE_TOKEN") or not guild.isdigit()
                or not url.hostname or url.username or url.query or url.fragment
                or (url.scheme != "https" and not (url.scheme == "http" and url.hostname == "127.0.0.1"))):
            logging.error("Проверка ролей сайта отключена. Проверьте ADMIN_BRIDGE_TOKEN, DISCORD_GUILD_ID и MEERS_SITE_URL.")
            return
        self.founders = founder_ids("FOUNDER_IDS")
        self.founder_roles = founder_ids("FOUNDER_ROLE_IDS")
        self.guild_id = int(guild)
        self.endpoint = base + "/api/bridge/founder/check"
        self.headers = {"X-Discord-Guild": guild, "X-Admin-Bridge-Token": token}
        self.worker.start()

    def cog_unload(self):
        self.worker.cancel()

    async def handle(self, session):
        async with session.get(self.endpoint, allow_redirects=False) as response:
            if response.status != 200:
                raise RuntimeError(f"Role request HTTP {response.status}")
            job = await response.json()
        if not job:
            return
        try:
            result = await asyncio.wait_for(check_member(
                self.bot, self.guild_id, int(job["discordId"]), self.founders, self.founder_roles), timeout=7)
        except (discord.HTTPException, asyncio.TimeoutError):
            result = "unavailable"
        payload = dict(id=job["id"], discordId=job["discordId"], result=result)
        async with session.post(self.endpoint, json=payload, allow_redirects=False) as response:
            if response.status not in (200, 409):
                raise RuntimeError(f"Role response HTTP {response.status}")

    @tasks.loop(count=1)
    async def worker(self):
        timeout = aiohttp.ClientTimeout(total=28)
        async with aiohttp.ClientSession(headers=self.headers, timeout=timeout) as session:
            while not self.bot.is_closed():
                try:
                    await self.handle(session)
                except Exception:
                    logging.exception("Ошибка связи с сайтом при проверке ролей. Повтор через 5 секунд.")
                    await asyncio.sleep(5)


async def setup(bot):
    await bot.add_cog(AdminAccess(bot))
