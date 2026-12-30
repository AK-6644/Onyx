"""Draws the Onyx icon and writes src-tauri/icons/icon.ico + icon.png.

Run from C:\\Onyx:   python make_icon.py
"""
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter

SIZE = 256
HERE = Path(__file__).resolve().parent
ICONS = HERE / "src-tauri" / "icons"


def lerp(a, b, t):
    return tuple(round(a[i] + (b[i] - a[i]) * t) for i in range(3))


def gradient(size, start, end):
    """Diagonal gradient image."""
    img = Image.new("RGB", (size, size))
    px = img.load()
    for y in range(size):
        for x in range(size):
            px[x, y] = lerp(start, end, (x + y) / (2 * size - 2))
    return img


def ring_mask(size, outer, inner):
    mask = Image.new("L", (size, size), 0)
    d = ImageDraw.Draw(mask)
    box_o = [(size - outer) // 2, (size - outer) // 2, (size + outer) // 2, (size + outer) // 2]
    d.ellipse(box_o, fill=255)
    box_i = [(size - inner) // 2, (size - inner) // 2, (size + inner) // 2, (size + inner) // 2]
    d.ellipse(box_i, fill=0)
    return mask


def build():
    img = Image.new("RGBA", (SIZE, SIZE), (0, 0, 0, 0))

    # rounded dark plate
    plate = Image.new("L", (SIZE, SIZE), 0)
    ImageDraw.Draw(plate).rounded_rectangle([8, 8, SIZE - 8, SIZE - 8], radius=58, fill=255)
    img.paste(Image.new("RGBA", (SIZE, SIZE), (13, 15, 19, 255)), (0, 0), plate)

    # glowing ring (blue -> violet)
    ring = ring_mask(SIZE, 186, 124)
    img.paste(gradient(SIZE, (91, 141, 239), (139, 92, 246)), (0, 0), ring)

    # soft glow behind the ring
    glow = ring_mask(SIZE, 200, 110).filter(ImageFilter.GaussianBlur(14))
    glow_layer = Image.new("RGBA", (SIZE, SIZE), (91, 141, 239, 255))
    img = Image.alpha_composite(Image.composite(glow_layer, Image.new("RGBA", (SIZE, SIZE), (0, 0, 0, 0)), glow.point(lambda v: int(v * 0.35))), img)

    # centre pupil
    d = ImageDraw.Draw(img)
    d.ellipse([104, 104, 152, 152], fill=(232, 236, 245, 255))
    d.ellipse([116, 116, 140, 140], fill=(13, 15, 19, 255))

    return img


def main():
    ICONS.mkdir(parents=True, exist_ok=True)
    img = build()

    png_path = ICONS / "icon.png"
    ico_path = ICONS / "icon.ico"

    img.save(png_path)
    img.save(ico_path, format="ICO",
             sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])

    print("wrote", png_path)
    print("wrote", ico_path)


if __name__ == "__main__":
    main()