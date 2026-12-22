// Top lists: pick moments, rank them, make one video.
import { $, $$, api, send, esc, icon, fmt, plural, setHTML, patchCards, show, videos } from "./core.js";
import { toast, tray, defaultLabel, stylePicker } from "./ui.js";
import { videoCard } from "./videos.js";

let pool = null;
const val = (id) => $(id).value, opt = (id) => $(id).selectedOptions[0]?.text.split(":")[0].split(" (")[0] || "";
const SORT = { score: (a, b) => b.score - a.score, long: (a, b) => b.duration - a.duration, short: (a, b) => a.duration - b.duration, new: () => 0 };

export async function openTop() {
  drawList(); drawPool(); drawMade(videos.list);
  try { pool = await api("/api/clips"); } catch { pool ??= []; }
  // Older saved lists don't know clip lengths; fill them in from the clips themselves.
  const t = tray.get(); let changed = false;
  t.forEach((x) => { const c = x.kind === "clip" && pool.find((y) => y.project === x.project && y.n === x.n); if (c && x.len !== c.duration) { x.len = c.duration; changed = true; } });
  if (changed) tray.save(t);
  drawPool(); drawList();
}
export function drawMade(list) {
  const made = (list || []).filter((p) => p.source?.kind === "top"); $("#made-sect").hidden = !made.length;
  patchCards($("#made"), made.map((p) => ({ id: p.id, html: videoCard(p) })));
}

function drawPool() {
  const el = $("#t-pool");
  if (!pool) { setHTML(el, `<div class="pitem skel"><div class="tt"></div><div class="txt"><i></i><i></i></div></div>`.repeat(5)); return; }
  const q = val("#t-q").trim().toLowerCase();
  const out = pool.filter((c) => !q || `${c.quote || ""} ${c.project_title} ${c.category || ""}`.toLowerCase().includes(q)).sort(SORT[val("#t-sort")]);
  setHTML(el, out.length ? out.map((c) => {
    const added = tray.has(c.project, c.n);
    return `<div class="pitem${added ? " added" : ""}"><a class="tt" href="#/p/${c.project}/${c.n}" aria-label="Open this clip"><img src="${esc(c.thumb)}" alt="" loading="lazy"></a>
      <div class="txt"><p class="q">${esc(c.quote ? `“${c.quote}”` : c.category || "No speech")}</p><p class="dim"><span class="mono">${Math.round(c.duration)}s</span> · Score ${c.score} · ${esc(c.project_title)}</p></div>
      <button class="btn small" data-add="${c.project}:${c.n}" ${added ? "disabled" : ""}>${icon(added ? "check" : "plus")}${added ? "Added" : "Add"}</button></div>`;
  }).join("") : pool.length ? `<p class="empty">No clips match “${esc(q)}”.</p>` : `<div class="blank">${icon("scissors")}<b>No finished clips yet</b><span>Get clips from a video first, or upload videos here.</span><a class="btn" href="#/">New clips</a></div>`);
}
$("#t-pool").addEventListener("click", (e) => {
  const b = e.target.closest("[data-add]"); if (!b) return;
  const [pid, n] = b.dataset.add.split(":"), c = pool.find((x) => x.project === pid && x.n === +n);
  if (tray.add({ kind: "clip", project: c.project, n: c.n, label: defaultLabel(c), src: c.project_title, thumb: c.thumb, len: c.duration })) { drawList(); drawPool(); }
});
$("#t-q").addEventListener("input", drawPool); $("#t-sort").addEventListener("change", drawPool);

function drawList() {
  const t = tray.get(), title = $("#t-title");
  show($("#t-empty"), !t.length); $("#t-count").textContent = t.length ? plural(t.length, "moment") : "";
  $("#t-make").disabled = t.length < 2; $("#t-make").textContent = t.length < 2 ? "Add at least 2 moments" : `Make my Top ${t.length}`;
  if (t.length && /top\s*\d+/i.test(title.value)) title.value = title.value.replace(/top\s*\d+/i, `Top ${t.length}`);
  $("#t-items").innerHTML = t.map((it, i) => `<li class="titem" data-i="${i}">
      <span class="grip" aria-hidden="true">${icon("grip-vertical")}</span><b class="num">${i + 1}</b><div class="tt">${it.thumb ? `<img src="${esc(it.thumb)}" alt="">` : ""}</div>
      <div class="txt"><input class="lab" maxlength="40" aria-label="Label for number ${i + 1}" placeholder="Label shown in the list" value="${esc(it.label || "")}"><p class="dim">${esc(it.src || "")}</p></div>
      <div class="ctl"><button type="button" class="btn quiet icon small" data-a="up" aria-label="Move up" ${i ? "" : "disabled"}>${icon("arrow-up")}</button><button type="button" class="btn quiet icon small" data-a="down" aria-label="Move down" ${i < t.length - 1 ? "" : "disabled"}>${icon("arrow-down")}</button><button type="button" class="btn quiet icon small" data-a="rm" aria-label="Remove">${icon("x")}</button></div></li>`).join("");
  sequence();
}
/* What plays when, and for about how long, worked out from the real clip lengths and "seconds per moment". */
function sequence() {
  const t = tray.get(), max = +val("#t-secs"), rows = t.map((it, i) => ({ r: i + 1, s: Math.min(max, it.len || max) })), box = $("#t-seq");
  if (val("#t-order") === "countdown") rows.reverse();
  $("#t-style-sum").textContent = [opt("#t-order"), `${max} s each`, $("#t-captions").checked ? opt("#t-style") : "No captions"].join(" · ");
  $("#t-style").nextElementSibling.classList.toggle("off", !$("#t-captions").checked);
  show(box, t.length > 1);
  setHTML(box, `<div class="row between"><span class="label">Plays in this order</span><span class="mono dim">about ${fmt(rows.reduce((a, x) => a + x.s, 0))}</span></div><div class="seq">${rows.map((x) => `<span style="flex:${x.s.toFixed(1)}" class="${x.r === 1 ? "top1" : ""}">#${x.r}</span>`).join("")}</div>`);
}
function move(from, to) { const t = tray.get(); if (to < 0 || to >= t.length || from === to) return; t.splice(to, 0, t.splice(from, 1)[0]); tray.save(t); drawList(); }
$("#t-items").addEventListener("input", (e) => { if (!e.target.matches(".lab")) return; const t = tray.get(); t[+e.target.closest("li").dataset.i].label = e.target.value; tray.save(t); });
$("#t-items").addEventListener("click", (e) => {
  const b = e.target.closest("[data-a]"); if (!b) return;
  const i = +b.closest("li").dataset.i, a = b.dataset.a;
  if (a === "rm") { const t = tray.get(); t.splice(i, 1); tray.save(t); drawList(); drawPool(); return; }
  const to = a === "up" ? i - 1 : i + 1; move(i, to);
  const li = $(`#t-items [data-i="${to}"]`); ($(`[data-a="${a}"]:not(:disabled)`, li) || $(".ctl button:not(:disabled)", li))?.focus();
});
// Drag by the handle, with a mouse, pen or finger.
$("#t-items").addEventListener("pointerdown", (e) => {
  const g = e.target.closest(".grip"); if (!g || e.button) return;
  e.preventDefault(); const li = g.closest("li"), ol = li.parentElement, from = +li.dataset.i, y0 = e.clientY; let to = from;
  const rows = [...ol.children].map((x) => { const r = x.getBoundingClientRect(); return { x, mid: r.top + r.height / 2, h: r.height + 8 }; });
  li.classList.add("drag"); g.setPointerCapture(e.pointerId);
  const mv = (ev) => {
    const dy = ev.clientY - y0, mid = rows[from].mid + dy; li.style.translate = `0 ${dy}px`;
    to = rows.filter((r, i) => i !== from && r.mid < mid).length;
    rows.forEach((r, i) => { if (i !== from) r.x.style.translate = `0 ${i > from && i <= to ? -rows[from].h : i < from && i >= to ? rows[from].h : 0}px`; });
  };
  const end = (ok) => { g.removeEventListener("pointermove", mv); if (ok && to !== from) move(from, to); else drawList(); };
  g.addEventListener("pointermove", mv);
  g.addEventListener("pointerup", () => end(true), { once: true }); g.addEventListener("pointercancel", () => end(false), { once: true });
});
["#t-order", "#t-secs", "#t-style", "#t-captions"].forEach((id) => $(id).addEventListener("change", sequence));

$("#t-files").addEventListener("change", async (e) => {
  const files = [...e.target.files]; e.target.value = "";
  for (const [k, f] of files.entries()) {
    $("#t-upmsg").textContent = `Uploading ${k + 1} of ${files.length}: ${f.name}`;
    const fd = new FormData(); fd.append("file", f);
    try {
      const r = await api("/api/top/files", { method: "POST", body: fd });
      tray.add({ kind: "file", id: r.id, label: f.name.replace(/\.[^.]+$/, "").slice(0, 40), src: `${f.name} · ${fmt(r.duration)}`, thumb: r.thumb, len: r.duration }); drawList();
    } catch (err) { toast(`${f.name}: ${err.message}`, true); }
  }
  $("#t-upmsg").textContent = "";
});
$("#t-make").addEventListener("click", async (ev) => {
  const err = $("#t-error"), btn = ev.currentTarget; show(err, false);
  const items = tray.get().map((it) => it.kind === "clip" ? { kind: "clip", project: it.project, n: it.n, label: it.label || "" } : { kind: "file", id: it.id, label: it.label || "" });
  btn.disabled = true;
  try {
    const p = await send("/api/top", "POST", { title: val("#t-title"), subtitle: val("#t-sub"), order: val("#t-order"), max_seconds: +val("#t-secs"), captions: $("#t-captions").checked, caption_style: val("#t-style"),
      layout: val("#t-layout"), zoom: $("#t-zoom").checked, cut_pauses: $("#t-cut").checked, items });
    tray.save([]); location.hash = `#/p/${p.id}`;
  } catch (e) { err.textContent = e.message; show(err, true); } finally { btn.disabled = tray.get().length < 2; }
});
stylePicker($("#t-style"));
