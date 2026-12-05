"use strict";

// ------------------------------------------------------------ helpers
const $ = (s, el = document) => el.querySelector(s);
const $$ = (s, el = document) => [...el.querySelectorAll(s)];
const esc = (v) => String(v ?? "").replace(/[&<>"']/g, (c) =>
  ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const main = () => $("#main");

async function api(path, opts = {}) {
  const init = { method: opts.method || "GET", headers: {} };
  if (opts.body !== undefined) {
    init.body = JSON.stringify(opts.body);
    init.headers["Content-Type"] = "application/json";
  }
  const r = await fetch("/api" + path, init);
  if (!r.ok) {
    let msg = r.statusText;
    try { msg = (await r.json()).detail || msg; } catch {}
    toast(msg);
    throw new Error(msg);
  }
  return r.json();
}

function toast(msg) {
  const t = $("#toast");
  t.textContent = msg;
  t.classList.add("on");
  clearTimeout(toast._t);
  toast._t = setTimeout(() => t.classList.remove("on"), 2200);
}

const SCOPE_LABEL = { qatar: "Qatar", gulf_remote: "Gulf remote", remote: "Remote" };
const ELIG_LABEL = { apply: "Eligible", unclear: "Eligibility unclear", skip: "Skipped" };
const STATUS_LABEL = {
  new: "Saved", queued: "Queued for tailoring", tailored: "Tailored, to review", ready: "Ready to apply",
  applied: "Applied", contacted: "Contacted", interviewing: "Interviewing", offer: "Offer",
  rejected: "Rejected", skipped: "Skipped",
};

function ago(iso) {
  if (!iso) return "";
  const d = (Date.now() - new Date(iso).getTime()) / 36e5;
  if (isNaN(d)) return esc(iso);
  if (d < 1) return "just now";
  if (d < 24) return `${Math.round(d)}h ago`;
  const days = Math.round(d / 24);
  return days === 1 ? "1 day ago" : `${days} days ago`;
}
const fmtDate = (iso) => iso ? new Date(iso).toLocaleString(undefined,
  { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" }) : "";

function scoreBadge(s) {
  if (s === null || s === undefined) return `<span class="score" title="Not scored yet">–</span>`;
  const cls = s >= 70 ? "hi" : s >= 50 ? "mid" : "lo";
  return `<span class="score ${cls}">${s}</span>`;
}
const scopeTag = (s) => `<span class="tag ${/remote/i.test(s || "") ? "remote" : "qatar"}">${esc(SCOPE_LABEL[s] || s || "")}</span>`;
const eligTag = (e, reason) => e
  ? `<span class="tag ${esc(e)}" title="${esc(reason || "")}">${esc(ELIG_LABEL[e])}</span>` : "";

let MASTERS = [];
const masterLabel = (id) => (MASTERS.find((m) => m.id === id) || {}).label || "";

// ------------------------------------------------------------ chrome
async function refreshSide() {
  try {
    const s = await api("/summary");
    const b = s.by_status || {};
    $("#c-jobs").textContent = s.total || "";
    $("#c-review").textContent = (b.tailored || 0) || "";
    $("#c-answers").textContent = s.answers_to_review || "";
    $("#c-masters").textContent = s.masters_waiting || "";
    api("/setup").then((st) => { const n = st.steps.filter((x) => !x.done).length; $("#c-start").textContent = n || ""; $("#nav-start").hidden = n === 0; }).catch(() => {});
    const pct = Math.min(100, Math.round((s.tailored_today / Math.max(1, s.daily_cap)) * 100));
    $("#cap").innerHTML = `Tailored today: <b>${s.tailored_today}</b> of ${s.daily_cap}
      <div class="meter"><i style="width:${pct}%"></i></div>`;
    $("#lastrun").innerHTML = s.last_run
      ? `Last run ${ago(s.last_run.started_at)} · ${esc(s.last_run.status)}` : "No runs yet";
    return s;
  } catch { return {}; }
}

// ------------------------------------------------------------ router
const views = { start: viewStart, jobs: viewJobs, review: viewReview, tracker: viewTracker, answers: viewAnswers,
  searches: viewSearches, masters: viewMasters, settings: viewSettings };

async function route() {
  const [name, arg] = (location.hash.slice(1) || "jobs").split("/");
  const view = views[name] || viewJobs;
  $$("#nav a").forEach((a) => a.classList.toggle("on", a.dataset.view === (views[name] ? name : "jobs")));
  closeDrawer();
  main().innerHTML = `<div class="loading">Loading…</div>`;
  try { await view(arg); } catch (e) { main().innerHTML = `<div class="empty"><b>Something went wrong</b>${esc(e.message)}</div>`; }
  refreshSide();
}
window.addEventListener("hashchange", route);

// ------------------------------------------------------------ jobs
const jobFilters = { status: "", eligibility: "", scope: "", q: "", sort: "score" };

async function viewJobs() {
  main().innerHTML = `
    <h1>Jobs</h1>
    <p class="sub">Everything the copilot found, best fit first.</p>
    <div class="bar">
      <input type="search" id="f-q" placeholder="Search title, company, location" value="${esc(jobFilters.q)}">
      <select id="f-elig"><option value="">Any eligibility</option><option value="apply">Eligible</option>
        <option value="unclear">Eligibility unclear</option><option value="skip">Skipped</option><option value="unscored">Not scored yet</option></select>
      <select id="f-status"><option value="">Any status</option>
        ${Object.entries(STATUS_LABEL).map(([k, v]) => `<option value="${k}">${v}</option>`).join("")}</select>
      <span class="grow"></span>
      <select id="f-sort"><option value="score">Best fit</option><option value="newest">Newest posting</option>
        <option value="found">Recently found</option><option value="company">Company</option></select>
    </div>
    <div class="card" id="jobs-table"></div>`;
  for (const [id, key] of [["f-elig", "eligibility"], ["f-status", "status"], ["f-sort", "sort"]]) {
    $("#" + id).value = jobFilters[key];
    $("#" + id).onchange = (e) => { jobFilters[key] = e.target.value; loadJobs(); };
  }
  let t;
  $("#f-q").oninput = (e) => { clearTimeout(t); t = setTimeout(() => { jobFilters.q = e.target.value; loadJobs(); }, 250); };
  await loadJobs();
}

async function loadJobs() {
  const p = new URLSearchParams(Object.entries(jobFilters).filter(([, v]) => v));
  const jobs = await api("/jobs?" + p);
  const box = $("#jobs-table");
  if (!jobs.length) {
    box.innerHTML = `<div class="empty"><b>No jobs here yet</b>The first run fills this list. Ask Claude to “run the job copilot”, or wait for the next scheduled run.</div>`;
    return;
  }
  box.innerHTML = `<table><thead><tr><th>Fit</th><th>Role</th><th class="hide-sm">Where</th>
    <th class="hide-sm">Posted</th><th>Status</th><th></th></tr></thead><tbody>
    ${jobs.map((j) => `<tr class="click" data-id="${j.id}">
      <td>${scoreBadge(j.fit_score)}</td>
      <td><div class="t-title">${esc(j.title)}</div><div class="t-co">${esc(j.company)}${j.salary_text ? " · " + esc(j.salary_text) : ""}</div></td>
      <td class="hide-sm">${scopeTag(j.scope)} ${j.work_mode ? `<span class="tag">${esc(j.work_mode)}</span>` : ""}
        <div class="small muted">${esc(j.location)}</div></td>
      <td class="hide-sm small muted">${ago(j.posted_at || j.found_at)}<div class="faint">${esc(sourceNames(j.sources))}</div></td>
      <td>${eligTag(j.eligibility, j.skip_reason)} <span class="tag status">${esc(STATUS_LABEL[j.status])}</span></td>
      <td>${["new", "skipped"].includes(j.status)
        ? `<button class="small" data-queue="${j.id}">Tailor this</button>` : ""}</td>
    </tr>`).join("")}</tbody></table>`;
  $$("tr.click", box).forEach((tr) => tr.onclick = (e) => {
    if (e.target.dataset.queue) return;
    openJob(+tr.dataset.id);
  });
  $$("[data-queue]", box).forEach((b) => b.onclick = async () => {
    await api(`/jobs/${b.dataset.queue}/queue`, { method: "POST" });
    await afterQueue();
    loadJobs(); refreshSide();
  });
}

// ------------------------------------------------------------ job drawer
function closeDrawer() { $$(".drawer, .drawer-bg").forEach((e) => e.remove()); }

async function openJob(id) {
  const j = await api(`/jobs/${id}`);
  closeDrawer();
  const bg = document.createElement("div"); bg.className = "drawer-bg"; bg.onclick = closeDrawer;
  const d = document.createElement("div"); d.className = "drawer";
  const br = j.score_breakdown || {};
  d.innerHTML = `
    <button class="close small" aria-label="Close">Close</button>
    <h1>${esc(j.title)}</h1>
    <p class="sub">${esc(j.company)} · ${esc(j.location)}</p>
    <div class="row" style="margin-bottom:14px">${scoreBadge(j.fit_score)} ${scopeTag(j.scope)} ${eligTag(j.eligibility, j.skip_reason)}
      <span class="tag status">${esc(STATUS_LABEL[j.status])}</span></div>
    ${j.skip_reason ? `<div class="banner warn"><b>Skip reason:</b> ${esc(j.skip_reason)}</div>` : ""}
    ${j.rationale ? `<p>${esc(j.rationale)}</p>` : ""}
    ${Object.keys(br).length ? `<h3>Score</h3><dl class="kv">${Object.entries(br).map(([k, v]) =>
      `<dt>${esc(k.replace(/_/g, " "))}</dt><dd>${esc(v)}</dd>`).join("")}</dl>` : ""}
    <h3>Details</h3>
    <dl class="kv">
      <dt>Work mode</dt><dd>${esc(j.work_mode || "Not stated")}</dd>
      <dt>Salary</dt><dd>${esc(j.salary_text || "Not stated")}</dd>
      <dt>Posted</dt><dd>${ago(j.posted_at) || "Unknown"} <span class="faint">(found ${ago(j.found_at)})</span></dd>
      <dt>Found on</dt><dd>${esc(sourceNames(j.sources))}</dd>
      <dt>CV to use</dt><dd>${esc(masterLabel(j.master_id) || "Chosen when scored")}</dd>
      <dt>Apply</dt><dd>${j.apply_url ? `<a href="${esc(j.apply_url)}" target="_blank" rel="noopener">Open application page ↗</a>` : "No link"}</dd>
    </dl>
    <div class="row" style="margin:16px 0">
      ${["new", "skipped"].includes(j.status) ? `<button class="primary" data-act="queue">Tailor this</button>` : ""}
      ${["tailored", "ready"].includes(j.status) ? `<a class="btn primary" href="#review/${j.id}">Open in Review</a>` : ""}
      ${j.status !== "skipped" ? `<button data-act="skip">Not interested</button>` : ""}
      <select data-act="status">${Object.entries(STATUS_LABEL).map(([k, v]) =>
        `<option value="${k}" ${k === j.status ? "selected" : ""}>${v}</option>`).join("")}</select>
    </div>
    <h3>Notes to Claude for tailoring</h3>
    <textarea rows="3" data-act="tnotes" placeholder="e.g. Emphasise the PCI DSS work; address the Azure gap">${esc(j.tailor_notes)}</textarea>
    <div class="row" style="margin-top:6px"><button class="small" data-act="retailor">${j.cv_file ? "Re-tailor with these notes" : "Tailor with these notes"}</button>
      <span class="small faint">Earlier versions are kept.</span></div>
    <h3>Your notes</h3>
    <textarea rows="3" data-act="notes" placeholder="Your own notes on this job">${esc(j.notes)}</textarea>
    <h3>Posting</h3>
    <div class="desc">${esc(j.description || "No description captured.")}</div>
    <h3>History</h3>
    <div class="small muted">${(j.events || []).map((e) => `${fmtDate(e.at)} · ${esc(e.event)} ${esc(e.detail)}`).join("<br>")}</div>`;
  document.body.append(bg, d);
  $(".close", d).onclick = closeDrawer;
  const after = () => { refreshSide(); if (location.hash.startsWith("#jobs") || !location.hash) loadJobs(); if (location.hash.startsWith("#tracker")) viewTracker(); };
  const q = $("[data-act=queue]", d);
  if (q) q.onclick = async () => { await api(`/jobs/${id}/queue`, { method: "POST" }); await afterQueue(); openJob(id); after(); };
  const sk = $("[data-act=skip]", d);
  if (sk) sk.onclick = async () => { await api(`/jobs/${id}`, { method: "PATCH", body: { status: "skipped" } }); toast("Skipped"); closeDrawer(); after(); };
  $("[data-act=status]", d).onchange = async (e) => { await api(`/jobs/${id}`, { method: "PATCH", body: { status: e.target.value } }); if (e.target.value === "queued") await afterQueue(); else toast("Status updated"); after(); };
  $("[data-act=notes]", d).onchange = async (e) => { await api(`/jobs/${id}`, { method: "PATCH", body: { notes: e.target.value } }); toast("Notes saved"); };
  $("[data-act=tnotes]", d).onchange = async (e) => { await api(`/jobs/${id}`, { method: "PATCH", body: { tailor_notes: e.target.value } }); toast("Saved"); };
  $("[data-act=retailor]", d).onclick = async () => {
    await api(`/jobs/${id}/retailor`, { method: "POST", body: { tailor_notes: $("[data-act=tnotes]", d).value } });
    await afterQueue(); openJob(id); after();
  };
}

// ------------------------------------------------------------ review
async function viewReview(arg) {
  const jobs = await api("/jobs?status=tailored,ready&sort=score");
  if (!jobs.length) {
    main().innerHTML = `<h1>Review</h1><div class="card empty"><b>Nothing to review</b>
      Tailored CVs, cover letters and application forms appear here after a run.</div>`;
    return;
  }
  const current = +arg || jobs[0].id;
  const approved = jobs.filter((j) => j.status === "ready" && j.submittable && !["submitting", "queued", "submitted"].includes(j.submit_status));
  main().innerHTML = `<div class="row" style="justify-content:space-between"><h1>Review</h1>
      <button class="primary" id="submit-all" ${approved.length ? "" : "disabled"}>Submit all approved (${approved.length})</button></div>
    <p class="sub">Check each application as the employer will see it, correct anything, then approve. Approved applications are submitted only when you press submit.</p>
    <div class="split">
      <div class="card list">${jobs.map((j) => `
        <div class="item ${j.id === current ? "on" : ""}" data-id="${j.id}">
          <div class="row">${scoreBadge(j.fit_score)} ${reviewTag(j)}</div>
          <div class="t-title">${esc(j.title)}</div><div class="t-co">${esc(j.company)} · ${esc(SCOPE_LABEL[j.scope] || j.scope)}</div>
        </div>`).join("")}</div>
      <div id="review-pane"></div>
    </div>`;
  $$(".list .item").forEach((it) => it.onclick = () => { location.hash = `#review/${it.dataset.id}`; });
  $("#submit-all").onclick = () => submitJobs(approved.map((j) => j.id));
  await renderReview(current);
}

function reviewTag(j) {
  const st = { needs_you: ["skip", "Needs you"], submitting: ["unclear", "Submitting…"], queued: ["unclear", "Waiting to submit"],
               failed: ["skip", "Submit failed"], submitted: ["apply", "Submitted"],
               unconfirmed: ["skip", "Check your email"] }[j.submit_status];
  if (st) return `<span class="tag ${st[0]}">${st[1]}</span>`;
  return `<span class="tag ${j.status === "ready" ? "apply" : "status"}">${j.status === "ready" ? "Approved" : "To review"}</span>`;
}

async function submitJobs(ids) {
  if (!ids.length) return;
  if (!confirm(ids.length === 1 ? "Submit this application now?" : `Submit ${ids.length} approved applications now?`)) return;
  let r;
  try { r = await api("/submit", { method: "POST", body: { ids } }); } catch { return; }
  if (r.refused.length) toast(r.refused.map((x) => `Not submitted: ${x.reason}`).join(" · "));
  if (r.queued.length) {
    try {
      const h = await helper("/submit", { ids: r.queued });
      if (h.error) throw new Error(h.error);
      toast(r.queued.length === 1 ? "Submitting in the background" : `Submitting ${r.queued.length} in the background`);
    } catch (e) {
      await api("/submit/cancel", { method: "POST", body: { ids: r.queued } });
      toast(e.message && e.message !== "Failed to fetch" ? e.message : "The helper isn't running: start Job Copilot with Start Job Copilot, then try again.");
    }
  }
  viewReview(location.hash.split("/")[1]);
  pollSubmits();
}

let submitTimer = null;
async function pollSubmits() {
  clearTimeout(submitTimer);
  const s = await api("/submit/status").catch(() => null);
  if (!s) return;
  if (s.busy) submitTimer = setTimeout(pollSubmits, 4000);
  else if (location.hash.startsWith("#review")) viewReview(location.hash.split("/")[1]);
}

const SOURCE_LABEL = (src) => !src ? "" : src.startsWith("bank:") ? "from your answer bank" :
  { you: "your answer", profile: "from your CV", cv: "from your CV", file: "", demographic: "default", drafted: "drafted by Claude", bank: "from your answer bank" }[src] || "";

function formField(f, j) {
  const id = `f-${btoa(unescape(encodeURIComponent(f.key))).replace(/[^a-z0-9]/gi, "")}`;
  const req = f.required ? ` <span style="color:var(--bad)">*</span>` : "";
  const check = f.check && f.answer !== "" ? ` <span class="tag unclear">check this</span>` : "";
  const src = SOURCE_LABEL(f.source);
  const label = `<label for="${id}" class="q">${esc(f.label)}${req}${check}</label>${src ? `<span class="small faint"> · ${esc(src)}</span>` : ""}`;
  const k = `data-key="${esc(f.key)}"`;
  let input;
  if (f.type === "file") {
    const name = f.answer === "cv" ? (j.cv_file || "Tailored CV") : f.answer === "cover_letter" ? (j.cover_file || "Cover letter") : "";
    input = name ? `<div class="small">📎 ${esc(name)}</div>` : `<div class="small faint">No file attached</div>`;
  } else if (f.type === "textarea") {
    input = `<textarea id="${id}" ${k} rows="4">${esc(f.answer)}</textarea>`;
  } else if (f.type === "select" || f.type === "yesno") {
    const opts = f.type === "yesno" ? ["Yes", "No"] : f.options;
    input = `<select id="${id}" ${k}><option value="">Choose…</option>${opts.map((o) =>
      `<option ${o === f.answer ? "selected" : ""}>${esc(o)}</option>`).join("")}</select>`;
  } else if (f.type === "multiselect") {
    const picked = Array.isArray(f.answer) ? f.answer : [];
    input = `<div class="row" ${k} data-multi>${f.options.map((o) =>
      `<label class="toggle"><input type="checkbox" value="${esc(o)}" ${picked.includes(o) ? "checked" : ""}> ${esc(o)}</label>`).join("")}</div>`;
  } else if (f.type === "checkbox") {
    input = `<label class="toggle"><input id="${id}" type="checkbox" ${k} data-check ${f.answer === "Yes" ? "checked" : ""}> Yes</label>`;
  } else {
    input = `<input id="${id}" type="${f.type === "date" ? "date" : f.type === "number" ? "number" : "text"}" ${k} value="${esc(f.answer)}" style="width:100%">`;
  }
  return `<div class="qa">${label}<div style="margin-top:4px">${input}</div></div>`;
}

async function renderReview(id) {
  const j = await api(`/jobs/${id}`);
  const pane = $("#review-pane");
  const form = j.form || null;
  const fields = (form && form.fields) || [];
  const problems = j.form_problems || [];
  const canSubmit = fields.length > 0;
  const blocked = problems.length ? `title="${esc(problems.join("\n"))}" disabled` : "";
  const busy = ["queued", "submitting"].includes(j.submit_status);
  const screening = j.screening || [];
  const scroll = window.scrollY;
  pane.innerHTML = `
    <div class="card pad">
      <div class="row" style="justify-content:space-between">
        <div><h1>${esc(j.title)}</h1><div class="muted">${esc(j.company)} · ${esc(j.location)}</div></div>
        <div class="row">
          ${j.apply_url ? `<a class="btn" href="${esc(j.apply_url)}" target="_blank" rel="noopener">Application page ↗</a>` : ""}
          ${j.status === "tailored" ? `<button data-act="approve" ${blocked}>Approve</button>
            ${canSubmit ? `<button class="primary" data-act="approve-submit" ${blocked}>Approve and submit</button>`
                        : `<button class="primary" data-act="prepare" ${blocked}>Approve and prepare</button>`}` : ""}
          ${j.status === "ready" ? `<button data-act="unapprove" ${busy ? "disabled" : ""}>Back to review</button>
            ${canSubmit ? `<button class="primary" data-act="submit" ${busy ? "disabled" : ""}>Submit</button>`
                        : `<button class="primary" data-act="prepare">Prepare</button>`}
            <button data-act="applied">I submitted it</button>` : ""}
          <button class="danger" data-act="reject">Not applying</button>
        </div>
      </div>
      ${j.submit_status ? `<div class="small" style="margin-top:8px">${reviewTag(j)} ${esc(j.submit_note || "")}</div>` : ""}
      ${problems.length && j.status === "tailored" ? `<div class="small" style="margin-top:8px;color:var(--warn)">Before approving: ${problems.map(esc).join(" · ")}</div>` : ""}
      ${j.rationale ? `<p class="muted" style="margin-bottom:0">${esc(j.rationale)}</p>` : ""}
      <div class="small faint" style="margin-top:6px">CV used: ${esc(masterLabel(j.master_id))}${j.folder ? ` · Folder: applications/${esc(j.folder)}` : ""}</div>
    </div>
    <div class="docs review-cols" style="margin-top:16px">
      <div>
        <h3>Posting</h3>
        <div class="desc posting">${esc(j.description)}</div>
      </div>
      <div>
        <h3>Tailored CV</h3>
        ${j.ats && j.ats.after != null ? `<div class="small" style="margin-bottom:8px">
          Posting keywords in this CV: <b>${esc(j.ats.after)}%</b> <span class="faint">(master: ${esc(j.ats.before)}%)</span>
          ${(j.ats.added || []).length ? `<div style="margin-top:4px"><b>Added on your word, be ready to discuss:</b> ${esc(j.ats.added.join(", "))}</div>` : ""}
          ${(j.ats.missing || []).length ? `<div class="faint" style="margin-top:4px">Not in the CV: ${esc(j.ats.missing.join(", "))}</div>` : ""}</div>` : ""}
        ${j.cv_file ? `<iframe class="pdf" src="/api/jobs/${id}/file/cv"></iframe>
          <div class="row" style="margin-top:6px"><a class="btn small" href="/api/jobs/${id}/file/cv" target="_blank">Open PDF ↗</a></div>`
          : `<div class="card empty">No CV file yet.</div>`}
        <h3>Notes to Claude</h3>
        <textarea rows="3" data-f="tailor_notes" placeholder="What should change? e.g. lead with the SIEM work">${esc(j.tailor_notes)}</textarea>
        <div class="row" style="margin-top:6px"><button class="small" data-act="retailor">Re-tailor with these notes</button></div>
        <h3>Cover letter</h3>
        <textarea rows="12" data-f="cover_letter">${esc(j.cover_letter)}</textarea>
        <div class="row" style="margin-top:6px">
          ${j.cover_file ? `<a class="btn small" href="/api/jobs/${id}/file/cover" target="_blank">Open PDF ↗</a>` : ""}
          <span class="small faint">Edits here update the text Claude uses; ask Claude to re-render the PDF after big changes.</span>
        </div>
        <h3>Application questions</h3>
        ${fields.length ? `<p class="small faint" style="margin-top:0">The employer's own form${form.captcha ? ", which has a CAPTCHA: you'll be asked to finish it" : ""}. Changes save as you go and are remembered for next time (consent ticks aren't).</p>
          <div class="appform">${fields.map((f) => formField(f, j)).join("")}</div>`
          : form && form.needs_browser ? `<p class="muted small">This ${esc(form.system)} form is read when you press Prepare.</p>`
          : screening.length ? `<p class="small faint" style="margin-top:0">Edit any answer for this job; changes save as you go and don't change your answer bank.</p>` + screening.map((s, i) => `
          <div class="qa"><div class="q">${esc(s.question)} ${s.needs_review ? `<span class="tag unclear">check this</span>` : ""}</div>
          <textarea rows="${Math.min(8, Math.max(2, Math.ceil(String(s.answer || "").length / 70)))}" data-screen="${i}" style="width:100%;margin-top:4px">${esc(s.answer)}</textarea>
          <div class="row" style="margin-top:4px"><button class="small" data-copy="${i}">Copy</button></div></div>`).join("")
          : `<p class="muted small">This site's form isn't read by the app. Prepare opens it filled in as far as possible for you to finish.</p>`}
        <h3>Message to the hiring manager</h3>
        <textarea rows="6" data-f="outreach" placeholder="Drafted after you apply">${esc(j.outreach)}</textarea>
      </div>
    </div>`;
  window.scrollTo(0, scroll);
  const set = async (body, msg) => { await api(`/jobs/${id}`, { method: "PATCH", body }); toast(msg); viewReview(id); };
  const on = (a, f) => { const b = $(`[data-act=${a}]`, pane); if (b) b.onclick = f; };
  on("approve", () => set({ status: "ready" }, "Approved"));
  on("approve-submit", async () => {
    try { await api(`/jobs/${id}`, { method: "PATCH", body: { status: "ready" } }); } catch { return; }
    submitJobs([id]);
  });
  on("submit", () => submitJobs([id]));
  const prepare = async () => {
    try {
      if (j.status !== "ready") await api(`/jobs/${id}`, { method: "PATCH", body: { status: "ready" } });
      await api(`/jobs/${id}/prepare`, { method: "POST" });
      const h = await helper("/prepare", { id }).catch(() => ({ error: "The helper isn't running: start Job Copilot with Start Job Copilot." }));
      toast(h.error || "Opening the form in a browser window…");
    } catch {}
    viewReview(id);
  };
  on("prepare", prepare);
  on("unapprove", () => set({ status: "tailored" }, "Moved back to review"));
  on("applied", () => {
    const fu = new Date(Date.now() + 5 * 864e5).toISOString().slice(0, 10);
    set({ status: "applied", follow_up_date: fu }, "Marked applied · follow-up in 5 days");
  });
  on("reject", () => set({ status: "skipped" }, "Removed from the queue"));
  on("retailor", async () => {
    await api(`/jobs/${id}/retailor`, { method: "POST", body: { tailor_notes: $("[data-f=tailor_notes]", pane).value } });
    await afterQueue(); viewReview();
  });
  $$("[data-f]", pane).forEach((t) => t.onchange = async () => {
    await api(`/jobs/${id}`, { method: "PATCH", body: { [t.dataset.f]: t.value } }); toast("Saved");
  });
  const saveAnswer = async (key, answer) => {
    try { await api(`/jobs/${id}/form`, { method: "POST", body: { key, answer } }); toast("Saved"); } catch {}
    const listScroll = $(".list") ? $(".list").scrollTop : 0;
    await viewReview(id);
    if ($(".list")) $(".list").scrollTop = listScroll;
  };
  $$(".appform [data-key]", pane).forEach((el) => {
    if (el.dataset.multi !== undefined) {
      $$("input", el).forEach((cb) => cb.onchange = () => saveAnswer(el.dataset.key, $$("input:checked", el).map((x) => x.value)));
    } else if (el.dataset.check !== undefined) {
      el.onchange = () => saveAnswer(el.dataset.key, el.checked ? "Yes" : "No");
    } else {
      el.onchange = () => saveAnswer(el.dataset.key, el.value);
    }
  });
  $$("[data-screen]", pane).forEach((t) => t.onchange = async () => {
    const i = +t.dataset.screen;
    const next = screening.map((s, k) => k === i ? { ...s, answer: t.value, needs_review: false } : s);
    try { await api(`/jobs/${id}`, { method: "PATCH", body: { screening: next } }); } catch { return; }
    screening[i] = next[i];
    toast("Saved");
  });
  $$("[data-copy]", pane).forEach((b) => b.onclick = () => {
    const box = $(`[data-screen="${b.dataset.copy}"]`, pane);
    navigator.clipboard.writeText(box ? box.value : screening[+b.dataset.copy].answer); toast("Copied");
  });
  if (busy) pollSubmits();
}

// ------------------------------------------------------------ tracker
const COLUMNS = [
  ["Saved", ["new", "queued"]], ["Tailored", ["tailored"]], ["Ready to apply", ["ready"]],
  ["Applied", ["applied"]], ["Contacted", ["contacted"]], ["Interviewing", ["interviewing"]],
  ["Offer", ["offer"]], ["Rejected", ["rejected"]],
];

async function viewTracker() {
  const jobs = await api("/jobs?status=" + COLUMNS.flatMap((c) => c[1]).join(",") + "&sort=score&limit=2000");
  const saved = jobs.filter((j) => ["new", "queued"].includes(j.status));
  const savedShown = saved.filter((j) => j.status === "queued" || (j.eligibility === "apply" && (j.fit_score ?? 0) >= 60)).slice(0, 40);
  const today = new Date().toISOString().slice(0, 10);
  main().innerHTML = `<h1>Tracker</h1>
    <p class="sub">Drag a card to move it. Follow-up dates turn the card amber when due.
      ${saved.length > savedShown.length ? `Saved shows your ${savedShown.length} strongest of ${saved.length}; the rest are on the Jobs screen.` : ""}</p>
    <div class="board">${COLUMNS.map(([name, sts]) => {
      const items = sts.includes("new") ? savedShown : jobs.filter((j) => sts.includes(j.status));
      return `<div class="col"><div class="col-h">${name}<span class="faint">${sts.includes("new") ? saved.length : items.length}</span></div>
        <div class="col-b" data-status="${sts[0]}">${items.map((j) => `
          <div class="kcard ${j.follow_up_date && j.follow_up_date <= today && ["applied", "contacted", "interviewing"].includes(j.status) ? "due" : ""}"
               draggable="true" data-id="${j.id}">
            <div class="row" style="justify-content:space-between"><span class="t-title">${esc(j.title)}</span>${scoreBadge(j.fit_score)}</div>
            <div class="t-co">${esc(j.company)}</div>
            <div class="small faint">${esc(SCOPE_LABEL[j.scope] || j.scope)}${j.status === "queued" ? " · queued" : ""}${j.follow_up_date ? ` · follow up ${esc(j.follow_up_date)}` : ""}</div>
          </div>`).join("")}</div></div>`;
    }).join("")}</div>`;
  $$(".kcard").forEach((c) => {
    c.ondragstart = (e) => e.dataTransfer.setData("text/plain", c.dataset.id);
    c.onclick = () => openJob(+c.dataset.id);
  });
  $$(".col-b").forEach((col) => {
    col.ondragover = (e) => { e.preventDefault(); col.classList.add("drop"); };
    col.ondragleave = () => col.classList.remove("drop");
    col.ondrop = async (e) => {
      e.preventDefault(); col.classList.remove("drop");
      const id = e.dataTransfer.getData("text/plain");
      const body = { status: col.dataset.status };
      if (["applied", "contacted"].includes(body.status))
        body.follow_up_date = new Date(Date.now() + 5 * 864e5).toISOString().slice(0, 10);
      await api(`/jobs/${id}`, { method: "PATCH", body });
      toast(`Moved to ${STATUS_LABEL[body.status]}`);
      viewTracker(); refreshSide();
    };
  });
}

// ------------------------------------------------------------ answers
const ansFilter = { status: "", q: "" };

async function viewAnswers() {
  main().innerHTML = `<h1>Answer bank</h1>
    <p class="sub">What Claude uses to fill application forms. Nothing marked “needs your answer” is ever submitted as-is.</p>
    <div class="bar">
      <input type="search" id="a-q" placeholder="Search questions and answers" value="${esc(ansFilter.q)}">
      <select id="a-status"><option value="">All answers</option><option value="needs_review">Needs your answer or check</option><option value="approved">Approved</option></select>
      <span class="grow"></span><button id="a-new">Add an answer</button>
    </div>
    <div id="a-list"></div>`;
  $("#a-status").value = ansFilter.status;
  $("#a-status").onchange = (e) => { ansFilter.status = e.target.value; loadAnswers(); };
  let t; $("#a-q").oninput = (e) => { clearTimeout(t); t = setTimeout(() => { ansFilter.q = e.target.value; loadAnswers(); }, 250); };
  $("#a-new").onclick = async () => {
    const q = prompt("Question as forms ask it:");
    if (!q) return;
    await api("/answers", { method: "POST", body: { question: q, category: "Other", status: "needs_review" } });
    loadAnswers();
  };
  await loadAnswers();
}

async function loadAnswers() {
  const p = new URLSearchParams(Object.entries(ansFilter).filter(([, v]) => v));
  const list = await api("/answers?" + p);
  const groups = {};
  list.forEach((a) => (groups[a.category] ||= []).push(a));
  $("#a-list").innerHTML = Object.keys(groups).length ? Object.entries(groups).map(([cat, items]) => `
    <h2>${esc(cat)}</h2>
    <div class="card">${items.map((a) => `
      <div class="pad" style="border-bottom:1px solid var(--line)" data-id="${a.id}">
        <div class="row" style="justify-content:space-between">
          <b>${esc(a.question)}</b>
          <span>${a.status === "approved" ? `<span class="tag apply">Approved</span>` : `<span class="tag unclear">${a.answer ? "Check this" : "Needs your answer"}</span>`}
            <span class="tag">${esc({ cv: "From CV", jobcopilot: "From JobCopilot", questionnaire: "Questionnaire", drafted: "Drafted by Claude", you: "Yours" }[a.source] || a.source)}</span></span>
        </div>
        ${a.notes ? `<div class="small muted" style="margin:4px 0">${esc(a.notes)}</div>` : ""}
        <textarea rows="2" style="margin-top:6px">${esc(a.answer)}</textarea>
        <div class="row" style="margin-top:6px">
          <button class="small primary" data-act="approve">${a.status === "approved" ? "Save" : "Save and approve"}</button>
          ${a.status === "approved" ? `<button class="small" data-act="unapprove">Mark for review</button>` : ""}
          <button class="small danger" data-act="delete">Delete</button>
        </div>
      </div>`).join("")}</div>`).join("")
    : `<div class="card empty"><b>No answers match</b></div>`;
  $$("#a-list [data-id]").forEach((box) => {
    const id = box.dataset.id;
    $("[data-act=approve]", box).onclick = async () => {
      const answer = $("textarea", box).value.trim();
      if (!answer) { toast("Write an answer first"); return; }
      await api(`/answers/${id}`, { method: "PUT", body: { answer, status: "approved" } });
      toast("Saved"); loadAnswers(); refreshSide();
    };
    const un = $("[data-act=unapprove]", box);
    if (un) un.onclick = async () => { await api(`/answers/${id}`, { method: "PUT", body: { status: "needs_review" } }); loadAnswers(); refreshSide(); };
    $("[data-act=delete]", box).onclick = async () => {
      if (!confirm("Delete this answer?")) return;
      await api(`/answers/${id}`, { method: "DELETE" }); loadAnswers(); refreshSide();
    };
  });
}

// ------------------------------------------------------------ searches
const SOURCES = {
  linkedin: "LinkedIn", bayt: "Bayt", gulftalent: "GulfTalent", naukrigulf: "NaukriGulf", indeed: "Indeed",
  workable: "Workable", smartrecruiters: "SmartRecruiters", remote_boards: "Remote job boards", watchlist: "Employer watchlist",
};
const MODES = [["onsite", "On-site"], ["hybrid", "Hybrid"], ["remote", "Remote"]];
const COUNTRIES = ["Anywhere", "Qatar", "United Arab Emirates", "Saudi Arabia", "Bahrain", "Kuwait", "Oman", "Egypt", "Jordan",
  "United Kingdom", "Ireland", "Germany", "Netherlands", "France", "Spain", "Portugal", "Poland", "Sweden", "Switzerland",
  "United States", "Canada", "Australia", "New Zealand", "Singapore", "India", "Pakistan", "Nigeria", "Kenya", "South Africa"];
let SETTINGS = {};
let BOARDS = [];      // boards the user added
// A removed board's jobs keep its key, so fall back to a readable form of that.
const sourceNames = (keys) => (keys || []).map((k) =>
  (BOARDS.find((b) => b.key === k) || {}).name || SOURCES[k] || k.replace(/_/g, " ")).join(", ");

async function viewSearches() {
  const [searches, watch, settings, boards] = await Promise.all([api("/searches"), api("/watchlist"), api("/settings"), api("/boards")]);
  SETTINGS = settings; BOARDS = boards;
  main().innerHTML = `<h1>Searches</h1>
    <p class="sub">What each run looks for: job titles, where, and which boards. Changes apply from the next run.</p>
    <datalist id="countries">${COUNTRIES.map((c) => `<option value="${c}">`).join("")}</datalist>
    <div id="s-list">${searches.length ? searches.map(searchCard).join("") : `<div class="card empty"><b>No searches yet</b>Add one with the job titles you want and where you can work.</div>`}</div>
    <button id="s-new" class="primary" style="margin-top:12px">Add a search</button>
    <h2>Job boards</h2>
    <p class="sub">Sites you add are searched on each full run, along with the built-in boards. Claude reads public pages only: boards that need a sign-in are skipped and say so here.</p>
    <div id="boards">${boards.map(boardCard).join("") || `<div class="card empty"><b>No boards added yet</b>Add a site below to include it in your searches.</div>`}</div>
    <form class="card pad" id="b-form" style="margin-top:12px">
      <div class="grid2">
        <div class="field"><label for="bn">Name</label><input id="bn" name="name" type="text" required maxlength="80" placeholder="e.g. Dice"></div>
        <div class="field"><label for="bu">Web address</label><input id="bu" name="url" type="text" required placeholder="e.g. https://www.dice.com/jobs"></div>
      </div>
      <div class="field"><label for="bs">Search link (optional)</label><input id="bs" name="search_url" type="text" style="width:100%" placeholder="e.g. https://www.dice.com/jobs?q={keyword}&amp;location={country}">
        <span class="hint">Search the site once, copy the address, then put {keyword} where the job title is and {country} where the place is.</span></div>
      <div class="field"><label for="bo">Notes for Claude (optional)</label><input id="bo" name="notes" type="text" style="width:100%" placeholder="e.g. Only the cybersecurity category"></div>
      <button class="primary">Add job board</button>
    </form>
    <h2>Employer watchlist</h2>
    <p class="sub">Paste companies from anywhere: a reel, an article, a post. Boards on Ashby, Greenhouse, Lever, Workable and SmartRecruiters are read by the app straight away; Claude reads every other careers page on the next run.</p>
    <form class="card pad" id="w-paste">
      <div class="field"><label for="wp">Add companies</label>
        <textarea id="wp" name="text" rows="4" placeholder="One per line: a name (Supabase) or an address (jobs.ashbyhq.com/supabase, careers.example.com)"></textarea>
        <span class="hint">Up to 200 lines. Companies already on the list are skipped.</span></div>
      <div class="row"><button class="primary">Add companies</button><button type="button" id="w-check">Check boards now</button><span id="w-state" class="small faint"></span></div>
    </form>
    <div id="watch" style="margin-top:12px">${watchTable(watch)}</div>`;
  searches.forEach((s) => bindSearch($(`.search[data-id="${s.id}"]`), s));
  $("#s-new").onclick = async () => {
    await api("/searches", { method: "POST", body: { name: "New search", keywords: [], sources: ["linkedin", "indeed", ...BOARDS.map((b) => b.key)],
      locations: [], enabled: 1 } });
    viewSearches();
  };
  $$(".jobboard").forEach(bindBoard);
  $("#b-form").onsubmit = async (e) => {
    e.preventDefault();
    const f = e.target, btn = $("button", f);
    btn.disabled = true;
    try {
      await api("/boards", { method: "POST", body: Object.fromEntries(new FormData(f)) });
      toast("Board added to every search"); viewSearches();
    } catch { btn.disabled = false; }     // api() has already shown why
  };
  bindWatch();
  $("#w-paste").onsubmit = async (e) => {
    e.preventDefault();
    const text = $("#wp").value.trim(); if (!text) return;
    const btn = $("button", e.target); btn.disabled = true;
    try {
      const r = await api("/watchlist/bulk", { method: "POST", body: { text } });
      $("#wp").value = "";
      toast(`Added ${r.added.length}` + (r.existing.length ? `, ${r.existing.length} already on the list` : ""));
      refreshWatch();
    } catch {} finally { btn.disabled = false; }
  };
  $("#w-check").onclick = async () => {
    try { await api("/watchlist/check", { method: "POST", body: {} }); toast("Checking boards…"); refreshWatch(2); } catch {}
  };
}

const httpUrl = (u) => /^https?:\/\//i.test(u || "") ? u : "";

function watchStatus(w) {
  const err = w.last_error ? `<div class="small" style="color:var(--bad)">${esc(w.last_error)}</div>` : "";
  const when = w.last_checked ? ` · checked ${ago(w.last_checked)}` : "";
  if (w.status === "new") return `<span class="tag unclear">Looking for its board…</span>`;
  if (w.status === "found") {
    const c = w.candidate || {};
    return `<span class="tag unclear">Found, please confirm</span>
      <div class="small">${esc(c.system || "")} board with ${esc(c.jobs ?? "")} jobs${httpUrl(c.url) ? `: <a href="${esc(c.url)}" target="_blank" rel="noopener noreferrer">open ↗</a>` : ""}</div>
      <div class="small faint">${(c.titles || []).map(esc).join(" · ")}</div>
      <div class="row" style="margin-top:6px"><button class="small primary" data-confirm>Confirm</button><button class="small" data-reject>Not this one</button></div>`;
  }
  if (w.status === "confirmed") return `<span class="tag apply">Read by the app</span>
      <div class="small faint">${w.last_checked ? `${w.last_found ?? 0} matching jobs${when}` : "Not checked yet"}</div>${err}`;
  if (w.status === "error") return `<span class="tag skip">Error</span>${err}`;
  return `<span class="tag">Read on the next run</span><div class="small faint">${esc(w.ats || "")}${when}</div>${err}`;
}

function watchTable(watch) {
  if (!watch.length) return `<div class="card empty"><b>No employers yet</b>Paste a list above.</div>`;
  return `<div class="card"><table><thead><tr><th>On</th><th>Employer</th><th>Careers page</th><th>Status</th><th></th></tr></thead>
    <tbody>${watch.map((w) => `<tr data-id="${w.id}">
      <td><input type="checkbox" data-f="enabled" ${w.enabled ? "checked" : ""} aria-label="Enabled"></td>
      <td><input type="text" data-f="company" value="${esc(w.company)}"></td>
      <td><div class="row"><input type="url" data-f="careers_url" value="${esc(w.careers_url)}" placeholder="Found on the next run" style="flex:1;min-width:180px">${httpUrl(w.careers_url) ? `<a class="btn small" href="${esc(w.careers_url)}" target="_blank" rel="noopener noreferrer">↗</a>` : ""}</div></td>
      <td style="min-width:220px">${watchStatus(w)}</td>
      <td><div class="row">${w.status === "confirmed" ? `<button class="small" data-check>Check now</button>` : ""}<button class="small danger" data-del>Remove</button></div></td></tr>`).join("")}</tbody></table></div>`;
}

function bindWatch() {
  $$("#watch tr[data-id]").forEach((tr) => {
    const id = tr.dataset.id;
    $$("[data-f]", tr).forEach((inp) => inp.onchange = async () => {
      const v = inp.type === "checkbox" ? (inp.checked ? 1 : 0) : inp.value.trim();
      await api(`/watchlist/${id}`, { method: "PUT", body: { [inp.dataset.f]: v } }); toast("Saved");
    });
    const on = (sel, fn) => { const b = $(sel, tr); if (b) b.onclick = fn; };
    on("[data-del]", async () => { if (confirm("Remove this employer?")) { await api(`/watchlist/${id}`, { method: "DELETE" }); refreshWatch(); } });
    on("[data-confirm]", async () => { await api(`/watchlist/${id}/confirm`, { method: "POST" }); toast("Confirmed; checking its jobs…"); refreshWatch(2); });
    on("[data-reject]", async () => { await api(`/watchlist/${id}/reject`, { method: "POST" }); refreshWatch(); });
    on("[data-check]", async () => { try { await api("/watchlist/check", { method: "POST", body: { ids: [+id] } }); toast("Checking…"); refreshWatch(2); } catch {} });
  });
}

let watchTimer = null;
async function refreshWatch(more = 0) {
  clearTimeout(watchTimer);
  if (!$("#watch")) return;
  const [watch, state] = await Promise.all([api("/watchlist"), api("/watchlist/state")]);
  if (!$("#watch")) return;
  const el = document.activeElement;
  const editing = el && $("#watch").contains(el) && /^(INPUT|TEXTAREA|SELECT)$/.test(el.tagName);
  if (!editing) { $("#watch").innerHTML = watchTable(watch); bindWatch(); }
  $("#w-state").textContent = state.checking ? "Checking boards…" : "";
  if (state.checking || editing || more > 0 || watch.some((w) => w.status === "new"))
    watchTimer = setTimeout(() => refreshWatch(Math.max(0, more - 1)), 3000);
}

function boardCard(b) {
  return `<div class="card pad jobboard" data-id="${b.id}" style="margin-bottom:12px">
    <div class="row" style="justify-content:space-between">
      <div class="row"><label class="toggle"><input type="checkbox" data-f="enabled" ${b.enabled ? "checked" : ""}> On</label>
        <input type="text" data-f="name" value="${esc(b.name)}" maxlength="80" style="font-weight:600" aria-label="Board name">
        <a class="btn small" href="${esc(b.url)}" target="_blank" rel="noopener noreferrer">Open ↗</a></div>
      <button class="small danger" data-del>Remove</button>
    </div>
    <div class="grid2" style="margin-top:10px">
      <div class="field"><label>Web address</label><input type="text" data-f="url" value="${esc(b.url)}"></div>
      <div class="field"><label>Search link</label><input type="text" data-f="search_url" value="${esc(b.search_url)}" placeholder="Optional: link with {keyword} and {country}"></div>
    </div>
    <div class="field"><label>Notes for Claude</label><input type="text" data-f="notes" value="${esc(b.notes)}" style="width:100%"></div>
    <div class="small faint">${b.last_checked ? `Checked ${ago(b.last_checked)}: ${esc(b.last_result)}` : "Not checked yet: it's searched on the next full run."}</div>
  </div>`;
}

function bindBoard(card) {
  const b = BOARDS.find((x) => x.id === +card.dataset.id);
  $$("[data-f]", card).forEach((inp) => inp.onchange = async () => {
    const v = inp.type === "checkbox" ? inp.checked : inp.value.trim();
    try { await api(`/boards/${b.id}`, { method: "PUT", body: { [inp.dataset.f]: v } }); } catch {
      if (inp.type === "checkbox") inp.checked = !!b.enabled; else inp.value = b[inp.dataset.f];
      return;
    }
    toast("Saved"); viewSearches();
  });
  $("[data-del]", card).onclick = async () => {
    if (!confirm(`Remove ${b.name}? Jobs already found there stay.`)) return;
    await api(`/boards/${b.id}`, { method: "DELETE" }); viewSearches();
  };
}

function locRow(l, i) {
  return `<div class="loc" data-i="${i}">
    <input type="text" list="countries" data-lf="country" value="${esc(l.country)}" placeholder="Country or Anywhere" aria-label="Country">
    <div class="row">${MODES.map(([k, v]) => `<label class="toggle small"><input type="checkbox" data-mode="${k}" ${(l.modes || []).includes(k) ? "checked" : ""}> ${v}</label>`).join("")}</div>
    <label class="small muted">Priority <select data-lf="priority">${[1, 2, 3, 4, 5].map((p) => `<option ${+l.priority === p ? "selected" : ""}>${p}</option>`).join("")}</select></label>
    <span></span>
    <button class="small" data-rmloc aria-label="Remove location">Remove</button>
  </div>`;
}

function searchCard(s) {
  const presets = Object.keys(SETTINGS.location_presets || {});
  return `<div class="card pad search" data-id="${s.id}" style="margin-bottom:12px">
    <div class="row" style="justify-content:space-between">
      <div class="row"><label class="toggle"><input type="checkbox" data-f="enabled" ${s.enabled ? "checked" : ""}> On</label>
        <input type="text" data-f="name" value="${esc(s.name)}" style="font-weight:600;min-width:260px" aria-label="Search name"></div>
      <div class="row"><button class="small danger" data-del>Delete</button></div>
    </div>
    ${s.notes ? `<div class="small muted" style="margin:6px 0">${esc(s.notes)}</div>` : ""}
    <div class="field" style="margin-top:12px"><label>${s.title_group === "sweep" ? "Search terms" : "Job titles"}</label>
      <div class="chips">${(s.keywords || []).map((k, i) => `<span class="chip">${esc(k)}<button data-rm="${i}" aria-label="Remove ${esc(k)}">×</button></span>`).join("")}
        <input type="text" data-add placeholder="Type a title and press Enter" style="min-width:220px"></div></div>
    <div class="field"><label>Where, and how you'll work there</label>
      <div class="card" style="padding:4px 12px">${(s.locations || []).map(locRow).join("") || `<div class="muted small" style="padding:8px 0">No locations yet: add one below.</div>`}</div>
      <div class="row" style="margin-top:6px"><button class="small" data-addloc>Add a location</button>
        ${presets.length ? `<select data-preset><option value="">Add a preset…</option>${presets.map((p) => `<option>${esc(p)}</option>`).join("")}</select>` : ""}</div>
      <span class="hint">Priority 1 ranks highest. “Anywhere” means remote roles open worldwide. On-site or hybrid roles in countries where you can't work are marked “eligibility unclear”.</span></div>
    <div class="field"><label>Job boards</label><div class="row">${[...Object.entries(SOURCES), ...BOARDS.map((b) => [b.key, b.name + (b.enabled ? "" : " (off)")])].map(([k, v]) =>
      `<label class="toggle small"><input type="checkbox" data-src="${esc(k)}" ${(s.sources || []).includes(k) ? "checked" : ""}> ${esc(v)}</label>`).join("")}</div></div>
  </div>`;
}

function bindSearch(card, s) {
  const id = s.id;
  const save = async (body, reload) => { await api(`/searches/${id}`, { method: "PUT", body }); toast("Saved"); if (reload) viewSearches(); };
  s.locations = s.locations || [];
  $("[data-f=enabled]", card).onchange = (e) => save({ enabled: e.target.checked ? 1 : 0 });
  $("[data-f=name]", card).onchange = (e) => save({ name: e.target.value });
  $$("[data-src]", card).forEach((c) => c.onchange = () =>
    save({ sources: $$("[data-src]", card).filter((x) => x.checked).map((x) => x.dataset.src) }));
  $$("[data-rm]", card).forEach((b) => b.onclick = () => { s.keywords.splice(+b.dataset.rm, 1); save({ keywords: s.keywords }, true); });
  $("[data-add]", card).onkeydown = (e) => {
    if (e.key !== "Enter" || !e.target.value.trim()) return;
    s.keywords.push(e.target.value.trim()); save({ keywords: s.keywords }, true);
  };
  $$(".loc", card).forEach((row) => {
    const i = +row.dataset.i;
    const sync = () => {
      s.locations[i] = { country: $("[data-lf=country]", row).value.trim(),
        modes: $$("[data-mode]", row).filter((x) => x.checked).map((x) => x.dataset.mode),
        priority: +$("[data-lf=priority]", row).value };
      save({ locations: s.locations });
    };
    $$("input, select", row).forEach((el) => el.onchange = sync);
    $("[data-rmloc]", row).onclick = () => { s.locations.splice(i, 1); save({ locations: s.locations }, true); };
  });
  $("[data-addloc]", card).onclick = () => { s.locations.push({ country: "", modes: ["remote"], priority: 2 }); save({ locations: s.locations }, true); };
  const pre = $("[data-preset]", card);
  if (pre) pre.onchange = () => {
    const add = (SETTINGS.location_presets || {})[pre.value] || [];
    const have = new Set(s.locations.map((l) => l.country.toLowerCase()));
    add.forEach((l) => { if (!have.has(l.country.toLowerCase())) s.locations.push(l); });
    save({ locations: s.locations }, true);
  };
  $("[data-del]", card).onclick = async () => { if (confirm(`Delete “${s.name}”?`)) { await api(`/searches/${id}`, { method: "DELETE" }); viewSearches(); } };
}

// ------------------------------------------------------------ master CVs
async function viewMasters() {
  const [list, searches] = await Promise.all([api("/masters?include_archived=true"), api("/searches")]);
  MASTERS = list.filter((m) => m.status !== "archived");
  const groups = searches.map((s) => s.name);
  const st = { ready: ["apply", "Ready"], waiting_import: ["unclear", "Waiting for import"], archived: ["", "Archived"] };
  main().innerHTML = `<h1>Master CVs</h1>
    <p class="sub">The CVs every application is tailored from. Tailoring only reorders and rephrases what's in them, so keep them complete and true.</p>
    <div class="card pad" style="margin-bottom:16px">
      <div class="row"><b>Add a master CV</b><span class="grow"></span></div>
      <div class="row" style="margin-top:8px"><input type="text" id="m-label" placeholder="Name, e.g. Security Engineering – Gulf" style="min-width:280px">
        <input type="file" id="m-file" accept=".docx,.doc,.pdf,.md,.txt"><button class="primary" id="m-up">Upload</button></div>
      <div class="hint small faint" style="margin-top:6px">Word or PDF. Claude turns it into a structured master on the next run (or when you ask it to), then it shows as Ready.</div>
    </div>
    <datalist id="countries">${COUNTRIES.map((c) => `<option value="${c}">`).join("")}</datalist>
    ${list.map((m) => `<div class="card mcard ${m.status}" data-id="${m.id}">
      <div class="row" style="justify-content:space-between">
        <div class="row"><input type="text" data-f="label" value="${esc(m.label)}" style="font-weight:600;min-width:260px" aria-label="Name" ${m.status === "archived" ? "disabled" : ""}>
          <span class="tag ${st[m.status][0]}">${st[m.status][1]}</span>${m.is_fallback ? `<span class="tag status">Fallback</span>` : ""}</div>
        <div class="row">
          ${m.editor_url ? `<a class="btn small" href="${esc(m.editor_url)}" target="_blank" rel="noopener">Open in editor ↗</a>` : ""}
          ${m.status !== "archived" ? `<label class="btn small">Replace…<input type="file" data-replace hidden accept=".docx,.doc,.pdf,.md,.txt"></label>
            ${m.is_fallback ? "" : `<button class="small" data-fallback>Make fallback</button>`}
            <button class="small danger" data-archive>Archive</button>` : `<button class="small" data-restore>Restore</button>`}
        </div>
      </div>
      <div class="small faint" style="margin:6px 0">${esc(m.file_path)}${m.file_exists ? "" : " · file missing"}${m.replaces_id ? ` · replaces #${m.replaces_id}` : ""}</div>
      ${m.status === "archived" ? "" : `<div class="grid2" style="margin-top:8px">
        <div class="field"><label>Use for these searches</label><div class="row">${groups.map((g) =>
          `<label class="toggle small"><input type="checkbox" data-group="${esc(g)}" ${(m.title_groups || []).includes(g) ? "checked" : ""}> ${esc(g)}</label>`).join("") || `<span class="muted small">Create searches first.</span>`}</div></div>
        <div class="field"><label>…and these locations</label>
          <input type="text" data-f="locs" list="countries" value="${esc((m.locations || []).map((l) => l.country).join(", "))}" placeholder="e.g. Qatar, United Arab Emirates, Anywhere">
          <span class="hint">Comma separated. Leave empty for any location.</span></div>
      </div>`}
    </div>`).join("") || `<div class="card empty"><b>No master CVs yet</b>Upload your CV above to get started.</div>`}`;
  $("#m-up").onclick = async () => {
    const f = $("#m-file").files[0];
    if (!f) { toast("Choose a file first"); return; }
    const fd = new FormData(); fd.append("file", f); fd.append("label", $("#m-label").value);
    const r = await fetch("/api/masters", { method: "POST", body: fd });
    if (!r.ok) { toast((await r.json()).detail || "Upload failed"); return; }
    toast("Uploaded. Claude imports it on the next run"); viewMasters(); refreshSide();
  };
  $$(".mcard").forEach((card) => {
    const id = card.dataset.id;
    const m = list.find((x) => x.id === +id);
    const put = async (body, reload) => { await api(`/masters/${id}`, { method: "PUT", body }); toast("Saved"); if (reload) viewMasters(); };
    const lab = $("[data-f=label]", card); if (lab) lab.onchange = () => put({ label: lab.value });
    $$("[data-group]", card).forEach((c) => c.onchange = () => put({ title_groups: $$("[data-group]", card).filter((x) => x.checked).map((x) => x.dataset.group) }));
    const locs = $("[data-f=locs]", card);
    if (locs) locs.onchange = () => {
      const old = Object.fromEntries((m.locations || []).map((l) => [l.country.toLowerCase(), l]));
      put({ locations: locs.value.split(",").map((x) => x.trim()).filter(Boolean).map((c) =>
        old[c.toLowerCase()] || { country: c, modes: c === "Anywhere" ? ["remote"] : ["onsite", "hybrid", "remote"], priority: 2 }) });
    };
    const fb = $("[data-fallback]", card); if (fb) fb.onclick = () => put({ is_fallback: 1 }, true);
    const ar = $("[data-archive]", card); if (ar) ar.onclick = () => { if (confirm("Archive this master? It stays in backups and can be restored.")) put({ status: "archived", is_fallback: 0 }, true); };
    const re = $("[data-restore]", card); if (re) re.onclick = () => put({ status: m.rm_resume_id ? "ready" : "waiting_import" }, true);
    const rp = $("[data-replace]", card);
    if (rp) rp.onchange = async () => {
      const fd = new FormData(); fd.append("file", rp.files[0]);
      const r = await fetch(`/api/masters/${id}/replace`, { method: "POST", body: fd });
      if (!r.ok) { toast((await r.json()).detail || "Upload failed"); return; }
      toast("New version uploaded. The old one is archived once Claude imports this"); viewMasters();
    };
  });
}

// ------------------------------------------------------------ get started
async function viewStart() {
  const s = await api("/setup");
  const left = s.steps.filter((x) => !x.done).length;
  main().innerHTML = `<h1>Get started</h1>
    <p class="sub">${left ? `${left} step${left > 1 ? "s" : ""} left before your first run.` : "All set. Use Run now in the bar above whenever you want new jobs."}</p>
    <div class="steps">${s.steps.map((x, i) => `<a class="card step ${x.done ? "done" : ""}" href="${x.href}" style="text-decoration:none;color:inherit">
      <span class="tick">${x.done ? "✓" : i + 1}</span><span class="label">${esc(x.label)}</span></a>`).join("")}</div>
    <h2>Where your data lives</h2>
    <p class="muted">${esc(s.data_folder)}<br><span class="small">Master CVs, applications, the database and backups. Change it in the <code>.env</code> file next to the <code>jc</code> script.</span></p>`;
}

// ------------------------------------------------------------ settings
async function viewSettings() {
  const [s, runs, backups] = await Promise.all([api("/settings"), api("/runs"), api("/backups")]);
  SETTINGS = s;
  const num = (k, attrs = "") => `<input type="number" data-s="${k}" value="${s[k] ?? ""}" ${attrs}>`;
  const list = (k) => `<input type="text" data-s="${k}" data-list value="${esc((s[k] || []).join(", "))}">`;
  const chk = (k, label) => `<label class="toggle"><input type="checkbox" data-s="${k}" data-bool ${s[k] ? "checked" : ""}> ${label}</label>`;
  const templates = ["swiss-single", "clean", "latex", "modern", "vivid-single", "swiss-two-column", "modern-two-column", "vivid", "modern-deedy", "deedy"];
  main().innerHTML = `<h1>Settings and runs</h1>
    <p class="sub">Claude reads these at the start of every run.</p>
    <div class="grid2">
      <div class="card pad">
        <h2 style="margin-top:0">You</h2>
        <div class="field"><label>Your name, as used in file names</label><input type="text" data-s="profile_name" value="${esc(s.profile_name)}" placeholder="e.g. Alex Morgan"></div>
        <div class="field"><label>Countries where you can legally work</label>${list("work_authorization")}
          <span class="hint">Comma separated. On-site and hybrid roles elsewhere are marked “eligibility unclear”.</span></div>
        <div class="field"><label>Languages you can work in</label>${list("languages")}</div>
      </div>
      <div class="card pad">
        <h2 style="margin-top:0">Pace and filters</h2>
        <div class="field"><label>Tailored applications per day</label>${num("daily_cap", 'min="1" max="60"')}
          <span class="hint">Jobs you queue by hand don't count toward this.</span></div>
        <div class="field"><label>Minimum fit score to tailor automatically</label>${num("fit_threshold", 'min="0" max="100"')}</div>
        <div class="field"><label>Only find jobs posted in the last (days)</label>${num("max_posting_age_days", 'min="1" max="30"')}</div>
        <div class="field">${chk("remote_only", "Only remote jobs I can do from where I live")}
          <span class="hint">Leaves out on-site and hybrid jobs, and remote jobs limited to another country.</span></div>
        <div class="field"><label>Minimum Gulf salary when stated (QAR per month)</label>${num("gulf_min_salary_qar_month", 'step="500" placeholder="No floor"')}</div>
        <div class="field"><label>Minimum remote salary when stated (USD per year)</label>${num("remote_min_salary_usd_year", 'step="1000" placeholder="No floor"')}</div>
      </div>
    </div>
    <h2>Tailoring</h2>
    <div class="grid2">
      <div class="card pad">
        <div class="field"><label>CV layout</label><select data-s="cv_template">${templates.map((t) => `<option ${t === s.cv_template ? "selected" : ""}>${t}</option>`).join("")}</select>
          <span class="hint">Only for masters that aren't Word files. Word masters keep their own layout.</span></div>
        <div class="field"><label>Font size (1 small to 5 large)</label>${num("cv_font_size", 'min="1" max="5"')}</div>
        <div class="field"><label>Paper</label><select data-s="page_size">${["A4", "LETTER"].map((p) => `<option ${p === s.page_size ? "selected" : ""}>${p}</option>`).join("")}</select></div>
        <div class="field"><label>Page target</label>${num("page_target", 'min="1" max="4"')}
          <span class="hint">Tailoring keeps every bullet in your master, so a long master stays long. Shorten the master to hit this.</span></div>
        <div class="field">${chk("claim_jd_skills", "Add cybersecurity skills a posting asks for, on my word")}
          <span class="hint">Added to the headline, profile, competencies and a skills line, never to a job's history. Review lists them for each CV.</span></div>
        <div class="field">${chk("hide_volume_counts", "Leave out counts of alerts, findings, rules and the like")}
          <span class="hint">Percentages and time improvements stay.</span></div>
        <div class="field"><label>Never mention</label>${list("never_mention")}<span class="hint">Words or facts a CV, letter or message must leave out. Comma separated.</span></div>
      </div>
      <div class="card pad">
        <div class="field">${chk("cover_letter_enabled", "Write a cover letter for each job")}</div>
        <div class="field"><label>Cover letter length (words)</label>${num("cover_letter_words", 'min="80" max="500" step="10"')}</div>
        <div class="field"><label>Tone</label><select data-s="cover_letter_tone">${["direct", "warm", "formal"].map((t) => `<option ${t === s.cover_letter_tone ? "selected" : ""}>${t}</option>`).join("")}</select></div>
        <div class="field"><label>Sentence for jobs where you can work locally</label>
          <textarea rows="2" data-sent="local_roles" placeholder="e.g. I live in Dubai and hold a valid UAE residence visa.">${esc(s.standard_sentences.local_roles)}</textarea></div>
        <div class="field"><label>Sentence for remote jobs elsewhere</label>
          <textarea rows="2" data-sent="remote_roles" placeholder="e.g. I am based in Dubai (GMT+4) and work remotely as a contractor.">${esc(s.standard_sentences.remote_roles)}</textarea></div>
        <div class="field">${chk("outreach_enabled", "Draft a message to the hiring manager")}</div>
        <div class="field"><label>Message length (words)</label>${num("outreach_words", 'min="30" max="200" step="10"')}</div>
      </div>
    </div>
    <h2>Runs</h2>
    <div class="card pad">
      <div class="field">${chk("auto_tailor", "Tailor as soon as I queue a job")}
        <span class="hint">When off, queued jobs wait until you press Tailor queue in the bar above.</span></div>
      <div class="field">${chk("schedule_enabled", "Also run automatically at these times (while this computer is on)")}</div>
      <div class="field"><label>Run times</label><input type="text" data-s="run_times" data-list value="${esc((s.run_times || []).join(", "))}"><span class="hint">24-hour, comma separated, your computer's time.</span></div>
    </div>
    <div class="card" style="margin-top:12px">${runs.length ? `<table><thead><tr><th>Started</th><th>Kind</th><th>Status</th><th>Found</th><th>New</th><th>Skipped</th><th>Tailored</th></tr></thead><tbody>
      ${runs.map((r) => `<tr class="click" data-run="${r.id}"><td>${fmtDate(r.started_at)}</td><td>${esc(r.kind)}</td><td>${esc(r.status)}</td>
        ${["found", "new", "skipped", "tailored"].map((k) => `<td class="num">${(r.stats || {})[k] ?? ""}</td>`).join("")}</tr>
        <tr hidden data-log="${r.id}"><td colspan="7"><pre class="log">${esc(r.log || "No log")}</pre></td></tr>`).join("")}
    </tbody></table>` : `<div class="empty"><b>No runs yet</b>Press Run now in the bar above.</div>`}</div>
    <h2>Backup and restore</h2>
    <div class="card pad">
      <p style="margin-top:0">One file with everything: jobs, answers, settings, master CVs, applications and Resume Matcher's data. Use it to move to another computer.</p>
      <div class="row"><button class="primary" id="b-make">Back up now</button><span class="small faint">Saved in ${esc(backups.folder)}</span></div>
      ${backups.backups.length ? `<table style="margin-top:12px"><thead><tr><th>Backup</th><th class="hide-sm">Contents</th><th>Size</th><th></th></tr></thead><tbody>
        ${backups.backups.map((b) => `<tr><td>${esc(b.name)}</td><td class="hide-sm small muted">${b.manifest.counts ? `${b.manifest.counts.jobs} jobs, ${b.manifest.counts.masters} masters, ${b.manifest.files} files` : ""}</td>
          <td class="num small">${(b.bytes / 1048576).toFixed(1)} MB</td>
          <td><a class="btn small" href="/api/backups/${encodeURIComponent(b.name)}">Download</a> <button class="small danger" data-restore="${esc(b.name)}">Restore</button></td></tr>`).join("")}
      </tbody></table>` : ""}
      <div class="row" style="margin-top:12px"><label class="btn">Restore from a file…<input type="file" id="b-file" accept=".zip" hidden></label>
        <span class="small faint">Replaces what's here now. Your current database is kept as a copy first.</span></div>
      <div id="b-msg" class="small" style="margin-top:8px"></div>
    </div>`;
  $$("[data-s]").forEach((inp) => inp.onchange = async () => {
    let v = inp.value.trim();
    if (inp.dataset.bool !== undefined) v = inp.checked;
    else if (inp.dataset.list !== undefined) v = v.split(",").map((x) => x.trim()).filter(Boolean);
    else if (inp.type === "number") v = v === "" ? null : Number(v);
    await api("/settings", { method: "PUT", body: { [inp.dataset.s]: v } }); toast("Saved"); refreshSide(); pollRun();
  });
  $$("[data-sent]").forEach((t) => t.onchange = async () => {
    const sent = { ...s.standard_sentences, [t.dataset.sent]: t.value.trim() };
    s.standard_sentences = sent;
    await api("/settings", { method: "PUT", body: { standard_sentences: sent } }); toast("Saved");
  });
  $$("[data-run]").forEach((tr) => tr.onclick = () => { const l = $(`[data-log="${tr.dataset.run}"]`); l.hidden = !l.hidden; });
  $("#b-make").onclick = async (e) => {
    e.target.disabled = true; e.target.textContent = "Backing up…";
    try { const b = await api("/backups", { method: "POST" }); toast(`Saved ${b.name}`); } finally { viewSettings(); }
  };
  $$("[data-restore]").forEach((b) => b.onclick = () => restoreBackup(b.dataset.restore));
  $("#b-file").onchange = async (e) => {
    const fd = new FormData(); fd.append("file", e.target.files[0]);
    const r = await fetch("/api/backups/upload", { method: "POST", body: fd });
    const j = await r.json();
    if (!r.ok) { toast(j.detail || "Upload failed"); return; }
    restoreBackup(j.name);
  };
}

async function restoreBackup(name) {
  if (!confirm(`Restore ${name}? This replaces the jobs, answers, settings and CVs here now. A copy of the current database is kept first.`)) return;
  const msg = $("#b-msg");
  try {
    const r = await helper("/restore", { name });
    if (!r.ok) throw new Error(r.error);
    msg.textContent = "Restoring… the dashboard restarts in about a minute.";
  } catch (e) {
    msg.innerHTML = `The helper isn't running, so restore from Terminal instead, in the job-copilot folder:<br><code>./jc restore "${esc(name)}"</code> (the file is in your backups folder).`;
  }
}

// ------------------------------------------------------------ run bar
let HELPER_URL = "http://127.0.0.1:3299";
let runTimer;
async function helper(path, body) {
  const r = await fetch(HELPER_URL + path, body === undefined ? {} :
    { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
  return r.json();
}

// Called after a job joins the tailoring queue: start now, or leave it for the Tailor queue button.
async function afterQueue() {
  const s = await api("/settings");
  if (s.auto_tailor) return tailorNow();
  toast("Queued. Press Tailor queue when you're ready"); pollRun();
}

async function tailorNow() {
  try {
    const r = await helper("/run", { kind: "tailor" });
    toast(!r.ok ? r.error : r.waiting ? "Queued: tailored as soon as the current run ends" : "Tailoring started");
  } catch { toast("Queued. Start Job Copilot's helper to tailor it (see the bar above)"); }
  pollRun();
}

let wasRunning = false;
async function pollRun() {
  clearTimeout(runTimer);
  const bar = $("#runbar");
  const sum = await api("/summary").catch(() => ({}));
  if (sum.helper_url) HELPER_URL = sum.helper_url;
  let h = null;
  try { h = await helper("/status"); } catch {}
  const last = sum.last_run;
  const hours = last ? (Date.now() - new Date(last.started_at).getTime()) / 36e5 : Infinity;
  bar.className = "runbar";
  if (h && h.restore && !h.restore.done && !h.restore.error) {
    bar.classList.add("live");
    bar.innerHTML = `<span class="dot"></span><b>Restoring a backup</b><span>${esc(h.restore.messages.slice(-1)[0] || "")}</span>`;
    runTimer = setTimeout(pollRun, 3000); return;
  }
  if (h && h.running) {
    bar.classList.add("live");
    const step = sum.current_run && sum.current_run.step;
    bar.innerHTML = `<span class="dot"></span><b>${h.kind === "tailor" ? "Tailoring" : "Run in progress"}</b><span>${esc(step || "Starting Claude…")}</span>
      <span class="faint">started ${ago(h.started)}</span><span class="grow"></span><button class="small" id="run-stop">Stop</button>`;
    $("#run-stop").onclick = async () => { if (confirm("Stop this run? Anything already saved stays.")) { await helper("/stop", {}); pollRun(); } };
    wasRunning = true;
    runTimer = setTimeout(pollRun, 5000);
    return;
  }
  if (wasRunning) { wasRunning = false; refreshSide(); if ((location.hash || "#jobs").startsWith("#jobs") && !$(".drawer")) loadJobs(); }
  const sched = h && h.schedule && h.schedule.enabled ? ` · scheduled ${h.schedule.times.join(" and ")}` : "";
  const failed = h && h.error ? ` · <b>${esc(h.error)}</b>` : h && h.last_exit && h.last_exit !== 0 ? ` · last run stopped early (see Settings → Runs)` : "";
  if (!h) {
    bar.innerHTML = `<span class="dot"></span><span>${last ? `Last run ${ago(last.started_at)}` : "No runs yet"}.</span>
      <span class="grow"></span><span class="small">Run now needs the helper: start Job Copilot with <b>Start Job Copilot</b> or <code>./jc start</code>, or ask Claude “run the job copilot”.</span>`;
  } else if (!h.claude_installed) {
    bar.innerHTML = `<span class="dot"></span><span>Run now needs Claude Code on this computer (README, step 4).</span>`;
  } else {
    if (hours > 12) bar.classList.add("nudge");
    bar.innerHTML = `<span class="dot"></span><span>${last ? `Last run ${ago(last.started_at)}` : "No runs yet"}${sched}${failed}</span>
      ${hours > 12 ? `<b>${last ? "It's been a while: run now?" : "Ready for your first run?"}</b>` : ""}
      <span class="grow"></span>${sum.queued ? `<button class="small" id="run-tailor">Tailor queue (${sum.queued})</button>` : ""}
      <button class="primary small" id="run-now">Run now</button>`;
    const tq = $("#run-tailor");
    if (tq) tq.onclick = tailorNow;
    $("#run-now").onclick = async () => {
      const r = await helper("/run", { kind: "manual" });
      if (!r.ok) { toast(r.error); return; }
      toast("Run started"); pollRun();
    };
  }
  runTimer = setTimeout(pollRun, 30000);
}

// ------------------------------------------------------------ boot
(async () => {
  MASTERS = await api("/masters").catch(() => []);
  BOARDS = await api("/boards").catch(() => []);
  route();
  pollRun();
})();
