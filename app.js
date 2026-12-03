/* TrailTensions front end. Journal text is untrusted: it is only ever set as textContent, never as HTML. */
"use strict";
const $app = document.getElementById("app");
let META = null;
const PREV = {};                       // previous filter's counts per problem, shown beside the new ones

function h(tag, attrs, ...kids) {
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v == null || v === false) continue;
    if (k === "class") el.className = v;
    else if (k.startsWith("on")) el.addEventListener(k.slice(2), v);
    else if (k === "text") el.textContent = v;
    else el.setAttribute(k, v === true ? "" : v);
  }
  for (const k of kids.flat()) if (k != null && k !== false) el.append(k instanceof Node ? k : document.createTextNode(String(k)));
  return el;
}
// replaceChildren that skips null/false children (conditional parts of a view)
function put(el, ...kids) { el.replaceChildren(...kids.flat().filter(k => k != null && k !== false)); }
// ── Where the server is, and who is signed in ──
// config.js sets window.TT_API: "" when the page comes from the PC itself, the Tailscale address on GitHub Pages.
const API = (window.TT_API || "").replace(/\/$/, "");
const store = {                        // browser storage can be missing or blocked: never let that break the page
  get(k) { try { return localStorage.getItem(k); } catch (e) { return null; } },
  set(k, v) { try { v == null ? localStorage.removeItem(k) : localStorage.setItem(k, v); } catch (e) {} },
};
let TOKEN = store.get("tt_token"), USER = null;
class SignInNeeded extends Error {}
class Offline extends Error {}

// ── Published copy (GitHub Pages): finished problems as files, readable without the research computer ──
let MODE = "live", STATIC = null;
class NeedsLive extends Error {}
async function staticReady() {
  if (STATIC !== null) return !!STATIC;
  try { const r = await fetch("data/index.json", { cache: "no-store" }); STATIC = r.ok ? await r.json() : false; } catch (e) { STATIC = false; }
  return !!STATIC;
}
// Published files (layout 2, publish_static.py 2.0): data/p<pid>/problem.json, <page>_<time>.json, text_<k>.json.
// A file written in parts holds {"__parts": [...]}; the parts are fetched and put back together.
const SF = {};
function sget(rel) {
  if (!SF[rel]) SF[rel] = (async () => {
    const r = await fetch("data/" + rel, { cache: "no-store" });
    if (!r.ok) { delete SF[rel]; throw new Error("This part is not in the published copy."); }
    const o = await r.json();
    return o && o.__parts ? Object.assign({}, ...await Promise.all(o.__parts.map(sget))) : o;
  })();
  return SF[rel];
}
const staticProblem = pid => sget(`p${pid}/problem.json`);
async function staticPage(pid, page, y) {
  const P = await staticProblem(pid), s = P.slugs[y];
  if (!s) throw new Error("This time choice isn't in the published copy. Choose another one above.");
  return sget(`p${pid}/${page}_${s}.json`);
}
async function staticTexts(pid, rows) {                 // the entry texts for these rows, loading only their files
  const P = await staticProblem(pid), files = [...new Set(rows.map(r => P.chunk_of[r]).filter(k => k != null))];
  return Object.assign({}, ...await Promise.all(files.map(k => sget(`p${pid}/text_${k}.json`))));
}
const LIVE_ONLY = "This needs sign-in, and the research computer has to be on.";
async function staticApi(path, opts) {
  if (opts && opts.method && opts.method !== "GET") throw new NeedsLive(LIVE_ONLY);
  const [p, qs] = path.split("?"), q = new URLSearchParams(qs || ""), y = q.get("years") || "last:10";
  let m;
  if (p === "/api/meta") return STATIC.meta;
  if (p === "/api/problems") return STATIC.problems;
  if ((m = p.match(/^\/api\/problems\/(\d+)$/))) return (await staticProblem(+m[1])).problem;
  if ((m = p.match(/^\/api\/entry\/(\d+)$/))) {
    const row = m[1], here = (location.hash.match(/^#\/p\/(\d+)/) || [])[1];
    const pids = [...new Set([here, ...STATIC.problems.map(x => String(x.pid))].filter(Boolean))];
    for (const pid of pids) {
      const P = await staticProblem(pid).catch(() => null);
      if (P && P.chunk_of[row] != null) return (await staticTexts(pid, [row]))[row];
    }
    throw new Error("This entry is not in the published copy.");
  }
  if ((m = p.match(/^\/api\/p\/(\d+)\/(.+)$/))) {
    const pid = +m[1], P = await staticProblem(pid), rest = m[2];
    if (rest === "years") return P.years;
    if (rest === "manager" || rest === "summary") throw new NeedsLive(LIVE_ONLY);
    if (rest === "counts") return (await staticPage(pid, "main", y)).counts;
    if (rest === "explanations") return (await staticPage(pid, "main", y)).explanations;
    if ((m = rest.match(/^explanations\/(\w+)$/))) return (await staticPage(pid, "details", y))[m[1]];
    if (rest === "entries") {
      const ent = (await staticPage(pid, "main", y)).entries;
      let items = ent.rows.map(r => P.rows[r]).filter(Boolean);
      const s = (q.get("q") || "").toLowerCase().trim();
      if (s) {
        const T = await staticTexts(pid, ent.rows);
        items = items.filter(it => { const t = T[it.row]; return t && ((t.title || "") + " " + (t.text || "")).toLowerCase().includes(s); });
      }
      const off = +q.get("offset") || 0, lim = +q.get("limit") || 40;
      const { rows, ...rest2 } = ent;
      return { ...rest2, total: items.length, n_known: items.filter(i => i.place_known).length, offset: off, items: items.slice(off, off + lim) };
    }
  }
  throw new NeedsLive(LIVE_ONLY);
}

async function api(path, opts) {
  if (MODE === "static" && path !== "/api/login") return staticApi(path, opts);
  opts = { ...(opts || {}) };
  opts.headers = { ...(opts.headers || {}), ...(TOKEN ? { Authorization: "Bearer " + TOKEN } : {}) };
  let r;
  try { r = await fetch(API + path, opts); }
  catch (e) { throw new Offline("The TrailTensions server can't be reached."); }
  if (r.status === 401 && path !== "/api/login") { TOKEN = null; store.set("tt_token", null); throw new SignInNeeded(); }
  if (!r.ok) { let m = r.statusText; try { m = (await r.json()).detail || m; } catch (e) {} throw new Error(m); }
  return r.json();
}

function pageSignIn(note) {
  const u = h("input", { type: "text", id: "si-user", autocomplete: "username", autocapitalize: "none", spellcheck: "false" });
  const p = h("input", { type: "password", id: "si-pass", autocomplete: "current-password" });
  const msg = h("p", { class: "small", role: "alert" }, note || "");
  const go = h("button", { type: "submit" }, "Sign in");
  const form = h("form", { class: "card signin", "aria-labelledby": "si-h", onsubmit: async e => {
      e.preventDefault(); go.disabled = true; msg.textContent = "";
      try {
        const r = await api("/api/login", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ username: u.value, password: p.value }) });
        TOKEN = r.token; store.set("tt_token", TOKEN); USER = r.user; p.value = ""; MODE = "live"; META = null; render();
      } catch (ex) { msg.textContent = ex.message; go.disabled = false; p.select(); }
    } },
    h("h2", { id: "si-h" }, "Sign in"),
    h("label", { for: "si-user" }, "Username"), u,
    h("label", { for: "si-pass" }, "Password"), p,
    h("div", { class: "toolbar", style: "margin-top:12px" }, go), msg,
    h("p", { class: "tiny muted" }, "Accounts are made by the research team. Ask them if you need one or forgot your password."),
    STATIC ? h("p", { class: "small" }, h("a", { href: "#/", onclick: () => { MODE = "static"; setTimeout(render); } }, "Back to the published results (no sign-in needed)")) : null);
  put($app, h("div", { class: "eyebrow" }, "TrailTensions"), h("h1", {}, "Hikers' decisions on the Appalachian Trail"), form);
  u.focus();
}
async function signOut() {
  try { await api("/api/logout", { method: "POST" }); } catch (e) {}
  TOKEN = null; USER = null; store.set("tt_token", null); location.hash = "#/";
  if (await staticReady()) { MODE = "static"; META = null; render(); } else pageSignIn("Signed out.");
}
function userBar() {
  if (MODE === "static") return h("div", { class: "userbar noprint" }, h("span", { class: "small muted" }, "Published results" + (STATIC && STATIC.published ? " · " + STATIC.published : "")),
    h("button", { class: "ghost small", onclick: () => pageSignIn() }, "Sign in"));
  return USER ? h("div", { class: "userbar noprint" }, h("span", { class: "small muted" }, "Signed in as " + USER.name),
    h("button", { class: "ghost small", onclick: signOut }, "Sign out")) : null;
}
let _healthTimer = null;
async function checkHealth() {                 // a banner when the PC is off or the worker has stopped
  let banner = document.getElementById("health");
  if (!banner) { banner = h("div", { id: "health", class: "warn noprint", role: "status" }); banner.hidden = true; document.body.prepend(banner); }
  if (MODE === "static") {
    banner.hidden = !TOKEN;
    banner.textContent = "The research computer can't be reached, so this is the published copy: finished problems only. New problems and testing explanations come back when it's on.";
    return;
  }
  try {
    const r = await fetch(API + "/api/health", { cache: "no-store" });
    const hl = await r.json();
    banner.hidden = hl.worker !== "offline";
    banner.textContent = "The server is up, but the queue worker is not running, so new problems wait until it starts.";
  } catch (e) {
    banner.hidden = false;
    banner.textContent = "The TrailTensions server can't be reached. The computer that runs it may be off or asleep. Try again later.";
  }
}
const fmt = n => (n == null ? "–" : Number(n).toLocaleString());
function route() { const p = location.hash.replace(/^#\/?/, "").split("/"); return p; }
window.addEventListener("hashchange", render);

// ── Filters live in the URL so every view shows the same accounts ──
function filters() { const q = new URLSearchParams(location.hash.split("?")[1] || ""); return { years: q.get("years") || "last:10", region: "all" }; }
function setFilters(f) {
  const base = location.hash.split("?")[0];
  const q = new URLSearchParams(); if (f.years !== "last:10") q.set("years", f.years); if (f.region !== "all") q.set("region", f.region);
  location.hash = base + (q.toString() ? "?" + q : "");
}
function fq(extra) { const f = filters(); const q = new URLSearchParams({ years: f.years, region: f.region, ...(extra || {}) }); return "?" + q; }

function filterBar(counts) {
  const f = filters();
  const years = h("select", { id: "f-years", onchange: e => { if (e.target.value === "last") return; setFilters({ ...f, years: e.target.value }); } },
    h("option", { value: "last:10" }, "Last 10 years"), h("option", { value: "last:5" }, "Last 5 years"), h("option", { value: "all" }, "All years"),
    ...META.periods.slice().reverse().map(p => h("option", { value: "p:" + p }, p.replace("-", "–"))),
    MODE === "static" ? null : h("option", { value: "last" }, "Last N years…"));
  years.value = ["last:10", "last:5"].includes(f.years) ? f.years : f.years.startsWith("last:") ? "last" : f.years;
  const lastN = h("input", { type: "number", min: 1, max: 25, value: f.years.startsWith("last:") ? f.years.slice(5) : 5, style: "width:90px", "aria-label": "Number of years" });
  const applyN = h("button", { class: "ghost", onclick: () => setFilters({ ...f, years: "last:" + lastN.value }) }, "Apply");
  const nWrap = h("span", { class: "optrow" }, lastN, applyN);
  nWrap.style.display = years.value === "last" ? "flex" : "none";
  years.addEventListener("change", () => { nWrap.style.display = years.value === "last" ? "flex" : "none"; });
  return h("div", { class: "bar noprint", role: "group", "aria-label": "Time filter" },
    h("label", { for: "f-years" }, "Time", years), nWrap,
    h("span", { class: "tiny muted", style: "max-width:460px" }, "Counts, and the order of hikers' explanations, follow this time. It never changes the list of explanations. Region is set with the problem."));
}

const DONE = {};                       // problems whose explanations are ready (status done)
function tabs(pid, on, ready) {
  const keep = location.hash.includes("?") ? "?" + new URLSearchParams([...new URLSearchParams(location.hash.split("?")[1])].filter(([k]) => k === "years")) : "";
  const t = (id, label, ok) => h("a", { href: `#/p/${pid}/${id}${keep === "?" ? "" : keep}`, class: id === on ? "on" : ok ? "" : "off", "aria-current": id === on ? "page" : null }, label);
  return h("nav", { class: "tabs noprint", "aria-label": "Views" },
    t("explanations", "Hikers' explanations", DONE[pid]), t("managers", "Manager's explanation", DONE[pid]),
    t("summary", "Summary", DONE[pid]), t("raw", "Raw journal entries", ready), t("export", "Export", ready));
}

function exportButtons(title) {
  return h("div", { class: "toolbar noprint" },
    h("button", { class: "ghost", onclick: () => exportHTML(title) }, "Download HTML"),
    h("button", { class: "ghost", onclick: () => window.print() }, "Save as PDF"));
}
async function exportHTML(title) {
  const css = await (await fetch("app.css")).text();
  const clone = $app.cloneNode(true);
  clone.querySelectorAll(".noprint").forEach(n => n.remove());
  const doc = `<!doctype html><html lang="en"><head><meta charset="utf-8"><title>${title.replace(/[<&]/g, "")}</title>` +
    `<link rel="stylesheet" href="https://fonts.googleapis.com/css2?family=Fraunces:opsz,wght@9..144,500;9..144,600&family=Source+Sans+3:wght@400;600;700&display=swap">` +
    `<style>${css}</style></head><body><div class="wrap">${clone.innerHTML}` +
    `<p class="tiny muted">Exported from TrailTensions ${new Date().toLocaleString()} · ${META.base_version}</p></div></body></html>`;
  const a = h("a", { href: URL.createObjectURL(new Blob([doc], { type: "text/html" })), download: title.replace(/[^\w\- ]+/g, "").trim().replace(/\s+/g, "_") + ".html" });
  document.body.append(a); a.click(); a.remove();
}

// ── Where (several regions) and Since (any year) ──
function whereBox(id, chosen) {
  const box = h("fieldset", { id, class: "fieldset", style: "border:0;padding:0;margin:0" }, h("legend", { class: "small", style: "font-weight:700;color:var(--ink2);padding:0" }, "Where"));
  const all = h("input", { type: "checkbox", value: "", ...(chosen.length ? {} : { checked: true }) });
  const regs = META.regions.map(r => h("input", { type: "checkbox", value: r, ...(chosen.includes(r) ? { checked: true } : {}) }));
  all.addEventListener("change", () => { if (all.checked) regs.forEach(x => x.checked = false); else if (!regs.some(x => x.checked)) all.checked = true; });
  regs.forEach(x => x.addEventListener("change", () => { all.checked = !regs.some(y => y.checked); }));
  box.append(h("div", { class: "checks" }, h("label", {}, all, "Whole trail"), ...regs.map(x => h("label", {}, x, x.value))));
  box.value = () => regs.filter(x => x.checked).map(x => x.value);
  return box;
}
function sinceSelect(id, val) {
  const sel = h("select", { id }, h("option", { value: "" }, "Any year"), ...Array.from({ length: 26 }, (_, i) => 2025 - i).map(y => h("option", { value: String(y) }, String(y))));
  sel.value = val || ""; return sel;
}

// ── Problems page ──
async function pageProblems() {
  const list = await api("/api/problems");
  const rows = list.map(p => h("tr", {},
    h("td", {}, p.status === "done" ? h("a", { href: `#/p/${p.pid}/explanations` }, p.title) : p.readable ? h("a", { href: `#/p/${p.pid}/raw` }, p.title) : h("a", { href: `#/p/${p.pid}` }, p.title || "(untitled)"),
      p.status === "running" && p.readable ? h("div", { class: "tiny muted" }, "Newest years can be read already") : null),
    h("td", {}, h("span", { class: "status " + p.status }, p.status === "queued" && p.queue_ahead ? `queued (${p.queue_ahead} ahead)` : p.status)),
    h("td", { class: "small muted" }, p.progress || ""),
    h("td", {}, p.accounts ? fmt(p.accounts) : "–"),
    h("td", { class: "small muted" }, (p.created || "").slice(0, 16) + " · " + (p.submitted_by || ""))));
  put($app, 
    h("div", { class: "top" },
      h("div", { style: "display:flex;flex-direction:column;gap:8px" },
        h("div", { class: "eyebrow" }, "TrailTensions"), h("h1", {}, "Management problems"),
        h("p", { class: "lead" }, "Each problem is worked through hikers' journals overnight, first come, first served. Results are kept, so a problem asked before opens straight away.")),
      h("div", { class: "note" }, h("b", {}, "How it works"),
        h("div", {}, "1. Describe the problem in your own words. 2. Check the written version. 3. It joins the queue; results usually appear the next day."))),
    MODE === "static" ? h("section", { class: "card", style: "display:flex;flex-direction:column;gap:10px" },
      h("h2", {}, "New problem"),
      h("p", {}, "You're reading the published results, which anyone with the link can see. Submitting a problem needs sign-in, and the research computer has to be on."),
      h("div", { class: "toolbar" }, h("button", { onclick: () => pageSignIn() }, "Sign in to submit a problem"))) :
    h("section", { class: "card", "aria-labelledby": "np" },
      h("h2", { id: "np" }, "New problem"),
      h("p", { class: "small muted" }, "What do hikers do, where, and what worries you about it? Your own explanation is welcome but not needed."),
      h("textarea", { id: "np-text", "aria-label": "Describe the problem" }),
      h("div", { class: "toolbar", style: "margin-top:12px;gap:24px;align-items:flex-end" }, whereBox("np-where", []),
        h("label", { class: "fieldset", for: "np-since" }, h("span", {}, "Since"), sinceSelect("np-since", ""))),
      h("div", { class: "toolbar", style: "margin-top:10px" },
        h("button", { id: "np-go", onclick: submitDraft }, "Write it up"), h("span", { id: "np-msg", class: "small muted" }))),
    h("section", { class: "card" }, h("h2", {}, "All problems"),
      list.length ? h("table", { class: "simple" }, h("thead", {}, h("tr", {}, ...["Problem", "Status", "Progress", "Accounts", "Submitted"].map(x => h("th", {}, x)))), h("tbody", {}, ...rows))
        : h("p", { class: "muted" }, "None yet.")));
}
async function submitDraft() {
  const btn = document.getElementById("np-go"), msg = document.getElementById("np-msg");
  btn.disabled = true; msg.textContent = "Writing it up (about half a minute)…";
  try { const r = await api("/api/problems/draft", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ text: document.getElementById("np-text").value, regions: document.getElementById("np-where").value(), since: document.getElementById("np-since").value }) }); location.hash = `#/p/${r.pid}`; }
  catch (e) { msg.textContent = e.message; btn.disabled = false; }
}

// ── One problem: confirm a draft, or follow its progress ──
async function pageProblem(pid) {
  const p = await api(`/api/problems/${pid}`), d = p.definition;
  const head = h("div", { class: "top" }, h("div", { style: "display:flex;flex-direction:column;gap:8px" },
    h("a", { href: "#/", class: "small" }, "← All problems"), h("div", { class: "eyebrow" }, "Problem " + pid), h("h1", {}, d.title || "Untitled")));
  if (p.status !== "draft") {
    if (p.status === "done") { location.hash = `#/p/${pid}/explanations`; return; }
    const yrs = await api(`/api/p/${pid}/years`);
    put($app, head, h("section", { class: "card" }, h("p", {}, h("span", { class: "status " + p.status }, p.status), " ", p.progress || ""),
      yrs.readable ? h("p", {}, h("a", { class: "btn", href: `#/p/${pid}/raw` }, "Read the years finished so far")) : null,
      yrs.years.length ? yearStrip(yrs) : null,
      p.error ? h("p", { class: "warn" }, p.error) : null,
      h("h3", {}, "Latest steps"), h("ul", {}, ...p.log.map(l => h("li", { class: "small" }, `${l.time} · ${l.stage}: ${l.message}`)))));
    setTimeout(() => { if (location.hash.startsWith(`#/p/${pid}`) && route().length === 2) render(); }, 15000);
    return;
  }
  const f = (label, el, help) => h("label", { class: "fieldset" }, h("span", {}, label), help ? h("span", { class: "tiny muted", style: "font-weight:400" }, help) : null, el);
  const title = h("input", { type: "text", value: d.title || "" }), decision = h("input", { type: "text", value: d.decision || "" });
  const chosen = Array.isArray(d.regions) ? d.regions : (d.region && META.regions.includes(d.region) ? [d.region] : []);
  const region = whereBox("cf-where", chosen);
  const sv = String(d.since || (d.rule || {}).since || "").match(/(19|20)\d{2}/);
  const since = sinceSelect("cf-since", sv ? sv[0] : "");
  const oos = h("textarea", { style: "min-height:70px" }); oos.value = (d.out_of_scope || []).join("\n");
  const mine = h("textarea", { style: "min-height:90px", placeholder: "For example: “Most of them don't know the canister rule exists.” or “The designated sites are full by late afternoon, so people stop wherever they can.”" });
  mine.value = d.manager_explanation || "";
  const msg = h("span", { class: "small muted" });
  // One stretch of trail with a rule in a season: the pipeline starts from every hiker who passed it (pipeline 1.7)
  const S0 = d.situation || {};
  const list = v => (v || []).join(", "), split = v => v.split(/[,\n]/).map(x => x.trim()).filter(Boolean);
  const st = { on: h("input", { type: "checkbox" }), description: h("input", { type: "text", value: S0.description || "" }),
    inside: h("textarea", { style: "min-height:60px" }), outside: h("textarea", { style: "min-height:60px" }), elsewhere: h("input", { type: "text", value: list(S0.elsewhere) }),
    from: h("input", { type: "text", value: (S0.season || {}).from || "01-01", placeholder: "MM-DD" }), to: h("input", { type: "text", value: (S0.season || {}).to || "12-31", placeholder: "MM-DD" }),
    comply: h("input", { type: "text", value: S0.comply || "" }), depart: h("input", { type: "text", value: S0.depart || "" }),
    topic: h("input", { type: "text", value: S0.topic || "" }), equipment: h("input", { type: "text", value: S0.equipment || "" }),
    risk: h("input", { type: "text", value: S0.risk || "" }) };
  st.on.checked = !!(S0.inside && S0.inside.length); st.inside.value = list(S0.inside); st.outside.value = list(S0.outside);
  const stBody = h("div", { style: "display:flex;flex-direction:column;gap:10px" + (st.on.checked ? "" : ";display:none") },
    f("The stretch and its rule", st.description, "One sentence, e.g. “Jarrard Gap to Neels Gap, where a bear canister is required to camp.”"),
    f("Places inside it (comma-separated)", st.inside, "Gaps, shelters, campsites as hikers write them, with common misspellings. Hikers whose route reaches these are read."),
    f("Nearby places just outside it (comma-separated)", st.outside, "Where hikers stop instead: the gap, hostel or town before and after it."),
    f("Places elsewhere with the same name (optional)", st.elsewhere, "Left out, e.g. Woods Hole Hostel in Virginia."),
    h("div", { class: "grid2" }, f("Rule applies from (MM-DD)", st.from), f("to (MM-DD)", st.to)),
    h("div", { class: "grid2" }, f("Keeping the rule inside looks like", st.comply, "e.g. “kept their food in a bear canister”"), f("Departing looks like", st.depart, "e.g. “stored food another way”")),
    h("div", { class: "grid2" }, f("What it is about, in two words", st.topic, "e.g. “food storage”"), f("What the rule needs hikers to carry (optional)", st.equipment, "e.g. “a bear canister”")),
    f("The risk the rule is about", st.risk, "e.g. “bear activity or a bear closure”. Hikers who stay outside because of it are counted on the kept side, apart from those who stay out because of the rule."),
    h("p", { class: "tiny muted" }, "The “Since” year above is the year the rule began."));
  st.on.addEventListener("change", () => { stBody.style.display = st.on.checked ? "flex" : "none"; });
  const situation = () => st.on.checked ? { description: st.description.value.trim(), inside: split(st.inside.value), outside: split(st.outside.value),
    elsewhere: split(st.elsewhere.value), states: S0.states || [], season: { from: st.from.value.trim(), to: st.to.value.trim() }, since: since.value,
    comply: st.comply.value.trim(), depart: st.depart.value.trim(), topic: st.topic.value.trim(), equipment: st.equipment.value.trim(), risk: st.risk.value.trim() } : undefined;
  const away = h("input", { type: "checkbox" }); away.checked = !!d.include_elsewhere;
  const collect = () => ({ title: title.value.trim(), decision: decision.value.trim(), regions: region.value(), since: since.value,
    include_elsewhere: away.checked,
    out_of_scope: oos.value.split("\n").map(s => s.trim()).filter(Boolean), manager_explanation: mine.value.trim(),
    questions_for_manager: d.questions_for_manager || [], ...(situation() ? { situation: situation() } : {}) });
  const save = async () => api(`/api/problems/${pid}`, { method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ definition: collect() }) });
  put($app, head,
    h("section", { class: "card", style: "display:flex;flex-direction:column;gap:16px" },
      h("p", { class: "lead" }, "Here is your problem as we understood it. Correct anything, then send it to the queue."),
      d.questions_for_manager && d.questions_for_manager.length ? h("div", { class: "warn" }, h("b", {}, "Please check: "), d.questions_for_manager.join(" ")) : null,
      h("p", { class: "small muted" }, "You wrote: “", p.raw_text, "”"),
      f("Problem name", title),
      f("The decision hikers face", decision, "One neutral sentence. The choices hikers made are found in their journals, not set here."),
      h("div", { class: "grid2" },
        h("div", { class: "fieldset" }, region, h("span", { class: "tiny muted", style: "font-weight:400" }, "Tick one or more ATC regions, or the whole trail.")),
        f("Since", since, "Only journals from this year on are read. Leave it at “Any year” to read all 25 years (slower).")),
      f("Not part of this problem (optional, one per line)", oos, "Things that look similar but should be left out, e.g. fuel canisters for a bear canister problem."),
      h("div", { class: "fieldset" }, h("label", { style: "display:flex;gap:8px;align-items:center;font-weight:700" }, away, "Also show hikers from other regions (optional)"),
        h("span", { class: "tiny muted", style: "font-weight:400" }, "Their reasons appear marked “Elsewhere”, but they are never counted in this problem's numbers. Takes longer: the rest of the trail is read too. Only used when the problem has regions or one stretch of trail.")),
      h("div", { class: "fieldset" }, h("label", { style: "display:flex;gap:8px;align-items:center;font-weight:700" }, st.on, "This problem is about one stretch of trail with a rule there"),
        h("span", { class: "tiny muted", style: "font-weight:400" }, "Then every hiker who passed the stretch while the rule applied is read, and sorted by where they slept: camped inside (kept the rule, departed, or not said) or stayed outside (because of the rule, because of the risk it is about, for other reasons, or no reason). Check the place names: they decide who is found."),
        stBody),
      h("div", { class: "fieldset" },
        h("span", {}, "Your own explanation (optional)"),
        h("span", { class: "small", style: "color:var(--ink2);line-height:1.5;font-weight:400" },
          "Why do you think hikers do this? Write it the way you would say it to a colleague: one or two sentences about hikers' reasons, or about a measure you think works or doesn't. ",
          "Leave it empty if you'd rather read hikers' explanations first; you can add it, and as many others as you like, in “Manager's explanation” later. Each one is tested against the journals."),
        mine),
      h("div", { class: "toolbar" },
        h("button", { onclick: async () => { try { await save(); await api(`/api/problems/${pid}/queue`, { method: "POST" }); location.hash = "#/"; } catch (e) { msg.textContent = e.message; } } }, "Save and add to the queue"),
        h("button", { class: "ghost", onclick: async () => { try { await save(); msg.textContent = "Saved."; } catch (e) { msg.textContent = e.message; } } }, "Save draft"), msg)));
}

// ── Year-by-year progress (stage 2 reads the newest years first) ──
function etaText(m) { if (m == null) return ""; if (m < 60) return `about ${Math.max(1, m)} min`; const hh = m / 60; return hh < 24 ? `about ${Math.round(hh * 10) / 10} h` : `about ${Math.round(hh / 24 * 10) / 10} days`; }
function yearStrip(y) {
  const ys = y.years.filter(x => x.year != null).slice().sort((a, b) => a.year - b.year);
  const done = ys.filter(x => x.state === "done").map(x => x.year), reading = ys.find(x => x.state === "reading");
  const waiting = ys.filter(x => x.state !== "done").sort((a, b) => b.year - a.year);
  const parts = [];
  if (done.length) parts.push(`Ready: ${Math.min(...done)}–${Math.max(...done)}`);
  if (reading) parts.push(`reading ${reading.year} (${Math.round(100 * reading.judged / reading.accounts_found)}%, ready in ${etaText(reading.eta_minutes) || "a while"})`);
  const oldest = waiting[waiting.length - 1];
  if (oldest && oldest !== reading) parts.push(`all years in ${etaText(oldest.eta_minutes) || "a while"}`);
  return h("div", { class: "card noprint", style: "display:flex;flex-direction:column;gap:10px", id: "yearstrip" },
    h("div", { class: "small" }, h("b", {}, "Still reading the journals. "), "Newest years are read first; each year appears here when it is finished. ", parts.join(" · ") + "."),
    h("div", { class: "years", role: "img", "aria-label": parts.join(", ") },
      ...ys.map(x => h("div", { class: "yr " + x.state, title: `${x.year}: ${x.judged} of ${x.accounts_found} accounts read` },
        h("div", { class: "cell" }, x.state === "reading" ? h("i", { style: `width:${Math.round(100 * x.judged / x.accounts_found)}%` }) : null), String(x.year)))),
    h("div", { class: "tiny muted" }, "Estimates use the speed over the last 30 minutes. This box updates every minute; press the button to add newly finished years to the counts and list below.",
      " ", h("button", { class: "ghost", style: "min-height:32px;padding:0 10px;font-size:13px", onclick: () => render() }, "Update now")));
}
function unfinishedInFilter(y) {
  if (!y || y.stage2_done) return false;
  const f = filters(); let lo = 0, hi = 9999;
  if (f.years.startsWith("p:")) [lo, hi] = f.years.slice(2).split("-").map(Number);
  else if (f.years.startsWith("last:")) lo = 2025 - Number(f.years.slice(5)) + 1;
  else if (f.years.startsWith("since:")) lo = Number(f.years.slice(6));
  return y.years.some(x => x.year != null && x.year >= lo && x.year <= hi && x.state !== "done");
}
let _stripTimer = null;

// Decision moments start in 2011; before that only rule-related and camping behaviors (v2) were labeled.
function reachesBefore2011() {
  const f = filters();
  if (f.years === "all") return true;
  if (f.years.startsWith("p:")) return Number(f.years.slice(2).split("-")[0]) < 2011;
  if (f.years.startsWith("last:")) return 2025 - Number(f.years.slice(5)) + 1 < 2011;
  return false;
}
const PRE2011 = "Before 2011, only rule-related and camping accounts were labeled. Other decisions from those years are not included, so older counts are lower for problems outside those topics.";

// ── View 1: raw journal entries ──
async function pageRaw(pid) {
  const p = await api(`/api/problems/${pid}`), d = p.definition;
  DONE[pid] = p.status === "done";
  const c = await api(`/api/p/${pid}/counts${fq()}`);
  const yrs = await api(`/api/p/${pid}/years`);
  const q = new URLSearchParams(location.hash.split("?")[1] || "");
  const search = q.get("q") || "";
  const list = await api(`/api/p/${pid}/entries${fq({ q: search, limit: 2000 })}`);
  const prev = PREV[pid]; PREV[pid] = { filter: c.filter, accounts: c.accounts, entries: c.entries };
  const opts = c.options || [];
  const stats = h("div", { class: "card", style: "display:flex;flex-direction:column;gap:10px" },
    h("div", { class: "stats" },
      h("span", {}, h("span", { class: "big" }, fmt(c.accounts)), " accounts in ", h("b", {}, fmt(c.entries)), " entries"),
      h("span", {}, "Filter: ", h("b", {}, c.filter)),
      prev && prev.filter !== c.filter ? h("span", { class: "cmp" }, `Before: ${fmt(prev.accounts)} accounts in ${fmt(prev.entries)} entries (${prev.filter})`) : null),
    h("div", { class: "stats small" }, ...opts.map(o => { const sd = (c.option_sides || {})[o.id] || (o.keeps_norm ? "kept" : "broke"); return h("span", { class: "chip " + (sd === "kept" ? "kept" : sd === "broke" ? "dep" : "") }, `${o.label}: ${fmt(c.by_option[o.id] || 0)}`); }),
      h("span", { class: "chip" }, `something else or unclear: ${fmt((c.by_option["none of these"] || 0) + (c.by_option["unclear"] || 0))}`)),
    h("div", { class: "tiny muted" }, d.options_origin ? "The choices above were found in hikers' journals, not set in advance." : ""),
    h("div", { class: "small muted" }, `Own experience ${fmt(c.own[1] || 0)} · observed or heard ${fmt(c.own[0] || 0)} · reason stated ${fmt(c.stated[1] || 0)}. `,
      (c.regions && c.regions.length ? `${fmt(c.place_unknown)} of these have no known place and are kept; accounts known to be outside ${c.regions.join(", ")} are left out. ` : ""),
      `${yrs.stage2_done ? "Out of" : "So far, of"} ${fmt(c.selected)} accounts ${yrs.stage2_done ? "found by search" : "read"}, ${fmt(c.rejected)} were judged not about this problem and ${fmt(c.unsure)} stayed unsure. Counts show what hikers wrote about, not how often it happens on the trail.`),
    (reachesBefore2011() && !(+String(d.since || "").slice(0, 4) >= 2011)) ? h("div", { class: "tiny muted" }, PRE2011) : null,
    unfinishedInFilter(yrs) ? h("div", { class: "warn" }, c.accounts ? "Some years in this filter are still being read, so these counts are not complete yet." : "The years in this filter have not been read yet. The box above shows when they will be ready.") : null,
    c.small && !(unfinishedInFilter(yrs) && !c.accounts) ? h("div", { class: "warn" }, `Only ${c.accounts} accounts under this filter (fewer than ${META.min_n}). Read them, but don't compare counts.`) : null);
  const rows = list.items;
  const nav = h("nav", { class: "nav noprint", "aria-label": "Entries" },
    h("div", { style: "display:flex;justify-content:space-between;align-items:baseline" }, h("h2", {}, "Entries"), h("span", { class: "small muted" }, `${fmt(list.total)} entries`)),
    h("label", { class: "fieldset" }, h("span", {}, "Search these entries"),
      h("input", { type: "search", value: search, placeholder: "Word or place", onkeydown: e => { if (e.key === "Enter") { const qq = new URLSearchParams(location.hash.split("?")[1] || ""); e.target.value ? qq.set("q", e.target.value) : qq.delete("q"); location.hash = location.hash.split("?")[0] + "?" + qq; } } })),
    ...rows.slice(0, 400).flatMap((r, i) => [
      list.grouped && !r.place_known && (i === 0 || rows[i - 1].place_known)
        ? h("div", { class: "groupnote" }, h("b", {}, `Place unknown (${fmt(list.total - list.n_known)})`),
            h("span", { class: "tiny muted" }, " We could not tell where these were written, so they may be outside " + c.regions.join(", ") + ". They come after the entries we can place."))
        : null,
      h("button", { class: "row" + (r.place_known ? "" : " unknown"), "data-row": r.row, onclick: () => showEntry(r.row) },
        h("span", { class: "tiny muted" }, `${r.date} · ${r.hiker}`, r.elsewhere ? h("span", { class: "chip mini elsechip" }, "elsewhere") : r.place_known ? null : h("span", { class: "chip mini" }, "place unknown")),
        h("span", { style: "font-weight:600" }, r.title))]).filter(Boolean),
    rows.length > 400 ? h("p", { class: "small muted" }, `Showing the first 400 of ${fmt(rows.length)}. Narrow the filter or search to see others.`) : null);
  const main = h("main", { class: "read", id: "reader" });
  put($app, 
    h("div", { class: "top" },
      h("div", { style: "display:flex;flex-direction:column;gap:8px;max-width:760px" },
        h("a", { href: "#/", class: "small noprint" }, "← All problems"), h("div", { class: "eyebrow" }, "Decision context · " + d.title),
        h("h1", {}, d.decision ? d.decision.charAt(0).toUpperCase() + d.decision.slice(1) : d.title),
        h("p", { class: "lead" }, "Hiker journal entries that mention this decision. Read them in any order.")),
      h("div", { class: "note" }, h("b", {}, "Reading this view"), h("div", {}, list.grouped ? "Full entries as hikers wrote them, oldest first; entries with no known place come last. Nothing is highlighted." : "Full entries as hikers wrote them, oldest first. Nothing is highlighted or sorted."),
        h("div", { class: "muted" }, "Hikers are shown under anonymous labels."))),
    tabs(pid, "raw", true), yrs.stage2_done ? null : yearStrip(yrs), filterBar(c), stats,
    h("div", { class: "cols" }, nav, main));
  clearInterval(_stripTimer);
  if (!yrs.stage2_done) _stripTimer = setInterval(async () => {
    if (!location.hash.startsWith(`#/p/${pid}/raw`)) return clearInterval(_stripTimer);
    try { const y2 = await api(`/api/p/${pid}/years`); const old = document.getElementById("yearstrip"); if (old) old.replaceWith(yearStrip(y2)); } catch (e) {}
  }, 60000);
  const want = +(q.get("entry") || 0);
  if (want) { await showEntry(want); return; }
  const first = rows.slice(0, 5);
  main.append(...await Promise.all(first.map(r => entryCard(r.row))));
  if (rows.length > 5) main.append(h("div", { class: "card small muted noprint" }, "Pick an entry on the left to read it here."));
  async function showEntry(row) {
    nav.querySelectorAll("button.row").forEach(b => b.classList.toggle("on", +b.dataset.row === row));
    put(main, await entryCard(row)); main.firstChild.focus();
  }
}
async function entryCard(row) {
  const e = await api(`/api/entry/${row}`);
  return h("article", { class: "entry", tabindex: "-1" },
    h("span", { class: "tiny muted" }, `${e.date || e.year} · ${e.hiker} · ${fmt(e.words)} words · ${e.region && e.region !== "Region unknown" ? e.region : "Place unknown"}${e.place_source && e.place_source !== "coordinates" && e.place_source !== "unknown" ? " (place approximate)" : ""} · entry ${row}`),
    h("h3", {}, e.title || "(untitled)"), h("p", { text: e.text }));
}

// ── View 3: hikers' explanations ──
function hashParam(k) { return new URLSearchParams(location.hash.split("?")[1] || "").get(k); }
function setHashParam(k, v) { const q = new URLSearchParams(location.hash.split("?")[1] || ""); v == null ? q.delete(k) : q.set(k, v); location.hash = location.hash.split("?")[0] + (q.toString() ? "?" + q : ""); }
const SIDE0 = { kept: "Kept to the norm", broke: "Departed from the norm", neutral: "Alternative: no sign the rule mattered", other: "Something else or unclear" };
let SIDE = { ...SIDE0 };
// An account in place of a quote fragment: the model's plain summary of the entry (pipeline 1.7), marked as such.
// Runs from before 1.7 have no summary and show the hiker's words as before.
function accText(a) {
  if (a.summary) return h("p", { class: "accsum" }, h("span", { class: "tiny muted" }, "Summary of the entry: "), a.summary);
  return h("p", { class: "quote" }, "“", a.words || "", "”", a.words_check === "not_found" ? h("span", { class: "tiny muted" }, " (wording not found in the entry; read it to check)") : null);
}
// The accuracy check (pipeline 1.8): a second, differently worded reading of up to 30 accounts per group.
function checkBox(K) {
  if (!K || !K.length) return null;
  const low = K.filter(x => x.low);
  return h("section", { class: "card checkbox" + (low.length ? " lowcheck" : ""), "aria-label": "Accuracy check" },
    h("div", { class: "kicker" }, "Checked by a second reading"),
    h("p", { class: "tiny muted" }, "Up to 30 accounts in each group were read again with a differently worded question, without the first answer. How often the second reading put them in the same group:"),
    h("ul", { class: "small checklist" }, ...K.map(x => h("li", { class: x.low ? "dep" : "" },
      `${x.label}: ${x.agree} of ${x.n} agree (${Math.round(100 * x.agree / Math.max(1, x.n))}%)` + (x.low ? " — read these with care" : "")))),
    low.length ? h("p", { class: "tiny" }, "Groups under 80% are less reliable: open “Read the entry” before drawing conclusions from them.") : null);
}
// Pass-through problems: every hiker who passed the section, by where they slept and what they say.
function passBox(Pz) {
  if (!Pz) return null;
  const n = x => fmt(x), pc = x => Pz.total ? ` (${Math.round(100 * x / Pz.total)}%)` : "";
  const I = Pz.inside, O = Pz.outside, ti = I.in_ok + I.in_dep + I.in_none, to = O.out_rule + (O.out_risk || 0) + O.out_alt + O.out_none;
  return h("section", { class: "card passbox", "aria-label": "Hikers who passed the section" },
    h("div", { class: "kicker" }, "Everyone who passed the section"),
    h("p", { class: "small" }, h("b", {}, n(Pz.total)), ` hikers' journals pass ${Pz.section.split("(")[0].trim()} while the rule was in force. Where they spent the night:`),
    h("div", { class: "passcols" },
      h("div", {}, h("b", {}, `Camped in the section: ${n(ti)}${pc(ti)}`),
        h("ul", { class: "small" }, h("li", {}, `${Pz.comply}: ${n(I.in_ok)}`), h("li", { class: "dep" }, `${Pz.depart} (departed): ${n(I.in_dep)}`),
          h("li", { class: "muted" }, `${Pz.topic} not mentioned: ${n(I.in_none)}`))),
      h("div", {}, h("b", {}, `Stayed outside the section: ${n(to)}${pc(to)}`),
        h("ul", { class: "small" }, h("li", {}, `because of the rule: ${n(O.out_rule)}`), h("li", {}, `because of ${Pz.risk}: ${n(O.out_risk || 0)}`), h("li", {}, `for other reasons (alternative): ${n(O.out_alt)}` + (Pz.alt_equipped && Pz.equipment ? `; ${n(Pz.alt_equipped)} of those outside without the rule as a reason carried ${Pz.equipment}` : "")),
          h("li", { class: "muted" }, `no reason given: ${n(O.out_none)}`)))),
    Pz.unclear ? h("p", { class: "tiny muted" }, `Included in the ${n(Pz.total)}: ${n(Pz.unclear)} whose entries don't say where they slept.`) : null,
    (Pz.observed.kept + Pz.observed.departed) ? h("p", { class: "tiny muted" }, `Other hikers they wrote about in the section (not counted): ${n(Pz.observed.kept)} keeping the rule, ${n(Pz.observed.departed)} departing from it.`) : null,
    h("p", { class: "tiny muted" }, `Counts are hikers who kept journals, not everyone on the trail. Many campers don't write about ${Pz.topic}, so the departed count is a floor.`));
}
// Lens problems (pipeline 2.0): shown-only lists from the topic readings in the frame (trouble, related topics).
function panelBoxes(P, pid) {
  return (P || []).map(p => h("section", { class: "card passbox", "aria-label": p.title },
    h("details", { class: "altsec" },
      h("summary", {}, h("b", {}, `${p.title} (${fmt(p.items.length)}, not counted)`)),
      h("p", { class: "small" }, p.counts.map(([k, n]) => `${k} ${fmt(n)}`).join(" · ")),
      h("ul", { class: "small checklist" }, ...p.items.slice(0, 300).map(x => h("li", {}, h("b", {}, x.label), ": ", x.text, " ",
        h("span", { class: "tiny muted" }, `${x.year}${x.place ? " · " + x.place : ""}${x.in_section ? " · in the rule's section" : ""} · `),
        h("a", { class: "tiny", href: `#/p/${pid}/raw?years=all&entry=${x.row}` }, "Read the entry")))),
      p.items.length > 300 ? h("p", { class: "tiny muted" }, `Showing the newest 300 of ${fmt(p.items.length)}.`) : null)));
}
// Trouble with the topic that hikers noted near the section, wherever they camped (pipeline 1.15). Shown, never counted.
const PASS_GROUP = { in_ok: "camped inside, kept the rule", in_dep: "camped inside, departed", in_none: "camped inside",
  out_rule: "stayed outside because of the rule", out_risk: "stayed outside because of the risk", out_alt: "stayed outside, other reason",
  out_none: "stayed outside", unclear: "night unclear" };
function problemsBox(Pz, pid) {
  if (!Pz || !Pz.problems || !Pz.problems.length) return null;
  const L = Pz.problems;
  return h("section", { class: "card passbox", "aria-label": `Trouble with ${Pz.topic}` },
    h("details", { class: "altsec" },
      h("summary", {}, h("b", {}, `Trouble with ${Pz.topic} that hikers noted near the section (${fmt(L.length)}, not counted)`)),
      h("p", { class: "tiny muted" }, `Inside the section or where they camped instead, e.g. just before or after it. These hikers are already counted above by where they slept; this list only shows the trouble they wrote about.`),
      h("ul", { class: "small checklist" }, ...L.map(x => h("li", {}, x.problem, " ",
        h("span", { class: "tiny muted" }, `${x.year} · ${PASS_GROUP[x.group] || x.group}${x.place ? " (" + x.place + ")" : ""} · `),
        h("a", { class: "tiny", href: `#/p/${pid}/raw?years=all&entry=${x.row}` }, "Read the entry"))))));
}

// Kept | Departed, then the alternative as its own count (not part of the bars)
function threeBar(k, n, d, max, withNeutral) {
  const w = (v, room) => `${Math.max(v ? 3 : 0, room * v / Math.max(1, max))}%`;
  return h("span", { class: "three" + (withNeutral ? "" : " noneutral"), "aria-hidden": "true" },
    h("span", { class: "l" }, h("span", { class: "nk" }, String(k)), h("span", { class: "bk", style: `width:${w(k, 70)}` })),
    h("span", { class: "mid" }),
    h("span", { class: "r" }, h("span", { class: "bd", style: `width:${w(d, 70)}` }), h("span", { class: "nd" }, String(d))),
    withNeutral ? h("span", { class: "c" }, h("span", { class: "nn alt" }, String(n))) : null);
}
// Explanations in side order: mostly kept first, then mostly departed, then mostly alternative; most given first within.
function sideSorted(X) {
  if (X.small) return X.rows;
  const side = r => { const v = [r.kept, r.broke, r.neutral || 0]; return v.indexOf(Math.max(...v)); };
  const grp = r => r.n ? side(r) : 3;          // only from elsewhere on the trail: last
  return [...X.rows].sort((a, b) => grp(a) - grp(b) || b.n - a.n || (b.elsewhere || 0) - (a.elsewhere || 0));
}

async function pageExplanations(pid) {
  const p = await api(`/api/problems/${pid}`), d = p.definition;
  DONE[pid] = p.status === "done";
  if (!DONE[pid]) { location.hash = `#/p/${pid}`; return; }
  const X = await api(`/api/p/${pid}/explanations${fq()}`);
  X.rows = sideSorted(X);
  const sel = X.rows.find(r => r.eid === hashParam("ex")) || X.rows[0];
  const max = Math.max(1, ...X.rows.map(r => Math.max(r.kept, r.broke, r.neutral || 0)));
  const N = X.has_neutral, U = X.sides;
  SIDE = { ...SIDE0, ...(X.side_labels || {}) };
  const tick = async (r, box) => { try { await api(`/api/p/${pid}/ticks`, { method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ kind: "hiker", ref: r.eid, included: box.checked }) }); } catch (e) { box.checked = !box.checked; alert(e.message); } };
  const list = h("nav", { class: "nav exlist noprint", "aria-label": "Hikers' explanations" },
    h("h2", {}, "How hikers explained their choice"),
    X.small ? h("div", { class: "warn" }, `Only ${X.denom} accounts with a stated reason in this time (fewer than ${META.min_n}), so the list is in A–Z order, not ranked. Choose a longer time to rank it.`) : null,
    h("p", { class: "tiny muted" }, (X.small ? "" : `Mostly kept first, then mostly departed, then mostly alternative; most given first within each. Among ${fmt(X.denom)} hikers who wrote about their own choice and gave a reason (${X.filter}). `) +
      `Bars count those accounts: kept (left) and departed (right).${N ? " The grey number on the right is the alternative: hikers who took another way, with no sign the rule played a part. It is its own count, not part of the bars." : ""} Accounts a hiker only observed or heard about are listed but not counted.${X.elsewhere ? ` “+N elsewhere” are hikers from other places on the trail (${fmt(X.elsewhere)} in all): their reasons are shown, marked “Elsewhere”, but never counted.` : ""}${MODE === "static" ? "" : " Tick an explanation to include it in the summary."}`),
    h("div", { class: "three tiny" + (N ? "" : " noneutral"), style: "font-weight:700", "aria-hidden": "true" }, h("span", { class: "l", style: "color:var(--kept)" }, "Kept"),
      h("span", { class: "mid", style: "visibility:hidden" }), h("span", { class: "r", style: "color:var(--dep)" }, "Departed"),
      N ? h("span", { class: "c", style: "color:var(--mute)" }, "Alternative") : null),
    ...X.rows.map(r => {
      const box = h("input", { type: "checkbox", "aria-label": `Include ${r.name} in the summary` }); box.checked = r.included;
      box.addEventListener("change", () => tick(r, box));
      return h("div", { class: "exrow" }, MODE === "static" ? null : h("label", { class: "incl", title: "Include in the summary" }, box),
        h("button", { class: "row", "aria-current": r.eid === sel.eid ? "true" : null, "aria-label": `${r.name}: ${r.n} of ${X.denom} accounts, ${r.kept} kept to the norm, ${r.broke} departed${N ? ", " + r.neutral + " alternative" : ""}`, onclick: () => setHashParam("ex", r.eid) },
          h("b", {}, r.name),
          h("span", { class: "tiny muted" }, `${fmt(r.n)} of ${fmt(X.denom)} accounts` + (r.observed ? ` · ${r.observed} observed` : "") + (r.elsewhere ? ` · +${r.elsewhere} elsewhere` : "")),
          threeBar(r.kept, r.neutral || 0, r.broke, max, N)));
    }),
    h("p", { class: "tiny muted" }, `${fmt(X.none)} accounts with a stated reason fit none of these explanations.`),
    h("div", { class: "unstated small" }, h("b", {}, "Not counted above: no reason given. "),
      `Kept to the norm: ${fmt(U.kept.unstated)} of ${fmt(U.kept.stated + U.kept.unstated)} gave no reason` +
      (N ? `; alternative: ${fmt(U.neutral.unstated)} of ${fmt(U.neutral.stated + U.neutral.unstated)}` : "") +
      `; departed: ${fmt(U.broke.unstated)} of ${fmt(U.broke.stated + U.broke.unstated)}. ` +
      (U.broke.stated + U.broke.unstated && U.broke.unstated / (U.broke.stated + U.broke.unstated) > (U.kept.unstated + 1) / (U.kept.stated + U.kept.unstated + 1)
        ? "Hikers who departed explain themselves less often, so the right side is smaller than how often it happens in the journals." : "")));
  const detail = h("main", { class: "read", id: "exdetail" }, h("p", { class: "muted" }, "Loading…"));
  put($app, 
    h("div", { class: "top" },
      h("div", { style: "display:flex;flex-direction:column;gap:8px;max-width:760px" },
        h("a", { href: "#/", class: "small noprint" }, "← All problems"), h("div", { class: "eyebrow" }, "Decision context · " + d.title),
        h("h1", {}, d.decision ? d.decision.charAt(0).toUpperCase() + d.decision.slice(1) : d.title),
        h("p", { class: "lead" }, "The reasons hikers gave for the choice they made.")),
      h("div", { class: "note" }, h("b", {}, "Reading this view"),
        h("div", {}, "Explanations were found by reading every account with a stated reason. Each account is a short summary of the hiker's entry, written by the model; “Read the entry” opens the hiker's own words."),
        h("div", { class: "muted" }, "Counts show what hikers wrote about, not how often it happens on the trail."))),
    ...[tabs(pid, "explanations", true), filterBar(),
    (reachesBefore2011() && !(+String(d.since || "").slice(0, 4) >= 2011)) ? h("div", { class: "tiny muted" }, PRE2011) : null,
    passBox(X.passes), problemsBox(X.passes, pid), ...panelBoxes(X.panels, pid),
    X.raw_found ? h("div", { class: "note" }, h("b", {}, "Found in the raw journal text"),
      h("div", {}, `${fmt(X.raw_found)} of these accounts come from searching every entry's own text, because ${X.raw_why || "the pre-made labels had few accounts of this decision"}. They are judged the same way; read a few with “Read the entry” if in doubt.`)) : null,
    checkBox(X.checks),
    h("div", { class: "cols" }, list, detail)].filter(Boolean));
  if (sel) await showExplanation(pid, sel, X, detail); else put(detail, h("p", {}, "No explanations under this filter."));
}

async function showExplanation(pid, r, X, detail) {
  const E = await api(`/api/p/${pid}/explanations/${r.eid}${fq()}`);
  SIDE = { ...SIDE0, ...(E.side_labels || {}) };
  const card = a => {
    return h("article", { class: "acc" },
      h("div", { class: "badges" },
        h("span", { class: "chip " + (a.side === "kept" ? "kept" : a.side === "broke" ? "dep" : "") }, a.option_label),
        a.own ? null : h("span", { class: "chip" }, "Observed"),
        a.main ? null : h("span", { class: "chip" }, "Second reason"),
        a.equipped && a.side === "neutral" && E.equipment ? h("span", { class: "chip" }, "Carried " + E.equipment) : null,
        a.side === "elsewhere" ? h("span", { class: "chip elsechip" }, "Elsewhere: " + (a.place_known ? a.region : "place unknown")) : a.place_known ? null : h("span", { class: "chip" }, "Place unknown"),
        a.in_section && E.section_name ? h("span", { class: "chip" }, "In " + E.section_name) : null),
      accText(a),
      !a.summary && (a.context && a.words && !a.context.toLowerCase().includes(a.words.toLowerCase().slice(0, 40)) || (a.context && a.words && a.context.length > a.words.length + 20))
        ? h("p", { class: "small muted" }, "From: “", a.context, "”") : null,
      a.measures.length ? h("p", { class: "tiny muted" }, "Measures mentioned: " + a.measures.join(", ")) : null,
      h("div", { class: "accfoot" }, h("span", { class: "tiny muted" }, `${a.year} · ${a.hiker} · `, h("a", { href: `#/p/${pid}/raw?years=all&entry=${a.row}` }, "Read the entry"))));
  };
  const SHOW = 6;                               // longer lists start folded; the summary on top covers them
  const many = E.accounts.length > 12;
  const side = k => {
    const L = E.accounts.filter(a => a.side === k);
    if ((k === "other" || k === "neutral" || k === "elsewhere") && !L.length) return null;
    if (k === "elsewhere") {                     // other places on the trail: shown marked, never counted
      return h("details", { class: "altsec elsesec" }, h("summary", {}, h("b", {}, "From elsewhere on the trail"), ` (${L.length}, not counted)`),
        h("p", { class: "tiny muted" }, "Hikers outside this problem's area who wrote about the same thing. Their reasons can help, but they faced a different place, often with no rule, so they are kept out of every number above."),
        ...L.map(card));
    }
    if (k === "neutral") {                       // the alternative: its own section, folded
      const det = h("details", { class: "altsec" }, h("summary", {}, h("b", {}, SIDE.neutral), ` (${L.length})`),
        h("p", { class: "tiny muted" }, "These hikers took another way, and their entries give no sign the rule played a part. They are not counted on either side."),
        ...L.map(card));
      return det;
    }
    const firstUnknown = L.findIndex(a => !a.place_known);
    const cards = L.flatMap((a, i) => [E.grouped && i === firstUnknown ? h("div", { class: "groupnote" }, h("b", {}, "Place unknown"), h("span", { class: "tiny muted" }, "These may be outside the problem's region.")) : null, card(a)]).filter(Boolean);
    const box = h("div", { class: "list" }, h("div", { class: "sidehead " + k }, h("span", {}, SIDE[k]), h("span", {}, String(L.length))));
    if (!L.length) { box.append(h("p", { class: "tiny muted" }, "No accounts on this side.")); return box; }
    if (!many || L.length <= SHOW) { box.append(...cards); return box; }
    const shown = cards.slice(0, SHOW), rest = cards.slice(SHOW);
    const more = h("button", { class: "ghost small", onclick: () => { more.replaceWith(...rest); } }, `Show all ${L.length}`);
    box.append(...shown, more);
    return box;
  };
  put(detail, ...[
    h("div", { class: "kicker" }, "Hikers' explanation"),
    h("h2", { style: "font-size:30px;margin:4px 0 6px" }, E.name),
    h("p", { class: "lead", style: "font-size:17px" }, E.description),
    h("div", { class: "badges" }, ...(E.trays.length ? E.trays.map(t => h("span", { class: "chip" }, "Could be addressed by " + t)) : [h("span", { class: "chip" }, "No management tray suggested")])),
    r.measures.length ? h("p", { class: "small" }, h("b", {}, "Measures these hikers mention: "), r.measures.map(([t, n]) => `${t} (${n})`).join(", ")) : null,
    E.summary ? h("section", { class: "insum", "aria-label": "In short" },
      h("div", { class: "kicker" }, "In short"),
      h("p", {}, E.summary),
      ...E.accounts.filter(a => E.typical.includes(a.aid)).map(a => h("p", { class: "small" }, h("span", { class: "chip " + (a.side === "kept" ? "kept" : a.side === "broke" ? "dep" : "") }, SIDE[a.side] || a.side), " ", a.summary || `“${a.words}”`, " ", h("span", { class: "tiny muted" }, `${a.year} · ${a.hiker}`))),
      h("p", { class: "tiny muted" }, "Written by the model from up to 60 of these accounts, all years. " + (many ? "Below, each side shows its newest accounts first; open the rest with “Show all”." : ""))) : null,
    h("p", { class: "tiny muted" }, `Accounts newest first.${E.grouped ? " Accounts with no known place come after the others on each side." : ""}`),
    h("div", { class: "sides" }, side("kept"), side("broke")), side("neutral"), side("other"), side("elsewhere")].filter(Boolean));
}

// ── View 4: the manager's explanation ──
let _mgrTimer = null;
function problemTop(d, lead, noteKids) {
  return h("div", { class: "top" },
    h("div", { style: "display:flex;flex-direction:column;gap:8px;max-width:760px" },
      h("a", { href: "#/", class: "small noprint" }, "← All problems"), h("div", { class: "eyebrow" }, "Decision context · " + d.title),
      h("h1", {}, d.decision ? d.decision.charAt(0).toUpperCase() + d.decision.slice(1) : d.title),
      h("p", { class: "lead" }, lead)),
    h("div", { class: "note" }, ...noteKids));
}
const LBL = { "fits": "Fits", "goes against": "Goes against", "doesn't address it": "Doesn't address it" };

async function pageManagers(pid) {
  const p = await api(`/api/problems/${pid}`), d = p.definition;
  DONE[pid] = p.status === "done";
  if (!DONE[pid]) { location.hash = `#/p/${pid}`; return; }
  const sel = +(hashParam("run") || 0);
  const M = await api(`/api/p/${pid}/manager${fq(sel ? { hid: sel } : {})}`);
  const kind = h("select", { id: "mk" }, ...M.kinds.map(k => h("option", { value: k }, k)));
  const text = h("textarea", { id: "mt", style: "min-height:70px", placeholder: "e.g. “Hikers skip the canister because it is too heavy for a thru-hike.” or “The canister rentals at Neels Gap help hikers comply.”" });
  const msg = h("span", { class: "small muted", role: "status" });
  const go = h("button", { onclick: async () => {
      go.disabled = true; msg.textContent = "";
      try { const r = await api(`/api/p/${pid}/manager`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ kind: kind.value, text: text.value }) }); setHashParam("run", r.hid); }
      catch (e) { msg.textContent = e.message; go.disabled = false; }
    } }, "Test it");
  const form = h("section", { class: "card", style: "display:flex;flex-direction:column;gap:12px" },
    h("h2", {}, "Test the manager's explanation"),
    h("p", { class: "small muted" }, "Write it the way you would explain it to a colleague: why hikers make this choice, or what a measure does. Each one is checked against every account that gives a reason, newest years first, and earlier runs are kept. Hikers' explanations (the first tab) never change."),
    h("div", { class: "mform" },
      h("label", { class: "fieldset" }, h("span", {}, "Kind"), kind),
      h("label", { class: "fieldset" }, h("span", {}, "Manager's explanation"), text)),
    h("div", { class: "toolbar" }, go, msg));
  const parts = [problemTop(d, "Test your own explanation against what hikers wrote.",
      [h("b", {}, "Reading this view"), h("div", {}, "Each account is labeled: fits your explanation, goes against it, or doesn't address it. Silence is not evidence either way."),
       h("div", { class: "muted" }, "Counts show what hikers wrote about, not how often it happens on the trail.")]),
    tabs(pid, "managers", true), filterBar(), form];
  if (!M.runs.length) { put($app, ...parts, h("p", { class: "muted" }, "No explanations tested yet.")); return; }
  const D = M.detail, cur = D.run, prev = D.prev;
  const tick = async (r, box) => { try { await api(`/api/p/${pid}/ticks`, { method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ kind: "manager", ref: String(r.hid), included: box.checked }) }); } catch (e) { box.checked = !box.checked; } };
  const runs = h("nav", { class: "runs noprint", "aria-label": "Your runs" },
    ...M.runs.map((r, i) => {
      const box = h("input", { type: "checkbox", "aria-label": `Include run ${i + 1} in the summary` }); box.checked = r.included;
      box.addEventListener("change", () => tick(r, box));
      const st = r.status === "done" ? "" : r.status === "failed" ? " · failed" : ` · reading ${r.judged} of ${r.total}`;
      return h("div", { class: "exrow" }, MODE === "static" ? null : h("label", { class: "incl", title: "Include in the summary" }, box),
        h("button", { class: "run", "aria-current": r.hid === cur.hid ? "true" : null, onclick: () => setHashParam("run", r.hid) },
          h("b", {}, `Run ${i + 1} · ${r.kind}${st}`), h("span", { class: "small" }, r.text)));
    }),
    h("p", { class: "tiny muted" }, "Ticked runs go into the summary. Your runs are yours; other managers don't see them."));
  const n = M.runs.findIndex(r => r.hid === cur.hid) + 1;
  const show = hashParam("show") || (prev ? "compare" : "current");
  const showBtn = (k, label, dis) => h("button", { class: "ghost small", "aria-pressed": show === k ? "true" : "false", disabled: dis || null, onclick: () => setHashParam("show", k) }, label);
  const T = D.tally, TP = D.prev_tally;
  const box = (k, cls) => h("div", { class: "tbox " + cls }, h("span", {}, LBL[k]), h("b", {}, fmt(T[k])), show === "compare" && TP ? h("span", { class: "tiny muted" }, `previous run ${fmt(TP[k])}`) : null);
  const running = cur.status !== "done" && cur.status !== "failed";
  const chips = a => {
    const c = [];
    if (show === "compare") {
      if (a.label === "fits" && !a.hikers.length) c.push(h("span", { class: "chip new" }, "Newly explained"));
      if (a.label === "fits" && a.hikers.length) c.push(h("span", { class: "chip" }, "Also fits hikers': " + a.hikers[0]));
      if (prev && a.prev !== a.label) c.push(h("span", { class: "chip new" }, a.prev ? `Was “${LBL[a.prev]}” in the previous run` : "New in this run"));
    }
    return c;
  };
  const card = a => h("article", { class: "acc" },
    h("div", { class: "badges" },
      h("span", { class: "chip " + (a.side === "kept" ? "kept" : a.side === "broke" ? "dep" : "") }, a.option_label),
      a.own ? null : h("span", { class: "chip" }, "Observed"), a.place_known ? null : h("span", { class: "chip" }, "Place unknown"), ...chips(a)),
    accText(a),
    h("div", { class: "accfoot" }, h("span", { class: "tiny muted" }, `${a.year} · ${a.hiker} · `, h("a", { href: `#/p/${pid}/raw?years=all&entry=${a.row}` }, "Read the entry"))));
  const col = (k, cls) => {
    const L = D.accounts.filter(a => a.label === k);
    const head = h("div", { class: "sidehead " + cls }, h("span", {}, LBL[k] + (k === "fits" ? " the manager's explanation" : " it")), h("span", {}, String(L.length)));
    const cards = L.map(card);
    const boxEl = h("div", { class: "list" }, head);
    if (!L.length) { boxEl.append(h("p", { class: "tiny muted" }, running ? "Still reading…" : "None.")); return boxEl; }
    if (L.length <= 8) { boxEl.append(...cards); return boxEl; }
    const more = h("button", { class: "ghost small", onclick: () => more.replaceWith(...cards.slice(6)) }, `Show all ${L.length}`);
    boxEl.append(...cards.slice(0, 6), more); return boxEl;
  };
  const detail = h("section", { class: "card", style: "display:flex;flex-direction:column;gap:12px" },
    h("div", { class: "kicker" }, `Run ${n} · ${cur.kind} · ${cur.entered_at === "problem statement" ? "given with the problem" : "entered " + cur.created.slice(0, 16)}`),
    h("h2", {}, "“", cur.text, "”"),
    cur.restated ? h("p", { class: "small muted" }, "Tested as: ", cur.restated) : null,
    cur.caution && cur.can_show !== "yes" ? h("div", { class: "warn" }, cur.caution) : null,
    running ? h("p", { class: "small" }, h("b", {}, `Reading ${fmt(cur.judged)} of ${fmt(cur.total)} accounts`), " · newest years first; this page updates every 10 seconds. The queue pauses for it.") : null,
    cur.status === "failed" ? h("div", { class: "warn" }, "This run stopped with an error. Try writing it again.") : null,
    h("div", { class: "toolbar noprint", role: "group", "aria-label": "Show" }, showBtn("current", "This run only"),
      h("button", { class: "ghost small", disabled: !prev || null, onclick: () => { const q = new URLSearchParams(location.hash.split("?")[1] || ""); q.set("run", prev.hid); q.set("show", "current"); location.hash = location.hash.split("?")[0] + "?" + q; } }, "Go to the previous run"),
      showBtn("compare", "Compare and highlight changes", !prev)),
    h("div", { class: "tally" }, box("fits", "f"), box("goes against", "a"), box("doesn't address it", "")),
    h("p", {}, `Fits ${fmt(T["fits"])} of ${fmt(M.denom)} hikers who wrote about their own choice and gave a reason (${M.filter}); it would rank `, h("b", {}, `${D.rank} of ${D.n_hikers}`), " among hikers' explanations."));
  const measures = cur.measures.length ? h("section", { class: "card", style: "display:flex;flex-direction:column;gap:10px" },
    h("h2", {}, "Accounts that mention this measure"),
    h("p", { class: "small muted" }, `Measures: ${cur.measures.join(", ")}. ${D.measures_total} mentions among this problem's accounts with a reason${D.measures_total > D.measures.length ? `; the newest ${D.measures.length} are shown` : ""}.`),
    D.measures.length ? h("div", { class: "scroll" }, h("table", {}, h("thead", {}, h("tr", {}, h("th", {}, "Year"), h("th", {}, "Measure"), h("th", {}, "What happened"), h("th", {}, "Hiker's stance"), h("th", {}, "Hiker's words"))),
      h("tbody", {}, ...D.measures.map(m => h("tr", {}, h("td", {}, h("a", { href: `#/p/${pid}/raw?years=all&entry=${m.row}` }, String(m.year))), h("td", {}, m.note || m.type), h("td", {}, m.what), h("td", {}, m.stance), h("td", {}, "“", m.words, "”")))))) : h("p", { class: "muted" }, "None found in this problem's accounts."),
    D.elsewhere.length ? h("h3", { style: "margin-top:8px" }, "From other situations") : null,
    D.elsewhere.length ? h("p", { class: "small muted" }, "The same measures in other parts of the journals (other decisions, places or years), newest first. Not counted in this problem's numbers.") : null,
    D.elsewhere.length ? h("ul", { class: "small", style: "margin:0;padding-left:20px;display:flex;flex-direction:column;gap:6px" },
      ...D.elsewhere.map(x => h("li", {}, h("b", {}, x.type), `: ${x.what} — ${x.outcome}, stance ${x.stance}. “${x.words}” `, h("span", { class: "tiny muted" }, `${x.year} · ${x.region} · `), h("a", { class: "tiny", href: `#/p/${pid}/raw?years=all&entry=${x.row}` }, "Read the entry")))) : null) : null;
  put($app, ...parts, runs, detail, h("div", { class: "sides" }, col("fits", "fits"), col("goes against", "against")), measures);
  clearTimeout(_mgrTimer);
  if (running || M.runs.some(r => r.status === "queued" || r.status === "judging"))
    _mgrTimer = setTimeout(() => { if (location.hash.startsWith(`#/p/${pid}/managers`)) render(); }, 10000);
}

// ── Summary: all years, written on request from the ticked explanations ──
const LIMITS = "Counts show what journal writers reported, not how often things happen on the trail. Writers favor their own reasons and may leave out rule-breaking. Labels come from one local model and are not hand-checked. The tool shows evidence; the manager decides.";
function quickScan(F) {
  const M = F["manager's explanations tested (ticked)"];
  if (!M.length) return null;
  return h("div", { class: "scroll" }, h("table", {},
    h("thead", {}, h("tr", {}, h("th", {}, "Manager's explanation"), h("th", {}, "Quick-scan label"), h("th", {}, "Fits"), h("th", {}, "Rank among hikers' explanations"))),
    h("tbody", {}, ...M.map(m => h("tr", {}, h("td", {}, `Run ${m.run} · ${m.kind}: “${m.explanation}”`), h("td", {}, h("b", {}, m.label)),
      h("td", {}, `${m["fits"]} of ${m["accounts that give a reason"]}`), h("td", {}, m["rank among hikers' explanations"]))))));
}
async function pageSummary(pid) {
  const p = await api(`/api/problems/${pid}`), d = p.definition;
  DONE[pid] = p.status === "done";
  if (!DONE[pid]) { location.hash = `#/p/${pid}`; return; }
  const S = await api(`/api/p/${pid}/summary`), F = S.facts;
  const hk = F["hikers' explanations (ticked)"], mg = F["manager's explanations tested (ticked)"];
  const msg = h("span", { class: "small muted", role: "status" });
  const go = h("button", { onclick: async () => {
      go.disabled = true; msg.textContent = "Writing it (about half a minute)…";
      try { await api(`/api/p/${pid}/summary`, { method: "POST" }); render(); } catch (e) { msg.textContent = e.message; go.disabled = false; }
    } }, S.saved ? "Write it again" : "Write the summary");
  const inputs = h("section", { class: "card", style: "display:flex;flex-direction:column;gap:10px" },
    h("h2", {}, "What goes into the summary"),
    h("p", { class: "small muted" }, `All years${F.years !== "all years" ? " (" + F.years + ")" : ""}, ${F.where}. The summary has no time filter. Change what goes in by ticking or unticking explanations in the first two tabs.`),
    h("p", {}, h("b", {}, "Hikers' explanations: "), hk.length ? hk.map(x => x.explanation).join(" · ") : "none ticked"),
    h("p", {}, h("b", {}, "Manager's explanations: "), mg.length ? mg.map(x => `Run ${x.run}: “${x.explanation}”`).join(" · ") : "none ticked or finished"),
    h("div", { class: "toolbar" }, go, msg));
  const body = S.saved ? h("section", { class: "card sum", style: "display:flex;flex-direction:column;gap:12px" },
    S.saved.stale ? h("div", { class: "warn" }, "What's ticked, or the results, changed since this was written. Write it again to update it.") : null,
    h("div", { class: "kicker" }, "Summary · " + d.title),
    h("h2", {}, S.saved.headline),
    quickScan(F),
    ...S.saved.paragraphs.map(t => h("p", { style: "margin:0;line-height:1.6;max-width:80ch" }, t)),
    h("p", { class: "small muted", style: "margin:0" }, h("b", {}, "Limits. "), LIMITS),
    h("p", { class: "tiny muted", style: "margin:0" }, `Written ${S.saved.created} by the model from the ticked explanations; every number was checked against the counts.`))
    : h("p", { class: "muted" }, "Nothing written yet.");
  put($app, problemTop(d, "One page to read quickly, written from the explanations you ticked.",
      [h("b", {}, "Reading this view"), h("div", {}, "Every number comes from the counts in the other tabs. Quick-scan labels follow a fixed rule, not the model's judgment."),
       h("div", { class: "muted" }, "Counts show what hikers wrote about, not how often it happens on the trail.")]),
    tabs(pid, "summary", true), inputs, body);
}

// ── Export tab: choose parts, then HTML or PDF ──
async function pageExport(pid) {
  const p = await api(`/api/problems/${pid}`), d = p.definition;
  DONE[pid] = p.status === "done";
  const live = MODE === "live";
  const parts = [["summary", "Summary", DONE[pid] && live], ["explanations", "Hikers' explanations", DONE[pid]], ["managers", "Manager's explanation (your runs)", DONE[pid] && live], ["raw", "Raw journal entries", true]];
  const boxes = parts.map(([id, label, ok]) => h("label", {}, h("input", { type: "checkbox", value: id, ...(ok ? { checked: id !== "raw" } : { disabled: true }) }), label));
  const msg = h("p", { class: "small muted", role: "status" });
  const e = x => String(x ?? "").replace(/[&<>"]/g, ch => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[ch]));
  let sideName = { ...SIDE0 };
  const quote = a => `<p class="small">${a.summary ? e(a.summary) : `“${e(a.words)}”`} <span class="tiny muted">${e(a.option_label)} · ${a.year} · ${e(a.hiker)}</span></p>`;
  async function partSummary() {
    const S = await api(`/api/p/${pid}/summary`);
    if (!S.saved) return `<h2>Summary</h2><p class="muted">No summary written yet (Summary tab).</p>`;
    const M = S.facts["manager's explanations tested (ticked)"];
    return `<h2>Summary</h2>${S.saved.stale ? `<p class="small muted">Note: what's ticked changed after this summary was written.</p>` : ""}<h3>${e(S.saved.headline)}</h3>` +
      (M.length ? `<table><thead><tr><th>Manager's explanation</th><th>Quick-scan label</th><th>Fits</th><th>Rank</th></tr></thead><tbody>${M.map(m => `<tr><td>Run ${m.run}: “${e(m.explanation)}”</td><td><b>${e(m.label)}</b></td><td>${m.fits} of ${m["accounts that give a reason"]}</td><td>${e(m["rank among hikers' explanations"])}</td></tr>`).join("")}</tbody></table>` : "") +
      S.saved.paragraphs.map(t => `<p>${e(t)}</p>`).join("") + `<p class="small muted"><b>Limits.</b> ${e(LIMITS)}</p>`;
  }
  async function partHikers() {
    const X = await api(`/api/p/${pid}/explanations${fq()}`);
    sideName = { ...SIDE0, ...(X.side_labels || {}) };
    let out = `<h2>Hikers' explanations</h2><p class="small muted">${e(X.filter)} · most given first among ${X.denom} hikers who wrote about their own choice and gave a reason.</p>`;
    if (X.passes) { const Pz = X.passes, I = Pz.inside, O = Pz.outside; out += `<section class="card"><p><b>Everyone who passed the section: ${Pz.total}.</b> Camped in the section: ${I.in_ok + I.in_dep + I.in_none} (${e(Pz.comply)} ${I.in_ok}; ${e(Pz.depart)} ${I.in_dep}; ${e(Pz.topic)} not mentioned ${I.in_none}). Stayed outside: ${O.out_rule + (O.out_risk || 0) + O.out_alt + O.out_none} (because of the rule ${O.out_rule}; because of ${e(Pz.risk)} ${O.out_risk || 0}; other reasons ${O.out_alt}; no reason ${O.out_none}). Where they slept unclear: ${Pz.unclear}.</p><p class="tiny muted">Counts are hikers who kept journals, not everyone on the trail.</p></section>`; }
    X.rows = sideSorted(X);
    for (const [i, r] of X.rows.entries()) {
      msg.textContent = `Collecting hikers' explanations (${i + 1} of ${X.rows.length})…`;
      const E = await api(`/api/p/${pid}/explanations/${r.eid}${fq()}`);
      out += `<section class="card" style="margin:12px 0"><h3>${i + 1}. ${e(r.name)}</h3><p>${e(r.description)}</p>` +
        `<p class="small"><b>${r.n} of ${X.denom}</b> · kept ${r.kept} · departed ${r.broke}${X.has_neutral ? ` · alternative ${r.neutral}` : ""}${r.measures.length ? ` · measures mentioned: ${e(r.measures.map(([t, n]) => `${t} (${n})`).join(", "))}` : ""}</p>` +
        (E.summary ? `<p><b>In short:</b> ${e(E.summary)}</p>` : "") +
        ["kept", "neutral", "broke"].map(k => { const L = E.accounts.filter(a => a.side === k).slice(0, 4); return L.length ? `<p class="tiny muted" style="margin-top:8px">${sideName[k]}</p>` + L.map(quote).join("") : ""; }).join("") + `</section>`;
    }
    return out;
  }
  async function partManagers() {
    const M0 = await api(`/api/p/${pid}/manager${fq()}`);
    if (!M0.runs.length) return `<h2>Manager's explanation</h2><p class="muted">No explanations tested yet.</p>`;
    let out = `<h2>Manager's explanation</h2>`;
    for (const [i, r] of M0.runs.entries()) {
      if (r.status !== "done") continue;
      const M = await api(`/api/p/${pid}/manager${fq({ hid: r.hid })}`), D = M.detail;
      out += `<section class="card" style="margin:12px 0"><h3>Run ${i + 1} · ${e(r.kind)}: “${e(r.text)}”</h3>` + (r.restated ? `<p class="small muted">Tested as: ${e(r.restated)}</p>` : "") +
        (r.caution && r.can_show !== "yes" ? `<p class="small"><b>Caution:</b> ${e(r.caution)}</p>` : "") +
        `<p>Fits ${D.tally["fits"]}, goes against ${D.tally["goes against"]}, doesn't address it ${D.tally["doesn't address it"]} (${e(M.filter)}); rank ${D.rank} of ${D.n_hikers} among hikers' explanations.</p>` +
        ["fits", "goes against"].map(k => { const L = D.accounts.filter(a => a.label === k).slice(0, 5); return L.length ? `<p class="tiny muted" style="margin-top:8px">${k === "fits" ? "Fits" : "Goes against"}</p>` + L.map(quote).join("") : ""; }).join("") + `</section>`;
    }
    return out;
  }
  async function partRaw() {
    const list = await api(`/api/p/${pid}/entries${fq({ limit: 5000 })}`), c = await api(`/api/p/${pid}/counts${fq()}`);
    const texts = [];
    for (const [i, r] of list.items.entries()) { if (i % 20 === 0) msg.textContent = `Collecting entries (${i} of ${list.total})…`; texts.push(await api(`/api/entry/${r.row}`)); }
    return `<h2>Raw journal entries</h2><p class="small muted">${e(c.filter)} · ${c.accounts} accounts in ${c.entries} entries</p>` +
      texts.map(t => `<article class="entry"><span class="tiny muted">${e(t.date || t.year)} · ${e(t.hiker)} · ${e(t.region && t.region !== "Region unknown" ? t.region : "Place unknown")} · entry ${t.row}</span><h3>${e(t.title)}</h3><p>${e(t.text)}</p></article>`).join("");
  }
  async function build() {
    const chosen = [...document.querySelectorAll(".checks input:checked")].map(x => x.value);
    if (!chosen.length) throw new Error("Tick at least one part.");
    const fn = { summary: partSummary, explanations: partHikers, managers: partManagers, raw: partRaw };
    let body = "";
    for (const k of ["summary", "explanations", "managers", "raw"]) if (chosen.includes(k)) body += await fn[k]();
    const css = await (await fetch("app.css")).text();
    msg.textContent = "";
    return `<!doctype html><html lang="en"><head><meta charset="utf-8"><title>${e(d.title)}</title><style>${css} body{background:#fff} section.card{break-inside:avoid}</style></head><body><div class="wrap">` +
      `<div class="eyebrow">TrailTensions · ${e(d.title)}</div><h1>${e(d.title)}</h1><p class="lead">${e(d.decision)}</p>` +
      `<p class="small muted">Exported ${new Date().toLocaleString()} by ${e(USER ? USER.name : "")} · ${e(META.base_version)}</p>` + body + `</div></body></html>`;
  }
  const fname = d.title.replace(/[^\w\- ]+/g, "").trim().replace(/\s+/g, "_") + ".html";
  put($app, problemTop(d, "Save the views as a file to share or print.", [h("b", {}, "Export"), h("div", {}, "Each part is exported as it stands now, with the time filter above (the summary always covers all years).")]),
    tabs(pid, "export", true), filterBar(null),
    h("section", { class: "card", style: "display:flex;flex-direction:column;gap:12px" }, h("h2", {}, "Export"),
      h("p", { class: "small muted" }, "Choose what to include. Raw journal entries can be long, so they are off by default."),
      h("div", { class: "checks" }, ...boxes),
      h("div", { class: "toolbar" },
        h("button", { class: "ghost", onclick: async () => { try { const doc = await build(); const a = h("a", { href: URL.createObjectURL(new Blob([doc], { type: "text/html" })), download: fname }); document.body.append(a); a.click(); a.remove(); } catch (er) { msg.textContent = er.message; } } }, "Download HTML"),
        h("button", { class: "ghost", onclick: async () => { const w = window.open("", "_blank"); try { const doc = await build(); w.document.write(doc); w.document.close(); setTimeout(() => w.print(), 800); } catch (er) { w.close(); msg.textContent = er.message; } } }, "Save as PDF")),
      msg));
}

// ── Router ──
async function render() {
  try {
    if (!TOKEN && MODE === "live") { if (await staticReady()) { MODE = "static"; META = null; } else return pageSignIn(); }
    if (!_healthTimer) { checkHealth(); _healthTimer = setInterval(checkHealth, 60000); }
    if (MODE === "live" && !USER) USER = await api("/api/me");
    if (!META) META = await api("/api/meta");
    const r = route();
    if (!r[0]) return await pageProblems();
    if (r[0] === "p" && r.length === 2) return await pageProblem(+r[1]);
    if (r[0] === "p" && r[2].startsWith("raw")) return await pageRaw(+r[1]);
    if (r[0] === "p" && r[2].startsWith("explanations")) return await pageExplanations(+r[1]);
    if (r[0] === "p" && r[2].startsWith("managers")) return await pageManagers(+r[1]);
    if (r[0] === "p" && r[2].startsWith("summary")) return await pageSummary(+r[1]);
    if (r[0] === "p" && r[2].startsWith("export")) return await pageExport(+r[1]);
    put($app, h("p", {}, "This view is not built yet. ", h("a", { href: "#/" }, "Back to problems")));
    } catch (e) {
    if (e instanceof SignInNeeded) return pageSignIn("Please sign in again.");
    if (e instanceof Offline) {
      if (await staticReady()) { MODE = "static"; META = null; checkHealth(); return render(); }   // computer off: published copy
      checkHealth(); return put($app, h("p", { style: "margin-top:24px" }, h("button", { onclick: render }, "Try again")));
    }
    if (e instanceof NeedsLive) return put($app, h("p", { style: "margin-top:12px" }, h("a", { href: "#/" }, "← All problems")),
      h("section", { class: "card", style: "display:flex;flex-direction:column;gap:10px;max-width:640px" }, h("h2", {}, "Needs sign-in"),
        h("p", {}, e.message + " Finished problems can still be read in the other tabs."), h("div", { class: "toolbar" }, h("button", { onclick: () => pageSignIn() }, "Sign in"))));
    put($app, h("div", { class: "warn" }, "Something went wrong: " + e.message), h("p", {}, h("a", { href: "#/" }, "Back to problems")));
  } finally {
    if ((MODE === "static" || (USER && TOKEN)) && !document.querySelector("#app .userbar") && !document.querySelector("#app form.signin")) { const ub = userBar(); if (ub) $app.prepend(ub); }
  }
}
render();
