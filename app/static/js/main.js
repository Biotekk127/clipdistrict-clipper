// Routing, live updates and the app shell.
import { $, $$, api, esc, nice, show, setHTML, videos, refreshVideos, isRunning, plural } from "./core.js";
import { toast, trayCount } from "./ui.js";
import { drawHome, homeSkeleton } from "./studio.js";
import { drawLibrary, drawBatch, clearBatch } from "./videos.js";
import { drawProject, resetProject, openClip } from "./project.js";
import { openTop, drawMade } from "./toplist.js";
import { openPerformance } from "./performance.js";
import { openSettings, loadStorage } from "./settings.js";

const SECTIONS = { new: "#home", videos: "#videos", project: "#project", batch: "#batch", top: "#top", performance: "#performance", settings: "#settings" };
function route() {
  const h = location.hash; let m;
  if ((m = h.match(/^#\/p\/([a-f0-9]{12})(?:\/(\d+))?$/))) return { name: "project", id: m[1], n: +m[2] || null, nav: "videos" };
  if ((m = h.match(/^#\/b\/([a-f0-9]{12})$/))) return { name: "batch", id: m[1], nav: "videos" };
  const name = { "#/videos": "videos", "#/top": "top", "#/performance": "performance", "#/settings": "settings" }[h] || "new";
  return { name, nav: name };
}
let now = null, timer = null, turn = 0;

/* Sidebar: what's being worked on, wherever you are in the app. */
videos.subs.add((list, before) => {
  const jobs = list.filter(isRunning);
  show($("#side-work"), jobs.length);
  setHTML($("#side-jobs"), jobs.slice(0, 4).map((p) => `<a href="#/p/${p.id}"><span title="${esc(p.title)}">${esc(nice(p.title))}</span><small>${esc(p.message)}</small><span class="meter"><i style="width:${Math.round(p.progress * 100)}%"></i></span></a>`).join("") + (jobs.length > 4 ? `<a href="#/videos">${jobs.length - 4} more</a>` : ""));
  const was = new Map((before || []).map((p) => [p.id, p]));
  list.forEach((p) => { // tell you when something finishes while you're on another page
    const b = was.get(p.id); if (!b || !isRunning(b) || isRunning(p) || (now?.name === "project" && now.id === p.id) || now?.name === "batch") return;
    toast(p.status === "failed" ? `“${nice(p.title)}” failed.` : `“${nice(p.title)}” is ready${p.source?.kind === "top" ? "" : `: ${plural(p.clip_count, "clip")}`}.`, p.status === "failed", `#/p/${p.id}`);
  });
  if (now?.name === "new") drawHome(list);
  if (now?.name === "videos") drawLibrary(list);
  if (now?.name === "top") drawMade(list);
});

/* One loop keeps the open page current. `turn` drops answers that arrive after you've moved on. */
export async function go() {
  clearTimeout(timer);
  const mine = ++turn, r = now; let busy = false;
  try {
    if (r.name === "project") {
      const p = await api(`/api/projects/${r.id}`); if (mine !== turn) return;
      drawProject(p, r.n); busy = isRunning(p);
      refreshVideos(busy ? 6000 : 15000).catch(() => {});
    } else if (r.name === "batch") {
      const b = await api(`/api/batch/${r.id}`); if (mine !== turn) return;
      busy = drawBatch(r.id, b).running; refreshVideos(15000).catch(() => {});
    } else busy = (await refreshVideos()).some(isRunning);
  } catch (e) {
    if (mine !== turn) return;
    if (e.status === 404) { toast("That video isn't here any more.", true); location.hash = "#/videos"; return; }
    offline(true); timer = setTimeout(go, 4000); return;
  }
  if (mine !== turn) return;
  offline(false); loadStorage();
  timer = setTimeout(go, busy ? 1500 : 8000);
}
let down = false;
function offline(yes) { if (yes && !down) toast("Can't reach the app. Trying again…", true); down = yes; }

function open() {
  const r = route(), same = now && r.name === "project" && now.name === "project" && now.id === r.id;
  if (same) { now = r; if (r.n) openClip(r.n); return; }
  if (now?.name === "project" || r.name === "project") resetProject();
  if (r.name === "batch") clearBatch();
  now = r;
  Object.entries(SECTIONS).forEach(([k, id]) => show($(id), k === r.name));
  $$(".nav a").forEach((a) => { if (a.dataset.nav === r.nav) a.setAttribute("aria-current", "page"); else a.removeAttribute("aria-current"); });
  document.title = { videos: "My videos · ClipDistrict", top: "Top lists · ClipDistrict", performance: "Performance · ClipDistrict", settings: "Settings · ClipDistrict" }[r.name] || "ClipDistrict";
  trayCount(); scrollTo(0, 0);
  if (r.name === "new") { if (videos.list) drawHome(videos.list); else homeSkeleton(); }
  if (r.name === "videos") drawLibrary();
  if (r.name === "top") openTop();
  if (r.name === "performance") openPerformance();
  if (r.name === "settings") openSettings();
  go();
}
addEventListener("hashchange", open);
document.addEventListener("visibilitychange", () => { if (!document.hidden) go(); });
open();
