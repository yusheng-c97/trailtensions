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

async function api(path, opts) {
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
        TOKEN = r.token; store.set("tt_token", TOKEN); USER = r.user; p.value = ""; render();
      } catch (ex) { msg.textContent = ex.message; go.disabled = false; p.select(); }
    } },
    h("h2", { id: "si-h" }, "Sign in"),
    h("label", { for: "si-user" }, "Username"), u,
    h("label", { for: "si-pass" }, "Password"), p,
    h("div", { class: "toolbar", style: "margin-top:12px" }, go), msg,
    h("p", { class: "tiny muted" }, "Accounts are made by the research team. Ask them if you need one or forgot your password."));
  put($app, h("div", { class: "eyebrow" }, "TrailTensions"), h("h1", {}, "Hikers' decisions on the Appalachian Trail"), form);
  u.focus();
}
async function signOut() {
  try { await api("/api/logout", { method: "POST" }); } catch (e) {}
  TOKEN = null; USER = null; store.set("tt_token", null); location.hash = "#/"; pageSignIn("Signed out.");
}
function userBar() {
  return USER ? h("div", { class: "userbar noprint" }, h("span", { class: "small muted" }, "Signed in as " + USER.name),
    h("button", { class: "ghost small", onclick: signOut }, "Sign out")) : null;
}
let _healthTimer = null;
async function checkHealth() {                 // a banner when the PC is off or the worker has stopped
  let banner = document.getElementById("health");
  if (!banner) { banner = h("div", { id: "health", class: "warn noprint", role: "status" }); banner.hidden = true; document.body.prepend(banner); }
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
    h("option", { value: "last" }, "Last N years…"));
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
    t("explanations", "Hikers' explanations", DONE[pid]), t("managers", "Manager's explanation", false),
    t("summary", "Summary", false), t("raw", "Raw journal entries", ready), t("export", "Export", ready));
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
    h("td", {}, (p.status === "done" || p.readable) ? h("a", { href: `#/p/${p.pid}/raw` }, p.title) : h("a", { href: `#/p/${p.pid}` }, p.title || "(untitled)"),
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
  const collect = () => ({ title: title.value.trim(), decision: decision.value.trim(), regions: region.value(), since: since.value,
    out_of_scope: oos.value.split("\n").map(s => s.trim()).filter(Boolean), manager_explanation: mine.value.trim(),
    questions_for_manager: d.questions_for_manager || [] });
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
        f("Since", since, "The year the rule or concern began, if there is one. Every view then offers a filter for accounts from that year on.")),
      f("Not part of this problem (optional, one per line)", oos, "Things that look similar but should be left out, e.g. fuel canisters for a bear canister problem."),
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
    h("div", { class: "stats small" }, ...opts.map(o => h("span", { class: "chip " + (o.keeps_norm ? "kept" : "dep") }, `${o.label}: ${fmt(c.by_option[o.id] || 0)}`)),
      h("span", { class: "chip" }, `something else or unclear: ${fmt((c.by_option["none of these"] || 0) + (c.by_option["unclear"] || 0))}`)),
    h("div", { class: "tiny muted" }, d.options_origin ? "The choices above were found in hikers' journals, not set in advance." : ""),
    h("div", { class: "small muted" }, `Own experience ${fmt(c.own[1] || 0)} · observed or heard ${fmt(c.own[0] || 0)} · reason stated ${fmt(c.stated[1] || 0)}. `,
      (c.regions && c.regions.length ? `${fmt(c.place_unknown)} of these have no known place and are kept; accounts known to be outside ${c.regions.join(", ")} are left out. ` : ""),
      `${yrs.stage2_done ? "Out of" : "So far, of"} ${fmt(c.selected)} accounts ${yrs.stage2_done ? "found by search" : "read"}, ${fmt(c.rejected)} were judged not about this problem and ${fmt(c.unsure)} stayed unsure. Counts show what hikers wrote about, not how often it happens on the trail.`),
    reachesBefore2011() ? h("div", { class: "tiny muted" }, PRE2011) : null,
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
        h("span", { class: "tiny muted" }, `${r.date} · ${r.hiker}`, r.place_known ? null : h("span", { class: "chip mini" }, "place unknown")),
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
const SIDE = { kept: "Kept to the norm", broke: "Departed from the norm", other: "Something else or unclear" };

function twoBar(k, d, max) {
  const w = n => `${Math.max(n ? 3 : 0, 70 * n / Math.max(1, max))}%`;
  return h("span", { class: "two", "aria-hidden": "true" },
    h("span", { class: "l" }, h("span", { class: "nk" }, String(k)), h("span", { class: "bk", style: `width:${w(k)}` })),
    h("span", { class: "mid" }),
    h("span", { class: "r" }, h("span", { class: "bd", style: `width:${w(d)}` }), h("span", { class: "nd" }, String(d))));
}

async function pageExplanations(pid) {
  const p = await api(`/api/problems/${pid}`), d = p.definition;
  DONE[pid] = p.status === "done";
  if (!DONE[pid]) { location.hash = `#/p/${pid}`; return; }
  const X = await api(`/api/p/${pid}/explanations${fq()}`);
  const sel = X.rows.find(r => r.eid === hashParam("ex")) || X.rows[0];
  const max = Math.max(1, ...X.rows.map(r => Math.max(r.kept, r.broke)));
  const tick = async (r, box) => { try { await api(`/api/p/${pid}/ticks`, { method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ kind: "hiker", ref: r.eid, included: box.checked }) }); } catch (e) { box.checked = !box.checked; alert(e.message); } };
  const list = h("nav", { class: "nav exlist noprint", "aria-label": "Hikers' explanations" },
    h("h2", {}, "How hikers explained their choice"),
    X.small ? h("div", { class: "warn" }, `Only ${X.denom} accounts with a stated reason in this time (fewer than ${META.min_n}), so the list is in A–Z order, not ranked. Choose a longer time to rank it.`) : null,
    h("p", { class: "tiny muted" }, (X.small ? "" : `Most-given first, among ${fmt(X.denom)} hikers who wrote about their own choice and gave a reason (${X.filter}). `) +
      "Bars count those accounts: kept to the norm (left), departed from it (right). Accounts a hiker only observed or heard about are listed but not counted. Tick an explanation to include it in the summary."),
    h("div", { class: "two tiny", style: "font-weight:700", "aria-hidden": "true" }, h("span", { class: "l", style: "color:var(--kept)" }, "Kept"), h("span", { class: "mid", style: "visibility:hidden" }), h("span", { class: "r", style: "color:var(--dep)" }, "Departed")),
    ...X.rows.map(r => {
      const box = h("input", { type: "checkbox", "aria-label": `Include ${r.name} in the summary` }); box.checked = r.included;
      box.addEventListener("change", () => tick(r, box));
      return h("div", { class: "exrow" }, h("label", { class: "incl", title: "Include in the summary" }, box),
        h("button", { class: "row", "aria-current": r.eid === sel.eid ? "true" : null, "aria-label": `${r.name}: ${r.n} of ${X.denom} accounts, ${r.kept} kept to the norm, ${r.broke} departed`, onclick: () => setHashParam("ex", r.eid) },
          h("b", {}, r.name),
          h("span", { class: "tiny muted" }, `${fmt(r.n)} of ${fmt(X.denom)} accounts` + (r.observed ? ` · ${r.observed} observed` : "")),
          twoBar(r.kept, r.broke, max)));
    }),
    h("p", { class: "tiny muted" }, `${fmt(X.none)} accounts with a stated reason fit none of these explanations.`));
  const detail = h("main", { class: "read", id: "exdetail" }, h("p", { class: "muted" }, "Loading…"));
  put($app, 
    h("div", { class: "top" },
      h("div", { style: "display:flex;flex-direction:column;gap:8px;max-width:760px" },
        h("a", { href: "#/", class: "small noprint" }, "← All problems"), h("div", { class: "eyebrow" }, "Decision context · " + d.title),
        h("h1", {}, d.decision ? d.decision.charAt(0).toUpperCase() + d.decision.slice(1) : d.title),
        h("p", { class: "lead" }, "The reasons hikers gave for the choice they made, in their own words.")),
      h("div", { class: "note" }, h("b", {}, "Reading this view"),
        h("div", {}, "Explanations were found by reading every account with a stated reason. Each quote is the hiker's own words, checked against the journal."),
        h("div", { class: "muted" }, "Counts show what hikers wrote about, not how often it happens on the trail."))),
    ...[tabs(pid, "explanations", true), filterBar(),
    reachesBefore2011() ? h("div", { class: "tiny muted" }, PRE2011) : null,
    h("div", { class: "cols" }, list, detail)].filter(Boolean));
  if (sel) await showExplanation(pid, sel, X, detail); else put(detail, h("p", {}, "No explanations under this filter."));
}

async function showExplanation(pid, r, X, detail) {
  const E = await api(`/api/p/${pid}/explanations/${r.eid}${fq()}`);
  const card = a => {
    return h("article", { class: "acc" },
      h("div", { class: "badges" },
        h("span", { class: "chip " + (a.side === "kept" ? "kept" : a.side === "broke" ? "dep" : "") }, a.option_label),
        a.own ? null : h("span", { class: "chip" }, "Observed"),
        a.main ? null : h("span", { class: "chip" }, "Second reason"),
        a.place_known ? null : h("span", { class: "chip" }, "Place unknown")),
      h("p", { class: "quote" }, "“", a.words || "", "”", a.words_check === "not_found" ? h("span", { class: "tiny muted" }, " (wording not found in the entry; read it to check)") : null),
      a.context && a.words && !a.context.toLowerCase().includes(a.words.toLowerCase().slice(0, 40)) || (a.context && a.words && a.context.length > a.words.length + 20)
        ? h("p", { class: "small muted" }, "From: “", a.context, "”") : null,
      a.measures.length ? h("p", { class: "tiny muted" }, "Measures mentioned: " + a.measures.join(", ")) : null,
      h("div", { class: "accfoot" }, h("span", { class: "tiny muted" }, `${a.year} · ${a.hiker} · `, h("a", { href: `#/p/${pid}/raw?years=all&entry=${a.row}` }, "Read the entry"))));
  };
  const side = k => {
    const L = E.accounts.filter(a => a.side === k);
    if (k === "other" && !L.length) return null;
    const firstUnknown = L.findIndex(a => !a.place_known);
    return h("div", { class: "list" }, h("div", { class: "sidehead " + k }, h("span", {}, SIDE[k]), h("span", {}, String(L.length))),
      ...L.flatMap((a, i) => [E.grouped && i === firstUnknown ? h("div", { class: "groupnote" }, h("b", {}, "Place unknown"), h("span", { class: "tiny muted" }, "These may be outside the problem's region.")) : null, card(a)]).filter(Boolean),
      L.length ? null : h("p", { class: "tiny muted" }, "No accounts on this side."));
  };
  put(detail, ...[
    h("div", { class: "kicker" }, "Hikers' explanation"),
    h("h2", { style: "font-size:30px;margin:4px 0 6px" }, E.name),
    h("p", { class: "lead", style: "font-size:17px" }, E.description),
    h("div", { class: "badges" }, ...(E.trays.length ? E.trays.map(t => h("span", { class: "chip" }, "Could be addressed by " + t)) : [h("span", { class: "chip" }, "No management tray suggested")])),
    r.measures.length ? h("p", { class: "small" }, h("b", {}, "Measures these hikers mention: "), r.measures.map(([t, n]) => `${t} (${n})`).join(", ")) : null,
    h("p", { class: "tiny muted" }, `Accounts newest first.${E.grouped ? " Accounts with no known place come after the others on each side." : ""}`),
    h("div", { class: "sides" }, side("kept"), side("broke")), side("other")].filter(Boolean));
}

// ── Export tab: choose parts, then HTML or PDF (only raw entries exist so far) ──
async function pageExport(pid) {
  const p = await api(`/api/problems/${pid}`), d = p.definition;
  const parts = [["explanations", "Hikers' explanations", false], ["managers", "Manager's explanation", false], ["summary", "Summary", false], ["raw", "Raw journal entries", true]];
  const boxes = parts.map(([id, label, ok]) => h("label", {}, h("input", { type: "checkbox", value: id, ...(ok ? { checked: true } : { disabled: true }) }), label + (ok ? "" : " (coming)")));
  const msg = h("p", { class: "small muted" });
  async function build() {
    const f = filters(), q = fq({ limit: 5000 });
    const list = await api(`/api/p/${pid}/entries${q}`), c = await api(`/api/p/${pid}/counts${fq()}`);
    msg.textContent = `Collecting ${list.total} entries…`;
    const texts = [];
    for (const r of list.items) texts.push(await api(`/api/entry/${r.row}`));
    const css = await (await fetch("app.css")).text();
    const e = s => String(s ?? "").replace(/[&<>"]/g, ch => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[ch]));
    msg.textContent = "";
    return `<!doctype html><html lang="en"><head><meta charset="utf-8"><title>${e(d.title)}</title><style>${css}</style></head><body><div class="wrap">` +
      `<div class="eyebrow">TrailTensions · ${e(d.title)}</div><h1>${e(d.title)}</h1><p class="lead">${e(d.decision)}</p>` +
      `<p class="small muted">Raw journal entries · ${e(c.filter)} · ${c.accounts} accounts in ${c.entries} entries · exported ${new Date().toLocaleString()} · ${e(META.base_version)}</p>` +
      texts.map(t => `<article class="entry"><span class="tiny muted">${e(t.date || t.year)} · ${e(t.hiker)} · ${e(t.region && t.region !== "Region unknown" ? t.region : "Place unknown")} · entry ${t.row}</span><h3>${e(t.title)}</h3><p>${e(t.text)}</p></article>`).join("") +
      `</div></body></html>`;
  }
  put($app, h("div", { class: "top" }, h("div", { style: "display:flex;flex-direction:column;gap:8px" },
      h("a", { href: "#/", class: "small" }, "← All problems"), h("h1", {}, d.title))),
    tabs(pid, "export", true), filterBar(null),
    h("section", { class: "card", style: "display:flex;flex-direction:column;gap:12px" }, h("h2", {}, "Export"),
      h("p", { class: "small muted" }, "Choose what to include. Each part is exported as it stands now, with the time filter above."),
      h("div", { class: "checks" }, ...boxes),
      h("div", { class: "toolbar" },
        h("button", { class: "ghost", onclick: async () => { const doc = await build(); const a = h("a", { href: URL.createObjectURL(new Blob([doc], { type: "text/html" })), download: d.title.replace(/[^\w\- ]+/g, "").trim().replace(/\s+/g, "_") + ".html" }); document.body.append(a); a.click(); a.remove(); } }, "Download HTML"),
        h("button", { class: "ghost", onclick: async () => { const w = window.open("", "_blank"); const doc = await build(); w.document.write(doc); w.document.close(); w.onload = () => w.print(); setTimeout(() => w.print(), 800); } }, "Save as PDF")),
      msg));
}

// ── Router ──
async function render() {
  try {
    if (!_healthTimer) { checkHealth(); _healthTimer = setInterval(checkHealth, 60000); }
    if (!TOKEN) return pageSignIn();
    if (!USER) USER = await api("/api/me");
    if (!META) META = await api("/api/meta");
    const r = route();
    if (!r[0]) return await pageProblems();
    if (r[0] === "p" && r.length === 2) return await pageProblem(+r[1]);
    if (r[0] === "p" && r[2].startsWith("raw")) return await pageRaw(+r[1]);
    if (r[0] === "p" && r[2].startsWith("explanations")) return await pageExplanations(+r[1]);
    if (r[0] === "p" && r[2].startsWith("export")) return await pageExport(+r[1]);
    put($app, h("p", {}, "This view is not built yet. ", h("a", { href: "#/" }, "Back to problems")));
    } catch (e) {
    if (e instanceof SignInNeeded) return pageSignIn("Please sign in again.");
    if (e instanceof Offline) { checkHealth(); return put($app, h("p", { style: "margin-top:24px" }, h("button", { onclick: render }, "Try again"))); }
    put($app, h("div", { class: "warn" }, "Something went wrong: " + e.message), h("p", {}, h("a", { href: "#/" }, "Back to problems")));
  } finally {
    if (USER && TOKEN && !document.querySelector("#app .userbar")) { const ub = userBar(); if (ub) $app.prepend(ub); }
  }
}
render();
