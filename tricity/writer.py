"""Choose what to make next and write the script.

Order of preference: hand-written launch scripts, corroborated events, then guides built from places
that the official pages confirm. With OPENROUTER_API_KEY set, a language model writes fresh wording
around the same facts; its script is rejected if it contains any number that is not in the facts.
"""
import json
import os
import re
from datetime import timedelta
from itertools import combinations

from .core import HttpError, config, http, iso, load, now, parse_dt, slug
from .draw import PROPS

ACTIONS = {"talk", "walk", "point", "wave", "jump", "shrug", "think", "hold"}
MONTHS = "JAN FEB MAR APR MAY JUN JUL AUG SEP OCT NOV DEC".split()
HI_MONTH = "जनवरी फ़रवरी मार्च अप्रैल मई जून जुलाई अगस्त सितंबर अक्टूबर नवंबर दिसंबर".split()
DAY = "Monday Tuesday Wednesday Thursday Friday Saturday Sunday".split()
HI_DAY = "सोमवार मंगलवार बुधवार गुरुवार शुक्रवार शनिवार रविवार".split()


def L(say, text, head, art, action="talk", **kw):
    return {"say": say, "text": text, "head": head, "art": art, "action": action, **kw}


def _finish(s, facts, sources, expires=None, needs_review=()):
    label = config("pillars")["pillars"][s["pillar"]]["label"]
    s.update(pillar_label=label, facts=facts, sources=sources, verified_at=min(x["checked_at"] for x in sources),
             expires_at=expires, needs_review=list(needs_review))
    s.setdefault("id", slug(s["title"]))
    return s


def _place_sources(ps, status):
    out = {}
    for p in ps:
        out[p["source"]["url"]] = {"label": p["source"]["label"], "url": p["source"]["url"], "checked_at": status[p["id"]]["checked_at"]}
    return list(out.values())


def _tags(*extra):
    return ["#Chandigarh", "#Tricity", *extra, "#Update24Chandigarh"]


# ---------------------------------------------------------------- built-in writers
def spotlight(p, status):
    free = p["price"] == 0
    price_txt = "Free entry" if free else f"Adult ticket ₹{p['price']}"
    s = {"id": f"spot-{p['id']}", "pillar": "where_to_go", "format": "spotlight", "title": f"{p['name']} guide",
         "cover_title": f"Before you visit {p['name']}", "mood": "warm",
         "lines": [
             L(f"{p['say']} गए हो कभी?", f"Have you ever been to {p['name']}?", p["name"], p["art"], "walk", mood="wow"),
             L(p["why_say"], p["why"], p["why_head"], p["art"], "point", chip=p["area"]),
             L("एंट्री बिल्कुल फ़्री है।" if free else f"बड़ों का टिकट सिर्फ़ {p['price']} रुपये का है।",
               "Entry is completely free." if free else f"An adult ticket is only ₹{p['price']}.",
               "Entry fee?", "wallet", "hold", chip="Free entry" if free else f"₹{p['price']} per person")]}
    if p.get("hours"):
        s["lines"].append(L(p["hours_say"], p["hours_text"], "Note the timing", "clock", "point", chip=p["hours"]))
    s["lines"].append(L("तो किसके साथ जा रहे हो? उसे ये रील भेज दो।", "So who are you going with? Send them this reel.", "Plan sorted?", "city_map", "wave"))
    s["caption"] = (f"{p['name']}, {p['area']}\n\n{p['why']}\n{price_txt}{' per person' if not free else ''}."
                    + (f"\nTiming: {p['hours']}" if p.get("hours") else "") + "\n\nPlease confirm the timing once before you go.")
    s["hashtags"] = _tags("#ChandigarhDiaries", p["tag"])
    facts = [f"{p['name']} is in {p['area']}", f"entry ₹{p['price']}", p.get("hours") or "", p["why"], p["name"]]
    return _finish(s, facts, _place_sources([p], status))


def budget_day(ps, status):
    total = sum(p["price"] for p in ps)
    cap = next(c for c in (50, 100, 200, 500, 1000) if total <= c)
    lines = [L(f"{cap} रुपये में चंडीगढ़ का पूरा प्लान? हाँ, पॉसिबल है।", f"A full Chandigarh plan in ₹{cap}? Yes, it is possible.", f"A plan in ₹{cap}?", "wallet", "shrug", mood="wow")]
    order = ("पहले", "फिर", "उसके बाद", "और आख़िर में")
    rom = ("First", "Then", "After that", "And finally")
    for i, p in enumerate(ps):
        k = 3 if i == len(ps) - 1 and i else i
        cost = ("एंट्री फ़्री", "entry free") if p["price"] == 0 else (f"टिकट {p['price']} रुपये", f"ticket ₹{p['price']}")
        lines.append(L(f"{order[k]} {p['say']}, {cost[0]}।", f"{rom[k]} {p['name']}, {cost[1]}.", p["name"], p["art"], ("walk", "point", "hold", "think")[i % 4],
                       chip="Free entry" if p["price"] == 0 else f"₹{p['price']} per person"))
    lines.append(L(f"एंट्री का टोटल, {total} रुपये पर पर्सन। खाना और आना-जाना अलग।", f"Entry total, ₹{total} per person. Food and travel are extra.", f"Total ₹{total}", "checklist", "jump", chip="Entry tickets only"))
    s = {"id": "budget-" + "-".join(p["id"] for p in ps), "pillar": "budget", "format": "budget_day", "title": f"Chandigarh plan under ₹{cap}: " + ", ".join(p["name"] for p in ps),
         "cover_title": f"Chandigarh in ₹{cap}", "lines": lines, "hashtags": _tags("#BudgetTravel", "#ChandigarhDiaries"),
         "caption": f"Entry total: ₹{total} per person (adult)\n\n" + "\n".join(f"{i}. {p['name']}, {p['area']}: {'free' if p['price'] == 0 else '₹' + str(p['price'])}" for i, p in enumerate(ps, 1))
         + "\n\nFood, travel and camera tickets are not included. Which place should we add?"}
    return _finish(s, [f"₹{p['price']} {p['name']} {p['area']}" for p in ps] + [f"total ₹{total}", f"under ₹{cap}"], _place_sources(ps, status))


def event(e):
    d, title = parse_dt(e["date"]), re.sub(r"\s*[|@].*$", "", e["title"])
    title = title if len(title) <= 44 else title[:44].rsplit(" ", 1)[0]
    when = f"{d.day} {MONTHS[d.month - 1].title()}, {DAY[d.weekday()]}"
    lines = [L("ये डेट कैलेंडर में मार्क कर लो।", "Mark this date in your calendar.", title, "concert", "jump", mood="wow"),
             L(f"{d.day} {HI_MONTH[d.month - 1]}, {HI_DAY[d.weekday()]}।", f"{when}.", "When is it?", "calendar", "point", big=str(d.day), small=MONTHS[d.month - 1], chip=when)]
    if e.get("time"):
        h, m = map(int, e["time"].split(":"))
        clock, part = f"{h % 12 or 12}:{m:02d} {'PM' if h >= 12 else 'AM'}", "सुबह" if h < 12 else "दोपहर" if h < 16 else "शाम" if h < 20 else "रात"
        lines.append(L(f"टाइम है {part} {h % 12 or 12} बज{'े' if not m else f'कर {m} मिनट'}।", f"It starts at {clock}.", "What time?", "clock", "think", chip=clock))
    lines.append(L(f"वेन्यू है {e['venue']}।", f"The venue is {e['venue']}.", "Where?", "city_map", "walk", chip=e["area"]))
    if e.get("price_from"):
        lines.append(L(f"टिकट {int(e['price_from'])} रुपये से शुरू।", f"Tickets start at ₹{int(e['price_from']):,}.", "Ticket price?", "wallet", "hold", chip=f"₹{int(e['price_from']):,} onwards"))
    lines.append(L("टिकट लेने से पहले ऑफ़िशियल पेज पर डिटेल्स चेक कर लेना।", "Check the details on the official page before buying tickets.", "Going?", "checklist", "wave"))
    s = {"id": f"event-{e['id']}", "pillar": "happening", "format": "event", "title": f"{title} on {e['date']}", "cover_title": title, "lines": lines,
         "hashtags": _tags("#ChandigarhEvents", "#" + re.sub(r"\W", "", e["area"])),
         "caption": f"{e['title']}\n{when}" + (f", {lines[2]['chip']}" if e.get("time") else "") + f"\n{e['venue']}, {e['area']}" + (f"\nTickets from ₹{int(e['price_from']):,}" if e.get("price_from") else "")
         + "\n\nDate, time and price can change. Check the official page before booking."}
    review = [] if e["verification_status"] == "corroborated" else ["only one source lists this event"]
    return _finish(s, [json.dumps(e, ensure_ascii=False), when, lines[2].get("chip", "")], e["sources"], e["date"] + "T00:00:00+05:30", review)


# ---------------------------------------------------------------- guides (fallback when a day has no news)
GUIDE_BAD = re.compile(r"\b(drunk|drink|drinking|alcohol|liquor|booze|pub|race|racing|stunt|stunts|overspeed|overspeeding|rash|wheelie)\b", re.I)
GUIDE_DAYS = 21


def guide_script(g, status):
    """One guide from config/guides.yml, dated by the latest successful read of its source pages."""
    st = status[g["id"]]
    s = {"id": g["id"], "pillar": config("guides")["pillars"][g["theme"]], "kind": "guide", "format": "guide", "theme": g["theme"], "title": g["title"],
         "cover_title": g["cover_title"], "mood": "warm", "lines": json.loads(json.dumps(g["lines"])), "caption": g["caption"].strip(), "hashtags": list(g["hashtags"])}
    srcs = [{"label": x["label"], "url": x["url"], "checked_at": st["checked_at"]} for x in g["sources"]]
    return _finish(s, list(g["facts"]), list({x["url"]: x for x in srcs}.values()))


def guide_problems(s):
    """Extra rules for guide reels: shape, hook, one question, save/share prompt, 3 to 6 hashtags, safe driving."""
    bad, ls = [], s["lines"]
    if not 5 <= len(ls) <= 7:
        bad.append(f"guide has {len(ls)} lines; expected 5 to 7")
    if not ls or not 4 <= len(ls[0]["text"].split()) <= 16:
        bad.append("guide needs a hook as its first line")
    last = ls[-1]["text"] if ls else ""
    if "?" not in last or not re.search(r"\b(save|share|send|comment|tell)\b", last, re.I):
        bad.append("last line needs a question and a save/share prompt")
    cap = s.get("caption", "")
    first = cap.split("\n", 1)[0].strip()
    if not first or len(first) > 110:
        bad.append("caption needs a short strong first line")
    if cap.count("?") != 1:
        bad.append("caption needs exactly one question")
    if not 3 <= len(s.get("hashtags", [])) <= 6:
        bad.append("caption needs 3 to 6 hashtags")
    body = " ".join([cap, s["cover_title"], *(x["text"] for x in ls)]).lower()
    bad += [f"unsafe wording: {m}" for m in sorted({m.lower() for m in GUIDE_BAD.findall(body)})]
    if s.get("theme") == "gedi" and "traffic rules" not in body:
        bad.append("gedi route reel must say follow traffic rules")
    if s.get("theme") == "night" and "way home" not in body:
        bad.append("night reel must say to plan the way home")
    return bad


def guide_pool(status):
    """Every guide whose source pages were read successfully."""
    return [guide_script(g, status) for g in config("guides")["guides"] if status.get(g["id"], {}).get("status") == "verified"]


def choose_guide(run, skip=()):
    """The next guide: the theme used longest ago first, then the guide not seen for longest. One used in the last GUIDE_DAYS comes back only if nothing else is left."""
    from . import discover
    try:
        status = discover.refresh_guides(run)  # re-reads only pages whose last check is older than 5 days, so facts cannot go stale quietly
    except Exception as e:
        run.note(f"guide sources could not be re-checked ({type(e).__name__}); using the last check")
        status = load("guides-status.json", {})
    cfg, hist = config("guides"), load("history.json", [])
    base = lambda i: re.sub(r"-r\d{8}$", "", i)
    last_used = {}
    for h in hist:
        last_used[base(h["id"])] = max(h.get("created", ""), last_used.get(base(h["id"]), ""))
    theme_of = {g["id"]: g["theme"] for g in cfg["guides"]}
    theme_last = {t: max([v for k, v in last_used.items() if theme_of.get(k) == t] or [""]) for t in cfg["themes"]}
    ok = []
    for s in guide_pool(status):
        problems = check(s)
        if problems:
            run.note(f"guide {s['id']} not usable: {'; '.join(problems)}")
        elif s["id"] not in skip:
            ok.append(s)
    if not ok:
        return []
    cut = iso(now() - timedelta(days=GUIDE_DAYS))
    pool = [s for s in ok if last_used.get(s["id"], "") < cut] or ok
    order = {t: i for i, t in enumerate(cfg["themes"])}
    best = min(pool, key=lambda s: (theme_last[s["theme"]], last_used.get(s["id"], ""), order[s["theme"]], s["id"]))
    if best["id"] in last_used:  # coming round again: a new id so publishing does not take it for the old post
        best = {**best, "id": f"{best['id']}-r{now():%Y%m%d}"}
    return [best]


# ---------------------------------------------------------------- language model (optional)
PROMPT = """You write short vertical-video scripts for Update24 Chandigarh, a local guide to Chandigarh, Mohali and Panchkula.
Voice: a knowledgeable local friend. Plain, natural English. No hype, no filler, no emojis, no greeting, never claim you visited.
Rewrite the script below with a fresher hook and livelier lines. Keep every fact exactly the same. Add no fact, number, rating or opinion about quality that is not in FACTS.
Return JSON only: {"cover_title": str (max 32 chars), "caption": str, "lines": [{"say": natural spoken Hindi narration in Devanagari, "text": the same meaning as an English on-screen subtitle, "head": max 26 chars, "art": one of ART, "action": one of ACTIONS, "chip": max 22 chars or null}]}
5 to 7 lines, each at most 16 words. "say" and "text" must say the same thing, "say" in Hindi and "text" in English. Write numbers as digits in both. "cover_title", "caption", "head" and "chip" are English.
"""


def budget_left():
    month = iso()[:7]
    spent = sum(r["cost_usd"] for r in load("runs.json", []) if r["started"][:7] == month)
    return config("settings")["monthly_budget_usd"] - spent


def llm_polish(s, run):
    key, cfg = os.environ.get("OPENROUTER_API_KEY"), config("settings")["llm"]
    if not key:
        return s
    model = os.environ.get("OPENROUTER_MODEL") or cfg["model"]
    if not model.endswith((":free", "/free")) and budget_left() <= 0:
        run.note(f"budget limit reached, so {model} was not called; using the built-in writer")
        return s
    try:
        r = http("POST", "https://openrouter.ai/api/v1/chat/completions", retries=2, timeout=120, headers={"Authorization": f"Bearer {key}"},
                 json={"model": model, "temperature": .8, "usage": {"include": True}, "messages": [
                     {"role": "system", "content": PROMPT + f"ART: {sorted(PROPS)}\nACTIONS: {sorted(ACTIONS)}"},
                     {"role": "user", "content": json.dumps({"FACTS": s["facts"], "SCRIPT": {k: s[k] for k in ("cover_title", "caption", "lines")}}, ensure_ascii=False)}]})
        run.r["cost_usd"] += float((r.get("usage") or {}).get("cost") or 0)
        got = json.loads(re.search(r"\{.*\}", r["choices"][0]["message"]["content"], re.S).group())
        new = {**s, "cover_title": got["cover_title"], "caption": got["caption"], "writer": model,
               "lines": [{k: v for k, v in x.items() if v is not None} for x in got["lines"]]}
        for x in new["lines"]:  # calendar art needs its date, which the model does not control
            x.update({k: next((o[k] for o in s["lines"] if o.get(k)), "") for k in ("big", "small")} if x.get("art") == "calendar" else {})
        problems = check(new)
        if problems:
            raise ValueError("; ".join(problems))
        return new
    except (HttpError, KeyError, IndexError, TypeError, ValueError, AttributeError) as e:
        run.note(f"language model draft rejected, using the built-in writer ({e})")
        return s


# ---------------------------------------------------------------- script gate
def numbers(text):
    return {n.replace(",", "").rstrip(".") for n in re.findall(r"\d[\d,]*", str(text))}


def check(s, today=None):
    """Return every reason this script may not go out."""
    bad, cfg = [], config("settings")
    ls = s.get("lines") or []
    if not 4 <= len(ls) <= 9:
        bad.append(f"{len(ls)} lines; expected 4 to 9")
    known = set().union(*(numbers(f) for f in s["facts"])) if s.get("facts") else set()
    shown = [s.get("cover_title", ""), s.get("caption", "")]
    for i, x in enumerate(ls, 1):
        for k in ("say", "text", "head", "art", "action"):
            if not x.get(k):
                bad.append(f"line {i}: missing {k}")
        if x.get("art") not in PROPS or x.get("action") not in ACTIONS:
            bad.append(f"line {i}: unknown art or action")
        if not re.search(r"[\u0900-\u097F]", x.get("say") or ""):
            bad.append(f"line {i}: narration must be in Devanagari")
        a, b = len((x.get("say") or "").split()), len((x.get("text") or "").split())
        if a and b and not .5 <= a / b <= 2:
            bad.append(f"line {i}: subtitle does not match narration")
        extra = numbers(x.get("say", "")) - numbers(x.get("text", ""))
        if extra - known:
            bad.append(f"line {i}: spoken number {sorted(extra - known)} is not a verified fact")
        shown += [x.get("text", ""), x.get("head", ""), x.get("chip") or ""]
    body = re.sub(r"(?m)^\d+\. ", "", "\n".join(shown))
    unknown = numbers(body) - known
    if unknown:
        bad.append(f"numbers without a source: {sorted(unknown)}")
    low = body.lower()
    bad += [f"banned phrase: {w}" for w in cfg["banned_phrases"] if w in low]
    if re.search(r"\b[6-9]\d{9}\b|[\w.]+@[\w.]+\.\w+", body):
        bad.append("contains a phone number or email address")
    if not s.get("sources"):
        bad.append("no source")
    if s.get("kind") == "guide":
        bad += guide_problems(s)
    ref = parse_dt(today) if today else now()
    if s.get("expires_at") and parse_dt(s["expires_at"]) < ref:
        bad.append("event date has passed")
    if s.get("verified_at") and parse_dt(s["verified_at"]) < ref - timedelta(days=cfg["max_fact_age_days"]):
        bad.append("facts need re-checking")
    return bad


def sensitive(s):
    text = " ".join([s["title"], s["caption"], *(x["text"] for x in s["lines"])]).lower()
    hits = [k for k, ws in config("settings")["always_review"].items() if any(re.search(rf"\b{re.escape(w)}s?\b", text) for w in ws)]
    return hits + (["city updates are reviewed in approval mode"] if s["pillar"] == "updates" and config("settings")["mode"] != "trusted" else []) + list(s.get("needs_review", []))


# ---------------------------------------------------------------- choosing
def launch_scripts():
    out = []
    for raw in config("launch")["scripts"]:
        raw = json.loads(json.dumps(raw, default=str))
        srcs = [{**x, "checked_at": x.get("checked_at") or raw["checked_at"]} for x in raw["sources"]]
        out.append(_finish(raw, raw["facts"], srcs, raw.get("expires_at"), raw.get("needs_review", [])))
    return out


def candidates():
    status = load("places-status.json", {})
    ps = [p for p in config("places")["places"] if status.get(p["id"], {}).get("status") == "verified"]
    soon = (now() + timedelta(days=45)).date().isoformat()
    evs = [e for e in load("events.json", []) if e["verification_status"] in ("corroborated", "single_source") and e["venue"]
           and "announced" not in e["venue"].lower() and now().date().isoformat() < e["date"] <= soon]
    out = [(9, s) for s in launch_scripts()]
    out += [(8 if e["verification_status"] == "corroborated" else 4, event(e)) for e in evs]
    out += [(6, spotlight(p, status)) for p in ps]
    out += [(5, budget_day(list(c), status)) for c in combinations(ps, 3) if len({p["cluster"] for p in c}) <= 2 and sum(p["price"] for p in c)]
    return out


REUSE_DAYS = 21


def choose(run, count=1):
    """Highest value first; never the same idea twice, and spread the pillars."""
    hist = load("history.json", [])
    base = lambda i: re.sub(r"-r\d{8}$", "", i)
    cut = iso(now() - timedelta(days=REUSE_DAYS))
    seen = {base(h["id"]) for h in hist}
    used = {base(h["id"]) for h in hist if h.get("created", cut) >= cut}  # older ideas may come round again
    recent = [h["pillar"] for h in hist[-6:]]
    places_used = [h.get("title", "") for h in hist[-8:]]
    picked, pool = [], [(v, s) for v, s in candidates() if s["id"] not in used]
    while pool and len(picked) < count:
        def score(it):
            v, s = it
            stale = sum(1 for t in places_used if len(set(slug(t).split("-")) & set(slug(s["title"]).split("-"))) >= 3)
            return v - 20 * (s["id"] in seen) - 1.5 * recent[-3:].count(s["pillar"]) - .5 * recent.count(s["pillar"]) - stale
        best = max(pool, key=score)
        pool.remove(best)
        s = best[1]
        problems = check(s)
        if problems:
            run.note(f"rejected {s['id']}: {'; '.join(problems)}")
            continue
        if s.get("format"):
            s = llm_polish(s, run)
        if base(s["id"]) in seen:  # a new id, so publishing does not take it for the old post
            s = {**s, "id": f"{base(s['id'])}-r{now():%Y%m%d}"}
        picked.append(s)
        recent.append(s["pillar"])
        places_used.append(s["title"])
    return picked
