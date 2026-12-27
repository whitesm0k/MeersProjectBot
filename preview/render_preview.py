"""Render a local visual mockup from the real Discord component payloads.

Exports self-contained HTML files that can be opened in a browser.
No Discord login or server action occurs.
"""
import asyncio
import base64
import html
from pathlib import Path
import sys
import re

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from services.product_catalog import PRODUCTS, product_panel, status_panel
from cogs.tickets import purchase_selection_panel


def inline(line):
    line = html.escape(line)
    line = re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", line)
    line = re.sub(r"`([^`]+)`", r"<code>\1</code>", line)
    line = line.replace("🟡", '<span class="dot yellow"></span>').replace("🟢", '<span class="dot green"></span>')
    return line


def md(s):
    parts = []
    for line in s.splitlines():
        if line.startswith("### "):
            parts.append(f"<h3>{inline(line[4:])}</h3>")
        elif line.startswith("## "):
            parts.append(f"<h2>{inline(line[3:])}</h2>")
        elif line.startswith("-# "):
            parts.append(f"<small>{inline(line[3:])}</small>")
        elif line:
            parts.append(f"<div class='line'>{inline(line)}</div>")
        else:
            parts.append("<div class='space'></div>")
    return "".join(parts)


def uri(media):
    name = media["url"].removeprefix("attachment://")
    path = ROOT / "assets" / name
    return "data:image/png;base64," + base64.b64encode(path.read_bytes()).decode()


def render(c):
    t = c["type"]
    if t == 17:
        return '<article class="card">' + "".join(map(render, c["components"])) + "</article>"
    if t == 12:
        return "".join(f'<img class="crest" src="{uri(item["media"])}" alt="">'
                       for item in c["items"])
    if t == 9:
        return ('<div class="section"><div>' + "".join(map(render, c["components"])) +
                f'</div><img class="game-icon" src="{uri(c["accessory"]["media"])}" alt="{html.escape(c["accessory"]["description"])}"></div>')
    if t == 10:
        return '<div class="text">' + md(c["content"]) + "</div>"
    if t == 14:
        return "<hr>"
    if t == 1:
        return '<div class="actions">' + "".join(map(render, c["components"])) + "</div>"
    if t == 2:
        emoji = c.get("emoji", {}).get("name", "")
        return f'<a class="button" href="{html.escape(c["url"])}"><span>{emoji}</span>{html.escape(c["label"])}<span class="external">↗︎</span></a>'
    if t == 3:
        return '<div class="select">' + html.escape(c.get("placeholder", "Выберите действие")) + '<span>⌄</span></div>'
    raise ValueError(t)


async def views():
    return [product_panel(PRODUCTS["robrun"]).to_components()[0],
            product_panel(PRODUCTS["rust"]).to_components()[0],
            status_panel().to_components()[0],
            purchase_selection_panel(PRODUCTS["robrun"]).to_components()[0]]


def main():
    cards = asyncio.run(views())
    css = """
    * {box-sizing:border-box}
    body {margin:0;background:#11151d;color:#e4e7ed;font-family:Arial,'Noto Sans',sans-serif}
    main {display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:18px;padding:24px;align-items:start}
    .card {display:block;border:1px solid #3b414e;border-left:4px solid #168DFF;border-radius:9px;padding:15px;background:#1b2029;min-width:0;overflow:hidden}
    .card > * + * {margin-top:12px}
    .crest {width:100%;display:block;border-radius:6px;aspect-ratio:1260/480;object-fit:contain;background:#050812}
    .section {display:grid;grid-template-columns:minmax(0,1fr) 76px;align-items:center;gap:14px}
    .section>div {min-width:0}
    .game-icon {width:76px;height:76px;border-radius:8px;object-fit:contain;flex:none}
    h2 {font-size:20px;line-height:1.25;margin:0 0 7px;font-weight:700;color:#fff}
    h3 {font-size:17px;line-height:1.25;margin:0 0 6px;font-weight:700;color:#fff}
    .line {font-size:15px;line-height:1.5}
    strong {font-weight:700}
    code {font-size:12px;background:#10141b;padding:3px 6px;border-radius:4px;color:#f1f3f5;font-family:monospace}
    .dot {width:11px;height:11px;display:inline-block;border-radius:50%;vertical-align:0;margin-right:3px}
    .yellow {background:#edbc42}.green {background:#43c17b}
    hr {border:0;border-top:1px solid #3b414b;width:100%;margin:0}
    .actions {display:block;font-size:0}
    .button,.select {display:inline-block;line-height:20px;margin-right:8px;background:#353b47;color:#f4f5f8;border-radius:5px;text-decoration:none;font-weight:600;font-size:13px;padding:8px 11px;white-space:nowrap}
    .button span {margin-right:7px}
    .button .external {font-size:15px;margin-left:7px;margin-right:0;color:#c9d0dc}
    .select {width:100%;background:#242a34;border:1px solid #444b58;color:#d8dbe2;font-weight:400}
    .select span {float:right}
    .space {height:7px}
    .single {display:block;max-width:590px;padding:24px}
    @media(max-width:1000px){main{grid-template-columns:1fr}}
    """
    header = '<!DOCTYPE html><html lang="ru"><meta charset="UTF-8"><meta name="viewport" content="width=device-width"><title>MeersProject — Preview</title><style>'+css+'</style>'
    output = ROOT / "preview"
    (output/"public_panels.html").write_text(header + "<main>"+"".join(map(render,cards[:3]))+"</main></html>",encoding="utf-8")
    (output/"purchase_panel.html").write_text(header + '<main class="single">'+render(cards[3])+"</main></html>",encoding="utf-8")
    print("Local preview HTML saved")


if __name__ == "__main__":
    main()
