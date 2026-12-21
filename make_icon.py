# -*- coding: utf-8 -*-
"""Рисует иконку Pulse Bonus (assets/icon.png и assets/icon.ico)."""
import os
from PIL import Image, ImageDraw

HERE = os.path.dirname(os.path.abspath(__file__))
ASSETS = os.path.join(HERE, "assets")
os.makedirs(ASSETS, exist_ok=True)

S = 1024  # рисуем крупно и уменьшаем


def lerp(a, b, t):
    return tuple(round(a[i] + (b[i] - a[i]) * t) for i in range(3))


def make():
    img = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)

    # фон: скруглённый квадрат с диагональным градиентом #7c5cff -> #b15cff
    grad = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    gp = grad.load()
    c1 = (0x7C, 0x5C, 0xFF)
    c2 = (0xC0, 0x5C, 0xFF)
    for y in range(S):
        for x in range(0, S, 1):
            t = (x + y) / (2 * S - 2)
            gp[x, y] = (*lerp(c1, c2, t), 255)
    mask = Image.new("L", (S, S), 0)
    ImageDraw.Draw(mask).rounded_rectangle([0, 0, S - 1, S - 1], radius=236, fill=255)
    img.paste(grad, (0, 0), mask)
    draw = ImageDraw.Draw(img)

    # мягкий блик сверху
    glow = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    ImageDraw.Draw(glow).ellipse([-260, -520, 760, 240], fill=(255, 255, 255, 44))
    glow.putalpha(Image.composite(glow.getchannel("A"), Image.new("L", (S, S), 0), mask))
    img.alpha_composite(glow)
    draw = ImageDraw.Draw(img)

    # линия пульса
    pts = [
        (150, 540), (330, 540), (398, 420), (480, 690), (566, 330), (642, 600), (700, 540), (874, 540),
    ]
    w = 64
    draw.line(pts, fill=(255, 255, 255, 255), width=w, joint="curve")
    for px, py in (pts[0], pts[-1]):
        r = w // 2
        draw.ellipse([px - r, py - r, px + r, py + r], fill=(255, 255, 255, 255))
    for px, py in pts[1:-1]:
        r = w // 2
        draw.ellipse([px - r, py - r, px + r, py + r], fill=(255, 255, 255, 255))

    # искорка-подарок справа сверху
    cx, cy, r1, r2 = 790, 250, 74, 20
    star = []
    for i in range(8):
        ang = i * 3.14159265 / 4 - 3.14159265 / 2
        rr = r1 if i % 2 == 0 else r2
        star.append((cx + rr * __import__("math").cos(ang), cy + rr * __import__("math").sin(ang)))
    draw.polygon(star, fill=(255, 255, 255, 235))

    return img


def main():
    big = make()
    big.save(os.path.join(ASSETS, "icon.png"))
    sizes = [256, 128, 64, 48, 32, 24, 16]
    icons = [big.resize((s, s), Image.LANCZOS) for s in sizes]
    icons[0].save(os.path.join(ASSETS, "icon.ico"), format="ICO", sizes=[(s, s) for s in sizes], append_images=icons[1:])
    print("icon written:", os.listdir(ASSETS))


if __name__ == "__main__":
    main()
