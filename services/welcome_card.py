from __future__ import annotations

import io
from pathlib import Path
from PIL import Image, ImageDraw, ImageFont, ImageOps, ImageFilter

ROOT = Path(__file__).resolve().parent.parent
BACKGROUND_PATH = ROOT / 'assets' / 'welcome_background.png'
CARD_SIZE = (1600, 900)
AVATAR_SIZE = 456
AVATAR_POSITION = (110, 222)


def _font(size: int, bold: bool = False):
    name = 'Unbounded-Black.ttf' if bold else 'Unbounded-Medium.ttf'
    return ImageFont.truetype(str(ROOT / 'fonts' / name), size)


def generate_welcome_card(avatar_bytes: bytes, member_count: int | None = None) -> bytes:
    """Render the member's Discord avatar and live count in the MeersProject theme."""
    with Image.open(BACKGROUND_PATH) as bg:
        canvas = ImageOps.fit(bg.convert('RGB'), CARD_SIZE, method=Image.Resampling.LANCZOS)
    with Image.open(io.BytesIO(avatar_bytes)) as src:
        avatar = ImageOps.fit(src.convert('RGBA'), (AVATAR_SIZE, AVATAR_SIZE),
                              method=Image.Resampling.LANCZOS)

    x, y = AVATAR_POSITION
    ring = (x-16, y-16, x+AVATAR_SIZE+15, y+AVATAR_SIZE+15)
    halo = Image.new('L', CARD_SIZE)
    ImageDraw.Draw(halo).ellipse(ring, outline=245, width=19)
    canvas.paste('#008dff', (0, 0, *CARD_SIZE), halo.filter(ImageFilter.GaussianBlur(32)))
    draw = ImageDraw.Draw(canvas)
    draw.ellipse(ring, fill='#031126', outline='#1bafff', width=8)
    draw.arc(ring, 190, 322, fill='#6cf5ff', width=8)
    draw.arc(ring, 12, 124, fill='#43e6ff', width=8)
    mask = Image.new('L', (AVATAR_SIZE*3, AVATAR_SIZE*3))
    ImageDraw.Draw(mask).ellipse((0, 0, mask.width-1, mask.height-1), fill=255)
    avatar.putalpha(Image.composite(avatar.getchannel('A'), Image.new('L', avatar.size),
                                   mask.resize(avatar.size, Image.Resampling.LANCZOS)))
    canvas.paste(avatar, (x, y), avatar)

    tx = 634
    cy = 399 if member_count is not None else 450
    parts = [('Meers', '#f6fbff'), ('Project', '#33dcff'), (' Secure', '#f6fbff')]
    font = _font(66, True)
    while sum(draw.textlength(text, font=font) for text, _ in parts) > CARD_SIZE[0] - tx - 115:
        font = _font(font.size-1, True)
    cursor = tx - 3
    for text, color in parts:
        draw.text((cursor, cy), text, font=font, anchor='lm', fill=color)
        cursor += draw.textlength(text, font=font)
    if member_count is not None:
        label = 'Member '
        number = f'#{member_count:,}'
        sub = _font(41)
        while draw.textlength(label+number,font=sub)>775 and sub.size>20:
            sub = _font(sub.size-1)
        draw.text((tx,cy+101), label, font=sub, anchor='lm', fill='#b7cce6')
        draw.text((tx+draw.textlength(label,font=sub),cy+101), number,
                  font=sub, anchor='lm', fill='#77eaff')

    result = io.BytesIO()
    canvas.save(result, format='PNG', compress_level=4)
    return result.getvalue()
