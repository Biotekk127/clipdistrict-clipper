# ClipDistrict Clipper

**Turn a long YouTube video or Twitch VOD into ready-to-post vertical clips: ranked, captioned, and edited the way
trending Shorts are, entirely on your own computer.**

Paste a link (or upload a file) and the app downloads the video, works out what's being said, finds the moments worth
watching, and renders 9:16 clips with word-by-word captions, headlines, punch-in zooms and ready-to-copy titles,
descriptions and hashtags for YouTube Shorts, TikTok and Instagram Reels. It also builds "Top 5 / Top 10" ranking
compilations. No cloud AI, no accounts, no cost. Connect your YouTube channel if you like, and it learns from how your
posted clips really did.

![Home screen with the headline preview](docs/home.png)

| Ranked clips with post text | Per-clip caption editor | Top list compilation |
|---|---|---|
| ![Clips](docs/clips.png) | ![Editor](docs/editor.png) | ![Top list](docs/top-list.png) |

![Performance page](docs/performance.png)
<sub>The Performance page with made-up sample numbers.</sub>

![Caption, headline and ranking styles rendered by the app](docs/styles.png)
<sub>Frames rendered by the app from its own synthetic test video: bold highlighted captions with a pop headline,
the meme-bar headline, and two Top-list compilations with the animated rank pop-up.</sub>

## Highlights

- **Finds moments people actually finish watching.** Scores every second of the video on reaction signals (a loud
  jump *while someone is talking*, reaction words, back-and-forth speech, on-screen action, YouTube's "most
  replayed" data). Then it builds candidate clips out of **whole conversations**, so nothing starts or ends
  mid-sentence. A hook in the first seconds, a payoff after a short setup, and little dead air all score higher.
- **Streamer-reaction mode** puts the person reacting ahead of loud game or video audio. It also skips the intro.
- **Captions without paid APIs.** It uses YouTube's own captions (word-timed automatic captions included). If those
  are missing, it uses a transcript you paste, lined up by its timestamps. Free on-device Whisper
  (faster-whisper) is the last fallback.
- **Trending Shorts styles:** 7 caption styles (karaoke highlight, TikTok pop, big condensed "streamer" text,
  yellow cartoon text…), colour emoji, a headline over the video (big colourful title or meme bar) with live preview,
  punch-in zooms on reactions, and optional jump cuts that remove long pauses.
- **Up to 5 links at once, with Fast mode:** paste several links (or a list of them) and get each one's 3 best
  clips on one page. Fast mode downloads only the sound to find the moments, then just the few seconds of video
  each clip needs, matched to the sound frame-accurately so captions stay in sync. It makes several clips at once.
- **YouTube Shorts or TikTok mode,** and three clip types:
  - **Best moments:** short ranked clips (the default).
  - **🏃 Marathon:** longer 1–3 minute clips (up to 4 on TikTok) for watch time. They're scored on how well the
    whole stretch holds attention (several big moments spread through it, no dead patches). They start right in
    the action, open with a 3-second "⏪ Rewind" preview of the best bit, and trim long pauses gently.
  - **🎬 Part series:** one continuous stretch of the stream cut into Part 1, Part 2 … Final Part. Each cut lands
    in a pause just before a big moment (a cliffhanger). Every part gets a "Part 2 🎬" label, and a "Part 3 on my
    page 👉" card at the end.
  YouTube mode never makes anything longer than 3 minutes, the Shorts limit.
- **📦 Upload kit:** one title, description and caption per video (written from the video; you can edit it), reused on
  every clip, with Part numbers for a series. Downloads as a zip: the clips numbered in posting order, a
  `POST-THIS.html` page with Copy buttons and a posting schedule, and `captions.txt`. Nothing is uploaded for you.
- **🧹 Automatic clean-up:** downloaded full videos are removed a day after their clips are made (Adjust and Redo
  re-download just the piece they need). Whole videos go after 2 weeks, and a storage limit (20 GB by default) and
  a free-disk check run before every download. Videos being worked on are never touched. Every setting is under
  **Settings → Storage**.
- **Top 5 / Top 10 maker:** combine clips or uploaded MP4s into one ranked video, with an animated numbered list,
  a "#3" pop-up per moment, and a countdown order.
- **Learns your taste:** 👍/👎 on clips adjusts the scoring weights for future videos (transparent and local; stored
  as plain JSON).
- **Performance page (optional):** connect your YouTube channel, read-only, to see how each video did against your own
  usual, where viewers left, and what your best videos have in common. The clip picker learns from the results.
- **Post text:** YouTube title and description (with a credit and a timestamped link to the source),
  TikTok and Instagram captions, built only from words actually said in the clip.

## How it works

```mermaid
flowchart LR
    A[Link or upload] --> B[yt-dlp download<br/>optional time range]
    B --> C{Captions}
    C -->|1| C1[Pasted transcript]
    C -->|2| C2[YouTube captions]
    C -->|3| C3[faster-whisper on CPU]
    B --> D[Signals per second<br/>loudness, spikes, scene cuts,<br/>most-replayed heatmap]
    C --> E[Speech signals<br/>reaction words, talking, voice-aligned spikes]
    D & E --> F[Conversation-aware clip picker<br/>+ weights learned from ratings]
    F --> G[FFmpeg render<br/>9:16 reframe, zooms, jump cuts,<br/>ASS captions, Pillow overlays]
    G --> H[Clips + post text<br/>or Top-list compilation]
```

| Area | Choices |
|---|---|
| Backend | Python 3.13, FastAPI, a single background worker thread, JSON project files (no database needed) |
| Media | FFmpeg (filter graphs built from validated values only; no shell), yt-dlp, faster-whisper (int8 CPU) |
| Analysis | NumPy signal processing, prefix-sum window scoring, simple interpretable feedback learning |
| Graphics | libass captions with bundled OFL fonts; Pillow-drawn headlines, rank lists, badges and colour emoji |
| Frontend | Dependency-free HTML/CSS and native ES modules, no build step (see `docs/REDESIGN_HANDOFF.md`) |
| Packaging | One Docker image, Docker Compose, a one-command `start.sh`; bound to `127.0.0.1` only |
| Tests | 30+ pytest tests on an original synthetic video: rendering checked with ffprobe and pixel diffs, API, path-traversal checks, caption alignment, compilation end to end |

## Quick start

Needs [Docker Desktop](https://www.docker.com/products/docker-desktop/).

```bash
git clone https://github.com/Biotekk127/clipdistrict-clipper.git
```

```bash
cd clipdistrict-clipper && sh start.sh
```

It opens **http://localhost:8080**. The first start takes a few minutes. To stop it: Docker Desktop → Containers →
stop **clipdistrict-clipper**.

### Owner password

The first time you run `sh start.sh` it asks you to choose an owner password. After that, the app opens on a sign-in
screen and nothing works until the password is entered (you stay signed in for 30 days; **Sign out** is in
Settings). The password is saved only in the `.env` file on your computer, which is never uploaded to GitHub. To change
it, edit `APP_PASSWORD` in `.env` and run `sh start.sh` again; that signs every browser out.

### Run it on a server (HTTPS)

`docker-compose.production.yml` runs the app behind Caddy with automatic HTTPS, an optional password, an upload limit
and pinned dependencies. Copy `.env.example` to `.env`, set `DOMAIN` and `APP_PASSWORD`, then run
`docker compose -f docker-compose.production.yml up -d --build`. Full guide: [docs/DOCKER_DEPLOYMENT.md](docs/DOCKER_DEPLOYMENT.md).
Clean-install walkthrough: [docs/BUYER_INSTALLATION_GUIDE.md](docs/BUYER_INSTALLATION_GUIDE.md).

## Use it

1. Paste a link (or switch to **Upload file**) and click **Get clips**.
2. Wait. It downloads the video, listens to the speech, finds the best moments, and makes the clips.
3. Watch, **Download** the ones you like, or **Download all**. **Trim** moves a clip's start/end and remakes it.

Your clips are also saved in the `data/projects` folder next to this file.

**Several links at once:** click **Add a link** (up to 5), or paste a list of links into the box and each
one gets its own box. You go to one page that shows every video's progress and clips, with **Download all clips**.
Each link gets its 3 best clips (pick a different number under More settings → How many clips). Two videos are worked on
at a time.

**Clip type** and the YouTube Shorts / TikTok switch set the platform and the kind of clips. Every clip type works
with one link, an upload, several links and Fast mode. With several links, Auto gives 3 clips per link for best
moments, 1 marathon clip per link, or one Part series per link. Part series options: number of parts (Auto picks 3–5)
and part length (Short 45–75 s, Normal 60–90 s, Long 90–150 s).

**📦 Upload kit** (on the video page and the several-links page) downloads everything ready to post by hand. Open the
**Upload kit** panel on a video page to change the title, description or caption first. Every clip uses your text,
and series parts add "(Part 2)" and where to find the next part.

**⚡ Fast mode** (on by itself when you add a second link; you can tick it for one link too) is much quicker on
long videos:
- It downloads only the sound (about 1/20th the size of the video) to find the best moments.
- It skips the scene-change scan, which reads the whole video.
- Then it downloads only each clip's few seconds of video, plus 4 seconds either side so **Trim** still works.
- It makes several clips at the same time.
- When the video has no YouTube captions, speech recognition runs on the chosen clips only.

The trade-off: clips are chosen without on-screen scene changes, and without the speech in parts that weren't
picked. For streamer reactions that rarely matters.

**More settings** (under the captions):
- **What to look for:** *Streamer moments* (default; the streamer reacting, talking, laughing) or *Big game action*.
- **Skip the intro:** never clip the first 30 seconds (change the number, or 0 to turn it off).
- Number of clips (Auto is about one per 4–5 minutes), shortest/longest length, vertical or original shape,
  whole picture with blurred background or zoom-to-fill.
- Captions on/off and **caption style**, **headline** on the video, **punch-in zooms**, **cut long pauses**.

**Caption styles:** word lights up yellow, word lights up green, TikTok pop (one big word at a time), streamer clip
(big condensed white, like "RIGHT?"), yellow cartoon text, clean subtitles, white text on a dark box.

**Text & look** (tab beside each clip): change the headline (put \*stars\* around words to make them yellow,
or click one of the suggested headlines), the headline look (big colourful title or meme bar), the caption style,
zooms and pause cutting, and **fix the caption words** if the speech recognition misheard something. The timing
of the real speech is kept. Then **Save and remake clip**.

**Post text** (tab beside each clip): YouTube title, YouTube description (with a credit and a link to the exact moment
in the original), TikTok and Instagram captions. **Another idea** gives a different version; edit, then **Copy**.
Only words actually said in the clip are quoted; nothing is made up.

**👍 / 👎:** rate clips. After 3 ratings the clip picker starts leaning towards what you liked (more weight on the
signals your liked clips have in common, less on the ones in clips you didn't like). Ratings are stored in
`data/feedback.json`; delete it to start over.

**Performance:** open the Performance page and follow its four steps once (a free Google Cloud project of your own; about
10 minutes). The app can only read: it can't post, change or delete anything on YouTube. It then updates every 6 hours.
- Each video is compared with up to 20 others of its kind posted around the same time, so 2.0× means twice your usual.
- Posted clips are matched by length and title. When it isn't sure, it asks: look for "Is this your clip?".
- From 5 matched clips with results, the clip picker leans towards what did well. More results, more influence.
- Everything stays in `data/youtube/`. **Disconnect** cancels the sign-in and deletes it.

**🏆 Top 5 / Top 10:** add clips on the Top lists page, select them on a video's page, or upload videos, put them in order
(#1 = best), give each a short label, and click **Make my Top list**. You get one video with the title at the top,
the numbered list down the side filling in as it goes, a big "#3" pop-up for each moment, and captions. Choose a
countdown (best one last) or #1 first, and how many seconds each moment gets.

**Twitch VODs and other long videos without captions:** Twitch has no captions to download, so the app listens itself.
Over 40 minutes, it first finds the promising stretches from the sound and picture, runs speech recognition on those
(about 30 minutes' worth), and then picks clips knowing what was said. Change this under More settings → **Listen to**:
*Every word* hears the whole video, *Nothing* makes clips without captions. Fast download turns on by itself for Twitch
links. To use one part of a stream, fill in "Only use from … to" (for example 1:00:00 to 2:30:00).

**Gaming, reacting or chatting (Twitch only):** the Source timeline on a VOD's page shows what was going on and when:
*Gaming* (with the game's name), *Reacting* (watching videos or reading posts and pages), *Chatting*, *Out and about*, and
*Break screen*. Click one to see only its clips, or open the list below for exact times that link to that moment on
Twitch. Clips are shared out, so a long VOD gives you some of each, and none from break screens. The app works this out
from a small picture every 15 to 60 seconds, on your computer. The first time, it downloads a free picture model (99 MB).
It gets about 9 in 10 right; the usual mix-up is between chatting and reacting when the webcam is large.

## How it picks clips

No AI service. Each second of the video is scored on:

- the streamer reacting: a loud jump or reaction words *while someone is talking* (game noise alone doesn't count
  in Streamer mode)
- reaction words in the speech ("no way", "bro", "oh my god", laughing, swearing...)
- talking and back-and-forth
- sudden loud moments, energy and on-screen action (count more in Big game action mode)
- YouTube's "most replayed" graph, when the video has one

Then it builds candidate clips out of **whole conversations**: every clip starts when someone starts talking after a
pause and ends when the exchange finishes, so nothing is cut off mid-sentence. Candidates score higher when
something happens in the first seconds (a hook), the big moment lands after a short setup with the reaction still
in the clip, there's little dead air, and the length is around 25–45 seconds. Big reactions get a quick punch-in
zoom (at most 3 per clip).

## Speech and captions

Speech recognition runs locally with the free Whisper model (faster-whisper). The first video downloads the model
once (about 150 MB for Fast, 500 MB for More accurate) into `data/models`. If it can't download, clips are still
made from the audio and picture, just without captions.

## Things to know

- Processing time depends on the video length and your computer. Roughly: a 10-minute video takes a few
  minutes; a multi-hour VOD can take a long time, so use the part-of-video option.
- Some videos can't be downloaded: private, age-restricted, members-only, subscriber-only VODs, or when
  YouTube asks for a sign-in check. Download those another way and use **Upload file**.
- The downloader updates itself each time the app starts, because YouTube changes often. Set
  `AUTO_UPDATE_DOWNLOADER: "0"` in `docker-compose.yml` to turn that off.
- Only post clips of videos you own or have permission to use.

## Development

```bash
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt pytest httpx
```

```bash
.venv/bin/python -m pytest tests -q
```

Needs ffmpeg (and espeak-ng for the synthetic test video). Run without Docker with
`DATA_DIR=./data .venv/bin/uvicorn app.main:app --port 8080`.

```
app/
  main.py        API (FastAPI) and validation
  worker.py      processing pipeline and Top-list compilation
  analyze.py     per-second signals and the conversation-aware clip picker
  subs.py        YouTube captions and pasted transcripts
  transcribe.py  local speech recognition (faster-whisper)
  render.py      FFmpeg rendering: reframe, zooms, jump cuts, captions, overlays
  overlays.py    headline / rank list / badge / emoji graphics
  posts.py       titles, descriptions and captions for each platform
  learn.py       learning from 👍/👎 ratings
  static/        the web interface
tests/           pytest suite and the synthetic sample video generator
```

## Responsible use

Clip videos you own or have permission to use, and credit creators. The app adds the creator's name and a link
to the original in the generated descriptions, never invents quotes, and doesn't bypass sign-in, DRM or
members-only restrictions.

## License

Code: MIT (see `LICENSE`). Bundled fonts (Anton, Luckiest Guy, Montserrat) are under the SIL Open Font License; see
`app/fonts/`. The page fonts (Geist, Geist Mono) are also under the SIL Open Font License; see `app/static/fonts/`. Interface icons are from Lucide (ISC). The 3D emoji in `app/emoji3d/` are Microsoft's Fluent Emoji (MIT); `tools/fetch_emoji3d.py` shows how
the set was made. Emoji not in the set fall back to Noto Color Emoji.
