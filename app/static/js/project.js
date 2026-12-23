// The review workspace: source timeline, clip list, player and inspector for one video.
import { $, $$, api, send, esc, nice, icon, fmt, plural, setHTML, patchCards, show, isRunning, thumbOf, clipLen, clipName } from "./core.js";
import { toast, confirmBox, openMenu, wireSeg, segValue, stylePicker, tray, defaultLabel, deleteVideo, findAgain, typing } from "./ui.js";
import { go } from "./main.js";

let cur = null, active = null, inspKey = "", tab = "about";
const drafts = new Map();    // "pid:n:version" → edits you haven't saved
const selected = new Map();  // "pid:n" → Top list item
const player = $("#player");
const SRC = { pasted: "your transcript", youtube: "YouTube's captions", "youtube-auto": "YouTube's automatic captions", speech: "speech recognition" };
const clipOf = (n) => (cur?.clips || []).find((c) => c.n === n);
const idxOf = (n) => (cur?.clips || []).findIndex((c) => c.n === n);

export function resetProject() {
  cur = null; active = null; inspKey = ""; drafts.clear(); clearSelection();
  player.pause(); player.removeAttribute("src"); player.load(); delete player.dataset.key;
  ["#rail", "#map", "#p-notes", "#p-sub", "#top-out", "#inspector", "#p-steps"].forEach((id) => { setHTML($(id), " "); });
  $("#p-title").textContent = ""; show($("#review"), false); show($("#map"), false); show($("#p-status"), false);
  $("#p-tr").open = false; $("#p-tr-msg").textContent = ""; $("#p-tr-text").value = ""; delete $("#p-tr").dataset.opened;
  const k = $("#p-kitbox"); k.open = false; delete k.dataset.pid; delete k.dataset.made; delete k.dataset.dirty; $("#k-msg").textContent = "";
  ["#p-zip", "#p-kit", "#p-kitbox", "#p-tr"].forEach((id) => show($(id), false));
}

/* ---- the page ---- */
export function drawProject(p, wantClip) {
  const first = !cur; cur = p;
  const run = isRunning(p), isTop = p.source.kind === "top", info = p.info || {}, media = p.media || {};
  $("#p-title").textContent = nice(p.title);
  document.title = run && p.progress ? `${Math.round(p.progress * 100)}% · ${p.title} · ClipDistrict` : `${p.title} · ClipDistrict`;
  const bits = [];
  if (isTop) bits.push(`Top ${(p.items || []).length}`, p.output ? fmt(p.output.duration) : run ? "being made" : "");
  if (p.source.kind === "upload" && p.source.filename.replace(/\.[^.]+$/, "") !== p.title) bits.push(esc(p.source.filename));
  if (info.uploader) bits.push(esc(info.uploader));
  if (media.duration) bits.push(fmt(media.duration) + (info.offset ? ` (from ${fmt(info.offset)})` : ""));
  if (!isTop && !run) bits.push(`Captions: ${p.caption_source ? esc(SRC[p.caption_source] || p.caption_source) : "none found"} (<a href="#" data-act="fix">change</a>)`);
  if (p.expires_at) bits.push(`Deletes itself ${new Date(p.expires_at * 1000).toLocaleDateString(undefined, { weekday: "short", month: "short", day: "numeric" })}`);
  setHTML($("#p-sub"), bits.filter(Boolean).join(" · "));

  show($("#p-status"), run);
  $("#p-msg").textContent = p.message; $("#p-pct").textContent = p.progress ? `${Math.round(p.progress * 100)}%` : "";
  $("#p-bar").style.width = `${Math.round(p.progress * 100)}%`;
  drawSteps(p, isTop);
  const said = (p.notes || []).filter((n) => !/^Captions come from /.test(n)), routine = said.filter((n) => ROUTINE.test(n));
  const notes = said.filter((n) => !ROUTINE.test(n)).map((n) => `<div class="note">${icon("captions")}<span>${esc(n)}</span></div>`);
  if (routine.length) notes.push(`<details class="how"><summary>How these clips were found</summary><ul>${routine.map((n) => `<li>${esc(n)}</li>`).join("")}</ul></details>`);
  if (p.status === "failed") notes.unshift(`<div class="note err">${icon("triangle-alert")}<span><b>Couldn't finish.</b> ${esc(p.error || p.message)}</span><button class="btn small" data-act="retry">Try again</button></div>`);
  setHTML($("#p-notes"), notes.join(""));

  show($("#p-tr"), !isTop);
  $("#p-tr-src").textContent = run ? "" : p.caption_source ? `Now from ${SRC[p.caption_source] || p.caption_source}` : "None found yet";
  if (!p.caption_source && p.status === "done" && !$("#p-tr").dataset.opened) { $("#p-tr").open = true; $("#p-tr").dataset.opened = "1"; }
  show($("#p-tr-remove"), p.has_pasted_transcript); $("#p-tr-use").disabled = run;
  show($("#top-out"), isTop);
  const clips = isTop ? [] : p.clips || [], made = clips.filter((c) => c.file).length;
  $("#p-zip span").textContent = isTop ? "Download" : "Download all";
  $("#p-zip").href = isTop ? `/api/projects/${p.id}/clips/top.mp4?download=1` : `/api/projects/${p.id}/zip`;
  show($("#p-zip"), isTop ? p.output : made); show($("#p-kit"), made); show($("#p-kitbox"), made);
  show($("#review"), clips.length); show($("#map"), clips.length);
  if (isTop) { drawTop(p); return; }
  const box = $("#p-kitbox");
  if (made && (box.dataset.pid !== p.id || box.dataset.made !== String(made))) loadKit(p, made);
  if (first || (only && !clips.some((c) => c.activity?.kind === only))) only = null;
  if (!clips.length) return;
  if (first || !clipOf(active)) active = clipOf(wantClip)?.n ?? clips.find((c) => c.file)?.n ?? clips[0].n;
  drawAll();
}
function drawAll() { drawMap(); drawRail(); drawStage(); drawInspector(); }
export function openClip(n, keepPlaying = true) {
  if (!clipOf(n) || n === active) return;
  const playing = keepPlaying && !player.paused; active = n;
  history.replaceState(null, "", `#/p/${cur.id}/${n}`);
  drawAll(); if (playing) player.play().catch(() => {});
  $(`#rail [data-id="${n}"]`)?.scrollIntoView({ block: "nearest", inline: "nearest" });
}
const step = (d) => { const c = cur?.clips ? shown() : []; if (c.length) openClip(c[(c.findIndex((x) => x.n === active) + d + c.length) % c.length].n); };

function drawSteps(p, isTop) {
  if (isTop || /^(Updating|Remaking)/.test(p.message)) { setHTML($("#p-steps"), ""); return; }
  const listen = ["Listen", ["transcribing"]], find = ["Find moments", ["analyzing"]];
  const all = [[p.source.kind === "url" ? "Download" : "Read file", ["downloading", "preparing"]], listen, find, ["Make clips", ["rendering"]]];
  const at = all.findIndex((s) => s[1].includes(p.status));
  setHTML($("#p-steps"), all.map(([name], i) => `<li class="${i < at ? "done" : i === at ? "now" : ""}">${i < at ? icon("check") : ""}${name}</li>`).join(""));
}

// Notes about a normal run are folded away; anything that went wrong stays in the open.
const ROUTINE = /^(Skipped the first|Sorted the stream|Fast mode:|Long video:|Used YouTube's|Clip picking used)/;

/* ---- what the streamer was doing (Twitch only) ---- */
const KINDS = { game: "Gaming", react: "Reacting", chat: "Chatting", irl: "Out and about", break: "Break screen" };
const kindName = (s) => s.kind === "game" && s.label ? s.label : KINDS[s.kind];
const span = (s) => { const m = Math.round(s / 60); return m < 1 ? "under 1 min" : m < 60 ? `${m} min` : `${Math.floor(m / 60)} h ${m % 60} min`; };
let only = null;  // the kind the clip list is narrowed to
const shown = () => cur.clips.filter((c) => !only || c.activity?.kind === only);
const sectionsOf = (p) => (p.info || {}).sections?.sections || [];
const timeLink = (url, t) => /twitch\.tv\/videos/.test(url || "") ? `${url.split("?")[0]}?t=${Math.floor(t / 3600)}h${Math.floor(t / 60) % 60}m${Math.floor(t) % 60}s` : /youtu/.test(url || "") ? `${url}${url.includes("?") ? "&" : "?"}t=${Math.floor(t)}s` : "";
function kindsBand(p, off, dur) {
  const pc = (t) => (t / dur * 100).toFixed(3);
  return `<div class="map-kinds">${sectionsOf(p).map((s) => { const a = Math.max(0, s.start - off), b = Math.min(dur, s.end - off), text = `${kindName(s)}, ${fmt(s.start)} to ${fmt(s.end)}`;
    return b > a ? `<span class="k-${s.kind}${only && only !== s.kind ? " off" : ""}" style="left:${pc(a)}%;width:${pc(b - a)}%" title="${esc(text)}"><b>${esc(kindName(s))}</b></span>` : ""; }).join("")}</div>`;
}
function kindsKey(p) {
  const secs = {}; sectionsOf(p).forEach((s) => { secs[s.kind] = (secs[s.kind] || 0) + s.end - s.start; });
  const n = (k) => p.clips.filter((c) => c.activity?.kind === k).length;
  return `<div class="map-key" role="group" aria-label="Show clips from">${Object.keys(KINDS).filter((k) => secs[k]).map((k) => { const inner = `<i class="k-${k}"></i><b>${KINDS[k]}</b><span>${span(secs[k])}${n(k) ? `, ${plural(n(k), "clip")}` : ""}</span>`;
    return n(k) ? `<button type="button" data-kind="${k}" aria-pressed="${only === k}">${inner}</button>` : `<span class="key">${inner}</span>`; }).join("")}</div>`;
}
function kindsList(p) {
  const url = (p.info || {}).webpage_url, list = sectionsOf(p);
  return `<details class="map-list"${mapOpen ? " open" : ""}><summary>All ${plural(list.length, "section")} with times</summary><ol>${list.map((s) => {
    const mine = p.clips.map((c, i) => [c, i]).filter(([c]) => { const m = (c.start + c.end) / 2 + (c.offset || 0); return m >= s.start && m < s.end; }), href = timeLink(url, s.start), at = `${fmt(s.start)} – ${fmt(s.end)}`;
    return `<li><i class="k-${s.kind}"></i>${href ? `<a class="mono" href="${esc(href)}" target="_blank" rel="noopener" aria-label="Watch ${at} on Twitch">${at}</a>` : `<span class="mono">${at}</span>`}<b>${esc(kindName(s))}</b><span class="dim">${span(s.end - s.start)}</span><span class="got">${mine.map(([c, i]) => `<button type="button" data-n="${c.n}">${clipName(c, i)}</button>`).join("")}</span></li>`; }).join("")}</ol></details>`;
}
let mapOpen = false;
$("#map").addEventListener("toggle", (e) => { if (e.target.matches(".map-list")) mapOpen = e.target.open; }, true);
$("#map").addEventListener("click", (e) => {
  const b = e.target.closest("[data-kind]"); if (!b) return;
  only = only === b.dataset.kind ? null : b.dataset.kind;
  if (only && clipOf(active)?.activity?.kind !== only) openClip(shown()[0].n); else { drawMap(); drawRail(); }
  $(`#map [data-kind="${b.dataset.kind}"]`)?.focus({ preventScroll: true });
});

/* ---- source timeline: where every clip sits in the original, drawn to scale ---- */
function drawMap() {
  const p = cur, off = (p.info || {}).offset || p.clips[0].offset || 0, dur = Math.max((p.media || {}).duration || 0, (p.info || {}).duration && !off ? p.info.duration : 0, ...p.clips.map((c) => c.end));
  const sorted = sectionsOf(p).length > 0; const gap = [5, 10, 15, 30, 60, 120, 300, 600, 900, 1800, 3600, 7200].find((g) => dur / g <= 9) || 14400, ticks = [];
  for (let t = Math.ceil(off / gap) * gap; t < off + dur - gap * 0.35; t += gap) ticks.push(`<i${(t - off) / dur > 0.84 ? ' class="end"' : ""} style="left:${((t - off) / dur * 100).toFixed(3)}%">${fmt(t)}</i>`);
  setHTML($("#map"), `<div class="map-head"><span class="label">Source timeline</span><span class="hint">Taller means a higher score</span></div>${sorted ? kindsKey(p) : ""}
    <div class="map-track">${p.clips.map((c, i) => `<button type="button" data-n="${c.n}" class="seg-clip${c.n === active ? " on" : ""}${c.file ? "" : " wait"}${only && c.activity?.kind !== only ? " off" : ""}" style="left:${(c.start / dur * 100).toFixed(3)}%;width:${((c.end - c.start) / dur * 100).toFixed(3)}%;--h:${Math.max(24, Math.min(100, c.score))}%" aria-label="${clipName(c, i)}, ${fmt(c.start + off)} to ${fmt(c.end + off)}, score ${c.score}" title="${clipName(c, i)} · ${fmt(c.start + off)}–${fmt(c.end + off)} · score ${c.score}"><span>${c.part || i + 1}</span></button>`).join("")}<b id="map-head"></b></div>${sorted ? kindsBand(p, off, dur) : ""}
    <div class="map-rule">${ticks.join("")}</div>${sorted ? kindsList(p) : ""}`);
  $("#map").dataset.dur = dur; head();
}
$("#map").addEventListener("click", (e) => { const b = e.target.closest("[data-n]"); if (b) { openClip(+b.dataset.n); $(`#map [data-n="${active}"]`)?.focus({ preventScroll: true }); } });
// The playhead is only shown when clip time and source time run together (no cut pauses, no preview at the start).
function head() {
  const h = $("#map-head"), c = clipOf(active), st = c?.style || {}; if (!h || !c) return;
  const on = c.file && !st.cut_pauses && !c.cold_open && player.currentTime > 0;
  h.style.display = on ? "" : "none"; if (on) h.style.left = `${(c.start + player.currentTime) / $("#map").dataset.dur * 100}%`;
}

/* ---- clip list ---- */
function drawRail() {
  const p = cur, clips = shown(), made = clips.filter((c) => c.file).length, mode = p.settings.mode || "moments";
  const noun = mode === "series" ? "part" : mode === "marathon" ? "long clip" : "clip";
  $("#p-summary").textContent = made < clips.length ? `${made} of ${clips.length} made` : only ? `${clips.length} of ${plural(p.clips.length, noun)}` : `${plural(clips.length, noun)}, ${mode === "series" ? "in story order" : "best first"}`;
  patchCards($("#rail"), shown().map((c) => {
    const i = idxOf(c.n);
    const k = `${p.id}:${c.n}`, on = c.n === active;
    return { id: String(c.n), html: `<div class="ritem${on ? " on" : ""}${selected.has(k) ? " picked" : ""}" data-id="${c.n}">
      <button type="button" class="rhit" aria-label="Open ${clipName(c, i)}" ${on ? 'aria-current="true"' : ""}></button>
      <span class="rpic">${c.file ? `<img src="${thumbOf(p, c)}" alt="" loading="lazy">` : `<span class="spinner"></span>`}</span>
      <span class="rtxt"><span class="row between"><b>${clipName(c, i)}</b><span class="mono">${clipLen(c)}</span></span>${c.activity ? `<span class="kind"><i class="k-${c.activity.kind}"></i>${esc(kindName(c.activity))}</span>` : ""}<span class="q">${esc(c.quote || (c.reasons || [])[0] || "")}</span>
        <span class="rscore"><i style="width:${Math.min(100, c.score)}%"></i></span></span>
      ${c.file ? `<label class="pick" data-tip="Select"><input type="checkbox" class="sel" data-n="${c.n}" ${selected.has(k) ? "checked" : ""} aria-label="Select ${clipName(c, i)}"></label>` : ""}</div>` };
  }));
  show($("#sel-all"), made > 1);
  $("#sel-all").textContent = made && clips.every((c) => !c.file || selected.has(`${p.id}:${c.n}`)) ? "Select none" : "Select all";
}
$("#rail").addEventListener("click", (e) => { const b = e.target.closest(".rhit"); if (b) openClip(+b.parentElement.dataset.id); });
function pick(c, on) {
  const p = cur, k = `${p.id}:${c.n}`;
  if (!on) selected.delete(k);
  else selected.set(k, { kind: "clip", project: p.id, n: c.n, label: defaultLabel(c), src: p.title, thumb: thumbOf(p, c), len: c.duration, dl: `/api/projects/${p.id}/clips/${c.file}?download=1` });
}
$("#rail").addEventListener("change", (e) => { if (e.target.matches(".sel")) { pick(clipOf(+e.target.dataset.n), e.target.checked); drawRail(); drawSelBar(); } });
$("#sel-all").addEventListener("click", () => {
  const made = shown().filter((c) => c.file), all = made.some((c) => !selected.has(`${cur.id}:${c.n}`));
  made.forEach((c) => pick(c, all)); drawRail(); drawSelBar();
});
function drawSelBar() { show($("#selbar"), selected.size); $("#sel-count").textContent = `${selected.size} selected`; }
export function clearSelection() { selected.clear(); drawSelBar(); if (cur?.clips?.length && cur.source.kind !== "top") drawRail(); }
$("#sel-clear").addEventListener("click", clearSelection);
$("#sel-dl").addEventListener("click", () => {
  [...selected.values()].forEach((it, i) => setTimeout(() => {
    const a = document.createElement("a"); a.href = it.dl; a.download = ""; document.body.append(a); a.click(); a.remove();
  }, i * 700));
  toast(`Downloading ${plural(selected.size, "clip")}…`);
});
$("#sel-top").addEventListener("click", () => {
  const added = [...selected.values()].filter(({ dl, ...item }) => tray.add(item)).length;
  clearSelection(); location.hash = "#/top";
  if (added) toast(`Added ${added} to your Top list.`);
});

/* ---- player ---- */
function drawStage() {
  const p = cur, c = clipOf(active), key = `${p.id}:${c.n}:${c.version || ""}`;
  $("#stage").classList.toggle("landscape", p.settings.format !== "vertical");
  show($("#player-wait"), !c.file); $("#transport").inert = !c.file; show($("#bigplay"), c.file && player.paused);
  if (player.dataset.key === key) return;
  player.dataset.key = key;
  if (c.file) { player.poster = thumbOf(p, c); player.src = `/api/projects/${p.id}/clips/${c.file}?v=${c.version}`; player.playbackRate = RATES[rate]; }
  else { player.removeAttribute("src"); player.removeAttribute("poster"); player.load(); }
  time();
}
const RATES = [1, 1.5, 2, 0.5]; let rate = 0;
const seek = $("#t-seek");
function time() {
  const d = player.duration || 0, t = player.currentTime || 0;
  $("#t-time").textContent = `${fmt(Math.floor(t))} / ${fmt(d)}`;
  if (!seek.matches(":active")) seek.value = d ? t / d * 1000 : 0;
  seek.style.setProperty("--at", `${d ? t / d * 100 : 0}%`); seek.setAttribute("aria-valuetext", `${fmt(t)} of ${fmt(d)}`); head();
}
const toggle = () => { if (!player.src) return; player.paused ? player.play().catch(() => {}) : player.pause(); };
const setIcon = (id, name, label) => { $("use", $(id)).setAttribute("href", `#i-${name}`); if (label) $(id).setAttribute("aria-label", label); };
["play", "pause", "ended"].forEach((ev) => player.addEventListener(ev, () => { const off = player.paused; setIcon("#t-play", off ? "play" : "pause", off ? "Play" : "Pause"); show($("#bigplay"), off); }));
["timeupdate", "loadedmetadata", "emptied", "seeked"].forEach((ev) => player.addEventListener(ev, time));
player.addEventListener("volumechange", () => setIcon("#t-mute", player.muted ? "volume-x" : "volume-2", player.muted ? "Unmute" : "Mute"));
player.addEventListener("error", () => { if (player.getAttribute("src") && player.error) toast("This clip couldn't be played. Try downloading it.", true); });
player.addEventListener("click", toggle); $("#bigplay").addEventListener("click", toggle); $("#t-play").addEventListener("click", toggle);
seek.addEventListener("input", () => { if (player.duration) { player.currentTime = seek.value / 1000 * player.duration; time(); } });
seek.addEventListener("keydown", (e) => { const d = { ArrowLeft: -1, ArrowRight: 1 }[e.key]; if (d && player.duration) { e.preventDefault(); player.currentTime = Math.max(0, Math.min(player.duration, player.currentTime + d)); } });
$("#t-prev").addEventListener("click", () => step(-1)); $("#t-next").addEventListener("click", () => step(1));
const mute = () => { player.muted = !player.muted; };
const full = () => { if (document.fullscreenElement) document.exitFullscreen(); else if (player.requestFullscreen) player.requestFullscreen().catch(() => {}); else player.webkitEnterFullscreen?.(); };
$("#t-mute").addEventListener("click", mute); $("#t-full").addEventListener("click", full);
$("#t-rate").addEventListener("click", (e) => { rate = (rate + 1) % RATES.length; player.playbackRate = RATES[rate]; e.target.textContent = `${RATES[rate]}×`; e.target.setAttribute("aria-label", `Playback speed ${RATES[rate]}×`); });
document.addEventListener("keydown", (e) => {
  if (!cur?.clips?.length || cur.source.kind === "top" || $("#project").classList.contains("hidden") || typing(e) || $("dialog[open]")) return;
  const k = e.key.toLowerCase();
  if (k === " " && e.target.closest("button, a, summary, input, label")) return;
  const act = { " ": toggle, j: () => step(1), k: () => step(-1), m: mute, f: full }[k];
  if (act) { e.preventDefault(); act(); }
});

/* ---- inspector ---- */
const SIGNAL = { react: "Reaction", hype: "Reaction words", speech: "Talking", spike: "Sudden peaks", loud: "Energy", scene: "On-screen action" };
const draftKey = (c) => `${cur.id}:${c.n}:${c.version || ""}`;
function original(c) {
  const st = c.style || {};
  return { start: c.start, end: c.end, headline: st.headline ?? "", headline_style: st.headline_style || "pop", caption_style: st.caption_style || cur.settings.caption_style || "highlight",
    captions: st.captions ?? true, zoom: st.zoom ?? true, cut_pauses: !!st.cut_pauses, cold_open: !!st.cold_open, words: c.caption_text || "" };
}
const draft = (c) => { const k = draftKey(c); if (!drafts.has(k)) drafts.set(k, original(c)); return drafts.get(k); };
const isDirty = (c) => { const d = drafts.get(draftKey(c)), o = original(c); return !!d && Object.keys(o).some((k) => typeof o[k] === "number" ? Math.abs(o[k] - d[k]) > 0.01 : o[k] !== d[k]); };

function drawInspector() {
  const c = clipOf(active), key = draftKey(c), box = $("#inspector");
  if (key !== inspKey) {
    inspKey = key;
    const i = idxOf(c.n);
    setHTML(box, `<div class="insp-head"><div class="score" style="--s:${Math.min(100, c.score)}"><b>${Math.round(c.score)}</b></div>
      <div class="grow"><h2>${clipName(c, i)}</h2><p class="meta mono">${clipLen(c)}</p></div>
      <span class="row tight"><button class="btn quiet icon vote" data-v="1" aria-label="Good clip, find more like this" data-tip="More like this">${icon("thumbs-up")}</button><button class="btn quiet icon vote" data-v="-1" aria-label="Bad clip, find fewer like this" data-tip="Fewer like this">${icon("thumbs-down")}</button></span>
      ${c.file ? `<a class="btn small" href="/api/projects/${cur.id}/clips/${c.file}?download=1">${icon("download")}Download</a>` : ""}</div>
      <div class="tabs" role="tablist" aria-label="Clip details">${[["about", "Why this clip"], ["trim", "Trim"], ["look", "Text & look"], ["post", "Post text"]].map(([k, n]) => `<button role="tab" id="tab-${k}" data-t="${k}" aria-controls="pane">${n}</button>`).join("")}</div>
      <div class="pane" id="pane" role="tabpanel"></div>
      <div class="savebar hidden"><span class="hint"></span><button class="btn small quiet" data-act="discard">Discard</button><button class="btn small primary" data-act="save">Save and remake clip</button></div>`);
    drawPane();
  }
  $$(".vote", box).forEach((b) => { const on = +b.dataset.v === (c.vote || 0); b.classList.toggle("on", on); b.setAttribute("aria-pressed", on); });
  drawSave();
}
function drawSave() {
  const c = clipOf(active), bar = $(".savebar", $("#inspector")); if (!bar) return;
  const run = isRunning(cur); show(bar, isDirty(c)); $("[data-act=save]", bar).disabled = run || !c.file;
  $(".hint", bar).textContent = run ? "You can save when the current work finishes." : "Unsaved changes";
}
function drawPane() {
  const c = clipOf(active), pane = $("#pane"), p = cur, off = c.offset || 0, i = idxOf(c.n);
  $$("[role=tab]", $("#inspector")).forEach((b) => { const on = b.dataset.t === tab; b.classList.toggle("on", on); b.setAttribute("aria-selected", on); b.tabIndex = on ? 0 : -1; });
  pane.setAttribute("aria-labelledby", `tab-${tab}`); pane.scrollTop = 0;
  if (tab === "about") {
    const url = (p.info || {}).webpage_url, at = `${fmt(c.start + off)} – ${fmt(c.end + off)}`, f = Object.entries(c.features || {}).filter(([k]) => SIGNAL[k]);
    pane.innerHTML = `${c.quote ? `<blockquote>“${esc(c.quote)}”</blockquote>` : ""}<ul class="reasons">${(c.reasons || []).map((r) => `<li>${icon("check")}${esc(r)}</li>`).join("")}</ul>
      ${f.length ? `<h3 class="label">What it scored on</h3><dl class="signals">${f.map(([k, v]) => `<div><dt>${SIGNAL[k]}</dt><dd><i style="width:${Math.round(Math.min(1, v) * 100)}%"></i></dd><dd class="mono">${Math.round(Math.min(1, v) * 100)}</dd></div>`).join("")}</dl>` : ""}
      <p class="fact"><span>In the original</span>${timeLink(url, c.start + off) ? `<a class="mono" href="${esc(timeLink(url, c.start + off))}" target="_blank" rel="noopener">${at}</a>` : `<span class="mono">${at}</span>`}</p>
      ${c.youtube ? `<p class="fact"><span>On YouTube</span><a href="https://www.youtube.com/watch?v=${esc(c.youtube.id)}" target="_blank" rel="noopener">${Number(c.youtube.views).toLocaleString("en")} views${c.youtube.times == null ? "" : `, ${c.youtube.times.toFixed(1)}× your usual`}</a></p>` : ""}
      <p class="hint" id="rate-msg"></p>`;
  } else if (tab === "trim") trimPane(pane, c, off);
  else if (tab === "look") lookPane(pane, c);
  else postPane(pane, c.posts, p.settings.platform);
}
$("#inspector").addEventListener("click", async (e) => {
  const c = clipOf(active), t = e.target.closest("[role=tab][data-t]");
  if (t) { tab = t.dataset.t; drawPane(); return; }
  const v = e.target.closest(".vote");
  if (v) { vote(c, +v.dataset.v); return; }
  const a = e.target.closest("[data-act]")?.dataset.act;
  if (a === "discard") { drafts.delete(draftKey(c)); drawPane(); drawSave(); }
  if (a === "save") save(c, e.target);
});
$("#inspector").addEventListener("keydown", (e) => {
  const all = $$("[role=tab][data-t]", $("#inspector")), i = all.indexOf(e.target), d = { ArrowRight: 1, ArrowLeft: -1 }[e.key];
  if (i < 0 || !d) return; e.preventDefault(); const n = all[(i + d + all.length) % all.length]; tab = n.dataset.t; drawPane(); n.focus();
});
async function vote(c, v) {
  v = (c.vote || 0) === v ? 0 : v;
  try {
    const r = await send(`/api/projects/${cur.id}/clips/${c.n}/feedback`, "POST", { vote: v });
    c.vote = v; drawInspector();
    toast(!v ? "Rating removed." : r.active ? `Learning from your ${r.ratings} ratings.` : `Thanks! Learning starts after ${3 - r.ratings} more.`);
  } catch (err) { toast(err.message, true); }
}
async function save(c, btn) {
  btn.disabled = true;
  const d = draft(c), o = original(c), st = c.style || {}, trimmed = Math.abs(d.start - o.start) > 0.01 || Math.abs(d.end - o.end) > 0.01;
  // Trim and look go in one request, so nothing you changed is lost.
  const body = { ...(trimmed ? { start: d.start, end: d.end } : {}), style: { headline: d.headline, headline_style: d.headline_style, caption_style: d.caption_style, captions: d.captions, zoom: d.zoom, cold_open: d.cold_open,
    // Long clips use gentle pause cuts; keep them gentle unless you switch cuts off.
    cut_pauses: d.cut_pauses ? (st.cut_pauses === "gentle" ? "gentle" : true) : false } };
  if (o.words && d.words.trim() && d.words.trim() !== o.words) body.caption_text = d.words.trim();
  try { await send(`/api/projects/${cur.id}/clips/${c.n}/adjust`, "POST", body); drafts.delete(draftKey(c)); toast("Remaking the clip…"); go(); }
  catch (err) { toast(err.message, true); btn.disabled = false; }
}

/* Trim: the clip inside a stretch of the original, with handles you can drag or nudge. */
function trimPane(pane, c, off) {
  const d = draft(c), max = (cur.media || {}).duration || 1e9, len = c.end - c.start, pad = Math.max(15, len * 0.4);
  let a = Math.max(0, c.start - pad), b = Math.min(max, c.end + pad);
  pane.innerHTML = `<div class="trim"><div class="trim-track"><div class="trim-fill"></div>${c.peak > c.start && c.peak < c.end ? `<i class="peak"></i>` : ""}
      <button type="button" class="handle" data-k="start" role="slider" aria-label="Start"></button><button type="button" class="handle" data-k="end" role="slider" aria-label="End"></button></div>
      <div class="trim-ends mono"><span></span><span></span></div></div>
    ${["start", "end"].map((k) => `<div class="nudge"><span>${k === "start" ? "Start" : "End"}</span><span class="row tight">${[-5, -1].map((x) => `<button type="button" class="btn small" data-d="${k}:${x}">−${-x}s</button>`).join("")}<b class="mono" data-out="${k}"></b>${[1, 5].map((x) => `<button type="button" class="btn small" data-d="${k}:${x}">+${x}s</button>`).join("")}</span></div>`).join("")}
    <p class="fact"><span>Length</span><b class="mono" data-out="len"></b></p>
    <p class="hint">${c.peak > c.start && c.peak < c.end ? "The marker is the biggest moment. " : ""}Times are from the original video. The new cut can be watched once the clip is remade.</p>`;
  const at = (t) => `${(t - a) / (b - a) * 100}%`;
  const draw = () => {
    a = Math.min(a, d.start); b = Math.max(b, d.end);
    const f = $(".trim-fill", pane); f.style.left = at(d.start); f.style.right = `${100 - parseFloat(at(d.end))}%`;
    $$(".handle", pane).forEach((h) => { const k = h.dataset.k; h.style.left = at(d[k]); h.setAttribute("aria-valuemin", Math.round(a)); h.setAttribute("aria-valuemax", Math.round(b)); h.setAttribute("aria-valuenow", Math.round(d[k])); h.setAttribute("aria-valuetext", fmt(d[k] + off)); });
    const pk = $(".peak", pane); if (pk) pk.style.left = at(c.peak);
    $("[data-out=start]", pane).textContent = fmt(d.start + off); $("[data-out=end]", pane).textContent = fmt(d.end + off); $("[data-out=len]", pane).textContent = `${(d.end - d.start).toFixed(1)}s`;
    const [l, r] = $$(".trim-ends span", pane); l.textContent = fmt(a + off); r.textContent = fmt(b + off); drawSave();
  };
  const set = (k, t) => { // clips stay between 3 seconds and 10 minutes, inside the video
    d[k] = k === "start" ? Math.max(0, d.end - 600, Math.min(d.end - 3, t)) : Math.min(max, d.start + 600, Math.max(d.start + 3, t)); draw();
  };
  $$("[data-d]", pane).forEach((x) => x.addEventListener("click", () => { const [k, v] = x.dataset.d.split(":"); set(k, d[k] + +v); }));
  $$(".handle", pane).forEach((h) => {
    const k = h.dataset.k;
    h.addEventListener("pointerdown", (e) => { h.setPointerCapture(e.pointerId); h.classList.add("drag"); });
    h.addEventListener("pointermove", (e) => { if (!h.hasPointerCapture(e.pointerId)) return; const r = $(".trim-track", pane).getBoundingClientRect(); set(k, Math.max(a, Math.min(b, a + (e.clientX - r.left) / r.width * (b - a)))); });
    h.addEventListener("lostpointercapture", () => h.classList.remove("drag"));
    h.addEventListener("keydown", (e) => { const x = { ArrowLeft: -1, ArrowDown: -1, ArrowRight: 1, ArrowUp: 1, PageUp: 5, PageDown: -5 }[e.key]; if (x) { e.preventDefault(); set(k, d[k] + x); } });
  });
  draw();
}

function lookPane(pane, c) {
  const d = draft(c), heads = (c.posts || {}).headlines || [], vertical = cur.settings.format === "vertical", long = c.end - c.start >= 40;
  pane.innerHTML = `${vertical ? "" : `<p class="note">${icon("triangle-alert")}<span>Headlines are only drawn on vertical clips.</span></p>`}
    <label>Headline<input data-k="headline" maxlength="140" value="${esc(d.headline)}"></label>
    <div class="heads">${heads.map((h, i) => `<button type="button" data-h="${i}" title="Use this headline">${esc(h.replace(/\*/g, ""))}</button>`).join("")}</div>
    <div class="head-prev"><img alt="Headline preview"></div>
    <label>Headline look<select data-k="headline_style"><option value="pop">Big colourful title</option><option value="bar">Meme bar (black on white)</option><option value="none">None</option></select></label>
    <label class="switch"><input type="checkbox" data-k="captions"><span>Captions</span></label>
    <select data-k="caption_style" aria-label="Caption style">${$("#o-style").innerHTML}</select>
    <label>Caption words<textarea data-k="words" rows="4" spellcheck="true" ${d.words || original(c).words ? "" : "disabled"} placeholder="No speech was recognised in this clip.">${esc(d.words)}</textarea></label>
    <p class="hint">Fix anything that was misheard. The timing of the real speech is kept.</p>
    <label class="switch"><input type="checkbox" data-k="zoom"><span>Zoom in on big reactions</span></label>
    <label class="switch"><input type="checkbox" data-k="cut_pauses"><span>Cut long pauses</span></label>
    <label class="switch"><input type="checkbox" data-k="cold_open"><span>Start with the best moment <small>${long ? "a 3-second preview, then the clip" : "only used on clips over 40 seconds"}</small></span></label>`;
  $$("[data-k]", pane).forEach((el) => { const k = el.dataset.k; if (el.type === "checkbox") el.checked = d[k]; else el.value = d[k]; });
  const sel = $("[data-k=caption_style]", pane), looks = stylePicker(sel); sel.syncPicker();
  let timer = null;
  const refresh = (wait = 300) => {
    looks.classList.toggle("off", !d.captions); drawSave(); clearTimeout(timer);
    const img = $(".head-prev img", pane), on = vertical && d.headline_style !== "none" && d.headline.trim();
    show(img.parentElement, on); if (on) timer = setTimeout(() => { img.src = `/api/preview/headline.png?style=${d.headline_style}&text=${encodeURIComponent(d.headline.trim())}`; }, wait);
  };
  pane.oninput = pane.onchange = (e) => { if (tab !== "look") return; const k = e.target.dataset.k; if (!k) return; d[k] = e.target.type === "checkbox" ? e.target.checked : e.target.value; refresh(); };
  $$("[data-h]", pane).forEach((b) => b.addEventListener("click", () => { d.headline = heads[+b.dataset.h]; $("[data-k=headline]", pane).value = d.headline; refresh(0); }));
  refresh(0);
}

function postPane(pane, posts, platform) {
  if (!posts) { pane.innerHTML = `<p class="empty">No post text for this one.</p>`; return; }
  const KIND = [["youtube", "Title"], ["description", "Description"], ["tiktok", "TikTok"], ["instagram", "Instagram"]];
  pane.innerHTML = `<div class="seg" role="radiogroup" aria-label="Where it's for">${KIND.map(([k, n]) => `<button type="button" role="radio" data-v="${k}" class="${k === (platform === "tiktok" ? "tiktok" : "youtube") ? "on" : ""}">${n}</button>`).join("")}</div>
    <textarea class="post-text" rows="8" spellcheck="false" aria-label="Post text"></textarea>
    <div class="row between"><button type="button" class="btn small" data-p="next">${icon("refresh-cw")}Another idea</button><button type="button" class="btn small primary" data-p="copy">${icon("copy")}<span>Copy</span></button></div>
    <p class="hint">${esc(`${posts.emoji || ""} ${posts.category || ""}`.trim())}${posts.category ? ". " : ""}Only words actually said in the clip are quoted.</p>`;
  const seg = $(".seg", pane), text = $(".post-text", pane), next = $("[data-p=next]", pane); let i = 0;
  const draw = () => { const list = posts[segValue(seg)] || []; text.value = list[i % Math.max(1, list.length)] || ""; next.disabled = list.length < 2; };
  wireSeg(seg, () => { i = 0; draw(); }); draw();
  next.addEventListener("click", () => { i++; draw(); });
  $("[data-p=copy]", pane).addEventListener("click", async (e) => {
    try { await navigator.clipboard.writeText(text.value); } catch { text.select(); document.execCommand("copy"); }
    const s = $("span", e.currentTarget); s.textContent = "Copied"; setTimeout(() => (s.textContent = "Copy"), 1200);
  });
}

/* ---- a finished Top list ---- */
function drawTop(p) {
  const rows = (p.items || []).map((it, i) => `<li><b>#${i + 1}</b><span>${esc(it.label || "No label")}</span></li>`).join(""), o = p.output;
  const media = o ? `<video controls playsinline preload="metadata" src="/api/projects/${p.id}/clips/top.mp4?v=${o.version}" poster="/api/projects/${p.id}/thumb.jpg?v=${o.version}"></video>`
    : `<div class="pending">${p.status === "failed" ? icon("triangle-alert") : `<span class="spinner"></span>`}<span>${p.status === "failed" ? "This Top list wasn't finished." : `Making your Top ${(p.items || []).length}…`}</span></div>`;
  if (!setHTML($("#top-out"), `<div class="screen">${media}</div><div class="top-side"><div class="panel"><h2>Ranking</h2><ol class="ranking">${rows}</ol><a class="btn small" href="#/top">Make another</a></div>${o ? `<div class="panel"><h2>Post text</h2><div class="pane" id="top-post"></div></div>` : ""}</div>`)) return;
  if (o) postPane($("#top-post"), o.posts, "youtube");
}

/* ---- header actions ---- */
$("#p-more").addEventListener("click", (e) => {
  const p = cur; if (!p) return;
  const run = isRunning(p), top = p.source.kind === "top", orig = p.source.kind === "url" ? (p.info || {}).webpage_url || p.source.url : "";
  openMenu(e.currentTarget, [
    !top && { icon: "refresh-cw", label: "Find clips again", disabled: run, run: () => findAgain(p).then((ok) => ok && go()) },
    top && p.status === "failed" && { icon: "refresh-cw", label: "Try again", run: () => findAgain(p).then((ok) => ok && go()) },
    p.source.batch && { icon: "layers", label: "Open the links it came with", href: `#/b/${p.source.batch}` },
    orig && { icon: "external-link", label: "Open original", href: orig, external: true },
    { icon: "trash-2", label: "Delete video", danger: true, disabled: run && p.status !== "queued", run: () => deleteVideo(p).then((ok) => { if (ok) location.hash = "#/videos"; }) },
  ]);
});
$("#p-notes").addEventListener("click", (e) => { if (e.target.dataset.act === "retry") { e.target.disabled = true; findAgain(cur).then((ok) => { e.target.disabled = false; if (ok) go(); }); } });
const reveal = (id) => { const d = $(id); d.open = true; d.scrollIntoView({ behavior: "smooth", block: "start" }); };
$("#p-sub").addEventListener("click", (e) => { if (e.target.dataset.act === "fix") { e.preventDefault(); reveal("#p-tr"); $("#p-tr-text").focus({ preventScroll: true }); } });
$("#p-kit").addEventListener("click", () => reveal("#p-kitbox"));

/* ---- transcript ---- */
$("#p-tr-use").addEventListener("click", async (ev) => {
  const text = $("#p-tr-text").value.trim(), msg = $("#p-tr-msg");
  if (!text) { msg.textContent = "Paste the transcript first."; return; }
  ev.target.disabled = true;
  try {
    const r = await send(`/api/projects/${cur.id}/transcript`, "POST", { text });
    msg.textContent = `Got ${plural(r.lines, "line")} (${fmt(r.first)} – ${fmt(r.last)}). Making the clips again with captions…`; $("#p-tr-text").value = ""; go();
  } catch (e) { msg.textContent = e.message; ev.target.disabled = false; }
});
$("#p-tr-remove").addEventListener("click", async () => {
  if (!(await confirmBox("Stop using your pasted transcript? Use “Find clips again” afterwards to remake the clips.", "Stop using it"))) return;
  try { await api(`/api/projects/${cur.id}/transcript`, { method: "DELETE" }); go(); } catch (e) { toast(e.message, true); }
});

/* ---- posting kit ---- */
async function loadKit(p, made) {
  const box = $("#p-kitbox"), fresh = box.dataset.pid !== p.id;
  box.dataset.pid = p.id; box.dataset.made = String(made);
  // Don't overwrite what you're typing, or text you've changed but not saved.
  if (!fresh && (box.contains(document.activeElement) && document.activeElement.matches("input, textarea") || box.dataset.dirty)) return;
  let k; try { k = await api(`/api/projects/${p.id}/kit`); } catch { return; }
  if (cur?.id !== p.id) return;
  $("#k-title").value = k.title || ""; $("#k-desc").value = k.description || ""; $("#k-cap").value = k.caption || "";
  delete box.dataset.dirty; show($("#k-reset"), k.custom); $("#k-dl").href = `/api/projects/${p.id}/kit.zip`;
  setHTML($("#k-preview"), (k.clips || []).map((c) => `<div><span class="mono">${esc(c.when || "")}</span><b>${esc(c.title)}</b><span class="dim">${esc(c.file)}</span></div>`).join(""));
}
const reloadKit = () => { $("#p-kitbox").dataset.pid = ""; return loadKit(cur, cur.clips.filter((c) => c.file).length); };
["#k-title", "#k-desc", "#k-cap"].forEach((id) => $(id).addEventListener("input", () => { $("#p-kitbox").dataset.dirty = "1"; $("#k-msg").textContent = "Not saved yet"; }));
$("#k-save").addEventListener("click", async (ev) => {
  if (!$("#k-title").value.trim()) { $("#k-msg").textContent = "Add a title first."; return; }
  ev.target.disabled = true;
  try { await send(`/api/projects/${cur.id}/kit`, "PUT", { title: $("#k-title").value, description: $("#k-desc").value, caption: $("#k-cap").value }); $("#k-msg").textContent = "Saved. Every clip in the kit uses it."; await reloadKit(); }
  catch (e) { $("#k-msg").textContent = e.message; } finally { ev.target.disabled = false; }
});
$("#k-reset").addEventListener("click", async () => {
  try { await api(`/api/projects/${cur.id}/kit`, { method: "DELETE" }); $("#k-msg").textContent = "Back to the automatic text."; await reloadKit(); } catch (e) { $("#k-msg").textContent = e.message; }
});
