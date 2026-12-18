"""Draws the robot sprite strips the office offers (7 frames of 32x32 each):
robot.png (the bee), robot_classico.png (the classic metal robot) and
robot_cobra.png (a snake robot in blue and yellow, a nod to Python).

All share the same skeleton, so the office's status light (antenna tip),
floor ring and animations line up on any of them.
Frames: 0 idle A, 1 idle B (blink + wing flap), 2 squash, 3 mid jump, 4 stretch,
5 walk (left foot up), 6 walk (right foot up). Walking cycles 5, 0, 6, 0.
Needs Pillow. From the repo root:
    python3 tools/robos.py frontend/assets preview.png
preview.png is an 8x enlargement of the strips for checking the drawing;
it doesn't belong in the repo.
"""
import sys
from pathlib import Path

from PIL import Image

OUT_DIR, PREVIEW = Path(sys.argv[1]), sys.argv[2]

C = {
    "o": (13, 23, 38, 255),       # outline
    "n": (26, 46, 73, 255),       # navy #1A2E49
    "N": (42, 62, 90, 255),       # navy light
    "g": (229, 168, 46, 255),     # gold #E5A82E
    "G": (244, 200, 98, 255),     # gold light
    "d": (184, 128, 24, 255),     # gold dark
    "b": (213, 216, 220, 255),    # body gray #D5D8DC
    "h": (240, 242, 245, 255),    # body highlight
    "s": (163, 171, 182, 255),    # body shade
    "v": (10, 17, 29, 255),       # visor
    "e": (79, 224, 240, 255),     # cyan eyes
    "E": (190, 248, 255, 255),    # eye shine
    "w": (205, 232, 255, 120),    # wing fill (translucent)
    "W": (235, 247, 255, 210),    # wing edge
    # the snake: blue and yellow (own shades, not the Python logo's)
    "p": (58, 116, 168, 255),     # blue
    "P": (98, 156, 208, 255),     # blue light
    "q": (36, 78, 122, 255),      # blue dark
    "y": (250, 208, 64, 255),     # yellow
    "Y": (255, 234, 150, 255),    # yellow light
    "z": (202, 152, 30, 255),     # yellow dark
    "r": (226, 76, 76, 255),      # tongue
}


def frame(skin, dy=0, wings="up", eyes="open", arms="down", legs=3, wide=0, lift=None, tongue=False):
    """skin: "abelha", "classico" or "cobra". lift: "l" or "r" raises that
    foot (walking); the opposite arm swings up. The snake has neither legs
    nor arms: lift shifts its coil and tail, and tongue sticks its tongue out."""
    bee = skin == "abelha"
    snake = skin == "cobra"
    im = Image.new("RGBA", (32, 32), (0, 0, 0, 0))
    px = im.load()

    def put(x, y, c):
        if 0 <= x < 32 and 0 <= y < 32:
            px[x, y] = C[c]

    def rect(x0, y0, x1, y1, c):
        for y in range(y0, y1 + 1):
            for x in range(x0, x1 + 1):
                put(x, y, c)

    def box(x0, y0, x1, y1, fill):
        """Filled box with a 1px outline and clipped corners."""
        rect(x0, y0, x1, y1, "o")
        rect(x0 + 1, y0 + 1, x1 - 1, y1 - 1, fill)
        for cx, cy in ((x0, y0), (x1, y0), (x0, y1), (x1, y1)):
            if 0 <= cx < 32 and 0 <= cy < 32:
                px[cx, cy] = (0, 0, 0, 0)

    feet = 29
    leg_top = feet - legs + 1
    body_bot = leg_top - 1
    body_top = body_bot - 8 + dy // 2
    head_bot = body_top - 1
    head_top = head_bot - 9
    hx0, hx1 = 9 - wide, 22 + wide
    bx0, bx1 = 10 - wide, 21 + wide
    # metal colors: fill, highlight, shade
    f, hi, sh = ("p", "P", "q") if snake else ("b", "h", "s")

    # ---- wings (behind everything; bees only) ----
    wy = head_bot - 1
    if not bee:
        shapes = []
    elif wings == "up":
        shapes = [(3, wy - 4, 9, wy + 1), (22, wy - 4, 28, wy + 1)]
    elif wings == "down":
        shapes = [(4, wy, 9, wy + 4), (22, wy, 27, wy + 4)]
    else:  # "high": fully raised, for the jump
        shapes = [(4, wy - 6, 9, wy), (22, wy - 6, 27, wy)]
    for x0, y0, x1, y1 in shapes:
        rect(x0, y0, x1, y1, "W")
        rect(x0 + 1, y0 + 1, x1 - 1, y1 - 1, "w")
        for cx, cy in ((x0, y0), (x1, y0), (x0, y1), (x1, y1)):
            px[cx, cy] = (0, 0, 0, 0)
        # vein
        mid = (y0 + y1) // 2
        for x in range(x0 + 1, x1):
            put(x, mid, "W")

    if snake:
        # ---- a coiled tail in place of legs and body ----
        sx = -1 if lift == "l" else (1 if lift == "r" else 0)
        # lower ring, the widest, on the floor
        cx0, cx1 = 7 - wide + sx, 24 + wide + sx
        ly0 = feet - 5
        # tail tip, behind the ring; walking swaps its side
        if lift == "r":
            rect(cx0 - 3, feet - 2, cx0 + 1, feet, "o")
            rect(cx0 - 2, feet - 1, cx0 + 1, feet - 1, "p")
            rect(cx0 - 4, feet - 4, cx0 - 3, feet - 2, "o")
            put(cx0 - 3, feet - 3, "p")
        else:
            rect(cx1 - 1, feet - 2, cx1 + 3, feet, "o")
            rect(cx1 - 1, feet - 1, cx1 + 2, feet - 1, "p")
            rect(cx1 + 3, feet - 4, cx1 + 4, feet - 2, "o")
            put(cx1 + 3, feet - 3, "p")
        box(cx0, ly0, cx1, feet, "p")
        rect(cx0 + 1, ly0 + 1, cx1 - 1, ly0 + 1, "P")
        rect(cx0 + 1, feet - 1, cx1 - 1, feet - 1, "q")
        for x in range(cx0 + 3, cx1 - 1, 4):
            put(x, ly0 + 3, "q")  # scales
        # upper ring, narrower, resting on the lower one
        ux0, ux1 = 10 - wide + sx // 2, 21 + wide + sx // 2
        box(ux0, body_top + 3, ux1, ly0 + 1, "p")
        rect(ux0 + 1, body_top + 4, ux1 - 1, body_top + 4, "P")
        # neck up to the head
        box(12, body_top - 1, 19, body_top + 4, "p")
        rect(13, body_top, 13, body_top + 3, "P")
        # yellow belly plates down the front
        for y in range(body_top, ly0 + 4):
            rect(14, y, 17, y, "y" if (y - body_top) % 2 == 0 else "z")
        put(14, body_top, "Y")
    else:
        # ---- legs + feet ----
        for side, lx in (("l", 12), ("r", 18)):
            foot = feet - 1 if lift == side else feet
            rect(lx, leg_top, lx + 1, foot - 1, "n" if bee else "s")
            rect(lx - 1, foot, lx + 2, foot, "o")
            put(lx, leg_top, "N" if bee else "b")

        if bee:
            # ---- body: gold/navy stripes ----
            box(bx0, body_top, bx1, body_bot, "g")
            stripes = ["G", "g", "n", "n", "g", "g", "n", "n", "d", "d"]
            for i, y in enumerate(range(body_top + 1, body_bot)):
                c = stripes[min(i, len(stripes) - 1)]
                rect(bx0 + 1, y, bx1 - 1, y, c)
            # stinger
            put(15, body_bot + 1, "o")
            put(16, body_bot + 1, "o")
        else:
            # ---- body: metal, with a chest panel (two lights and a slot) ----
            box(bx0, body_top, bx1, body_bot, "b")
            rect(bx0 + 1, body_top + 1, bx1 - 1, body_top + 1, "h")
            rect(bx0 + 1, body_bot - 1, bx1 - 1, body_bot - 1, "s")
            py0, py1 = body_top + 2, body_bot - 2
            if py1 - py0 >= 2:
                rect(bx0 + 2, py0, bx1 - 2, py1, "n")
                put(bx0 + 3, py0 + 1, "e")
                put(bx0 + 5, py0 + 1, "g")
                rect(bx1 - 5, py1 - 1, bx1 - 3, py1 - 1, "N")
            # waist joint
            rect(13, body_bot + 1, 18, body_bot + 1, "o")

        # ---- arms (down / out; raised arms are drawn after the head) ----
        ay = body_top + 2
        if arms == "down":
            for side, ax, outer in (("l", bx0 - 2, bx0 - 2), ("r", bx1 + 1, bx1 + 2)):
                # walking: the arm opposite the raised foot swings up a pixel
                a = ay - 1 if lift and lift != side else ay
                rect(ax, a, ax + 1, a + 3, "b")
                rect(outer, a, outer, a + 3, "s")
                rect(ax, a + 3, ax + 1, a + 3, "n")
        elif arms == "out":
            rect(bx0 - 3, ay + 1, bx0 - 1, ay + 2, "b")
            rect(bx1 + 1, ay + 1, bx1 + 3, ay + 2, "b")
            rect(bx0 - 3, ay + 2, bx0 - 1, ay + 2, "s")
            rect(bx1 + 1, ay + 2, bx1 + 3, ay + 2, "s")
            put(bx0 - 4, ay + 1, "n")
            put(bx0 - 4, ay + 2, "n")
            put(bx1 + 4, ay + 1, "n")
            put(bx1 + 4, ay + 2, "n")

    # ---- head ----
    if snake:
        # cobra hood: flares on both sides of the head, with a yellow spot
        for x0, x1 in ((hx0 - 3, hx0), (hx1, hx1 + 3)):
            box(x0, head_top + 2, x1, head_bot - 1, "p")
            rect(x0 + 1, head_top + 3, x1 - 1, head_top + 3, "P")
        put(hx0 - 2, head_top + 5, "y")
        put(hx1 + 2, head_top + 5, "y")
    elif not bee:
        # bolts on the sides of the head
        for ex0 in (hx0 - 2, hx1 + 1):
            rect(ex0, head_top + 3, ex0 + 1, head_top + 6, "s")
            rect(ex0, head_top + 3, ex0 + 1, head_top + 3, "o")
            rect(ex0, head_top + 6, ex0 + 1, head_top + 6, "o")
    box(hx0, head_top, hx1, head_bot, f)
    rect(hx0 + 1, head_top + 1, hx1 - 1, head_top + 1, hi)
    rect(hx0 + 1, head_bot - 1, hx1 - 1, head_bot - 1, sh)
    # visor
    vy = head_top + 3
    rect(hx0 + 2, vy, hx1 - 2, vy + 3, "v")
    # eyes (the snake's are yellow, with a slit pupil)
    eye, shine = ("y", "Y") if snake else ("e", "E")
    for ex in (13, 17):
        if eyes == "open":
            rect(ex, vy + 1, ex + 1, vy + 2, eye)
            put(ex, vy + 1, shine)
            if snake:
                put(ex + 1, vy + 1, "v")
                put(ex + 1, vy + 2, "v")
        elif eyes == "blink":
            rect(ex, vy + 2, ex + 1, vy + 2, eye)
        else:  # "happy" ^^
            put(ex, vy + 2, eye)
            put(ex + 1, vy + 1, eye)
            put(ex + 2, vy + 2, eye)
    if snake:
        # two little fangs under the visor, and the forked tongue
        put(14, vy + 4, "h")
        put(17, vy + 4, "h")
        if tongue:
            rect(15, head_bot + 1, 16, head_bot + 2, "r")
            put(14, head_bot + 3, "r")
            put(17, head_bot + 3, "r")

    # ---- raised arms, beside the head, in front of the wings ----
    if arms == "up" and not snake:
        ay = body_top + 2
        top = ay - 7
        # left: shoulder runs out from the body, then the forearm goes up
        rect(bx0 - 4, ay - 1, bx0 - 1, ay, "b")
        rect(bx0 - 4, ay, bx0 - 1, ay, "s")
        rect(bx0 - 5, top, bx0 - 4, ay, "b")
        rect(bx0 - 5, top, bx0 - 5, ay, "s")
        rect(bx0 - 5, top - 1, bx0 - 4, top - 1, "n")
        # right, mirrored
        rect(bx1 + 1, ay - 1, bx1 + 4, ay, "b")
        rect(bx1 + 1, ay, bx1 + 4, ay, "s")
        rect(bx1 + 4, top, bx1 + 5, ay, "b")
        rect(bx1 + 5, top, bx1 + 5, ay, "s")
        rect(bx1 + 4, top - 1, bx1 + 5, top - 1, "n")

    # ---- antennae ----
    if not bee:
        # a single one in the middle; its round tip is where the office
        # draws the status light
        rect(15, head_top - 2, 16, head_top - 1, sh)
        put(15, head_top - 1, "o")
        rect(14, head_top - 5, 17, head_top - 3, "o")
        tip, tip_hi = ("y", "Y") if snake else ("g", "G")
        rect(15, head_top - 5, 16, head_top - 3, tip)
        put(15, head_top - 5, tip_hi)
        return im
    # two with gold tips
    for base_x, tip_x in ((12, 10), (19, 21)):
        put(base_x, head_top - 1, "o")
        put((base_x + tip_x) // 2, head_top - 2, "o")
        rect(tip_x - 1 if tip_x < 16 else tip_x, head_top - 4, (tip_x if tip_x < 16 else tip_x + 1), head_top - 3, "g")
        put(tip_x - 1 if tip_x < 16 else tip_x, head_top - 4, "G")

    return im


def strip(skin):
    frames = [
        frame(skin, dy=0, wings="up", eyes="open", arms="down"),
        frame(skin, dy=0, wings="down", eyes="blink", arms="down", tongue=True),
        frame(skin, dy=2, wings="down", eyes="happy", arms="out", legs=2, wide=1),
        frame(skin, dy=0, wings="up", eyes="happy", arms="up"),
        frame(skin, dy=-1, wings="high", eyes="happy", arms="up", legs=4),
        frame(skin, wings="down", lift="l"),
        frame(skin, wings="down", lift="r"),
    ]
    im = Image.new("RGBA", (32 * len(frames), 32), (0, 0, 0, 0))
    for i, f in enumerate(frames):
        im.paste(f, (32 * i, 0))
    return im


rows = []
for skin, name in (("abelha", "robot.png"), ("classico", "robot_classico.png"), ("cobra", "robot_cobra.png")):
    im = strip(skin)
    im.save(OUT_DIR / name, optimize=True)
    rows.append(im)
largura = rows[0].width

# preview: every strip, 8x
prev = Image.new("RGBA", (largura + 8, 32 * len(rows) + 8 * len(rows)), (231, 225, 214, 255))
for r, img in enumerate(rows):
    prev.alpha_composite(img, (4, 4 + r * 40))
prev = prev.resize((prev.width * 8, prev.height * 8), Image.NEAREST)
prev.save(PREVIEW)
print("ok", [r.size for r in rows])
