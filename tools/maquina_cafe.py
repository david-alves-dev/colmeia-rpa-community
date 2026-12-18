"""Draws the coffee machine decoration (22x34): an espresso machine on a
small cabinet, in the same flat style as the other furniture (no outline,
cut corners, the cabinet's grays and the water cooler's dark gray).

Needs Pillow. From the repo root:
    python3 tools/maquina_cafe.py frontend/assets/coffee.png preview.png
preview.png is an 8x enlargement for checking the drawing; it doesn't
belong in the repo.
"""
import sys
from PIL import Image

OUT, PREVIEW = sys.argv[1], sys.argv[2]

C = {
    "k": (58, 62, 74, 255),     # machine body (same dark gray as the furniture)
    "K": (80, 86, 100, 255),    # body highlight
    "r": (30, 33, 42, 255),     # dispenser recess
    "p": (120, 128, 140, 255),  # panel / nozzle
    "c": (165, 172, 183, 255),  # cabinet (same gray as the file cabinet)
    "C": (185, 191, 201, 255),  # cabinet top edge
    "l": (229, 168, 46, 255),   # "on" light, gold
    "w": (235, 235, 240, 255),  # cup
    "f": (111, 78, 55, 255),    # coffee
}

W, H = 22, 34
im = Image.new("RGBA", (W, H), (0, 0, 0, 0))
px = im.load()


def rect(x0, y0, x1, y1, c):
    for y in range(y0, y1 + 1):
        for x in range(x0, x1 + 1):
            px[x, y] = C[c]


def clear(x, y):
    px[x, y] = (0, 0, 0, 0)


# machine (rows 0-19), a bit narrower than the cabinet
rect(2, 0, 19, 19, "k")
rect(3, 0, 18, 0, "K")  # lit top edge
for x, y in [(2, 0), (19, 0)]:
    clear(x, y)
# control panel with the "on" light
rect(4, 2, 17, 5, "p")
rect(14, 3, 15, 4, "l")
rect(5, 3, 11, 4, "k")  # display
# dispenser: recess, nozzle, cup with coffee
rect(5, 8, 16, 18, "r")
rect(9, 8, 12, 9, "p")
rect(10, 10, 11, 10, "p")
rect(8, 14, 13, 18, "w")
rect(9, 14, 12, 14, "f")
rect(14, 15, 14, 16, "w")  # cup handle
# drip tray
rect(4, 19, 17, 19, "p")

# cabinet (rows 20-33)
rect(0, 20, 21, 33, "c")
rect(0, 20, 21, 20, "C")
for x, y in [(0, 20), (21, 20), (0, 33), (21, 33)]:
    clear(x, y)
rect(1, 26, 20, 26, "p")  # split between the two drawers
rect(8, 23, 13, 23, "k")  # handle
rect(8, 29, 13, 29, "k")  # handle

im.save(OUT)
im.resize((W * 8, H * 8), Image.NEAREST).save(PREVIEW)
