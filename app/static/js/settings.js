// Settings: storage, clip picker learning, sign-out. Also the storage lines in the sidebar and library.
import { $, $$, api, send, ago, size, setHTML, show, plural } from "./core.js";
import { confirmBox, toast } from "./ui.js";

let at = 0, last = null;
const summary = (r) => `${size(r.usage.total)}${r.settings.max_gb ? ` of ${r.settings.max_gb} GB` : " used"}`;
function draw(r) {
  const s = r.settings, u = r.usage, cap = s.max_gb ? s.max_gb * 1024 ** 3 : u.total + u.free, pc = (x) => `${Math.max(x ? 0.6 : 0, Math.min(100, x / cap * 100)).toFixed(2)}%`;
  setHTML($("#side-disk"), `<span class="row between"><span>Storage</span><span class="mono">${summary(r)}</span></span><span class="meter"><i style="width:${pc(u.total)}"></i></span>`);
  $("#videos-storage").textContent = `Using ${summary(r)}. ${s.enabled && s.delete_after_days ? `Videos are deleted after ${plural(s.delete_after_days, "day")}.` : "Videos are kept until you delete them."}`;
  setHTML($("#st-meter"), `<div class="row between"><b class="big-num">${size(u.total)}</b><span class="dim">${s.max_gb ? `limit ${s.max_gb} GB` : "no limit"} · ${size(u.free)} free on this computer</span></div>
    <div class="meter tall"><i style="width:${pc(u.videos)}"></i><i class="b" style="width:${pc(u.models)}"></i></div>
    <div class="legend"><span><i></i>Videos and clips ${size(u.videos)}</span><span><i class="b"></i>Speech model ${size(u.models)}</span></div>`);
  if (!document.activeElement?.closest("#storage select, #storage input")) {
    $("#st-on").checked = s.enabled; $("#st-keep").value = String(s.keep_downloads_h); $("#st-days").value = String(s.delete_after_days); $("#st-max").value = String(s.max_gb);
  }
  ["#st-keep", "#st-days", "#st-max"].forEach((id) => ($(id).disabled = !s.enabled));
  const l = r.last || {}; if (l.freed && !$("#st-msg").textContent) $("#st-msg").textContent = `Last clean-up freed ${size(l.freed)} (${ago(l.at)}).`;
}
export async function loadStorage(maxAge = 60000) {  // measuring the folder isn't free
  if (last && Date.now() - at < maxAge) return;
  at = Date.now(); try { draw(last = await api("/api/storage")); } catch { /* shown again next time */ }
}
["#st-on", "#st-keep", "#st-days", "#st-max"].forEach((id) => $(id).addEventListener("change", async () => {
  try {
    draw(last = await send("/api/storage", "PUT", { enabled: $("#st-on").checked, keep_downloads_h: +$("#st-keep").value, delete_after_days: +$("#st-days").value, max_gb: +$("#st-max").value }));
    $("#st-msg").textContent = "Saved.";
  } catch (e) { $("#st-msg").textContent = e.message; }
}));
$("#st-clean").addEventListener("click", async (ev) => {
  const b = ev.currentTarget; b.disabled = true; $("#st-msg").textContent = "Cleaning up…";
  try {
    const r = await api("/api/storage/clean", { method: "POST" }), x = r.result; draw(last = r);
    $("#st-msg").textContent = x.freed ? [`Freed ${size(x.freed)}`, x.removed_videos && `removed ${plural(x.removed_videos, "old video")}`, x.removed_downloads && `removed ${plural(x.removed_downloads, "downloaded file")}`].filter(Boolean).join(" · ") : "Nothing to clean up right now.";
  } catch (e) { $("#st-msg").textContent = e.message; } finally { b.disabled = false; }
});

const SIGNAL = { react: "Reactions", hype: "Reaction words", speech: "Talking", spike: "Sudden peaks", loud: "Energy", scene: "On-screen action" };
async function loadLearning() {
  let l; try { l = await api("/api/learning"); } catch { return; }
  $("#learn-line").textContent = l.ratings ? `${plural(l.ratings, "rating")}: ${l.likes} liked, ${l.dislikes} disliked${l.active ? "" : `. ${3 - l.ratings} more to start learning`}` : "No ratings yet.";
  if (l.results) $("#learn-line").textContent += ` ${plural(l.results, "posted clip")} with YouTube results${l.results_active ? "" : `, ${l.min_results - l.results} more to learn from them`}.`;
  $("#learn-reset").disabled = !l.ratings;
  // Each weight is 0.4× to 2.5× the default; 1× sits in the middle of the bar.
  const pos = (v) => (Math.log(v) / Math.log(2.5) + 1) * 50;
  setHTML($("#learn-body"), l.tune ? `<p class="hint">How much each signal counts now, compared with the default.</p><dl class="signals tune">${Object.entries(l.tune).filter(([k]) => SIGNAL[k]).map(([k, v]) => { const p = pos(v); return `<div><dt>${SIGNAL[k]}</dt><dd><i class="${p < 50 ? "less" : ""}" style="left:${Math.min(50, p)}%;width:${Math.abs(p - 50)}%"></i></dd><dd class="mono">${v.toFixed(2)}×</dd></div>`; }).join("")}</dl>` : "");
}
$("#learn-reset").addEventListener("click", async () => {
  if (!(await confirmBox("Forget all your ratings? The clip picker goes back to its normal choices.", "Forget them", true))) return;
  try { await api("/api/learning", { method: "DELETE" }); toast("Ratings forgotten."); loadLearning(); } catch (e) { toast(e.message, true); }
});
$("#signout").addEventListener("click", async () => { try { await fetch("/api/logout", { method: "POST" }); } finally { location.replace("/login"); } });
api("/api/session").then((s) => show($("#account"), s.locked)).catch(() => {});  // only offer "Sign out" when password-locked
export function openSettings() { $("#st-msg").textContent = ""; loadStorage(0); loadLearning(); }
