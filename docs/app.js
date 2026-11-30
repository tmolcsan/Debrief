/* Debrief - client app. Plain JavaScript, no build step. */
(() => {
  "use strict";

  const STORE_KEY = "debrief.v1";
  const PERIODS = [
    { id: "1d", label: "Past day", short: "1 day", hours: 24 },
    { id: "2d", label: "Past 2 days", short: "2 days", hours: 48 },
    { id: "7d", label: "Past week", short: "Week", hours: 168 },
  ];
  const STOP = new Set(("a an and are as at be but by for from has have in into is it its of on or that the their this " +
    "to was were will with after over new says said than up out more who what how why when about amid not").split(" "));

  const $app = document.getElementById("app");
  const $toast = document.getElementById("toast");
  let briefing = null;
  let view = { name: "home", period: null };

  // ------------------------------------------------------------------ state
  const defaults = () => ({
    hidden: [], orderMode: "importance", strictness: "strict", maxPerTopic: 5,
    saved: [], learn: { topicOpen: {}, topicLess: {}, terms: {}, hiddenIds: [] },
    lastVisit: null, lastPeriod: null, collapsed: {}, gh: { owner: "", repo: "", token: "" },
  });
  let S = load();
  function load() {
    try {
      const raw = localStorage.getItem(STORE_KEY);
      const d = defaults();
      if (!raw) return d;
      const s = JSON.parse(raw);
      return { ...d, ...s, learn: { ...d.learn, ...(s.learn || {}) }, gh: { ...d.gh, ...(s.gh || {}) } };
    } catch { return defaults(); }
  }
  function save() { try { localStorage.setItem(STORE_KEY, JSON.stringify(S)); } catch { /* private mode */ } }

  // ------------------------------------------------------------------ utils
  const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const terms = (t) => [...new Set(String(t).toLowerCase().replace(/[’']s\b/g, "").match(/[a-z0-9]+/g) || [])]
    .filter((w) => w.length > 2 && !STOP.has(w));
  function ago(iso) {
    const h = (Date.now() - new Date(iso).getTime()) / 36e5;
    if (h < 1) return "just now";
    if (h < 24) return `${Math.round(h)}h ago`;
    const d = Math.round(h / 24);
    return d === 1 ? "yesterday" : `${d} days ago`;
  }
  function fmtTime(iso) {
    const d = new Date(iso);
    return d.toLocaleString(undefined, { weekday: "short", hour: "numeric", minute: "2-digit" });
  }
  function toast(msg) {
    $toast.textContent = msg; $toast.classList.add("show");
    clearTimeout(toast.t); toast.t = setTimeout(() => $toast.classList.remove("show"), 2200);
  }
  const clamp = (x, a, b) => Math.max(a, Math.min(b, x));

  // ------------------------------------------------------------------ ranking
  function boost(st) {
    const L = S.learn;
    let b = 0.15 * Math.log2(1 + (L.topicOpen[st.topic] || 0)) - 0.25 * Math.log2(1 + (L.topicLess[st.topic] || 0));
    let tw = 0;
    for (const w of terms(st.headline)) tw += L.terms[w] || 0;
    b += clamp(tw * 0.2, -2, 1);
    return clamp(b, -2.5, 1.5);
  }

  function selectStories(period) {
    const since = Date.now() - period.hours * 36e5;
    const tmeta = Object.fromEntries(briefing.topics.map((t) => [t.id, t]));
    const slack = S.strictness === "balanced" ? 1 : 0;
    const max = clamp(S.maxPerTopic || briefing.max_per_topic || 5, 1, 5);
    const hiddenIds = new Set(S.learn.hiddenIds);
    const byTopic = {};
    for (const st of briefing.stories) {
      const t = tmeta[st.topic];
      if (!t || S.hidden.includes(t.id) || hiddenIds.has(st.id)) continue;
      if (new Date(st.last_seen).getTime() < since) continue;
      const score = st.importance + boost(st);
      if (score < t.min_importance - slack) continue;
      (byTopic[st.topic] ||= []).push({ ...st, score });
    }
    for (const k in byTopic) byTopic[k] = byTopic[k].sort((a, b) => b.score - a.score).slice(0, max);

    // Build groups (e.g. Sport holds many teams/leagues)
    const groups = [];
    const gIndex = {};
    for (const t of briefing.topics) {
      if (S.hidden.includes(t.id)) continue;
      if (!(t.group in gIndex)) { gIndex[t.group] = groups.length; groups.push({ name: t.group, order: t.order, topics: [] }); }
      groups[gIndex[t.group]].topics.push({ ...t, stories: byTopic[t.id] || [] });
    }
    for (const g of groups) g.top = Math.max(-1, ...g.topics.flatMap((t) => t.stories.map((s) => s.score)));
    groups.sort((a, b) => {
      if (S.orderMode === "importance") {
        const ha = a.top >= 0, hb = b.top >= 0;
        if (ha !== hb) return ha ? -1 : 1;
        if (ha && Math.abs(a.top - b.top) >= 0.5) return b.top - a.top;
      }
      return a.order - b.order;
    });
    return groups;
  }

  // ------------------------------------------------------------------ data
  async function loadBriefing() {
    const r = await fetch(`data/briefing.json?t=${Date.now()}`, { cache: "no-store" });
    if (!r.ok) throw new Error("HTTP " + r.status);
    return r.json();
  }

  // ------------------------------------------------------------------ views
  function suggestedPeriod() {
    if (!S.lastVisit) return "1d";
    const h = (Date.now() - S.lastVisit) / 36e5;
    return h <= 30 ? "1d" : h <= 54 ? "2d" : "7d";
  }

  function renderHome() {
    view = { name: "home" };
    const sug = suggestedPeriod();
    const hr = new Date().getHours();
    const greet = hr < 12 ? "Good morning" : hr < 17 ? "Good afternoon" : "Good evening";
    const since = S.lastVisit ? `You last checked in ${ago(new Date(S.lastVisit).toISOString())}.` : "Choose the period to catch up on.";
    $app.innerHTML = `
      <section class="home">
        <div class="date">${esc(new Date().toLocaleDateString(undefined, { weekday: "long", day: "numeric", month: "long" }))}</div>
        <h1>${greet}.</h1>
        <p class="sub">${esc(since)}</p>
        <div class="period-list">
          ${PERIODS.map((p) => `
            <button class="period ${p.id === sug ? "suggested" : ""}" data-period="${p.id}">
              <span><span class="label">${p.label}</span><br><span class="hint">${p.id === sug ? "Suggested for you" : p.id === "1d" ? "Today's essentials" : p.id === "2d" ? "Catch up on yesterday" : "The week's biggest stories"}</span></span>
              <span class="chev">›</span>
            </button>`).join("")}
        </div>
        <p class="meta">${briefing ? `Updated ${esc(fmtTime(briefing.generated_at))}` : ""}</p>
      </section>`;
    $app.querySelectorAll(".period").forEach((b) => b.addEventListener("click", () => openBriefing(b.dataset.period)));
  }

  function openBriefing(pid) {
    S.lastPeriod = pid; S.lastVisit = Date.now(); save();
    renderBriefing(pid);
    window.scrollTo(0, 0);
  }

  function storyHTML(st) {
    const saved = S.saved.some((x) => x.id === st.id);
    const others = st.n_outlets > 1 ? ` · ${st.n_outlets} outlets` : "";
    return `
      <article class="story" data-id="${esc(st.id)}">
        <div class="src"><b>${esc(st.outlet)}</b><span>${esc(ago(st.last_seen))}${others}</span>${st.paywalled ? '<span class="pw">Paywall</span>' : ""}</div>
        <h3>${esc(st.headline)}</h3>
        ${st.summary ? `<p class="sum">${esc(st.summary)}</p>` : ""}
        <div class="row">
          <a class="read" href="${esc(st.url)}" target="_blank" rel="noopener" data-act="read">Read article <span aria-hidden="true">→</span></a>
          <div class="tools">
            <button class="icon-btn save ${saved ? "on" : ""}" data-act="save" aria-label="Save for later"><svg viewBox="0 0 24 24"><path d="M6 3h12v18l-6-4.5L6 21z"/></svg></button>
            <button class="icon-btn" data-act="share" aria-label="Share"><svg viewBox="0 0 24 24"><path d="M12 3v12M7.5 7.5 12 3l4.5 4.5M5 12v8h14v-8"/></svg></button>
            <button class="icon-btn" data-act="more" aria-label="More like this"><svg viewBox="0 0 24 24"><path d="M7 11v9H4v-9zM7 11l4-8a2.5 2.5 0 0 1 2.5 2.5V9h5.2a2 2 0 0 1 2 2.3l-1.3 7A2 2 0 0 1 17.4 20H7"/></svg></button>
            <button class="icon-btn" data-act="less" aria-label="Less like this"><svg viewBox="0 0 24 24"><path d="M17 13V4h3v9zM17 13l-4 8a2.5 2.5 0 0 1-2.5-2.5V15H5.3a2 2 0 0 1-2-2.3l1.3-7A2 2 0 0 1 6.6 4H17"/></svg></button>
          </div>
        </div>
      </article>`;
  }

  let storyIndex = {};
  function renderBriefing(pid) {
    const period = PERIODS.find((p) => p.id === pid) || PERIODS[0];
    view = { name: "brief", period: period.id };
    const groups = selectStories(period);
    storyIndex = {};
    const ageH = (Date.now() - new Date(briefing.generated_at).getTime()) / 36e5;
    let html = `
      <div class="seg" role="tablist">${PERIODS.map((p) => `<button role="tab" class="${p.id === period.id ? "active" : ""}" data-period="${p.id}">${p.short}</button>`).join("")}</div>
      <div class="brief-meta"><span>Updated ${esc(fmtTime(briefing.generated_at))}</span><span>${esc(period.label)}</span></div>`;
    if (ageH > 20) html += `<div class="notice">This briefing is ${Math.round(ageH)} hours old - the next scheduled update hasn't arrived yet.</div>`;
    if (briefing.ai && briefing.ai.available === false) html += `<div class="notice">Summaries are in basic mode for this update (the free AI service was unavailable). Rankings still use how widely each story was reported.</div>`;

    for (const g of groups) {
      const multi = g.topics.length > 1;
      const gKey = "g:" + g.name;
      const nStories = g.topics.reduce((a, t) => a + t.stories.length, 0);
      const gClosed = !!S.collapsed[gKey];
      html += `<section class="group ${gClosed ? "closed" : ""}">
        <h2><button class="fold" data-fold="${esc(gKey)}" aria-expanded="${!gClosed}">
          <span>${esc(g.name)}</span><span class="fold-meta">${nStories ? `${nStories} ${nStories === 1 ? "story" : "stories"}` : "Quiet"}<i class="chev-d" aria-hidden="true"></i></span>
        </button></h2><div class="fold-body">`;
      if (!multi) {
        const t = g.topics[0];
        html += t.stories.length ? t.stories.map((s) => (storyIndex[s.id] = s, storyHTML(s))).join("")
          : `<p class="nothing">Nothing significant reported in this period.</p>`;
      } else {
        const withNews = g.topics.filter((t) => t.stories.length);
        const quiet = g.topics.filter((t) => !t.stories.length).map((t) => t.name);
        if (S.orderMode === "importance") withNews.sort((a, b) => b.stories[0].score - a.stories[0].score);
        for (const t of withNews) {
          const tKey = "t:" + t.id;
          const tClosed = !!S.collapsed[tKey];
          html += `<div class="sub ${tClosed ? "closed" : ""}">
            <button class="fold subtopic" data-fold="${esc(tKey)}" aria-expanded="${!tClosed}">
              <span>${esc(t.name)}</span><span class="fold-meta">${t.stories.length}<i class="chev-d" aria-hidden="true"></i></span>
            </button><div class="fold-body">` +
            t.stories.map((s) => (storyIndex[s.id] = s, storyHTML(s))).join("") + `</div></div>`;
        }
        if (!withNews.length) html += `<p class="nothing">Nothing significant reported in this period.</p>`;
        else if (quiet.length) html += `<p class="quiet">Nothing significant: ${esc(quiet.join(", "))}.</p>`;
      }
      html += `</div>`;
      html += `</section>`;
    }
    if (!groups.length) html += `<p class="empty-state">All topics are hidden. Turn some on in Settings.</p>`;
    const anyOpen = groups.some((g) => !S.collapsed["g:" + g.name]);
    if (groups.length) html = html.replace('<div class="brief-meta">', `<div class="brief-meta"><button class="link-btn" id="foldAll">${anyOpen ? "Roll up all" : "Expand all"}</button>`);
    $app.innerHTML = html;
    $app.querySelectorAll(".fold").forEach((b) => b.addEventListener("click", () => {
      const k = b.dataset.fold, wrap = b.closest(".group, .sub");
      const closed = wrap.classList.toggle("closed");
      b.setAttribute("aria-expanded", String(!closed));
      if (closed) S.collapsed[k] = 1; else delete S.collapsed[k];
      save();
    }));
    const fa = document.getElementById("foldAll");
    if (fa) fa.onclick = () => {
      groups.forEach((g) => { if (anyOpen) S.collapsed["g:" + g.name] = 1; else delete S.collapsed["g:" + g.name]; });
      save(); renderBriefing(period.id);
    };
    $app.querySelectorAll(".seg button").forEach((b) => b.addEventListener("click", () => openBriefing(b.dataset.period)));
  }

  function renderSaved() {
    view = { name: "saved" };
    storyIndex = Object.fromEntries(S.saved.map((s) => [s.id, s]));
    $app.innerHTML = `<h1 class="page-title">Saved for later</h1>` +
      (S.saved.length ? `<p class="page-sub">${S.saved.length} saved ${S.saved.length === 1 ? "story" : "stories"}</p>` + S.saved.map(storyHTML).join("")
        : `<p class="empty-state">Nothing saved yet. Tap the bookmark on any story to keep it here.</p>`);
  }

  // ------------------------------------------------------------------ story actions
  $app.addEventListener("click", async (e) => {
    const el = e.target.closest("[data-act]");
    if (!el) return;
    const art = el.closest(".story");
    const st = art && storyIndex[art.dataset.id];
    if (!st) return;
    const act = el.dataset.act;
    const L = S.learn;
    if (act === "read") {
      L.topicOpen[st.topic] = (L.topicOpen[st.topic] || 0) + 1;
      for (const w of terms(st.headline)) L.terms[w] = clamp((L.terms[w] || 0) + 0.3, -5, 5);
      save();
      return; // let the link open
    }
    e.preventDefault();
    if (act === "save") {
      const i = S.saved.findIndex((x) => x.id === st.id);
      if (i >= 0) { S.saved.splice(i, 1); el.classList.remove("on"); toast("Removed from saved"); if (view.name === "saved") renderSaved(); }
      else { const { score, ...clean } = st; S.saved.unshift(clean); el.classList.add("on"); toast("Saved for later"); }
      save();
    } else if (act === "share") {
      try {
        if (navigator.share) await navigator.share({ title: st.headline, text: st.headline, url: st.url });
        else { await navigator.clipboard.writeText(`${st.headline}\n${st.url}`); toast("Link copied"); }
      } catch { /* cancelled */ }
    } else if (act === "more") {
      L.topicOpen[st.topic] = (L.topicOpen[st.topic] || 0) + 2;
      for (const w of terms(st.headline)) L.terms[w] = clamp((L.terms[w] || 0) + 1, -5, 5);
      save(); el.classList.add("on"); toast("Got it - more like this");
    } else if (act === "less") {
      L.topicLess[st.topic] = (L.topicLess[st.topic] || 0) + 1;
      for (const w of terms(st.headline)) L.terms[w] = clamp((L.terms[w] || 0) - 1, -5, 5);
      if (!L.hiddenIds.includes(st.id)) L.hiddenIds.push(st.id);
      L.hiddenIds = L.hiddenIds.slice(-500);
      save();
      art.style.transition = "opacity .25s"; art.style.opacity = "0";
      setTimeout(() => { art.remove(); }, 250);
      toast("Hidden - you'll see less like this");
    }
  });

  // ------------------------------------------------------------------ settings
  function ghGuess() {
    if (S.gh.owner && S.gh.repo) return;
    const m = location.hostname.match(/^([^.]+)\.github\.io$/);
    if (m) { S.gh.owner = m[1]; S.gh.repo = location.pathname.split("/").filter(Boolean)[0] || ""; }
  }

  function renderSettings() {
    view = { name: "settings" };
    ghGuess();
    const groups = {};
    for (const t of briefing.topics) (groups[t.group] ||= []).push(t);
    $app.innerHTML = `
      <h1 class="page-title">Settings</h1>
      <p class="page-sub">Changes here apply instantly on this device.</p>

      <div class="card"><h3>Topics</h3><p class="hint">Turn topics on or off.</p>
        ${Object.entries(groups).map(([g, ts]) => ts.map((t) => `
          <label class="opt"><span class="l">${esc(t.name)}${ts.length > 1 ? `<small>${esc(g)}</small>` : ""}</span>
            <span class="switch"><input type="checkbox" data-topic="${esc(t.id)}" ${S.hidden.includes(t.id) ? "" : "checked"}><span></span></span></label>`).join("")).join("")}
      </div>

      <div class="card"><h3>Briefing</h3>
        <label class="opt"><span class="l">Section order<small>Most important news first, or a fixed order</small></span>
          <select id="orderMode"><option value="importance">By importance</option><option value="fixed">Fixed</option></select></label>
        <label class="opt"><span class="l">Selectivity<small>Strict shows only clearly important stories</small></span>
          <select id="strictness"><option value="strict">Strict</option><option value="balanced">Balanced</option></select></label>
        <label class="opt"><span class="l">Max stories per topic</span>
          <select id="maxPer">${[1, 2, 3, 4, 5].map((n) => `<option>${n}</option>`).join("")}</select></label>
      </div>

      <div class="card"><h3>Learning</h3>
        <p class="hint">Debrief learns from the articles you open and from the 👍 / 👎 buttons. It has learned from ${Object.values(S.learn.topicOpen).reduce((a, b) => a + b, 0)} interactions and hidden ${S.learn.hiddenIds.length} stories.</p>
        <div class="btn-row"><button class="btn danger" id="resetLearn">Reset learning</button></div>
      </div>

      <div class="card"><h3>Edit topics &amp; search terms</h3>
        <p class="hint">Add or change topics. Needs a one-time GitHub access token (see the setup guide). The new topics appear at the next update, or tap “Update news now”.</p>
        <label class="opt"><span class="l">GitHub username</span><input type="text" id="ghOwner" value="${esc(S.gh.owner)}" autocapitalize="off" autocomplete="off"></label>
        <label class="opt"><span class="l">Repository</span><input type="text" id="ghRepo" value="${esc(S.gh.repo)}" autocapitalize="off" autocomplete="off"></label>
        <label class="opt"><span class="l">Access token</span><input type="password" id="ghToken" value="${esc(S.gh.token)}" autocomplete="off"></label>
        <div class="btn-row"><button class="btn ghost" id="loadCfg">Edit topics</button><button class="btn ghost" id="refreshNow">Update news now</button></div>
        <div id="cfgEditor"></div>
      </div>
      <p class="page-sub" style="text-align:center;margin-top:24px">Debrief · ${briefing.stories.length} stories in the latest update</p>`;
    const sel = (id, v) => { const e = document.getElementById(id); e.value = String(v); return e; };
    sel("orderMode", S.orderMode).onchange = (e) => { S.orderMode = e.target.value; save(); toast("Saved"); };
    sel("strictness", S.strictness).onchange = (e) => { S.strictness = e.target.value; save(); toast("Saved"); };
    sel("maxPer", S.maxPerTopic).onchange = (e) => { S.maxPerTopic = +e.target.value; save(); toast("Saved"); };
    $app.querySelectorAll("[data-topic]").forEach((c) => c.addEventListener("change", () => {
      const id = c.dataset.topic;
      S.hidden = c.checked ? S.hidden.filter((x) => x !== id) : [...new Set([...S.hidden, id])];
      save();
    }));
    document.getElementById("resetLearn").onclick = () => {
      if (!confirm("Forget everything Debrief has learned about your reading?")) return;
      S.learn = defaults().learn; save(); renderSettings(); toast("Learning reset");
    };
    const syncGh = () => {
      S.gh.owner = document.getElementById("ghOwner").value.trim();
      S.gh.repo = document.getElementById("ghRepo").value.trim();
      S.gh.token = document.getElementById("ghToken").value.trim();
      save();
    };
    ["ghOwner", "ghRepo", "ghToken"].forEach((id) => document.getElementById(id).addEventListener("change", syncGh));
    document.getElementById("loadCfg").onclick = () => { syncGh(); openConfigEditor(); };
    document.getElementById("refreshNow").onclick = () => { syncGh(); triggerRefresh(); };
  }

  // ---- GitHub-backed topic editor
  const gh = (path, opts = {}) => fetch(`https://api.github.com/repos/${encodeURIComponent(S.gh.owner)}/${encodeURIComponent(S.gh.repo)}${path}`, {
    ...opts, headers: { Accept: "application/vnd.github+json", Authorization: `Bearer ${S.gh.token}`, ...(opts.headers || {}) },
  });
  const b64decode = (s) => new TextDecoder().decode(Uint8Array.from(atob(s.replace(/\n/g, "")), (c) => c.charCodeAt(0)));
  const b64encode = (s) => { const bytes = new TextEncoder().encode(s); let bin = ""; bytes.forEach((b) => (bin += String.fromCharCode(b))); return btoa(bin); };
  let cfgState = null;

  async function openConfigEditor() {
    if (!S.gh.owner || !S.gh.repo || !S.gh.token) return toast("Enter username, repository and token first");
    const box = document.getElementById("cfgEditor");
    box.innerHTML = `<p class="hint">Loading…</p>`;
    try {
      const r = await gh("/contents/config/topics.json");
      if (!r.ok) throw new Error(r.status === 401 ? "token not accepted" : "HTTP " + r.status);
      const j = await r.json();
      cfgState = { sha: j.sha, cfg: JSON.parse(b64decode(j.content)) };
      drawConfigEditor();
    } catch (err) { box.innerHTML = `<p class="hint">Couldn't load topics: ${esc(err.message)}</p>`; }
  }

  function drawConfigEditor() {
    const box = document.getElementById("cfgEditor");
    const cfg = cfgState.cfg;
    const qText = (t) => (t.queries || []).map((q) => `${q.q} | ${q.region || "NZ"}`).join("\n");
    box.innerHTML = cfg.topics.map((t, i) => `
      <details class="edit-topic" data-i="${i}">
        <summary>${esc(t.name)}</summary>
        <label>Name</label><input data-f="name" value="${esc(t.name)}">
        <label>Section (topics with the same section are grouped, e.g. Sport)</label><input data-f="group" value="${esc(t.group || t.name)}">
        <label>What counts as relevant (guides the AI)</label><textarea data-f="description">${esc(t.description || "")}</textarea>
        <label>Searches - one per line: <i>search words | region (NZ, US, GB, AU)</i></label><textarea data-f="queries">${esc(qText(t))}</textarea>
        <label>Strictness (importance needed, 0-10; default ${cfg.settings.min_importance})</label><input data-f="min_importance" inputmode="numeric" value="${esc(t.min_importance ?? "")}">
        <div class="btn-row" style="padding-left:0"><button class="btn danger" data-del="${i}">Delete topic</button></div>
      </details>`).join("") + `
      <div class="btn-row"><button class="btn ghost" id="addTopic">Add topic</button><button class="btn" id="saveCfg">Save topics</button></div>`;
    box.querySelectorAll("[data-del]").forEach((b) => b.onclick = () => {
      if (!confirm(`Delete “${cfg.topics[+b.dataset.del].name}”?`)) return;
      readEditor(); cfg.topics.splice(+b.dataset.del, 1); drawConfigEditor();
    });
    document.getElementById("addTopic").onclick = () => {
      readEditor();
      cfg.topics.push({ id: "t" + Date.now().toString(36), name: "New topic", group: "New topic", order: 9, enabled: true, description: "", queries: [{ q: "", region: "NZ" }] });
      drawConfigEditor();
      box.querySelector(`details[data-i="${cfg.topics.length - 1}"]`).open = true;
    };
    document.getElementById("saveCfg").onclick = saveConfig;
  }

  function readEditor() {
    const cfg = cfgState.cfg;
    document.querySelectorAll("#cfgEditor details").forEach((d) => {
      const t = cfg.topics[+d.dataset.i];
      const v = (f) => d.querySelector(`[data-f="${f}"]`).value.trim();
      t.name = v("name") || t.name;
      t.group = v("group") || t.name;
      t.description = v("description");
      t.queries = v("queries").split("\n").map((l) => l.trim()).filter(Boolean).map((l) => {
        const [q, r] = l.split("|").map((x) => x.trim());
        return { q, region: ["NZ", "US", "GB", "AU"].includes((r || "").toUpperCase()) ? r.toUpperCase() : "NZ" };
      }).filter((q) => q.q);
      const mi = v("min_importance");
      if (mi === "") delete t.min_importance; else if (!isNaN(+mi)) t.min_importance = clamp(+mi, 0, 10);
    });
  }

  async function saveConfig() {
    readEditor();
    const bad = cfgState.cfg.topics.find((t) => !(t.queries || []).length && !(t.top_feeds || []).length && !(t.feeds || []).length);
    if (bad) return toast(`“${bad.name}” needs at least one search`);
    try {
      const r = await gh("/contents/config/topics.json", {
        method: "PUT",
        body: JSON.stringify({ message: "Update topics from Debrief settings", sha: cfgState.sha, content: b64encode(JSON.stringify(cfgState.cfg, null, 2) + "\n") }),
      });
      if (!r.ok) throw new Error("HTTP " + r.status);
      cfgState.sha = (await r.json()).content.sha;
      toast("Topics saved - tap “Update news now” to apply");
    } catch (err) { toast("Save failed: " + err.message); }
  }

  async function triggerRefresh() {
    if (!S.gh.owner || !S.gh.repo || !S.gh.token) return toast("Enter username, repository and token first");
    try {
      const r = await gh("/actions/workflows/refresh.yml/dispatches", { method: "POST", body: JSON.stringify({ ref: "main" }) });
      if (r.status !== 204) throw new Error("HTTP " + r.status);
      toast("Updating - ready in about 5 minutes");
    } catch (err) { toast("Couldn't start update: " + err.message); }
  }

  // ------------------------------------------------------------------ navigation
  document.getElementById("homeBtn").onclick = () => { renderHome(); window.scrollTo(0, 0); };
  document.getElementById("savedBtn").onclick = () => { renderSaved(); window.scrollTo(0, 0); };
  document.getElementById("settingsBtn").onclick = () => { if (briefing) { renderSettings(); window.scrollTo(0, 0); } };
  const bar = document.getElementById("bar");
  addEventListener("scroll", () => bar.classList.toggle("scrolled", scrollY > 4), { passive: true });

  // When returning to the app later in the day, refresh data quietly.
  document.addEventListener("visibilitychange", async () => {
    if (document.visibilityState !== "visible" || !briefing) return;
    try {
      const b = await loadBriefing();
      if (b.generated_at !== briefing.generated_at) {
        briefing = b;
        if (view.name === "brief") renderBriefing(view.period);
        else if (view.name === "home") renderHome();
      }
    } catch { /* offline */ }
  });

  // ------------------------------------------------------------------ boot
  (async () => {
    try { briefing = await loadBriefing(); }
    catch {
      $app.innerHTML = `<p class="empty-state">Couldn't load your debrief. Check your connection and try again.</p>`;
      return;
    }
    if (!briefing.generated_at) {
      $app.innerHTML = `<p class="empty-state">Your first debrief is being prepared.<br>It appears after the first news update runs (see the setup guide).</p>`;
      return;
    }
    const q = new URLSearchParams(location.search);
    if (q.get("period") && PERIODS.some((p) => p.id === q.get("period"))) openBriefing(q.get("period"));
    else renderHome();
  })();

  if ("serviceWorker" in navigator) navigator.serviceWorker.register("sw.js").catch(() => {});
})();
