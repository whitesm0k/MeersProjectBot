"""Standalone website announcement using the shared MeersProject banner."""
from contextlib import closing

import discord
from discord import app_commands
from discord.ext import commands

from services.panels import ASSETS, branded_card
from services.permissions import is_admin

SITE = "https://meersproject.xyz"


def website_view():
    card = branded_card()
    card.add_item(discord.ui.TextDisplay(f"## MeersProject.exe — [Сайт]({SITE}/)"))
    card.add_item(discord.ui.TextDisplay(
        "На сайте можно сравнить тарифы **Rust** и **RobRun**, проверить статус "
        "продуктов и оформить подписку через свой аккаунт Discord."
    ))
    card.add_item(discord.ui.Separator())
    card.add_item(discord.ui.TextDisplay(
        "### Личный кабинет\n"
        "Управляйте подписками, пополняйте баланс и открывайте инструкции к покупкам. "
        "Если нужна помощь, создайте обращение в разделе **Поддержка**."
    ))
    card.add_item(discord.ui.Separator())
    card.add_item(discord.ui.ActionRow(
        discord.ui.Button(label="Перейти на сайт", emoji="🌐", url=SITE+"/"),
        discord.ui.Button(label="Каталог", emoji="🛒", url=SITE+"/#products"),
    ))
    card.add_item(discord.ui.ActionRow(
        discord.ui.Button(label="Личный кабинет", emoji="👤", url=SITE+"/profile"),
        discord.ui.Button(label="Поддержка", emoji="🎫", url=SITE+"/profile#tickets"),
    ))
    return discord.ui.LayoutView(timeout=None).add_item(card)


class Website(commands.Cog):
    @app_commands.command(name="setup_site", description="Опубликовать панель сайта MeersProject в текущем канале")
    @app_commands.guild_only()
    async def setup_site(self, interaction: discord.Interaction):
        if not is_admin(interaction.user):
            return await interaction.response.send_message("Недостаточно прав.", ephemeral=True)
        await interaction.response.defer(ephemeral=True)
        try:
            with closing(discord.File(ASSETS / "crest.png")) as banner:
                message = await interaction.channel.send(
                    view=website_view(), files=[banner], allowed_mentions=discord.AllowedMentions.none()
                )
        except discord.Forbidden:
            return await interaction.followup.send(
                "Разрешите боту отправлять сообщения и прикреплять файлы в этом канале.", ephemeral=True)
        except (OSError, discord.HTTPException):
            return await interaction.followup.send(
                "Не удалось отправить панель. Проверьте assets/crest.png и подключение к Discord.", ephemeral=True)
        await interaction.followup.send("Панель сайта опубликована. "+message.jump_url, ephemeral=True)


async def setup(bot):
    await bot.add_cog(Website())
