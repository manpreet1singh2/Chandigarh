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
    monkeypatch.setattr(discover, "fetch", lambda url: (_ for _ in ()).throw(core.HttpError("offline in tests")))  # no test touches the network
    for m in (ops, writer):  # the tests below describe the reviewing modes; auto has its own tests
        monkeypatch.setattr(m, "config", lambda name: {**core.config(name), "mode": "trusted", "stories": {**core.config(name)["stories"], "news_only": False}} if name == "settings" else core.config(name))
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
    core.save("news-state.json", {"date": ops.today(), "attempts": 2, "made": False})   # the day's last news attempt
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


EN = ["Got a free parking pass in your wallet? Hold on.", "From 1 January, brown passes will not work at MC parking lots.", "A silver hologram on the pass does not change that.",
      "New passes are issued by the Parking Branch, Room 14, Sector 17.", "Who should get a free pass?"]
HI = ["पार्किंग का फ़्री पास जेब में है? रुको, एक बार देख लो।", "1 जनवरी से ब्राउन पास एमसी पार्किंग में नहीं चलेगा।", "पास पर सिल्वर होलोग्राम हो तब भी कुछ नहीं बदलता।",
      "नया पास पार्किंग ब्रांच, रूम 14, सेक्टर 17 से मिलेगा।", "फ़्री पास किसे मिलना चाहिए?"]


def good_answer():
    return {"cover_title": "Free parking pass ends", "caption": "Brown parking passes stop working from 1 January. Pick up a new one at Room 14, Sector 17.", "question": "Who should get a free pass?",
            "lines": [{"text": b, "head": "Parking pass", "chip": "", "art": "document", "action": "talk"} for b in EN]}


def hindi(user, box):
    """The stand-in translator: looks every English line up in the box."""
    asked = json.loads(user.split("LINES:\n", 1)[1])
    return {"lines": [box["hi"].get(a, "अनुवाद उपलब्ध नहीं") for a in asked]}


@pytest.fixture
def newsroom(monkeypatch):
    from tricity import stories
    monkeypatch.setenv("OLLAMA_MODEL", "test")
    monkeypatch.setattr(stories, "article", lambda u: ARTICLE)
    box = {"answer": good_answer(), "verdict": {"unsupported": [], "sensitive": False, "useful": 5}, "hi": dict(zip(EN, HI)), "calls": []}

    def ask(system, user, schema, run, t=0):
        box["calls"].append(schema)
        if schema is stories.VERDICT:
            return json.loads(json.dumps(box["verdict"]))
        if schema is stories.SPOKEN:
            return hindi(user, box)
        return json.loads(json.dumps(box["answer"]))
    monkeypatch.setattr(stories, "ask", ask)
    core.save("discoveries.json", [lead()])
    return stories, box


def test_story_from_a_real_topic_goes_out_by_itself(newsroom):
    stories, _ = newsroom
    s = stories.daily(core.Run("t"))
    assert len(s) == 1 and writer.check(s[0]) == [] and writer.sensitive(s[0]) == []
    assert "Source: Hindustan Times" in s[0]["caption"] and s[0]["lines"][-1]["text"].endswith("?")


def set_line(b, n, text, say=None, **kw):
    b["answer"]["lines"][n].update(text=text, **kw)
    if say:
        b["hi"][text] = say


@pytest.mark.parametrize("edit", [
    lambda b: set_line(b, 3, "New passes are issued by the Parking Branch, Room 22, Sector 17.", "नया पास रूम 22, सेक्टर 17 से मिलेगा।"),
    lambda b: set_line(b, 3, "New passes are issued by Elante Mall, Sector 17."),
    lambda b: (set_line(b, 4, "Change the pass soon, folks.", "पास जल्दी बदल लो।"), b["answer"].update(question="Tell us")),
    lambda b: b["verdict"].update(unsupported=[{"line": 2, "problem": "the fee is refunded"}]),
    lambda b: b["hi"].update({EN[1]: "From 1 January, brown passes will not work at MC parking lots."}),      # narration left in English
    lambda b: b["hi"].update({EN[3]: "नया पास पार्किंग ब्रांच, रूम 15, सेक्टर 17 से मिलेगा।"}),                  # a number changed in translation
    lambda b: set_line(b, 2, "सिल्वर होलोग्राम वाला पास भी बेकार है।"),                                       # Hindi on screen
    lambda b: b["answer"].update(caption="1 जनवरी से ब्राउन पास बंद। नया पास रूम 14, सेक्टर 17 से लें।"),
    lambda b: b["verdict"].update(useful=1)])
def test_story_with_an_invented_detail_is_dropped(newsroom, edit):
    stories, box = newsroom
    edit(box)
    assert stories.daily(core.Run("t")) == [] and core.load("story-rejects.json")


def test_story_is_english_on_screen_and_hindi_in_the_voice(newsroom):
    stories, _ = newsroom
    s = stories.daily(core.Run("t"))[0]
    import re
    shown = " ".join([s["cover_title"], s["caption"]] + [x[k] for x in s["lines"] for k in ("text", "head")])
    assert not re.search(r"[\u0900-\u097F]", shown) and all(re.search(r"[\u0900-\u097F]", x["say"]) and not re.search(r"[A-Za-z]{2,}", x["say"]) for x in s["lines"])
    assert "Follow @" in s["caption"] and "Roz" not in s["caption"]


def test_one_bad_translation_is_retried_alone(newsroom, monkeypatch):
    stories, box = newsroom
    asked, bad = [], {"left": 1}

    def ask(system, user, schema, run, t=0):
        if schema is stories.SPOKEN:
            reply = hindi(user, box)
            asked.append(len(reply["lines"]))
            if bad["left"] and EN[2] in user:
                bad["left"] -= 1
                reply["lines"][reply["lines"].index(box["hi"][EN[2]])] = "bad translation"
            return reply
        return json.loads(json.dumps(box["verdict"] if schema is stories.VERDICT else box["answer"]))
    monkeypatch.setattr(stories, "ask", ask)
    s = stories.daily(core.Run("t"))
    assert len(s) == 1 and asked == [5, 1]


def test_translation_that_never_works_drops_the_story(newsroom):
    stories, box = newsroom
    box["hi"].clear()
    assert stories.daily(core.Run("t")) == []


def test_unconfirmed_or_sensitive_stories_wait_for_a_person(newsroom):
    stories, box = newsroom
    core.save("discoveries.json", [lead(url="https://someblog.test/a", source="Some Blog")])
    assert "only Some Blog reports this" in writer.sensitive(stories.daily(core.Run("t"))[0])
    core.save("discoveries.json", [lead()])
    box["verdict"]["sensitive"] = True
    assert writer.sensitive(stories.daily(core.Run("t"))[0])


def test_a_wrong_line_is_cut_and_the_rest_is_checked_again(newsroom, monkeypatch):
    stories, box = newsroom
    bad = {"text": "Fees will be refunded, so relax.", "head": "Refund", "chip": "", "art": "document", "action": "talk"}
    box["answer"]["lines"].insert(3, bad)
    box["hi"][bad["text"]] = "फ़ीस वापस मिलेगी, टेंशन मत लो।"
    seen = []

    def ask(system, user, schema, run, t=0):
        if schema is stories.VERDICT:
            seen.append(user)
            return {"unsupported": [{"line": 4, "problem": "no refund is mentioned"}] if "Fees will be refunded" in user else [], "sensitive": False, "useful": 5}
        if schema is stories.SPOKEN:
            return hindi(user, box)
        return json.loads(json.dumps(box["answer"]))
    monkeypatch.setattr(stories, "ask", ask)
    s = stories.daily(core.Run("t"))[0]
    assert len(seen) == 2 and "refunded" not in json.dumps(s) and len(s["lines"]) == 5


def test_missing_question_is_added(newsroom):
    stories, box = newsroom
    set_line(box, 4, "The old pass will stop working.", "पुराना पास अब काम नहीं आएगा।")
    box["answer"]["question"] = "Who should get a free pass?"
    s = stories.daily(core.Run("t"))[0]
    assert s["lines"][-1]["text"].endswith("?") and s["lines"][-1]["head"] == "What do you think?"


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
    monkeypatch.setattr(ops, "config", lambda name: {**core.config(name), "mode": "auto", "stories": {**core.config(name)["stories"], "news_only": False}} if name == "settings" else core.config(name))
    monkeypatch.setattr(ops.stories, "available", lambda: False)
    monkeypatch.setattr(ops.writer, "choose", lambda run, n: [{**script(0), "needs_review": ["check me"]}])
    monkeypatch.setattr(ops, "make", lambda *a: {"video": "v", "cover": "c", "story": "s", "subtitles": "t", "slides": [], "sha256": "x"})
    core.save("news-state.json", {"date": ops.today(), "attempts": 2, "made": False})   # this is the day's last news attempt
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


# ---------------------------------------------------------------- news first, posted the day it is made
def feed_lead(title, host, hours, fmt="mail", **kw):
    from email.utils import format_datetime
    at = core.now() - timedelta(hours=hours)
    return lead(title, url=f"https://{host}/a", source=host, id=core.slug(title) + host, source_published=format_datetime(at) if fmt == "mail" else at.isoformat(), **kw)


def test_newest_and_most_covered_news_comes_first():
    from tricity import stories
    new = feed_lead("CTU bus fare changes announced for Tricity routes", "a.test", 2)
    older = feed_lead("Panchkula garbage collection schedule changed this week", "b.test", 20)
    covered = [feed_lead("Water bill rates revised across Chandigarh sectors", f"c{i}.test", 20 + i) for i in range(3)]
    assert stories.ranked([older, new])[0] is new                                      # newer wins, same topic strength
    got = stories.ranked([new, older, *covered])
    assert got[0]["source"] == "c0.test" and got.index(new) < got.index(older) and got[-1] is older   # three publishers outweigh a few hours of age


def test_iso_dates_and_old_news():
    from tricity import stories
    iso_lead = feed_lead("CTU bus fare changes announced for Tricity routes", "a.test", 3, fmt="iso")
    old = feed_lead("CTU bus pass rules announced for Tricity routes", "a.test", 80)
    assert stories.ranked([iso_lead, old]) == [iso_lead]


def item_for(name, kind=None, status="approved", at=None, **kw):
    return {"id": name, "status": status, "created": core.iso(), "scheduled_at": at, "issue": None, "platforms": {}, "script": {"title": name, **({"kind": kind} if kind else {})}, **kw}


def test_news_is_scheduled_for_right_now_and_a_second_story_waits_for_tomorrow():
    a = item_for("evergreen", status="awaiting_approval")
    ops.schedule(a)
    ops.put(a)
    b = item_for("news", "story", "awaiting_approval")
    ops.schedule(b)
    ops.put(b)
    got = {i["id"]: core.parse_dt(i["scheduled_at"]) for i in ops.items()}
    assert abs((got["news"] - core.now()).total_seconds()) < 5 and got["evergreen"].date() > core.now().date()
    c = item_for("news2", "story", "awaiting_approval")
    ops.schedule(c)
    assert core.parse_dt(c["scheduled_at"]).date() == core.now().date() + timedelta(days=1)


def test_produce_does_nothing_when_today_already_has_news(monkeypatch):
    ops.put(item_for("news", "story", "published", at=core.iso(), published_at=core.iso()))
    monkeypatch.setattr(ops.stories, "daily", lambda run: pytest.fail("the writer ran again"))
    with core.Run("produce") as run:
        ops.produce(run)
    assert run.r["status"] == "skipped"


def evergreen_allowed(monkeypatch):
    real = ops.config
    monkeypatch.setattr(ops, "config", lambda name: {**real(name), "stories": {**real(name)["stories"], "news_attempts": 2}} if name == "settings" else real(name))


def news_only_on(monkeypatch):
    monkeypatch.setattr(ops, "config", core.config)


def test_news_only_never_makes_an_evergreen_reel(monkeypatch):
    assert core.config("settings")["stories"]["news_only"] is True
    news_only_on(monkeypatch)
    monkeypatch.setattr(ops.stories, "available", lambda: True)
    monkeypatch.setattr(ops.stories, "daily", lambda run: [])
    monkeypatch.setattr(ops.writer, "choose", lambda run, n: pytest.fail("an evergreen reel was chosen"))
    monkeypatch.setattr(ops.writer, "choose_guide", lambda run, skip=(): [])
    for _ in range(4):
        with core.Run("produce") as run:
            ops.produce(run)
        assert run.r["status"] == "skipped"


def test_news_only_never_publishes_an_evergreen_reel(monkeypatch):
    news_only_on(monkeypatch)
    ops.put(item_for("evergreen", status="approved", at="2020-01-01T12:30:00+05:30"))
    core.save("news-state.json", {"date": ops.today(), "attempts": 3, "made": False})
    with core.Run("publish") as run:
        ops.publish(run, meta=Meta(), force=True)
    assert "nothing is approved and due" in run.r["notes"][-1]


def test_first_attempt_without_news_makes_no_evergreen_and_the_last_one_does(monkeypatch):
    evergreen_allowed(monkeypatch)
    monkeypatch.setattr(ops.stories, "available", lambda: True)
    monkeypatch.setattr(ops.stories, "daily", lambda run: [])
    chosen = []
    monkeypatch.setattr(ops.writer, "choose", lambda run, n: chosen.append(n) or [])
    with core.Run("produce") as run:
        ops.produce(run)
    assert run.r["status"] == "skipped" and chosen == [] and core.load("news-state.json")["attempts"] == 1
    with core.Run("produce") as run:
        ops.produce(run)
    assert chosen == [1] and core.load("news-state.json")["attempts"] == 2


def test_evergreen_waits_for_the_news_attempts_but_news_does_not(monkeypatch):
    evergreen_allowed(monkeypatch)
    ops.put(item_for("evergreen", status="approved", at="2020-01-01T12:30:00+05:30"))
    monkeypatch.setattr(ops, "now", lambda: core.now().replace(hour=9, minute=0))
    def go_publish():
        with core.Run("publish") as run:
            ops.publish(run, meta=Meta())
        return run.r["notes"][-1]
    assert "nothing is approved and due" in go_publish()                                  # attempt 1 only: still waiting for news
    core.save("news-state.json", {"date": ops.today(), "attempts": 2, "made": False})
    assert "secrets are not set" in go_publish()                                          # news attempts are over: it may go
    core.save("news-state.json", {"date": ops.today(), "attempts": 0, "made": False})
    ops.put(item_for("news", "story", status="approved", at="2020-01-01T12:30:00+05:30"))
    assert "secrets are not set" in go_publish() and ops.due()[0]["id"] == "news"


def test_stale_news_expires_instead_of_posting(monkeypatch):
    old = item_for("old-news", "story", at="2020-01-01T12:30:00+05:30")
    old["script"]["expires_at"] = (core.now() - timedelta(hours=1)).isoformat()
    ops.put(old)
    with core.Run("publish") as run:
        ops.publish(run, meta=Meta())
    assert ops.items()[0]["status"] == "expired" and run.r["status"] == "skipped"


def test_cheap_check_before_the_second_run(tmp_path):
    from tricity import needed
    root = tmp_path / "r"
    (root / "config").mkdir(parents=True)
    (root / "config/settings.yml").write_text("stories:\n  news_attempts: 2\n")
    (root / "data/queue").mkdir(parents=True)
    today = core.now().date().isoformat()
    assert needed.needed(root)
    (root / "data/news-state.json").write_text(json.dumps({"date": today, "attempts": 1}))
    assert needed.needed(root)
    (root / "data/news-state.json").write_text(json.dumps({"date": today, "attempts": 2}))
    assert not needed.needed(root)
    (root / "data/news-state.json").write_text(json.dumps({"date": "2020-01-01", "attempts": 2}))
    assert needed.needed(root)
    (root / "data/queue/n.json").write_text(json.dumps({"status": "published", "created": today, "script": {"kind": "story"}, "published_at": today + "T09:00:00+05:30"}))
    assert not needed.needed(root)


def test_built_in_scripts_show_english_and_speak_hindi():
    import re
    status = {p["id"]: {"status": "verified", "checked_at": core.iso()} for p in core.config("places")["places"]}
    core.save("places-status.json", status)
    pool = [s for _, s in writer.candidates()]
    assert len(pool) > 40
    for s in pool:
        shown = " ".join([s["cover_title"], s["caption"]] + [x[k] for x in s["lines"] for k in ("text", "head", "chip") if x.get(k)])
        assert not re.search(r"[\u0900-\u097F]", shown), s["id"]
        assert not re.search(r"\b(hai|nahi|mein|karo|kar lo|ka|ke|ki|aur|toh|phir|jaao)\b", shown.lower()), (s["id"], shown)
        assert all(re.search(r"[\u0900-\u097F]", x["say"]) for x in s["lines"]), s["id"]


def test_art_follows_the_words_of_the_line():
    from tricity import stories
    from tricity.draw import PROPS
    pick = stories.art_for
    assert pick("Flights from Chandigarh airport are delayed.", "rock_garden") in {"flight", "city_map", "checklist", "clock", "phone", "document"}
    assert pick("Bus fares go up by 5 rupees.", "lake") in {"bus", "rupee", "wallet", "city_map", "checklist", "clock", "phone", "document"}
    assert pick("The festival is at Rock Garden this week.", "city_map") == "rock_garden"
    assert pick("The festival is at Sukhna Lake this week.", "city_map") == "lake"
    for text in ("Residents wait for the notice.", "Nothing here matches", ""):
        assert pick(text, "lake") not in {"lake", "rock_garden", "museum"} and pick(text, "museum") in PROPS
    assert pick("Residents wait for the notice.", "clock") == "clock" or pick("Residents wait for the notice.", "clock") in PROPS


def test_every_line_gets_a_heading_set_by_code():
    from tricity import stories
    for n in (5, 6, 8):
        lines = [{"text": "x", "label": "INVENTED"} for _ in range(n)]
        stories.label_lines(lines)
        got = [x["label"] for x in lines]
        assert got[0] == "WHAT HAPPENED" and got[-1] == "YOUR VIEW" and got[-2] == "WHAT TO DO" and got[-3] == "WHY IT MATTERS"
        assert set(got[1:-3]) <= {"KEY DETAIL"} and "INVENTED" not in got


def test_story_lines_carry_headings_and_matching_art(newsroom):
    stories, _ = newsroom
    s = stories.daily(core.Run("t"))[0]
    assert s["lines"][0]["label"] == "WHAT HAPPENED" and s["lines"][-1]["label"] == "YOUR VIEW"
    assert all(x["art"] in __import__("tricity.draw", fromlist=["PROPS"]).PROPS for x in s["lines"])
    assert any(x["art"] != "document" for x in s["lines"])


def test_a_topic_failing_once_is_tried_again_later(newsroom):
    stories, box = newsroom
    box["verdict"].update(useful=1)
    stories.daily(core.Run("t"))
    assert len(stories.ranked(core.load("discoveries.json"))) == 1
    stories.daily(core.Run("t"))
    assert stories.ranked(core.load("discoveries.json")) == []


# ---------------------------------------------------------------- guide fallback
PAGES = {}


def guide_pages(monkeypatch, bad=()):
    """Serve each guide's evidence strings as if the source pages still print them."""
    for g in core.config("guides")["guides"]:
        for src in g["sources"]:
            PAGES.setdefault(src["url"], set()).update(src["evidence"])
    pages = {u: "<html><script>x=1</script><p>" + "</p><p>".join(sorted(e - set(bad))) + "</p></html>" for u, e in PAGES.items()}
    def fetch(url):
        if url not in pages:
            raise core.HttpError("offline")
        return pages[url]
    monkeypatch.setattr(discover, "fetch", fetch)


def fresh_status(**kw):
    core.save("guides-status.json", {g["id"]: {"status": "verified", "checked_at": core.iso(), "why": "", **kw} for g in core.config("guides")["guides"]})


def test_guides_cover_five_themes_and_follow_the_script_format():
    import re
    cfg = core.config("guides")
    assert cfg["themes"] == ["places", "cafes", "gedi", "night", "weekend"]
    fresh_status()
    pool = writer.guide_pool(core.load("guides-status.json"))
    assert len(pool) == len(cfg["guides"])
    for theme in cfg["themes"]:
        assert sum(s["theme"] == theme for s in pool) >= 3, theme
    for s in pool:
        assert writer.check(s) == [], s["id"]
        assert 5 <= len(s["lines"]) <= 7 and s["kind"] == "guide" and s["sources"]
        shown = " ".join([s["cover_title"], s["caption"]] + [x[k] for x in s["lines"] for k in ("text", "head", "chip") if x.get(k)])
        assert not re.search(r"[\u0900-\u097F]", shown), s["id"]
        assert all(re.search(r"[\u0900-\u097F]", x["say"]) for x in s["lines"]) and all(x["art"] in __import__("tricity.draw", fromlist=["PROPS"]).PROPS for x in s["lines"])
        assert s["caption"].count("?") == 1 and 3 <= len(s["hashtags"]) <= 6 and "?" in s["lines"][-1]["text"]
        assert all(len(x["head"]) <= 26 and len(x.get("chip") or "") <= 22 for x in s["lines"]) and len(s["cover_title"]) <= 32
    assert all("traffic rules" in " ".join(x["text"] for x in s["lines"]).lower() for s in pool if s["theme"] == "gedi")


def test_guide_gate_rejects_unsafe_or_unsourced_wording():
    fresh_status()
    s = writer.guide_pool(core.load("guides-status.json"))[0]
    for edit, reason in ((lambda x: x["lines"][1].update(text="Drunk driving is fun."), "unsafe wording"),
                         (lambda x: x["lines"][1].update(chip="₹99 only"), "numbers without a source"),
                         (lambda x: x.update(caption=x["caption"] + " Why not?"), "exactly one question"),
                         (lambda x: x.update(hashtags=["#a"]), "3 to 6 hashtags"),
                         (lambda x: x["lines"].__delitem__(slice(4, None)), "expected 5 to 7"),
                         (lambda x: x.update(caption="This is the best in the world.\n\nOk?"), "banned phrase")):
        t = json.loads(json.dumps(s))
        edit(t)
        assert any(reason in p for p in writer.check(t)), reason
    gedi = next(x for x in writer.guide_pool(core.load("guides-status.json")) if x["theme"] == "gedi")
    gedi["lines"] = [{**x, "text": x["text"].replace("traffic rules", "road")} for x in gedi["lines"]]
    gedi["caption"] = gedi["caption"].replace("traffic rules", "road")
    assert any("traffic rules" in p for p in writer.check(gedi))


def test_guide_facts_are_rechecked_and_never_go_stale_for_good(monkeypatch):
    guide_pages(monkeypatch)
    with core.Run("discover") as run:
        state = discover.refresh_guides(run)
    assert {v["status"] for v in state.values()} == {"verified"}
    # a changed page drops only the guides that read it
    guide_pages(monkeypatch, bad=["Free of cost (ID proof required)"])
    old = core.load("guides-status.json")
    core.save("guides-status.json", {k: {**v, "checked_at": core.iso(core.now() - timedelta(days=7))} for k, v in old.items()})
    with core.Run("discover") as run:
        state = discover.refresh_guides(run)
    assert state["guide-places-capitol"]["status"] == "changed" and state["guide-places-sukhna"]["status"] == "verified"
    assert "guide-places-capitol" not in [s["id"] for s in writer.guide_pool(state)]
    # the page is fixed: the next daily check brings the guide back by itself
    guide_pages(monkeypatch)
    with core.Run("discover") as run:
        state = discover.refresh_guides(run)
    assert state["guide-places-capitol"]["status"] == "verified"
    # an outage keeps the last good check, which is what the 10-day gate then judges
    monkeypatch.setattr(discover, "fetch", lambda url: (_ for _ in ()).throw(core.HttpError("down")))
    core.save("guides-status.json", {k: {**v, "checked_at": core.iso(core.now() - timedelta(days=7))} for k, v in state.items()})
    with core.Run("discover") as run:
        kept = discover.refresh_guides(run)
    assert kept["guide-places-capitol"]["checked_at"] == core.load("guides-status.json")["guide-places-capitol"]["checked_at"] and kept["guide-places-capitol"]["status"] == "verified"
    core.save("guides-status.json", {k: {**v, "checked_at": core.iso(core.now() - timedelta(days=12))} for k, v in state.items()})
    with core.Run("t") as run:
        assert writer.choose_guide(run) == []   # stale and unreachable: held, with the reason in the run notes
    assert any("re-checking" in n for n in run.r["notes"])


def test_choose_guide_rotates_themes_and_does_not_repeat_for_weeks(monkeypatch):
    guide_pages(monkeypatch)
    seen, themes = [], []
    for day in range(14):
        with core.Run("t") as run:
            g = writer.choose_guide(run)[0]
        seen.append(g["id"])
        themes.append(g["theme"])
        core.save("history.json", core.load("history.json", []) + [{"id": g["id"], "title": g["title"], "pillar": g["pillar"], "created": core.iso(core.now() - timedelta(days=14 - day))}])
    assert len(set(seen)) == 14
    assert themes[:5] == core.config("guides")["themes"] and set(themes[:5]) == set(themes[5:10])


def attempt(monkeypatch, picks_news=None):
    monkeypatch.setattr(ops.stories, "available", lambda: True)
    monkeypatch.setattr(ops.stories, "daily", lambda run: picks_news or [])
    monkeypatch.setattr(ops, "make", lambda s, run, folder=None: {"video": "v.mp4", "cover": "c.jpg", "story": "s.jpg", "subtitles": "s.srt", "slides": [], "seconds": 20, "voice": "edge", "sha256": "x"})
    with core.Run("produce") as run:
        ops.produce(run)
    return run


def test_guide_is_made_only_after_the_last_news_attempt_fails(monkeypatch):
    guide_pages(monkeypatch)
    for n in (1, 2):
        run = attempt(monkeypatch)
        assert run.r["status"] == "skipped" and ops.items() == [], n
    run = attempt(monkeypatch)
    item = ops.items()[0]
    assert len(ops.items()) == 1 and item["script"]["kind"] == "guide" and item["status"] == "approved" and run.r["status"] != "skipped"
    assert abs((core.parse_dt(item["scheduled_at"]) - core.now()).total_seconds()) < 5   # goes out today, not tomorrow
    assert ops.covered_today()
    run = attempt(monkeypatch)                       # a later run never makes a second one
    assert len(ops.items()) == 1 and run.r["status"] == "skipped"


def test_news_beats_the_guide(monkeypatch):
    guide_pages(monkeypatch)
    news = {"id": "news-1", "pillar": "updates", "kind": "story", "title": "News", "cover_title": "News", "caption": "c", "hashtags": ["#a"], "lines": [], "sources": [], "facts": []}
    monkeypatch.setattr(ops.writer, "choose_guide", lambda run, skip=(): pytest.fail("a guide was chosen although news exists"))
    monkeypatch.setattr(ops.writer, "sensitive", lambda s: [])
    attempt(monkeypatch, [news])
    assert [i["script"]["kind"] for i in ops.items()] == ["story"]


def test_guide_never_posts_before_the_news_window_closes_and_news_goes_first(monkeypatch):
    evergreen_allowed(monkeypatch)
    ops.put(item_for("g1", "guide", "approved", at="2020-01-01T12:30:00+05:30"))
    monkeypatch.setattr(ops, "now", lambda: core.now().replace(hour=9, minute=0))
    def go_publish():
        with core.Run("publish") as run:
            ops.publish(run, meta=Meta())
        return run.r["notes"][-1]
    assert "nothing is approved and due" in go_publish()
    core.save("news-state.json", {"date": ops.today(), "attempts": 2, "made": False})
    assert "secrets are not set" in go_publish()
    ops.put(item_for("n1", "story", "approved", at="2020-01-01T12:30:00+05:30"))
    assert [i["id"] for i in ops.due()][0] == "n1"
    off = ops.config
    monkeypatch.setattr(ops, "config", lambda name: {**off(name), "stories": {**off(name)["stories"], "guide_fallback": False, "news_only": True}} if name == "settings" else off(name))
    ops.items()
    for i in ops.items():
        if i["id"] == "n1":
            i.update(status="published", published_at=core.iso())
            ops.put(i)
    assert "nothing is approved and due" in go_publish()   # fallback switched off: no guide


def test_cheap_check_allows_the_guide_run_once_attempts_are_used(tmp_path):
    from tricity import needed
    root = tmp_path / "r"
    (root / "config").mkdir(parents=True)
    (root / "data/queue").mkdir(parents=True)
    today = core.now().date().isoformat()
    cfg = lambda fb: (root / "config/settings.yml").write_text(f"stories:\n  news_attempts: 2\n  guide_fallback: {fb}\n")
    cfg("true")
    (root / "data/news-state.json").write_text(json.dumps({"date": today, "attempts": 2}))
    assert needed.needed(root)
    (root / "data/news-state.json").write_text(json.dumps({"date": today, "attempts": 3, "guide_tries": 2}))
    assert not needed.needed(root)
    (root / "data/news-state.json").write_text(json.dumps({"date": today, "attempts": 3, "guide_tries": 1}))
    cfg("false")
    assert not needed.needed(root)
    (root / "data/queue/g.json").write_text(json.dumps({"status": "approved", "created": today, "script": {"kind": "guide"}}))
    cfg("true")
    assert not needed.needed(root)


def test_a_guide_that_fails_to_render_is_replaced_by_another_one(monkeypatch):
    guide_pages(monkeypatch)
    monkeypatch.setattr(ops.stories, "available", lambda: True)
    monkeypatch.setattr(ops.stories, "daily", lambda run: [])
    tried = []
    def broken(s, run, folder=None):
        tried.append(s["id"])
        raise RuntimeError("video rejected")
    monkeypatch.setattr(ops, "make", broken)
    for _ in range(4):
        with core.Run("produce") as run:
            ops.produce(run)
    assert len(tried) == 2 and tried[0] != tried[1] and ops.items() == []   # two tries, then it stops for the day


def test_verified_headlines_stand_in_before_any_guide(monkeypatch):
    from tricity import stories
    monkeypatch.setattr(stories, "spoken", lambda texts, run: ["यह " * len(t.split()) + " ".join(sorted(writer.numbers(t))) for t in texts])
    core.save("discoveries.json", [lead()])
    s = stories.bulletin(core.Run("t"))[0]
    assert s["kind"] == "story" and writer.check(s) == [] and "Hindustan Times" in s["caption"]
    assert stories.bulletin(core.Run("t")) == []  # the same headline is not repeated


def test_unverified_headlines_are_not_read_out():
    from tricity import stories
    core.save("discoveries.json", [lead(url="https://someblog.test/a", source="Some Blog")])
    assert stories.bulletin(core.Run("t")) == []
