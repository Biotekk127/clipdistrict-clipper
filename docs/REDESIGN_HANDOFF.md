# ClipDistrict 2.0: redesign handoff

Source of truth for the redesign. Keep it short and current.

## Architecture
- **Backend:** FastAPI (`app/main.py`), one background worker (`app/worker.py`), JSON project files in `data/` (no database).
  FFmpeg rendering (`render.py`, `overlays.py`), yt-dlp (`download.py`), faster-whisper (`transcribe.py`).
- **Frontend:** plain HTML, CSS and native ES modules in `app/static/`. No framework, no build step, no npm packages.
- **Routes:** `#/` new clips, `#/videos`, `#/p/<id>[/<clip>]` review, `#/b/<id>` several links, `#/top`, `#/performance`, `#/settings`, `/login`.
- **Docker:** `docker-compose.yml` (local, port 8080), `docker-compose.production.yml` (Caddy + HTTPS). Neither was changed.
- **YouTube results:** `app/youtube.py` (sign-in, fetching, matching videos to clips), `app/insights.py` (scoring, patterns),
  `app/learn.py` (turns ratings and results into picker weights). Files in `data/youtube/`, listed at the top of `youtube.py`.

## Frontend files
| File | What it does |
|---|---|
| `index.html` | Page structure and icon sprite (Lucide, ISC) |
| `css/system.css` | Tokens, controls, surfaces, floating layers, motion and contrast preferences |
| `css/app.css` | Shell and page layouts, breakpoints 1200 / 1020 / 860 / 720 |
| `js/core.js` | API client, formatting, shared video list, `patchCards` (updates cards without losing focus) |
| `js/ui.js` | Toasts, confirm, menus, segmented controls, caption style picker, clip tiles, command palette, Top list tray |
| `js/studio.js` | Submission workspace, output preview, uploads |
| `js/videos.js` | Library, video cards, several-links page |
| `js/project.js` | Review workspace: source timeline, player, inspector, posting kit, transcript |
| `js/toplist.js`, `js/settings.js`, `js/main.js` | Top lists; settings; routing and polling |
| `js/performance.js` | Performance page: setup, charts, patterns, video list and details |
| `img/captions/*.webp` | Caption styles drawn by the real renderer: `python -m tools.build_caption_previews` |

## Backend changes (all additive)
1. `ClipStyle` accepts `cold_open` and `cut_pauses: "gentle"`. The editor already sent both: the first was silently dropped,
   the second made every edit of a long or series clip fail with a 422.
2. `OPEN_PATHS`: the sign-in screen's font is now `geist.woff2`.
3. Interface files are sent with `Cache-Control: no-cache`, so an update can't mix old and new modules.

4. Performance page: `/api/youtube*` and `/api/performance*`, a background update every 6 hours, `c.youtube` on clips.
   - `/api/youtube/callback` is open without the owner password: the `SameSite=Strict` session cookie isn't sent when Google
     sends you back. It needs a one-time state that matches a cookie in the same browser, plus PKCE.
   - Checked against Google's docs on 2026-12-22. YouTube allows an app's own scores for analytics if they're labelled as such
     (done, bottom of the page) and the owner of the Google project accepts its amendment:
     https://developers.google.com/youtube/terms/derived-metrics-policy
   - Client secret and token are stored unencrypted with mode 0600. Anyone who can read `data/` can read them.
   - Learning: result = 60% engaged views against peers, 40% share watched against peers. It starts at 5 clips and is damped by
     n/(n+15). With no ratings and no results the picker behaves exactly as before.

## Design decisions
- Obsidian ground with two fixed soft lights. Violet = selected, playing or the primary action; blue = progress only.
- Real `backdrop-filter` only on floating layers (top bar, menus, dialogs, selection bar, phone nav). Panels are translucent without blur.
- Suggested muted text `#626D7D` fails contrast on the background (about 3.7:1), so `--text-3` is `#8490a2`. White on
  `#8B7CFF` also fails, so buttons use `--press #6a57e8`.
- Geist for words, Geist Mono for times (both OFL, self-hosted). The timeline is the repeating motif.
- The output preview uses the renderer's own geometry. If `render.py` layout numbers change, update `.frame` in `app.css`.

## Dependencies
No runtime dependency added or changed. Fonts: Marcellus and Jost replaced by Geist and Geist Mono.

## Known limits (backend doesn't offer it, so the interface doesn't pretend to)
- The source video isn't streamed, so a new trim can only be watched after the clip is remade.
- No waveform. YouTube numbers only appear on the Performance page and on matched clips; TikTok and Instagram aren't connected.
- Analytics run 2-3 days behind, so videos younger than 3 days aren't scored.
- A plain fade between pages, not a view transition: those ignore clicks and drags until they finish.
- The timeline playhead is hidden for clips with cut pauses or a preview at the start (their time doesn't match the source).
- Previewing a YouTube link loads its public thumbnail from `i.ytimg.com`.

## Run and test
```bash
sh start.sh
```
```bash
.venv/bin/python -m pytest tests -q
```
The YouTube part alone takes seconds and uses a stand-in for Google (`tests/fake_google.py`):
```bash
.venv/bin/python -m pytest tests/test_youtube.py -q
```

## Twitch and long videos (2026-12-22)
- Cause 1: speech recognition got the whole sound at once, about 3.4 GB of memory per hour, so Docker killed the app.
  `transcribe.py` now works in 5-minute pieces cut at quiet moments.
- Cause 2: FFmpeg can't jump to a time in Twitch's newer fMP4 videos and saved empty files. `download._twitch_part`
  gets the playlist pieces itself.
- `listen` setting: `auto` (over 40 min without captions: only the promising stretches, `analyze.listen_spans`), `all`, `off`.
- Fast download turns on by itself for Twitch links.

## What was going on in a Twitch VOD (2026-12-23)
- `app/sections.py`, Twitch links only (`is_twitch`). Frames come from the 360p playlist with range requests; SigLIP's image
  half runs in onnxruntime (already installed for speech). `sections.npz` holds the text descriptions as numbers, so the
  text half isn't needed. To change a description, embed it with the same model's text half and rebuild that file.
- Saved in `project.info.sections` (times in the original VOD); each clip gets `activity: {kind, label?}`.
- `analyze._choose` and `listen_spans` share clips and listening over the kinds. Series clips are only labelled.
- If frames or the model fail, Twitch's own categories are used and a note says so. Clips are always made.
- The constants at the top were set by comparing with streams sorted by eye.

## State on 2026-12-23
- 93 tests. A real 4.2-hour Twitch VOD (chatting, videos, a game) gave 6 clips over all of them in 11 minutes, on a machine
  busy with tests. Sections matched a check by eye on 367 of 413 frames from 7 streams (82% to 100% each).
- An earlier 91-minute Twitch VOD made 4 captioned clips in 4.5 minutes, 0.7 GB of memory at peak.
- **Not tested here:** downloading a whole Twitch VOD with Fast download off, and real YouTube downloads.
- Ideas for later: posting to YouTube from the app (needs upload permission and Google's review), results from TikTok.
