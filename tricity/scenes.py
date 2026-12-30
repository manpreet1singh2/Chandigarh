"""Animated stick-figure scenes: a themed stage, a set piece and one to three acting characters.

Everything is drawn from skia primitives (no photos, stock clips or third-party art). The scene for a
script line is chosen in code from `line["art"]` and keywords in `line["text"]`/`head`.
"""
import math
import re
import zlib

import skia

from . import draw as d
from .draw import WHITE, clamp, ease, fill

SW, SH, GROUND = 936, 590, 505  # stage size in panel pixels and the y of the floor line inside it
PROP_K, PROP_X = .6, 392  # the set piece is the old illustration, shrunk and moved right

_SKIN = (0xFFFFE7CF, 0xFFF3CFA5, 0xFFD9A57A)
ROLES = {  # shirt, pants, hair kind, hair colour, accessory, size, skin
    "commuter": (0xFF2456E6, 0xFF2B3550, "short", 0xFF2A2020, "bag", 1.0, 1),
    "office": (0xFF7B5CD6, 0xFF2B3550, "long", 0xFF3A2418, "tie", 1.0, 0),
    "driver": (0xFFE4432D, 0xFF2B3550, "cap", 0xFF1B1B1F, "glasses", 1.0, 1),
    "cop": (0xFF4A6FA5, 0xFF2B3550, "police", 0xFF1B1B1F, "whistle", 1.0, 2),
    "student": (0xFF1E8A5A, 0xFF2B3550, "bun", 0xFF2A2020, "backpack", .86, 0),
    "teacher": (0xFFB05A9C, 0xFF3A3A4A, "long", 0xFF6B6A70, "book", 1.0, 1),
    "shop": (0xFFFFB000, 0xFF3A3A4A, "short", 0xFF1B1B1F, "apron", 1.0, 2),
    "customer": (0xFFE4432D, 0xFF2B3550, "long", 0xFF3A2418, "bag", 1.0, 0),
    "dad": (0xFF2456E6, 0xFF2B3550, "short", 0xFF1B1B1F, "none", 1.0, 1),
    "mom": (0xFFE4432D, 0xFF3A3A4A, "bun", 0xFF2A2020, "none", .95, 0),
    "kid": (0xFFFFB000, 0xFF2456E6, "short", 0xFF2A2020, "none", .62, 1),
    "tourist": (0xFFFF7A3C, 0xFF3A5A8A, "hat", 0xFFFFD27A, "camera", 1.0, 0),
    "traveller": (0xFF1E8A5A, 0xFF2B3550, "cap", 0xFF2456E6, "suitcase", 1.0, 1),
    "doctor": (0xFFFFFFFF, 0xFF3A5A8A, "short", 0xFF2A2020, "steth", 1.0, 1),
    "patient": (0xFF9CC7E8, 0xFF9CC7E8, "bun", 0xFF2A2020, "none", .95, 0),
    "cricketer": (0xFF2456E6, 0xFFFFFFFF, "cap", 0xFF2456E6, "none", 1.0, 1),
    "bowler": (0xFFE4432D, 0xFFFFFFFF, "cap", 0xFFE4432D, "none", 1.0, 2),
    "waiter": (0xFF1B1B1F, 0xFF1B1B1F, "short", 0xFF3A2418, "apron", 1.0, 1),
    "friend1": (0xFFE4432D, 0xFF2B3550, "short", 0xFF1B1B1F, "none", 1.0, 1),
    "friend2": (0xFF7B5CD6, 0xFF2B3550, "long", 0xFF3A2418, "none", 1.0, 0),
    "friend3": (0xFFFFB000, 0xFF2B3550, "cap", 0xFF1E8A5A, "none", 1.0, 2),
    "worker": (0xFFFF7A3C, 0xFF3A5A8A, "helmet", 0xFFFFD21A, "none", 1.0, 2),
    "citizen": (0xFF2456E6, 0xFF2B3550, "short", 0xFF2A2020, "none", 1.0, 1),
    "clerk": (0xFF5C6B8A, 0xFF2B3550, "long", 0xFF2A2020, "glasses", 1.0, 0),
    "umbrella": (0xFF1E8A5A, 0xFF2B3550, "short", 0xFF2A2020, "none", 1.0, 1),
}


def _perp(a, b, w):
    dx, dy = b[0] - a[0], b[1] - a[1]
    n = max(1.0, math.hypot(dx, dy))
    return -dy / n * w, dx / n * w


def _pose(act, t):
    """Returns hip, lean, feet, hands, extra for an action. Units match draw.host (ground y=0, up is negative)."""
    bob = math.sin(t * 3.1) * 3
    hip, lean = [0, -190 + bob * .4], 4
    feet = [(-34, 0), (38, 0)]
    hands = [(-70, -205 + bob), (78, -215 + bob)]
    ex = {}
    if act == "walk" or act == "carry":
        ph = t * 7
        feet = [(62 * math.sin(ph), -max(0, 34 * math.cos(ph))), (-62 * math.sin(ph), -max(0, -34 * math.cos(ph)))]
        hands = [(-58 * math.sin(ph) + 6, -222), (58 * math.sin(ph) + 6, -222)]
        hip[1] += abs(math.cos(ph)) * 8 - 6
        lean = 12
        if act == "carry":
            hands[1] = (56, -118)
    elif act in ("sit", "drive", "eat", "read", "phone_sit"):
        hip = [0, -98 + bob * .3]
        feet = [(104, 0), (132, 0)]
        hands = [(70, -150), (96, -140)]
        lean = 2
        if act == "drive":
            hands = [(110, -250), (116, -236)]
        elif act == "eat":
            k = (math.sin(t * 3) + 1) / 2
            hands = [(80, -160), (100 + 20 * k, -220 - 110 * k)]
        elif act == "read":
            hands = [(100, -236), (116, -250)]
        elif act == "phone_sit":
            hands = [(80, -150), (66, -300)]
    elif act == "cheer":
        j = abs(math.sin(t * 4.6))
        hip[1] -= 70 * j
        hands = [(-92, -420 - 30 * j), (92, -420 - 30 * j)]
        feet = [(-46 - 14 * j, 0), (46 + 14 * j, 0)]
        lean = 0
    elif act == "dance":
        s = math.sin(t * 6)
        hip[0] += 16 * s
        hip[1] -= 14 * abs(s)
        hands = [(-90, -400 + 60 * s), (96, -400 - 60 * s)]
        feet = [(-40 + 10 * s, 0), (44 + 10 * s, 0)]
        lean = 6 * s
    elif act == "clap":
        k = abs(math.sin(t * 8))
        hands = [(30 + 20 * k, -290), (66 - 14 * k, -286)]
    elif act == "wave":
        hands[1] = (104 + 30 * math.sin(t * 9), -440)
        lean = -2
    elif act == "point":
        k = d.pop(t, .1)
        hands[1] = (80 + 100 * k, -230 - 100 * k + math.sin(t * 6) * 4)
        lean = 10
    elif act == "stop":  # traffic cop palm out
        hands[1] = (150, -330)
        lean = 2
    elif act == "camera":
        hands = [(56, -346), (74, -330)]
        lean = -3
        ex["flash"] = (t % 1.6) < .1
    elif act == "phone":
        hands[1] = (58, -310)
        hands[0] = (-30, -190)
    elif act == "serve":
        hands = [(88, -270), (130, -280)]
        lean = 6
    elif act == "hammer":
        sw = abs(math.sin(t * 5))
        hands = [(80 + 30 * sw, -300 + 130 * sw), (104 + 30 * sw, -296 + 130 * sw)]
        lean = 8
        ex["tool"] = sw
    elif act == "bat":
        sw = (t * .9) % 2.4
        a = -70 + 140 * ease(sw / .5) if sw < .5 else 70 - 14 * ease((sw - .5) / 1.2)
        hands = [(70, -250), (96, -246)]
        ex["bat"] = a
        lean = 8
    elif act == "bowl":
        sw = (t * .8) % 2.4
        hands[1] = (30 + 80 * math.cos(sw * 2.6) , -330 + 160 * math.sin(sw * 2.6) * -1)
        lean = 14
    elif act == "plant":
        hip[1] += 8
        lean = 34
        hands = [(96, -86 + 10 * math.sin(t * 4)), (122, -80)]
    elif act == "umbrella":
        hands = [(-60, -205), (50, -340)]
        lean = 0
    elif act == "check":  # looks at wrist watch
        hands = [(-70, -205), (60, -300 + 6 * math.sin(t * 5))]
    elif act == "shrug":
        k = ease(t / .3)
        hands = [(-122 * k, -286), (122 * k, -286)]
        lean = 0
    elif act == "think":
        hands[1] = (44, -352 + math.sin(t * 4) * 4)
        lean = -4
    return hip, lean, feet, hands, ex


def actor(pen, x, ground, t, role, act="stand", face=1, s=.6, tint=None):
    shirt, pants, hair, hairc, acc, size, sk = ROLES[role]
    skin = _SKIN[sk]
    c = pen.c
    hip, lean, feet, hands, ex = _pose(act, t)
    c.save()
    c.translate(x, ground)
    c.scale(face * s * size, s * size)
    lw, line = 11, d.INK
    a = math.radians(lean)
    sh = (hip[0] + math.sin(a) * 140, hip[1] - math.cos(a) * 140)
    head = (sh[0] + math.sin(a) * 74 + 4, sh[1] - 74 + math.sin(t * 2.3) * 2)
    seated = act in ("sit", "drive", "eat", "read", "phone_sit")
    if not seated:
        c.drawOval(skia.Rect.MakeLTRB(-84, -8, 84, 12), fill(0x26000000))
    # suitcase / bag drawn behind the body when carried
    if acc == "backpack":
        pen.rect(sh[0] - 70, sh[1] - 6, 50, 90, 14, 6, line, 0xFFE4432D)
    for f in feet:
        knee, f2 = d._ik(hip, f, 100, 102, -1)
        pen.poly([hip, knee, f2, (f2[0] + 28, f2[1])], lw + 3, pants if pants != 0xFFFFFFFF else 0xFFDDE3EE)
        pen.poly([hip, knee, f2, (f2[0] + 28, f2[1])], 4, line)
    # torso
    px, py = _perp(hip, sh, 1)
    sw_, hw_ = 30, 24
    tor = [(sh[0] + px * sw_, sh[1] + py * sw_), (sh[0] - px * sw_, sh[1] - py * sw_),
           (hip[0] - px * hw_, hip[1] - py * hw_), (hip[0] + px * hw_, hip[1] + py * hw_)]
    pen.poly(tor, 6, line, close=True, fillc=shirt)
    if acc == "tie":
        pen.poly([(sh[0] + 22, sh[1] + 10), (sh[0] + 30, sh[1] + 70), (sh[0] + 22, sh[1] + 86), (sh[0] + 14, sh[1] + 70)], 4, line, True, d.BRICK)
    if acc == "apron":
        pen.poly([(sh[0] - 16, sh[1] + 34), (sh[0] + 22, sh[1] + 34), (hip[0] + 28, hip[1] + 40), (hip[0] - 22, hip[1] + 40)], 5, line, True, 0xFFF4F0E6 if pants != 0xFF1B1B1F else 0xFFFFFFFF)
    if acc == "steth":
        pen.curve([(sh[0] - 14, sh[1] + 4), (sh[0] - 6, sh[1] + 64), (sh[0] + 20, sh[1] + 64), (sh[0] + 20, sh[1] + 4)], 5, 0xFF2B3550)
        pen.oval(sh[0] + 6, sh[1] + 76, 9, width=4, fillc=0xFFB9C4D8)
    if acc == "bag":
        pen.poly([(sh[0] + 26, sh[1] - 4), (hip[0] - 36, hip[1] + 6)], 5, line)
        pen.rect(hip[0] - 62, hip[1] - 6, 58, 50, 10, 6, line, 0xFF8A5A2B)
    if acc == "book":
        pass
    # arms
    for i, h in enumerate(hands):
        el, h2 = d._ik((sh[0], sh[1] + 16), h, 88, 88, 1 if i else -1)
        pen.poly([(sh[0], sh[1] + 16), el, h2], lw, line)
        pen.oval(h2[0], h2[1], 11, width=0, fillc=line)
    h0, h1 = hands
    # hand-held items
    if acc == "suitcase" and act in ("carry", "walk", "stand", "point"):
        sx, sy = (h1[0], h1[1]) if act == "carry" else (62, -60)
        pen.rect(sx - 36, sy, 72, 78, 10, 6, line, 0xFFE4432D)
        pen.poly([(sx - 14, sy), (sx - 14, sy - 14), (sx + 14, sy - 14), (sx + 14, sy)], 5, line)
        pen.poly([(sx - 36, sy + 34), (sx + 36, sy + 34)], 4, 0xFFFFB000)
    if act == "camera":
        pen.rect(h1[0] - 4, h1[1] - 28, 62, 44, 8, 6, line, 0xFF2B3550)
        pen.oval(h1[0] + 56, h1[1] - 6, 14, width=5, fillc=0xFF9CC7E8)
        if ex.get("flash"):
            pen.oval(h1[0] + 56, h1[1] - 6, 46, width=0, fillc=0xAAFFFFFF)
    if act in ("phone", "phone_sit"):
        pen.rect(h1[0] - 4, h1[1] - 38, 30, 52, 6, 5, line, 0xFF2B3550)
        pen.rect(h1[0] + 1, h1[1] - 32, 20, 36, 3, 0, fillc=0xFF9CC7E8)
    if act == "check":
        pen.oval(h1[0], h1[1] + 6, 11, width=4, fillc=0xFFFFB000)
    if act in ("serve",):
        pen.poly([(h0[0] - 20, h0[1]), (h1[0] + 50, h1[1])], 7, line)
        pen.rect(h1[0] - 4, h1[1] - 40, 36, 38, 6, 5, line, WHITE)
        pen.poly([(h1[0] + 28, h1[1] - 26), (h1[0] + 46, h1[1] - 22)], 5, line)
    if act == "hammer":
        k = ex["tool"]
        pen.poly([h1, (h1[0] + 70, h1[1] - 90 + 60 * k)], 9, 0xFFB9894A)
        pen.rect(h1[0] + 52, h1[1] - 120 + 60 * k, 56, 30, 6, 5, line, 0xFF6B6A70)
    if act == "bat":
        ang = math.radians(ex["bat"] - 40)
        bx, by = (h0[0] + h1[0]) / 2, (h0[1] + h1[1]) / 2
        e = (bx + math.sin(ang) * 230, by - math.cos(ang) * 230)
        pen.poly([(bx - math.sin(ang) * 30, by + math.cos(ang) * 30), e], 22, 0xFFE2B878)
        pen.poly([(bx - math.sin(ang) * 30, by + math.cos(ang) * 30), e], 5, line)
    if act == "bowl":
        pen.oval(h1[0], h1[1] - 16, 16, width=5, fillc=d.BRICK)
    if act == "umbrella":
        ux, uy = h1[0], h1[1]
        pen.poly([(ux, uy + 30), (ux, uy - 90)], 7, line)
        pen.poly([(ux - 130, uy - 90), (ux - 70, uy - 170), (ux + 70, uy - 170), (ux + 130, uy - 90), (ux + 65, uy - 108), (ux, uy - 90), (ux - 65, uy - 108)],
                 6, line, True, 0xFFE4432D)
    if act == "read":
        pen.rect(h1[0] - 24, h1[1] - 40, 52, 66, 6, 5, line, WHITE)
        for k in range(3):
            pen.poly([(h1[0] - 12, h1[1] - 26 + k * 16), (h1[0] + 16, h1[1] - 26 + k * 16)], 4, d.GREY)
    if acc == "book" and act in ("stand", "walk", "point", "think"):
        pen.rect(h0[0] - 20, h0[1] - 30, 44, 56, 6, 5, line, 0xFF2456E6)
    # head
    pen.oval(head[0], head[1], 58, 60, lw - 2, line, skin)
    hx, hy = head
    hp = skia.Path()
    if hair == "short":
        hp.moveTo(hx - 58, hy + 6).quadTo(hx - 66, hy - 84, hx + 6, hy - 66).quadTo(hx + 46, hy - 62, hx + 56, hy - 18).lineTo(hx + 8, hy - 36).quadTo(hx - 26, hy - 18, hx - 40, hy + 14).close()
    elif hair == "long":
        hp.moveTo(hx - 58, hy + 70).quadTo(hx - 74, hy - 90, hx + 6, hy - 68).quadTo(hx + 46, hy - 62, hx + 54, hy - 14).lineTo(hx + 6, hy - 36).quadTo(hx - 24, hy - 10, hx - 36, hy + 70).close()
    elif hair == "bun":
        hp.moveTo(hx - 56, hy + 6).quadTo(hx - 62, hy - 80, hx + 6, hy - 66).quadTo(hx + 44, hy - 62, hx + 54, hy - 16).lineTo(hx + 8, hy - 34).quadTo(hx - 24, hy - 14, hx - 38, hy + 12).close()
        pen.oval(hx - 20, hy - 86, 24, width=6, color=line, fillc=hairc)
    if hair in ("short", "long", "bun"):
        c.drawPath(hp, fill(hairc))
        c.drawPath(hp, d.ink(5, line, 0, 0))
    elif hair == "cap":
        pen.poly([(hx - 58, hy - 14), (hx - 52, hy - 60), (hx + 4, hy - 82), (hx + 52, hy - 44), (hx + 58, hy - 16)], 6, line, True, hairc)
        pen.poly([(hx + 40, hy - 24), (hx + 98, hy - 16), (hx + 92, hy - 4), (hx + 44, hy - 8)], 5, line, True, hairc)
    elif hair == "hat":
        pen.poly([(hx - 100, hy - 30), (hx + 100, hy - 30), (hx + 60, hy - 46), (hx + 34, hy - 100), (hx - 34, hy - 100), (hx - 60, hy - 46)], 6, line, True, hairc)
    elif hair == "helmet":
        pen.poly([(hx - 66, hy - 18), (hx - 56, hy - 68), (hx, hy - 90), (hx + 56, hy - 68), (hx + 70, hy - 18)], 6, line, True, hairc)
        pen.poly([(hx - 70, hy - 18), (hx + 82, hy - 18)], 9, line)
    elif hair == "police":
        pen.poly([(hx - 60, hy - 28), (hx - 50, hy - 92), (hx + 52, hy - 92), (hx + 60, hy - 28)], 6, line, True, 0xFF2B3E66)
        pen.poly([(hx + 40, hy - 36), (hx + 100, hy - 28), (hx + 96, hy - 16), (hx + 44, hy - 20)], 5, line, True, 0xFF1B1B1F)
        pen.oval(hx, hy - 62, 9, width=0, fillc=d.MARIGOLD)
    blink = .12 if (t % 3.3) < .12 else 1
    for ex_ in (8, 32):
        pen.oval(hx + ex_, hy - 8, 6, 11 * blink, 0, fillc=d.INK)
    if acc == "glasses":
        for ex_ in (8, 32):
            pen.oval(hx + ex_, hy - 8, 15, width=4, color=line)
    mx, my = hx + 20, hy + 24
    c.drawPath(skia.Path().moveTo(mx - 17, my - 3).quadTo(mx, my + 14 + 5 * abs(math.sin(t * 8)), mx + 17, my - 3).quadTo(mx, my + 5, mx - 17, my - 3), fill(d.INK))
    if acc == "whistle":
        pen.oval(mx + 20, my + 4, 9, width=4, fillc=d.MARIGOLD)
    if acc == "camera" and act != "camera":
        pen.curve([(sh[0] - 20, sh[1]), (sh[0] + 6, sh[1] + 60), (sh[0] + 34, sh[1]), ], 4)
        pen.rect(sh[0] - 6, sh[1] + 46, 46, 34, 7, 5, line, 0xFF2B3550)
    c.restore()


# ---------------------------------------------------------------- set pieces
def car(p, x, y, t, col=d.BRICK, driver=None, bounce=True, s=1.0):
    """Side-view car facing right; x,y is the centre of the ground contact. `driver` is a role or None."""
    c = p.c
    b = (2.5 * math.sin(t * 18)) if bounce else 0
    c.save()
    c.translate(x, y + b)
    c.scale(s, s)
    p.poly([(-170, -70), (-160, -128), (-100, -138), (-62, -210), (60, -210), (110, -138), (168, -128), (176, -70)], 8, d.INK, True, col)
    p.poly([(-54, -196), (-86, -140), (-8, -140), (-8, -196)], 5, d.INK, True, 0xFFCFE9FA)
    p.poly([(4, -196), (4, -140), (92, -140), (58, -196)], 5, d.INK, True, 0xFFCFE9FA)
    if driver:
        c.save()
        c.clipRect(skia.Rect.MakeLTRB(-90, -212, 100, -138))
        actor(p, -20, -66, t, driver, "drive", 1, .40)
        c.restore()
        p.poly([(-54, -196), (-86, -140), (-8, -140), (-8, -196)], 5, d.INK)
        p.poly([(4, -196), (4, -140), (92, -140), (58, -196)], 5, d.INK)
    p.rect(-176, -90, 352, 44, 12, 8, d.INK, col)
    p.rect(160, -86, 18, 16, 5, 0, fillc=d.MARIGOLD)
    p.rect(-178, -86, 12, 16, 5, 0, fillc=0xFFFF3B30)
    for wx in (-100, 100):
        p.oval(wx, -34, 40, width=8, fillc=d.INK)
        p.oval(wx, -34, 15, width=0, fillc=d.GREY)
        a = t * 14
        p.poly([(wx, -34), (wx + 28 * math.cos(a), -34 + 28 * math.sin(a))], 4, 0xFFB9C4D8)
    c.restore()


def traffic_light(p, x, t, state=None):
    p.rect(x - 5, -330, 10, 330, 4, 0, fillc=d.INK)
    p.rect(x - 34, -470, 68, 160, 18, 7, d.INK, 0xFF2B3550)
    st = state if state is not None else int((t / 1.4) % 3)
    for i, col in enumerate((0xFFFF3B30, 0xFFFFB000, 0xFF2FBF82)):
        on = i == st
        if on:
            d.glow(p.c, x, -434 + i * 48, 60, col, 0x66)
        p.oval(x, -434 + i * 48, 17, width=0, fillc=col if on else 0xFF4A4F63)


def lamp(p, x, t=0, on=False):
    p.rect(x - 4, -300, 8, 300, 3, 0, fillc=d.INK)
    p.poly([(x, -300), (x + 40, -300)], 8, d.INK)
    if on:
        d.glow(p.c, x + 40, -290, 90, d.MARIGOLD, 0x66)
    p.oval(x + 40, -288, 13, width=4, fillc=d.MARIGOLD)


def bus_stop(p, x):
    p.rect(x - 5, -300, 10, 300, 3, 0, fillc=d.INK)
    p.rect(x - 44, -360, 88, 66, 10, 6, d.INK, 0xFF2456E6)
    p.text("BUS", x, -312, 32, d.WHITE, "Bold")
    p.rect(x + 70, -112, 150, 14, 5, 5, d.INK, 0xFFB9894A)
    p.poly([(x + 86, -98), (x + 86, 0)], 6, d.INK)
    p.poly([(x + 204, -98), (x + 204, 0)], 6, d.INK)


def table(p, x, w=200, t=0, cups=True):
    p.poly([(x - w / 2 + 20, -140), (x - w / 2 + 10, 0)], 8, d.INK)
    p.poly([(x + w / 2 - 20, -140), (x + w / 2 - 10, 0)], 8, d.INK)
    p.rect(x - w / 2, -156, w, 20, 8, 7, d.INK, 0xFFE2B878)
    if cups:
        for dx in (-w * .26, w * .26):
            p.rect(dx + x - 20, -196, 40, 40, 8, 5, d.INK, WHITE)
            for k in range(2):
                sx = dx + x - 8 + k * 16
                p.curve([(sx, -206), (sx + 8 * math.sin(t * 3 + k), -228), (sx - 6, -246)], 4, 0xFFB9C4D8)


def chair(p, x, face=1):
    p.poly([(x - 40 * face, -98), (x + 40 * face, -98)], 9, d.INK)
    p.poly([(x - 40 * face, -98), (x - 40 * face, -230)], 9, d.INK)
    p.poly([(x - 34 * face, -98), (x - 34 * face, 0)], 7, d.INK)
    p.poly([(x + 36 * face, -98), (x + 36 * face, 0)], 7, d.INK)


def bench(p, x):
    p.rect(x - 90, -110, 180, 16, 6, 6, d.INK, 0xFFB9894A)
    p.rect(x - 90, -190, 180, 16, 6, 6, d.INK, 0xFFB9894A)
    p.poly([(x - 76, -110), (x - 76, 0)], 7, d.INK)
    p.poly([(x + 76, -110), (x + 76, 0)], 7, d.INK)
    p.poly([(x - 80, -190), (x - 80, -110)], 6, d.INK)
    p.poly([(x + 80, -190), (x + 80, -110)], 6, d.INK)


def confetti(p, t, x0, x1, y0=-560, n=22):
    cols = (d.BRICK, d.MARIGOLD, 0xFF2456E6, 0xFF2FBF82, 0xFFB05AD6)
    for i in range(n):
        ph = (t * .5 + i * .137) % 1
        x = x0 + (x1 - x0) * ((i * 0.6180339) % 1) + 18 * math.sin(t * 3 + i)
        y = y0 + ph * 560
        p.rect(x, y, 12, 8, 2, 0, fillc=cols[i % 5])


def coins(p, t, x, y):
    for i in range(3):
        ph = (t * .8 + i / 3) % 1
        p.oval(x + (i - 1) * 40, y - ph * 150, 15, width=4, fillc=d.MARIGOLD)
        p.text("₹", x + (i - 1) * 40, y - ph * 150 + 7, 18, d.INK, "Bold")


def stars(p, t, n=26):
    for i in range(n):
        x, y = (i * 191) % SW, 20 + (i * 67) % 300
        p.oval(x, y, 2.4 + (i % 3), width=0, fillc=0x66FFFFFF if int(t * 2 + i) % 3 else 0xCCFFFFFF)


def spotlights(p, t, x0=300, x1=860):
    cols = (0xFFE4432D, 0xFFFFB000, 0xFF2456E6, 0xFF2FBF82)
    for i, col in enumerate(cols):
        bx = x0 + (x1 - x0) * i / 3
        a = math.sin(t * 1.6 + i * 1.3) * 90
        path = skia.Path().moveTo(bx, -GROUND).lineTo(bx + a - 70, 0).lineTo(bx + a + 70, 0).close()
        p.c.drawPath(path, skia.Paint(Color=(col & 0xFFFFFF) | 0x33000000, AntiAlias=True))


def kite(p, t, x, y):
    k = (x + 14 * math.sin(t * 1.5), y + 10 * math.sin(t * 2))
    p.poly([(k[0], k[1] - 44), (k[0] + 30, k[1]), (k[0], k[1] + 44), (k[0] - 30, k[1])], 5, d.INK, True, d.BRICK)
    p.curve([(k[0], k[1] + 44), (k[0] + 30, k[1] + 120), (k[0] - 20, k[1] + 200), (x - 120, -190)], 3, d.INK)


def ball(p, t, x0, x1):
    k = abs(math.sin(t * 2.4))
    p.oval(x0 + (x1 - x0) * (t * .4 % 1), -30 - 140 * k, 18, width=5, fillc=d.BRICK)


def boat_wake(p, t, y=-20):
    for i in range(3):
        p.curve([(380 + i * 120 + 8 * math.sin(t * 2), y - i * 4), (420 + i * 120, y - 10), (460 + i * 120, y)], 4, d.COBALT)


# ---------------------------------------------------------------- backdrops
THEMES = {  # sky top, sky bottom, ground, ground line, skyline tint, kind of horizon
    "street": (0xFFBFD8F2, 0xFFEAF3FC, 0xFFB9C3D2, 0xFF8F9AAE, 0xFFD2DFF0, "city"),
    "park": (0xFFBFE0F5, 0xFFEFF8FD, 0xFFB5DA9E, 0xFF8EBB78, 0xFFCFE6C4, "trees"),
    "water": (0xFFFFDDBA, 0xFFFFF1DE, 0xFFC8D8A6, 0xFFA2B97E, 0xFFE9D2BC, "hills"),
    "indoor": (0xFFF6E8D0, 0xFFF1DFC0, 0xFFD6B889, 0xFFB5946A, 0xFFEBD6B0, "window"),
    "night": (0xFF151D45, 0xFF35306B, 0xFF262B52, 0xFF3C4175, 0xFF232A5A, "city"),
    "field": (0xFFBFE0F5, 0xFFEFF8FD, 0xFF9FD08A, 0xFF7FB36B, 0xFFCFE6C4, "trees"),
    "sky": (0xFFA9CBF0, 0xFFE9F3FC, 0xFFC4CEDC, 0xFF98A4B8, 0xFFD6E2F2, "city"),
    "rain": (0xFF9FB1C8, 0xFFD0DAE6, 0xFFA6B2C2, 0xFF7E8CA2, 0xFFB9C6D8, "city"),
}


def _grad(c, x, y, w, h, c1, c2):
    p = skia.Paint()
    p.setShader(skia.GradientShader.MakeLinear([(x, y), (x, y + h)], [c1, c2]))
    c.drawRect(skia.Rect.MakeXYWH(x, y, w, h), p)


def backdrop(pen, theme, t, pan):
    c = pen.c
    top, bot, gnd, gl, tint, hz = THEMES[theme]
    ext = 120  # extra width so camera pans never show an edge
    _grad(c, -ext, -ext, SW + 2 * ext, GROUND + ext, top, bot)
    if theme == "night":
        stars(pen, t)
        pen.oval(120, 90, 44, width=0, fillc=0xFFFFF1C4)
        pen.oval(138, 80, 40, width=0, fillc=0xFF1B2250)
    elif theme not in ("indoor",):
        d.glow(c, 780, 90, 150, d.MARIGOLD, 0x55)
        pen.oval(780, 90, 34, width=0, fillc=0xFFFFD35A)
        for i, (cx, cy, r) in enumerate(((140, 120, 1.0), (520, 70, .8), (880, 190, .9))):
            x = (cx + t * 6 * (1 + i * .3)) % (SW + 300) - 150
            for dx, dy, rr in ((-34, 4, 26), (0, -10, 34), (36, 4, 28)):
                pen.oval(x + dx * r, cy + dy * r, rr * r, rr * r * .72, 0, fillc=0xCCFFFFFF)
    # horizon silhouette, slides with the camera at half speed
    o = -pan * .5
    if hz == "city":
        for i in range(14):
            bw, bh = 60 + (i * 37) % 50, 110 + (i * 53) % 150
            bx = -100 + i * 96 + o
            pen.rect(bx, GROUND - bh - 40, bw, bh + 40, 4, 0, fillc=tint)
            if theme == "night":
                for k in range(4):
                    for m in range(3):
                        if (i + k + m) % 3:
                            pen.rect(bx + 10 + m * 16, GROUND - bh - 24 + k * 30, 8, 12, 2, 0, fillc=0xAAFFD35A)
    elif hz == "trees":
        for i in range(10):
            bx = -60 + i * 110 + o
            pen.oval(bx, GROUND - 70 - (i % 3) * 22, 70, 60 + (i % 2) * 14, 0, fillc=tint)
    elif hz == "hills":
        pen.poly([(-140 + o, GROUND - 40), (100 + o, GROUND - 190), (300 + o, GROUND - 70), (540 + o, GROUND - 230), (760 + o, GROUND - 80), (1060 + o, GROUND - 190), (1100 + o, GROUND - 40)], 0, d.INK, True, tint)
    elif hz == "window":
        pen.rect(-ext, 0, SW + 2 * ext, GROUND - 24, 0, 0, fillc=0xFFF3E2C3)
        pen.rect(430 + o, 80, 250, 220, 14, 8, d.INK, 0xFFCFE3F7)
        pen.poly([(555 + o, 80), (555 + o, 300)], 6, d.INK)
        pen.poly([(430 + o, 190), (680 + o, 190)], 6, d.INK)
        pen.rect(130 + o, 110, 120, 150, 8, 7, d.INK, 0xFFFFF7E0)
        pen.oval(190 + o, 170, 22, width=5, fillc=d.MARIGOLD)
        pen.poly([(150 + o, 240), (190 + o, 200), (230 + o, 240)], 5, d.LEAF)
    c.drawRect(skia.Rect.MakeLTRB(-ext, GROUND, SW + ext, SH + ext), fill(gnd))
    c.drawRect(skia.Rect.MakeLTRB(-ext, GROUND - 3, SW + ext, GROUND + 5), fill(gl))
    for i in range(-2, 12):  # floor marks that slide so the camera feels alive
        x = (i * 120 - (t * 26 + pan) % 120)
        c.drawLine(x, GROUND + 50, x + 50, GROUND + 50, skia.Paint(Color=gl, StrokeWidth=5, AntiAlias=True))


# ---------------------------------------------------------------- scene library
def C(role, x0, x1, act, dur=1.1, face=1, s=.6, delay=0.0, sit=None):
    return dict(role=role, x0=x0, x1=x1, act=act, dur=dur, face=face, s=s, delay=delay)


def _cast(pen, cast, t):
    for m in sorted(cast, key=lambda m: m["s"] * 0 + m["x1"]):
        k = ease((t - m["delay"]) / m["dur"]) if m["x0"] != m["x1"] else 1
        x = m["x0"] + (m["x1"] - m["x0"]) * k
        moving = m["x0"] != m["x1"] and 0 < k < 1
        face = (1 if m["x1"] >= m["x0"] else -1) if moving else m["face"]
        act = ("carry" if m["act"] in ("carry",) else "walk") if moving else m["act"]
        if m["x0"] != m["x1"] and t < m["delay"]:
            continue
        actor(pen, x, 0, t + m["delay"] * .3 + zlib.crc32(m["role"].encode()) % 7 * .31, m["role"], act, face, m["s"])


def _prop(pen, art, line, t, alpha=1.0, k=PROP_K, x=PROP_X):
    c = pen.c
    c.save()
    c.translate(x - 330 * k, 0)
    c.scale(k, k)
    if art == "calendar":
        d.calendar(pen, t, line.get("big", ""), line.get("small", ""))
    else:
        d.PROPS.get(art, d.PROPS["sectors"])(pen, t)
    c.restore()


def sc_commute(pen, line, t, art):
    bus_stop(pen, 470)
    _prop(pen, "bus", line, t, x=520, k=.5)
    return [C("commuter", 120, 560, "walk", 2.2, s=.58), C("office", -60, 380, "phone", 1.6, s=.58, delay=.2)]


def sc_clock(pen, line, t, art):
    _prop(pen, "clock", line, t, k=.5, x=600)
    return [C("commuter", 560, 560, "check", 1.0, -1, .62), C("office", 780, 400, "carry", 2.2, -1, .58, .3)]


def sc_drive(pen, line, t, art):
    traffic_light(pen, 760, t)
    x = -260 + 700 * ease(t / 2.2) + 20 * math.sin(t)
    car(pen, x, -20, t, d.BRICK, "driver", s=.78)
    car(pen, 1200 - ease(t / 3) * 700, 40, t, 0xFF2456E6, None, s=.6)
    return [C("cop", 830, 830, "stop", face=-1, s=.62)]


def sc_cafe(pen, line, t, art):
    table(pen, 560, 230, t)
    chair(pen, 450)
    chair(pen, 670, -1)
    return [C("friend2", 450, 450, "eat", s=.56, face=1), C("friend1", 690, 690, "eat", s=.56, face=-1), C("waiter", 980, 800, "serve", 1.4, -1, .58, .2)]


def sc_night(pen, line, t, art):
    spotlights(pen, t)
    _prop(pen, "concert", line, t, k=.5, x=480)
    confetti(pen, t, 260, 900)
    return [C("friend1", 340, 340, "dance", s=.62), C("friend2", 520, 520, "cheer", s=.62), C("friend3", 700, 700, "dance", s=.62, face=-1), C("friend1", 860, 860, "clap", s=.52, face=-1)]


def sc_ticket(pen, line, t, art):
    confetti(pen, t, 260, 900)
    _prop(pen, "ticket", line, t, k=.46, x=610)
    return [C("friend2", -40, 300, "walk", 1.6, s=.6), C("friend3", 700, 460, "cheer", 1.4, -1, .6, .3), C("friend1", 790, 790, "clap", face=-1, s=.52)]


def sc_lake(pen, line, t, art):
    _prop(pen, "lake", line, t, k=.64, x=330)
    bench(pen, 800)
    return [C("mom", 150, 380, "walk", 3.0, s=.58), C("dad", 230, 540, "walk", 3.0, s=.6, delay=.1), C("kid", 320, 700, "wave", 3.0, s=.6, delay=.2)]


def sc_garden(pen, line, t, art):
    _prop(pen, "garden", line, t, k=.58, x=470)
    kite(pen, t, 780, -330)
    return [C("mom", 360, 360, "point", s=.6), C("kid", 560, 760, "cheer", 2.0, s=.6, delay=.3), C("dad", 880, 640, "wave", 1.8, -1, .6)]


def sc_tree(pen, line, t, art):
    _prop(pen, "tree", line, t, k=.58, x=500)
    return [C("kid", 480, 480, "plant", s=.6), C("mom", 820, 820, "wave", face=-1, s=.58)]


def sc_tour(pen, line, t, art):
    _prop(pen, art, line, t, k=.5, x=560)
    return [C("tourist", 200, 340, "camera", 1.4, s=.62), C("kid", 640, 470, "point", 1.3, -1, .6, .2)]


def sc_map(pen, line, t, art):
    _prop(pen, "city_map", line, t, k=.54, x=540)
    return [C("traveller", 130, 300, "carry", 1.6, s=.6), C("tourist", 700, 470, "point", 1.4, -1, .6, .3)]


def sc_calendar(pen, line, t, art):
    _prop(pen, "calendar", line, t, k=.5, x=570)
    return [C("mom", 230, 360, "point", 1.2, s=.6), C("dad", 140, 500, "walk", 1.6, 1, .6, .1), C("kid", 280, 280, "cheer", s=.5)]


def sc_school(pen, line, t, art):
    _prop(pen, "school", line, t, k=.6, x=520)
    return [C("student", 100, 380, "walk", 2.0, s=.6), C("teacher", 440, 440, "wave", face=1, s=.62), C("kid", 90, 260, "walk", 1.8, s=.55, delay=.2)]


def sc_doctor(pen, line, t, art):
    _prop(pen, "hospital", line, t, k=.54, x=540)
    return [C("doctor", 420, 420, "point", s=.62), C("patient", 150, 280, "walk", 1.4, s=.58)]


def sc_cricket(pen, line, t, art):
    for i in range(3):
        pen.rect(668 + i * 22, -150, 10, 150, 4, 4, d.INK, 0xFFE2B878)
    pen.poly([(664, -154), (698, -154)], 6, d.BRICK)
    pen.poly([(702, -154), (736, -154)], 6, d.BRICK)
    pen.rect(790, -60, 60, 50, 10, 5, d.INK, d.MARIGOLD)
    pen.oval(820, -100, 20, width=5, fillc=d.MARIGOLD)
    ball(pen, t, 800, 520)
    return [C("cricketer", 560, 560, "bat", s=.64, face=1), C("bowler", 830, 830, "bowl", s=.6, face=-1), C("friend3", 330, 330, "cheer", s=.56)]


def sc_shop(pen, line, t, art):
    art = art if art in ("rupee", "wallet", "shopping") else "rupee"
    coins(pen, t, 640, -250)
    pen.rect(480, -130, 360, 24, 8, 7, d.INK, 0xFFE2B878)
    pen.poly([(500, -106), (500, 0)], 8, d.INK)
    pen.poly([(820, -106), (820, 0)], 8, d.INK)
    _prop(pen, art, line, t, k=.42, x=520)
    return [C("shop", 770, 770, "wave", s=.62, face=-1), C("customer", 120, 340, "carry", 1.6, s=.6)]


def sc_travel(pen, line, t, art):
    _prop(pen, art if art in ("train", "flight") else "train", line, t, k=.5, x=400 + 40 * math.sin(t * .5))
    return [C("traveller", 140, 300, "carry", 1.6, s=.6), C("tourist", 820, 790, "wave", .6, s=.58, face=-1)]


def sc_work(pen, line, t, art):
    _prop(pen, art, line, t, k=.56, x=540)
    return [C("worker", 120, 300, "hammer" if art == "construction" else "point", 1.4, s=.62), C("worker", 760, 440, "point", 1.6, -1, .56, .2)]


def sc_office(pen, line, t, art):
    _prop(pen, art, line, t, k=.46, x=600)
    return [C("citizen", 120, 330, "walk", 1.6, s=.6), C("clerk", 520, 520, "point", s=.58, face=-1)]


def sc_phone(pen, line, t, art):
    _prop(pen, "phone", line, t, k=.5, x=610)
    return [C("citizen", 300, 300, "phone", s=.62), C("friend2", 470, 470, "think", s=.58, face=-1)]


def sc_weather(pen, line, t, art):
    _prop(pen, "weather", line, t, k=.5, x=560)
    for i in range(30):  # rain
        x = (i * 83 + t * 120) % (SW + 100) - 40
        y = ((t * 520 + i * 97) % GROUND) - GROUND
        pen.poly([(x, y), (x - 10, y + 30)], 4, 0xAA4C7DFF)
    return [C("umbrella", 140, 360, "umbrella", 1.5, s=.6), C("office", 880, 700, "umbrella", 1.5, -1, .56, .3)]


def sc_stroll(pen, line, t, art):
    _prop(pen, art, line, t, k=.46, x=600)
    return [C("citizen", 120, 330, "walk", 1.8, s=.6), C("office", 700, 480, "point", 1.4, -1, .58, .3)]


def sc_water_off(pen, line, t, art):
    return sc_work(pen, line, t, art)


# kind -> (theme, builder, default art)
SCENES = {
    "commute": ("street", sc_commute), "clock": ("street", sc_clock), "drive": ("street", sc_drive), "cafe": ("indoor", sc_cafe),
    "night": ("night", sc_night), "ticket": ("park", sc_ticket), "lake": ("water", sc_lake), "garden": ("park", sc_garden),
    "tree": ("park", sc_tree), "tour": ("park", sc_tour), "map": ("sky", sc_map), "calendar": ("park", sc_calendar),
    "school": ("park", sc_school), "doctor": ("sky", sc_doctor), "cricket": ("field", sc_cricket), "shop": ("indoor", sc_shop),
    "travel": ("sky", sc_travel), "work": ("sky", sc_work), "office": ("indoor", sc_office), "phone": ("sky", sc_phone),
    "weather": ("rain", sc_weather), "stroll": ("street", sc_stroll),
}
ART_KIND = {
    "bus": "commute", "clock": "clock", "road": "drive", "cafe": "cafe", "concert": "night", "ticket": "ticket", "lake": "lake",
    "garden": "garden", "tree": "tree", "rock_garden": "tour", "museum": "tour", "city_map": "map", "calendar": "calendar",
    "school": "school", "hospital": "doctor", "sports": "cricket", "rupee": "shop", "wallet": "shop", "shopping": "shop",
    "train": "travel", "flight": "travel", "electricity": "work", "water": "work", "construction": "work", "building": "office",
    "document": "office", "checklist": "office", "phone": "phone", "weather": "weather", "sectors": "stroll",
}
KEYWORDS = [  # (pattern, kind) tried in order, only for generic art
    (r"challan|red light|traffic|signal|police|parking|driving|driver|vehicle|\bcars?\b|helmet|jam|fuel|petrol", "drive"),
    (r"cricket|match|\bipl\b|stadium|sport|tournament|\bgame\b|football", "cricket"),
    (r"hospital|doctor|pgi|health|dengue|medical|vaccin|clinic", "doctor"),
    (r"school|student|exam|college|university|class|admission|teacher", "school"),
    (r"flight|airport|train|railway|station|travel|trip|journey", "travel"),
    (r"rain|weather|fog|cold|temperature|heat|monsoon|storm", "weather"),
    (r"night|party|club|concert|festival|diwali|new year|dj|music|show", "night"),
    (r"cafe|coffee|food|restaurant|eat|brunch|dinner|street food|menu", "cafe"),
    (r"lake|sukhna|boat|sunset|promenade", "lake"),
    (r"garden|park|family|kids|children|picnic|weekend", "garden"),
    (r"price|rupee|tax|fee|budget|cost|market|sale|discount|shop|\brs\b|₹", "shop"),
    (r"bus|metro|commut|route|ctu", "commute"),
    (r"tourist|visit|museum|heritage|rock garden|sightseeing|photo", "tour"),
    (r"water|electric|power|construction|road work|repair|supply|pipeline|cable", "work"),
]
GENERIC = {"sectors", "city_map", "document", "checklist", "phone", "clock", "building", "calendar", "road", "ticket", "rupee", "wallet"}


def pick(line):
    """Deterministically choose (kind, art) from line.art plus keywords in the line text."""
    art = line.get("art", "sectors")
    kind = ART_KIND.get(art, "stroll")
    if art in GENERIC or art not in ART_KIND:
        blob = f"{line.get('text', '')} {line.get('head', '')} {line.get('chip', '')}".lower()
        for pat, k in KEYWORDS:
            if re.search(pat, blob):
                if k != kind:
                    kind = k
                    art = {"drive": "road", "cricket": "sports", "doctor": "hospital", "school": "school", "travel": "train", "weather": "weather",
                           "night": "concert", "cafe": "cafe", "lake": "lake", "garden": "garden", "shop": "rupee", "commute": "bus",
                           "tour": "rock_garden", "work": "construction"}.get(k, art)
                break
    return kind, art


def camera(line, t):
    """Per-line camera: push-in, pan left or pan right. Returns scale, pan x."""
    mode = zlib.crc32(f"{line.get('art', '')}{line.get('head', '')}".encode()) % 3
    k = ease(t / 4.0)
    if mode == 0:
        return 1 + .07 * k, 0
    sign = 1 if mode == 1 else -1
    return 1.05, sign * (16 - 32 * k)


def draw_scene(pen, line, t, host=None):
    """Draw the animated scene for `line` into a (0,0,SW,SH) stage whose origin is the current canvas origin."""
    c = pen.c
    kind, art = pick(line)
    theme, build = SCENES[kind]
    sc, pan = camera(line, t)
    c.save()
    c.clipRect(skia.Rect.MakeWH(SW, SH))
    c.translate(SW * .55, GROUND)  # focus low-centre so the push-in keeps feet on screen
    c.scale(sc, sc)
    c.translate(-SW * .55 + pan, -GROUND)
    backdrop(pen, theme, t, pan)
    # everything below draws with y=0 at the floor
    c.save()
    c.translate(0, GROUND)
    gp = d.Pen(c, 0, 0)
    cast = build(gp, line, t, art)
    c.restore()
    c.save()
    c.translate(0, GROUND)
    _cast(gp, cast, t)
    c.restore()
    if host:
        host()
    c.restore()
