// Interface pieces: toasts, confirm, menus, segmented controls, the caption style picker, clip tiles, command palette.
import { $, $$, api, esc, nice, icon, videos, identify, pref } from "./core.js";

export function toast(msg, err = false, href = "") {
  const t = document.createElement(href ? "a" : "div");
  t.className = `toast${err ? " err" : ""}`; if (href) t.href = href;
  t.innerHTML = `${icon(err ? "triangle-alert" : "check")}<span>${esc(msg)}</span>`;
  $("#toasts").append(t);
  setTimeout(() => t.remove(), err || href ? 7000 : 3200);
}

export function confirmBox(msg, ok = "OK", danger = false) {
  const d = $("#confirm");
  $("#confirm-msg").textContent = msg;
  const b = $("#confirm-ok"); b.textContent = ok; b.classList.toggle("danger", danger);
  d.returnValue = ""; d.showModal();
  return new Promise((res) => d.addEventListener("close", () => res(d.returnValue === "yes"), { once: true }));
}

/* One menu, used for "…" buttons and right-clicks. Popover gives light dismiss and Escape for free. */
const menu = $("#menu");
let menuFrom = null, pressed = null;
// A press outside closes the menu before the click arrives, so remember whose menu it was.
addEventListener("pointerdown", () => { pressed = menu.matches(":popover-open") ? menuFrom : null; }, true);
export function openMenu(at, items) {
  const again = at instanceof Element && (pressed === at || (menu.matches(":popover-open") && menuFrom === at)); pressed = null;
  if (again) { if (menu.matches(":popover-open")) menu.hidePopover(); return; }
  menuFrom = at;
  menu.innerHTML = "";
  items.filter(Boolean).forEach((it) => {
    const b = document.createElement(it.href ? "a" : "button");
    b.setAttribute("role", "menuitem"); b.className = it.danger ? "danger" : "";
    b.innerHTML = `${icon(it.icon)}<span>${esc(it.label)}</span>`;
    if (it.href) { b.href = it.href; if (it.external) { b.target = "_blank"; b.rel = "noopener"; } } else b.disabled = !!it.disabled;
    b.addEventListener("click", () => { menu.hidePopover(); it.run?.(); });
    menu.append(b);
  });
  menu.showPopover();
  const r = at instanceof Element ? at.getBoundingClientRect() : { left: at.x, right: at.x, top: at.y, bottom: at.y };
  const w = menu.offsetWidth, h = menu.offsetHeight;
  menu.style.left = `${Math.max(8, Math.min(innerWidth - w - 8, at instanceof Element ? r.right - w : r.left))}px`;
  menu.style.top = `${r.bottom + h + 14 > innerHeight ? Math.max(8, r.top - h - 6) : r.bottom + 6}px`;
  if (at instanceof Element) at.setAttribute("aria-expanded", "true");
  $("[role=menuitem]", menu)?.focus();
}
menu.addEventListener("toggle", (e) => {
  if (e.newState !== "closed") return;
  const from = menuFrom;
  if (from instanceof Element) { from.setAttribute("aria-expanded", "false"); if (menu.contains(document.activeElement) || document.activeElement === document.body) from.focus(); }
});
menu.addEventListener("keydown", (e) => {
  const all = $$("[role=menuitem]:not(:disabled)", menu), i = all.indexOf(document.activeElement);
  const to = { ArrowDown: i + 1, ArrowUp: i - 1, Home: 0, End: all.length - 1 }[e.key];
  if (to === undefined) return;
  e.preventDefault(); all.at(to % all.length)?.focus();
});

/* Radio-style button groups: click, or arrow keys like native radios. */
export const segValue = (el) => ($("[role=radio].on", el) || $("[role=radio]", el)).dataset.v;
export function setSeg(el, v) {
  $$("[role=radio]", el).forEach((b) => { const on = b.dataset.v === v; b.classList.toggle("on", on); b.setAttribute("aria-checked", on); b.tabIndex = on ? 0 : -1; });
}
export function wireSeg(el, change) {
  if (!$("[role=radio].on", el)) setSeg(el, $("[role=radio]", el)?.dataset.v); else setSeg(el, segValue(el));
  el.addEventListener("click", (e) => { const b = e.target.closest("[role=radio]"); if (b && el.contains(b)) { setSeg(el, b.dataset.v); change?.(b.dataset.v); } });
  el.addEventListener("keydown", (e) => {
    const d = { ArrowRight: 1, ArrowDown: 1, ArrowLeft: -1, ArrowUp: -1 }[e.key]; if (!d) return;
    e.preventDefault(); e.stopPropagation();
    const all = $$("[role=radio]", el), n = all[(all.findIndex((b) => b.classList.contains("on")) + d + all.length) % all.length];
    setSeg(el, n.dataset.v); n.focus(); change?.(n.dataset.v);
  });
}

/* Caption styles are easier to pick by eye. The <select> stays the real field; tiles show how the renderer
   really draws each style (images from tools/build_caption_previews.py). */
export const STYLE_NAMES = { highlight: "Yellow word", green: "Green word", pop: "TikTok pop", streamer: "Streamer", yellow: "Cartoon", clean: "Clean", box: "Dark box" };
export function stylePicker(select) {
  const box = document.createElement("div");
  box.className = "looks"; box.setAttribute("role", "radiogroup"); box.setAttribute("aria-label", select.getAttribute("aria-label") || "Caption style");
  box.innerHTML = [...select.options].map((o) => `<button type="button" role="radio" data-v="${o.value}" class="${o.selected ? "on" : ""}" title="${esc(o.text)}"><img src="/img/captions/${o.value}.webp" alt="" width="540" height="120" loading="lazy"><span>${STYLE_NAMES[o.value]}</span></button>`).join("");
  select.classList.add("hidden"); select.after(box);
  wireSeg(box, (v) => { select.value = v; select.dispatchEvent(new Event("change", { bubbles: true })); });
  select.syncPicker = () => setSeg(box, select.value);
  return box;
}

/* A clip as a tile: the poster, then a silent preview while you hover. Click to open it in the workspace. */
export function clipTile({ pid, n, version, name, len, score, quote, title, landscape }) {
  const src = `/api/projects/${pid}/clips/clip_${n}`;
  return `<article class="tile${landscape ? " landscape" : ""}" data-src="${src}.mp4?v=${version}">
    <a class="tile-pic" href="#/p/${pid}/${n}" aria-label="Open ${esc(name || "clip")}${title ? `, ${esc(title)}` : ""}"><img src="${src}.jpg?v=${version}" alt="" loading="lazy" decoding="async"><span class="tc">${len}</span></a>
    <div class="tile-txt"><p class="q">${esc(quote ? `“${quote}”` : title || "No speech")}</p>
      <div class="row between"><span class="dim">${esc([name, `Score ${score}`].filter(Boolean).join(" · "))}</span>
      <a class="btn quiet icon small" href="${src}.mp4?download=1" aria-label="Download this clip" data-tip="Download">${icon("download")}</a></div></div></article>`;
}
if (matchMedia("(hover: hover)").matches) {
  let timer = null, live = null;
  const stop = () => { clearTimeout(timer); live?.remove(); live = null; };
  document.addEventListener("pointerover", (e) => {
    const t = e.target.closest?.(".tile-pic"); if (live && live.parentElement === t) return;
    stop(); if (!t) return;
    timer = setTimeout(() => {
      const v = document.createElement("video");
      Object.assign(v, { muted: true, loop: true, playsInline: true, src: t.parentElement.dataset.src });
      live = v; t.append(v); v.play().catch(() => {});
    }, 260);
  });
  addEventListener("hashchange", stop);
}

/* Command palette: jump to a page or video, or paste a link from anywhere. */
const pal = $("#palette"), q = $("#pal-q"), list = $("#pal-list");
let hits = [], at = 0;
function results(text) {
  const t = text.trim().toLowerCase(), out = [];
  if (/^https?:\/\//.test(t)) return [{ icon: "scissors", label: "Get clips from this link", sub: identify(text)?.name || "", go: () => { location.hash = "#/"; dispatchEvent(new CustomEvent("cd:link", { detail: text.trim() })); } }];
  const pages = [["scissors", "New clips", "#/"], ["library", "My videos", "#/videos"], ["list-ordered", "Top lists", "#/top"], ["chart-line", "Performance", "#/performance"], ["settings", "Settings", "#/settings"]];
  const vids = (videos.list || []).filter((p) => !t || p.title.toLowerCase().includes(t)).slice(0, t ? 8 : 5)
    .map((p) => ({ icon: p.source?.kind === "top" ? "trophy" : "film", label: nice(p.title), sub: p.status === "done" ? "" : p.status === "failed" ? "Failed" : "Working", go: () => { location.hash = `#/p/${p.id}`; } }));
  const pg = pages.filter((x) => !t || x[1].toLowerCase().includes(t)).map(([i, label, h]) => ({ icon: i, label, sub: "Page", go: () => { location.hash = h; } }));
  return out.concat(t ? vids.concat(pg) : pg.concat(vids));
}
function drawPalette() {
  hits = results(q.value); at = Math.min(at, Math.max(0, hits.length - 1));
  list.innerHTML = hits.length ? hits.map((h, i) => `<div role="option" id="pal-${i}" data-i="${i}" aria-selected="${i === at}">${icon(h.icon)}<span>${esc(h.label)}</span><small>${esc(h.sub || "")}</small></div>`).join("") : `<p class="empty">No videos match “${esc(q.value)}”.</p>`;
  q.setAttribute("aria-activedescendant", hits.length ? `pal-${at}` : "");
  $(`#pal-${at}`)?.scrollIntoView({ block: "nearest" });
}
const run = (i) => { const h = hits[i]; if (!h) return; pal.close(); h.go(); };
export function openPalette() { if (pal.open || $("dialog[open]")) return; q.value = ""; at = 0; pal.showModal(); drawPalette(); }
q.addEventListener("input", () => { at = 0; drawPalette(); });
q.addEventListener("keydown", (e) => {
  if (e.key === "ArrowDown" || e.key === "ArrowUp") { e.preventDefault(); at = (at + (e.key === "ArrowDown" ? 1 : -1) + hits.length) % Math.max(1, hits.length); drawPalette(); }
  else if (e.key === "Enter") { e.preventDefault(); run(at); }
});
list.addEventListener("click", (e) => { const o = e.target.closest("[role=option]"); if (o) run(+o.dataset.i); });
pal.addEventListener("click", (e) => { if (e.target === pal) pal.close(); });
$("#open-palette").addEventListener("click", openPalette);

const mac = /Mac|iPhone|iPad/.test(navigator.platform);
$$("kbd[data-mod]").forEach((k) => { k.textContent = mac ? `⌘${k.dataset.mod}` : `Ctrl ${k.dataset.mod}`; });
document.addEventListener("keydown", (e) => { if ((e.metaKey || e.ctrlKey) && !e.altKey && !e.shiftKey && e.key.toLowerCase() === "k") { e.preventDefault(); pal.open ? pal.close() : openPalette(); } });
export const typing = (e) => e.metaKey || e.ctrlKey || e.altKey || !!e.target.closest?.("input:not([type=checkbox]), textarea, select, [contenteditable], dialog, [popover], [role=slider], [role=radio], [role=tab]");

/* Top list tray, kept in this browser until the list is made. */
export const tray = { get: () => pref.get("top", []), save(t) { pref.set("top", t.slice(0, 15)); trayCount(); },
  has: (pid, n) => tray.get().some((x) => x.kind === "clip" && x.project === pid && x.n === n),
  add(item) {
    const t = tray.get();
    if (item.kind === "clip" && tray.has(item.project, item.n)) return false;
    if (t.length >= 15) { toast("A Top list can have up to 15 moments.", true); return false; }
    t.push(item); tray.save(t); return true;
  } };
export function trayCount() { const n = tray.get().length; $("#tray-count").textContent = n || ""; }
// The label starts as the clip's quote, cut at a word boundary to fit (40 characters).
export function defaultLabel(c) {
  const t = (c.quote || "").replace(/[“”"]/g, "").trim() || c.category || (c.posts || {}).category || "";
  if (t.length <= 40) return t;
  const cut = t.slice(0, 39), sp = cut.lastIndexOf(" ");
  return (sp > 20 ? cut.slice(0, sp) : cut).replace(/[,.;:!?-]+$/, "") + "…";
}
export async function deleteVideo(p) {
  if (!(await confirmBox("Delete this video and all its clips from your computer?", "Delete", true))) return false;
  try { await api(`/api/projects/${p.id}`, { method: "DELETE" }); toast("Deleted."); return true; } catch (e) { toast(e.message, true); return false; }
}
export async function findAgain(p) {
  if (p.status !== "failed" && !(await confirmBox("Find clips in this video again? Its current clips will be replaced.", "Find again"))) return false;
  try { await api(`/api/projects/${p.id}/retry`, { method: "POST" }); return true; } catch (e) { toast(e.message, true); return false; }
}
