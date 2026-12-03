#!/usr/bin/env python3
"""周辺MAP v2 の代わりアイコン（PNG）を作る。

松野さんの画像フォルダにカテゴリの PNG が無い時だけ使う、色つき丸に白い線画のアイコン。
線画は Tabler Icons（MIT ライセンス、scripts/shuhen_assets/icons/LICENSE_tabler.txt）。
AI で絵を描かせない。SVG → PNG は Playwright（Chromium）で描く。

使い方: python scripts/shuhen_icons_build.py   → scripts/shuhen_assets/icons/<カテゴリ>.png
"""

from __future__ import annotations

import sys
from pathlib import Path

ICON_DIR = Path(__file__).resolve().parent / "shuhen_assets" / "icons"

# カテゴリ → (Tabler の線画, 丸の色)
CATEGORY_ICONS = {
    "station": ("train", "#2b3990"),
    "bus": ("bus", "#1e6fd9"),
    "supermarket": ("shopping-cart", "#3a8f3a"),
    "convenience": ("building-store", "#e07b00"),
    "cafe": ("coffee", "#7b4a2a"),
    "bakery": ("bread", "#c0782f"),
    "park": ("trees", "#4c9a2a"),
    "mall": ("shopping-bag", "#d0457a"),
    "property": ("home", "#c0392b"),
    "other": ("map-pin", "#666666"),
}


def build(size: int = 256) -> list[Path]:
    from playwright.sync_api import sync_playwright  # noqa: WPS433

    out = []
    with sync_playwright() as p:
        b = p.chromium.launch()
        pg = b.new_page(viewport={"width": size, "height": size}, device_scale_factor=1)
        for cat, (name, color) in CATEGORY_ICONS.items():
            svg = (ICON_DIR / f"{name}.svg").read_text(encoding="utf-8")
            svg = svg.replace('stroke="currentColor"', 'stroke="#ffffff"').replace('stroke-width="2"', 'stroke-width="1.8"')
            svg = svg.replace('width="24"', 'width="100%"').replace('height="24"', 'height="100%"')
            html = (f'<html><body style="margin:0;background:transparent">'
                    f'<div style="width:{size}px;height:{size}px;border-radius:50%;background:{color};'
                    f'border:{size // 26}px solid #ffffff;box-sizing:border-box;display:flex;align-items:center;'
                    f'justify-content:center">'
                    f'<div style="width:{int(size * 0.58)}px;height:{int(size * 0.58)}px">'
                    f'{svg}'
                    f'</div></div></body></html>')
            pg.set_content(html)
            path = ICON_DIR / f"{cat}.png"
            pg.locator("div").first.screenshot(path=str(path), omit_background=True)
            out.append(path)
        b.close()
    return out


if __name__ == "__main__":
    for pth in build():
        print(pth)
    sys.exit(0)
