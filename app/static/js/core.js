// Shared helpers: API calls, formatting, icons and a tiny store for the list of videos.
export const $ = (s, el = document) => el.querySelector(s);
export const $$ = (s, el = document) => [...el.querySelectorAll(s)];
export const RUNNING = ["queued", "downloading", "preparing", "transcribing", "analyzing", "rendering"];
export const isRunning = (p) => RUNNING.includes(p.status);

export async function api(path, opts = {}) {
  const json = opts.body && !(opts.body instanceof FormData);
  const r = await fetch(path, { headers: json ? { "Content-Type": "application/json" } : {}, ...opts });
  if (r.status === 401) { location.replace("/login"); throw new Error("Sign in required."); }
  if (!r.ok) {
    let msg = `Error ${r.status}`;
    try { const j = await r.json(); msg = typeof j.detail === "string" ? j.detail : (j.detail?.[0]?.msg || msg); } catch { /* not JSON */ }
    const e = new Error(msg.replace(/^Value error, /, "")); e.status = r.status; throw e;
  }
  return r.json();
}
export const send = (path, method, body) => api(path, { method, ...(body === undefined ? {} : { body: JSON.stringify(body) }) });

export function fmt(t) {
  t = Math.max(0, Math.round(t));
  const h = Math.floor(t / 3600), m = Math.floor((t % 3600) / 60), s = t % 60;
  return (h ? `${h}:${String(m).padStart(2, "0")}` : `${m}`) + `:${String(s).padStart(2, "0")}`;
}
export const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
export const size = (b) => b >= 1024 ** 3 ? `${(b / 1024 ** 3).toFixed(1)} GB` : `${Math.max(0, Math.round(b / 1024 ** 2))} MB`;
// Until a link's real title is known the app uses the address: show it without the clutter.
export const nice = (t) => String(t ?? "").replace(/^https?:\/\/(www\.)?/, "");
export const plural = (n, one, many = one + "s") => `${n} ${n === 1 ? one : many}`;
export function ago(t) {
  const m = Math.round((Date.now() / 1000 - t) / 60);
  return m < 1 ? "just now" : m < 60 ? `${m} min ago` : m < 48 * 60 ? `${Math.round(m / 60)} h ago` : `${Math.round(m / 1440)} days ago`;
}
export const icon = (n) => `<svg class="i" aria-hidden="true"><use href="#i-${n}"/></svg>`;
// Only touch the page when something changed, so the regular refresh never disturbs what you're doing.
const drawn = new WeakMap();
export function setHTML(el, html) { if (drawn.get(el) === html) return false; el.innerHTML = html; drawn.set(el, html); return true; }
export const show = (el, on) => el.classList.toggle("hidden", !on);
export const pref = {
  get(k, d) { try { return JSON.parse(localStorage.getItem(`clipdistrict.${k}`)) ?? d; } catch { return d; } },
  set(k, v) { try { localStorage.setItem(`clipdistrict.${k}`, JSON.stringify(v)); } catch { /* private window */ } },
  del(k) { try { localStorage.removeItem(`clipdistrict.${k}`); } catch { /* private window */ } },
};
export const calm = matchMedia("(prefers-reduced-motion: reduce)");

/* What a link is, from its address alone. YouTube's public thumbnail gives a real picture to preview with. */
export function identify(url) {
  let u; try { u = new URL(url.trim()); } catch { return null; }
  const h = u.hostname.replace(/^(www|m|music|clips)\./, "");
  if (h === "youtu.be" || h === "youtube.com" || h === "youtube-nocookie.com") {
    const id = h === "youtu.be" ? u.pathname.slice(1, 12) : u.searchParams.get("v") || u.pathname.match(/^\/(?:shorts|live|embed)\/([\w-]{11})/)?.[1];
    return { site: "youtube", name: "YouTube", id: /^[\w-]{11}$/.test(id || "") ? id : null };
  }
  if (h === "twitch.tv") return { site: "twitch", name: "Twitch" };
  return { site: "link", name: h };
}

/* The list of videos is used by the sidebar, New clips, My videos and the command palette. */
export const videos = { list: null, at: 0, subs: new Set() };
let listJob = null;
export function refreshVideos(maxAge = 0) {
  if (videos.list && Date.now() - videos.at < maxAge) return Promise.resolve(videos.list);
  return (listJob ??= api("/api/projects").then((l) => {
    const before = videos.list; videos.list = l; videos.at = Date.now();
    videos.subs.forEach((f) => f(l, before));
    return l;
  }).finally(() => { listJob = null; }));
}

export const thumbOf = (p, c) => c.file ? `/api/projects/${p.id}/clips/${c.file.replace(".mp4", ".jpg")}?v=${c.version}` : "";
export const clipLen = (c) => { const d = c.final_duration || c.duration; return d >= 60 ? fmt(d) : `${Math.round(d)}s`; };
export const clipName = (c, idx) => c.part ? (c.part === c.parts ? "Final part" : `Part ${c.part}`) : `#${idx + 1}`;
/* Refresh a list card by card, so progress updates don't take focus, hover or an open menu away from the others. */
const cardHTML = new WeakMap();
export function patchCards(el, items) {
  const keep = new Set(items.map((x) => x.id));
  [...el.children].forEach((c) => { if (!keep.has(c.dataset.id)) c.remove(); });
  const have = new Map([...el.children].map((c) => [c.dataset.id, c]));
  items.forEach(({ id, html }, i) => {
    let node = have.get(id);
    if (!node || cardHTML.get(node) !== html) {
      const t = document.createElement("template"); t.innerHTML = html;
      const fresh = t.content.firstElementChild, focus = node?.contains(document.activeElement) && document.activeElement.className;
      cardHTML.set(fresh, html); node?.replaceWith(fresh); node = fresh;
      if (focus) [...fresh.querySelectorAll("a, button, input")].find((x) => x.className === focus)?.focus({ preventScroll: true });
    }
    if (el.children[i] !== node) el.insertBefore(node, el.children[i] || null);
  });
}
