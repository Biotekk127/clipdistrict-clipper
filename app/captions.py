"""Caption editing: apply the user's corrected text while keeping the timing of the real speech."""
from __future__ import annotations

import difflib
import re


def retime(old: list[dict], new_text: str) -> list[dict]:
    """old = words with start/end; new_text = the edited caption text. Unchanged words keep their times;
    changed or added words share the time of the words they replace (or of their neighbour)."""
    new = [w for w in re.split(r"\s+", new_text.strip()) if w][:2000]
    if not old:
        return []
    if not new:
        return []
    norm = lambda w: re.sub(r"[^\w']", "", w.lower())
    sm = difflib.SequenceMatcher(a=[norm(w["word"]) for w in old], b=[norm(w) for w in new], autojunk=False)
    out: list[dict] = []
    for op, i1, i2, j1, j2 in sm.get_opcodes():
        if op == "equal":
            out += [{"start": old[i]["start"], "end": old[i]["end"], "word": new[j]}
                    for i, j in zip(range(i1, i2), range(j1, j2))]
        elif op == "replace":
            _spread(out, new[j1:j2], old[i1]["start"], old[i2 - 1]["end"])
        elif op == "insert":
            if out:  # share the previous word's time
                prev = out.pop()
                _spread(out, [prev["word"]] + new[j1:j2], prev["start"], prev["end"])
            else:
                nxt = old[i1] if i1 < len(old) else old[-1]
                _spread(out, new[j1:j2], max(0.0, nxt["start"] - 0.3 * (j2 - j1)), nxt["start"])
        # "delete": the words are simply dropped
    return out


def _spread(out: list[dict], words: list[str], a: float, b: float) -> None:
    b = max(b, a + 0.08 * len(words))
    step = (b - a) / len(words)
    for k, w in enumerate(words):
        out.append({"start": round(a + k * step, 3), "end": round(a + (k + 1) * step, 3), "word": w})
