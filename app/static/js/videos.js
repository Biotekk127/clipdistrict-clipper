// My videos: the library, and the video card that New clips and Top lists share. Also the page for several links.
import { $, $$, api, esc, nice, icon, ago, fmt, plural, setHTML, patchCards, show, pref, videos, isRunning, clipLen, clipName, refreshVideos } from "./core.js";
import { openMenu, setSeg, wireSeg, clipTile, deleteVideo, findAgain, toast } from "./ui.js";

const LABEL = { done: "Ready", failed: "Failed", queued: "Waiting" };
export const statusOf = (p) => p.status === "done" ? "done" : p.status === "failed" ? "failed" : "run";
export const statusLabel = (p) => LABEL[p.status] || "Working";
const kindOf = (p) => { const s = p.source || {}; return s.kind === "top" ? "trophy" : s.kind === "upload" ? "film" : /twitch/.test(s.url || "") ? "twitch" : /youtu/.test(s.url || "") ? "youtube" : "link"; };
export const skeletons = (n) => `<div class="vcard skel"><div class="pic"></div><div class="txt"><i></i><i></i></div></div>`.repeat(n);

export function videoCard(p) {
  const top = p.source?.kind === "top", run = isRunning(p), pct = Math.round((p.progress || 0) * 100);
  const line = p.status === "done" ? (top ? "Top list video" : plural(p.clip_count, "clip")) : p.status === "failed" ? (p.error || p.message) : p.message;
  return `<article class="vcard" data-id="${p.id}"><a class="hit" href="#/p/${p.id}" aria-label="${esc(p.title)}"></a>
    <div class="pic">${p.thumb ? `<img src="${esc(p.thumb)}" alt="" loading="lazy" decoding="async">` : `<span class="nopic">${icon(kindOf(p))}</span>`}
      ${p.status === "done" ? "" : `<span class="badge ${statusOf(p)}">${statusLabel(p)}${run && pct ? ` ${pct}%` : ""}</span>`}
      ${run ? `<div class="bar"><div style="width:${pct}%"></div></div>` : ""}</div>
    <div class="txt"><h3 title="${esc(p.title)}">${esc(nice(p.title))}</h3><p>${icon(kindOf(p))}<span class="ln" title="${esc(line)}">${esc(line)}</span><span class="when">${ago(p.created)}</span></p></div>
    <button class="btn quiet icon more" data-more="${p.id}" aria-haspopup="menu" aria-label="Actions for ${esc(p.title)}">${icon("ellipsis")}</button></article>`;
}
function menuFor(p) {
  const top = p.source?.kind === "top", run = isRunning(p), url = p.source?.url;
  const after = (ok) => ok && refreshVideos();
  return [
    { icon: "arrow-right", label: "Open", href: `#/p/${p.id}` },
    p.source?.batch && { icon: "layers", label: "Open the links it came with", href: `#/b/${p.source.batch}` },
    p.status === "done" && { icon: "download", label: top ? "Download" : "Download all clips", href: top ? `/api/projects/${p.id}/clips/top.mp4?download=1` : `/api/projects/${p.id}/zip` },
    !top && { icon: "refresh-cw", label: p.status === "failed" ? "Try again" : "Find clips again", disabled: run, run: () => findAgain(p).then(after) },
    url && { icon: "external-link", label: "Open original", href: url, external: true },
    { icon: "trash-2", label: "Delete", danger: true, disabled: run && p.status !== "queued", run: () => deleteVideo(p).then(after) },
  ];
}
const byId = (id) => videos.list?.find((p) => p.id === id);
document.addEventListener("click", (e) => { const b = e.target.closest("[data-more]"); const p = b && byId(b.dataset.more); if (p) openMenu(b, menuFor(p)); });
document.addEventListener("contextmenu", (e) => {
  const c = e.target.closest(".vcard[data-id]"), p = c && byId(c.dataset.id); if (!p) return;
  e.preventDefault(); openMenu(e.clientX || e.clientY ? { x: e.clientX, y: e.clientY } : $(".more", c), menuFor(p));
});

/* ---- library ---- */
const FILTERS = [["all", "All", () => true], ["ready", "Ready", (p) => p.status === "done" && p.source?.kind !== "top"], ["run", "Working", isRunning], ["failed", "Failed", (p) => p.status === "failed"], ["top", "Top lists", (p) => p.source?.kind === "top"]];
const SORT = { new: (a, b) => b.created - a.created, old: (a, b) => a.created - b.created, title: (a, b) => a.title.localeCompare(b.title), clips: (a, b) => b.clip_count - a.clip_count };
let filter = "all";
export function drawLibrary(list = videos.list) {
  if (!list) { $("#projects").innerHTML = skeletons(6); return; }
  show($("#v-tools"), list.length);
  const tabs = $("#v-filter");
  if (filter !== "all" && !list.some(FILTERS.find((f) => f[0] === filter)[2])) filter = "all";
  if (setHTML(tabs, FILTERS.map(([k, name, f]) => { const n = list.filter(f).length; return k === "all" || n ? `<button type="button" role="radio" data-v="${k}" class="${k === filter ? "on" : ""}">${name}<small>${n}</small></button>` : ""; }).join(""))) setSeg(tabs, filter);
  const q = $("#v-q").value.trim().toLowerCase(), f = FILTERS.find((x) => x[0] === filter)[2];
  const out = list.filter((p) => f(p) && (!q || p.title.toLowerCase().includes(q))).sort(SORT[$("#v-sort").value]);
  const box = $("#projects"); box.classList.toggle("aslist", pref.get("view", "grid") === "list");
  if (out.length) { patchCards(box, out.map((p) => ({ id: p.id, html: videoCard(p) }))); return; }
  patchCards(box, [{ id: "blank", html: list.length
    ? `<div class="blank" data-id="blank">${icon("search")}<b>No videos match</b><span>Try another word or filter.</span></div>`
    : `<div class="blank" data-id="blank">${icon("film")}<b>No videos yet</b><span>Videos you clip show up here with their clips and progress.</span><a class="btn primary" href="#/">Get your first clips</a></div>` }]);
}
wireSeg($("#v-filter"), (v) => { filter = v; drawLibrary(); });
wireSeg($("#v-view"), (v) => { pref.set("view", v); drawLibrary(); }); setSeg($("#v-view"), pref.get("view", "grid"));
$("#v-q").addEventListener("input", () => drawLibrary());
$("#v-sort").value = pref.get("sort", "new"); $("#v-sort").addEventListener("change", (e) => { pref.set("sort", e.target.value); drawLibrary(); });

/* ---- several links ---- */
export function clearBatch() { $("#b-list").replaceChildren(); }
export function drawBatch(bid, b) {
  const ps = b.projects, n = ps.length, st = ps[0].settings, ready = ps.reduce((t, p) => t + (p.clips || []).filter((c) => c.file).length, 0);
  const done = ps.filter((p) => p.status === "done").length, failed = ps.filter((p) => p.status === "failed").length, running = ps.some(isRunning);
  $("#b-title").textContent = plural(n, "link");
  $("#b-sub").textContent = [st.platform === "tiktok" ? "TikTok" : "YouTube Shorts", { marathon: "Long clips", series: "Part series" }[st.mode], st.fast && "Fast download",
    st.mode === "series" ? "one series per link" : `${plural(st.clips, "clip")} per link`].filter(Boolean).join(" · ");
  $("#b-kit").href = `/api/batch/${bid}/kit.zip`; $("#b-zip").href = `/api/batch/${bid}/zip`; show($("#b-kit"), ready); show($("#b-zip"), ready);
  $("#b-msg").textContent = running ? `${done} of ${n} videos done, ${plural(ready, "clip")} ready` : `${plural(ready, "clip")} ready from ${done} of ${n} videos${failed ? `. ${failed} failed: open it to see why.` : ""}`;
  const pct = running ? Math.min(0.99, ps.reduce((t, p) => t + (isRunning(p) ? p.progress * 0.9 : 1), 0) / n) : 1;
  $("#b-bar").style.width = `${Math.round(pct * 100)}%`; $("#b-pct").textContent = running && pct ? `${Math.round(pct * 100)}%` : ""; show($("#b-status"), running || failed);
  document.title = running ? `${Math.round(pct * 100)}% · ${n} links · ClipDistrict` : `${n} links · ClipDistrict`;
  ps.forEach((p, i) => {
    let el = $(`[data-id="${p.id}"]`, $("#b-list"));
    if (!el) { el = document.createElement("section"); el.className = "panel lane"; el.dataset.id = p.id; el.innerHTML = `<div class="lane-head"></div><div class="strip"></div>`; $("#b-list").append(el); }
    const line = p.status === "done" ? plural((p.clips || []).length, "clip") : p.status === "failed" ? p.error || p.message : p.message;
    setHTML($(".lane-head", el), `<div class="lane-pic">${p.thumb ? `<img src="${esc(p.thumb)}" alt="">` : icon(kindOf(p))}</div><div class="lane-txt"><h2 title="${esc(p.title)}">${i + 1}. ${esc(nice(p.title))}</h2><p class="meta"><span class="badge ${statusOf(p)}">${statusLabel(p)}</span> ${esc(line)}</p></div><a class="btn small" href="#/p/${p.id}">${(p.clips || []).length ? "Review clips" : "Open"}</a>
      ${isRunning(p) ? `<div class="bar"><div style="width:${Math.round(p.progress * 100)}%"></div></div>` : ""}`);
    const land = p.settings.format !== "vertical";
    setHTML($(".strip", el), (p.clips || []).map((c, k) => c.file ? clipTile({ pid: p.id, n: c.n, version: c.version, name: clipName(c, k), len: clipLen(c), score: c.score, quote: c.quote, landscape: land })
      : `<article class="tile${land ? " landscape" : ""}"><div class="tile-pic wait"><span class="spinner"></span></div><div class="tile-txt"><p class="q">${esc(c.quote ? `“${c.quote}”` : "Making this clip…")}</p><span class="dim">${clipName(c, k)} · Score ${c.score}</span></div></article>`).join(""));
  });
  return { running };
}
