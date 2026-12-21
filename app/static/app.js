"use strict";
const $ = (s, el = document) => el.querySelector(s);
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

function settings() {
  const v = (id) => $(id).value.trim();
  return {
    clips: +v("#o-clips"), min_len: +v("#o-min"), max_len: +v("#o-max"), format: v("#o-format"),
    layout: v("#o-layout"), captions: v("#o-captions") === "1", caption_style: v("#o-style"), accuracy: v("#o-accuracy"),
    focus: v("#o-focus"), skip_intro: +v("#o-skip") || 0, headline: v("#o-headline"),
    headline_text: v("#o-headline-text") || null, zoom: v("#o-zoom") === "1", cut_pauses: v("#o-cut") === "1",
    range_start: v("#o-from") || null, range_end: v("#o-to") || null, fast: $("#o-fast").checked,
    platform: segValue("#o-platform"), mode: segValue("#o-mode"), parts: +v("#o-parts") || 0, part_len: v("#o-partlen"),
  };
}
const segValue = (id) => ($(`${id} button.on`) || $(`${id} button`)).dataset.v;
function showError(msg) { const e = $("#form-error"); e.textContent = msg || ""; e.classList.toggle("hidden", !msg); }

/* ---------- home ---------- */
// Live preview of the headline, drawn by the same code that puts it on the video.
let hbTimer = null;
function headlinePreview() {
  clearTimeout(hbTimer);
  hbTimer = setTimeout(() => {
    const text = $("#o-headline-text").value.trim(), look = $("#o-headline").value, img = $("#hb-img");
    const show = text && look !== "none";
    img.classList.toggle("on", !!show);
    $("#hb-preview span").textContent = !text ? "Preview: type a headline" : look === "none" ? "No headline" : "Preview";
    if (show) img.src = `/api/preview/headline.png?style=${look}&text=${encodeURIComponent(text)}`;
  }, 250);
}
$("#o-headline-text").addEventListener("input", headlinePreview);
$("#o-headline").addEventListener("change", headlinePreview);
headlinePreview();

document.querySelectorAll(".tab").forEach((b) => b.addEventListener("click", () => {
  document.querySelectorAll(".tab").forEach((x) => x.classList.toggle("active", x === b));
  $("#link-form").classList.toggle("hidden", b.dataset.tab !== "link");
  $("#file-form").classList.toggle("hidden", b.dataset.tab !== "file");
  showError("");
}));

/* Made for (YouTube / TikTok) and clip type (moments / marathon / series). */
const MODE_HINT = {
  moments: () => "Short clips of the best moments, ranked best first.",
  marathon: (pf) => `Longer clips (1–${pf === "tiktok" ? 4 : 3} min) that keep going through a whole funny stretch. ` +
    "They start right where the action starts, open with a 3-second preview of the best bit, and trim long pauses." +
    (pf === "youtube" ? " Capped at 3 minutes, YouTube's Shorts limit." : ""),
  series: (pf) => "One stretch of the stream cut into Part 1, Part 2 … Final Part. Each part ends just before something big " +
    `happens, and says where to find the next one ("${pf === "tiktok" ? "Part 2 on my page 👉" : "Part 2 in the next Short 👉"}").`,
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
  updateLinks();
}
["#o-platform", "#o-mode"].forEach((id) => $(id).querySelectorAll("button").forEach((b) => b.addEventListener("click", () => {
  $(id).querySelectorAll("button").forEach((x) => x.classList.toggle("on", x === b));
  updateMode();
})));

/* Up to 5 links at once. */
const MAX_LINKS = 5;
let fastTouched = false;
$("#o-fast").addEventListener("change", () => { fastTouched = true; updateLinks(); });
const linkInputs = () => [...document.querySelectorAll("#urls input.url")];
function updateLinks() {
  const n = linkInputs().length, filled = linkInputs().filter((i) => i.value.trim()).length;
  $("#add-link").classList.toggle("hidden", n >= MAX_LINKS);
  $("#go").textContent = filled > 1 ? `Get clips from ${filled} links` : "Get clips";
  const hint = $("#batch-hint");
  hint.classList.toggle("hidden", n < 2);
  const mode = segValue("#o-mode"), per = +$("#o-clips").value || (mode === "moments" ? 3 : 1);
  const what = mode === "series" ? "is cut into its own Part 1, 2, 3… series"
    : mode === "marathon" ? `gets ${per === 1 ? "its best marathon clip" : `its ${per} best marathon clips`}`
    : `gets its ${per} best clips`;
  hint.textContent = `Each link ${what}${mode === "series" ? "" : " (change it in Options → How many clips)"}. ` +
    `Two videos are worked on at a time${$("#o-fast").checked ? ", and Fast mode downloads only what the clips need" : ""}.`;
}
function addLink(value = "") {
  if (linkInputs().length >= MAX_LINKS) return null;
  const row = document.createElement("div");
  row.className = "row url-row";
  row.innerHTML = `<input class="url" type="url" placeholder="Another YouTube or Twitch link"><button type="button" class="btn rm" title="Remove this link">✕</button>`;
  const input = $("input", row);
  input.value = value;
  input.addEventListener("input", updateLinks);
  input.addEventListener("paste", pasteMany);
  $(".rm", row).addEventListener("click", () => { row.remove(); updateLinks(); });
  $("#urls").appendChild(row);
  if (!fastTouched) $("#o-fast").checked = true;  // several links: fast mode on, unless you've chosen
  updateLinks();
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
updateMode();

$("#link-form").addEventListener("submit", async (e) => {
  e.preventDefault(); showError("");
  const urls = linkInputs().map((i) => i.value.trim()).filter(Boolean);
  if (!urls.length) return;
  const btn = $("#go"); btn.disabled = true;
  try {
    if (urls.length > 1) {
      const b = await api("/api/batch", { method: "POST", body: JSON.stringify({ urls, settings: settings() }) });
      linkInputs().slice(1).forEach((i) => i.closest(".url-row").remove());
      $("#url").value = ""; updateLinks(); location.hash = `#/b/${b.id}`;
    } else {
      const p = await api("/api/projects", { method: "POST", body: JSON.stringify({ url: urls[0], settings: settings() }) });
      $("#url").value = ""; updateLinks(); location.hash = `#/p/${p.id}`;
    }
  } catch (err) { showError(err.message); } finally { btn.disabled = false; }
});

const drop = $("#drop"), fileInput = $("#file");
fileInput.addEventListener("change", () => pickFile(fileInput.files[0]));
["dragover", "dragenter"].forEach((ev) => drop.addEventListener(ev, (e) => { e.preventDefault(); drop.classList.add("over"); }));
["dragleave", "drop"].forEach((ev) => drop.addEventListener(ev, () => drop.classList.remove("over")));
drop.addEventListener("drop", (e) => { e.preventDefault(); if (e.dataTransfer.files[0]) pickFile(e.dataTransfer.files[0]); });
let chosen = null;
function pickFile(f) {
  chosen = f || null;
  $("#drop-text").innerHTML = f ? `<b>${esc(f.name)}</b> · ${(f.size / 1e6).toFixed(0)} MB` : "<b>Drop a video here</b> or click to choose one";
  $("#upload-btn").disabled = !f;
}
$("#file-form").addEventListener("submit", (e) => {
  e.preventDefault(); showError("");
  if (!chosen) return;
  const fd = new FormData(); fd.append("file", chosen); fd.append("settings", JSON.stringify(settings()));
  const xhr = new XMLHttpRequest(), bar = $("#upload-bar");
  bar.classList.remove("hidden"); $("#upload-btn").disabled = true;
  xhr.upload.onprogress = (ev) => { if (ev.lengthComputable) bar.firstElementChild.style.width = `${(100 * ev.loaded) / ev.total}%`; };
  xhr.onload = () => {
    bar.classList.add("hidden"); bar.firstElementChild.style.width = "0";
    if (xhr.status === 200) { pickFile(null); location.hash = `#/p/${JSON.parse(xhr.responseText).id}`; }
    else { let m = "Upload failed"; try { m = JSON.parse(xhr.responseText).detail; } catch {} showError(typeof m === "string" ? m : "Upload failed"); $("#upload-btn").disabled = false; }
  };
  xhr.onerror = () => { bar.classList.add("hidden"); showError("Upload failed. Is the app still running?"); $("#upload-btn").disabled = false; };
  xhr.open("POST", "/api/projects/upload"); xhr.send(fd);
});

const STATUS_LABEL = { done: "Ready", failed: "Failed", queued: "Waiting" };
/* ---------- storage / auto clean-up ---------- */
const size = (b) => b >= 1024 ** 3 ? `${(b / 1024 ** 3).toFixed(1)} GB` : `${Math.max(0, Math.round(b / 1024 ** 2))} MB`;
function ago(t) { const m = Math.round((Date.now() / 1000 - t) / 60); return m < 1 ? "just now" : m < 60 ? `${m} min ago` : `${Math.round(m / 60)} h ago`; }
function drawStorage(r) {
  const u = r.usage, s = r.settings;
  $("#st-line").textContent = `Using ${size(u.total)}` + (s.max_gb ? ` of ${s.max_gb} GB` : "") +
    ` · ${size(u.free)} free on this computer · ` + (s.enabled ? "auto clean-up on" : "auto clean-up off");
  if (document.activeElement?.closest("#storage") == null) {
    $("#st-on").checked = s.enabled; $("#st-keep").value = String(s.keep_downloads_h);
    $("#st-days").value = String(s.delete_after_days); $("#st-max").value = String(s.max_gb);
  }
  ["#st-keep", "#st-days", "#st-max"].forEach((id) => ($(id).disabled = !s.enabled));
  const l = r.last || {};
  if (l.freed && !$("#st-msg").dataset.busy) $("#st-msg").textContent = `Last clean-up freed ${size(l.freed)} (${ago(l.at)}).`;
}
let storageAt = 0;
async function loadStorage(force) {
  if (!force && Date.now() - storageAt < 20000) return;  // measuring the folder isn't free: not on every refresh
  storageAt = Date.now();
  try { drawStorage(await api("/api/storage")); } catch { /* ignore */ } }
["#st-on", "#st-keep", "#st-days", "#st-max"].forEach((id) => $(id).addEventListener("change", async () => {
  try {
    storageAt = Date.now();
    drawStorage(await api("/api/storage", { method: "PUT", body: JSON.stringify({ enabled: $("#st-on").checked,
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
    drawStorage(r); loadHome();
  } catch (e) { $("#st-msg").textContent = e.message; }
  finally { ev.target.disabled = false; delete $("#st-msg").dataset.busy; }
});

async function loadHome() {
  loadStorage();
  const list = await api("/api/projects");
  api("/api/learning").then((l) => { $("#learn-line").textContent = l.ratings
    ? `The clip picker has learned from ${l.ratings} of your ratings (${l.likes} 👍, ${l.dislikes} 👎)${l.active ? "" : ". It starts using them after 3"}.` : ""; }).catch(() => {});
  const el = $("#projects");
  if (!list.length) { el.innerHTML = `<p class="dim">Nothing yet. Paste a link above to get started.</p>`; return list; }
  el.innerHTML = list.map((p) => {
    const run = RUNNING.includes(p.status);
    const badge = `<span class="badge ${p.status === "done" ? "done" : p.status === "failed" ? "failed" : "run"}">${esc(STATUS_LABEL[p.status] || "Working")}</span>`;
    const line = p.status === "done" ? `${p.clip_count} clips` : esc(p.message);
    return `<div class="pcard" data-id="${p.id}">
      <div class="thumb" style="${p.thumb ? `background-image:url('${esc(p.thumb)}')` : ""}"></div>
      <div class="body"><div class="t" title="${esc(p.title)}">${esc(p.title)}</div>
      <div class="row between small dim">${line}${badge}</div>
      ${run ? `<div class="bar"><div style="width:${Math.round(p.progress * 100)}%"></div></div>` : ""}</div></div>`;
  }).join("");
  el.querySelectorAll(".pcard").forEach((c) => c.addEventListener("click", () => (location.hash = `#/p/${c.dataset.id}`)));
  return list;
}

/* ---------- project ---------- */
// Only touch the page when something changed, so the regular refresh never disturbs what you're doing.
// Keep what you're looking at (the box you're typing in, or the first card on screen) in the same spot when
// things above it change size, e.g. the progress bar appearing. Done here so it works the same in every browser.
function keepPlace(update) {
  const act = document.activeElement;
  const anchor = (act && act !== document.body && act.closest("#clips, #b-list") && act) ||
    [...document.querySelectorAll("#clips > article, #b-list > .bproj")].find((el) => el.getBoundingClientRect().bottom > 0);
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

async function loadProject(id) {
  let p;
  try { p = await api(`/api/projects/${id}`); } catch { location.hash = ""; return null; }
  keepPlace(() => drawProject(p));
  return p;
}

function drawProject(p) {
  current = p;
  const run = RUNNING.includes(p.status);
  $("#p-title").textContent = p.title;
  const info = p.info || {}, media = p.media || {};
  const bits = [];
  if (p.source.kind === "url") bits.push(`<a href="${esc(info.webpage_url || p.source.url)}" target="_blank" rel="noopener">Open original</a>`);
  else bits.push(esc(p.source.filename));
  if (info.uploader) bits.push(esc(info.uploader));
  if (media.duration) bits.push(fmt(media.duration) + (info.offset ? ` (from ${fmt(info.offset)})` : ""));
  setHTML($("#p-sub"), bits.join(" · "));

  $("#p-status").classList.toggle("hidden", p.status === "done");
  $("#p-msg").textContent = p.status === "failed" ? "Couldn't finish" : p.message;
  $("#p-pct").textContent = run && p.progress ? `${Math.round(p.progress * 100)}%` : "";
  $("#p-bar").style.width = `${Math.round((p.status === "failed" ? 0 : p.progress) * 100)}%`;
  $("#p-zip").classList.toggle("hidden", !(p.clips || []).some((c) => c.file));
  $("#p-zip").href = `/api/projects/${p.id}/zip`;
  $("#p-retry").disabled = run; $("#p-delete").disabled = run && p.status !== "queued";

  const notes = (p.notes || []).map((n) => `<div class="note">${esc(n)}</div>`);
  if (p.status === "failed") notes.unshift(`<div class="note err">${esc(p.error || p.message)}</div>`);
  setHTML($("#p-notes"), notes.join(""));
  const isTop = p.source.kind === "top";
  const SRC = { pasted: "from your transcript", youtube: "from YouTube's captions", "youtube-auto": "from YouTube's automatic captions",
                speech: "from speech recognition" };
  $("#p-tr").classList.toggle("hidden", isTop);
  $("#p-tr-src").textContent = p.status === "done" || p.status === "failed" ? `· ${SRC[p.caption_source] || "none found yet"}` : "";
  if (!p.caption_source && p.status === "done" && !$("#p-tr").dataset.opened) { $("#p-tr").open = true; $("#p-tr").dataset.opened = "1"; }
  $("#p-tr-remove").classList.toggle("hidden", !p.has_pasted_transcript);
  $("#p-tr-use").disabled = run;
  const exp = $("#p-expires");
  exp.classList.toggle("hidden", !p.expires_at);
  if (p.expires_at) exp.textContent = `🧹 This video and its clips will be deleted automatically on ` +
    `${new Date(p.expires_at * 1000).toLocaleDateString(undefined, { weekday: "short", month: "short", day: "numeric" })}. ` +
    `Download the clips you want to keep (change this under Storage on the home page).`;
  $("#top-out").classList.toggle("hidden", !isTop);
  if (isTop) {
    $("#p-sub").textContent = `Top ${(p.items || []).length} · ${p.output ? fmt(p.output.duration) : "being made"}`;
    $("#p-zip").classList.toggle("hidden", !p.output);
    if (p.output) $("#p-zip").href = `/api/projects/${p.id}/clips/top.mp4?download=1`;
    $("#p-zip").textContent = "Download";
    renderTopOut(p);
    $("#p-summary").textContent = ""; $("#clips").innerHTML = "";
    return p;
  }
  $("#p-zip").textContent = "Download all";
  const clips = p.clips || [], made = clips.filter((c) => c.file).length;
  const mode = p.settings.mode || "moments";
  const noun = mode === "series" ? "parts" : mode === "marathon" ? "marathon clips" : "clips";
  const order = mode === "series" ? "in story order" : "ranked best first";
  $("#p-summary").textContent = clips.length
    ? (made < clips.length ? `Found ${clips.length} ${mode === "moments" ? "moments" : noun}, ${order}. Made ${made} of ${clips.length} so far.`
                           : `${clips.length} ${noun}, ${order}.`) : "";
  $("#p-kit").classList.toggle("hidden", !made);
  $("#p-kit").href = `/api/projects/${p.id}/kit.zip`;
  $("#p-kitbox").classList.toggle("hidden", !made);
  if (made && ($("#p-kitbox").dataset.pid !== p.id || $("#p-kitbox").dataset.made !== String(made))) loadKit(p, made);
  renderClips(p);
  return p;
}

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
      v.poster = `/api/projects/${p.id}/clips/${c.file.replace(".mp4", ".jpg")}?v=${c.version}`;
      $(".dl", el).href = `/api/projects/${p.id}/clips/${c.file}?download=1`;
    } else el.classList.add("is-pending");
    if (vertical) v.classList.add("vertical"); else el.classList.add("landscape");
    setupPost(el, c.posts, p.settings.platform);
    setupEdit(el, p, c);
    $(".add-top", el).addEventListener("click", (ev) => {
      addToTray({ kind: "clip", project: p.id, n: c.n, label: defaultLabel(c), src: p.title,
                  thumb: c.file ? `/api/projects/${p.id}/clips/${c.file.replace(".mp4", ".jpg")}?v=${c.version}` : "" });
      ev.target.textContent = "✓ In Top list";
    });
    if (inTray(p.id, c.n)) $(".add-top", el).textContent = "✓ In Top list";
    const votes = el.querySelectorAll(".vote");
    const markVote = (v) => votes.forEach((b) => b.classList.toggle("on", +b.dataset.v === v));
    markVote(c.vote || 0);
    votes.forEach((b) => b.addEventListener("click", async () => {
      const v = (c.vote || 0) === +b.dataset.v ? 0 : +b.dataset.v;
      try {
        const r = await api(`/api/projects/${p.id}/clips/${c.n}/feedback`, { method: "POST", body: JSON.stringify({ vote: v }) });
        c.vote = v; markVote(v);
        $(".rate-msg", el).textContent = r.active ? `Learning from your ${r.ratings} ratings` : `Thanks! Learning starts after ${3 - r.ratings} more`;
      } catch (err) { alert(err.message); }
    }));
    $(".rank", el).textContent = clipLabel(c, idx);
    $(".score", el).textContent = `Score ${c.score}`;
    $(".quote", el).textContent = c.quote ? `“${c.quote}”` : "";
    $(".reasons", el).innerHTML = (c.reasons || []).map((r) => `<li>${esc(r)}</li>`).join("");
    const off = c.offset || 0;
    const url = (p.info || {}).webpage_url;
    const at = `${fmt(c.start + off)} – ${fmt(c.end + off)} in the original`;
    $(".when", el).innerHTML = url && /youtu/.test(url)
      ? `<a href="${esc(url)}${url.includes("?") ? "&" : "?"}t=${Math.floor(c.start + off)}s" target="_blank" rel="noopener">${at}</a>` : at;
    const adj = $(".adjust", el);
    edits[c.n] = { start: c.start, end: c.end };
    const show = () => { $(".adj-start", el).textContent = fmt(edits[c.n].start + off); $(".adj-end", el).textContent = fmt(edits[c.n].end + off); };
    show();
    $(".adj-toggle", el).addEventListener("click", () => adj.classList.toggle("hidden"));
    adj.querySelectorAll("[data-d]").forEach((b) => b.addEventListener("click", () => {
      const [k, d] = b.dataset.d.split(":");
      const e = edits[c.n], max = (p.media || {}).duration || 1e9;
      e[k] = Math.min(max, Math.max(0, e[k] + +d));
      if (e.end - e.start < 3) e[k] = k === "start" ? e.end - 3 : e.start + 3;
      show();
    }));
    $(".apply", el).addEventListener("click", async (ev) => {
      ev.target.disabled = true;
      try { await api(`/api/projects/${p.id}/clips/${c.n}/adjust`, { method: "POST", body: JSON.stringify(edits[c.n]) }); poll(); }
      catch (err) { alert(err.message); ev.target.disabled = false; }
    });
    place(el);
  });
}

// "#1 · 34s", "Part 2 · 1:12" or "Final Part · 1:05"; marathon clips show m:ss.
function clipLabel(c, idx) {
  const len = c.duration >= 60 ? fmt(c.duration) : `${Math.round(c.duration)}s`;
  if (c.part) return `${c.part === c.parts ? "🏁 Final Part" : `Part ${c.part}`} · ${len}`;
  return `#${idx + 1} · ${len}`;
}

function setupEdit(el, p, c) {
  const box = $(".edit", el), st = c.style || {};
  $(".edit-toggle", el).addEventListener("click", () => box.classList.toggle("hidden"));
  $(".e-headline", el).value = st.headline ?? "";
  $(".e-hstyle", el).value = st.headline_style || "pop";
  $(".e-cstyle", el).value = st.caption_style || p.settings.caption_style || "highlight";
  $(".e-captions", el).checked = st.captions ?? true;
  $(".e-zoom", el).checked = st.zoom ?? true;
  $(".e-cut", el).checked = !!(st.cut_pauses ?? false);
  $(".e-cold", el).checked = !!st.cold_open;
  const words = c.caption_text || "";
  $(".e-words", el).value = words;
  if (!words) $(".e-words", el).placeholder = "No speech was recognised in this clip.";
  $(".heads", el).innerHTML = ((c.posts || {}).headlines || []).map((h, i) =>
    `<button type="button" data-i="${i}" title="Use this headline">${esc(h.replace(/\*/g, ""))}</button>`).join("");
  $(".heads", el).querySelectorAll("button").forEach((b) => b.addEventListener("click", () => {
    $(".e-headline", el).value = c.posts.headlines[+b.dataset.i];
  }));
  $(".e-apply", el).addEventListener("click", async (ev) => {
    ev.target.disabled = true;
    const body = { style: { headline: $(".e-headline", el).value, headline_style: $(".e-hstyle", el).value,
      caption_style: $(".e-cstyle", el).value, captions: $(".e-captions", el).checked,
      zoom: $(".e-zoom", el).checked, cold_open: $(".e-cold", el).checked,
      // Long clips use gentle pause cuts; keep them gentle unless you switch cuts off.
      cut_pauses: $(".e-cut", el).checked ? (st.cut_pauses === "gentle" ? "gentle" : true) : false } };
    const nw = $(".e-words", el).value.trim();
    if (words && nw && nw !== words) body.caption_text = nw;
    try { await api(`/api/projects/${p.id}/clips/${c.n}/adjust`, { method: "POST", body: JSON.stringify(body) }); poll(); }
    catch (err) { alert(err.message); ev.target.disabled = false; }
  });
}

function renderTopOut(p) {
  const box = $("#top-out");
  const key = p.output ? `v${p.output.version}` : "pending";
  if (box.dataset.key === key && box.dataset.pid === p.id) return;
  box.dataset.key = key; box.dataset.pid = p.id;
  const labels = (p.items || []).map((it, i) => `<li><b>#${i + 1}</b> ${esc(it.label || "")}</li>`).join("");
  if (!p.output) {
    box.innerHTML = `<div class="pending" style="display:grid"><div class="spinner"></div><span>Making your Top ${(p.items || []).length}…</span></div>
      <div class="card"><b>Ranking</b><ol class="reasons" style="list-style:none;padding:0">${labels}</ol></div>`;
    return;
  }
  const o = p.output;
  box.innerHTML = `<video controls playsinline preload="metadata" src="/api/projects/${p.id}/clips/top.mp4?v=${o.version}"
      poster="/api/projects/${p.id}/thumb.jpg?v=${o.version}"></video>
    <div class="card clip-body"><div class="row between"><b class="rank">Top ${(p.items || []).length} · ${fmt(o.duration)}</b></div>
      <ol class="reasons" style="list-style:none;padding:0">${labels}</ol>
      <div class="row"><a class="btn primary" href="/api/projects/${p.id}/clips/top.mp4?download=1">Download</a>
      <a class="btn" href="#/top">Make another</a></div>
      <div class="post"><div class="post-tabs"><button data-p="youtube" class="active">YT title</button><button data-p="description">YT description</button><button data-p="tiktok">TikTok</button><button data-p="instagram">Instagram</button><span class="cat"></span></div>
      <textarea class="post-text" rows="5" spellcheck="false"></textarea>
      <div class="row between"><button class="btn small post-next">Another idea</button><button class="btn small post-copy">Copy</button></div></div></div>`;
  setupPost(box, o.posts);
}

/* ---------- Top list tray (kept in this browser) ---------- */
const TRAY_KEY = "clipdistrict.top";
const tray = () => { try { return JSON.parse(localStorage.getItem(TRAY_KEY)) || []; } catch { return []; } };
const saveTray = (t) => { localStorage.setItem(TRAY_KEY, JSON.stringify(t.slice(0, 15))); updateTrayCount(); };
const inTray = (pid, n) => tray().some((x) => x.kind === "clip" && x.project === pid && x.n === n);
function addToTray(item) {
  const t = tray();
  if (item.kind === "clip" && t.some((x) => x.kind === "clip" && x.project === item.project && x.n === item.n)) return;
  if (t.length >= 15) { alert("A Top list can have up to 15 moments."); return; }
  t.push(item); saveTray(t);
}
function updateTrayCount() { const n = tray().length; $("#tray-count").textContent = n ? n : ""; }
function defaultLabel(c) {
  const q = (c.quote || "").replace(/[“”"]/g, "").split(/\s+/).slice(0, 4).join(" ");
  return (q || (c.posts || {}).category || "").slice(0, 40);
}

function renderTop() {
  const t = tray(), ol = $("#t-items");
  $("#t-empty").classList.toggle("hidden", t.length > 0);
  $("#t-count").textContent = t.length ? `${t.length} moment${t.length > 1 ? "s" : ""} · #1 is the best` : "";
  $("#t-make").disabled = t.length < 2;
  ol.innerHTML = t.map((it, i) => `<li class="titem" data-i="${i}">
      <span class="num">#${i + 1}</span>
      <div class="tt" style="${it.thumb ? `background-image:url('${esc(it.thumb)}')` : ""}"></div>
      <div class="meta"><span class="src">${esc(it.src || "")}</span>
        <input class="lab" maxlength="40" placeholder="Label shown in the list, e.g. Forgot to check" value="${esc(it.label || "")}"></div>
      <div class="ctl"><button data-a="up" title="Move up">↑</button><button data-a="down" title="Move down">↓</button><button data-a="rm" title="Remove">✕</button></div>
    </li>`).join("");
  ol.querySelectorAll(".titem").forEach((li) => {
    const i = +li.dataset.i;
    $(".lab", li).addEventListener("input", (e) => { const x = tray(); x[i].label = e.target.value; saveTray(x); });
    li.querySelectorAll("[data-a]").forEach((b) => b.addEventListener("click", () => {
      const x = tray(), a = b.dataset.a;
      if (a === "rm") x.splice(i, 1);
      else { const j = a === "up" ? i - 1 : i + 1; if (j < 0 || j >= x.length) return; [x[i], x[j]] = [x[j], x[i]]; }
      saveTray(x); renderTop(); renderPool();
    }));
  });
}

let poolCache = [];
async function loadPool() { try { poolCache = await api("/api/clips"); } catch { poolCache = []; } renderPool(); }
function renderPool() {
  const el = $("#t-pool");
  if (!poolCache.length) { el.innerHTML = `<p class="dim">No finished clips yet. Make some from a video first, or upload videos above.</p>`; return; }
  el.innerHTML = poolCache.map((c, i) => {
    const added = inTray(c.project, c.n);
    return `<div class="pitem ${added ? "added" : ""}"><div class="tt" style="background-image:url('${esc(c.thumb)}')"></div>
      <div class="b"><div class="row between"><b>Score ${c.score}</b><span class="dim">${Math.round(c.duration)}s</span></div>
      <div class="q">${esc(c.quote ? `“${c.quote}”` : c.category || "")}</div>
      <div class="dim small" style="white-space:nowrap;overflow:hidden;text-overflow:ellipsis">${esc(c.project_title)}</div>
      <button class="btn small" data-i="${i}" ${added ? "disabled" : ""}>${added ? "✓ Added" : "+ Add"}</button></div></div>`;
  }).join("");
  el.querySelectorAll("button[data-i]").forEach((b) => b.addEventListener("click", () => {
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
    } catch (err) { alert(`${f.name}: ${err.message}`); }
  }
  $("#t-upmsg").textContent = "";
});
document.querySelectorAll("[data-preset]").forEach((b) => b.addEventListener("click", () => {
  const n = b.dataset.preset, t = $("#t-title");
  t.value = /top\s*\d+/i.test(t.value) ? t.value.replace(/top\s*\d+/i, `Top ${n}`) : `Top ${n} ${t.value}`;
  $("#t-order").options[0].text = `Countdown: best one last (#${n} → #1)`;
}));
$("#t-make").addEventListener("click", async (ev) => {
  const err = $("#t-error"); err.classList.add("hidden");
  const items = tray().map((it) => it.kind === "clip" ? { kind: "clip", project: it.project, n: it.n, label: it.label || "" }
                                                    : { kind: "file", id: it.id, label: it.label || "" });
  const v = (id) => $(id).value;
  const body = { title: v("#t-title"), subtitle: v("#t-sub"), order: v("#t-order"), max_seconds: +v("#t-secs"),
    captions: v("#t-captions") === "1", caption_style: v("#t-style"), layout: v("#t-layout"),
    zoom: v("#t-zoom") === "1", cut_pauses: v("#t-cut") === "1", items };
  ev.target.disabled = true;
  try { const p = await api("/api/top", { method: "POST", body: JSON.stringify(body) }); saveTray([]); location.hash = `#/p/${p.id}`; }
  catch (e) { err.textContent = e.message; err.classList.remove("hidden"); }
  finally { ev.target.disabled = tray().length < 2; }
});

function setupPost(el, posts, platform) {
  const box = $(".post", el);
  if (!posts) { box.classList.add("hidden"); return; }
  const text = $(".post-text", el), state = { p: platform === "tiktok" ? "tiktok" : "youtube", i: 0 };
  box.querySelectorAll("[data-p]").forEach((x) => x.classList.toggle("active", x.dataset.p === state.p));
  $(".cat", el).textContent = `${posts.emoji || ""} ${posts.category || ""}`;
  const show = () => { const list = posts[state.p] || []; text.value = list[state.i % Math.max(1, list.length)] || "";
    $(".post-next", el).disabled = list.length < 2; };
  box.querySelectorAll("[data-p]").forEach((b) => b.addEventListener("click", () => {
    box.querySelectorAll("[data-p]").forEach((x) => x.classList.toggle("active", x === b));
    state.p = b.dataset.p; state.i = 0; show();
  }));
  $(".post-next", el).addEventListener("click", () => { state.i++; show(); });
  $(".post-copy", el).addEventListener("click", async (ev) => {
    try { await navigator.clipboard.writeText(text.value); } catch { text.select(); document.execCommand("copy"); }
    ev.target.textContent = "Copied!"; setTimeout(() => (ev.target.textContent = "Copy"), 1200);
  });
  show();
}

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
  if (!confirm("Stop using your pasted transcript? Click Redo afterwards to remake the clips.")) return;
  try { await api(`/api/projects/${current.id}/transcript`, { method: "DELETE" }); poll(); } catch (e) { alert(e.message); }
});
$("#p-retry").addEventListener("click", async () => {
  if (!confirm("Redo this video? Its current clips will be replaced.")) return;
  try { await api(`/api/projects/${current.id}/retry`, { method: "POST" }); poll(); } catch (e) { alert(e.message); }
});
$("#p-delete").addEventListener("click", async () => {
  if (!confirm("Delete this video and all its clips from your computer?")) return;
  try { await api(`/api/projects/${current.id}`, { method: "DELETE" }); location.hash = ""; } catch (e) { alert(e.message); }
});

/* ---------- upload kit ---------- */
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

/* ---------- batch (several links) ---------- */
async function loadBatch(bid) {
  let b;
  try { b = await api(`/api/batch/${bid}`); } catch { location.hash = ""; return null; }
  let out;
  keepPlace(() => { out = drawBatch(bid, b); });
  return out;
}

function drawBatch(bid, b) {
  const ps = b.projects, n = ps.length;
  const done = ps.filter((p) => p.status === "done").length, failed = ps.filter((p) => p.status === "failed").length;
  const ready = ps.reduce((t, p) => t + (p.clips || []).filter((c) => c.file).length, 0);
  const planned = ps.reduce((t, p) => t + Math.max((p.clips || []).length, p.settings.clips || 3), 0);
  const running = ps.some((p) => RUNNING.includes(p.status));
  $("#b-title").textContent = `${n} links`;
  const st0 = ps[0].settings, MODE = { moments: "", marathon: "🏃 Marathon · ", series: "🎬 Part series · " };
  $("#b-sub").textContent = `${st0.platform === "tiktok" ? "TikTok · " : "YouTube Shorts · "}${MODE[st0.mode || "moments"]}` +
    `${st0.fast ? "⚡ Fast mode · " : ""}` + (st0.mode === "series" ? "one series per link" : `${st0.clips} clips per link`);
  $("#b-kit").href = `/api/batch/${bid}/kit.zip`;
  $("#b-kit").classList.toggle("hidden", !ready);
  $("#b-msg").textContent = running ? `Working: ${done} of ${n} videos done · ${ready} clips ready`
    : `${ready} clips ready from ${done} of ${n} videos` + (failed ? ` · ${failed} failed (open it to see why)` : "");
  const pct = running ? Math.min(0.99, ps.reduce((t, p) => t + (p.status === "done" || p.status === "failed" ? 1 : p.progress * 0.9), 0) / n) : 1;
  $("#b-bar").style.width = `${Math.round(pct * 100)}%`;
  $("#b-pct").textContent = running ? `${Math.round(pct * 100)}%` : "";
  $("#b-zip").href = `/api/batch/${bid}/zip`;
  $("#b-zip").classList.toggle("hidden", !ready);
  const list = $("#b-list");
  ps.forEach((p, i) => {
    let card = list.querySelector(`[data-id="${p.id}"]`);
    if (!card) {
      card = document.createElement("div");
      card.className = "card bproj"; card.dataset.id = p.id;
      card.innerHTML = `<div class="bhead"><div class="thumb"></div><div class="info"><div class="t"></div>
        <div class="row between small dim"><span class="msg"></span><span class="badge"></span></div>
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
      let tile = box.querySelector(`[data-n="${c.n}"]`);
      if (tile && tile.dataset.key === key) return;
      const fresh = document.createElement("div");
      fresh.className = "btile" + (vertical ? "" : " landscape"); fresh.dataset.n = c.n; fresh.dataset.key = key;
      const src = c.file ? `/api/projects/${p.id}/clips/${c.file}` : "";
      fresh.innerHTML = (c.file
        ? `<video controls preload="none" playsinline src="${src}?v=${c.version}" poster="${src.replace(".mp4", ".jpg")}?v=${c.version}"></video>`
        : `<div class="wait"><div><div class="spinner"></div>Making this clip…</div></div>`) +
        `<div class="tb"><div class="row between small"><b>${esc(clipLabel(c, idx))}</b><span class="dim">Score ${c.score}</span></div>
         ${c.quote ? `<div class="q">“${esc(c.quote)}”</div>` : ""}
         ${c.file ? `<a class="btn small primary" href="${src}?download=1">Download</a>` : ""}</div>`;
      if (tile) tile.replaceWith(fresh); else box.appendChild(fresh);
    });
  });
  return { running };
}

/* ---------- routing + polling ---------- */
async function poll() {
  clearTimeout(pollTimer);
  const m = location.hash.match(/^#\/p\/([a-f0-9]{12})$/);
  const mb = location.hash.match(/^#\/b\/([a-f0-9]{12})$/);
  const isTop = location.hash === "#/top";
  $("#home").classList.toggle("hidden", !!m || !!mb || isTop);
  $("#project").classList.toggle("hidden", !m);
  $("#batch").classList.toggle("hidden", !mb);
  $("#top").classList.toggle("hidden", !isTop);
  updateTrayCount();
  if (isTop) { renderTop(); return; }
  let busy = false;
  try {
    if (m) { const p = await loadProject(m[1]); busy = p && RUNNING.includes(p.status); }
    else if (mb) { const r = await loadBatch(mb[1]); busy = !!r?.running; }
    else { const list = await loadHome(); busy = list.some((p) => RUNNING.includes(p.status)); }
  } catch { busy = true; }
  pollTimer = setTimeout(poll, busy ? 1500 : 8000);
}
window.addEventListener("hashchange", () => {
  $("#p-tr").dataset.opened = ""; $("#p-tr-msg").textContent = "";
  $("#clips").innerHTML = ""; $("#b-list").innerHTML = ""; $("#p-notes").dataset.html = ""; $("#p-sub").dataset.html = ""; $("#top-out").dataset.key = ""; window.scrollTo(0, 0);
  if (location.hash === "#/top") loadPool();
  poll();
});
if (location.hash === "#/top") loadPool();
document.querySelectorAll("#home-link, .back").forEach((a) => a.addEventListener("click", (e) => { e.preventDefault(); location.hash = ""; }));
poll();


// Owner sign-in: show "Sign out" when the app is password-locked.
(async () => {
  try {
    const s = await api("/api/session");
    const b = document.getElementById("signout");
    if (s.locked && b) {
      b.hidden = false;
      b.addEventListener("click", async () => { await fetch("/api/logout", { method: "POST" }); location.replace("/login"); });
    }
  } catch {}
})();
