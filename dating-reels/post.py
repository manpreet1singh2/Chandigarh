"""Post one rendered episode to the page's Instagram and Facebook. Run by .github/workflows/dating-reel.yml."""
import json
import sys
from pathlib import Path

from tricity.meta import Meta

day = int(sys.argv[1])
ep = next(e for e in json.loads((Path(__file__).parent / "episodes.json").read_text(encoding="utf-8"))["episodes"] if e["day"] == day)
ref = f"SIMRAN-D{day}"  # the account is searched for this first, so running twice does not post twice
caption = f"{ep['caption']}\n\n{' '.join(ep['hashtags'])}\n\n{ref}"
meta = Meta()
if meta.missing():
    sys.exit(f"secrets missing: {meta.missing()}")
print("posting as", meta.check_accounts())
failed = False
for name, send in (("instagram", meta.ig_reel), ("facebook", meta.fb_reel)):
    try:
        r = send(f"day{day}.mp4", caption, ref, {}, lambda: None)
        print(name, "confirmed", r.get("permalink"))
    except Exception as e:
        failed = True
        print(name, "FAILED", e)
sys.exit(1 if failed else 0)
