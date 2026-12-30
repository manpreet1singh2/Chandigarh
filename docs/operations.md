# How it works

`discover.py` finds leads and events > `stories.py` writes an English story from today's best news and translates each line to Hindi for the voice-over, or `writer.py` uses a built-in idea if no news could be made > `voice.py` and `render.py` make the reel > `quality.py` checks the file > `ops.py` queues, publishes and reports, using `meta.py` for the official Graph API. State lives in `data/`, video files in the `reels` release.

## Every day, with no one touching it
1. 7:17 AM IST: the production workflow reads the feeds, ranks leads (newest first, then how many publishers ran the story, then the topic), writes and checks the best one, renders it, schedules it for now and publishes it in the same run.
2. 12:43 PM IST and 6:00 PM IST: two more attempts (GitHub starts crons hours late). A cheap check (`python3 -m tricity.needed`, no install) says whether today already has a post or a news reel; if so the run ends in seconds. Otherwise it tries again, with up to `max_topics` topics and `max_minutes` of local model time (the job timeout is 180 minutes).
3. `stories.news_only: true` means only news is made or posted, except the guide fallback. Place, budget and event evergreen reels stay off (set it to `false` to bring them back; they wait for the news attempts or `news_cutoff`).
   **Guide fallback** (`stories.guide_fallback: true`): news always goes first. If the day's last news attempt (the `news_attempts`-th run, or any run after `news_cutoff`) finds no usable news, one Chandigarh guide reel from `config/guides.yml` is made instead and posted straight away. It rotates through the themes places, cafe areas, Gedi route, night out and weekend spots, 17 guides in all, and a guide is not repeated for 21 days while another is available. `max_posts_per_day` still applies, so a news reel and a guide never post on the same day. A guide that fails to render is replaced by another (two tries a day). Set `guide_fallback: false` to post nothing on a day without news.
   Guides are held to the same gates as news (numbers need a fact, banned phrases) plus: 5 to 7 lines, a hook first, a question and a save/share prompt last, a caption with exactly one question and 3 to 6 hashtags, no drink/stunt/racing wording, and the Gedi route and night out reels must say follow traffic rules or plan the way home.
   **Facts never go stale quietly.** Every guide lists the source pages it was written from and the exact strings those pages must still print (`evidence`). The daily discovery run (and the guide chooser, and publishing) re-reads each page with robots.txt respected and refreshes `data/guides-status.json` whenever the last check is older than 5 days. A changed page drops only the guides that use it and shows up in the weekly check; when the page or the evidence string is fixed the guide returns by itself. If a page cannot be reached the last good check is kept, and the 10-day `max_fact_age_days` gate holds the guide only if it stays unreachable that long.
4. News not posted within `shelf_life_hours` (30) expires instead of going out stale. Run state is in `data/news-state.json`.
Each line carries a `label` (WHAT HAPPENED, KEY DETAIL, WHY IT MATTERS, WHAT TO DO, YOUR VIEW) set by code, never by the model. The picture of a line is chosen from keywords in its English text, with the model's pick only as a fallback; rock_garden, lake and museum appear only when the line names them. A topic that fails is tried again on a later attempt and dropped after two failures.
Subtitles, headings, chips, cover title and caption are English; the voice-over (`say`) is Hindi in Devanagari. Blocked topics (crime, accident, politics, health, legal, sponsored) are skipped by title, as before.

## Rules the code enforces
- A story is written only from the article it cites. A number or name that is not in the article blocks it, and so does a sentence copied from it.
- A second model pass looks for unsupported claims. Rejected topics are in `data/story-rejects.json`, the reasons in `data/runs.json`.
- In `mode: auto` every story that passes the gates posts by itself. In other modes, a story from a publisher in `trusted_publishers` can post by itself and one from any other single source waits for your approval.
- Each English line is translated to Hindi on its own terms: a translation that has Latin letters, a changed number or a very different length is asked again, then line by line.
- An event counts as corroborated when two separate sites list the same date. One listing is flagged for you. Conflicting times or prices are left out.
- Places in `config/places.yml` are used only while their facts are still printed on the official page.
- Any number in a script that is not in its fact list blocks the script.
- Facts older than 10 days are re-checked before posting, or the reel is held.
- Safety, politics, health, legal and sponsored reels always need approval, in both modes.
- Publishing checks the account for the post's reference code first, so a retry cannot post twice.

## Change things
| To | Edit |
|---|---|
| Approve every reel yourself | `mode: approval` in `config/settings.yml` |
| Change times or posts per day | `slots`, `max_posts_per_day` (and the times in `publishing.yml`) |
| Add a place | `config/places.yml`, with an official page and the exact words to look for |
| Add or change a guide | `config/guides.yml`: Hindi `say`, English `text`, `head`, `chip`, caption, plus `sources` with `evidence` strings copied from the page |
| Use VoxCPM2 voice every day | repository variable `VOICE_ENGINE` = `voxcpm` (much slower) |
| What counts as a good topic | `story_topics` in `config/sources.yml` |
| News attempts a day, expiry, evergreen cut-off | `stories.news_attempts`, `shelf_life_hours`, `news_cutoff` in `config/settings.yml`, and the three crons in `daily-content-production.yml` |
| Which publishers can post without you | `trusted_publishers` in `config/settings.yml` |
| The writing model | `writer:` in `daily-content-production.yml` |

## Limits
- The free writing model runs on the GitHub machine without a GPU, so production is slow. If it fails, a built-in idea is used that day. There are about 40 of those.
- Link stickers and location tags are manual.
- Comment text is not stored, because this repository is public. `data/comments.json` has the type, a draft reply and the ID.

## Problems
| You see | Do |
|---|---|
| "secrets are not set" | Finish [setup](setup.md) |
| "token is invalid or expired" | Create a new System User token and update the secret |
| "refusing to post" | The ID belongs to another account. Fix the secret |
| "official page has changed" | Open the page, correct `config/places.yml` or `config/guides.yml` |
| Reel is "held back" | Read the reason on its issue, fix it, then remove and re-add `approved` |
| Instagram worked, Facebook failed | Nothing. The next run sends only the missing one |
| A feed fails every day | Replace it in `config/sources.yml`. Check its `robots.txt` first: Tribune and Indian Express are not used |
