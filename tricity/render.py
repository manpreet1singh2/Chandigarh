"""Turn a script plus narration into a finished 1080x1920 H.264/AAC reel, cover, story and carousel."""
import re
import subprocess
from pathlib import Path

import numpy as np
import skia

from . import draw as d
from .draw import H, W

FPS = 30
SAFE_X, SAFE_TOP, SAFE_BOTTOM = 72, 230, 1560  # Reels UI covers the area outside this
GROUND, OUTRO = 1330, 1.3


def _tag(pen, script):
    col = d.PILLAR_COLOR[script["pillar"]]
    dark = col == d.MARIGOLD
    f = d.font(30, "SemiBold")
    label = script["pillar_label"].upper()
    w = f.measureText(label) + 56
    pen.rect(SAFE_X, SAFE_TOP, w, 56, 28, 0, fillc=col)
    pen.text(label, SAFE_X + 28, SAFE_TOP + 39, 30, d.INK if dark else d.WHITE, "SemiBold", "left")
    pen.text("Update24 Chandigarh", W - SAFE_X, SAFE_TOP + 40, 32, d.INK, "Bold", "right")


def _headline(pen, text, t, y=380, size=100):
    size, lines = d.fit(text, size, W - 2 * SAFE_X, 2)
    k = .8 + .2 * d.pop(t, 0.0, .25)
    with pen.scaled(SAFE_X, y, k):
        for i, ln in enumerate(lines):
            pen.text(ln, SAFE_X, y + size * .35 + i * size * 1.12, size, align="left")


def _chip(pen, text, t):
    if not text:
        return
    size, lines = d.fit(text, 50, 560, 1, "SemiBold")
    w = d.font(size, "SemiBold").measureText(lines[0]) + 60
    x, y = W - SAFE_X - w, 652
    with pen.scaled(x + w / 2, y + 42, d.pop(t, .55)):
        pen.rect(x, y, w, 84, 20, 6, fillc=d.MARIGOLD)
        pen.text(lines[0], x + 30, y + 59, size, weight="SemiBold", align="left")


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
        return d.fit(cue, 58, W - 2 * SAFE_X, 1, "SemiBold", 48)
    except ValueError:
        return d.fit(cue, 56, W - 2 * SAFE_X, 2, "SemiBold")


def _caption(pen, cue):
    size, lines = _cue_size(cue)
    top = 1452 - (len(lines) - 1) * 8
    for i, ln in enumerate(lines):
        pen.text(ln, W / 2, top + i * size * 1.2, size, weight="SemiBold")


def frame(canvas, script, timing, cues, t):
    pen = d.Pen(canvas, int(t * 7))
    d.paper(canvas)
    end = timing[-1][1] + .12
    if t >= end:
        return outro(pen, script, t - end)
    i = max(k for k, (a, _) in enumerate(timing) if k == 0 or t >= a - .12)
    line, lt = script["lines"][i], t - (timing[i][0] - .12 if i else 0)
    _tag(pen, script)
    _headline(pen, line["head"], lt)
    canvas.save()
    canvas.translate(0, GROUND)
    art = line.get("art", "sectors")
    if art == "calendar":
        d.calendar(pen, lt, line.get("big", ""), line.get("small", ""))
    else:
        d.PROPS[art](pen, lt)
    canvas.restore()
    pen.poly([(40, GROUND + 4), (W - 40, GROUND + 4)], 7)
    act = line.get("action", "talk")
    # walk on at the start of a "walk" beat, then stand and explain
    x, a2 = 215, act
    if act == "walk":
        k = d.clamp(lt / 1.0)
        x, a2 = -90 + 305 * k, "walk" if k < 1 else "point"
    d.host(pen, x, GROUND, lt, a2, 1, line.get("mood", "happy"), 1.2)
    _chip(pen, line.get("chip"), lt)
    for a, b, txt in cues:
        if a <= t < b:
            _caption(pen, txt)


def outro(pen, script, t):
    k = .7 + .3 * d.pop(t, 0, .3)
    with pen.scaled(W / 2, 780, k):
        pen.c.save()
        pen.c.translate(W / 2 - 300, 480)
        d.mark(pen, 600)
        pen.c.restore()
    pen.text("Update24 Chandigarh", W / 2, 1190, 86)
    pen.text("Kahan jaana hai, yahan dekho.", W / 2, 1270, 48, d.GREY, "SemiBold")
    pen.text("Follow karo, roz nayi reel", W / 2, 1400, 56)


def _surface():
    return skia.Surface(W, H)


def _jpeg(surface, path):
    surface.makeImageSnapshot().save(str(path), skia.kJPEG)


def cover(script, path):
    s = _surface()
    with s as c:
        c.clear(d.PILLAR_COLOR[script["pillar"]])
        pen = d.Pen(c, 3)
        fg = d.INK if script["pillar"] == "budget" else d.WHITE
        size, lines = d.fit(script["cover_title"], 150, W - 160, 4)
        for i, ln in enumerate(lines):
            pen.text(ln, 80, 470 + i * size * 1.08, size, fg, align="left")
        pen.rect(0, 1180, W, H, 0, 0, fillc=d.PAPER)
        c.save()
        c.translate(0, 1560)
        line = script["lines"][min(1, len(script["lines"]) - 1)]
        (d.calendar(pen, 9, line.get("big", ""), line.get("small", "")) if line["art"] == "calendar" else d.PROPS[line["art"]](pen, 2.1))
        c.restore()
        pen.poly([(0, 1564), (W, 1564)], 7)
        d.host(pen, 215, 1560, 1.1, "wave", 1, "happy", 1.12)
        pen.text("Update24 Chandigarh", W / 2, 1690, 52)
    _jpeg(s, path)


def story(script, path):
    s = _surface()
    with s as c:
        pen = d.Pen(c, 2)
        d.paper(c)
        _tag(pen, script)
        size, lines = d.fit(script["cover_title"], 116, W - 144, 4)
        for i, ln in enumerate(lines):
            pen.text(ln, 72, 440 + i * size * 1.1, size, align="left")
        c.save()
        c.translate(0, 1400)
        d.PROPS[script["lines"][0]["art"]](pen, 2.0)
        c.restore()
        pen.poly([(40, 1404), (W - 40, 1404)], 7)
        d.host(pen, 215, 1400, 1.0, "point", 1, "happy", 1.12)
        pen.text("Nayi reel page par hai", W / 2, 1520, 54, weight="SemiBold")
    _jpeg(s, path)


def carousel(script, folder):
    """1080x1350 slides: title, one per fact, then sources."""
    out, body = [], [x for x in script["lines"] if x.get("chip")]
    slides = [("title", None)] + [("fact", x) for x in body[:8]] + [("sources", None)]
    for n, (kind, line) in enumerate(slides, 1):
        s = skia.Surface(1080, 1350)
        with s as c:
            pen = d.Pen(c, n)
            d.paper(c)
            if kind == "title":
                c.clear(d.PILLAR_COLOR[script["pillar"]])
                fg = d.INK if script["pillar"] == "budget" else d.WHITE
                size, lines = d.fit(script["cover_title"], 140, 920, 4)
                for i, ln in enumerate(lines):
                    pen.text(ln, 80, 260 + i * size * 1.08, size, fg, align="left")
                pen.rect(0, 1130, 1080, 300, 0, 0, fillc=d.PAPER)
                d.host(pen, 860, 1130, 1.1, "wave", -1, "happy", .92)
                pen.text("Update24 Chandigarh", 80, 1255, 48, align="left")
            elif kind == "fact":
                size, lines = d.fit(line["head"], 92, 920, 2)
                for i, ln in enumerate(lines):
                    pen.text(ln, 80, 180 + i * size * 1.1, size, align="left")
                cs, cl = d.fit(line["chip"], 56, 860, 1, "SemiBold")
                cw = d.font(cs, "SemiBold").measureText(cl[0]) + 60
                pen.rect(80, 340, cw, 92, 20, 6, fillc=d.MARIGOLD)
                pen.text(cl[0], 110, 404, cs, weight="SemiBold", align="left")
                c.save()
                c.translate(0, 1040)
                (d.calendar(pen, 9, line.get("big", ""), line.get("small", "")) if line["art"] == "calendar" else d.PROPS[line["art"]](pen, 2.1))
                c.restore()
                pen.poly([(40, 1044), (1040, 1044)], 7)
                d.host(pen, 215, 1040, 1.0, "point", 1, "happy", 1.0)
                ts, tl = d.fit(line["text"], 46, 920, 3, "SemiBold", 28)
                for i, ln in enumerate(tl):
                    pen.text(ln, 80, 1130 + i * ts * 1.25, ts, weight="SemiBold", align="left")
            else:
                pen.text("Kahan se pata chala", 80, 200, 76, align="left")
                y = 330
                for src in script["sources"][:6]:
                    pen.text(src["label"], 80, y, 46, weight="SemiBold", align="left")
                    pen.text(f"Checked {src['checked_at'][:10]}", 80, y + 52, 36, d.GREY, "SemiBold", "left")
                    y += 140
                pen.text("Jaane se pehle timing confirm kar lena.", 80, 1230, 42, weight="SemiBold", align="left")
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
