import shutil
import wave
from pathlib import Path

import pytest

from tricity import draw as d
from tricity import render as r

pytestmark = pytest.mark.skipif(not (d.FONT_DIR / "Poppins-Bold.ttf").exists(), reason="run: python -m tricity setup")


def script(art="bus", n=3):
    lines = [{"say": "नमस्ते", "text": f"Line number {i} says something useful about the city.", "head": "Headline that is fairly long here",
              "art": art, "chip": "Open till 8 PM", "big": "31", "small": "DEC", "action": "talk", "mood": "happy"} for i in range(n)]
    lines[-1]["text"] = "What will you visit first?"
    return {"lines": lines, "pillar": "happening", "pillar_label": "Tricity News", "cover_title": "Chandigarh gets new electric buses this week",
            "sources": [{"label": "Source", "checked_at": "2026-12-30T10:00"}]}


def test_phrases_and_cues_keep_text():
    s = script()
    timing = [(0, 2), (2.1, 4), (4.1, 6)]
    cues = r.caption_cues(s, timing)
    assert " ".join(c[2] for c in cues) == " ".join(x["text"] for x in s["lines"])
    assert all(len(p) <= 40 for p in r.phrases(s["lines"][0]["text"]))


def test_srt(tmp_path):
    r.srt([(0, 1.5, "Hello"), (1.5, 3, "World")], tmp_path / "a.srt")
    assert "00:00:01,500 --> 00:00:03,000" in (tmp_path / "a.srt").read_text()


@pytest.mark.parametrize("art", sorted(d.PROPS))
def test_every_art_renders(art, tmp_path):
    s = script(art, 2)
    r.cover(s, tmp_path / "c.jpg")
    r.story(s, tmp_path / "s.jpg")
    assert (tmp_path / "c.jpg").stat().st_size > 5000


def test_long_headline_and_carousel(tmp_path):
    s = script()
    s["lines"][0]["head"] = "Panchkula weekend traffic advisory issued"
    s["cover_title"] = "Mohali Panchkula Chandigarh weekend: five places for families"
    r.cover(s, tmp_path / "c.jpg")
    assert len(r.carousel(s, tmp_path)) == 5


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="ffmpeg missing")
def test_video(tmp_path):
    wav = tmp_path / "a.wav"
    with wave.open(str(wav), "wb") as w:
        w.setnchannels(1), w.setsampwidth(2), w.setframerate(24000)
        w.writeframes(b"\x10\x20" * 24000 * 2)
    s = script(n=2)
    cues, total = r.video(s, [(0, .7), (.8, 1.5)], wav, tmp_path / "v.mp4")
    assert (tmp_path / "v.mp4").stat().st_size > 10000 and total > 2


def test_new_props_present():
    for name in "sports hospital school rupee train flight electricity water tree building ticket shopping construction".split():
        assert name in d.PROPS


@pytest.mark.parametrize("action", d.ACTIONS + ("bogus",))
def test_presenter_actions_and_labels_render(action, tmp_path):
    import skia
    s = script("hospital", 3)
    for i, ln in enumerate(s["lines"]):
        ln["action"], ln["label"] = action, ["WHAT HAPPENED", "WHY IT MATTERS", "A VERY LONG LABEL THAT SHOULD SHRINK OR DROP"][i]
    timing = [(0, 2), (2.1, 4), (4.1, 6)]
    cues = r.caption_cues(s, timing)
    surf = skia.Surface(d.W, d.H)
    with surf as c:
        r.frame(c, s, timing, cues, 1.0)
    with surf as c:
        r.frame(c, s, timing, cues, 6.5)  # end card with the presenter
    assert surf.makeImageSnapshot() is not None


from tricity import scenes as sc


@pytest.mark.parametrize("art", sorted(d.PROPS) + ["calendar", "unknown_art"])
def test_scene_for_every_art_and_time(art):
    import skia
    surf = skia.Surface(sc.SW, sc.SH)
    line = {"art": art, "text": "Plain words here.", "head": "Head", "big": "31", "small": "DEC"}
    for t in (0.0, 1.3, 4.5):
        with surf as c:
            sc.draw_scene(d.Pen(c, 0, 0), line, t, None)
    assert sc.pick(line)[0] in sc.SCENES


def test_scene_choice_is_keyword_driven_and_deterministic():
    assert sc.pick({"art": "sectors", "text": "Red light challans rise", "head": ""})[0] == "drive"
    assert sc.pick({"art": "city_map", "text": "Cricket match at the stadium", "head": ""})[0] == "cricket"
    assert sc.pick({"art": "lake", "text": "cricket", "head": ""})[0] == "lake"
    a = {"art": "bus", "text": "x", "head": "y"}
    assert sc.pick(a) == sc.pick(a) and sc.camera(a, 1.0) == sc.camera(a, 1.0)


def test_transition_frame_renders(tmp_path):
    import skia
    s = script("lake", 3)
    s["lines"][1]["art"] = "concert"
    timing = [(0, 2), (2.1, 4), (4.1, 6)]
    cues = r.caption_cues(s, timing)
    surf = skia.Surface(d.W, d.H)
    with surf as c:
        r.frame(c, s, timing, cues, 2.2)
    assert surf.makeImageSnapshot() is not None
