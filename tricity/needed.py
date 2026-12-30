"""Cheap yes/no for the production workflow: does today still need a news attempt?

Standard library only, so the workflow can ask before it installs anything. Prints `needed=true` or `needed=false`.
Mirrors ops.covered_today and the attempt limit in config/settings.yml.
"""
import json
import re
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
IST = timezone(timedelta(hours=5, minutes=30))


def needed(root=ROOT, at=None):
    today = (at or datetime.now(IST)).date().isoformat()
    for f in sorted((root / "data" / "queue").glob("*.json")):
        i = json.loads(f.read_text(encoding="utf-8"))
        news = (i.get("script") or {}).get("kind") == "story" and str(i.get("created", ""))[:10] == today and i.get("status") in (
            "awaiting_approval", "approved", "publishing", "published", "partial")
        if str(i.get("published_at") or "")[:10] == today or news:
            return False
    try:
        state = json.loads((root / "data" / "news-state.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        state = {}
    m = re.search(r"news_attempts:\s*(\d+)", (root / "config" / "settings.yml").read_text(encoding="utf-8"))
    limit = int(m.group(1)) if m else 2
    return not (state.get("date") == today and state.get("attempts", 0) >= limit)


if __name__ == "__main__":
    print(f"needed={'true' if needed() else 'false'}")
    sys.exit(0)
