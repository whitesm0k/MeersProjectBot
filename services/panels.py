"""Discord Components V2 panels with a typeset header and selectable body."""
from contextlib import ExitStack, closing
from pathlib import Path
import discord

ASSETS = Path(__file__).resolve().parents[1] / "assets"


async def send_panel(channel, name, embed, controls):
    title = f"{name}_title.png"
    banner = f"{name}_banner.png"
    card = discord.ui.Container(accent_color=0x20BFFF)
    card.add_item(discord.ui.MediaGallery().add_item(
        media=f"attachment://{title}", description=embed.title))
    files = [title]
    if name == "verification" and embed.description:
        files.append("verification_body.png")
        card.add_item(discord.ui.MediaGallery().add_item(
            media="attachment://verification_body.png", description=embed.description))
    elif embed.description:
        card.add_item(discord.ui.TextDisplay(embed.description))
    for field in embed.fields:
        card.add_item(discord.ui.TextDisplay(f"**{field.name}**\n{field.value}"))
    card.add_item(discord.ui.MediaGallery().add_item(
        media=f"attachment://{banner}", description=embed.title))
    if embed.footer.text:
        card.add_item(discord.ui.TextDisplay(f"-# {embed.footer.text}"))
    view = discord.ui.LayoutView(timeout=None)
    view.add_item(card)
    view.add_item(discord.ui.ActionRow(*controls.children))
    files.append(banner)
    with ExitStack() as stack:
        attachments = [stack.enter_context(closing(discord.File(ASSETS / file))) for file in files]
        return await channel.send(view=view, files=attachments,
                                  allowed_mentions=discord.AllowedMentions.none())
