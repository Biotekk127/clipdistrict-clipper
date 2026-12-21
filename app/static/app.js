"use strict";
const $ = (s, el = document) => el.querySelector(s);
const $$ = (s, el = document) => [...el.querySelectorAll(s)];
const RUNNING = ["queued", "downloading", "preparing", "transcribing", "analyzing", "rendering"];
let pollTimer = null;

async function api(path, opts = {}) {
  const r = await fetch(path, { headers: opts.body && !(opts.body instanceof FormData) ? { "Content-Type": "application/json" } : {}, ...opts });
  if (r.status === 401) { location.replace("/login"); throw new Error("Sign in required."); }
  if (!r.ok) {
    let msg = `Error ${r.status}`;
    try { const j = await r.json(); msg = typeof j.detail === "string" ? j.detail : (j.detail?.[0]?.msg || msg); } catch {}
    throw new Error(msg.replace(/^Value error, /, ""));
  }
  return r.json();
}

function fmt(t) {
  t = Math.max(0, Math.round(t));
  const h = Math.floor(t / 3600), m = Math.floor((t % 3600) / 60), s = t % 60;
  return (h ? `${h}:${String(m).padStart(2, "0")}` : `${m}`) + `:${String(s).padStart(2, "0")}`;
}
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const size = (b) => b >= 1024 ** 3 ? `${(b / 1024 ** 3).toFixed(1)} GB` : `${Math.max(0, Math.round(b / 1024 ** 2))} MB`;
function ago(t) {
  const m = Math.round((Date.now() / 1000 - t) / 60);
  return m < 1 ? "just now" : m < 60 ? `${m} min ago` : m < 48 * 60 ? `${Math.round(m / 60)} h ago` : `${Math.round(m / 1440)} days ago`;
}

/* Small messages instead of browser pop-ups. */
function toast(msg, err = false) {
  const t = document.createElement("div");
  t.className = `toast${err ? " err" : ""}`; t.textContent = msg;
  $("#toasts").appendChild(t);
  setTimeout(() => t.remove(), err ? 6000 : 3200);
}
function confirmBox(msg, ok = "OK", danger = false) {
  const d = $("#confirm");
  $("#confirm-msg").textContent = msg;
  $("#confirm-ok").textContent = ok;
  $("#confirm-ok").classList.toggle("danger", danger);
  d.returnValue = "";
  d.showModal();
  return new Promise((res) => d.addEventListener("close", () => res(d.returnValue === "yes"), { once: true }));
}

/* ---------- New clips: settings ---------- */
const SETTINGS_KEY = "clipdistrict.settings";
const segValue = (id) => ($(`${id} button.on`) || $(`${id} button`)).dataset.v;
function setSeg(id, v) {
  $$(`${id} button`).forEach((b) => { const on = b.dataset.v === v; b.classList.toggle("on", on); b.setAttribute("aria-checked", on); });
}
function settings() {
  const v = (id) => $(id).value.trim(), on = (id) => $(id).checked;
  return {
    clips: +v("#o-clips"), min_len: +v("#o-min"), max_len: +v("#o-max"), format: v("#o-format"),
    layout: v("#o-layout"), captions: on("#o-captions"), caption_style: v("#o-style"), accuracy: v("#o-accuracy"),
    focus: v("#o-focus"), skip_intro: +v("#o-skip") || 0, headline: v("#o-headline"),
    headline_text: v("#o-headline-text") || null, zoom: on("#o-zoom"), cut_pauses: on("#o-cut"),
    range_start: v("#o-from") || null, range_end: v("#o-to") || null, fast: on("#o-fast"),
    platform: segValue("#o-platform"), mode: segValue("#o-mode"), parts: +v("#o-parts") || 0, part_len: v("#o-partlen"),
  };
}
// The settings you used last time come back next time (not the headline text, the time range or the link).
const REMEMBER = { "#o-clips": "clips", "#o-min": "min_len", "#o-max": "max_len", "#o-format": "format", "#o-layout": "layout",
  "#o-style": "caption_style", "#o-accuracy": "accuracy", "#o-focus": "focus", "#o-skip": "skip_intro", "#o-headline": "headline",
  "#o-parts": "parts", "#o-partlen": "part_len" };
const REMEMBER_CHECK = { "#o-captions": "captions", "#o-zoom": "zoom", "#o-cut": "cut_pauses" };
const DEFAULTS = {};
Object.keys(REMEMBER).forEach((id) => (DEFAULTS[id] = $(id).value));
Object.keys(REMEMBER_CHECK).forEach((id) => (DEFAULTS[id] = $(id).checked));
function saveSettings() {
  const s = settings(), keep = { platform: s.platform, mode: s.mode };
  Object.values(REMEMBER).concat(Object.values(REMEMBER_CHECK)).forEach((k) => (keep[k] = s[k]));
  localStorage.setItem(SETTINGS_KEY, JSON.stringify(keep));
}
function loadSettings() {
  let s; try { s = JSON.parse(localStorage.getItem(SETTINGS_KEY)); } catch { s = null; }
  if (!s) return;
  Object.entries(REMEMBER).forEach(([id, k]) => { if (s[k] != null) $(id).value = String(s[k]); });
  Object.entries(REMEMBER_CHECK).forEach(([id, k]) => { if (s[k] != null) $(id).checked = !!s[k]; });
  if (s.platform) setSeg("#o-platform", s.platform);
  if (s.mode) setSeg("#o-mode", s.mode);
}
$("#o-reset").addEventListener("click", () => {
  Object.entries(DEFAULTS).forEach(([id, v]) => (typeof v === "boolean" ? ($(id).checked = v) : ($(id).value = v)));
  syncLayout();
  setSeg("#o-platform", "youtube"); setSeg("#o-mode", "moments");
  localStorage.removeItem(SETTINGS_KEY); updateMode(); toast("Settings are back to the defaults.");
});
// One line that says what "More settings" is set to, so you don't have to open it to know.
function moreSummary() {
  const s = settings(), opt = (id) => $(id).selectedOptions[0]?.text.split(" (")[0] || "";
  const bits = [s.mode === "series" ? "One series" : s.clips ? `${s.clips} clips` : "Auto count",
    `${s.min_len}–${s.max_len} s`, s.format === "vertical" ? "Vertical" : "Original shape",
    s.captions ? opt("#o-style") : "No captions"];
  if (s.range_start || s.range_end) bits.push(`only ${s.range_start || "start"}–${s.range_end || "end"}`);
  $("#more-sum").textContent = bits.join(" · ");
}
$("#more").addEventListener("input", moreSummary);
$("#more").addEventListener("change", moreSummary);

/* Headline: preview only once there's something to preview. */
let hbTimer = null;
function headlinePreview() {
  clearTimeout(hbTimer);
  hbTimer = setTimeout(() => {
    const text = $("#o-headline-text").value.trim(), look = $("#o-headline").value;
    const show = !!text && look !== "none";
    $("#hb-preview").classList.toggle("hidden", !show);
    $("#hb-sum").textContent = look === "none" ? "off" : text ? `“${text}”` : "optional · written for each clip if empty";
    if (show) $("#hb-img").src = `/api/preview/headline.png?style=${look}&text=${encodeURIComponent(text)}`;
  }, 250);
}
$("#o-headline-text").addEventListener("input", headlinePreview);
$("#o-headline").addEventListener("change", headlinePreview);

/* Made for (YouTube / TikTok) and clip type (moments / long clips / series). */
const MODE_HINT = {
  moments: () => "Short clips of the best moments, ranked best first.",
  marathon: (pf) => `Longer clips (1–${pf === "tiktok" ? 4 : 3} min) that keep going through a whole funny stretch. ` +
    "They start where the action starts, open with a 3-second preview of the best bit, and trim long pauses." +
    (pf === "youtube" ? " Capped at 3 minutes, the Shorts limit." : ""),
  series: (pf) => "One stretch of the stream cut into Part 1, Part 2 … Final Part. Each part ends just before something big " +
    `happens and says where to find the next one (“${pf === "tiktok" ? "Part 2 on my page 👉" : "Part 2 in the next Short 👉"}”).`,
};
function updateMode() {
  const pf = segValue("#o-platform"), mode = segValue("#o-mode");
  $("#series-opts").classList.toggle("hidden", mode !== "series");
  $("#marathon-len").textContent = pf === "tiktok" ? "1–4 min" : "1–3 min";
  $("#mode-hint").textContent = MODE_HINT[mode](pf);
  const max = $("#o-max");
  max.max = pf === "youtube" ? 180 : 300;
  if (+max.value > +max.max) max.value = max.max;
  $("#o-clips").disabled = mode === "series";
  updateLinks(); moreSummary();
}
["#o-platform", "#o-mode"].forEach((id) => $$(`${id} button`).forEach((b) => b.addEventListener("click", () => {
  setSeg(id, b.dataset.v); updateMode();
})));

/* Up to 5 links at once, or one video file. */
const MAX_LINKS = 5;
let fastTouched = false, chosen = null;
$("#o-fast").addEventListener("change", () => { fastTouched = true; updateLinks(); });
const linkInputs = () => $$("#urls input.url");
function updateLinks() {
  const n = linkInputs().length, filled = linkInputs().filter((i) => i.value.trim()).length;
  $("#add-link").classList.toggle("hidden", n >= MAX_LINKS || !!chosen);
  $("#go").textContent = chosen ? "Upload and get clips" : filled > 1 ? `Get clips from ${filled} links` : "Get clips";
  const hint = $("#batch-hint");
  hint.classList.toggle("hidden", n < 2 || !!chosen);
  const mode = segValue("#o-mode"), per = +$("#o-clips").value || (mode === "moments" ? 3 : 1);
  const what = mode === "series" ? "is cut into its own Part 1, 2, 3… series"
    : mode === "marathon" ? `gets ${per === 1 ? "its best long clip" : `its ${per} best long clips`}`
    : `gets its ${per} best clips`;
  hint.textContent = `Each link ${what}. Two videos are worked on at a time` +
    `${$("#o-fast").checked ? ", and Fast download gets only what the clips need" : ""}.`;
}
function addLink(value = "") {
  if (linkInputs().length >= MAX_LINKS) return null;
  const row = document.createElement("div");
  row.className = "url-row";
  row.innerHTML = `<input class="url" type="url" inputmode="url" autocomplete="off" aria-label="Another video link" placeholder="Another YouTube or Twitch link"><button type="button" class="rm" title="Remove this link" aria-label="Remove this link">✕</button>`;
  const input = $("input", row);
  input.value = value;
  input.addEventListener("input", updateLinks);
  input.addEventListener("paste", pasteMany);
  $(".rm", row).addEventListener("click", () => { row.remove(); updateLinks(); });
  $("#urls").appendChild(row);
  if (!fastTouched) $("#o-fast").checked = true;  // several links: fast download on, unless you've chosen
  updateLinks(); moreSummary();
  return input;
}
// Pasting several links at once (one per line, or separated by spaces) fills a box for each.
function pasteMany(e) {
  const links = (e.clipboardData?.getData("text") || "").match(/https?:\/\/\S+/g) || [];
  if (links.length < 2) return;
  e.preventDefault();
  e.target.value = links[0];
  links.slice(1).forEach((l) => {
    const empty = linkInputs().find((i) => !i.value.trim());
    if (empty) empty.value = l; else addLink(l);
  });
  updateLinks();
}
$("#url").addEventListener("input", updateLinks);
$("#url").addEventListener("paste", pasteMany);
$("#o-clips").addEventListener("change", updateLinks);
$("#add-link").addEventListener("click", () => addLink()?.focus());

function pickFile(f) {
  chosen = f || null;
  $("#urls").classList.toggle("hidden", !!f);
  $("#file-chip").classList.toggle("hidden", !f);
  if (f) $("#file-name").textContent = `${f.name} · ${(f.size / 1e6).toFixed(0)} MB`;
  $("#file").value = "";
  updateLinks();
}
$("#file").addEventListener("change", () => pickFile($("#file").files[0]));
$("#file-clear").addEventListener("click", () => { pickFile(null); $("#url").focus(); });

// Drop a video anywhere on the page.
let dragDepth = 0;
const hasFiles = (e) => [...(e.dataTransfer?.types || [])].includes("Files");
window.addEventListener("dragenter", (e) => { if (!hasFiles(e)) return; dragDepth++; $("#dropzone").classList.remove("hidden"); });
window.addEventListener("dragleave", () => { if (--dragDepth <= 0) { dragDepth = 0; $("#dropzone").classList.add("hidden"); } });
window.addEventListener("dragover", (e) => { if (hasFiles(e)) e.preventDefault(); });
window.addEventListener("drop", (e) => {
  if (!hasFiles(e)) return;
  e.preventDefault(); dragDepth = 0; $("#dropzone").classList.add("hidden");
  const f = [...e.dataTransfer.files].find((x) => /^video\//.test(x.type) || /\.(mkv|flv|ts|mp4|mov|webm)$/i.test(x.name));
  if (!f) { toast("That isn't a video file.", true); return; }
  if (route().name !== "new") location.hash = "#/";
  pickFile(f);
});

function showError(msg) { const e = $("#form-error"); e.textContent = msg || ""; e.classList.toggle("hidden", !msg); }
$("#link-form").addEventListener("submit", async (e) => {
  e.preventDefault(); showError("");
  if (chosen) { upload(); return; }
  const urls = linkInputs().map((i) => i.value.trim()).filter(Boolean);
  if (!urls.length) { showError("Paste a YouTube or Twitch link first, or choose a video file."); $("#url").focus(); return; }
  const btn = $("#go"); btn.disabled = true;
  try {
    if (urls.length > 1) {
      const b = await api("/api/batch", { method: "POST", body: JSON.stringify({ urls, settings: settings() }) });
      saveSettings(); linkInputs().slice(1).forEach((i) => i.closest(".url-row").remove());
      $("#url").value = ""; updateLinks(); location.hash = `#/b/${b.id}`;
    } else {
      const p = await api("/api/projects", { method: "POST", body: JSON.stringify({ url: urls[0], settings: settings() }) });
      saveSettings(); $("#url").value = ""; updateLinks(); location.hash = `#/p/${p.id}`;
    }
  } catch (err) { showError(err.message); } finally { btn.disabled = false; }
});
function upload() {
  const fd = new FormData(); fd.append("file", chosen); fd.append("settings", JSON.stringify(settings()));
  const xhr = new XMLHttpRequest(), bar = $("#upload-bar"), btn = $("#go");
  bar.classList.remove("hidden"); btn.disabled = true; btn.textContent = "Uploading…";
  xhr.upload.onprogress = (ev) => { if (ev.lengthComputable) bar.firstElementChild.style.width = `${(100 * ev.loaded) / ev.total}%`; };
  const done = () => { bar.classList.add("hidden"); bar.firstElementChild.style.width = "0"; btn.disabled = false; updateLinks(); };
  xhr.onload = () => {
    done();
    if (xhr.status === 200) { saveSettings(); pickFile(null); location.hash = `#/p/${JSON.parse(xhr.responseText).id}`; }
    else if (xhr.status === 401) location.replace("/login");
    else { let m = "Upload failed"; try { m = JSON.parse(xhr.responseText).detail; } catch {} showError(typeof m === "string" ? m : "Upload failed"); }
  };
  xhr.onerror = () => { done(); showError("Upload failed. Is the app still running?"); };
  xhr.open("POST", "/api/projects/upload"); xhr.send(fd);
}

/* ---------- lists of videos (New clips → Recent, and My videos) ---------- */
const STATUS_LABEL = { done: "Ready", failed: "Failed", queued: "Waiting" };
function videoRow(p) {
  const run = RUNNING.includes(p.status), isTop = (p.source || {}).kind === "top";
  const cls = p.status === "done" ? "done" : p.status === "failed" ? "failed" : "run";
  const line = p.status === "done" ? (isTop ? "Top list video" : `${p.clip_count} clip${p.clip_count === 1 ? "" : "s"}`)
    : p.status === "failed" ? (p.error || p.message) : p.message;
  return `<a class="vrow" href="#/p/${p.id}">
    <div class="thumb" style="${p.thumb ? `background-image:url('${esc(p.thumb)}')` : ""}">${p.thumb ? "" : isTop ? "Top" : ""}</div>
    <div style="min-width:0"><div class="t" title="${esc(p.title)}">${esc(p.title)}</div>
      <div class="s"><span class="badge ${cls}">${esc(STATUS_LABEL[p.status] || "Working")}</span><span>${esc(line)}</span>
        <span>· ${ago(p.created)}</span></div>
      ${run ? `<div class="bar"><div style="width:${Math.round(p.progress * 100)}%"></div></div>` : ""}</div>
    <span class="go" aria-hidden="true">›</span></a>`;
}
function drawList(el, list, empty) {
  setHTML(el, list.length ? list.map(videoRow).join("") : `<p class="empty">${empty}</p>`);
}
async function loadHome() {
  const list = await api("/api/projects");
  drawList($("#recent"), list.slice(0, 3), "Nothing yet. Paste a link above to get started.");
  $(".recent").classList.toggle("hidden", !list.length);
  return list;
}
async function loadVideos() {
  const list = await api("/api/projects");
  drawList($("#projects"), list, `No videos yet. <a href="#/">Get clips from a link</a>.`);
  loadStorage().then((r) => { if (r) $("#videos-storage").textContent = storageLine(r) + " · change this in Settings"; });
  return list;
}

/* ---------- a video's page ---------- */
// Only touch the page when something changed, so the regular refresh never disturbs what you're doing.
// Keep what you're looking at (the box you're typing in, or the first card on screen) in the same spot when
// things above it change size, e.g. the progress bar appearing.
function keepPlace(update) {
  const act = document.activeElement;
  const anchor = (act && act !== document.body && act.closest("#clips, #b-list") && act) ||
    $$("#clips > article, #b-list > .bproj").find((el) => el.getBoundingClientRect().bottom > 0);
  const before = anchor ? anchor.getBoundingClientRect().top : null;
  update();
  if (anchor && anchor.isConnected && before !== null) {
    const diff = anchor.getBoundingClientRect().top - before;
    if (Math.abs(diff) > 1) window.scrollBy(0, diff);
  }
}
function setHTML(el, html) { if (el.dataset.html !== html) { el.innerHTML = html; el.dataset.html = html; } }
let current = null;
const edits = {};
const selected = new Map();  // "pid:n" → tray item

async function loadProject(id) {
  let p;
  try { p = await api(`/api/projects/${id}`); } catch { location.hash = "#/videos"; return null; }
  keepPlace(() => drawProject(p));
  return p;
}

const SRC = { pasted: "your transcript", youtube: "YouTube's captions", "youtube-auto": "YouTube's automatic captions",
              speech: "speech recognition" };
function drawProject(p) {
  current = p;
  const run = RUNNING.includes(p.status), isTop = p.source.kind === "top";
  $("#p-title").textContent = p.title;
  document.title = run && p.progress ? `${Math.round(p.progress * 100)}% · ${p.title} · ClipDistrict` : `${p.title} · ClipDistrict`;
  const info = p.info || {}, media = p.media || {};
  const bits = [];
  if (p.source.kind === "upload") bits.push(esc(p.source.filename));
  if (info.uploader) bits.push(esc(info.uploader));
  if (media.duration) bits.push(fmt(media.duration) + (info.offset ? ` (from ${fmt(info.offset)})` : ""));
  if (!isTop && (p.status === "done" || p.status === "failed"))
    bits.push(`Captions: ${p.caption_source ? esc(SRC[p.caption_source] || p.caption_source) : "none found"} (<a href="#" data-act="fix">fix</a>)`);
  if (p.expires_at) bits.push(`Deletes itself ${new Date(p.expires_at * 1000).toLocaleDateString(undefined, { weekday: "short", month: "short", day: "numeric" })}`);
  setHTML($("#p-sub"), bits.join(" · "));
  if (isTop) $("#p-sub").textContent = `Top ${(p.items || []).length} · ${p.output ? fmt(p.output.duration) : "being made"}`;

  $("#p-status").classList.toggle("hidden", p.status === "done");
  $("#p-msg").textContent = p.status === "failed" ? "Couldn't finish" : p.message;
  $("#p-pct").textContent = run && p.progress ? `${Math.round(p.progress * 100)}%` : "";
  $("#p-bar").style.width = `${Math.round((p.status === "failed" ? 0 : p.progress) * 100)}%`;
  const orig = p.source.kind === "url" ? (info.webpage_url || p.source.url) : "";
  $("#p-orig").classList.toggle("hidden", !orig);
  if (orig) $("#p-orig").href = orig;
  $("#p-retry").disabled = run || isTop; $("#p-retry").classList.toggle("hidden", isTop);
  $("#p-delete").disabled = run && p.status !== "queued";

  const notes = (p.notes || []).filter((n) => !/^Captions come from /.test(n)).map((n) => `<div class="note">${esc(n)}</div>`);
  if (p.status === "failed") notes.unshift(`<div class="note err">${esc(p.error || p.message)}</div>`);
  setHTML($("#p-notes"), notes.join(""));
  $("#p-tr").classList.toggle("hidden", isTop);
  $("#p-tr-src").textContent = p.status === "done" || p.status === "failed" ? `now from ${SRC[p.caption_source] || "nowhere: none found yet"}` : "";
  if (!p.caption_source && p.status === "done" && !$("#p-tr").dataset.opened) { $("#p-tr").open = true; $("#p-tr").dataset.opened = "1"; }
  $("#p-tr-remove").classList.toggle("hidden", !p.has_pasted_transcript);
  $("#p-tr-use").disabled = run;
  $("#top-out").classList.toggle("hidden", !isTop);
  if (isTop) {
    $("#p-zip").classList.toggle("hidden", !p.output);
    if (p.output) $("#p-zip").href = `/api/projects/${p.id}/clips/top.mp4?download=1`;
    $("#p-zip").textContent = "Download"; $("#p-kit").classList.add("hidden"); $("#p-kitbox").classList.add("hidden");
    $("#p-select").classList.add("hidden");
    renderTopOut(p);
    $("#p-summary").textContent = ""; $("#clips").innerHTML = "";
    return p;
  }
  const clips = p.clips || [], made = clips.filter((c) => c.file).length;
  $("#p-zip").textContent = "Download all";
  $("#p-zip").classList.toggle("hidden", !made);
  $("#p-zip").href = `/api/projects/${p.id}/zip`;
  const mode = p.settings.mode || "moments";
  const noun = mode === "series" ? "parts" : mode === "marathon" ? "long clips" : "clips";
  const order = mode === "series" ? "in story order" : "best first";
  $("#p-summary").textContent = clips.length
    ? (made < clips.length ? `Found ${clips.length} ${mode === "moments" ? "moments" : noun}, ${order}. Made ${made} of ${clips.length} so far.`
                           : `${clips.length} ${noun}, ${order}.`) : "";
  $("#p-select").classList.toggle("hidden", !made);
  $("#p-kit").classList.toggle("hidden", !made);
  $("#p-kitbox").classList.toggle("hidden", !made);
  if (made && ($("#p-kitbox").dataset.pid !== p.id || $("#p-kitbox").dataset.made !== String(made))) loadKit(p, made);
  renderClips(p);
  return p;
}
$("#p-sub").addEventListener("click", (e) => {
  if (e.target.dataset.act !== "fix") return;
  e.preventDefault(); $("#p-tr").open = true; $("#p-tr").scrollIntoView({ behavior: "smooth", block: "start" }); $("#p-tr-text").focus();
});

const thumbOf = (p, c) => c.file ? `/api/projects/${p.id}/clips/${c.file.replace(".mp4", ".jpg")}?v=${c.version}` : "";
function renderClips(p) {
  const box = $("#clips"), tpl = $("#clip-tpl");
  const vertical = p.settings.format === "vertical";
  // Remove cards that are out of date FIRST. (Removing them last left them in the way, so every card below got
  // moved, and moving a card takes the cursor out of its text boxes and stops its video.)
  const keys = new Set((p.clips || []).map((c) => `${c.n}-${c.version || "pending"}`));
  [...box.children].forEach((el) => { if (!keys.has(el.dataset.key)) el.remove(); });
  const have = new Map([...box.children].map((el) => [el.dataset.key, el]));
  (p.clips || []).forEach((c, idx) => {
    const key = `${c.n}-${c.version || "pending"}`;
    // Only move a card if it's out of place: moving it would take the cursor out of any box you're typing in.
    const place = (node) => { const at = box.children[idx]; if (at !== node) box.insertBefore(node, at || null); };
    if (have.has(key)) { place(have.get(key)); return; }
    const el = tpl.content.firstElementChild.cloneNode(true);
    el.dataset.key = key;
    const v = $("video", el);
    if (c.file) {
      v.src = `/api/projects/${p.id}/clips/${c.file}?v=${c.version}`;
      v.poster = thumbOf(p, c);
      $(".dl", el).href = `/api/projects/${p.id}/clips/${c.file}?download=1`;
    } else { el.classList.add("is-pending"); $(".tools", el).classList.add("hidden"); $(".pick", el).remove(); }
    if (!vertical) el.classList.add("landscape");
    $(".rank", el).textContent = clipLabel(c, idx);
    $(".score", el).textContent = `Score ${c.score}`;
    $(".quote", el).textContent = c.quote ? `“${c.quote}”` : "";
    $(".reasons", el).innerHTML = (c.reasons || []).map((r) => `<li>${esc(r)}</li>`).join("");
    const off = c.offset || 0, url = (p.info || {}).webpage_url;
    const at = `${fmt(c.start + off)} – ${fmt(c.end + off)} in the original`;
    $(".when", el).innerHTML = url && /youtu/.test(url)
      ? `<a href="${esc(url)}${url.includes("?") ? "&" : "?"}t=${Math.floor(c.start + off)}s" target="_blank" rel="noopener">${at}</a>` : at;
    toggler($(".score", el), $(".why", el));
    setupPost(el, c.posts, p.settings.platform);
    setupEdit(el, p, c);
    setupVotes(el, p, c);
    const sel = $(".sel", el);
    if (sel) {
      const k = `${p.id}:${c.n}`;
      sel.checked = selected.has(k); el.classList.toggle("selected", sel.checked);
      sel.addEventListener("change", () => {
        if (sel.checked) selected.set(k, { kind: "clip", project: p.id, n: c.n, label: defaultLabel(c), src: p.title, thumb: thumbOf(p, c),
                                          dl: `/api/projects/${p.id}/clips/${c.file}?download=1` });
        else selected.delete(k);
        el.classList.toggle("selected", sel.checked); drawSelBar();
      });
    }
    place(el);
  });
}
// A button that shows and hides a panel.
function toggler(btn, panel, after) {
  btn.addEventListener("click", () => {
    const open = panel.classList.toggle("hidden") === false;
    btn.setAttribute("aria-expanded", open);
    after?.(open);
  });
}

// "#1 · 34s", "Part 2 · 1:12" or "Final Part · 1:05"; long clips show m:ss.
function clipLabel(c, idx) {
  const len = c.duration >= 60 ? fmt(c.duration) : `${Math.round(c.duration)}s`;
  if (c.part) return `${c.part === c.parts ? "Final Part" : `Part ${c.part}`} · ${len}`;
  return `#${idx + 1} · ${len}`;
}

function setupVotes(el, p, c) {
  const votes = $$(".vote", el);
  const markVote = (v) => votes.forEach((b) => { b.classList.toggle("on", +b.dataset.v === v); b.setAttribute("aria-pressed", +b.dataset.v === v); });
  markVote(c.vote || 0);
  votes.forEach((b) => b.addEventListener("click", async () => {
    const v = (c.vote || 0) === +b.dataset.v ? 0 : +b.dataset.v;
    try {
      const r = await api(`/api/projects/${p.id}/clips/${c.n}/feedback`, { method: "POST", body: JSON.stringify({ vote: v }) });
      c.vote = v; markVote(v);
      $(".rate-msg", el).textContent = r.active ? `Learning from your ${r.ratings} ratings.` : `Thanks! Learning starts after ${3 - r.ratings} more.`;
    } catch (err) { toast(err.message, true); }
  }));
}

function setupEdit(el, p, c) {
  const box = $(".edit", el), st = c.style || {}, off = c.offset || 0;
  const reset = () => {
    edits[c.n] = { start: c.start, end: c.end };
    $(".e-headline", el).value = st.headline ?? "";
    $(".e-hstyle", el).value = st.headline_style || "pop";
    $(".e-cstyle", el).value = st.caption_style || p.settings.caption_style || "highlight";
    $(".e-captions", el).checked = st.captions ?? true;
    $(".e-zoom", el).checked = st.zoom ?? true;
    $(".e-cut", el).checked = !!(st.cut_pauses ?? false);
    $(".e-cold", el).checked = !!st.cold_open;
    $(".e-words", el).value = words;
    show();
  };
  const show = () => { $(".adj-start", el).textContent = fmt(edits[c.n].start + off); $(".adj-end", el).textContent = fmt(edits[c.n].end + off); };
  const words = c.caption_text || "";
  if (!words) $(".e-words", el).placeholder = "No speech was recognised in this clip.";
  reset();
  toggler($(".edit-toggle", el), box);
  $$(".etabs button", el).forEach((b) => b.addEventListener("click", () => {
    $$(".etabs button", el).forEach((x) => { x.classList.toggle("active", x === b); x.setAttribute("aria-selected", x === b); });
    $$(".epane", el).forEach((x) => x.classList.toggle("hidden", x.dataset.t !== b.dataset.t));
  }));
  $$("[data-d]", el).forEach((b) => b.addEventListener("click", () => {
    const [k, d] = b.dataset.d.split(":");
    const e = edits[c.n], max = (p.media || {}).duration || 1e9;
    e[k] = Math.min(max, Math.max(0, e[k] + +d));
    if (e.end - e.start < 3) e[k] = k === "start" ? e.end - 3 : e.start + 3;
    show();
  }));
  $(".heads", el).innerHTML = ((c.posts || {}).headlines || []).map((h, i) =>
    `<button type="button" data-i="${i}" title="Use this headline">${esc(h.replace(/\*/g, ""))}</button>`).join("");
  $$(".heads button", el).forEach((b) => b.addEventListener("click", () => { $(".e-headline", el).value = c.posts.headlines[+b.dataset.i]; }));
  $(".e-cancel", el).addEventListener("click", () => { reset(); box.classList.add("hidden"); $(".edit-toggle", el).setAttribute("aria-expanded", false); });
  // One save for both tabs: trim and text & look go in the same request, so nothing you changed is lost.
  $(".e-apply", el).addEventListener("click", async (ev) => {
    ev.target.disabled = true;
    const e = edits[c.n], trimmed = Math.abs(e.start - c.start) > 0.01 || Math.abs(e.end - c.end) > 0.01;
    const body = { ...(trimmed ? e : {}), style: { headline: $(".e-headline", el).value, headline_style: $(".e-hstyle", el).value,
      caption_style: $(".e-cstyle", el).value, captions: $(".e-captions", el).checked,
      zoom: $(".e-zoom", el).checked, cold_open: $(".e-cold", el).checked,
      // Long clips use gentle pause cuts; keep them gentle unless you switch cuts off.
      cut_pauses: $(".e-cut", el).checked ? (st.cut_pauses === "gentle" ? "gentle" : true) : false } };
    const nw = $(".e-words", el).value.trim();
    if (words && nw && nw !== words) body.caption_text = nw;
    try { await api(`/api/projects/${p.id}/clips/${c.n}/adjust`, { method: "POST", body: JSON.stringify(body) }); toast("Remaking the clip…"); poll(); }
    catch (err) { toast(err.message, true); ev.target.disabled = false; }
  });
}

function renderTopOut(p) {
  const box = $("#top-out");
  const key = p.output ? `v${p.output.version}` : "pending";
  if (box.dataset.key === key && box.dataset.pid === p.id) return;
  box.dataset.key = key; box.dataset.pid = p.id;
  const labels = (p.items || []).map((it, i) => `<li><b class="rank">#${i + 1}</b> ${esc(it.label || "")}</li>`).join("");
  if (!p.output) {
    box.innerHTML = `<div class="clip is-pending"><div class="pending"><div class="spinner"></div><span>Making your Top ${(p.items || []).length}…</span></div></div>
      <div class="card"><h2>Ranking</h2><ol class="reasons" style="list-style:none;padding:0">${labels}</ol></div>`;
    return;
  }
  const o = p.output;
  box.innerHTML = `<video controls playsinline preload="metadata" src="/api/projects/${p.id}/clips/top.mp4?v=${o.version}"
      poster="/api/projects/${p.id}/thumb.jpg?v=${o.version}"></video>
    <div class="card"><h2>Ranking</h2>
      <ol class="reasons" style="list-style:none;padding:0;display:grid;gap:6px">${labels}</ol>
      <div class="row" style="margin-top:16px"><a class="btn" href="#/top">Make another</a></div>
      <div class="post"><div class="post-tabs"><button data-p="youtube" class="active">YT title</button><button data-p="description">YT description</button><button data-p="tiktok">TikTok</button><button data-p="instagram">Instagram</button></div>
      <textarea class="post-text" rows="5" spellcheck="false" aria-label="Post text"></textarea>
      <div class="row between"><button class="btn small post-next">Another idea</button><span class="cat hint"></span><button class="btn small post-copy">Copy</button></div></div></div>`;
  setupPost(box, o.posts);
}

function setupPost(el, posts, platform) {
  const box = $(".post", el), tog = $(".post-toggle", el);
  if (!posts) { box.classList.add("hidden"); tog?.classList.add("hidden"); return; }
  if (tog) toggler(tog, box);
  const text = $(".post-text", el), state = { p: platform === "tiktok" ? "tiktok" : "youtube", i: 0 };
  $$("[data-p]", box).forEach((x) => x.classList.toggle("active", x.dataset.p === state.p));
  $(".cat", el).textContent = `${posts.emoji || ""} ${posts.category || ""}`.trim();
  const show = () => { const list = posts[state.p] || []; text.value = list[state.i % Math.max(1, list.length)] || "";
    $(".post-next", el).disabled = list.length < 2; };
  $$("[data-p]", box).forEach((b) => b.addEventListener("click", () => {
    $$("[data-p]", box).forEach((x) => { x.classList.toggle("active", x === b); x.setAttribute("aria-selected", x === b); });
    state.p = b.dataset.p; state.i = 0; show();
  }));
  $(".post-next", el).addEventListener("click", () => { state.i++; show(); });
  $(".post-copy", el).addEventListener("click", async (ev) => {
    try { await navigator.clipboard.writeText(text.value); } catch { text.select(); document.execCommand("copy"); }
    ev.target.textContent = "Copied!"; setTimeout(() => (ev.target.textContent = "Copy"), 1200);
  });
  show();
}

/* Select clips → download them or put them in a Top list. */
$("#p-select").addEventListener("click", () => {
  const on = $("#clips").classList.toggle("selecting");
  $("#p-select").setAttribute("aria-pressed", on); $("#p-select").textContent = on ? "Done selecting" : "Select";
  if (!on) clearSelection();
});
function drawSelBar() {
  const n = selected.size;
  $("#selbar").classList.toggle("hidden", !n);
  $("#sel-count").textContent = `${n} selected`;
}
function clearSelection() {
  selected.clear(); $$("#clips .sel").forEach((s) => (s.checked = false));
  $$("#clips .clip.selected").forEach((c) => c.classList.remove("selected")); drawSelBar();
}
$("#sel-clear").addEventListener("click", clearSelection);
$("#sel-dl").addEventListener("click", () => {
  [...selected.values()].forEach((it, i) => setTimeout(() => {
    const a = document.createElement("a"); a.href = it.dl; a.download = ""; document.body.appendChild(a); a.click(); a.remove();
  }, i * 700));
  toast(`Downloading ${selected.size} clip${selected.size > 1 ? "s" : ""}…`);
});
$("#sel-top").addEventListener("click", () => {
  let added = 0;
  [...selected.values()].forEach((it) => { const { dl, ...item } = it; if (addToTray(item)) added++; });
  clearSelection(); $("#clips").classList.remove("selecting"); $("#p-select").textContent = "Select";
  location.hash = "#/top";
  if (added) toast(`Added ${added} to your Top list.`);
});

$("#p-kit").addEventListener("click", () => {
  const k = $("#p-kitbox"); k.open = true; k.scrollIntoView({ behavior: "smooth", block: "start" });
});
// "Vertical framing" only matters for vertical clips.
const syncLayout = () => $("#o-layout-l").classList.toggle("hidden", $("#o-format").value !== "vertical");
$("#o-format").addEventListener("change", syncLayout);
/* ⋯ menu */
toggler($("#p-more"), $("#p-menu"));
const closeMenu = () => { $("#p-menu").classList.add("hidden"); $("#p-more").setAttribute("aria-expanded", false); };
document.addEventListener("keydown", (e) => { if (e.key === "Escape" && !$("#p-menu").classList.contains("hidden")) { closeMenu(); $("#p-more").focus(); } });
document.addEventListener("click", (e) => {
  if (!e.target.closest(".menu")) { $("#p-menu").classList.add("hidden"); $("#p-more").setAttribute("aria-expanded", false); }
});
$("#p-retry").addEventListener("click", async () => {
  $("#p-menu").classList.add("hidden");
  if (!(await confirmBox("Find clips in this video again? Its current clips will be replaced.", "Find again"))) return;
  try { await api(`/api/projects/${current.id}/retry`, { method: "POST" }); poll(); } catch (e) { toast(e.message, true); }
});
$("#p-delete").addEventListener("click", async () => {
  $("#p-menu").classList.add("hidden");
  if (!(await confirmBox("Delete this video and all its clips from your computer?", "Delete", true))) return;
  try { await api(`/api/projects/${current.id}`, { method: "DELETE" }); toast("Deleted."); location.hash = "#/videos"; } catch (e) { toast(e.message, true); }
});
$("#p-tr-use").addEventListener("click", async (ev) => {
  const text = $("#p-tr-text").value.trim(), msg = $("#p-tr-msg");
  if (!text) { msg.textContent = "Paste the transcript first."; return; }
  ev.target.disabled = true;
  try {
    const r = await api(`/api/projects/${current.id}/transcript`, { method: "POST", body: JSON.stringify({ text }) });
    msg.textContent = `Got ${r.lines} lines (${fmt(r.first)} – ${fmt(r.last)}). Making the clips again with captions…`;
    $("#p-tr-text").value = ""; poll();
  } catch (e) { msg.textContent = e.message; ev.target.disabled = false; }
});
$("#p-tr-remove").addEventListener("click", async () => {
  if (!(await confirmBox("Stop using your pasted transcript? Use “Find clips again” afterwards to remake the clips.", "Stop using it"))) return;
  try { await api(`/api/projects/${current.id}/transcript`, { method: "DELETE" }); poll(); } catch (e) { toast(e.message, true); }
});

/* ---------- posting kit ---------- */
async function loadKit(p, made) {
  const box = $("#p-kitbox");
  const fresh = box.dataset.pid !== p.id;
  box.dataset.pid = p.id; box.dataset.made = String(made);
  if (fresh) { box.open = false; $("#k-msg").textContent = ""; }
  // Don't overwrite what you're typing, or text you've changed but not saved.
  if (!fresh && (box.contains(document.activeElement) || box.dataset.dirty)) return;
  let k;
  try { k = await api(`/api/projects/${p.id}/kit`); } catch { return; }
  $("#k-title").value = k.title || ""; $("#k-desc").value = k.description || ""; $("#k-cap").value = k.caption || "";
  delete box.dataset.dirty;
  $("#k-reset").classList.toggle("hidden", !k.custom);
  $("#k-dl").href = `/api/projects/${p.id}/kit.zip`;
  $("#k-preview").innerHTML = (k.clips || []).map((c) =>
    `<div class="kp"><b>${esc(c.file)}</b> · ${esc(c.when || "")}<br>${esc(c.title)}</div>`).join("");
}
["#k-title", "#k-desc", "#k-cap"].forEach((id) => $(id).addEventListener("input", () => {
  $("#p-kitbox").dataset.dirty = "1"; $("#k-msg").textContent = "Not saved yet";
}));
$("#k-save").addEventListener("click", async (ev) => {
  ev.target.disabled = true;
  try {
    await api(`/api/projects/${current.id}/kit`, { method: "PUT", body: JSON.stringify(
      { title: $("#k-title").value, description: $("#k-desc").value, caption: $("#k-cap").value }) });
    delete $("#p-kitbox").dataset.dirty; $("#k-msg").textContent = "Saved. Every clip in the kit uses it.";
    $("#p-kitbox").dataset.made = ""; await loadKit(current, current.clips.filter((c) => c.file).length);
  } catch (e) { $("#k-msg").textContent = e.message; }
  finally { ev.target.disabled = false; }
});
$("#k-reset").addEventListener("click", async () => {
  try {
    await api(`/api/projects/${current.id}/kit`, { method: "DELETE" });
    delete $("#p-kitbox").dataset.dirty; $("#k-msg").textContent = "Back to the automatic text.";
    $("#p-kitbox").dataset.made = ""; await loadKit(current, current.clips.filter((c) => c.file).length);
  } catch (e) { $("#k-msg").textContent = e.message; }
});

/* ---------- several links ---------- */
async function loadBatch(bid) {
  let b;
  try { b = await api(`/api/batch/${bid}`); } catch { location.hash = "#/videos"; return null; }
  let out;
  keepPlace(() => { out = drawBatch(bid, b); });
  return out;
}
function drawBatch(bid, b) {
  const ps = b.projects, n = ps.length;
  const done = ps.filter((p) => p.status === "done").length, failed = ps.filter((p) => p.status === "failed").length;
  const ready = ps.reduce((t, p) => t + (p.clips || []).filter((c) => c.file).length, 0);
  const running = ps.some((p) => RUNNING.includes(p.status));
  $("#b-title").textContent = `${n} links`;
  const st0 = ps[0].settings, MODE = { moments: "", marathon: "Long clips · ", series: "Part series · " };
  $("#b-sub").textContent = `${st0.platform === "tiktok" ? "TikTok · " : "YouTube Shorts · "}${MODE[st0.mode || "moments"]}` +
    `${st0.fast ? "Fast download · " : ""}` + (st0.mode === "series" ? "one series per link" : `${st0.clips} clips per link`);
  $("#b-kit").href = `/api/batch/${bid}/kit.zip`;
  $("#b-kit").classList.toggle("hidden", !ready);
  $("#b-msg").textContent = running ? `Working: ${done} of ${n} videos done · ${ready} clips ready`
    : `${ready} clips ready from ${done} of ${n} videos` + (failed ? ` · ${failed} failed (open it to see why)` : "");
  const pct = running ? Math.min(0.99, ps.reduce((t, p) => t + (p.status === "done" || p.status === "failed" ? 1 : p.progress * 0.9), 0) / n) : 1;
  $("#b-bar").style.width = `${Math.round(pct * 100)}%`;
  $("#b-pct").textContent = running ? `${Math.round(pct * 100)}%` : "";
  $("#b-status").classList.toggle("hidden", !running && !failed);
  document.title = running ? `${Math.round(pct * 100)}% · ${n} links · ClipDistrict` : `${n} links · ClipDistrict`;
  $("#b-zip").href = `/api/batch/${bid}/zip`;
  $("#b-zip").classList.toggle("hidden", !ready);
  const list = $("#b-list");
  ps.forEach((p, i) => {
    let card = list.querySelector(`[data-id="${p.id}"]`);
    if (!card) {
      card = document.createElement("div");
      card.className = "card bproj"; card.dataset.id = p.id;
      card.innerHTML = `<div class="bhead"><div class="thumb"></div><div style="min-width:0"><div class="t"></div>
        <div class="row small dim"><span class="badge"></span><span class="msg"></span></div>
        <div class="bar"><div></div></div></div><a class="btn small" href="#/p/${p.id}">Open &amp; edit →</a></div>
        <div class="bclips"></div>`;
      list.appendChild(card);
    }
    const run = RUNNING.includes(p.status);
    if (p.thumb) $(".thumb", card).style.backgroundImage = `url('${p.thumb}')`;
    $(".t", card).textContent = `${i + 1}. ${p.title}`;
    $(".t", card).title = p.title;
    $(".msg", card).textContent = p.status === "done" ? `${p.clips.length} clips` : p.status === "failed" ? (p.error || p.message) : p.message;
    const badge = $(".badge", card);
    badge.className = `badge ${p.status === "done" ? "done" : p.status === "failed" ? "failed" : "run"}`;
    badge.textContent = STATUS_LABEL[p.status] || "Working";
    $(".bar", card).classList.toggle("hidden", !run);
    $(".bar > div", card).style.width = `${Math.round(p.progress * 100)}%`;
    const box = $(".bclips", card), vertical = p.settings.format === "vertical";
    (p.clips || []).forEach((c, idx) => {
      const key = `${c.n}-${c.version || "pending"}`;
      const tile = box.querySelector(`[data-n="${c.n}"]`);
      if (tile && tile.dataset.key === key) return;
      const fresh = document.createElement("div");
      fresh.className = "btile" + (vertical ? "" : " landscape"); fresh.dataset.n = c.n; fresh.dataset.key = key;
      const src = c.file ? `/api/projects/${p.id}/clips/${c.file}` : "";
      fresh.innerHTML = (c.file
        ? `<video controls preload="none" playsinline src="${src}?v=${c.version}" poster="${src.replace(".mp4", ".jpg")}?v=${c.version}"></video>`
        : `<div class="wait"><div><div class="spinner"></div>Making this clip…</div></div>`) +
        `<div class="tb"><div class="row between"><b>${esc(clipLabel(c, idx))}</b><span class="dim">Score ${c.score}</span></div>
         ${c.quote ? `<div class="q">“${esc(c.quote)}”</div>` : ""}
         ${c.file ? `<a class="btn small primary" href="${src}?download=1">Download</a>` : ""}</div>`;
      if (tile) tile.replaceWith(fresh); else box.appendChild(fresh);
    });
  });
  return { running };
}

/* ---------- Top lists ---------- */
const TRAY_KEY = "clipdistrict.top";
const tray = () => { try { return JSON.parse(localStorage.getItem(TRAY_KEY)) || []; } catch { return []; } };
const saveTray = (t) => { localStorage.setItem(TRAY_KEY, JSON.stringify(t.slice(0, 15))); updateTrayCount(); };
const inTray = (pid, n) => tray().some((x) => x.kind === "clip" && x.project === pid && x.n === n);
function addToTray(item) {
  const t = tray();
  if (item.kind === "clip" && t.some((x) => x.kind === "clip" && x.project === item.project && x.n === item.n)) return false;
  if (t.length >= 15) { toast("A Top list can have up to 15 moments.", true); return false; }
  t.push(item); saveTray(t); return true;
}
function updateTrayCount() { const n = tray().length; $("#tray-count").textContent = n ? n : ""; }
// The label starts as the clip's quote, cut at a word boundary to fit (40 characters).
function defaultLabel(c) {
  const q = (c.quote || "").replace(/[“”"]/g, "").trim() || (c.posts || {}).category || "";
  if (q.length <= 40) return q;
  const cut = q.slice(0, 40), sp = cut.lastIndexOf(" ");
  return (sp > 20 ? cut.slice(0, sp) : cut).replace(/[,.;:!?-]+$/, "") + "…";
}
function syncTitleNumber() {
  const n = tray().length, t = $("#t-title");
  if (n >= 1 && /top\s*\d+/i.test(t.value)) t.value = t.value.replace(/top\s*\d+/i, `Top ${n}`);
  $("#t-order").options[0].text = `Countdown: best one last (#${Math.max(n, 2)} → #1)`;
}
function renderTop() {
  const t = tray(), ol = $("#t-items");
  $("#t-empty").classList.toggle("hidden", t.length > 0);
  $("#t-count").textContent = t.length ? `${t.length} · #1 is the best` : "";
  $("#t-make").disabled = t.length < 2;
  $("#t-make").textContent = t.length < 2 ? "Add at least 2 moments" : `Make my Top ${t.length}`;
  syncTitleNumber(); topStyleSummary();
  ol.innerHTML = t.map((it, i) => `<li class="titem" data-i="${i}">
      <span class="num">#${i + 1}</span>
      <div class="tt" style="${it.thumb ? `background-image:url('${esc(it.thumb)}')` : ""}"></div>
      <div class="meta"><span class="src">${esc(it.src || "")}</span>
        <input class="lab" maxlength="40" aria-label="Label for #${i + 1}" placeholder="Label shown in the list" value="${esc(it.label || "")}"></div>
      <div class="ctl"><button data-a="up" title="Move up" aria-label="Move up">↑</button><button data-a="down" title="Move down" aria-label="Move down">↓</button><button data-a="rm" title="Remove" aria-label="Remove">✕</button></div>
    </li>`).join("");
  $$(".titem", ol).forEach((li) => {
    const i = +li.dataset.i;
    $(".lab", li).addEventListener("input", (e) => { const x = tray(); x[i].label = e.target.value; saveTray(x); });
    $$("[data-a]", li).forEach((b) => b.addEventListener("click", () => {
      const x = tray(), a = b.dataset.a;
      if (a === "rm") x.splice(i, 1);
      else { const j = a === "up" ? i - 1 : i + 1; if (j < 0 || j >= x.length) return; [x[i], x[j]] = [x[j], x[i]]; }
      saveTray(x); renderTop(); renderPool();
    }));
  });
}
function topStyleSummary() {
  const opt = (id) => $(id).selectedOptions[0]?.text.split(":")[0].split(" (")[0] || "";
  $("#t-style-sum").textContent = [opt("#t-order"), `${$("#t-secs").value} s each`, $("#t-captions").checked ? opt("#t-style") : "No captions"].join(" · ");
}
["#t-order", "#t-secs", "#t-style", "#t-captions"].forEach((id) => $(id).addEventListener("change", topStyleSummary));

let poolCache = [];
async function loadPool() { try { poolCache = await api("/api/clips"); } catch { poolCache = []; } renderPool(); }
function renderPool() {
  const el = $("#t-pool");
  if (!poolCache.length) { el.innerHTML = `<p class="empty">No finished clips yet. Get clips from a video first, or upload videos.</p>`; return; }
  el.innerHTML = poolCache.map((c, i) => {
    const added = inTray(c.project, c.n);
    return `<div class="pitem ${added ? "added" : ""}"><div class="tt" style="background-image:url('${esc(c.thumb)}')"></div>
      <div style="min-width:0"><div class="q">${esc(c.quote ? `“${c.quote}”` : c.category || "")}</div>
      <div class="src">${Math.round(c.duration)}s · score ${c.score} · ${esc(c.project_title)}</div></div>
      <button class="btn small" data-i="${i}" ${added ? "disabled" : ""} aria-label="${added ? "Added" : "Add to list"}">${added ? "✓" : "+ Add"}</button></div>`;
  }).join("");
  $$("button[data-i]", el).forEach((b) => b.addEventListener("click", () => {
    const c = poolCache[+b.dataset.i];
    addToTray({ kind: "clip", project: c.project, n: c.n, label: defaultLabel(c), src: c.project_title, thumb: c.thumb });
    renderTop(); renderPool();
  }));
}
$("#t-files").addEventListener("change", async (e) => {
  const files = [...e.target.files]; e.target.value = "";
  for (const [k, f] of files.entries()) {
    $("#t-upmsg").textContent = `Uploading ${k + 1} of ${files.length}: ${f.name}`;
    const fd = new FormData(); fd.append("file", f);
    try {
      const r = await api("/api/top/files", { method: "POST", body: fd });
      addToTray({ kind: "file", id: r.id, label: f.name.replace(/\.[^.]+$/, "").slice(0, 40), src: `${f.name} · ${fmt(r.duration)}`, thumb: r.thumb });
      renderTop();
    } catch (err) { toast(`${f.name}: ${err.message}`, true); }
  }
  $("#t-upmsg").textContent = "";
});
$("#t-make").addEventListener("click", async (ev) => {
  const err = $("#t-error"); err.classList.add("hidden");
  const items = tray().map((it) => it.kind === "clip" ? { kind: "clip", project: it.project, n: it.n, label: it.label || "" }
                                                    : { kind: "file", id: it.id, label: it.label || "" });
  const v = (id) => $(id).value;
  const body = { title: v("#t-title"), subtitle: v("#t-sub"), order: v("#t-order"), max_seconds: +v("#t-secs"),
    captions: $("#t-captions").checked, caption_style: v("#t-style"), layout: v("#t-layout"),
    zoom: $("#t-zoom").checked, cut_pauses: $("#t-cut").checked, items };
  ev.target.disabled = true;
  try { const p = await api("/api/top", { method: "POST", body: JSON.stringify(body) }); saveTray([]); location.hash = `#/p/${p.id}`; }
  catch (e) { err.textContent = e.message; err.classList.remove("hidden"); }
  finally { ev.target.disabled = tray().length < 2; }
});

/* ---------- Settings ---------- */
function storageLine(r) {
  const u = r.usage, s = r.settings;
  return `Using ${size(u.total)}` + (s.max_gb ? ` of ${s.max_gb} GB` : "") + ` · ${size(u.free)} free on this computer · ` +
    (s.enabled ? "auto clean-up on" : "auto clean-up off");
}
function drawStorage(r) {
  const s = r.settings;
  $("#st-line").textContent = storageLine(r);
  if (document.activeElement?.closest("#storage") == null) {
    $("#st-on").checked = s.enabled; $("#st-keep").value = String(s.keep_downloads_h);
    $("#st-days").value = String(s.delete_after_days); $("#st-max").value = String(s.max_gb);
  }
  ["#st-keep", "#st-days", "#st-max"].forEach((id) => ($(id).disabled = !s.enabled));
  const l = r.last || {};
  if (l.freed && !$("#st-msg").dataset.busy) $("#st-msg").textContent = `Last clean-up freed ${size(l.freed)} (${ago(l.at)}).`;
}
let storageAt = 0, storageLast = null;
async function loadStorage(force) {
  if (!force && Date.now() - storageAt < 20000) return storageLast;  // measuring the folder isn't free
  storageAt = Date.now();
  try { storageLast = await api("/api/storage"); drawStorage(storageLast); } catch { /* ignore */ }
  return storageLast;
}
["#st-on", "#st-keep", "#st-days", "#st-max"].forEach((id) => $(id).addEventListener("change", async () => {
  try {
    storageAt = Date.now();
    drawStorage(storageLast = await api("/api/storage", { method: "PUT", body: JSON.stringify({ enabled: $("#st-on").checked,
      keep_downloads_h: +$("#st-keep").value, delete_after_days: +$("#st-days").value, max_gb: +$("#st-max").value }) }));
    $("#st-msg").textContent = "Saved.";
  } catch (e) { $("#st-msg").textContent = e.message; }
}));
$("#st-clean").addEventListener("click", async (ev) => {
  ev.target.disabled = true; $("#st-msg").dataset.busy = "1"; $("#st-msg").textContent = "Cleaning up…";
  try {
    const r = await api("/api/storage/clean", { method: "POST" });
    const x = r.result;
    $("#st-msg").textContent = x.freed ? `Freed ${size(x.freed)}` + (x.removed_videos ? ` · removed ${x.removed_videos} old video(s)` : "") +
      (x.removed_downloads ? ` · removed ${x.removed_downloads} downloaded video file(s)` : "") : "Nothing to clean up right now.";
    drawStorage(storageLast = r);
  } catch (e) { $("#st-msg").textContent = e.message; }
  finally { ev.target.disabled = false; delete $("#st-msg").dataset.busy; }
});
async function loadLearning() {
  try {
    const l = await api("/api/learning");
    $("#learn-line").textContent = l.ratings
      ? `Learned from ${l.ratings} of your ratings (${l.likes} 👍, ${l.dislikes} 👎)${l.active ? "." : ". It starts using them after 3."}` : "No ratings yet.";
    $("#learn-reset").disabled = !l.ratings;
  } catch { /* ignore */ }
}
$("#learn-reset").addEventListener("click", async () => {
  if (!(await confirmBox("Forget all your 👍 / 👎 ratings? The clip picker goes back to its normal choices.", "Forget them", true))) return;
  try { await api("/api/learning", { method: "DELETE" }); toast("Ratings forgotten."); loadLearning(); } catch (e) { toast(e.message, true); }
});
$("#signout").addEventListener("click", async () => { await fetch("/api/logout", { method: "POST" }); location.replace("/login"); });
(async () => {  // Owner sign-in: only offer "Sign out" when the app is password-locked.
  try { const s = await api("/api/session"); $("#account").classList.toggle("hidden", !s.locked); } catch {}
})();

/* ---------- routing + polling ---------- */
function route() {
  const h = location.hash;
  let m;
  if ((m = h.match(/^#\/p\/([a-f0-9]{12})$/))) return { name: "project", id: m[1], nav: "videos" };
  if ((m = h.match(/^#\/b\/([a-f0-9]{12})$/))) return { name: "batch", id: m[1], nav: "videos" };
  if (h === "#/videos") return { name: "videos", nav: "videos" };
  if (h === "#/top") return { name: "top", nav: "top" };
  if (h === "#/settings") return { name: "settings", nav: "settings" };
  return { name: "new", nav: "new" };
}
const SECTIONS = { new: "#home", videos: "#videos", project: "#project", batch: "#batch", top: "#top", settings: "#settings" };
async function poll() {
  clearTimeout(pollTimer);
  const r = route();
  Object.entries(SECTIONS).forEach(([k, id]) => $(id).classList.toggle("hidden", k !== r.name));
  $$(".nav a").forEach((a) => { const on = a.dataset.nav === r.nav; a.classList.toggle("on", on); if (on) a.setAttribute("aria-current", "page"); else a.removeAttribute("aria-current"); });
  $("#selbar").classList.toggle("hidden", r.name !== "project" || !selected.size);
  updateTrayCount();
  if (r.name !== "project" && r.name !== "batch") document.title = "ClipDistrict";
  if (r.name === "top") { renderTop(); return; }
  if (r.name === "settings") { loadStorage(true); loadLearning(); return; }
  let busy = false;
  try {
    if (r.name === "project") { const p = await loadProject(r.id); busy = p && RUNNING.includes(p.status); }
    else if (r.name === "batch") { const b = await loadBatch(r.id); busy = !!b?.running; }
    else { const list = await (r.name === "videos" ? loadVideos() : loadHome()); busy = list.some((p) => RUNNING.includes(p.status)); }
  } catch { busy = true; }
  pollTimer = setTimeout(poll, busy ? 1500 : 8000);
}
window.addEventListener("hashchange", () => {
  $("#p-tr").dataset.opened = ""; $("#p-tr-msg").textContent = "";
  $("#clips").innerHTML = ""; $("#clips").classList.remove("selecting"); $("#p-select").textContent = "Select";
  selected.clear(); drawSelBar();
  $("#b-list").innerHTML = ""; $("#p-notes").dataset.html = ""; $("#p-sub").dataset.html = ""; $("#top-out").dataset.key = "";
  window.scrollTo(0, 0);
  if (location.hash === "#/top") loadPool();
  poll();
});

loadSettings(); updateMode(); headlinePreview(); moreSummary(); syncLayout();
if (location.hash === "#/top") loadPool();
poll();
