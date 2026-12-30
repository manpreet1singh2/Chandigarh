"""Turn a script plus narration into a finished 1080x1920 H.264/AAC reel, cover, story and carousel."""
import contextlib
import math
import re
import subprocess
from datetime import datetime, timedelta, timezone
from pathlib import Path

import numpy as np
import skia

from . import draw as d
from . import scenes
from .draw import H, W

FPS = 30
SAFE_X, SAFE_TOP, SAFE_BOTTOM = 72, 230, 1560  # Reels UI covers the area outside this
OUTRO = 1.3
WIPE = .4  # seconds the scene transition takes
PANEL = (72, 770, 936, scenes.SH)  # x, y, w, h of the illustration panel
FLOOR = 1300
HOST_X, HOST_S, HOST_ROOM, ART_K = 176, .72, 126, .92  # presenter stands left in the panel, artwork on the right
ACCENT = {"happening": 0xFFFF5A44, "where_to_go": 0xFF4C7DFF, "weekend": 0xFF2FBF82,
          "budget": d.MARIGOLD, "discoveries": 0xFFFF5A44, "updates": 0xFF4C7DFF}
MUTED = 0xFFB8C2E0
TAGLINE = "Chandigarh  |  Mohali  |  Panchkula"


def _accent(script):
    return ACCENT.get(script["pillar"], d.COBALT)


def _on(col):
    return d.INK if col == d.MARIGOLD else d.WHITE


def _date(script):
    if script.get("date"):
        return str(script["date"]).upper()
    return datetime.now(timezone(timedelta(hours=5, minutes=30))).strftime("%d %b %Y").upper()


@contextlib.contextmanager
def _fade(c, a):
    if a >= .999:
        yield
        return
    c.saveLayerAlpha(None, int(255 * d.clamp(a)))
    try:
        yield
    finally:
        c.restore()


def _brand_bar(pen, script, y=SAFE_TOP):
    d.mini_mark(pen, SAFE_X + 6, y + 2, 56)
    pen.text("UPDATE24", SAFE_X + 86, y + 30, 34, d.WHITE, "Bold", "left")
    pen.text("CHANDIGARH", SAFE_X + 86, y + 62, 24, MUTED, "SemiBold", "left")
    pen.text(_date(script), W - SAFE_X, y + 46, 30, d.WHITE, "SemiBold", "right")


def _category(pen, script, y=318, t=1.0, line=None, n=0, total=0):
    col = _accent(script)
    label = script["pillar_label"].upper()
    k = d.ease(t / .3)
    with pen.scaled(SAFE_X, y + 26, .85 + .15 * k):
        w = d.pill(pen, SAFE_X, y, 52, label, 28, col, _on(col), "Bold", 26)
    right = W - SAFE_X
    if total > 1:  # point counter, e.g. 2/5
        cw = d.font(28, "Bold").measureText(f"{n}/{total}") + 44
        with pen.scaled(right - cw / 2, y + 26, d.pop(t, .1, .3)):
            pen.rect(right - cw, y, cw, 52, 26, 3, 0x66FFFFFF, 0x22FFFFFF)
            pen.text(f"{n}/{total}", right - cw / 2, y + 26 + 10, 28, d.WHITE, "Bold")
        right -= cw + 14
    tag = (line or {}).get("label")
    if tag:  # logical step tag: WHAT HAPPENED, WHY IT MATTERS ...
        tag = str(tag).upper()
        size = 26
        while size > 18 and d.font(size, "Bold").measureText(tag) + 44 > right - SAFE_X - w - 14:
            size -= 2
        tw = d.font(size, "Bold").measureText(tag) + 44
        x = SAFE_X + w + 14
        if x + tw <= right + 1:
            with pen.scaled(x, y + 26, d.pop(t, .2, .3)):
                pen.rect(x, y, tw, 52, 26, 3, col, 0xFF0F1736)
                pen.text(tag, x + tw / 2, y + 26 + size * .36, size, d.WHITE, "Bold")
    return w


def _progress(pen, frac):
    pen.rect(SAFE_X, 204, W - 2 * SAFE_X, 8, 4, 0, fillc=0x33FFFFFF)
    if frac > 0:
        pen.rect(SAFE_X, 204, max(8, (W - 2 * SAFE_X) * frac), 8, 4, 0, fillc=d.MARIGOLD)


def _headline(pen, text, t, col, y=392, size=88, base=None):
    """Glass card with an accent edge. Returns the card bottom."""
    c = pen.c
    size, lines = d.fit(text, size, W - 2 * SAFE_X - 80, 2)
    h = 56 + len(lines) * size * 1.14
    k = d.ease(t / .38)
    dx = (1 - k) * 90
    with _fade(c, d.clamp(.2 + k)):
        c.save()
        c.translate(dx, 0)
        d.shadow(c, SAFE_X, y, W - 2 * SAFE_X, h, 30)
        d.gradient_rect(c, SAFE_X, y, W - 2 * SAFE_X, h, 30, 0xFF1D2C66, 0xFF111B3F)
        pen.rect(SAFE_X, y + 26, 12, h - 52, 6, 0, fillc=col)
        for i, ln in enumerate(lines):
            pen.text(ln, SAFE_X + 52, y + 28 + size * .82 + i * size * 1.14, size, d.WHITE, "Bold", "left")
        c.restore()
    return y + h


def _panel(pen, line, t, col, script, action=None, talking=True, prev=None):
    c = pen.c
    x, y, w, h = PANEL
    k = d.ease(t / .42) if prev is None else 1
    with _fade(c, d.clamp(.1 + k)):
        with pen.scaled(x + w / 2, y + h / 2, .93 + .07 * k):
            d.shadow(c, x, y, w, h, 38, 30, 18)
            d.gradient_rect(c, x, y, w, h, 38, 0xFFF4F8FF, 0xFFC4D5F2)
            c.save()
            c.clipRRect(skia.RRect.MakeRectXY(skia.Rect.MakeXYWH(x, y, w, h), 38, 38))
            d.glow(c, x + w * .85, y + 60, 300, col, 0x40)
            for i in range(5):
                c.drawLine(x + 40, y + 70 + i * 100, x + w - 40, y + 70 + i * 100, skia.Paint(Color=0x14244066, StrokeWidth=2))
            c.restore()
            c.save()
            c.clipRRect(skia.RRect.MakeRectXY(skia.Rect.MakeXYWH(x, y, w, h), 38, 38))
            c.translate(x, y)
            host_fn = lambda: d.host(pen, HOST_X - x, scenes.GROUND, t, action or line.get("action", "talk"), 1,
                                     line.get("mood", "happy"), HOST_S, talking=talking)
            if prev is not None and t < WIPE:  # previous scene slides out under an accent bar
                k = d.ease(t / WIPE)
                scenes.draw_scene(pen, prev[0], prev[1], None)
                c.save()
                c.clipRect(skia.Rect.MakeLTRB(0, 0, w * k, h))
                scenes.draw_scene(pen, line, t, host_fn)
                c.restore()
                c.drawRect(skia.Rect.MakeXYWH(w * k - 14, 0, 28, h), skia.Paint(Color=col, AntiAlias=True))
            else:
                scenes.draw_scene(pen, line, t, host_fn)
            c.restore()


def _chip(pen, text, t, col):
    if not text:
        return
    size, lines = d.fit(text, 46, 700, 1, "Bold")
    w = d.font(size, "Bold").measureText(lines[0]) + 64
    x, y = W - SAFE_X - w, PANEL[1] - 40
    with pen.scaled(x + w / 2, y + 40, d.pop(t, .5)):
        d.shadow(pen.c, x, y, w, 80, 40, 14, 8)
        pen.rect(x, y, w, 80, 40, 0, fillc=d.MARIGOLD)
        pen.text(lines[0], x + 32, y + 40 + size * .36, size, d.INK, "Bold", "left")


def phrases(text, limit=30):
    """Split a caption into short groups at sentence ends, then evenly, so no word is left alone."""
    out = []
    for sent in re.findall(r"[^.?!]+(?:[.?!]+(?!\d)|[.](?=\d)[^.?!]*[.?!]*|$)", text):
        words = sent.split()
        n = max(1, -(-len(" ".join(words)) // limit))
        target = len(" ".join(words)) / n
        cur = ""
        for w in words:
            if cur and n > 1 and len(cur) + len(w) / 2 > target:
                out.append(cur)
                cur, n = w, n - 1
            else:
                cur = f"{cur} {w}".strip()
        out += [cur] if cur else []
    return out


def caption_cues(script, timing):
    cues = []
    for line, (a, b) in zip(script["lines"], timing):
        ph = phrases(line["text"])
        total, x = sum(len(p) + 2 for p in ph), a
        for p in ph:
            dur = (b - a) * (len(p) + 2) / total
            cues.append((round(x, 3), round(x + dur, 3), p))
            x += dur
    return cues


def _cue_size(cue):
    try:
        return d.fit(cue, 58, W - 2 * SAFE_X - 72, 1, "SemiBold", 48)
    except ValueError:
        return d.fit(cue, 56, W - 2 * SAFE_X - 72, 2, "SemiBold")


def _caption(pen, cue, t):
    size, lines = _cue_size(cue)
    f = d.font(size, "SemiBold")
    w = max(f.measureText(x) for x in lines) + 72
    h = len(lines) * size * 1.22 + 40
    top = 1470 - h / 2
    c = pen.c
    with _fade(c, d.clamp(t / .1)):
        d.shadow(c, W / 2 - w / 2, top, w, h, 30, 18, 8, 0x66000000)
        pen.rect(W / 2 - w / 2, top, w, h, 30, 0, fillc=0xE60A1024)
        for i, ln in enumerate(lines):
            pen.text(ln, W / 2, top + 20 + size * .92 + i * size * 1.22, size, d.WHITE, "SemiBold")


def frame(canvas, script, timing, cues, t):
    pen = d.Pen(canvas, 0, 0)
    col = _accent(script)
    end = timing[-1][1] + .12
    d.backdrop(canvas, col, t)
    if t >= end:
        return outro(pen, script, t - end)
    i = max(k for k, (a, _) in enumerate(timing) if k == 0 or t >= a - .12)
    line, lt = script["lines"][i], t - (timing[i][0] - .12 if i else 0)
    if i == 0:
        lt += .5  # the first frame is already built: it is the hook
    _progress(pen, t / end)
    _brand_bar(pen, script)
    _category(pen, script, t=lt + .3, line=line, n=i + 1, total=len(script["lines"]))
    _headline(pen, line["head"], lt, col)
    prev = None
    if i:
        pt = timing[i - 1][1] + .12 - (timing[i - 1][0] - .12 if i > 1 else 0)
        prev = (script["lines"][i - 1], pt + (.5 if i == 1 else 0))
    _panel(pen, line, lt, col, script, talking=any(a <= t < b for a, b, _ in cues), prev=prev)
    _chip(pen, line.get("chip"), lt, col)
    for a, b, txt in cues:
        if a <= t < b:
            _caption(pen, txt, t - a)
    if lt - .5 * (i == 0) < .16 and i:  # quick accent wipe between beats
        k = 1 - (lt / .16)
        canvas.drawRect(skia.Rect.MakeLTRB(0, 0, W, H), skia.Paint(Color=(col & 0xFFFFFF) | int(70 * k) << 24))


def _end_card(pen, script, t, y0=480):
    c = pen.c
    col = _accent(script)
    k = .7 + .3 * d.pop(t, 0, .3)
    with pen.scaled(W / 2, y0 + 150, k):
        d.mini_mark(pen, W / 2 - 150, y0, 300)
    d.host(pen, 150, y0 + 330, t, "wave", 1, "happy", .72, d.WHITE, 0xFFF4F8FF, False)
    pen.text("UPDATE24", W / 2, y0 + 520, 96, d.WHITE, "Bold")
    pen.text("CHANDIGARH", W / 2, y0 + 596, 56, col, "Bold")
    pen.text(TAGLINE, W / 2, y0 + 690, 34, MUTED, "SemiBold")
    w = d.font(46, "Bold").measureText("FOLLOW FOR DAILY UPDATES") + 90
    pen.rect(W / 2 - w / 2, y0 + 760, w, 92, 46, 0, fillc=d.MARIGOLD)
    pen.text("FOLLOW FOR DAILY UPDATES", W / 2, y0 + 760 + 46 + 17, 46, d.INK, "Bold")


def outro(pen, script, t):
    _end_card(pen, script, t)


def _surface():
    return skia.Surface(W, H)


def _jpeg(surface, path):
    surface.makeImageSnapshot().save(str(path), skia.kJPEG)


def _title_fit(text, size, width):
    """Prefer three lines at a big size, fall back to four at a smaller one."""
    try:
        return d.fit(text, size, width, 3, "Bold", 84)
    except ValueError:
        return d.fit(text, size, width, 4, "Bold", 60)


def _place(c, top, limit):
    """Move the illustration panel so its top is at `top`, shrinking it if it would pass `limit`."""
    sc = d.clamp((limit - top) / PANEL[3], .55, 1)
    c.translate(W / 2, top)
    c.scale(sc, sc)
    c.translate(-W / 2, -PANEL[1])


def cover(script, path):
    """Centre 3:4 grid crop is y 240..1680, so everything lives inside that band."""
    s = _surface()
    with s as c:
        pen = d.Pen(c, 0, 0)
        col = _accent(script)
        d.backdrop(c, col, 1.0)
        d.mini_mark(pen, 90, 290, 60)
        pen.text("UPDATE24", 174, 316, 36, d.WHITE, "Bold", "left")
        pen.text("CHANDIGARH", 174, 348, 25, MUTED, "SemiBold", "left")
        pen.text(_date(script), W - 80, 330, 30, d.WHITE, "SemiBold", "right")
        d.pill(pen, 80, 400, 58, script["pillar_label"].upper(), 30, col, _on(col), "Bold", 28)
        size, lines = _title_fit(script["cover_title"], 124, W - 144 - 52 - 40)
        h = 70 + len(lines) * size * 1.1
        d.shadow(c, 72, 486, W - 144, h, 40, 30, 16)
        d.gradient_rect(c, 72, 486, W - 144, h, 40, 0xFF1D2C66, 0xFF111B3F)
        pen.rect(72, 526, 16, h - 80, 8, 0, fillc=col)
        for i, ln in enumerate(lines):
            pen.text(ln, 124, 486 + 34 + size * .85 + i * size * 1.1, size, d.WHITE, "Bold", "left")
        line = script["lines"][min(1, len(script["lines"]) - 1)]
        top = int(486 + h + 40)
        c.save()
        _place(c, top, 1600)
        _panel(pen, line, 3.0, col, script, "wave", False)
        c.restore()
        pen.text(TAGLINE, W / 2, 1652, 28, MUTED, "SemiBold")
    _jpeg(s, path)


def story(script, path):
    s = _surface()
    with s as c:
        pen = d.Pen(c, 0, 0)
        col = _accent(script)
        d.backdrop(c, col, 2.0)
        _brand_bar(pen, script, 260)
        d.pill(pen, SAFE_X, 380, 56, script["pillar_label"].upper(), 28, col, _on(col), "Bold", 26)
        size, lines = _title_fit(script["cover_title"], 116, W - 2 * SAFE_X - 52 - 40)
        h = 70 + len(lines) * size * 1.12
        d.shadow(c, SAFE_X, 480, W - 2 * SAFE_X, h, 36, 26, 14)
        d.gradient_rect(c, SAFE_X, 480, W - 2 * SAFE_X, h, 36, 0xFF1D2C66, 0xFF111B3F)
        pen.rect(SAFE_X, 520, 14, h - 80, 7, 0, fillc=col)
        for i, ln in enumerate(lines):
            pen.text(ln, SAFE_X + 52, 480 + 34 + size * .85 + i * size * 1.12, size, d.WHITE, "Bold", "left")
        top = int(480 + h + 50)
        c.save()
        _place(c, top, 1530)
        _panel(pen, script["lines"][0], 3.0, col, script, "point", False)
        c.restore()
        pen.rect(W / 2 - 250, 1560, 500, 84, 42, 0, fillc=d.MARIGOLD)
        pen.text("NEW REEL ON THE PAGE", W / 2, 1560 + 42 + 12, 32, d.INK, "Bold")
    _jpeg(s, path)


def carousel(script, folder):
    """1080x1350 slides: title, one per fact, then sources."""
    out, body = [], [x for x in script["lines"] if x.get("chip")]
    slides = [("title", None)] + [("fact", x) for x in body[:8]] + [("sources", None)]
    col = _accent(script)
    for n, (kind, line) in enumerate(slides, 1):
        s = skia.Surface(1080, 1350)
        with s as c:
            pen = d.Pen(c, n, 0)
            d.backdrop(c, col, n * .7, 1080, 1350)
            d.mini_mark(pen, 80, 70, 52)
            pen.text("UPDATE24 CHANDIGARH", 154, 110, 28, d.WHITE, "Bold", "left")
            pen.text(f"{n}/{len(slides)}", 1000, 110, 28, MUTED, "SemiBold", "right")
            if kind == "title":
                d.pill(pen, 80, 200, 60, script["pillar_label"].upper(), 30, col, _on(col), "Bold", 28)
                size, lines = d.fit(script["cover_title"], 130, 840, 5, "Bold", 60)
                h = 70 + len(lines) * size * 1.1
                d.gradient_rect(c, 60, 300, 960, h, 38, 0xFF1D2C66, 0xFF111B3F)
                pen.rect(60, 340, 14, h - 80, 7, 0, fillc=col)
                for i, ln in enumerate(lines):
                    pen.text(ln, 110, 300 + 34 + size * .85 + i * size * 1.1, size, d.WHITE, "Bold", "left")
                pen.text(_date(script), 80, 1240, 34, d.WHITE, "SemiBold", "left")
                pen.text(TAGLINE, 80, 1290, 28, MUTED, "SemiBold", "left")
            elif kind == "fact":
                size, lines = d.fit(line["head"], 84, 880, 2)
                for i, ln in enumerate(lines):
                    pen.text(ln, 80, 230 + i * size * 1.12, size, d.WHITE, "Bold", "left")
                cs, cl = d.fit(line["chip"], 50, 860, 1, "Bold")
                cw = d.font(cs, "Bold").measureText(cl[0]) + 64
                pen.rect(80, 230 + len(lines) * size * 1.12 + 10, cw, 80, 40, 0, fillc=d.MARIGOLD)
                pen.text(cl[0], 112, 230 + len(lines) * size * 1.12 + 10 + 40 + cs * .36, cs, d.INK, "Bold", "left")
                ty = 560
                c.save()
                c.translate(0, ty - PANEL[1] - 40)
                c.scale(1, 1)
                _panel(pen, line, 3.0, col, script, talking=False)
                c.restore()
                ts, tl = d.fit(line["text"], 44, 920, 3, "SemiBold", 28)
                for i, ln in enumerate(tl):
                    pen.text(ln, 80, 1190 + i * ts * 1.3, ts, d.WHITE, "SemiBold", "left")
            else:
                pen.text("Sources", 80, 230, 76, d.WHITE, "Bold", "left")
                y = 340
                for src in script["sources"][:6]:
                    pen.rect(80, y - 44, 10, 96, 5, 0, fillc=col)
                    pen.text(src["label"], 116, y, 44, d.WHITE, "SemiBold", "left")
                    pen.text(f"Checked {src['checked_at'][:10]}", 116, y + 50, 32, MUTED, "SemiBold", "left")
                    y += 140
                pen.text("Please confirm timings before you go.", 80, 1250, 38, d.WHITE, "SemiBold", "left")
        path = Path(folder) / f"slide-{n}.jpg"
        s.makeImageSnapshot().save(str(path), skia.kJPEG)
        out.append(path.name)
    return out


def srt(cues, path):
    def ts(x):
        ms = round(x * 1000)
        return f"{ms // 3600000:02}:{ms // 60000 % 60:02}:{ms // 1000 % 60:02},{ms % 1000:03}"
    Path(path).write_text("\n".join(f"{i}\n{ts(a)} --> {ts(b)}\n{t}\n" for i, (a, b, t) in enumerate(cues, 1)), encoding="utf-8")


def video(script, timing, wav, path):
    cues = caption_cues(script, timing)
    total = timing[-1][1] + .12 + OUTRO
    n = int(total * FPS)
    cmd = ["ffmpeg", "-y", "-loglevel", "error", "-f", "rawvideo", "-pix_fmt", "rgba", "-s", f"{W}x{H}", "-r", str(FPS), "-i", "-",
           "-i", str(wav), "-map", "0:v", "-map", "1:a", "-c:v", "libx264", "-preset", "medium", "-crf", "19", "-pix_fmt", "yuv420p",
           "-g", "60", "-af", "loudnorm=I=-14:TP=-1.5:LRA=11", "-c:a", "aac", "-b:a", "160k", "-ar", "48000", "-ac", "2", "-t", f"{n / FPS:.3f}", "-movflags", "+faststart", str(path)]
    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE)
    buf = np.zeros((H, W, 4), np.uint8)
    surf = skia.Surface.MakeRasterDirect(skia.ImageInfo.Make(W, H, skia.kRGBA_8888_ColorType, skia.kPremul_AlphaType), buf)
    try:
        for f in range(n):
            frame(surf.getCanvas(), script, timing, cues, f / FPS)
            proc.stdin.write(buf.tobytes())
    finally:
        proc.stdin.close()
    if proc.wait():
        raise RuntimeError("ffmpeg failed to encode the reel")
    return cues, total
