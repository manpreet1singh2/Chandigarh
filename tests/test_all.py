import json
import subprocess
from datetime import timedelta

import numpy as np
import pytest
import requests

from fake_meta import FakeMeta
from tricity import core, discover, ops, quality, render, voice, writer
from tricity.meta import Meta, TokenExpired


@pytest.fixture(autouse=True)
def sandbox(tmp_path, monkeypatch):
    for m in (core, ops):
        monkeypatch.setattr(m, "DATA", tmp_path / "data")
        monkeypatch.setattr(m, "OUT", tmp_path / "out", raising=False)
    monkeypatch.setattr(ops, "REPO", "")
    for m in (ops, writer):  # the tests below describe the reviewing modes; auto has its own tests
        monkeypatch.setattr(m, "config", lambda name: {**core.config(name), "mode": "trusted"} if name == "settings" else core.config(name))
    for k in ("META_ACCESS_TOKEN", "FB_PAGE_ID", "IG_USER_ID", "OPENROUTER_API_KEY", "VOICE_ENGINE", "OLLAMA_MODEL"):
        monkeypatch.delenv(k, raising=False)
    return tmp_path


def script(i=0):
    return writer.launch_scripts()[i]


def tone_video(path, seconds=10, audio=True, size="1080x1920"):
    cmd = ["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", f"color=red:s={size}:r=30:d={seconds}"]
    cmd += ["-f", "lavfi", "-i", f"sine=440:d={seconds}", "-af", "volume=8", "-c:a", "aac"] if audio else []
    subprocess.run([*cmd, "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", str(path)], check=True)
    return path


# ---------------------------------------------------------------- discovery and verification
RSS = """<rss><channel><item><title>Traffic diversion near Sector 17 Chandigarh on Sunday</title><link>https://x.test/1</link></item>
<item><title>Cricket score from Mumbai</title><link>https://x.test/2</link></item></channel></rss>"""


def test_feed_keeps_only_local_relevant_leads():
    got = discover.parse_feed(RSS, {"name": "t"})
    assert [g["category"] for g in got] == ["updates"]
    assert got[0]["verification_status"] == "lead_only" and got[0]["confidence"] is None


def ev(source, title="Sonu Nigam Live", date="2099-02-06", price=1399, status="EventScheduled"):
    page = f'<script type="application/ld+json">{json.dumps({"@type": "MusicEvent", "name": title, "startDate": date + "T19:00:00+05:30", "eventStatus": "https://schema.org/" + status, "location": {"name": "Nexus Elante Mall", "address": {"addressLocality": "Chandigarh"}}, "offers": {"lowPrice": price}, "url": f"https://{source}.test/e"})}</script>'
    return discover.parse_events(page, {"name": source, "url": f"https://{source}.test"})


def test_two_sites_corroborate_one_does_not():
    one = discover.merge_events(ev("a") + ev("a"))
    two = discover.merge_events(ev("a") + ev("b", "Sonu Nigam - The Revolution India Tour"))
    assert (one[0]["verification_status"], two[0]["verification_status"]) == ("single_source", "corroborated")
    assert len(two) == 1 and two[0]["time"] == "19:00" and two[0]["price_from"] == 1399


def test_conflicting_price_is_dropped_not_guessed():
    assert discover.merge_events(ev("a") + ev("b", price=999))[0]["price_from"] is None


def test_expired_and_cancelled_events():
    assert discover.merge_events(ev("a", date="2020-01-01")) == []
    assert discover.merge_events(ev("a", status="EventCancelled"))[0]["verification_status"] == "cancelled"


def test_place_check_notices_a_changed_page(monkeypatch):
    p = {"source": {"url": "u"}, "evidence": ["Rs. 30", "9:00 AM to 6:00 PM"]}
    monkeypatch.setattr(discover, "fetch", lambda u: "<td>Adults – Rs. 30/-</td> 9:00 AM  to 6:00 PM")
    assert discover.verify_place(p)[0] == "verified"
    monkeypatch.setattr(discover, "fetch", lambda u: "Rs. 50, 9:00 AM to 6:00 PM")
    assert discover.verify_place(p)[0] == "changed"


# ---------------------------------------------------------------- scripts
def test_every_launch_and_generated_script_passes():
    status = {p["id"]: {"status": "verified", "checked_at": core.iso()} for p in core.config("places")["places"]}
    core.save("places-status.json", status)
    core.save("events.json", discover.merge_events(ev("a", date=(core.now() + timedelta(days=9)).date().isoformat()) + ev("b", date=(core.now() + timedelta(days=9)).date().isoformat())))
    pool = writer.candidates()
    stale = [s["id"] for _, s in pool if [p for p in writer.check(s) if "re-check" not in p and "passed" not in p]]
    assert stale == [] and len(pool) > 40
    assert {s["pillar"] for s in writer.launch_scripts()} == set(core.config("pillars")["pillars"])


@pytest.mark.parametrize("edit,reason", [
    (lambda s: s["lines"][1].update(chip="₹45 per person"), "numbers without a source"),
    (lambda s: s["lines"][1].update(text="Rock"), "subtitle does not match"),
    (lambda s: s.update(sources=[]), "no source"),
    (lambda s: s.update(expires_at="2020-01-01T00:00:00+05:30"), "event date has passed"),
    (lambda s: s.update(verified_at="2020-01-01T00:00:00+05:30"), "re-checking"),
    (lambda s: s.update(caption="Call 9876543210"), "phone number")])
def test_script_gate(edit, reason):
    s = script()
    edit(s)
    assert any(reason in p for p in writer.check(s))


def test_no_repeat_and_updates_need_review():
    run = core.Run("t")
    core.save("history.json", [{"id": s["id"], "pillar": s["pillar"]} for s in writer.launch_scripts()[:5]])
    assert all(p["id"] not in {s["id"] for s in writer.launch_scripts()[:5]} for p in writer.choose(run, 3))
    s = script(2)
    assert writer.sensitive(s)  # concert details need a person


def test_model_draft_with_invented_price_is_rejected(monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "k")
    bad = {k: script()[k] for k in ("cover_title", "caption", "lines")}
    bad["lines"][1]["text"] = "Rock Garden ka ticket, ₹45."
    monkeypatch.setattr(writer, "http", lambda *a, **k: {"choices": [{"message": {"content": json.dumps(bad)}}], "usage": {"cost": 0}})
    run = core.Run("t")
    assert writer.llm_polish(script(), run)["lines"][1]["text"].endswith("₹30.") and "rejected" in run.r["notes"][0]


def test_budget_limit_blocks_paid_models(monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "k")
    monkeypatch.setenv("OPENROUTER_MODEL", "vendor/paid-model")
    monkeypatch.setattr(writer, "http", lambda *a, **k: pytest.fail("a paid model was called"))
    run = core.Run("t")
    writer.llm_polish(script(), run)
    assert "budget limit" in run.r["notes"][0]


# ---------------------------------------------------------------- media
def test_captions_lose_nothing_and_leave_no_orphans():
    for s in writer.launch_scripts():
        for x in s["lines"]:
            ph = render.phrases(x["text"])
            assert " ".join(ph) == x["text"], ph
            assert all(len(p) <= 40 for p in ph)


def test_voice_falls_back_and_reports_when_all_fail(monkeypatch):
    def broken(t, c):
        raise RuntimeError("provider down")
    good = lambda t, c: np.ones(voice.SR, np.float32) * .3
    monkeypatch.setattr(voice, "ENGINES", {"voxcpm": broken, "kokoro": good})
    cfg = {"engines": ["voxcpm", "kokoro"]}
    assert voice.narrate(script()["lines"], cfg)[2] == "kokoro"
    monkeypatch.setattr(voice, "ENGINES", {"voxcpm": broken, "kokoro": broken})
    with pytest.raises(voice.VoiceUnavailable, match="provider down"):
        voice.narrate(script()["lines"], cfg)


def test_video_gate(sandbox):
    s, t = script(), [(i, i + .9) for i in range(6)]
    cues = render.caption_cues(s, t)
    ok = tone_video(sandbox / "a.mp4")
    assert quality.check_video(ok, s, cues, t, 10) == []
    assert "audio is missing" in quality.check_video(tone_video(sandbox / "b.mp4", audio=False), s, cues, t, 10)
    assert any("resolution" in b for b in quality.check_video(tone_video(sandbox / "c.mp4", size="720x1280"), s, cues, t, 10))
    assert "subtitles do not match the script" in quality.check_video(ok, s, cues[:-1], t, 10)
    (sandbox / "d.mp4").write_bytes(b"broken")
    assert quality.check_video(sandbox / "d.mp4", s, cues, t, 10) == ["file is corrupt or has no video"]
    core.save("history.json", [{"id": "z", "sha256": quality.sha(ok)}])
    assert "identical to an earlier video" in quality.check_video(ok, s, cues, t, 10)


def test_render_failure_is_recorded_not_queued(monkeypatch):
    monkeypatch.setattr(ops, "make", lambda *a: (_ for _ in ()).throw(RuntimeError("ffmpeg failed")))
    with core.Run("produce") as run:
        ops.produce(run)
    assert run.r["status"] == "failed" and ops.items() == [] and core.load("runs.json")[-1]["errors"]


# ---------------------------------------------------------------- publishing, against the fake server
@pytest.fixture
def ready(sandbox):
    fake = FakeMeta()
    s = script(1)
    s["sources"][0]["checked_at"] = s["verified_at"] = core.iso()
    (sandbox / "out").mkdir()
    v = tone_video(sandbox / "out/x.mp4", 9)
    item = {"id": s["id"], "ref": "TUABC123", "status": "awaiting_approval", "created": core.iso(), "script": s, "review_flags": [], "scheduled_at": None, "platforms": {}, "issue": None,
            "media": {"video": "x.mp4", "cover": "c.jpg", "story": "s.jpg", "slides": [], "seconds": 9, "voice": "kokoro", "sha256": quality.sha(v)}}
    ops.put(item)
    return fake, Meta("tok", "PAGE", "IG", fake.url, fake.url, wait=0.01)


def go(meta, **kw):
    try:
        with core.Run("publish") as run:
            ops.publish(run, force=True, meta=meta, **kw)
    except Exception as e:
        run.r["raised"] = e
    return run.r


def approve():
    with core.Run("approve") as run:
        ops.decide(run, ops.items()[0]["id"])


def test_nothing_goes_out_without_approval(ready):
    fake, meta = ready
    assert go(meta)["status"] == "skipped" and fake.calls == []


def test_an_approved_reel_can_still_be_stopped(ready):
    fake, meta = ready
    approve()
    with core.Run("reject") as run:
        ops.decide(run, ops.items()[0]["id"], approve=False)
    assert ops.items()[0]["status"] == "rejected" and go(meta)["status"] == "skipped" and fake.ig == []


def test_full_publish_then_retry_posts_once(ready):
    fake, meta = ready
    approve()
    assert ops.due() == []  # its slot is in the future
    r = go(meta)
    assert (r["published"], len(fake.ig), len(fake.fb), len(fake.uploads)) == (2, 1, 1, 4)
    item = ops.items()[0]
    assert item["status"] == "published" and item["platforms"]["instagram"]["permalink"]
    item.update(status="publishing", platforms={}, published_at=None)  # as if the run died before saving
    ops.put(item)
    go(meta)
    assert (len(fake.ig), len(fake.fb)) == (1, 1) and ops.items()[0]["status"] == "published"


def test_lost_reply_does_not_double_post(ready):
    fake, meta = ready
    approve()
    fake.drop_publish_reply = True
    assert go(meta)["published"] == 2 and len(fake.ig) == 1


@pytest.mark.parametrize("frag,ok", [("IG/media_publish", "facebook"), ("PAGE/video_reels", "instagram")])
def test_one_platform_failing_is_reported_and_resumed(ready, frag, ok):
    fake, meta = ready
    approve()
    fake.fail[frag] = [(400, {"error": {"code": 100, "message": "bad"}})]
    r = go(meta)
    item = ops.items()[0]
    assert r["status"] == "completed_with_errors" and r["published"] == 1 and item["status"] == "publishing" and item["platforms"][ok]["id"]
    assert go(meta)["published"] == 1 and (len(fake.ig), len(fake.fb)) == (1, 1)


def test_expired_token_stops_with_a_clear_message(ready):
    fake, meta = ready
    approve()
    fake.expired = True
    r = go(meta)
    assert isinstance(r["raised"], TokenExpired) and r["status"] == "failed" and fake.ig == []


def test_rate_limit_and_outage_are_retried(ready):
    fake, meta = ready
    approve()
    fake.fail["PAGE"] = [(429, {}), (503, {})]
    assert go(meta)["published"] == 2


def test_refuses_the_wrong_account(ready):
    fake, meta = ready
    approve()
    fake.user = "someone_personal"
    assert "refusing to post" in str(go(meta)["raised"]) and fake.ig == []


def test_token_alone_finds_only_our_accounts():
    fake = FakeMeta()
    m = Meta("tok", graph=fake.url, rupload=fake.url)
    assert m.missing() == [] and (m.page_id, m.ig_id) == ("PAGE", "IG")
    fake.name = "Someone Else"
    assert Meta("tok", graph=fake.url, rupload=fake.url).missing() == ["FB_PAGE_ID", "IG_USER_ID"]


def test_missing_secrets_skip_cleanly(ready):
    approve()
    r = go(Meta())
    assert r["status"] == "skipped" and "META_ACCESS_TOKEN" in r["notes"][-1]


def test_changed_file_or_stale_facts_are_held(ready, sandbox):
    fake, meta = ready
    approve()
    item = ops.items()[0]
    item["script"]["sources"][0]["checked_at"] = "2020-01-01T00:00:00+05:30"
    ops.put(item)
    go(meta)
    assert ops.items()[0]["status"] == "needs_recheck" and fake.ig == []


def test_dry_run_posts_nothing(ready):
    fake, meta = ready
    approve()
    assert go(meta, dry=True)["processed"] == 1 and fake.ig == [] and fake.uploads == {}


def test_analytics_uses_only_returned_numbers(ready):
    fake, meta = ready
    approve()
    go(meta)
    with core.Run("a") as run:
        rows = ops.analytics(run, meta)
    assert rows[0]["views"] == 10 and "Not enough posts" in (core.DATA / "report.md").read_text()


# ---------------------------------------------------------------- safety
def test_secrets_never_reach_logs():
    assert "EAAB" not in core.redact("token EAABsbCS1234567890 failed") and "abc" not in core.redact("?access_token=abc&x=1")


def test_http_gives_up_on_a_dead_host(monkeypatch):
    monkeypatch.setattr(core.time, "sleep", lambda s: None)
    def down(*a, **k):
        raise requests.ConnectionError()
    monkeypatch.setattr(core.requests, "request", down)
    with pytest.raises(core.HttpError):
        core.http("GET", "https://x.test")


@pytest.mark.parametrize("text,kind", [("ticket kitne ka hai?", "price"), ("ye galat info hai", "complaint"), ("paid collab?", "collaboration"), ("earn money https://x", "spam"), ("nice", "general")])
def test_comment_sorting(text, kind):
    assert ops.classify(text) == kind


# ---------------------------------------------------------------- daily story
ARTICLE = "Free parking passes invalid from 1 January\n" + "Brown passes with a silver hologram will not be accepted at MC parking lots in Chandigarh from 1 January. Holders can get a new pass from the Parking Branch in Room 14, Sector 17. " * 4


def lead(title="Brown free parking pass invalid from 1 January", url="https://www.hindustantimes.com/a", **kw):
    from email.utils import format_datetime
    return {"id": core.slug(title), "title": title, "category": "updates", "location": "Chandigarh", "source": "Hindustan Times", "source_url": url,
            "discovered_at": core.iso(), "source_published": format_datetime(core.now() - timedelta(hours=5)), **kw}


def good_answer():
    say = ["पार्किंग का फ़्री पास जेब में है? रुको, एक बार देख लो।", "1 जनवरी से ब्राउन पास एम सी पार्किंग में नहीं चलेगा।", "सिल्वर होलोग्राम वाला पास दिखाया तो भी फ़ायदा नहीं।", "नया पास सेक्टर 17 के रूम 14 से मिलेगा।", "तुम्हारे हिसाब से फ़्री पार्किंग पास किसे मिलना चाहिए?"]
    txt = ["Parking ka free pass jeb mein hai? Ruko, ek baar dekh lo.", "1 January se brown pass MC parking mein nahi chalega.", "Silver hologram wala pass dikhaya toh bhi faayda nahi.", "Naya pass Sector 17 ke Room 14 se milega.", "Tumhare hisaab se free parking pass kise milna chahiye?"]
    return {"cover_title": "Free parking pass band", "caption": "1 January se brown pass nahi chalega. Naya pass Room 14, Sector 17 se lo.", "question": "Free pass kise milna chahiye?",
            "lines": [{"say": a, "text": b, "head": "Parking pass", "chip": "", "art": "document", "action": "talk"} for a, b in zip(say, txt)]}


@pytest.fixture
def newsroom(monkeypatch):
    from tricity import stories
    monkeypatch.setenv("OLLAMA_MODEL", "test")
    monkeypatch.setattr(stories, "article", lambda u: ARTICLE)
    box = {"answer": good_answer(), "verdict": {"unsupported": [], "sensitive": False, "useful": 5}}
    monkeypatch.setattr(stories, "ask", lambda system, user, schema, run, t=0: json.loads(json.dumps(
        box["verdict"] if schema is stories.VERDICT else {"lines": [x["say"] for x in box["answer"]["lines"]]} if schema is stories.SPOKEN else box["answer"])))
    core.save("discoveries.json", [lead()])
    return stories, box


def test_story_from_a_real_topic_goes_out_by_itself(newsroom):
    stories, _ = newsroom
    s = stories.daily(core.Run("t"))
    assert len(s) == 1 and writer.check(s[0]) == [] and writer.sensitive(s[0]) == []
    assert "Source: Hindustan Times" in s[0]["caption"] and s[0]["lines"][-1]["text"].endswith("?")


@pytest.mark.parametrize("edit", [
    lambda b: b["answer"]["lines"][3].update(text="Naya pass Sector 17 ke Room 22 se milega.", say="नया पास सेक्टर 17 के रूम 22 से मिलेगा।"),
    lambda b: b["answer"]["lines"][3].update(text="Naya pass Sector 17 mein Elante se milega."),
    lambda b: (b["answer"]["lines"][4].update(text="Pass jaldi badal lo bhai logon.", say="पास जल्दी बदल लो भाई लोगों।"), b["answer"].update(question="Batao")),
    lambda b: b["verdict"].update(unsupported=[{"line": 2, "problem": "the fee is refunded"}]),
    lambda b: b["answer"]["lines"][1].update(say="1 January se brown pass MC parking mein nahi chalega."),
    lambda b: b["answer"]["lines"][3].update(say="नया पास सेक्टर 17 के रूम 15 से मिलेगा।"),
    lambda b: b["verdict"].update(useful=1)])
def test_story_with_an_invented_detail_is_dropped(newsroom, edit):
    stories, box = newsroom
    edit(box)
    assert stories.daily(core.Run("t")) == [] and core.load("story-rejects.json")


def test_unconfirmed_or_sensitive_stories_wait_for_a_person(newsroom):
    stories, box = newsroom
    core.save("discoveries.json", [lead(url="https://someblog.test/a", source="Some Blog")])
    assert "only Some Blog reports this" in writer.sensitive(stories.daily(core.Run("t"))[0])
    core.save("discoveries.json", [lead()])
    box["verdict"]["sensitive"] = True
    assert writer.sensitive(stories.daily(core.Run("t"))[0])


def test_a_wrong_line_is_cut_and_the_rest_is_checked_again(newsroom, monkeypatch):
    stories, box = newsroom
    bad = {"say": "फ़ीस वापस मिलेगी, टेंशन मत लो।", "text": "Fees wapas milegi, tension mat lo.", "head": "Refund", "chip": "", "art": "document", "action": "talk"}
    box["answer"]["lines"].insert(3, bad)
    seen = []

    def ask(system, user, schema, run, t=0):
        if schema is stories.VERDICT:
            seen.append(user)
            return {"unsupported": [{"line": 4, "problem": "no refund is mentioned"}] if "Fees wapas" in user else [], "sensitive": False, "useful": 5}
        if schema is stories.SPOKEN:
            return {"lines": [x["say"] for x in box["answer"]["lines"] if x["text"] != bad["text"]]}
        return json.loads(json.dumps(box["answer"]))
    monkeypatch.setattr(stories, "ask", ask)
    s = stories.daily(core.Run("t"))[0]
    assert len(seen) == 2 and "wapas" not in json.dumps(s) and len(s["lines"]) == 5


def test_missing_question_is_added(newsroom):
    stories, box = newsroom
    box["answer"]["lines"][4].update(text="Purana pass ab kaam nahi aayega.", say="पुराना पास अब काम नहीं आएगा।")
    box["answer"]["question"] = "Free pass kise milna chahiye?"
    import copy
    lines = copy.deepcopy(box["answer"]["lines"])
    old = stories.ask
    stories.ask = lambda system, user, schema, run, t=0: {"lines": [x["say"] for x in lines] + ["फ़्री पास किसे मिलना चाहिए?"]} if schema is stories.SPOKEN else old(system, user, schema, run, t)
    try:
        assert stories.daily(core.Run("t"))[0]["lines"][-1]["text"].endswith("?")
    finally:
        stories.ask = old


def test_only_one_story_a_day_waits_for_a_person(newsroom):
    stories, _ = newsroom
    core.save("discoveries.json", [lead(url=f"https://blog{i}.test/a", source=f"Blog {i}", id=f"b{i}", title=t) for i, t in enumerate(["Free parking pass rules change", "New water bill rates announced"])])
    assert len(stories.daily(core.Run("t"))) == 1


def test_old_repeated_and_crime_topics_are_never_picked():
    from tricity import stories
    core.save("history.json", [{"id": "x", "title": "Brown free parking pass invalid from January"}])
    leads = [lead(), lead("Two arrested for parking fee fraud"), lead("Bus fare rates change", source_published="Mon, 01 Jan 2024 10:00:00 +0530"), lead("New CTU bus pass rules announced")]
    assert [x["title"] for x in stories.ranked(leads)] == ["New CTU bus pass rules announced"]


def test_fresh_story_takes_the_next_slot_and_moves_the_evergreen_reel():
    def it(n, **kw):
        return {"id": n, "status": "awaiting_approval", "scheduled_at": None, "issue": None, "platforms": {}, "script": {"title": n, **kw}}
    a = it("evergreen")
    ops.schedule(a)
    ops.put(a)
    b = it("news", kind="story")
    ops.schedule(b)
    ops.put(b)
    got = {i["id"]: i["scheduled_at"] for i in ops.items()}
    assert got["news"] < got["evergreen"] and got["news"][:10] != got["evergreen"][:10]


def test_stories_are_posted_and_retried_separately(ready):
    fake, meta = ready
    approve()
    fake.fail["video_stories"] = [(400, {"error": {"code": 100}})]
    go(meta)
    p = ops.items()[0]["platforms"]
    assert p["instagram"]["story"] and not p["facebook"].get("story") and len(fake.fb) == 1
    go(meta)
    assert ops.items()[0]["platforms"]["facebook"]["story"] and len(fake.fb) == 1


# ---------------------------------------------------------------- fully automatic running
def test_auto_mode_schedules_without_a_person(monkeypatch):
    monkeypatch.setattr(ops, "config", lambda name: {**core.config(name), "mode": "auto"} if name == "settings" else core.config(name))
    monkeypatch.setattr(ops.stories, "available", lambda: False)
    monkeypatch.setattr(ops.writer, "choose", lambda run, n: [{**script(0), "needs_review": ["check me"]}])
    monkeypatch.setattr(ops, "make", lambda *a: {"video": "v", "cover": "c", "story": "s", "subtitles": "t", "slides": [], "sha256": "x"})
    with core.Run("produce") as run:
        ops.produce(run)
    assert ops.items()[0]["status"] == "approved" and ops.items()[0]["scheduled_at"]


def test_a_stuck_reel_is_dropped(ready):
    fake, meta = ready
    approve()
    ops.put({**ops.items()[0], "tries": ops.MAX_TRIES, "scheduled_at": "2020-01-01T12:30:00+05:30"})
    go(meta)
    assert ops.items()[0]["status"] == "failed" and fake.ig == []


def test_old_ideas_come_round_again_under_a_new_id(monkeypatch):
    s = script(0)
    monkeypatch.setattr(writer, "candidates", lambda: [(9, s)])
    monkeypatch.setattr(writer, "check", lambda s: [])
    core.save("history.json", [{"id": s["id"], "title": s["title"], "pillar": s["pillar"], "created": core.iso()}])
    assert writer.choose(core.Run("t")) == []
    core.save("history.json", [{"id": s["id"], "title": s["title"], "pillar": s["pillar"], "created": "2020-01-01T00:00:00+05:30"}])
    assert writer.choose(core.Run("t"))[0]["id"].startswith(s["id"] + "-r")


def test_health_check_survives_a_token_meta_will_not_inspect(ready, monkeypatch):
    fake, meta = ready
    monkeypatch.setattr(meta, "token_info", lambda: (_ for _ in ()).throw(core.HttpError("GET debug_token -> HTTP 400")))
    with core.Run("maintain") as run:
        ops.maintain(run, meta=meta)
    assert run.r["status"] == "completed"
