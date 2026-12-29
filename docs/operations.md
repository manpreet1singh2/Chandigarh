# How it works

`discover.py` finds leads and events > `writer.py` picks an idea and writes it > `voice.py` and `render.py` make the reel > `quality.py` checks the file > `ops.py` queues, publishes and reports, using `meta.py` for the official Graph API. State lives in `data/`, video files in the `reels` release.

## Rules the code enforces
- News feeds are leads only. They never become a post by themselves.
- An event counts as corroborated when two separate sites list the same date. One listing is flagged for you. Conflicting times or prices are left out.
- Places in `config/places.yml` are used only while their facts are still printed on the official page.
- Any number in a script that is not in its fact list blocks the script.
- Facts older than 10 days are re-checked before posting, or the reel is held.
- Safety, politics, health, legal, sponsored and all Tricity-updates reels always need approval, in both modes.
- Publishing checks the account for the post's reference code first, so a retry cannot post twice.

## Change things
| To | Edit |
|---|---|
| Approve every reel yourself | `mode: approval` in `config/settings.yml` |
| Change times or posts per day | `slots`, `max_posts_per_day` (and the times in `publishing.yml`) |
| Add a place | `config/places.yml`, with an official page and the exact words to look for |
| Use VoxCPM2 voice every day | repository variable `VOICE_ENGINE` = `voxcpm` (much slower) |
| Fresher wording | secret `OPENROUTER_API_KEY` |

## Limits
- Without a language model the built-in writer has about 40 combinations, and they start to feel alike sooner. Add places or the key.
- Facebook stories, link stickers and location tags are manual.
- Comment text is not stored, because this repository is public. `data/comments.json` has the type, a draft reply and the ID.

## Problems
| You see | Do |
|---|---|
| "secrets are not set" | Finish [setup](setup.md) |
| "token is invalid or expired" | Create a new System User token and update the secret |
| "refusing to post" | The ID belongs to another account. Fix the secret |
| "official page has changed" | Open the page, correct `config/places.yml` |
| Reel is "held back" | Read the reason on its issue, fix it, then remove and re-add `approved` |
| Instagram worked, Facebook failed | Nothing. The next run sends only the missing one |
| A feed fails every day | Replace it in `config/sources.yml` |
