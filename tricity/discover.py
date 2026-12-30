"""Find leads (RSS), read event listings (schema.org Event data) and verify both events and places."""
import html
import json
import re
import urllib.robotparser
from datetime import timedelta
from difflib import SequenceMatcher
from urllib.parse import parse_qs, urlparse

import feedparser

from .core import HttpError, config, http, iso, load, now, parse_dt, save, slug

_robots = {}
STOP = {"india", "tour", "live", "in", "at", "the", "chandigarh", "mohali", "panchkula", "tricity", "concert", "2026", "2027", "with", "and", "show", "by"}


def allowed(url):
    """Respect robots.txt. An unreachable robots.txt counts as a no."""
    p = urlparse(url)
    if p.netloc not in _robots:
        rp = urllib.robotparser.RobotFileParser()
        try:
            r = http("GET", f"{p.scheme}://{p.netloc}/robots.txt", retries=2, timeout=20, ok_json=False)
            rp.parse(r.text.splitlines())
        except HttpError as e:
            if e.status in (404, 410):  # no robots.txt means no restrictions
                rp.allow_all = True
            else:
                rp.disallow_all = True
        _robots[p.netloc] = rp
    return _robots[p.netloc].can_fetch("Update24Chandigarh", url)


def fetch(url):
    if not allowed(url):
        raise HttpError(f"robots.txt does not allow {url}")
    return http("GET", url, retries=2, timeout=40, ok_json=False).text


def publisher(url):
    """Registrable site name, so www.x.com, m.x.com and x.com count as one publisher."""
    parts = urlparse(url).netloc.split(":")[0].lower().split(".")
    return ".".join(parts[-3:] if len(parts) > 2 and parts[-2] in ("co", "com", "gov", "nic", "ac", "org") else parts[-2:])


NEWS_STOP = {"with", "from", "after", "over", "this", "that", "have", "will", "says", "said", "amid", "into", "news", "live", "updates",
             "chandigarh", "mohali", "panchkula", "tricity", "punjab", "haryana", "police", "their", "about", "been", "more", "than"}


def story_words(title):
    return {w for w in re.findall(r"[a-z0-9]+", title.lower()) if (len(w) > 3 or w.isdigit()) and w not in NEWS_STOP}


def same_story(a, b):
    """Two different publishers carrying the same news: enough distinctive words in common."""
    if publisher(a["source_url"]) == publisher(b["source_url"]):
        return False
    x, y = story_words(a["title"]), story_words(b["title"])
    common = x & y
    return len(common) >= 3 and len(common) / max(1, min(len(x), len(y))) >= .5 or (len(common) >= 2 and SequenceMatcher(None, a["title"].lower(), b["title"].lower()).ratio() > .6)


def link_leads(leads):
    """Record which other publishers carry each lead, so a story can show independent confirmation."""
    for a in leads:
        seen = {}
        for b in leads:
            if b is not a and same_story(a, b):
                seen.setdefault(publisher(b["source_url"]), {"source": b["source"], "url": b["source_url"]})
        a["also_reported_by"] = list(seen.values())
    return leads


def area_of(text):
    t = text.lower()
    return next((a["name"] for a in config("locations")["areas"] if any(re.search(rf"\b{re.escape(k)}\b", t) for k in a["match"])), None)


def pillar_of(text):
    t = text.lower()
    for name, words in config("sources")["pillar_keywords"].items():
        if any(re.search(rf"\b{re.escape(w)}", t) for w in words):
            return name
    return None


def parse_feed(xml, src):
    items = []
    for e in feedparser.parse(xml).entries:
        title = html.unescape(re.sub("<[^>]+>", "", e.get("title", ""))).strip()
        blob = f"{title} {re.sub('<[^>]+>', ' ', e.get('summary', ''))}"
        area, pillar = area_of(blob) or src.get("area"), pillar_of(blob)
        link = e.get("link")
        if link and src.get("unwrap"):
            link = parse_qs(urlparse(link).query).get("url", [link])[0]
        if title and link and area and pillar:
            items.append({"id": slug(title), "title": title, "category": pillar, "location": area, "source": e.get("news_source") or src["name"],
                          "source_url": link, "publisher": publisher(link), "signal_only": bool(src.get("signal_only")), "discovered_at": iso(), "source_published": e.get("published"),
                          "verification_status": "lead_only", "confidence": None})
    return items


def _jsonld(page):
    for raw in re.findall(r"<script[^>]*ld\+json[^>]*>(.*?)</script>", page, re.S | re.I):
        try:
            data = json.loads(raw.strip())
        except ValueError:
            continue
        stack = [data]
        while stack:
            x = stack.pop()
            if isinstance(x, list):
                stack += x
            elif isinstance(x, dict):
                kinds = x.get("@type") or ""
                if any("Event" in k for k in (kinds if isinstance(kinds, list) else [kinds])):
                    yield x
                stack += [v for v in x.values() if isinstance(v, (list, dict))]


def parse_events(page, src):
    out = []
    for e in _jsonld(page):
        name, start = html.unescape(str(e.get("name") or "")).strip(), e.get("startDate")
        loc = e.get("location") or {}
        loc = loc[0] if isinstance(loc, list) and loc else loc
        if not name or not start or not isinstance(loc, dict):
            continue
        addr = loc.get("address")
        addr = ", ".join(str(addr[k]) for k in ("streetAddress", "addressLocality") if addr.get(k)) if isinstance(addr, dict) else str(addr or "")
        venue = html.unescape(str(loc.get("name") or "")).strip()
        try:
            dt = parse_dt(start)
        except ValueError:
            continue
        offers = e.get("offers") or {}
        offers = offers[0] if isinstance(offers, list) and offers else offers
        price = (offers.get("lowPrice") or offers.get("price")) if isinstance(offers, dict) else None
        status = str(e.get("eventStatus") or "")
        out.append({"title": name, "date": dt.date().isoformat(), "time": dt.strftime("%H:%M") if "T" in str(start) else None,
                    "venue": venue or None, "address": addr or None, "area": area_of(f"{venue} {addr} {name}") or src.get("area"),
                    "price_from": float(price) if str(price or "").replace(".", "", 1).isdigit() else None,
                    "cancelled": any(k in status for k in ("Cancelled", "Postponed")),
                    "url": str(e.get("url") or src["url"]), "source": src["name"]})
    return out


def _key(title):
    return {w for w in re.findall(r"[a-z0-9]+", title.lower()) if w not in STOP and len(w) > 2}


def same_event(a, b):
    if a["date"] != b["date"]:
        return False
    x, y = _key(a["title"]), _key(b["title"])
    return bool(x and y) and (len(x & y) / min(len(x), len(y)) >= .6 or SequenceMatcher(None, a["title"].lower(), b["title"].lower()).ratio() > .8)


def merge_events(found, today=None):
    """Group listings of the same event. Two independent sites agreeing on date = corroborated."""
    today = today or now().date().isoformat()
    groups = []
    for e in found:
        if e["date"] < today or not e["area"]:
            continue
        for g in groups:
            if same_event(g["listings"][0], e):
                g["listings"].append(e)
                break
        else:
            groups.append({"listings": [e]})
    out = []
    for g in groups:
        ls = g["listings"]
        sites = {urlparse(x["url"]).netloc.removeprefix("www.") for x in ls} if len({x["source"] for x in ls}) > 1 else {ls[0]["source"]}
        def agree(k):
            vals = {x[k] for x in ls if x[k] is not None}
            return vals.pop() if len(vals) == 1 else None
        times, prices = agree("time"), agree("price_from")
        head = max(ls, key=lambda x: (bool(x["venue"]), -len(x["title"])))
        status = "cancelled" if any(x["cancelled"] for x in ls) else "corroborated" if len(sites) > 1 else "single_source"
        out.append({**head, "id": f"{slug(head['title'])}-{head['date']}", "time": times, "price_from": prices,
                    "verification_status": status, "confidence": {"corroborated": .8, "single_source": .4, "cancelled": 0}[status],
                    "verified_at": iso(), "sources": [{"label": x["source"], "url": x["url"], "checked_at": iso()} for x in ls]})
    return sorted(out, key=lambda x: x["date"])


def verify_place(p):
    """Re-read the official page and confirm every fact string is still printed there."""
    try:
        text = re.sub(r"\s+", " ", html.unescape(re.sub("<[^>]+>", " ", fetch(p["source"]["url"]))))
    except HttpError as e:
        return "unreachable", str(e)
    squash = lambda s: re.sub(r"[\s–—-]+", "", s.lower())
    missing = [f for f in p["evidence"] if squash(f) not in squash(text)]
    return ("changed", f"not found on page: {missing}") if missing else ("verified", "")


def verify_guide(g, cache=None):
    """Re-read every source page of a guide (robots.txt respected) and confirm each evidence string is still printed there."""
    cache = {} if cache is None else cache
    squash = lambda t: re.sub(r"[\s–—-]+", "", t.lower())
    missing, unreachable = [], ""
    for src in g["sources"]:
        try:
            if src["url"] not in cache:
                body = re.sub(r"(?s)<(script|style).*?</\1>", " ", fetch(src["url"]))
                cache[src["url"]] = squash(re.sub(r"\s+", " ", html.unescape(re.sub("<[^>]+>", " ", body))))
        except HttpError as e:
            unreachable = str(e)
            continue
        missing += [f for f in src["evidence"] if squash(f) not in cache[src["url"]]]
    if missing:
        return "changed", f"not found on page: {missing}"
    return ("unreachable", unreachable) if unreachable else ("verified", "")


def refresh_guides(run, max_age_days=5):
    """Keep data/guides-status.json fresh so guide facts never go stale unnoticed.
    A page that changed drops its guide until config/guides.yml is fixed; an unreachable page keeps the last good check."""
    state, cache = load("guides-status.json", {}), {}
    for g in config("guides")["guides"]:
        st = state.get(g["id"])
        if st and st["status"] == "verified" and parse_dt(st["checked_at"]) > now() - timedelta(days=max_age_days):
            continue
        status, why = verify_guide(g, cache)
        if status == "unreachable" and st:
            run.note(f"guide {g['id']}: source unreachable, keeping check from {st['checked_at'][:10]}")
            continue
        state[g["id"]] = {"status": status, "checked_at": iso(), "why": why}
        if status != "verified":
            run.error(f"guide {g['id']}: {status} {why}")
    save("guides-status.json", state)
    return state


def discover(run):
    cfg, leads, events = config("sources"), [], []
    for src in cfg["feeds"]:
        try:
            got = parse_feed(fetch(src["url"]), src)
            leads += got
            run.note(f"{src['name']}: {len(got)} relevant leads")
        except HttpError as e:
            (run.note if src.get("optional") else run.error)(f"{src['name']}: {e}")
    for src in cfg["event_pages"]:
        try:
            got = parse_events(fetch(src["url"]), src)
            events += got
            run.note(f"{src['name']}: {len(got)} events")
        except HttpError as e:
            run.error(f"{src['name']}: {e}")
    link_leads(leads)
    if cfg.get("trends"):
        try:
            save("trends.json", [e.get("title", "").lower() for e in feedparser.parse(fetch(cfg["trends"])).entries])
        except HttpError as e:
            run.note(f"trends: {e}")
    old = load("discoveries.json", [])
    seen = {x["id"] for x in old}
    fresh = [x for x in {x["id"]: x for x in leads}.values() if x["id"] not in seen]
    cut = iso(now() - timedelta(days=30))
    save("discoveries.json", [x for x in old if x["discovered_at"] > cut] + fresh)
    if events:
        save("events.json", merge_events(events))
    places, state = config("places")["places"], load("places-status.json", {})
    for p in places:
        st = state.get(p["id"])
        if st and st["status"] == "verified" and parse_dt(st["checked_at"]) > now() - timedelta(days=6):
            continue
        status, why = verify_place(p)
        if status == "unreachable" and st:
            run.note(f"{p['name']}: official page unreachable, keeping check from {st['checked_at'][:10]}")
            continue
        state[p["id"]] = {"status": status, "checked_at": iso(), "why": why}
        if status != "verified":
            run.error(f"{p['name']}: {status} {why}")
    save("places-status.json", state)
    try:
        gs = refresh_guides(run)
        run.note(f"{sum(v['status'] == 'verified' for v in gs.values())}/{len(config('guides')['guides'])} guides confirmed on their source pages")
    except Exception as e:  # guides are a fallback; they must never break news discovery
        run.error(f"guide check: {type(e).__name__}: {e}")
    run.r["processed"] = len(leads) + len(events)
    run.note(f"{len(fresh)} new leads, {len(load('events.json', []))} upcoming events, "
             f"{sum(v['status'] == 'verified' for v in state.values())}/{len(places)} places confirmed on official pages")
