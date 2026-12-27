"""Admin commands for independent RobRun and Rust price/status messages."""
import discord
from discord import app_commands
from discord.ext import commands

from services.permissions import is_admin
from services.product_catalog import PRODUCTS, send_product_panel, send_status_panel


class Prices(commands.Cog):
    def __init__(self, bot):
        self.bot = bot

    async def publish(self, interaction: discord.Interaction, *keys: str):
        if not is_admin(interaction.user):
            return await interaction.response.send_message(
                "Недостаточно прав.", ephemeral=True)
        if interaction.channel is None:
            return await interaction.response.send_message(
                "Команда доступна только в канале сервера.", ephemeral=True)
        await interaction.response.defer(ephemeral=True, thinking=True)
        published = []
        try:
            for key in keys:
                product = PRODUCTS[key]
                await send_product_panel(interaction.channel, product)
                published.append(product.name)
        except discord.HTTPException:
            details = (" Уже опубликовано: " + ", ".join(published) + ".") if published else ""
            return await interaction.followup.send(
                "Не удалось опубликовать прайс-лист. Проверьте права бота." + details,
                ephemeral=True)
        await interaction.followup.send(
            "✅ Опубликовано: " + ", ".join(published) + ".", ephemeral=True)

    @app_commands.command(name="setup_robrun_price", description="Опубликовать отдельный прайс-лист RobRun")
    @app_commands.guild_only()
    async def setup_robrun_price(self, interaction: discord.Interaction):
        await self.publish(interaction, "robrun")

    @app_commands.command(name="setup_rust_price", description="Опубликовать отдельный прайс-лист Rust")
    @app_commands.guild_only()
    async def setup_rust_price(self, interaction: discord.Interaction):
        await self.publish(interaction, "rust")

    @app_commands.command(name="setup_statuses", description="Опубликовать отдельную панель статусов продуктов")
    @app_commands.guild_only()
    async def setup_statuses(self, interaction: discord.Interaction):
        if not is_admin(interaction.user):
            return await interaction.response.send_message(
                "Недостаточно прав.", ephemeral=True)
        if interaction.channel is None:
            return await interaction.response.send_message(
                "Команда доступна только в канале сервера.", ephemeral=True)
        await interaction.response.defer(ephemeral=True, thinking=True)
        try:
            await send_status_panel(interaction.channel)
        except discord.HTTPException:
            return await interaction.followup.send(
                "Не удалось опубликовать статусы. Проверьте права бота.", ephemeral=True)
        await interaction.followup.send("✅ Панель статусов опубликована.", ephemeral=True)

    @app_commands.command(name="setup_prices", description="Опубликовать два отдельных прайс-листа RobRun и Rust")
    @app_commands.guild_only()
    async def setup_prices(self, interaction: discord.Interaction):
        await self.publish(interaction, "robrun", "rust")


async def setup(bot):
    await bot.add_cog(Prices(bot))
