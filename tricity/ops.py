"""Queue, approval, publishing, reporting: everything that changes state."""
import json
import os
import re
import shutil
import subprocess
import tempfile
from collections import Counter, defaultdict
from datetime import datetime, timedelta
from hashlib import sha1
from pathlib import Path

from . import discover, quality, render, stories, voice, writer
from .core import DATA, IST, OUT, HttpError, config, iso, load, now, parse_dt, redact, save
from .meta import Meta, TokenExpired

MAX_TRIES = 12  # half-hourly runs: about six hours before a stuck post is dropped
OPEN = ("awaiting_approval", "approved", "publishing")
REPO = os.environ.get("GITHUB_REPOSITORY", "")


def items():
    folder = DATA / "queue"
    return [json.loads(f.read_text(encoding="utf-8")) for f in sorted(folder.glob("*.json"))] if folder.exists() else []


def put(item):
    save(f"queue/{item['id']}.json", item)


def gh(*args, check=True):
    """GitHub CLI. Returns '' outside Actions, so everything also runs on a laptop."""
    if not REPO or not shutil.which("gh"):
        return ""
    r = subprocess.run(["gh", *args, "--repo", REPO], capture_output=True, text=True)
    if r.returncode and check:
        raise RuntimeError(f"gh {args[0]} {args[1]} failed: {redact(r.stderr.strip())[:300]}")
    return r.stdout.strip()


def asset_url(name):
    return f"https://github.com/{REPO}/releases/download/reels/{name}" if REPO else str(OUT / name)


LOCAL_TAGS = ["#Chandigarh", "#Tricity", "#Mohali", "#Panchkula", "#ChandigarhDiaries", "#ChandigarhReels", "#Update24Chandigarh"]


def full_caption(item):
    s = item["script"]
    tags = list(dict.fromkeys(t for t in [*s["hashtags"], *LOCAL_TAGS] if t))[:6]
    text = s["caption"]
    if "follow" not in text.lower():
        text += f"\n\nSave this, send it to a friend, and follow @{config('settings')['expected_accounts']['instagram'][0]} for daily Chandigarh, Mohali and Panchkula updates."
    return f"{text}\n\nLocation: Chandigarh, India\n\n{' '.join(tags)}\n\n{item['ref']}"


# ---------------------------------------------------------------- produce
def make(script, run, folder=None):
    """Script to finished files. Raises if any quality gate fails."""
    folder = Path(folder or OUT)
    folder.mkdir(parents=True, exist_ok=True)
    problems = writer.check(script)
    if problems:
        raise RuntimeError(f"script rejected: {'; '.join(problems)}")
    cfg, sid = config("settings"), script["id"]
    speech, timing, engine = voice.narrate(script["lines"], cfg["voice"])
    total = timing[-1][1] + .12 + render.OUTRO
    seed = int(sha1(sid.encode()).hexdigest()[:6], 16)
    wav, mp4 = folder / f"{sid}.wav", folder / f"{sid}.mp4"
    voice.mix(speech, total, wav, seed)
    cues, _ = render.video(script, timing, wav, mp4)
    bad = quality.check_video(mp4, script, cues, timing, total)
    if bad:
        mp4.rename(folder / f"{sid}.rejected.mp4")
        raise RuntimeError(f"video rejected: {'; '.join(bad)}")
    wav.unlink()
    render.srt(cues, folder / f"{sid}.srt")
    render.cover(script, folder / f"{sid}-cover.jpg")
    render.story(script, folder / f"{sid}-story.jpg")
    tmp = Path(tempfile.mkdtemp())
    slides = []
    for i, n in enumerate(render.carousel(script, tmp), 1):
        slides.append(f"{sid}-slide{i}.jpg")
        shutil.move(tmp / n, folder / slides[-1])
    run.note(f"{sid}: {total:.1f}s reel, voice {engine}, passed every video check")
    return {"video": mp4.name, "cover": f"{sid}-cover.jpg", "story": f"{sid}-story.jpg", "subtitles": f"{sid}.srt", "slides": slides,
            "seconds": round(total, 1), "voice": engine, "sha256": quality.sha(mp4)}


def issue_body(item):
    s, m = item["script"], item["media"]
    rows = "\n".join(f"| {i} | {x['text']} | {x['say']} | {x['head']} |" for i, x in enumerate(s["lines"], 1))
    srcs = "\n".join(f"- [{x['label']}]({x['url']}), checked {x['checked_at'][:10]}" for x in s["sources"])
    flags = "\n".join(f"- {f}" for f in item["review_flags"]) or "- none"
    return (f"**[Watch the reel]({asset_url(m['video'])})** ({m['seconds']} s) · [cover]({asset_url(m['cover'])}) · [story]({asset_url(m['story'])})\n\n"
            f"![cover]({asset_url(m['cover'])})\n\n### Nothing to do\nIt posts by itself. To stop it, add the label **rejected** before its time.\n\n"
            f"### Caption\n```\n{full_caption(item)}\n```\n### Script\n| # | Subtitle (English) | Voice-over (Hindi) | Heading |\n|---|---|---|---|\n{rows}\n\n### Sources\n{srcs}\n\n### Check these first\n{flags}\n\n"
            f"Pillar: {s['pillar_label']} · Voice: {m['voice']} · Item: `{item['id']}`")


def today():
    return now().date().isoformat()


def news_state():
    """How many production runs have looked for news today, and whether a story came out of them."""
    s = load("news-state.json", {})
    return s if s.get("date") == today() else {"date": today(), "attempts": 0, "made": False}


def covered_today():
    """Something has already gone out today, or today's news reel is made and waiting to go."""
    return any((i.get("published_at") or "")[:10] == today() or (i["script"].get("kind") in ("story", "guide") and i["created"][:10] == today()
               and i["status"] in (*OPEN, "published", "partial")) for i in items())


def news_closed():
    """Evergreen reels may post only once the day's news attempts are over (or it is late), so news always has the first chance."""
    cfg = config("settings")["stories"]
    h, m = map(int, cfg["news_cutoff"].split(":"))
    return news_state()["attempts"] >= cfg["news_attempts"] or now() >= now().replace(hour=h, minute=m, second=0, microsecond=0)


def guide_fallback():
    return bool(config("settings")["stories"].get("guide_fallback"))


def expire_stale_news(run):
    """News that missed its day is dropped, never posted late. A guide that waited three days makes way for a fresh one."""
    for i in items():
        s = i["script"]
        if i["status"] in ("awaiting_approval", "approved") and s.get("kind") == "guide" and parse_dt(i["created"]) < now() - timedelta(days=3):
            i.update(status="expired", why=["the guide waited too long; a fresh one is made when needed"])
            put(i)
            run.note(f"{i['id']} expired unposted: the guide is too old")
            continue
        if i["status"] in ("awaiting_approval", "approved") and s.get("kind") == "story" and s.get("expires_at") and parse_dt(s["expires_at"]) < now():
            i.update(status="expired", why=["the news is too old to post"])
            put(i)
            run.note(f"{i['id']} expired unposted: the news is too old")
            if i["issue"]:
                gh("issue", "comment", str(i["issue"]), "--body", "This news was not posted in time, so it expired instead of going out late.", check=False)
                gh("issue", "close", str(i["issue"]), check=False)


def produce(run, count=1):
    """Today's news first. Evergreen reels are made only when news_only is false and the last news attempt of the day found nothing."""
    cfg, picks = config("settings"), []
    news_only = bool(cfg["stories"].get("news_only"))
    if covered_today():
        return run.skip("today already has a post or a news reel, nothing to make")
    st = news_state()
    st["attempts"] += 1
    save("news-state.json", st)
    if stories.available():
        try:
            picks = stories.daily(run)
        except Exception as e:
            run.error(f"story writer: {type(e).__name__}: {e}")
        if picks and (cfg["mode"] == "auto" or any(not writer.sensitive(s) for s in picks)):
            count = 0
    else:
        run.note("no writing model today, so no news can be written")
    if not picks and news_closed() and stories.available():  # real news, even unwritten, comes before any guide
        try:
            picks = stories.bulletin(run)
        except Exception as e:
            run.error(f"headlines bulletin: {type(e).__name__}: {e}")
        count = 0 if picks else count
    if picks:
        save("news-state.json", {**st, "made": True})
    elif not news_closed():
        return run.skip(f"no usable news yet (attempt {st['attempts']} of {cfg['stories']['news_attempts']}); the next run tries again")
    elif guide_fallback() and st.get("guide_tries", 0) < 2:
        # The last news attempt is over and found nothing: a guide stands in. News always had the first chance.
        st["guide_tries"] = st.get("guide_tries", 0) + 1
        save("news-state.json", st)
        picks = writer.choose_guide(run, skip=st.get("guide_failed", []))
        count = 0 if picks else count
        if not picks:
            run.note("no verified guide is ready")
    if news_only and not picks:
        return run.skip(f"no usable news after attempt {st['attempts']}; news_only is on, so no evergreen reel is made")
    waiting = sum(i["status"] in OPEN for i in items())
    count = min(count, config("settings")["queue_target"] - waiting)
    if count <= 0 and not picks:
        return run.skip(f"{waiting} reels are already waiting; approve or reject some first")
    picks += writer.choose(run, count) if count > 0 else []
    if not picks:
        return run.skip("no verified idea is left that has not been used; add places to config/places.yml or an OPENROUTER_API_KEY")
    for s in picks:
        try:
            media = make(s, run)
        except Exception as e:
            run.error(f"{s['id']}: {e}")
            if s.get("kind") == "guide":  # the next try takes a different guide
                save("news-state.json", {**news_state(), "guide_failed": [*news_state().get("guide_failed", []), re.sub(r"-r\d{8}$", "", s["id"])]})
            continue
        item = {"id": s["id"], "ref": "TU" + sha1(s["id"].encode()).hexdigest()[:6].upper(), "status": "awaiting_approval", "created": iso(),
                "script": s, "media": media, "review_flags": writer.sensitive(s), "scheduled_at": None, "platforms": {}, "issue": None}
        files = [str(OUT / f) for f in (media["video"], media["cover"], media["story"], media["subtitles"], *media["slides"])]
        if REPO:
            gh("release", "create", "reels", "--title", "Reel files", "--notes", "Rendered media for the approval queue.", "--latest=false", check=False)
            gh("release", "upload", "reels", *files, "--clobber")
            body = OUT / "issue.md"
            body.write_text(issue_body(item), encoding="utf-8")
            for name, col in (("awaiting-approval", "FFB000"), ("approved", "1E8A5A"), ("rejected", "E4432D"), ("automation", "2456E6")):
                gh("label", "create", name, "--color", col, "--force", check=False)
            url = gh("issue", "create", "--title", f"Reel: {s['cover_title']}", "--body-file", str(body), "--label", "awaiting-approval")
            item["issue"] = int(url.rsplit("/", 1)[-1])
        mode = config("settings")["mode"]
        if mode == "auto" or (mode == "trusted" and not item["review_flags"]):
            schedule(item)
            if item["issue"]:
                gh("issue", "edit", str(item["issue"]), "--remove-label", "awaiting-approval", check=False)
                gh("issue", "comment", str(item["issue"]), "--body", ("Passed the fact gates. Posting right away." if parse_dt(item["scheduled_at"]) <= now() + timedelta(minutes=5) else f"Passed the fact gates. Posts by itself after {item['scheduled_at'][:16].replace('T', ' ')} IST.") + " Add the label **rejected** to stop it.", check=False)
        put(item)
        hist = load("history.json", [])
        save("history.json", hist + [{"id": s["id"], "title": s["title"], "pillar": s["pillar"], "sha256": media["sha256"], "created": iso()}])
        run.r["processed"] += 1


# ---------------------------------------------------------------- approve
def schedule(item, start=None):
    """Next free day, rotating through the test windows so they can be compared fairly.
    A news story goes out right now; an evergreen reel in its place moves back."""
    cfg, start = config("settings"), start or now()
    others = [i for i in items() if i["id"] != item["id"] and i.get("scheduled_at")]
    per_day = Counter(i["scheduled_at"][:10] for i in others if i["status"] in (*OPEN, "published"))
    h, m = map(int, cfg["slots"][len(others) % len(cfg["slots"])].split(":"))
    day = start.date()
    if item["script"].get("kind") == "story":
        # News goes out the moment it is made. If today already has its post, it takes the first slot tomorrow.
        today_ = start.date().isoformat()
        busy = any((i.get("published_at") or "")[:10] == today_ or (i["scheduled_at"][:10] == today_ and i["status"] in OPEN and i["script"].get("kind") == "story") for i in others)
        tomorrow = day + timedelta(days=1)
        for at in [start] if not busy else [datetime(tomorrow.year, tomorrow.month, tomorrow.day, *map(int, s.split(":")), tzinfo=IST) for s in cfg["slots"]]:
            same_day = [i for i in others if i["scheduled_at"][:10] == at.date().isoformat() and i["status"] in (*OPEN, "published")]
            if any(i["status"] != "approved" or i["script"].get("kind") == "story" for i in same_day):
                continue
            item.update(status="approved", approved_at=iso(), scheduled_at=iso(at))
            put(item)
            for i in same_day:
                i["scheduled_at"] = None
                put(i)
                schedule(i, datetime(at.year, at.month, at.day, 23, 59, tzinfo=IST))
                put(i)
            return
    if item["script"].get("kind") == "guide":
        # A guide is made only after the news attempts failed, so it goes out now, unless today already has a post.
        today_ = start.date().isoformat()
        if not any((i.get("published_at") or "")[:10] == today_ or (i["scheduled_at"][:10] == today_ and i["status"] in OPEN) for i in others):
            item.update(status="approved", approved_at=iso(), scheduled_at=iso(start))
            return
    while True:
        at = datetime(day.year, day.month, day.day, h, m, tzinfo=IST)
        if at > start and per_day[day.isoformat()] < cfg["max_posts_per_day"]:
            break
        day += timedelta(days=1)
    item.update(status="approved", approved_at=iso(), scheduled_at=iso(at))


def decide(run, ref, approve=True):
    item = next((i for i in items() if str(i["issue"]) == str(ref) or i["id"] == ref), None)
    if not item:
        return run.skip(f"no queued reel matches {ref}")
    allowed = ("awaiting_approval", "needs_recheck") if approve else ("awaiting_approval", "needs_recheck", "approved")
    if item["status"] not in allowed:
        return run.skip(f"{item['id']} is already {item['status']}")
    if approve:
        schedule(item)
        msg = f"Approved. Scheduled for {item['scheduled_at'][:16].replace('T', ' ')} IST."
    else:
        item["status"], msg = "rejected", "Rejected. It will not be posted."
    put(item)
    run.r["processed"] = 1
    run.note(f"{item['id']}: {msg}")
    if item["issue"]:
        gh("issue", "comment", str(item["issue"]), "--body", msg, check=False)
        gh("issue", "edit", str(item["issue"]), "--remove-label", "awaiting-approval", check=False)
        if not approve:
            gh("issue", "close", str(item["issue"]), check=False)


# ---------------------------------------------------------------- publish
def refresh_facts(item, run):
    """Pull in the latest official-page check for this reel's sources."""
    if item["script"].get("kind") == "guide":
        gid = re.sub(r"-r\d{8}$", "", item["id"])
        try:
            st = discover.refresh_guides(run).get(gid)
        except Exception:
            st = load("guides-status.json", {}).get(gid)
        if not st or st["status"] == "changed":
            return f"{gid}: the source page has changed"
        if st["status"] == "verified":
            for src in item["script"]["sources"]:
                src["checked_at"] = max(src["checked_at"], st["checked_at"])
            item["script"]["verified_at"] = min(x["checked_at"] for x in item["script"]["sources"])
        return None
    status = load("places-status.json", {})
    for src in item["script"]["sources"]:
        for p in config("places")["places"]:
            st = status.get(p["id"])
            if p["source"]["url"] != src["url"] or not st or p["name"].split()[0].lower() not in json.dumps(item["script"]["lines"]).lower():
                continue
            if st["status"] == "changed":
                return f"{p['name']}: the official page has changed"
            if st["status"] == "verified" and st["checked_at"] > src["checked_at"]:
                src["checked_at"] = st["checked_at"]
    item["script"]["verified_at"] = min(x["checked_at"] for x in item["script"]["sources"])
    return None


def due(at=None, force=False):
    at = at or now()
    ready = [i for i in items() if i["status"] in ("approved", "publishing") and (force or parse_dt(i["scheduled_at"]) <= at)]
    return sorted(ready, key=lambda i: (i["status"] != "publishing", i["script"].get("kind") != "story", i["scheduled_at"]))


def post_stories(run, meta, item, video):
    """Put the reel on both Stories as well. Each platform is tried again on the next run until it works."""
    for name, send in (("instagram", meta.ig_story), ("facebook", meta.fb_story)):
        st = item["platforms"][name]
        if st.get("story") or st.get("story_tries", 0) >= 3:
            continue
        st["story_tries"] = st.get("story_tries", 0) + 1
        put(item)
        try:
            st["story"] = send(video)
            run.note(f"{name} story posted")
        except Exception as e:
            run.error(f"{name} story: {e}")
        put(item)


def fetch_video(item, folder):
    video = folder / item["media"]["video"]
    if not video.exists():
        folder.mkdir(parents=True, exist_ok=True)
        gh("release", "download", "reels", "--pattern", item["media"]["video"], "--dir", str(folder), "--clobber")
    return video


def publish(run, force=False, meta=None, media_dir=None, dry=False):
    cfg = config("settings")
    if not cfg["publishing_enabled"]:
        return run.skip("publishing_enabled is false in config/settings.yml")
    expire_stale_news(run)
    news_only = bool(cfg["stories"].get("news_only"))
    open_now = lambda i: force or i["status"] == "publishing" or news_closed()  # evergreen and guide reels wait until the news attempts are over
    ready, recent = [i for i in due(force=force) if i["script"].get("kind") == "story" or (i["script"].get("kind") == "guide" and guide_fallback() and open_now(i)) or (not news_only and open_now(i))], iso(now() - timedelta(hours=20))
    no_story = [i for i in items() if cfg.get("post_story") and i["status"] == "published" and i["published_at"] > recent
                and any(not p.get("story") and p.get("story_tries", 0) < 3 for p in i["platforms"].values())]
    if not ready and not no_story:
        return run.skip("nothing is approved and due")
    meta = meta or Meta()
    if meta.missing():
        return run.skip(f"{len(ready)} reel(s) ready, but these secrets are not set: {', '.join(meta.missing())}")
    page, user = meta.check_accounts()
    run.note(f"connected to {page} and @{user}")
    folder = Path(media_dir or OUT)
    for item in [] if dry else no_story:
        post_stories(run, meta, item, fetch_video(item, folder))
        run.r["processed"] += 1
    today = now().date().isoformat()
    done_today = sum(1 for i in items() if (i.get("published_at") or "")[:10] == today)
    for item in ready[: max(0, cfg["max_posts_per_day"] - done_today) or (1 if force else 0)]:
        why = refresh_facts(item, run)
        problems = ([why] if why else []) + writer.check(item["script"])
        if problems:
            item["status"], item["why"] = ("expired" if any("passed" in p for p in problems) else "needs_recheck"), problems
            put(item)
            run.error(f"{item['id']} held back: {'; '.join(problems)}")
            if item["issue"]:
                gh("issue", "comment", str(item["issue"]), "--body", "Held back: " + "; ".join(problems) + ". Fix the facts, then remove and re-add the **approved** label.", check=False)
            continue
        if not dry:
            item["tries"] = item.get("tries", 0) + 1
            if item["tries"] > MAX_TRIES and parse_dt(item["scheduled_at"]) < now() - timedelta(days=2):  # an outage alone is not enough  # one stuck reel must not hold up every reel behind it
                out = any(p.get("id") for p in item["platforms"].values())
                item.update(status="partial" if out else "failed", **({"published_at": iso()} if out else {}))
                put(item)
                run.error(f"{item['id']}: given up after {MAX_TRIES} tries")
                continue
            put(item)
        video = fetch_video(item, folder)
        if quality.sha(video) != item["media"]["sha256"]:
            run.error(f"{item['id']}: the video file differs from the one that was approved")
            continue
        if dry:
            run.note(f"dry run: {item['id']} is ready for both platforms")
            run.r["processed"] += 1
            continue
        item["status"] = "publishing"
        put(item)
        cover = asset_url(item["media"]["cover"]) if REPO else None
        for name, send in (("instagram", meta.ig_reel), ("facebook", meta.fb_reel)):
            st = item["platforms"].setdefault(name, {})
            if st.get("id"):
                continue  # already out: a retry never posts twice
            try:
                r = send(video, full_caption(item), item["ref"], st, lambda: put(item), cover_url=cover)
                st.update(id=r["id"], permalink=r.get("permalink"), published_at=iso())
                st.pop("error", None)
                run.r["published"] += 1
                run.note(f"{name}: confirmed {st['permalink']}")
            except TokenExpired:
                item["tries"] -= 1  # not the reel's fault
                put(item)
                raise
            except Exception as e:
                st["error"] = redact(e)
                run.error(f"{name}: {e}")
            put(item)
        run.r["processed"] += 1
        if all(item["platforms"].get(n, {}).get("id") for n in ("instagram", "facebook")):
            item.update(status="published", published_at=iso())
            if cfg.get("post_story"):
                post_stories(run, meta, item, video)
            if item["issue"]:
                links = "\n".join(f"- {n}: {v['permalink']}" for n, v in item["platforms"].items())
                gh("issue", "comment", str(item["issue"]), "--body", f"Published.\n{links}", check=False)
                gh("issue", "close", str(item["issue"]), check=False)
        put(item)


def publish_carousel(run, meta=None):
    """Repost a reel that did its round as a swipeable carousel, for people who save posts."""
    cut = iso(now() - timedelta(days=5))
    pool = [i for i in items() if i["status"] == "published" and i["published_at"] < cut and not i.get("carousel") and len(i["media"]["slides"]) >= 4
            and not writer.check(i["script"])]
    meta = meta or Meta()
    if not pool or meta.missing() or not REPO:
        return run.skip("no carousel is due" if not pool else "Meta secrets are not set")
    meta.check_accounts()
    item = pool[0]
    r = meta.ig_images([asset_url(s) for s in item["media"]["slides"]], full_caption(item))
    item["carousel"] = {"id": r["id"], "published_at": iso()}
    put(item)
    run.r["processed"] = run.r["published"] = 1


# ---------------------------------------------------------------- numbers
def group_report(rows, key):
    g = defaultdict(list)
    for r in rows:
        g[r[key]].append(r)
    avg = lambda rs, k: round(sum(x[k] for x in rs) / len(rs), 2)
    return sorted(({"name": k, "posts": len(v), "views": avg(v, "views"), "saves_shares_per_100": avg(v, "useful")} for k, v in g.items()), key=lambda x: -x["saves_shares_per_100"])


def analytics(run, meta=None):
    meta, perf = meta or Meta(), load("performance.json", {"posts": {}, "followers": {}})
    live = [i for i in items() if any(p.get("id") for p in i["platforms"].values())]
    if meta.missing():
        run.note(f"no platform numbers: {', '.join(meta.missing())} not set")
    else:
        perf["followers"][iso()[:10]] = meta.followers()
        for i in live:
            ig, fb = i["platforms"].get("instagram", {}).get("id"), i["platforms"].get("facebook", {}).get("id")
            m = {"instagram": meta.ig_metrics(ig) if ig else {}, "facebook": meta.fb_metrics(fb) if fb else {}, "updated": iso()}
            perf["posts"][i["id"]] = m
            run.r["processed"] += 1
    save("performance.json", perf)
    rows = []
    for i in live:
        m = perf["posts"].get(i["id"], {}).get("instagram", {})
        if m.get("views"):
            sec = i["media"]["seconds"]
            rows.append({"id": i["id"], "pillar": i["script"]["pillar"], "format": i["script"].get("format", "hand-written"), "slot": (i.get("scheduled_at") or "")[11:16],
                         "length": "under 20 s" if sec < 20 else "20 to 30 s" if sec < 30 else "over 30 s", "views": m["views"],
                         "useful": 100 * (m.get("saved", 0) + m.get("shares", 0)) / m["views"]})
    out = ["# Performance report", f"Updated {iso()[:16].replace('T', ' ')} IST. {len(rows)} reels with numbers.", ""]
    if len(rows) < 6:
        out.append("Not enough posts yet to compare pillars or posting times. Comparisons start at 6 reels.")
    else:
        for title, key in (("Pillars", "pillar"), ("Posting time", "slot"), ("Length", "length"), ("Format", "format")):
            out += [f"## {title}", "| | Posts | Average views | Saves + shares per 100 views |", "|---|---|---|---|"]
            out += [f"| {r['name']} | {r['posts']} | {r['views']} | {r['saves_shares_per_100']} |" for r in group_report(rows, key)] + [""]
    queue = Counter(i["status"] for i in items())
    out += ["", "## Queue"] + [f"- {k.replace('_', ' ')}: {v}" for k, v in sorted(queue.items())]
    (DATA / "report.md").parent.mkdir(parents=True, exist_ok=True)
    (DATA / "report.md").write_text("\n".join(out) + "\n", encoding="utf-8")
    run.note(f"report written: {len(rows)} reels with numbers, queue {dict(queue)}")
    return rows


RULES = [("abuse", r"\b(idiot|stupid|bakwas|gandu|chutiya|bc|mc)\b"), ("spam", r"https?://|earn money|dm me|crypto|follow back|giveaway"),
         ("complaint", r"\b(wrong|galat|fake|misleading|refund|scam|worst)\b"), ("safety", r"\b(accident|unsafe|harass|stolen|emergency)\b"),
         ("collaboration", r"\b(collab|promotion|promote|paid|sponsor|business enquiry)\b"), ("price", r"\b(price|kitne|cost|ticket|charges|fees?|rate)\b|₹"),
         ("event", r"\b(kab|when|date|time|timing|event|concert)\b"), ("recommendation", r"\b(suggest|recommend|best|kahan|where|jagah|place|cafe)\b")]
DRAFT = {"price": "The price is in the caption, with the date we checked it. Please look at the official page before you go.", "event": "The date and time are in the caption. Please confirm on the ticket page before booking.",
         "recommendation": "Which area, and for how many people? We will add it to a coming plan.", "collaboration": "Thanks! Please send the details by DM. We always label paid posts clearly.", "general": "Thank you! What else should we cover?"}
ESCALATE = {"abuse", "complaint", "safety"}


def classify(text):
    t = text.lower()
    return next((name for name, rx in RULES if re.search(rx, t)), "general")


def community(run, meta=None):
    """Sort new comments and draft replies. Text and usernames are never stored: this repository is public."""
    meta = meta or Meta()
    if meta.missing():
        return run.skip(f"not set: {', '.join(meta.missing())}")
    seen, counts, todo = set(load("comments-seen.json", [])), Counter(), []
    for i in [x for x in items() if x["platforms"].get("instagram", {}).get("id")][-20:]:
        for c in meta.comments(i["platforms"]["instagram"]["id"]):
            if c["id"] in seen:
                continue
            seen.add(c["id"])
            kind = classify(c.get("text", ""))
            counts[kind] += 1
            if kind != "spam":
                todo.append({"post": i["platforms"]["instagram"].get("permalink"), "comment_id": c["id"], "type": kind, "escalate": kind in ESCALATE, "draft": DRAFT.get(kind)})
    save("comments-seen.json", sorted(seen)[-3000:])
    save("comments.json", todo)
    run.r["processed"] = sum(counts.values())
    run.note(f"new comments: {dict(counts) or 'none'}")


def maintain(run, meta=None):
    """Weekly health check. Anything needing a person becomes a GitHub issue."""
    todo, meta = [], meta or Meta()
    if meta.missing():
        todo.append(f"Meta is not connected. Missing secrets: {', '.join(meta.missing())}")
    else:
        try:
            try:
                t = meta.token_info()
            except HttpError as e:  # Meta lets only the app's own developers inspect a token
                run.note(f"token expiry could not be checked: {e}")
                t = {"valid": True, "days_left": None, "missing_scopes": []}
            if not t["valid"]:
                todo.append("The Meta token is not valid. Create a new one.")
            elif t["days_left"] is not None and t["days_left"] < 14:
                todo.append(f"The Meta token expires in {t['days_left']} days.")
            if t["missing_scopes"]:
                todo.append(f"The Meta token lacks: {', '.join(t['missing_scopes'])}")
            meta.check_accounts()
        except Exception as e:  # a dead token must still reach the weekly issue
            todo.append(f"Meta check failed: {redact(e)}")
    week = iso(now() - timedelta(days=7))
    runs = [r for r in load("runs.json", []) if r["started"] > week]
    fails = Counter(r["workflow"] for r in runs if r["status"] in ("failed", "completed_with_errors"))
    todo += [f"{k}: {v} run(s) with errors this week" for k, v in fails.items()]
    stale = [i["id"] for i in items() if i["status"] == "awaiting_approval" and i["created"] < week]
    if stale:
        todo.append(f"Waiting for approval for over a week: {', '.join(stale)}")
    changed = [k for k, v in {**load("places-status.json", {}), **load("guides-status.json", {})}.items() if v["status"] != "verified"]
    if changed:
        todo.append(f"Official pages changed or unreadable for: {', '.join(changed)}. Update config/places.yml or config/guides.yml.")
    for i in items():
        if i["status"] in ("awaiting_approval", "approved") and i["script"].get("expires_at") and parse_dt(i["script"]["expires_at"]) < now():
            i["status"] = "expired"
            put(i)
            run.note(f"{i['id']} expired")
    cost = sum(r["cost_usd"] for r in runs)
    body = f"{len(runs)} runs this week, {sum(r['published'] for r in runs)} posts, ${cost:.4f} spent.\n\n" + ("\n".join(f"- [ ] {t}" for t in todo) or "Nothing needs attention.")
    (DATA / "maintenance.md").write_text(f"# Weekly check, {iso()[:10]}\n\n{body}\n", encoding="utf-8")
    run.r["processed"] = len(runs) or 1
    for t in todo:
        run.note(t)
    if todo:
        gh("issue", "create", "--title", f"Weekly check {iso()[:10]}", "--body", body, "--label", "automation", check=False)
