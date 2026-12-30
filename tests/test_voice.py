"""Voice tests. The speech service is mocked; nothing here touches the network."""
import numpy as np
import pytest

from tricity import voice

SR = voice.SR
CFG = {"engines": ["edge", "kokoro"], "speed": 1.0, "edge_backoff": 0, "edge_retries": 3, "kokoro_voice": "x"}
LINES = [{"say": "नमस्ते", "text": "hi"}, {"say": "चंडीगढ़", "text": "chd"}]


def tone(sec=1.0, lead=0.5, tail=0.5):
    t = np.arange(int(sec * SR)) / SR
    return np.concatenate([np.zeros(int(lead * SR)), (.5 * np.sin(2 * np.pi * 220 * t)), np.zeros(int(tail * SR))]).astype(np.float32)


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    def boom(*a, **k):
        raise AssertionError("network used")
    monkeypatch.setattr(voice, "_edge_fetch", boom)
    monkeypatch.delenv("VOICE_ENGINE", raising=False)


def test_trim_keeps_words():
    a = tone()
    out = voice._trim(a)
    assert len(out) < len(a) - SR * .8
    assert len(out) > SR * 1.0  # whole tone plus padding
    assert np.abs(out).max() == pytest.approx(.5, abs=.01)


def test_edge_retries_then_succeeds(monkeypatch):
    calls = []

    def fetch(text, v, rate, timeout):
        calls.append((v, rate))
        if len(calls) < 3:
            raise ConnectionError("down")
        return b"mp3"
    monkeypatch.setattr(voice, "_edge_fetch", fetch)
    monkeypatch.setattr(voice, "_decode_mp3", lambda d: tone())
    a = voice._edge("x", CFG)
    assert len(calls) == 3 and calls[0] == ("hi-IN-SwaraNeural", "+0%") and len(a) > SR


def test_edge_gives_up(monkeypatch):
    monkeypatch.setattr(voice, "_edge_fetch", lambda *a: (_ for _ in ()).throw(TimeoutError("slow")))
    with pytest.raises(voice.VoiceUnavailable):
        voice._edge("x", CFG)


def test_narrate_uses_edge(monkeypatch):
    monkeypatch.setattr(voice, "_edge_fetch", lambda *a: b"mp3")
    monkeypatch.setattr(voice, "_decode_mp3", lambda d: tone())
    a, timing, name = voice.narrate(LINES, CFG)
    assert name == "edge" and a.dtype == np.float32 and len(timing) == 2 and timing[1][0] >= timing[0][1]


def test_narrate_falls_back_to_kokoro(monkeypatch):
    monkeypatch.setattr(voice, "_edge_fetch", lambda *a: (_ for _ in ()).throw(ConnectionError("no net")))
    monkeypatch.setitem(voice.ENGINES, "kokoro", lambda text, cfg: tone())
    assert voice.narrate(LINES, CFG)[2] == "kokoro"


def test_narrate_rejects_silence(monkeypatch):
    monkeypatch.setattr(voice, "_edge_fetch", lambda *a: b"mp3")
    monkeypatch.setattr(voice, "_decode_mp3", lambda d: np.zeros(SR, np.float32))
    monkeypatch.setitem(voice.ENGINES, "kokoro", lambda text, cfg: tone())
    assert voice.narrate(LINES, CFG)[2] == "kokoro"


def test_mix_voice_above_music(tmp_path):
    import soundfile as sf
    v = tone(2.0, 0.2, 0.2)
    p = tmp_path / "m.wav"
    voice.mix(v, 3, p)
    out, _ = sf.read(p)
    music_only = voice.music(3) * 0.09
    seg = slice(int(.3 * SR), int(2.1 * SR))
    assert np.sqrt(np.mean(out[seg] ** 2)) > 3 * np.sqrt(np.mean(music_only[seg] ** 2))
