"""把生成的图标底图处理成 Windows 多尺寸 .ico。

用法：python make_icon.py
输入：assets/icon_src.png
输出：assets/icon.png（256 预览）、assets/icon.ico（多尺寸）
"""
import os
from PIL import Image, ImageDraw

BASE = os.path.dirname(os.path.abspath(__file__))
SRC = os.path.join(BASE, "assets", "icon_src.png")
PNG_OUT = os.path.join(BASE, "assets", "icon.png")
ICO_OUT = os.path.join(BASE, "assets", "icon.ico")

SIZES = [16, 24, 32, 48, 64, 128, 256]
RADIUS_RATIO = 0.22  # 圆角占边长比例


def crop_white_border(im: Image.Image) -> Image.Image:
    """裁掉四周纯白背景，保留主体。"""
    rgba = im.convert("RGBA")
    px = rgba.load()
    w, h = rgba.size
    min_x, min_y, max_x, max_y = w, h, 0, 0
    for y in range(h):
        for x in range(w):
            r, g, b, a = px[x, y]
            # 近白视为背景
            if not (r > 243 and g > 243 and b > 243):
                min_x, max_x = min(min_x, x), max(max_x, x)
                min_y, max_y = min(min_y, y), max(max_y, y)
    if max_x > min_x and max_y > min_y:
        rgba = rgba.crop((min_x, min_y, max_x + 1, max_y + 1))
    return rgba


def apply_round_corners(im: Image.Image, ratio: float) -> Image.Image:
    """把圆角之外的区域抠成透明。"""
    w, h = im.size
    mask = Image.new("L", (w, h), 0)
    d = ImageDraw.Draw(mask)
    radius = int(min(w, h) * ratio)
    d.rounded_rectangle([0, 0, w - 1, h - 1], radius=radius, fill=255)
    im.putalpha(mask)
    return im


def main():
    im = Image.open(SRC)
    im = crop_white_border(im)
    im = apply_round_corners(im, RADIUS_RATIO)

    # 正方形兜底：贴到透明方形画布居中
    side = max(im.size)
    square = Image.new("RGBA", (side, side), (0, 0, 0, 0))
    square.paste(im, ((side - im.width) // 2, (side - im.height) // 2), im)
    im = square

    # 256 预览图
    preview = im.resize((256, 256), Image.LANCZOS)
    preview.save(PNG_OUT)

    # 多尺寸 ico：以 256 主图保存，由 ICO 插件自动生成各尺寸
    master = im.resize((256, 256), Image.LANCZOS)
    master.save(ICO_OUT, format="ICO", sizes=[(s, s) for s in SIZES])
    print("saved:", PNG_OUT)
    print("saved:", ICO_OUT)


if __name__ == "__main__":
    main()
