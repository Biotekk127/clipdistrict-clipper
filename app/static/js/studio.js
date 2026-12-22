// New clips: the submission workspace and its live output preview.
import { $, $$, api, send, esc, icon, fmt, size, plural, setHTML, patchCards, show, pref, identify, isRunning, clipLen } from "./core.js";
import { toast, segValue, setSeg, wireSeg, stylePicker, clipTile } from "./ui.js";
import { videoCard, skeletons } from "./videos.js";

const val = (id) => $(id).value.trim(), on = (id) => $(id).checked;
const PF = $("#o-platform"), MODE = $("#o-mode");
function settings() {
  return {
    clips: +val("#o-clips"), min_len: +val("#o-min"), max_len: +val("#o-max"), format: val("#o-format"),
    layout: val("#o-layout"), captions: on("#o-captions"), caption_style: val("#o-style"), accuracy: val("#o-accuracy"), listen: val("#o-listen"),
    focus: val("#o-focus"), skip_intro: +val("#o-skip") || 0, headline: val("#o-headline"),
    headline_text: val("#o-headline-text") || null, zoom: on("#o-zoom"), cut_pauses: on("#o-cut"),
    range_start: val("#o-from") || null, range_end: val("#o-to") || null, fast: on("#o-fast"),
    platform: segValue(PF), mode: segValue(MODE), parts: +val("#o-parts") || 0, part_len: val("#o-partlen"),
  };
}
// The settings you used last time come back next time (not the headline text, the time range or the link).
const REMEMBER = { "#o-clips": "clips", "#o-min": "min_len", "#o-max": "max_len", "#o-format": "format", "#o-layout": "layout",
  "#o-style": "caption_style", "#o-accuracy": "accuracy", "#o-listen": "listen", "#o-focus": "focus", "#o-skip": "skip_intro", "#o-headline": "headline",
  "#o-parts": "parts", "#o-partlen": "part_len" };
const REMEMBER_CHECK = { "#o-captions": "captions", "#o-zoom": "zoom", "#o-cut": "cut_pauses" };
const DEFAULTS = {};
Object.keys(REMEMBER).forEach((id) => (DEFAULTS[id] = $(id).value));
Object.keys(REMEMBER_CHECK).forEach((id) => (DEFAULTS[id] = $(id).checked));
function saveSettings() {
  const s = settings(), keep = { platform: s.platform, mode: s.mode };
  Object.values(REMEMBER).concat(Object.values(REMEMBER_CHECK)).forEach((k) => (keep[k] = s[k]));
  pref.set("settings", keep);
}
function loadSettings() {
  const s = pref.get("settings", null); if (!s) return;
  Object.entries(REMEMBER).forEach(([id, k]) => { if (s[k] != null) $(id).value = String(s[k]); });
  Object.entries(REMEMBER_CHECK).forEach(([id, k]) => { if (s[k] != null) $(id).checked = !!s[k]; });
  if (s.platform) setSeg(PF, s.platform);
  if (s.mode) setSeg(MODE, s.mode);
}
// "Use these for new clips" on the Performance page.
addEventListener("cd:settings", (e) => { saveSettings(); pref.set("settings", { ...pref.get("settings", {}), ...e.detail }); loadSettings(); sync(); });
$("#o-reset").addEventListener("click", () => {
  Object.entries(DEFAULTS).forEach(([id, v]) => (typeof v === "boolean" ? ($(id).checked = v) : ($(id).value = v)));
  setSeg(PF, "youtube"); setSeg(MODE, "moments"); pref.del("settings"); sync(); toast("Settings are back to the defaults.");
});

const MODE_HINT = {
  moments: () => "",
  marathon: (pf) => `Starts where the action starts, opens with a 3-second preview of the best bit, and trims long pauses.${pf === "youtube" ? " Capped at 3 minutes, the Shorts limit." : ""}`,
  series: (pf) => `Each part ends just before something big happens and says where to find the next one (“${pf === "tiktok" ? "Part 2 on my page 👉" : "Part 2 in the next Short 👉"}”).`,
};
/* Everything that depends on the chosen options is worked out in one place. */
function sync() {
  if (!fastTouched) $("#o-fast").checked = !chosen && (inputs().length > 1 || inputs().some((i) => identify(i.value)?.site === "twitch"));  // several links, or a Twitch VOD (often 10 GB and more): fast download on, unless you've chosen
  const pf = segValue(PF), mode = segValue(MODE), max = $("#o-max");
  show($("#series-opts"), mode === "series");
  $("#marathon-len").textContent = pf === "tiktok" ? "1–4 min" : "1–3 min";
  $("#mode-hint").textContent = MODE_HINT[mode](pf); show($("#mode-hint"), mode !== "moments");
  max.max = pf === "youtube" ? 180 : 300;
  if (+max.value > +max.max) max.value = max.max;
  $("#o-clips").disabled = mode === "series";
  show($("#o-layout-l"), val("#o-format") === "vertical");
  $("#o-style").syncPicker(); $("#o-style").nextElementSibling.classList.toggle("off", !on("#o-captions"));
  // One line that says what "More settings" is set to, so you don't have to open it to know.
  const s = settings(), bits = [mode === "series" ? "One series" : s.clips ? plural(s.clips, "clip") : "Auto count"];
  if (mode === "moments") bits.push(`${s.min_len}–${s.max_len} s`);
  bits.push(s.format === "vertical" ? "Vertical" : "Original shape");
  if (s.range_start || s.range_end) bits.push(`only ${s.range_start || "start"}–${s.range_end || "end"}`);
  if (s.fast) bits.push("Fast download");
  if (s.listen !== "auto") bits.push(s.listen === "off" ? "No listening" : "Every word");
  $("#more-sum").textContent = bits.join(" · ");
  links(); monitor();
}

/* ---- source: up to 5 links, or one file ---- */
const MAX_LINKS = 5;
let fastTouched = false, chosen = null, filePic = "", sending = null;
const inputs = () => $$("#urls input");
function links() {
  const n = inputs().length, filled = inputs().filter((i) => i.value.trim()).length, mode = segValue(MODE);
  show($("#add-link"), n < MAX_LINKS && !chosen);
  if (!sending) $("#go").textContent = chosen ? "Upload and get clips" : filled > 1 ? `Get clips from ${filled} links` : "Get clips";
  const per = +val("#o-clips") || (mode === "moments" ? 3 : 1);
  const what = mode === "series" ? "is cut into its own series" : mode === "marathon" ? `gets ${per === 1 ? "its best long clip" : `its ${per} best long clips`}` : `gets its ${per} best clips`;
  $("#batch-hint").textContent = n > 1 && !chosen ? `Each link ${what}. Two videos are worked on at a time.` : "";
  inputs().forEach((i) => {
    const who = identify(i.value), row = i.parentElement, key = i.value.trim() ? who ? `${who.site}${who.id || ""}` : "?" : "";
    if (row.dataset.key === key) return;
    row.dataset.key = key;
    $(".site", row).innerHTML = who?.id ? `<img src="https://i.ytimg.com/vi/${who.id}/mqdefault.jpg" alt="">` : icon(who && who.site !== "link" ? who.site : "link");
    $(".site-name", row).textContent = key === "?" ? "Not a link yet" : who?.name || "";
  });
}
function addLink(value = "") {
  if (inputs().length >= MAX_LINKS) return null;
  const first = !inputs().length, row = document.createElement("div");
  row.className = "url-row"; row.dataset.key = "-";
  row.innerHTML = `<span class="site">${icon("link")}</span><input ${first ? 'id="url"' : ""} type="url" inputmode="url" autocomplete="off" spellcheck="false" aria-label="${first ? "Video link" : "Another video link"}" placeholder="${first ? "Paste a YouTube or Twitch link" : "Another YouTube or Twitch link"}"><span class="site-name"></span>${first ? "" : `<button type="button" class="btn quiet icon" aria-label="Remove this link">${icon("x")}</button>`}`;
  const input = $("input", row); input.value = value;
  input.addEventListener("input", sync);
  input.addEventListener("paste", pasteMany);
  $("button", row)?.addEventListener("click", () => { row.remove(); sync(); inputs().at(-1).focus(); });
  $("#urls").append(row);
  return input;
}
// Pasting several links at once (one per line, or separated by spaces) fills a box for each.
function pasteMany(e) {
  const found = (e.clipboardData?.getData("text") || "").match(/https?:\/\/\S+/g) || [];
  if (found.length < 2) return;
  e.preventDefault(); e.target.value = found[0];
  found.slice(1).forEach((l) => { const empty = inputs().find((i) => !i.value.trim()); if (empty) empty.value = l; else addLink(l); });
  sync();
}
$("#add-link").addEventListener("click", () => { const i = addLink(); sync(); i?.focus(); });
$("#o-fast").addEventListener("change", () => { fastTouched = true; });

// The chosen file never leaves the browser until you press the button; one frame of it is used for the preview.
function grabFrame(f) {
  const v = document.createElement("video"), url = URL.createObjectURL(f), end = () => URL.revokeObjectURL(url);
  Object.assign(v, { muted: true, preload: "auto", src: url });
  v.onloadedmetadata = () => { v.currentTime = Math.min(v.duration * 0.3, 60) || 0; if (chosen === f) $("#file-info").textContent = `${fmt(v.duration)} · ${size(f.size)}`; };
  v.onseeked = () => {
    if (chosen === f && v.videoWidth) {
      const c = document.createElement("canvas"); c.width = 640; c.height = Math.round(640 * v.videoHeight / v.videoWidth);
      c.getContext("2d").drawImage(v, 0, 0, c.width, c.height);
      filePic = c.toDataURL("image/jpeg", 0.8); $(".fc-thumb").innerHTML = `<img src="${filePic}" alt="">`; monitor();
    }
    end();
  };
  v.onerror = end;  // MKV, FLV and TS can't be opened by browsers; the app itself can
}
function pickFile(f) {
  chosen = f || null; filePic = "";
  show($("#urls"), !f); show($("#file-chip"), f);
  $(".fc-thumb").innerHTML = icon("film");
  if (f) { $("#file-name").textContent = f.name; $("#file-info").textContent = size(f.size); grabFrame(f); }
  $("#file").value = ""; fail(""); sync();
}
$("#file").addEventListener("change", () => { if ($("#file").files[0]) pickFile($("#file").files[0]); });
$("#file-clear").addEventListener("click", () => { pickFile(null); $("#url").focus(); });

let depth = 0;
const hasFiles = (e) => [...(e.dataTransfer?.types || [])].includes("Files");
const over = (yes) => { if (!yes) depth = 0; show($("#dropzone"), yes); };
addEventListener("dragenter", (e) => { if (hasFiles(e)) { depth++; over(true); } });
addEventListener("dragleave", (e) => { if (hasFiles(e) && --depth <= 0) over(false); });
addEventListener("dragover", (e) => { if (hasFiles(e)) e.preventDefault(); });
addEventListener("drop", (e) => {
  if (!hasFiles(e)) return;
  e.preventDefault(); over(false);
  if (sending) { toast("Wait for the current upload to finish.", true); return; }
  const f = [...e.dataTransfer.files].find((x) => /^video\//.test(x.type) || /\.(mkv|flv|ts|mp4|mov|webm|m4v|avi)$/i.test(x.name));
  if (!f) { toast("That isn't a video file.", true); return; }
  location.hash = "#/"; pickFile(f);
});
addEventListener("cd:link", (e) => {
  if (chosen) pickFile(null);
  const empty = inputs().find((i) => !i.value.trim()) || addLink();
  if (!empty) { toast("That's already 5 links.", true); return; }
  empty.value = e.detail; sync(); setTimeout(() => $("#go").focus(), 60);
});

/* ---- output preview: the same geometry the renderer uses (1080 × 1920) ---- */
const frame = $("#frame"), SCENE = "/img/scene.svg";
let headTimer = null, picShown = "";
function monitor() {
  const vertical = val("#o-format") === "vertical", layout = val("#o-layout"), look = val("#o-headline"), text = val("#o-headline-text");
  frame.dataset.format = vertical ? "vertical" : "original"; frame.dataset.layout = layout; frame.dataset.head = look;
  $("#mon-size").textContent = vertical ? "1080 × 1920" : "Original shape";
  const yt = !chosen && inputs().map((i) => identify(i.value)).find((x) => x?.id);
  const pic = chosen ? filePic || SCENE : yt ? `https://i.ytimg.com/vi/${yt.id}/maxresdefault.jpg` : SCENE;
  if (pic !== picShown) {
    picShown = pic;
    const put = (src) => $$(".f-bg, .f-fg", frame).forEach((i) => (i.src = src));
    if (!yt) put(pic);
    else { // not every video has the big thumbnail
      const test = new Image(), small = pic.replace("maxres", "mq");
      test.onload = () => { if (picShown === pic) put(test.naturalWidth > 200 ? pic : small); };
      test.onerror = () => { if (picShown !== pic) return; const t2 = new Image(); t2.onload = () => picShown === pic && put(small); t2.onerror = () => picShown === pic && put(SCENE); t2.src = small; };
      test.src = pic;
    }
  }
  show($("#f-cap"), on("#o-captions")); $("#f-cap").src = `/img/captions/${val("#o-style")}.webp`;
  clearTimeout(headTimer);
  const head = $("#f-head");
  if (!vertical || look === "none") show(head, false);
  else headTimer = setTimeout(() => {
    head.onload = () => show(head, true); head.onerror = () => show(head, false);
    head.src = `/api/preview/headline.png?style=${look}&text=${encodeURIComponent(text || "Your *headline* goes here")}`;
  }, 250);
  $("#mon-note").textContent = !vertical ? "Headlines are only drawn on vertical clips."
    : chosen || yt ? "Caption and headline as they'll be drawn. The words come from your video." : "Add a source to preview it here with your captions and headline.";
}

/* ---- send ---- */
function fail(msg) { $("#form-error").textContent = msg; show($("#form-error"), !!msg); }
$("#link-form").addEventListener("submit", async (e) => {
  e.preventDefault(); fail("");
  if (sending || $("#go").disabled) return;
  if (+val("#o-max") < +val("#o-min")) { $("#more").open = true; fail("The longest clip must be at least as long as the shortest."); $("#o-max").focus(); return; }
  if (chosen) { upload(); return; }
  const urls = inputs().map((i) => i.value.trim()).filter(Boolean);
  if (!urls.length) { fail("Paste a YouTube or Twitch link first, or choose a video file."); $("#url").focus(); return; }
  const btn = $("#go"); btn.disabled = true;
  try {
    const to = urls.length > 1 ? `#/b/${(await send("/api/batch", "POST", { urls, settings: settings() })).id}`
      : `#/p/${(await send("/api/projects", "POST", { url: urls[0], settings: settings() })).id}`;
    saveSettings(); inputs().slice(1).forEach((i) => i.parentElement.remove()); $("#url").value = ""; sync();
    location.hash = to;
  } catch (err) { fail(err.message); } finally { btn.disabled = false; }
});
document.addEventListener("keydown", (e) => { if ((e.metaKey || e.ctrlKey) && e.key === "Enter" && !$("#home").classList.contains("hidden") && !$("dialog[open]")) $("#link-form").requestSubmit(); });
function upload() {
  const fd = new FormData(); fd.append("file", chosen); fd.append("settings", JSON.stringify(settings()));
  const xhr = sending = new XMLHttpRequest(), bar = $("#upload-bar"), btn = $("#go"), t0 = Date.now();
  show($("#upload"), true); btn.disabled = true; btn.textContent = "Uploading…"; $("#file-clear").disabled = true;
  const at = (x) => { bar.firstElementChild.style.width = `${x}%`; bar.setAttribute("aria-valuenow", Math.round(x)); };
  at(0); $("#upload-txt").textContent = "";
  xhr.upload.onprogress = (ev) => {
    if (!ev.lengthComputable) return;
    const left = (Date.now() - t0) / 1000 * (ev.total - ev.loaded) / Math.max(1, ev.loaded); at(100 * ev.loaded / ev.total);
    $("#upload-txt").textContent = ev.loaded === ev.total ? "Saving…" : `${size(ev.loaded)} of ${size(ev.total)}${left > 3 ? ` · ${fmt(left)} left` : ""}`;
  };
  const done = () => { sending = null; show($("#upload"), false); btn.disabled = false; $("#file-clear").disabled = false; links(); };
  xhr.onload = () => {
    done();
    if (xhr.status === 200) { saveSettings(); pickFile(null); location.hash = `#/p/${JSON.parse(xhr.responseText).id}`; return; }
    if (xhr.status === 401) { location.replace("/login"); return; }
    let m; try { m = JSON.parse(xhr.responseText).detail; } catch { /* not JSON */ }
    fail(typeof m === "string" ? m : "Upload failed.");
  };
  xhr.onerror = () => { done(); fail("Upload failed. Is the app still running?"); };
  xhr.onabort = done;
  xhr.open("POST", "/api/projects/upload"); xhr.send(fd);
}
$("#upload-stop").addEventListener("click", () => sending?.abort());
addEventListener("beforeunload", (e) => { if (sending) e.preventDefault(); });

/* ---- below the workspace ---- */
let clipsKey = "";
export function drawHome(list) {
  const running = list.filter(isRunning).length, clips = list.reduce((t, p) => t + (p.source?.kind === "top" ? 0 : p.clip_count), 0);
  $("#home-line").textContent = !list.length ? "Paste a link or drop a file. You get captioned, ready-to-post clips, made entirely on this computer."
    : [running ? `${plural(running, "video")} in progress` : "", `${plural(clips, "clip")} from ${plural(list.length, "video")}`].filter(Boolean).join(" · ");
  show($("#howto"), !list.length); show($("#recent-sect"), list.length);
  patchCards($("#recent"), list.slice(0, 4).map((p) => ({ id: p.id, html: videoCard(p) })));
  const key = list.map((p) => `${p.id}${p.status}${p.clip_count}`).join();
  if (key === clipsKey) return;
  clipsKey = key;
  api("/api/clips").then((all) => {
    $("#latest-sect").hidden = !all.length;
    setHTML($("#latest"), all.slice(0, 12).map((c) => clipTile({ pid: c.project, n: c.n, version: c.version, len: clipLen(c), score: c.score, quote: c.quote, title: c.project_title })).join(""));
  }).catch(() => { clipsKey = ""; });
}
export function homeSkeleton() { if (!$("#recent").children.length) $("#recent").innerHTML = skeletons(4); }

stylePicker($("#o-style"));
addLink(); wireSeg(PF, sync); wireSeg(MODE, sync); loadSettings(); sync();
$("#link-form").addEventListener("change", sync);
$("#o-headline-text").addEventListener("input", monitor);
