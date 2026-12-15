"""Public review cards, shared by local and website moderation."""
import asyncio
from contextlib import closing
from io import BytesIO
from math import cos, sin, pi
import re

import discord
from PIL import Image, ImageDraw, ImageFont

from services.panels import ASSETS


def render_review(item):
    width = 1200
    white, cyan = '#F5FAFF', '#38DEFF'
    def font(size, weight='Medium'):
        return ImageFont.truetype(str(ASSETS.parent / 'fonts' / f'Unbounded-{weight}.ttf'), size)

    title, product_font, body = font(48, 'Black'), font(39, 'Black'), font(36)
    product, text = item['product'], item['text'].strip()
    score = int(item['rating'])
    def supported(value):
        return bool(re.fullmatch(r'[ -~А-Яа-яЁёІіЇїЄєҐґ«»„“”’—–…№₽\n]+', value))

    show_product = supported(product) and '\n' not in product and product_font.getlength(product) <= 742
    lines = []
    if show_product and len(text) <= 300 and supported(text):
        for paragraph in text.split('\n'):
            line = ''
            for word in paragraph.split():
                candidate = (line + ' ' + word).strip()
                if line and body.getlength(candidate) > width-32:
                    lines.append(line)
                    line = word
                else:
                    line = candidate
            lines.append(line)
        if len(lines) > 6 or any(body.getlength(line) > width-32 for line in lines):
            lines = []

    image = Image.new('RGBA', (width, 190 + len(lines)*55))
    draw = ImageDraw.Draw(image)
    x = 10
    for part, color in [('Meers', white), ('Project', cyan), ('  |  ', '#7BB5D2'), ('Проверенный отзыв', white)]:
        draw.text((x, 6), part, font=title, fill=color)
        x += title.getlength(part)
    draw.line((12, 91, 1188, 91), fill='#49708B88', width=2)
    draw.text((10, 140), product if show_product else 'Оценка', font=product_font, fill=white, anchor='lm')
    for index in range(5):
        points = []
        for i in range(10):
            angle = i*pi/5 - pi/2
            radius = 24 if i%2 == 0 else 11
            points.append((793+index*54+radius*cos(angle), 140+radius*sin(angle)))
        draw.polygon(points, fill=cyan if index < score else '#476279')
    draw.text((1185, 140), f'{score}/5', font=font(36, 'Black'), fill=white, anchor='rm')
    for i, line in enumerate(lines):
        draw.text((12, 183+i*55), line, font=body, fill='#DFECFA')
    output = BytesIO()
    image.save(output, 'PNG')
    output.seek(0)
    return output, show_product, bool(lines)


async def publish_review(channel, item):
    image, has_product, has_text = await asyncio.to_thread(render_review, item)
    card = discord.ui.Container(accent_color=0x20BFFF)
    alt = 'MeersProject | Проверенный отзыв · ' + item['product'] + f" · {item['rating']}/5"
    if has_text:
        alt += '\n' + item['text']
    card.add_item(discord.ui.MediaGallery().add_item(media='attachment://review.png', description=alt[:1000]))
    if not has_product:
        card.add_item(discord.ui.TextDisplay('### ' + discord.utils.escape_markdown(item['product'])))
    if not has_text:
        card.add_item(discord.ui.TextDisplay(discord.utils.escape_markdown(item['text'])))
    moderator = f"<@{item['moderator_id']}>" if item.get('moderator_id') else 'Поддержка сайта'
    card.add_item(discord.ui.TextDisplay(f"**Автор**  <@{item['author_id']}>\n**Одобрил**  {moderator}"))
    card.add_item(discord.ui.MediaGallery().add_item(media='attachment://reviews_banner.png', description='MeersProject | Отзывы'))
    card.add_item(discord.ui.TextDisplay(f"-# MeersProject  •  ID {item['id'][:8]}  •  <t:{int(discord.utils.utcnow().timestamp())}:f>"))
    view = discord.ui.LayoutView(timeout=None)
    view.add_item(card)
    with closing(discord.File(image, filename='review.png')) as header, closing(discord.File(ASSETS / 'reviews_banner.png')) as banner:
        return await channel.send(view=view, files=[header, banner], allowed_mentions=discord.AllowedMentions.none())
