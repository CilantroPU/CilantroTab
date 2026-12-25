#!/usr/bin/env python3
"""Generate the macOS dmg background image.

Window is 660x400 pt (tauri.conf.json bundle.macOS.dmg.windowSize);
the image is rendered at 2x (1320x800 px) and saved at ~144 DPI so
Finder shows it at 660x400 pt on Retina displays. Slightly above
144 DPI on purpose: PIL rounds 144 to 143.99, which would render a
hair over the window size and give the dmg window a scrollbar.

Layout (points): app icon at (180, 200), Applications shortcut at
(480, 200) -- keep in sync with appPosition /
applicationFolderPosition in crates/ct-app/tauri.conf.json. Finder
draws the real icons and their labels on top; this image only holds
the title, the instruction text and the arrow between the icons.

Usage: python3 scripts/make_dmg_background.py
Writes crates/ct-app/icons/dmg-background.png
"""
import os

from PIL import Image, ImageDraw, ImageFont

S = 2  # retina scale
W, H = 660 * S, 400 * S
BG = (247, 245, 239)        # warm paper, matches cilantrotab.xyz
TITLE = (19, 56, 23)        # deep green from the app icon
SUB = (90, 102, 88)
ARROW = (94, 168, 46)       # cilantro green

CJK_BOLD = "/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc"
CJK_REG = "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc"


def font(path, pt):
    return ImageFont.truetype(path, pt * S)


def centered(draw, y_pt, text, fnt, fill):
    bbox = draw.textbbox((0, 0), text, font=fnt)
    x = (W - (bbox[2] - bbox[0])) / 2 - bbox[0]
    draw.text((x, y_pt * S - bbox[1]), text, font=fnt, fill=fill)


def main():
    img = Image.new("RGB", (W, H), BG)
    d = ImageDraw.Draw(img)

    centered(d, 44, "CilantroTab", font(CJK_BOLD, 34), TITLE)
    centered(d, 96, "拖到应用程序", font(CJK_BOLD, 20), TITLE)
    centered(d, 128, "Drag to Applications", font(CJK_REG, 13), SUB)

    # Arrow between the two icon slots (icon centers 180/480 pt,
    # icon ~128 pt wide, so the gap is roughly 244-416 pt).
    cy = 200 * S
    x0, x1 = 268 * S, 392 * S
    shaft = 7 * S
    d.rounded_rectangle([x0, cy - shaft, x1 - 26 * S, cy + shaft],
                        radius=shaft, fill=ARROW)
    d.polygon([(x1 - 34 * S, cy - 20 * S),
               (x1, cy),
               (x1 - 34 * S, cy + 20 * S)], fill=ARROW)

    out = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                       "..", "crates", "ct-app", "icons",
                       "dmg-background.png")
    img.save(out, dpi=(144.07, 144.07))
    print("wrote", os.path.normpath(out), img.size)


if __name__ == "__main__":
    main()
