"""Shared Discord Components V2 layout for public panels."""
from contextlib import closing
from pathlib import Path
import discord

ASSETS = Path(__file__).resolve().parents[1] / "assets"


def branded_card():
    card = discord.ui.Container(accent_color=0x168DFF)
    card.add_item(discord.ui.MediaGallery().add_item(
        media="attachment://crest.png", description="Неоновый синий герб"))
    return card


async def send_panel(channel, name, embed, controls=None, *, member=None):
    card = branded_card()
    title = embed.title.rsplit("|", 1)[-1].strip()
    card.add_item(discord.ui.TextDisplay(f"## {title}"))
    if embed.description:
        text = discord.ui.TextDisplay(embed.description)
        if member is not None:
            card.add_item(discord.ui.Section(text, accessory=discord.ui.Thumbnail(
                str(member.display_avatar.with_size(128)))))
        else:
            card.add_item(text)
    for field in embed.fields:
        card.add_item(discord.ui.Separator())
        card.add_item(discord.ui.TextDisplay(f"### {field.name}\n{field.value}"))
    if controls is not None:
        card.add_item(discord.ui.Separator())
        card.add_item(discord.ui.ActionRow(*controls.children))
    view = discord.ui.LayoutView(timeout=None)
    view.add_item(card)
    mentions = discord.AllowedMentions(everyone=False, roles=False,
        users=[member] if member is not None else False, replied_user=False)
    with closing(discord.File(ASSETS / "crest.png")) as banner:
        return await channel.send(view=view, files=[banner], allowed_mentions=mentions)
