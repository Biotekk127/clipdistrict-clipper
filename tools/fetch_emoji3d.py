"""Builds app/emoji3d/: Microsoft's Fluent 3D emoji (MIT licence) for the most-used reaction emoji.

They look close to modern iPhone emoji, which can't be bundled (Apple's are not licensed for this).
Run once by the developer; the PNGs are committed, so the app itself never downloads anything:

    python tools/fetch_emoji3d.py
"""
from __future__ import annotations

import io
import json
import sys
import urllib.parse
import urllib.request
from pathlib import Path

from PIL import Image

BASE = "https://raw.githubusercontent.com/microsoft/fluentui-emoji/main/assets/"
OUT = Path(__file__).resolve().parent.parent / "app" / "emoji3d"
SIZE = 160

# (emoji, folder name in the Fluent repo)
EMOJI = [
    ("😭", "Loudly crying face"), ("💀", "Skull"), ("🔥", "Fire"), ("😂", "Face with tears of joy"),
    ("🤣", "Rolling on the floor laughing"), ("😳", "Flushed face"), ("👀", "Eyes"), ("🤯", "Exploding head"),
    ("😤", "Face with steam from nose"), ("🙏", "Folded hands"), ("💯", "Hundred points"), ("⚠️", "Warning"),
    ("🚨", "Police car light"), ("🎬", "Clapper board"), ("🏁", "Chequered flag"), ("👉", "Backhand index pointing right"),
    ("⏪", "Fast reverse button"), ("😱", "Face screaming in fear"), ("😮", "Face with open mouth"),
    ("😲", "Astonished face"), ("🥶", "Cold face"), ("🥵", "Hot face"), ("😡", "Pouting face"), ("🤬", "Face with symbols on mouth"),
    ("😈", "Smiling face with horns"), ("🤡", "Clown face"), ("🤔", "Thinking face"), ("🤨", "Face with raised eyebrow"),
    ("😐", "Neutral face"), ("😑", "Expressionless face"), ("🙄", "Face with rolling eyes"), ("😬", "Grimacing face"),
    ("🫠", "Melting face"), ("🥲", "Smiling face with tear"), ("😅", "Grinning face with sweat"), ("😆", "Grinning squinting face"),
    ("😁", "Beaming face with smiling eyes"), ("😄", "Grinning face with smiling eyes"), ("😊", "Smiling face with smiling eyes"),
    ("🙂", "Slightly smiling face"), ("😉", "Winking face"), ("😎", "Smiling face with sunglasses"), ("🤓", "Nerd face"),
    ("🥳", "Partying face"), ("😍", "Smiling face with heart-eyes"), ("🥰", "Smiling face with hearts"), ("😘", "Face blowing a kiss"),
    ("🤤", "Drooling face"), ("😴", "Sleeping face"), ("🥱", "Yawning face"), ("😵", "Face with crossed-out eyes"),
    ("🤐", "Zipper-mouth face"), ("🤫", "Shushing face"), ("🤭", "Face with hand over mouth"), ("🫣", "Face with peeking eye"),
    ("🫡", "Saluting face"), ("😶", "Face without mouth"), ("😏", "Smirking face"), ("😒", "Unamused face"),
    ("😞", "Disappointed face"), ("😔", "Pensive face"), ("😟", "Worried face"), ("😕", "Confused face"),
    ("🙁", "Slightly frowning face"), ("😣", "Persevering face"), ("😖", "Confounded face"), ("😫", "Tired face"),
    ("😩", "Weary face"), ("🥺", "Pleading face"), ("😢", "Crying face"), ("😨", "Fearful face"), ("😰", "Anxious face with sweat"),
    ("😥", "Sad but relieved face"), ("😓", "Downcast face with sweat"), ("🤗", "Hugging face"),
    ("😇", "Smiling face with halo"), ("🤠", "Cowboy hat face"), ("🤑", "Money-mouth face"), ("🤥", "Lying face"),
    ("🤢", "Nauseated face"), ("🤮", "Face vomiting"), ("🤧", "Sneezing face"), ("😷", "Face with medical mask"),
    ("👻", "Ghost"), ("👽", "Alien"), ("🤖", "Robot"), ("💩", "Pile of poo"), ("☠️", "Skull and crossbones"),
    ("👍", "Thumbs up"), ("👎", "Thumbs down"), ("👏", "Clapping hands"), ("🙌", "Raising hands"), ("👋", "Waving hand"),
    ("✌️", "Victory hand"), ("🤞", "Crossed fingers"), ("🤝", "Handshake"), ("💪", "Flexed biceps"), ("👊", "Oncoming fist"),
    ("🫵", "Index pointing at the viewer"), ("👇", "Backhand index pointing down"), ("👆", "Backhand index pointing up"),
    ("👈", "Backhand index pointing left"), ("🤌", "Pinched fingers"), ("🤦", "Person facepalming"), ("🤷", "Person shrugging"),
    ("🙈", "See-no-evil monkey"), ("🙉", "Hear-no-evil monkey"), ("🙊", "Speak-no-evil monkey"), ("🐐", "Goat"), ("🧢", "Billed cap"),
    ("❤️", "Red heart"), ("💔", "Broken heart"), ("💥", "Collision"), ("💨", "Dashing away"), ("💦", "Sweat droplets"),
    ("💤", "Zzz"), ("💸", "Money with wings"), ("💰", "Money bag"), ("⭐", "Star"), ("✨", "Sparkles"), ("⚡", "High voltage"),
    ("🎉", "Party popper"), ("🎮", "Video game"), ("🏆", "Trophy"), ("🥇", "1st place medal"), ("👑", "Crown"),
    ("🚗", "Automobile"), ("🚓", "Police car"), ("🏎️", "Racing car"), ("💣", "Bomb"), ("🔫", "Water pistol"),
    ("📈", "Chart increasing"), ("📉", "Chart decreasing"), ("📌", "Pushpin"), ("📍", "Round pushpin"), ("🔔", "Bell"),
    ("🎯", "Bullseye"), ("🍿", "Popcorn"), ("☕", "Hot beverage"), ("🧠", "Brain"), ("👁️", "Eye"), ("👄", "Mouth"),
    ("❗", "Red exclamation mark"), ("❓", "Red question mark"), ("‼️", "Double exclamation mark"), ("⁉️", "Exclamation question mark"),
    ("✅", "Check mark button"), ("❌", "Cross mark"), ("⛔", "No entry"), ("🚫", "Prohibited"), ("🆕", "New button"),
    ("🔴", "Red circle"), ("🟢", "Green circle"), ("⬆️", "Up arrow"), ("⬇️", "Down arrow"), ("➡️", "Right arrow"),
    ("🔁", "Repeat button"), ("⏩", "Fast-forward button"), ("▶️", "Play button"), ("⏸️", "Pause button"), ("🔊", "Speaker high volume"),
    ("🔇", "Muted speaker"), ("📺", "Television"), ("📱", "Mobile phone"), ("🎥", "Movie camera"), ("🎤", "Microphone"),
    ("🎧", "Headphone"), ("1️⃣", "Keycap 1"), ("2️⃣", "Keycap 2"), ("3️⃣", "Keycap 3"), ("4️⃣", "Keycap 4"), ("5️⃣", "Keycap 5"),
]


def key(glyph: str) -> str:
    """File name for an emoji: its code points without the variation selector, e.g. '1f62d'."""
    return "-".join(f"{ord(c):x}" for c in glyph if ord(c) != 0xFE0F)


def get(url: str) -> bytes | None:
    try:
        with urllib.request.urlopen(url, timeout=30) as r:
            return r.read()
    except Exception:
        return None


def main() -> int:
    OUT.mkdir(parents=True, exist_ok=True)
    missing = []
    for glyph, folder in EMOJI:
        q = urllib.parse.quote(folder)
        names = dict.fromkeys([folder.lower().replace(" ", "_"), folder.lower().replace(" ", "_").replace("-", "_")])
        data = None
        for path in [p for f in names for p in (f"{q}/3D/{urllib.parse.quote(f)}_3d.png",
                                                 f"{q}/Default/3D/{urllib.parse.quote(f)}_3d_default.png")]:
            data = get(BASE + path)
            if data:
                break
        if not data:
            missing.append(f"{glyph} {folder}")
            continue
        img = Image.open(io.BytesIO(data)).convert("RGBA")
        img.thumbnail((SIZE, SIZE), Image.LANCZOS)
        img.save(OUT / f"{key(glyph)}.png", optimize=True)
    lic = get("https://raw.githubusercontent.com/microsoft/fluentui-emoji/main/LICENSE")
    if lic:
        (OUT / "LICENSE").write_bytes(lic)
    (OUT / "README.md").write_text("Fluent Emoji 3D by Microsoft (https://github.com/microsoft/fluentui-emoji), MIT licence "
                                   "(see LICENSE). Resized to 160 px. Made by tools/fetch_emoji3d.py.\n")
    print(f"saved {len(EMOJI) - len(missing)} of {len(EMOJI)}")
    if missing:
        print("not found:", json.dumps(missing, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
