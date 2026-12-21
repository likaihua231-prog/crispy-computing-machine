from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parents[1]
ASSETS = ROOT / "assets"


def _font(size):
    candidates = (
        "C:/Windows/Fonts/msyhbd.ttc",
        "C:/Windows/Fonts/msyh.ttc",
        "C:/Windows/Fonts/simhei.ttf",
    )
    for candidate in candidates:
        try:
            return ImageFont.truetype(candidate, size)
        except OSError:
            continue
    return None


def make_icon():
    size = 512
    image = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    draw = ImageDraw.Draw(image)
    for y in range(size):
        ratio = y / (size - 1)
        color = tuple(round(top * (1 - ratio) + bottom * ratio)
                      for top, bottom in zip((28, 52, 112), (12, 24, 56))) + (255,)
        draw.line((0, y, size, y), fill=color)
    mask = Image.new("L", (size, size), 0)
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, size - 1, size - 1), radius=112, fill=255)
    image.putalpha(mask)
    draw = ImageDraw.Draw(image)
    draw.rounded_rectangle((86, 104, 426, 410), radius=42, fill=(246, 248, 255, 255))
    for y in range(130, 390, 52):
        draw.rounded_rectangle((102, y, 128, y + 28), radius=10, fill=(28, 45, 85, 255))
        draw.rounded_rectangle((384, y, 410, y + 28), radius=10, fill=(28, 45, 85, 255))
    draw.rounded_rectangle((148, 146, 364, 286), radius=18, fill=(22, 38, 76, 255))
    draw.rounded_rectangle((148, 312, 364, 346), radius=13, fill=(240, 160, 32, 255))
    font = _font(82)
    if font:
        bounds = draw.textbbox((0, 0), "文", font=font)
        width, height = bounds[2] - bounds[0], bounds[3] - bounds[1]
        draw.text(((size - width) / 2, (size - height) / 2 - 7), "文", font=font,
                  fill=(255, 255, 255, 255), stroke_width=1)
    else:
        draw.rounded_rectangle((222, 190, 290, 208), radius=8, fill=(255, 255, 255, 255))
    ASSETS.mkdir(parents=True, exist_ok=True)
    image.save(ASSETS / "icon.png")
    image.save(ASSETS / "icon.ico", sizes=[(16, 16), (32, 32), (48, 48), (64, 64),
                                         (128, 128), (256, 256)])


if __name__ == "__main__":
    make_icon()
