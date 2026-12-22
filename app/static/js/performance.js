// Performance: how posted videos did on YouTube, what the good ones share, and what the clip picker took from it.
import { $, $$, api, send, esc, icon, fmt, ago, plural, setHTML, show, pref } from "./core.js";
import { toast, confirmBox, openMenu, wireSeg, setSeg, segValue } from "./ui.js";

const nf = new Intl.NumberFormat("en", { notation: "compact", maximumFractionDigits: 1 }), num = (n) => (n == null ? "–" : nf.format(n)), full = (n) => Number(n).toLocaleString("en");
const day = (t) => new Date(t * 1000).toLocaleDateString("en", { month: "short", day: "numeric", year: new Date(t * 1000).getFullYear() === new Date().getFullYear() ? undefined : "numeric" });
const times = (x) => `${x >= 10 ? Math.round(x) : x.toFixed(1)}×`;
const zone = Intl.DateTimeFormat().resolvedOptions().timeZone || "";
let st = null, rep = null, timer = null, open = null;
const here = () => !$("#performance").classList.contains("hidden");

export async function openPerformance() { if (!st) setHTML($("#perf"), `<div class="blank"><span class="spinner"></span></div>`); await load(); }
async function load() {
  clearTimeout(timer);
  try {
    st = await api("/api/youtube");
    rep = st.connected && st.channel ? await api(`/api/performance?tz=${encodeURIComponent(zone)}`) : null;
  } catch (e) { if (!st) setHTML($("#perf"), `<div class="note err">${icon("triangle-alert")}<span>${esc(e.message)}</span></div>`); return; }
  draw();
  if (st.syncing && here()) timer = setTimeout(load, 2000);
}

function draw() {
  const c = st.channel;
  show($("#yt-sync"), st.connected); show($("#yt-more"), st.configured && !st.client_from_env || st.connected);
  $("#yt-sync").disabled = st.syncing; $("#yt-sync span").textContent = st.syncing ? "Updating…" : "Update";
  setHTML($("#perf-sub"), c ? `${esc(c.title)}${c.subs == null ? "" : ` · ${plural(num(c.subs), "subscriber").replace(/^1 subscribers/, "1 subscriber")}`} · updated ${ago(st.synced_at)}` : "See how your posted videos did, and let the results teach the clip picker.");
  const err = st.error ? `<div class="note err">${icon("triangle-alert")}<span>${esc(st.error)}</span>${st.configured && !st.syncing ? `<button class="btn small" data-yt="connect">Connect again</button>` : ""}</div>` : "";
  if (!st.connected) { setHTML($("#perf"), err + (st.configured ? connectCard() : setupCard())); return; }
  if (!rep) { setHTML($("#perf"), err || `<div class="blank"><span class="spinner"></span><b>Reading your channel</b><span>The first time takes up to a minute.</span></div>`); return; }
  if (!$("#pv-list")) { // the frame is drawn once, so updates never reset the search box or the chart range
    setHTML($("#perf"), `<div id="pf-err"></div><div class="kpis" id="pf-kpis"></div>
      <div class="pf-top"><div class="panel"><div class="row between"><h2>Views per day</h2><div class="seg" id="pf-range" role="radiogroup" aria-label="Period"><button type="button" role="radio" data-v="28">28 days</button><button type="button" role="radio" data-v="90">90 days</button></div></div><div class="chart" id="pf-chart"></div></div>
        <div class="panel" id="pf-learn"></div></div>
      <div class="sect"><div class="sect-head"><h2>What works on your channel</h2><button class="btn small" id="pf-use">Use these for new clips</button></div><div id="pf-patterns"></div></div>
      <div class="sect"><div class="sect-head"><h2>Your videos</h2></div>
        <div class="tools"><label class="field-search">${icon("search")}<input type="search" id="pv-q" placeholder="Search by title" aria-label="Search posted videos"></label>
          <div class="seg" id="pv-filter" role="radiogroup" aria-label="Show"></div>
          <select id="pv-sort" aria-label="Sort by"><option value="new">Newest first</option><option value="times">Best against usual</option><option value="views">Most views</option><option value="watched">Most watched through</option></select></div>
        <div id="pv-list"></div></div>
      <p class="footnote">Views, watch time and subscribers come from YouTube. “Against your usual”, “What works” and what the picker learned are worked out by ClipDistrict, not by YouTube. Analytics run 2 to 3 days behind.</p>`);
    setSeg($("#pf-range"), pref.get("perfRange", "28")); wireSeg($("#pf-range"), (v) => { pref.set("perfRange", v); chart(); });
    wireSeg($("#pv-filter"), list); $("#pv-q").addEventListener("input", list); $("#pv-sort").addEventListener("change", list);
    $("#pf-use").addEventListener("click", useSettings);
  }
  setHTML($("#pf-err"), err); kpis(); chart(); learning(); patterns(); filters(); list();
}

/* ---- connecting ---- */
const setupCard = () => `<div class="panel setup"><div><h2>Connect your YouTube channel</h2>
  <p class="hint">YouTube only shares a channel's numbers with an app its owner has registered, so you make a free one of your own. It takes about 10 minutes, once. The app gets read-only access: it can't post, change or delete anything.</p></div>
  <ol class="steps-list">
    <li><b>Make a Google project and turn on two APIs</b><span>In the same project, press Enable on <a href="https://console.cloud.google.com/apis/library/youtube.googleapis.com" target="_blank" rel="noopener">YouTube Data API v3</a> and on <a href="https://console.cloud.google.com/apis/library/youtubeanalytics.googleapis.com" target="_blank" rel="noopener">YouTube Analytics API</a>.</span></li>
    <li><b>Set up the sign-in screen</b><span>Open <a href="https://console.cloud.google.com/auth/overview" target="_blank" rel="noopener">Google Auth Platform</a>, choose External, and fill in a name and your email. Then press Publish app under Audience. While it's in Testing, Google signs you out every 7 days.</span></li>
    <li><b>Create a client</b><span>Under Clients, create one of the type Web application and add this as an authorised redirect URI, exactly:</span>
      <span class="copyline"><code id="yt-uri">${esc(st.redirect_uri)}</code><button class="btn small" type="button" data-yt="copy">${icon("copy")}Copy</button></span></li>
    <li><b>Paste what Google gives you</b><form id="yt-client" class="two" autocomplete="off"><label>Client ID<input class="mono" id="yt-id" required spellcheck="false" autocomplete="off" placeholder="….apps.googleusercontent.com"></label><label>Client secret<input class="mono" id="yt-secret" type="password" required autocomplete="off"></label>
      <p class="error hidden" id="yt-err" role="alert"></p><button class="btn primary">Save and connect</button></form></li>
  </ol></div>`;
const connectCard = () => `<div class="blank panel">${icon("youtube")}<b>Your Google app is saved</b><span>Sign in with the Google account that owns the channel and leave both permissions ticked. Google will say it hasn't verified the app. That's expected: the app is yours. Choose Advanced, then continue.</span><button class="btn primary" data-yt="connect">Connect YouTube</button></div>`;
async function connect() { try { location.href = (await api("/api/youtube/connect", { method: "POST" })).url; } catch (e) { toast(e.message, true); } }
$("#perf").addEventListener("submit", async (e) => {
  if (e.target.id !== "yt-client") return;
  e.preventDefault(); const er = $("#yt-err"); show(er, false);
  try { await send("/api/youtube/client", "PUT", { id: $("#yt-id").value, secret: $("#yt-secret").value }); await connect(); } catch (x) { er.textContent = x.message; show(er, true); }
});
$("#perf").addEventListener("click", (e) => {
  const a = e.target.closest("[data-yt]")?.dataset.yt;
  if (a === "connect") connect();
  if (a === "copy") navigator.clipboard.writeText($("#yt-uri").textContent).then(() => toast("Copied."), () => getSelection().selectAllChildren($("#yt-uri")));
  const v = e.target.closest("[data-vid]"); if (v) detail(v.dataset.vid);
});
$("#yt-sync").addEventListener("click", async () => { try { await api("/api/youtube/sync", { method: "POST" }); $("#yt-sync").disabled = true; setTimeout(load, 300); } catch (e) { toast(e.message, true); } });
$("#yt-more").addEventListener("click", (e) => openMenu(e.currentTarget, [
  st.connected && { icon: "log-out", label: "Disconnect channel", run: () => leave(false) },
  !st.client_from_env && { icon: "trash-2", label: "Remove Google app too", danger: true, run: () => leave(true) }]));
async function leave(all) {
  if (!(await confirmBox(`Disconnect YouTube? The numbers, the links to your clips and what the picker learned from them are deleted from this computer${all ? ", and so are the client ID and secret" : ""}. Your videos on YouTube aren't touched.`, "Disconnect", true))) return;
  try { await api(`/api/youtube?forget_client=${all}`, { method: "DELETE" }); toast("Disconnected."); $("#perf").innerHTML = ""; setHTML($("#perf"), " "); load(); } catch (e) { toast(e.message, true); }
}

/* ---- numbers ---- */
function kpis() {
  const d = rep.days, now = d.slice(-28), was = d.slice(-56, -28), sum = (a, k) => a.reduce((x, y) => x + y[k], 0);
  const tile = (name, k, f = num) => { const a = sum(now, k), b = sum(was, k), p = b > 0 && was.length === 28 ? Math.round((a / b - 1) * 100) : null;
    return `<div><span class="dim">${name}</span><b>${f(a)}</b><small>${p == null ? "last 28 days" : `<span class="${p < 0 ? "down" : "up"}">${icon(p < 0 ? "arrow-down" : "arrow-up")}${Math.abs(p)}%</span> on the 28 days before`}</small></div>`; };
  const sh = rep.videos.filter((v) => v.kind === "short" && v.settled).map((v) => v.views).sort((a, b) => a - b), mid = sh.length ? sh[sh.length >> 1] : null;
  setHTML($("#pf-kpis"), tile("Views", "views") + tile("Hours watched", "minutes", (m) => num(m / 60)) + tile("New subscribers", "subs") + `<div><span class="dim">Your usual Short</span><b>${num(mid)}</b><small>${mid == null ? "no Shorts yet" : `views, middle of ${sh.length}`}</small></div>`);
}
function chart() {
  const d = rep.days.slice(-Number(segValue($("#pf-range"))));
  lineChart($("#pf-chart"), d.map((x) => ({ y: x.views, tip: `<b>${full(x.views)}</b> views`, x: new Date(`${x.day}T12:00`).toLocaleDateString("en", { month: "short", day: "numeric" }) })), "No views in this period yet.", "Views per day");
}
const drawn = new Map();  // charts on screen, to redraw when the window changes size
/* One line, one axis. Move over it, or focus it and use the arrow keys. */
function lineChart(el, pts, empty, label, { h = 200, pct = false } = {}) {
  drawn.set(el, () => lineChart(el, pts, empty, label, { h, pct }));
  if (pts.length < 2) { el.innerHTML = `<p class="empty">${empty}</p>`; return; }
  const w = Math.max(280, el.clientWidth), L = 44, B = 24, T = 8, raw = Math.max(...pts.map((p) => p.y), pct ? 1 : 4), mag = 10 ** Math.floor(Math.log10(raw / 2)), step = pct ? 0.5 : [1, 2, 2.5, 5, 10].map((m) => m * mag).find((s) => s * 3 >= raw) || mag * 10, top = pct ? Math.max(1, Math.ceil(raw / 0.5) * 0.5) : Math.ceil(raw / step) * step;
  const X = (i) => L + i / (pts.length - 1) * (w - L - 8), Y = (v) => T + (1 - v / top) * (h - T - B), line = pts.map((p, i) => `${i ? "L" : "M"}${X(i).toFixed(1)} ${Y(p.y).toFixed(1)}`).join(""), show_ = pct ? (v) => `${Math.round(v * 100)}%` : num;
  const ticks = []; for (let v = 0; v <= top + 1e-9; v += step) ticks.push(v);
  const marks = [0, 1, 2, 3].map((k) => Math.round(k / 3 * (pts.length - 1)));
  el.innerHTML = `<svg width="${w}" height="${h}" tabindex="0" role="img" aria-label="${esc(label)}. Highest ${show_(Math.max(...pts.map((p) => p.y)))}, latest ${show_(pts.at(-1).y)}.">
    ${ticks.map((v) => `<line class="grid" x1="${L}" x2="${w - 8}" y1="${Y(v)}" y2="${Y(v)}"/><text x="${L - 9}" y="${Y(v) + 4}" text-anchor="end">${show_(v)}</text>`).join("")}
    ${marks.map((i, k) => `<text x="${X(i)}" y="${h - 4}" text-anchor="${k === 0 ? "start" : k === 3 ? "end" : "middle"}">${esc(pts[i].x)}</text>`).join("")}
    <path class="area" d="${line}L${X(pts.length - 1)} ${Y(0)}L${L} ${Y(0)}Z"/><path class="line" d="${line}"/><g class="cur" visibility="hidden"><line y1="${T}" y2="${h - B}"/><circle r="4.5"/></g></svg><div class="tip hidden"></div>`;
  const svg = $("svg", el), cur = $(".cur", el), tip = $(".tip", el); let at = pts.length - 1;
  const point = (i) => { at = Math.max(0, Math.min(pts.length - 1, i)); const x = X(at), y = Y(pts[at].y); cur.setAttribute("visibility", "visible"); $("line", cur).setAttribute("x1", x); $("line", cur).setAttribute("x2", x); $("circle", cur).setAttribute("cx", x); $("circle", cur).setAttribute("cy", y);
    tip.innerHTML = `${pts[at].tip}<small>${esc(pts[at].x)}</small>`; show(tip, true); tip.style.left = `${Math.max(0, Math.min(w - tip.offsetWidth, x - tip.offsetWidth / 2))}px`; tip.style.top = `${Math.max(0, y - tip.offsetHeight - 14)}px`; };
  const off = () => { cur.setAttribute("visibility", "hidden"); show(tip, false); };
  svg.addEventListener("pointermove", (e) => point(Math.round((e.clientX - svg.getBoundingClientRect().left - L) / (w - L - 8) * (pts.length - 1)))); svg.addEventListener("pointerleave", off); svg.addEventListener("blur", off); svg.addEventListener("focus", () => svg.matches(":focus-visible") && point(at));
  svg.addEventListener("keydown", (e) => { const d = { ArrowLeft: -1, ArrowRight: 1 }[e.key]; if (d) { e.preventDefault(); point(at + d); } });
}
let rz = null; addEventListener("resize", () => { clearTimeout(rz); rz = setTimeout(() => { drawn.forEach((again, el) => { if (!el.isConnected) drawn.delete(el); else if (el.clientWidth) again(); }); }, 150); });

/* ---- what it learned ---- */
const SIGNAL = { react: "Reactions", hype: "Reaction words", speech: "Talking", spike: "Sudden peaks", loud: "Energy", scene: "On-screen action" };
function learning() {
  const l = rep.learning, p = rep.picker, t = l.tune && Object.entries(l.tune).filter(([k]) => SIGNAL[k]).sort((a, b) => b[1] - a[1]), up = t?.filter(([, v]) => v >= 1.1).slice(0, 2).map(([k]) => SIGNAL[k].toLowerCase()), dn = t?.filter(([, v]) => v <= 0.9).slice(-2).map(([k]) => SIGNAL[k].toLowerCase());
  const state = l.results_active ? `<p>It now ${up.length ? `looks more for <b>${up.join(" and ")}</b>` : "keeps its normal balance"}${dn.length ? `${up.length ? " and" : ", but"} less for <b>${dn.join(" and ")}</b>` : ""}.</p><p class="hint">Learned from ${plural(l.results, "posted clip")}${l.ratings ? ` and ${plural(l.ratings, "rating")}` : ""}. Used for every new video.</p>`
    : `<p>It starts learning at ${l.min_results} posted clips with results. You have ${l.results}.</p><div class="meter"><i style="width:${l.results / l.min_results * 100}%"></i></div><p class="hint">A clip counts once it's matched to its YouTube video, 3 days old, and you have ${rep.min_videos} or more videos of its kind to compare with.</p>`;
  const check = p.wins == null ? "" : `<div class="fact"><span>Does its score predict views?</span><span>${p.wins >= 0.6 ? "Yes, so far" : p.wins <= 0.4 ? "No, the opposite" : "Not really"}</span></div><p class="hint">Clips it scored higher did better ${Math.round(p.wins * 100)}% of the time, across ${p.n} clips. 50% is a coin flip.</p>`;
  setHTML($("#pf-learn"), `<h2>What the clip picker learned</h2>${state}${check}`);
}
function patterns() {
  const p = rep.patterns, n = rep.videos.filter((v) => v.result != null).length;
  show($("#pf-use"), Object.keys(rep.suggested).length);
  if (!p.length) { setHTML($("#pf-patterns"), `<div class="blank panel">${icon("chart-line")}<b>${n ? "No clear pattern yet" : "Not enough videos to compare yet"}</b><span>${n ? `Across ${plural(n, "video")}, nothing did better often enough to rule out luck.` : `This needs ${rep.min_videos} public videos of one kind that are at least 3 days old.`}</span></div>`); return; }
  setHTML($("#pf-patterns"), `<div class="pats">${p.map((x) => { const g = x.groups, max = Math.max(...g.map((y) => y.times)); return `<article class="panel"><div class="row between"><h3>${esc(x.label)}</h3><span class="tag${x.clear ? " on" : ""}">${x.clear ? "Clear" : "Early sign"}</span></div><p class="big">${esc(g[0].name)}</p>
    <dl class="cmp">${g.map((y, i) => `<div><dt>${esc(y.name)}</dt><dd><i class="${i ? "" : "best"}" style="width:${Math.max(2, y.times / max * 100)}%"></i></dd><dd><b class="mono">${times(y.times)}</b> <small>${plural(y.n, "video")}</small></dd></div>`).join("")}</dl></article>`; }).join("")}</div>
    <p class="hint">1.0× is your usual for a video of the same age, in views that weren't scrolled past. Groups are ranked by that and by how much of the video people watched. These are patterns, not proof: change one thing at a time and see if it holds.</p>`);
}
function useSettings() { dispatchEvent(new CustomEvent("cd:settings", { detail: rep.suggested })); location.hash = "#/"; toast("Set to what works on your channel."); }

/* ---- the videos ---- */
const FILTERS = { all: ["All", () => true], short: ["Shorts", (v) => v.kind === "short"], clip: ["From ClipDistrict", (v) => v.clip], ask: ["To match", (v) => v.maybe.length] };
function filters() {
  const el = $("#pv-filter"), was = $(".on", el)?.dataset.v || "all";
  const use = Object.entries(FILTERS).map(([k, [n, f]]) => [k, n, rep.videos.filter(f).length]).filter(([k, , c]) => k === "all" || c);
  if (setHTML(el, use.map(([k, n, c]) => `<button type="button" role="radio" data-v="${k}">${n} <small>${c}</small></button>`).join(""))) setSeg(el, use.some(([k]) => k === was) ? was : "all");
}
const versus = (v) => { // 1× in the middle, 4× and ¼× at the ends
  if (v.times == null) return `<span class="vs"><span class="dim">${v.privacy !== "public" ? esc(v.privacy[0].toUpperCase() + v.privacy.slice(1)) : v.settled ? "Too few to compare" : "Still counting"}</span></span>`;
  const p = Math.max(-1, Math.min(1, Math.log2(Math.max(v.times, 0.01)) / 2)) * 50;
  return `<span class="vs"><span class="vbar"><i class="${p < 0 ? "less" : ""}" style="left:${p < 0 ? 50 + p : 50}%;width:${Math.max(1, Math.abs(p))}%"></i></span><b class="mono">${times(v.times)}</b></span>`; };
let shown = 40;
function list(e) {
  if (e) shown = 40;
  const q = $("#pv-q").value.trim().toLowerCase(), f = FILTERS[segValue($("#pv-filter"))]?.[1] || FILTERS.all[1], key = { new: (v) => v.published, times: (v) => v.times ?? -1, views: (v) => v.views, watched: (v) => v.watched_pct ?? -1 }[$("#pv-sort").value];
  const vs = rep.videos.filter((v) => f(v) && (!q || v.title.toLowerCase().includes(q))).sort((a, b) => key(b) - key(a));
  setHTML($("#pv-list"), vs.length ? `<div class="pv head" aria-hidden="true"><span></span><span>Video</span><span class="r">Views</span><span class="r">Watched</span><span>Against your usual</span></div>${vs.slice(0, shown).map((v) => `<button type="button" class="pv" data-vid="${v.id}"><span class="pv-pic">${v.thumb ? `<img src="${esc(v.thumb)}" alt="" loading="lazy" decoding="async">` : ""}<span class="tc">${fmt(v.duration)}</span></span>
    <span class="pv-txt"><b>${esc(v.title)}</b><small>${day(v.published)}${v.clip ? ` · ${icon("scissors")}Clip ${v.clip.n}` : v.maybe.length ? ` · <em>Is this your clip?</em>` : ""}</small></span>
    <span class="r mono" data-l="views">${num(v.views)}</span><span class="r mono" data-l="watched">${v.watched_pct == null ? "–" : `${Math.round(v.watched_pct)}%`}</span>${versus(v)}</button>`).join("")}${vs.length > shown ? `<button class="btn" id="pv-more">Show more</button>` : ""}` : `<div class="blank"><b>${rep.videos.length ? "No videos match" : "No uploads on this channel yet"}</b></div>`);
}
$("#perf").addEventListener("click", (e) => { if (e.target.id === "pv-more") { shown += 40; list(); } });

/* ---- one video ---- */
const SOURCE = { SHORTS: "Shorts feed", SUBSCRIBER: "Home and subscriptions", YT_SEARCH: "YouTube search", RELATED_VIDEO: "Suggested videos", SHORTS_CONTENT_LINKS: "Links in Shorts", VIDEO_REMIXES: "Remixes", YT_CHANNEL: "Your channel page", YT_OTHER_PAGE: "Other YouTube pages", EXT_URL: "Other websites and apps", NO_LINK_OTHER: "Direct or unknown", NO_LINK_EMBEDDED: "Embedded players", NOTIFICATION: "Notifications", PLAYLIST: "Playlists", HASHTAGS: "Hashtag pages", SOUND_PAGE: "Sound pages", ADVERTISING: "Ads", END_SCREEN: "End screens", LIVE_REDIRECT: "Live redirects" };
const dlg = $("#yt-video");
dlg.addEventListener("click", (e) => { if (e.target === dlg || e.target.closest("[data-close]")) dlg.close(); });
async function detail(id) {
  const v = rep.videos.find((x) => x.id === id); if (!v) return; open = id;
  const fact = (n, x) => `<div><span class="dim">${n}</span><b>${x}</b></div>`;
  dlg.innerHTML = `<header><div><h2>${esc(v.title)}</h2><p class="hint">${day(v.published)} · ${fmt(v.duration)} · <a href="https://www.youtube.com/watch?v=${v.id}" target="_blank" rel="noopener">Open on YouTube</a></p></div><button class="btn quiet icon small" data-close aria-label="Close">${icon("x")}</button></header>
    <div class="facts">${fact("Views", full(v.views))}${v.engaged == null ? "" : fact("Kept watching", full(v.engaged))}${fact("Likes", full(v.likes))}${fact("Comments", full(v.comments))}${v.shares == null ? "" : fact("Shares", full(v.shares))}${v.subs == null ? "" : fact("Subscribers", full(v.subs))}</div>
    <div id="yv-clip"></div>
    <h3>Who's still watching</h3><div class="chart" id="yv-curve"><p class="empty">Loading…</p></div><p class="hint" id="yv-say"></p>
    <h3>Where viewers came from</h3><div id="yv-src"><p class="empty">Loading…</p></div>`;
  clipBox(v); if (!dlg.open) dlg.showModal();
  let d; try { d = await api(`/api/performance/${id}`); } catch (e) { if (open === id) { $("#yv-curve", dlg).innerHTML = `<p class="empty">${esc(e.message)}</p>`; $("#yv-src", dlg).innerHTML = ""; } return; }
  if (open !== id || !dlg.open) return;
  lineChart($("#yv-curve"), d.retention.map(([r, y]) => ({ y, x: fmt(r * v.duration), tip: `<b>${Math.round(y * 100)}%</b> watching` })), "YouTube has no viewer curve for this video yet. It needs some views first.", "Share of viewers still watching", { h: 170, pct: true });
  $("#yv-say").textContent = say(d.retention, v);
  const total = d.sources.reduce((a, [, n]) => a + n, 0);
  $("#yv-src").innerHTML = total ? `<dl class="cmp wide">${d.sources.slice(0, 6).map(([k, n]) => `<div><dt>${esc(SOURCE[k] || k.toLowerCase().replaceAll("_", " "))}</dt><dd><i class="best" style="width:${Math.max(1, n / d.sources[0][1] * 100)}%"></i></dd><dd class="mono">${Math.round(n / total * 100)}%</dd></div>`).join("")}</dl>` : `<p class="empty">No sources reported yet.</p>`;
}
/* The sharpest loss, in words. The first moments always lose people, so the start is judged on its own. */
function say(c, v) {
  if (c.length < 20) return "";
  const at = (s) => c.reduce((a, b) => (Math.abs(b[0] * v.duration - s) < Math.abs(a[0] * v.duration - s) ? b : a)), out = [], three = at(3), first = c[0][1];
  if (v.duration > 8 && first > 0) out.push(`${Math.round(Math.min(1, three[1] / first) * 100)}% of the viewers who started were still there after 3 seconds.`);
  let worst = [0, 0]; const w = Math.max(2, Math.round(c.length / 20));
  for (let i = 0; i + w < c.length; i++) if (c[i][0] * v.duration > 3 && c[i][0] < 0.92) { const d = c[i][1] - c[i + w][1]; if (d > worst[0]) worst = [d, c[i][0] * v.duration]; }
  if (worst[0] > 0.06) out.push(`The biggest drop after that starts at ${fmt(worst[1])}.`);
  return out.join(" ");
}
function clipBox(v) {
  const c = v.clip, name = (x) => `Clip ${x.n} from ${esc(x.video)}`;
  $("#yv-clip", dlg).innerHTML = c ? `<div class="note">${icon("scissors")}<span>${c.exists ? `<a href="#/p/${c.project}/${c.n}" data-close>${name(c)}</a>` : `${name(c)} (deleted since)`}. The picker scored it ${Math.round(c.score)}.</span><button class="btn small quiet" data-link="">Not this clip</button></div>`
    : v.maybe.length ? `<div class="ask"><b>Is this one of your clips?</b>${v.maybe.map((m) => `<button class="btn" data-link="${m.key}"><span>${name(m)}${m.quote ? `: “${esc(m.quote)}”` : ""}</span><small class="mono">${fmt(m.duration)}</small></button>`).join("")}<button class="btn quiet small" data-link="">None of these</button></div>` : "";
}
dlg.addEventListener("click", async (e) => {
  const b = e.target.closest("[data-link]"); if (!b) return;
  try { await send(`/api/performance/${open}/clip`, "PUT", { key: b.dataset.link || null }); await load(); const v = rep.videos.find((x) => x.id === open); if (v) clipBox(v); toast(b.dataset.link ? "Matched. The picker learns from it once it has results." : "Got it."); } catch (x) { toast(x.message, true); }
});
