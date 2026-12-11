"""Draws the AVICALC logo and saves it as icon.png. Needs Pillow."""
import math

from PIL import Image, ImageDraw

SIZE = 1024

# a plane pointing up, as points around its centre
HALF = [(0, -300), (34, -270), (44, -200), (44, -80), (300, 60), (300, 125), (44, 50),
        (36, 190), (125, 255), (125, 300), (0, 268)]
PLANE = HALF + [(-x, y) for x, y in reversed(HALF[1:-1])]

# background: blue to navy, with rounded corners
gradient = Image.new("RGB", (1, SIZE))
for y in range(SIZE):
    f = y / SIZE
    gradient.putpixel((0, y), (int(52 - 41 * f), int(90 - 74 * f), int(232 - 190 * f)))
mask = Image.new("L", (SIZE, SIZE), 0)
ImageDraw.Draw(mask).rounded_rectangle((64, 64, 960, 960), radius=200, fill=255)
icon = Image.new("RGBA", (SIZE, SIZE))
icon.paste(gradient.resize((SIZE, SIZE)), (0, 0), mask)
draw = ImageDraw.Draw(icon)

# dotted pink flight path
for i in range(11):
    t = i / 14
    x = (1 - t) ** 2 * 190 + 2 * (1 - t) * t * 230 + t ** 2 * 520
    y = (1 - t) ** 2 * 840 + 2 * (1 - t) * t * 520 + t ** 2 * 505
    draw.ellipse((x - 17, y - 17, x + 17, y + 17), fill=(255, 122, 217))

# the plane, turned to fly up and to the right
a = math.radians(45)
draw.polygon([(570 + x * math.cos(a) - y * math.sin(a), 450 + x * math.sin(a) + y * math.cos(a))
              for x, y in PLANE], fill="white")

icon.save("icon.png")
print("Made icon.png")
