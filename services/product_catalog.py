"""Single source of truth for public product cards and purchase-ticket links."""
from contextlib import ExitStack, closing
from dataclasses import dataclass

import discord

from services.panels import ASSETS, branded_card

ACCENT = 0x168DFF
DISCORD_SUPPORT_URL = "https://discord.com/channels/1547655055673663619/1547683682632990854"
WEBSITE_SUPPORT_URL = "https://meersproject.xyz/profile#tickets"
TERMS = ("7 дней", "14 дней", "30 дней", "Lifetime")


@dataclass(frozen=True)
class Product:
    key: str
    name: str
    url: str
    status: str
    status_icon: str
    prices: tuple[tuple[str, tuple[int, ...]], ...]


PRODUCTS = {
    "robrun": Product(
        key="robrun", name="RobRun",
        url="https://meersproject.xyz/product?id=robrun",
        status="On Update", status_icon="🟡",
        prices=(("", (300, 599, 900, 2999)),),
    ),
    "rust": Product(
        key="rust", name="Rust",
        url="https://meersproject.xyz/product?id=rust",
        status="Undetected", status_icon="🟢",
        prices=(("WoohRust", (300, 599, 900, 2999)),
                ("Alkad / CompanyRust", (400, 699, 1000, 3999))),
    ),
}


def get_product(name: str | None) -> Product | None:
    return PRODUCTS.get((name or "").strip().casefold())


def format_prices(prices: tuple[int, ...]) -> str:
    return "\n".join(
        f"**{term}** — **{price:,} ₽**".replace(",", " ")
        for term, price in zip(TERMS, prices)
    )


def purchase_button(product: Product, *, row: int | None = None) -> discord.ui.Button:
    return discord.ui.Button(
        label=f"Купить подписку {product.name}",
        emoji="🛒", style=discord.ButtonStyle.link, url=product.url, row=row,
    )


def support_buttons() -> tuple[discord.ui.Button, discord.ui.Button]:
    return (
        discord.ui.Button(label="Поддержка Discord", emoji="🎫",
                          style=discord.ButtonStyle.link, url=DISCORD_SUPPORT_URL),
        discord.ui.Button(label="Поддержка на сайте", emoji="🌐",
                          style=discord.ButtonStyle.link, url=WEBSITE_SUPPORT_URL),
    )


def product_heading(product: Product, title: str) -> discord.ui.Section:
    """Native attachment thumbnail: game icon, independent of guild emoji IDs."""
    text = discord.ui.TextDisplay(
        f"{title}\n{product.status_icon} **Статус:** `{product.status}`"
    )
    return discord.ui.Section(
        text,
        accessory=discord.ui.Thumbnail(
            f"attachment://{product.key}_icon.png",
            description=f"Иконка {product.name}",
        ),
    )


def wrap_card(card: discord.ui.Container) -> discord.ui.LayoutView:
    view = discord.ui.LayoutView(timeout=None)
    view.add_item(card)
    return view


def product_panel(product: Product) -> discord.ui.LayoutView:
    """Price card with the bot's existing crest, native text, icon and URL buttons."""
    card = branded_card()
    card.add_item(product_heading(product, f"## {product.name} — Прайс-лист"))
    card.add_item(discord.ui.Separator())
    for index, (label, prices) in enumerate(product.prices):
        if index:
            card.add_item(discord.ui.Separator())
        heading = f"### {label}\n" if label else "### Стоимость подписки\n"
        card.add_item(discord.ui.TextDisplay(heading + format_prices(prices)))
    card.add_item(discord.ui.Separator())
    card.add_item(discord.ui.ActionRow(purchase_button(product)))
    card.add_item(discord.ui.ActionRow(*support_buttons()))
    return wrap_card(card)


def status_panel() -> discord.ui.LayoutView:
    """Separate channel panel: statuses only, no prices."""
    card = branded_card()
    card.add_item(discord.ui.TextDisplay("## Статусы продуктов"))
    for product in PRODUCTS.values():
        card.add_item(discord.ui.Separator())
        card.add_item(product_heading(product, f"### {product.name}"))
    card.add_item(discord.ui.Separator())
    card.add_item(discord.ui.ActionRow(*support_buttons()))
    return wrap_card(card)


async def send_catalog_card(channel, view, *products: Product):
    files = ["crest.png", *(f"{product.key}_icon.png" for product in products)]
    with ExitStack() as stack:
        attachments = [stack.enter_context(closing(discord.File(ASSETS / filename)))
                       for filename in files]
        return await channel.send(
            view=view, files=attachments,
            allowed_mentions=discord.AllowedMentions.none(),
        )


async def send_product_panel(channel, product: Product):
    return await send_catalog_card(channel, product_panel(product), product)


async def send_status_panel(channel):
    return await send_catalog_card(channel, status_panel(), *PRODUCTS.values())
