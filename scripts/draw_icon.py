"""Draw the app's icon: a pixel tangerine. Each small size has its own drawing, so none of them is blurred.

    python scripts/draw_icon.py        needs Pillow
"""

from pathlib import Path

from PIL import Image

APP = Path(__file__).resolve().parent.parent / "app"
INK, DEEP, DARK, BODY, WARM, LIGHT, SHINE = "#5a2408", "#b8500f", "#dd6a16", "#f58a1f", "#ffa53d", "#ffc56b", "#fff0cf"
LEAF, LEAF_DARK, LEAF_LIGHT, LEAF_INK, STEM = "#5fae3a", "#3f8427", "#9ad863", "#1f4a14", "#6b4423"

# A letter for each colour. The fruit itself is worked out below, and the leaf and stem are laid over it.
COLOURS = {"i": LEAF_INK, "g": LEAF, "d": LEAF_DARK, "l": LEAF_LIGHT, "s": STEM}
TOPS = {
    32: (9, 0, ["..........iiiii...", ".......iiigggggii.", ".....iigglllggddi.", "..ss.iglllggggdi..", "..sssigllggddii...", "...ssiggddiii.....", "...sssiiii........", "....ss............"]),
    24: (7, 0, [".......iiii..", "....iiigggdi.", ".s.iglllggdi.", ".ssigllggdi..", "..ssigddii...", "..sssii......"]),
    16: (5, 0, ["....iii.", "..iiglgi", "s.iglgdi", "ssigdii.", ".ssii..."]),
}
FRUIT = {32: (15.5, 18.6, 12.9, 12.4), 24: (11.5, 14.0, 9.7, 9.4), 16: (7.5, 9.4, 6.6, 6.2)}  # centre and half its width and height


def draw(size):
    image = Image.new("RGBA", (size, size))
    middle, down, wide, tall = FRUIT[size]
    inside = lambda x, y, by=0: ((x - middle) / (wide - by)) ** 2 + ((y - down) / (tall - by)) ** 2 <= 1  # noqa: E731
    for y in range(size):
        for x in range(size):
            if not inside(x, y):
                continue
            across, along = (x - middle) / wide, (y - down) / tall
            light = -across * 0.62 - along * 0.78  # it comes from the top left
            colour = INK if not inside(x, y, 1.05) else DEEP if light < -0.66 else DARK if light < -0.36 else BODY if light < 0.24 else WARM if light < 0.58 else LIGHT
            image.putpixel((x, y), tuple(bytes.fromhex(colour[1:])) + (255,))
    unit = size / 32
    for x, y, colour in ((8, 14, SHINE), (9, 13, SHINE), (10, 12, SHINE), (8, 15, SHINE), (9, 14, SHINE), (19, 16, DARK), (23, 20, DEEP), (14, 21, DARK), (18, 25, DEEP), (12, 26, DEEP), (21, 13, BODY), (10, 20, BODY)):
        at = round(x * unit), round(y * unit)
        if size > 16 or colour == SHINE and x < 10:
            image.putpixel(at, tuple(bytes.fromhex(colour[1:])) + (255,))
    left, top, rows = TOPS[size]
    for y, row in enumerate(rows):
        for x, letter in enumerate(row):
            if letter in COLOURS and left + x < size:
                image.putpixel((left + x, top + y), tuple(bytes.fromhex(COLOURS[letter][1:])) + (255,))
    return image


def svg(image):
    """The same drawing as plain squares, joined along each row."""
    out = []
    for y in range(image.height):
        x = 0
        while x < image.width:
            colour, start = image.getpixel((x, y)), x
            while x < image.width and image.getpixel((x, y)) == colour:
                x += 1
            if colour[3]:
                out.append(f'<path fill="#{bytes(colour[:3]).hex()}" d="M{start} {y}h{x - start}v1H{start}z"/>')
    return f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {image.width} {image.height}" shape-rendering="crispEdges">{"".join(out)}</svg>\n'


def main():
    sizes = {16: draw(16), 24: draw(24), 32: draw(32)}
    for size, base in ((48, 24), (64, 32), (128, 32), (256, 32)):
        sizes[size] = sizes[base].resize((size, size), Image.Resampling.NEAREST)
    largest = sizes[256]
    largest.save(APP / "icons" / "icon.ico", sizes=[(size, size) for size in sizes], append_images=[image for size, image in sizes.items() if size != 256])
    sizes[32].resize((512, 512), Image.Resampling.NEAREST).save(APP / "icons" / "icon.png")
    for path in (APP / "icons" / "icon.svg", APP / "ui" / "logo.svg"):
        path.write_text(svg(sizes[24] if path.name == "logo.svg" else sizes[32]), encoding="utf-8", newline="\n")
    return sizes


if __name__ == "__main__":
    main()
