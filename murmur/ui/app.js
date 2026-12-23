/* Murmur main app. Everything goes through window.pywebview.api.call(path, body) to Murmur's local API. */
const $ = (s, el = document) => el.querySelector(s);
const esc = s => String(s ?? "").replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const PILLAR_COLOR = { voice: "var(--voice)", memory: "var(--memory)", agent: "var(--agent)" };
let S = {};                 // last /state
let page = "home";

async function api(path, body) {
  const r = await window.pywebview.api.call(path, body === undefined ? null : body);
  if (r && r.error === "offline") { showOffline(true); throw new Error("offline"); }
  showOffline(false);
  return r;
}
function showOffline(on) { $("#offline").hidden = !on; }
function toast(msg) { const t = $("#toast"); t.textContent = msg; t.classList.add("show"); clearTimeout(t._h); t._h = setTimeout(() => t.classList.remove("show"), 1800); }
function confirmBox(title, body, yes = "OK") {
  return new Promise(res => {
    const d = $("#modal"); $("#mTitle").textContent = title; $("#mBody").textContent = body; $("#mYes").textContent = yes;
    d.onclose = () => res(d.returnValue === "yes"); d.returnValue = ""; d.showModal();
  });
}
function when(ts) {
  const d = new Date(ts * 1000), now = new Date();
  const t = d.toLocaleTimeString("en-GB", { hour: "2-digit", minute: "2-digit" });
  if (d.toDateString() === now.toDateString()) return `Today ${t}`;
  const y = new Date(now); y.setDate(now.getDate() - 1);
  if (d.toDateString() === y.toDateString()) return `Yesterday ${t}`;
  return d.toLocaleDateString("en-GB", { day: "numeric", month: "short" }) + " " + t;
}
const appName = a => ({ "chrome.exe": "Chrome", "msedge.exe": "Edge", "whatsapp.root.exe": "WhatsApp", "telegram.exe": "Telegram",
  "code.exe": "VS Code", "claude.exe": "Claude", "chatgpt.exe": "ChatGPT", "winword.exe": "Word", "discord.exe": "Discord", "murmur": "Murmur" }[a] ||
  (a || "").replace(/\.exe$/, "").replace(/^\w/, c => c.toUpperCase()));
const switchEl = (checked, color, attrs = "") =>
  `<label class="switch" style="--c:${color}"><input type="checkbox" ${checked ? "checked" : ""} ${attrs}><span></span></label>`;

/* ------------------------------------------------------------------ shell */
async function refreshState() {
  S = await api("state");
  const m = $("#modeBtn");
  m.className = "mode " + S.mode; m.textContent = S.mode === "prompt" ? "Prompt mode" : "Everyday mode";
  const l = $("#listenBtn");
  l.className = "listen" + (S.paused ? " paused" : "");
  l.innerHTML = `<i class="dot"></i>${S.paused ? "Paused" : "Listening"}`;
  l.title = S.paused ? "Resume the hotkeys and mouse buttons" : "Pause the hotkeys and mouse buttons";
  const n = (S.added || []).length;
  $("#editionLbl").textContent = n ? `${n} module${n > 1 ? "s" : ""} added` : "Empty: add modules";
  const need = { history: "dictation", words: "dictation", timeline: "screen_text", agent: "ask", check: "check" };
  const needAny = { models: ["editor", "ask", "voice_replies"] };
  document.querySelectorAll("#nav button").forEach(b => {
    const id = need[b.dataset.page], any = needAny[b.dataset.page];
    b.parentElement.hidden = (!!id && !(S.added || []).includes(id)) || (!!any && !any.some(x => (S.added || []).includes(x)));
  });
  $("#listenBtn").hidden = !(S.added || []).includes("dictation");
  $("#modeBtn").hidden = !(S.added || []).includes("dictation");
  if ((S.installing || []).length) watchInstalls();
}
function go(p) {
  let at = null;
  if (String(p).startsWith("timeline:")) { at = Number(p.split(":")[1]); p = "timeline"; }
  if (p === "memory") p = "timeline";
  if (String(p).startsWith("check:")) { at = p.slice(6); p = "check"; }
  page = p;
  document.querySelectorAll("#nav button").forEach(b => b.setAttribute("aria-current", b.dataset.page === p ? "page" : "false"));
  const main = document.createElement("div");      // each page its own: one that loads slowly can't draw over the next
  $("#main").replaceChildren(main); $("#main").scrollTop = 0;
  ({ home, modules, models, timeline, history, words, agent, check, settings, share }[p] || home)(main, at).catch(e => { if (e.message !== "offline") main.innerHTML = `<p class="empty">Couldn't load this page: ${esc(e.message)}</p>`; });
}

/* ------------------------------------------------------------------ home */
const has = id => (S.added || []).includes(id);
async function home(main) {
  await refreshState();
  if (!(S.added || []).length) {
    main.innerHTML = `<div class="page"><div class="hello"><h1>Your Murmur is empty.</h1>
      <p class="mute">Nothing runs and nothing is loaded until you add it. Start with what fits this PC, or pick modules yourself.</p></div>
      <div class="row"><button class="primary" id="rec">Add the recommended setup</button><button class="ghost" id="pick">Choose modules</button></div></div>`;
    $("#rec").onclick = () => addRecommended();
    $("#pick").onclick = () => go("modules");
    return;
  }
  const st = S.stats, week = S.week, max = Math.max(1, ...week.map(d => d.words));
  const total = week.reduce((a, d) => a + d.words, 0);
  const hk = S.hotkeys.hotkey_dictate.replace("windows", "Win").replace("ctrl", "Ctrl").replace(/\+/g, " + ");
  const greet = (() => { const h = new Date().getHours(); return h < 5 ? "Late night" : h < 12 ? "Good morning" : h < 18 ? "Good afternoon" : "Good evening"; })();
  const parts = [
    ["voice", "dictation", "Talk instead of typing", `<p><q>so um let's meet at 2, actually 3</q> becomes “So let's meet at 3.”</p>
        <p>Say <q>new line</q>, <q>scratch that</q>, or end with <q>press enter</q> to send.</p>`],
    ["memory", "screen_text", "Find what you saw", `<p><q>Murmur, what was that link I saw this morning?</q></p>
        ${has("timeline") ? `<p><q>Murmur, what was I doing at 3 pm?</q> opens the Timeline there.</p>` : `<p>Or search it in Memory.</p>`}`],
    ["agent", "ask", "Let it do things", `<p><q>Murmur, open YouTube and set a timer for 10 minutes</q></p>
        ${has("skills") ? `<p><q>Murmur, when I say study mode, open Notion</q> teaches a skill.</p>` : ""}`],
  ];
  main.innerHTML = `<div class="page">
    ${askBar()}
    <div class="hello"><h1>${greet}.</h1>
      <p class="mute">${!has("dictation") ? "Dictation isn't added, so the hotkeys and mouse buttons do nothing." :
        S.paused ? "Murmur is paused. Press Listening in the corner to turn it back on." :
        `Press the mouse side button or hold <kbd>${esc(hk)}</kbd>, talk, and the text appears where your cursor is.`}</p></div>
    ${has("dictation") ? `<div class="wave" role="img" aria-label="Words dictated per day this week">${week.map((d, i) => `
      <div class="bar ${i === 6 ? "today" : ""}" tabindex="0"><em>${d.words.toLocaleString()} words</em>
        <i style="height:${Math.max(3, Math.round(d.words / max * 100))}%"></i><b>${i === 6 ? "Today" : d.day}</b></div>`).join("")}</div>
    <div class="figures">
      <div><strong>${total.toLocaleString()}</strong><span>words this week</span></div>
      <div><strong>${st.words.toLocaleString()}</strong><span>words since you started</span></div>
      <div><strong>${st.wpm || "–"}</strong><span>words a minute when you talk</span></div>
      <div><strong>${st.saved_minutes} min</strong><span>saved compared with typing</span></div>
      ${total ? `<button class="ghost" data-goto="share">Share your week</button>` : ""}
    </div>` : ""}
    <div class="say">${parts.map(([p, mid, title, body]) => has(mid)
      ? `<section style="--c:${PILLAR_COLOR[p]}"><h3>${title}</h3>${body}</section>`
      : `<section class="absent" style="--c:${PILLAR_COLOR[p]}"><h3>${title}</h3><p>Not in your Murmur.</p>
          <p><button class="ghost" data-goto="modules">Add ${p === "voice" ? "Voice" : p === "memory" ? "Memory" : "Agent"}</button></p></section>`).join("")}</div></div>`;
  main.querySelectorAll("[data-goto]").forEach(b => b.onclick = () => go(b.dataset.goto));
  wireAsk();
}

/* ------------------------------------------------------------------ modules */
const gb = n => n >= 1e9 ? (n / 1e9).toFixed(1) + " GB" : Math.round(n / 1e6) + " MB";
let M = null;           // last /modules
function downloadSize(ids) {
  const need = new Set();
  ids.forEach(id => { const m = M.modules.find(x => x.id === id); m.missing.forEach(x => need.add(x.id)); });
  return [...need].reduce((a, n) => a + M.models_info[n].size_gb, 0);
}
async function addRecommended() {
  if (!M) M = await api("modules");
  const size = downloadSize(M.recommended.modules);
  const names = M.recommended.modules.map(id => M.modules.find(m => m.id === id).name).join(", ");
  const removes = M.modules.filter(m => m.on && !M.recommended.modules.includes(m.id)).map(m => m.name);
  if (!await confirmBox(removes.length ? "Switch to the recommended setup?" : "Add the recommended setup?",
    `${names}.\n\n${M.recommended.why}${size ? `\n\nDownloads ${size.toFixed(1)} GB once.` : ""}${removes.length ? `\n\nRemoves ${removes.join(", ")}.` : ""}`,
    removes.length ? "Switch" : "Add them")) return;
  const r = await api("setup", { choice: "recommended" });
  toast(r.installing.length ? "Downloading what it needs…" : "Added");
  watchInstalls(); await refreshState(); go(page);
}
async function modules(main) {
  main.innerHTML = `<div class="page"><header><h1>Modules</h1><p class="mute">Checking this PC…</p></header></div>`;
  M = await api("modules");
  const hw = M.hardware, rec = M.recommended;
  const by = id => M.modules.find(m => m.id === id);
  const added = M.modules.filter(m => m.on);
  const same = rec.modules.length === added.length && rec.modules.every(id => by(id).on);
  const card = m => {
    const c = PILLAR_COLOR[m.pillar];
    const job = (M.adding || []).includes(m.id) && m.missing.map(x => M.jobs[x.id]).find(j => j && j.state === "running");
    const failed = m.missing.map(x => M.jobs[x.id]).find(j => j && j.state === "error");
    const alsoAdds = m.requires.filter(r => !by(r).on).map(r => by(r).name);
    const size = m.missing.reduce((a, x) => a + x.size_gb, 0);
    let foot;
    if (m.on) foot = `<span class="added">Added</span><button class="ghost small" data-remove="${m.id}">Remove</button>`;
    else if (job) foot = progress(job);
    else foot = `<button class="primary small" data-add="${m.id}">Add</button>
      <span class="faint">${[size ? `downloads ${size.toFixed(1)} GB` : "", alsoAdds.length ? `also adds ${alsoAdds.join(" and ")}` : ""].filter(Boolean).join(", ")}</span>`;
    return `<article class="mod ${m.on ? "on" : ""}" style="--c:${c}">
      <h3>${esc(m.name)}</h3>
      <p class="does">${esc(m.does)}</p>
      ${m.privacy === "screenshots" ? `<p><span class="tag warn">Keeps screenshots</span></p>` : ""}
      ${m.privacy === "audio" ? `<p><span class="tag warn">Includes other people in calls</span></p>` : ""}
      ${failed ? `<p class="need">The download stopped: ${esc(failed.error)}</p>` : ""}
      <details><summary>What it costs and keeps</summary>
        ${m.examples.map(e => `<p class="ex">${esc(e)}</p>`).join("")}
        <dl><dt>Costs</dt><dd>${esc(m.cost)}</dd><dt>Keeps</dt><dd>${esc(m.keeps)}</dd></dl></details>
      <div class="foot">${foot}</div>
    </article>`;
  };
  main.innerHTML = `<div class="page"><header><h1>Modules</h1>
      <p class="mute">${added.length ? `Your Murmur has ${added.length} of ${M.modules.length} modules.` : "Your Murmur is empty."}
        Add only what you want; remove anything any time. Everything runs on this PC.</p></header>
    ${same ? "" : `<div class="recbar"><div><strong>Recommended for this PC</strong>
        <span class="mute">${esc(rec.modules.map(id => by(id).name).join(", "))}. ${esc(rec.why)}</span></div>
        <button class="primary" id="rec">${added.length ? "Switch to recommended" : "Add the recommended setup"}</button></div>`}
    <div class="hw"><strong>${esc(hw.gpu || "No NVIDIA graphics card")}</strong>
      <span>${hw.vram_gb ? hw.vram_gb + " GB graphics memory, " : ""}${hw.ram_gb} GB memory, ${hw.disk_free_gb} GB free disk</span></div>
    <div class="pillars">${M.pillars.map(p => `<section class="pillar" style="--c:${PILLAR_COLOR[p.id]}">
      <header><h2>${esc(p.name)}</h2><p class="mute">${esc(p.line)}</p></header>
      ${M.modules.filter(m => m.pillar === p.id).map(card).join("")}</section>`).join("")}</div></div>`;
  $("#rec") && ($("#rec").onclick = () => addRecommended());
  main.querySelectorAll("[data-add]").forEach(b => b.onclick = async () => {
    const m = by(b.dataset.add);
    const shots = [m.id, ...m.requires].some(id => by(id).privacy === "screenshots");
    if (shots && !await confirmBox("Keep screenshots?",
      "Murmur will keep a screenshot whenever your screen changes (about every 5 s while you work, slower for videos) and read its text.\n\nThey stay on this PC, encrypted for your Windows account, for 7 days or up to 5 GB. Password managers, private windows, sign-in pages and full-screen games are skipped. You can delete any hour from the Timeline.", "Keep screenshots")) return;
    if (m.privacy === "audio" && !await confirmBox("Remember what is said?",
      "Murmur will turn speech in videos, lessons and calls playing on this PC into text. It never uses your microphone and never keeps the audio.\n\n" + m.warning, "Add it")) return;
    const r = await api("module", { id: m.id, on: true });
    toast(r.installing.length ? `Downloading what ${m.name} needs…` : `${m.name} added`);
    watchInstalls(); await refreshState(); go("modules");
  });
  main.querySelectorAll("[data-remove]").forEach(b => b.onclick = async () => {
    const m = by(b.dataset.remove);
    const also = m.needed_by.filter(id => by(id).on).map(id => by(id).name);
    if (also.length && !await confirmBox(`Remove ${m.name}?`, `${also.join(", ")} ${also.length > 1 ? "need" : "needs"} it, so ${also.length > 1 ? "they are" : "it is"} removed too.`, "Remove")) return;
    await api("module", { id: m.id, on: false });
    toast(`${m.name} removed`); await refreshState(); go("modules");
  });
}
function progress(job) {
  const pct = job.total ? Math.min(100, Math.round(job.done / job.total * 100)) : 0;
  return `<div class="progress" data-job="${job.id}"><div class="track"><i style="width:${pct}%"></i></div>
    <span class="faint">${esc(job.step === "Downloading" ? `Downloading ${gb(job.done)} of ${gb(job.total)}` : job.step)}</span></div>`;
}
let watching = null;
function watchInstalls() {
  if (watching) return;
  watching = setInterval(async () => {
    let r; try { r = await api("install/status"); } catch (e) { return; }
    const jobs = Object.values(r.jobs);
    jobs.forEach(j => document.querySelectorAll(`[data-job="${j.id}"]`).forEach(el => { el.outerHTML = progress(j); }));
    if (!jobs.some(j => j.state === "running")) {
      clearInterval(watching); watching = null;
      const bad = jobs.find(j => j.state === "error");
      toast(bad ? `Download stopped: ${bad.name}` : "Ready");
      await refreshState(); if (["modules", "home"].includes(page)) go(page);
      document.dispatchEvent(new Event("installs-done"));
    }
  }, 700);
}

/* ------------------------------------------------------------------ history */
function wordDiff(a, b) {
  const A = a.split(/\s+/).filter(Boolean), B = b.split(/\s+/).filter(Boolean);
  const norm = w => w.toLowerCase().replace(/[^\p{L}\p{N}]/gu, "");
  const n = A.length, m = B.length, L = Array.from({ length: n + 1 }, () => new Int32Array(m + 1));
  for (let i = n - 1; i >= 0; i--) for (let j = m - 1; j >= 0; j--)
    L[i][j] = norm(A[i]) === norm(B[j]) ? L[i + 1][j + 1] + 1 : Math.max(L[i + 1][j], L[i][j + 1]);
  let i = 0, j = 0; const said = [], typed = [];
  while (i < n && j < m) {
    if (norm(A[i]) === norm(B[j])) { said.push(esc(A[i])); typed.push(esc(B[j])); i++; j++; }
    else if (L[i + 1][j] >= L[i][j + 1]) said.push(`<del>${esc(A[i++])}</del>`);
    else typed.push(`<ins>${esc(B[j++])}</ins>`);
  }
  while (i < n) said.push(`<del>${esc(A[i++])}</del>`);
  while (j < m) typed.push(`<ins>${esc(B[j++])}</ins>`);
  return { said: said.join(" "), typed: typed.join(" ") };
}
async function history(main, q = "") {
  const H = await api("history?limit=300" + (q ? "&q=" + encodeURIComponent(q) : ""));
  main.innerHTML = `<div class="page"><header><h1>History</h1>
      <p class="mute">What you said, and what Murmur typed. Removed words are struck through, added ones are highlighted.</p></header>
    <div class="row" style="margin-bottom:14px"><input type="search" id="hq" placeholder="Search your dictations" value="${esc(q)}"></div>
    <div class="split"><div class="list" id="hl" role="listbox" aria-label="Dictations"></div><div class="detail" id="hd"></div></div></div>`;
  const list = $("#hl"), det = $("#hd");
  if (!H.items.length) { list.innerHTML = `<p class="empty">${q ? "Nothing matches." : "Your dictations show up here. Press the side button and say something."}</p>`; det.hidden = true; }
  H.items.forEach((e, k) => {
    const b = document.createElement("button"); b.className = "item"; b.setAttribute("role", "option");
    b.innerHTML = `<small>${when(e.ts)}, ${esc(appName(e.app))}${e.style === "ask" ? ", asked Murmur" : ""}${e.failed ? ", something went wrong" : ""}</small><span>${esc(e.text || e.raw || (e.failed === "transcription" ? "(couldn't turn it into text; the recording is kept)" : "(nothing heard)"))}</span>`;
    b.onclick = () => show(e, b); list.appendChild(b); if (k === 0) show(e, b);
  });
  $("#hq").addEventListener("keydown", ev => { if (ev.key === "Enter") history(main, ev.target.value.trim()); });
  function show(e, b) {
    list.querySelectorAll(".item").forEach(x => x.setAttribute("aria-selected", x === b));
    const d = wordDiff(e.raw || "", e.text || "");
    const raw = (e.raw || "").split(/\s+/).filter(Boolean).length, typed = (e.text || "").split(/\s+/).filter(Boolean).length;
    det.innerHTML = `<div class="row" style="justify-content:space-between"><div class="faint">${when(e.ts)} in ${esc(appName(e.app))}, ${e.duration ? e.duration.toFixed(1) + " s of speech" : ""}${e.total_seconds ? `, ready in ${e.total_seconds} s` : ""}</div>
        <div class="row">${e.audio ? `<button class="ghost" id="play">Play recording</button>` : ""}<button class="ghost" id="cp">Copy text</button></div></div>
      <div><p class="label">You said (${raw} words)</p><p class="said">${d.said || "<span class='mute'>(nothing)</span>"}</p></div>
      <div><p class="label">Murmur typed (${typed} words)</p><p class="typed">${d.typed || "<span class='mute'>(nothing)</span>"}</p></div>
      <audio id="au" hidden></audio>`;
    $("#cp", det).onclick = async () => { await window.pywebview.api.copy(e.text || ""); toast("Copied"); };
    const pb = $("#play", det);
    if (pb) pb.onclick = async () => {
      const au = $("#au", det);
      if (!au.paused) { au.pause(); pb.textContent = "Play recording"; return; }
      const r = await api("audio?ts=" + e.ts);
      if (!r.wav) return toast("The recording was deleted (kept for 7 days)");
      au.src = "data:audio/wav;base64," + r.wav; au.play(); pb.textContent = "Stop";
      au.onended = () => pb.textContent = "Play recording";
    };
  }
}

/* ------------------------------------------------------------------ agent */
async function agent(main) {
  const [K, N, R] = await Promise.all([api("skills"), api("notes"), api("reminders")]);
  main.innerHTML = `<div class="page"><header><h1>Agent</h1>
      <p class="mute">Your skills, reminders, and what Murmur knows about you.</p></header>
    <div class="grid2"><div class="block"><h2>Skills</h2>
        <p class="faint">Teach one: “Murmur, when I say study mode, open Notion and YouTube and set a timer for 25 minutes”.</p>
        <div class="rows" id="sk">${K.items.length ? K.items.map(s => `<div class="r"><div><strong>${esc(s.name)}</strong><small>${esc(s.steps.join(", then "))}</small></div>
          <div class="row"><button class="ghost" data-run="${esc(s.name)}">Run</button><button class="ghost danger" data-del="${esc(s.name)}">Delete</button></div></div>`).join("") :
          `<p class="empty">No skills yet.</p>`}</div>
        <h2 style="margin-top:22px">Reminders</h2>
        <div class="rows">${R.items.length ? R.items.map(r => `<div class="r"><div><strong>${esc(r.what)}</strong><small>${when(r.due)}</small></div>
          <button class="ghost" data-cancel="${esc(r.id)}">Cancel</button></div>`).join("") : `<p class="empty">No reminders. Say “Murmur, remind me in 10 minutes to …”.</p>`}</div></div>
      <div class="block"><h2>About me</h2>
        <p class="faint">Murmur follows these when it answers or writes for you. One per line. Only you add them.</p>
        <textarea id="notes" aria-label="About me">${esc(N.notes.join("\n"))}</textarea>
        <div class="row end"><button class="primary" id="saveNotes">Save notes</button></div></div></div></div>`;
  main.querySelectorAll("[data-run]").forEach(b => b.onclick = async () => { await api("skills/run", { name: b.dataset.run }); toast(`Running ${b.dataset.run}`); });
  main.querySelectorAll("[data-del]").forEach(b => b.onclick = async () => {
    if (!await confirmBox("Delete this skill?", `“${b.dataset.del}” will be deleted.`, "Delete skill")) return;
    await api("skills/delete", { name: b.dataset.del }); toast("Skill deleted"); go("agent"); });
  main.querySelectorAll("[data-cancel]").forEach(b => b.onclick = async () => { await api("reminders/cancel", { id: b.dataset.cancel }); toast("Reminder cancelled"); go("agent"); });
  $("#saveNotes").onclick = async () => { await api("notes", { notes: $("#notes").value.split("\n") }); toast("Notes saved"); };
}

/* ------------------------------------------------------------------ models: where each AI job runs */
const KIND_NAMES = { builtin: "Built into Murmur", ollama: "Ollama on another PC", openai: "Any OpenAI-style server" };
const SENDS = { editor: "what you dictate", ask: "your questions, plus what screen memory found for them, and the pages of an app you check" };
async function models(main) {
  const R = await api("sources");
  const need = { editor: "editor", ask: "ask" };
  main.innerHTML = `<div class="page"><header><h1>Models</h1>
      <p class="mute">Choose where each job's AI runs. Built-in keeps everything on this PC. Or connect your own:
      a PC with a bigger graphics card on your network, LM Studio, llama.cpp, a company server.</p></header>
    <div class="settings">${Object.entries(R.jobs).map(([job, J]) => has(need[job]) ? `
      <section class="src" data-job="${job}"><h2>${esc(J.title)}</h2>
        <p class="faint">Now: ${J.spec.kind === "builtin" ? `built in (${esc(J.builtin_model || "")})` : `${esc(KIND_NAMES[J.spec.kind])}, ${esc(J.spec.model || "")} at ${esc(J.spec.url || "")}`}</p>
        <div class="seg" role="group" aria-label="Where it runs">${Object.entries(KIND_NAMES).map(([k, t]) =>
          `<button data-kind="${k}" aria-pressed="${J.spec.kind === k}">${t}</button>`).join("")}</div>
        <div class="srcform" ${J.spec.kind === "builtin" ? "hidden" : ""}>
          <div class="r"><div><span>Address</span><small class="hint"></small></div>
            <input type="text" class="url" value="${esc(J.spec.url || "")}" spellcheck="false" aria-label="Server address"></div>
          <div class="r keyrow"><div><span>Key</span><small>Only if the server asks for one. Stays on this PC.</small></div>
            <input type="password" class="key" value="${esc(J.spec.key || "")}" autocomplete="off" aria-label="Key"></div>
          <div class="row"><button class="ghost connect">Connect</button>
            <select class="model" aria-label="Model">${J.spec.model ? `<option>${esc(J.spec.model)}</option>` : `<option value="">Connect to see its models</option>`}</select>
            <button class="ghost test">Test</button></div>
          <p class="status faint" aria-live="polite"></p>
          <p class="faint">This job sends ${SENDS[job]} to the server you choose.</p>
        </div>
        <div class="row end"><button class="primary save">Save</button></div>
      </section>` : `<section><h2>${esc(J.title)}</h2><p class="faint">Not in your Murmur. Add it in Modules first.</p></section>`).join("")}
      <div id="voiceSlot"></div>
    </div></div>`;
  if (has("voice_replies")) voiceSlot($("#voiceSlot"));
  main.querySelectorAll("section.src").forEach(sec => {
    const job = sec.dataset.job; let kind = R.jobs[job].spec.kind;
    const $s = q => sec.querySelector(q), status = (t, bad) => { $s(".status").textContent = t; $s(".status").classList.toggle("bad", !!bad); };
    const paint = () => {
      sec.querySelectorAll("[data-kind]").forEach(b => b.setAttribute("aria-pressed", b.dataset.kind === kind));
      $s(".srcform").hidden = kind === "builtin";
      $s(".keyrow").hidden = kind !== "openai";
      $s(".url").placeholder = kind === "ollama" ? "192.168.1.20 (port 11434 is added)" : "http://192.168.1.20:1234";
      $s(".hint").textContent = kind === "ollama" ? "That PC's IP. Start its Ollama with OLLAMA_HOST=0.0.0.0 so other PCs can reach it."
        : "The server's address. LM Studio: port 1234. llama.cpp: 8080.";
    };
    paint();
    const spec = () => ({ job, kind, url: $s(".url").value.trim(), model: $s(".model").value, key: $s(".key").value });
    sec.querySelectorAll("[data-kind]").forEach(b => b.onclick = () => { kind = b.dataset.kind; status(""); paint(); });
    $s(".connect").onclick = async () => {
      status("Connecting…");
      const r = await api("sources/test", { ...spec(), model: "" });
      if (!r.ok) return status(r.error, true);
      const cur = $s(".model").value;
      $s(".model").innerHTML = r.models.map(m => `<option ${m === cur ? "selected" : ""}>${esc(m)}</option>`).join("") || `<option value="">No models on that server</option>`;
      status(`Connected to ${r.where === "this PC" ? "a server on this PC" : `a server on ${r.where}`}. ${r.models.length} models.`);
    };
    $s(".test").onclick = async () => {
      if (!$s(".model").value) return status("Connect and pick a model first.", true);
      status("Asking it for a short reply…");
      const r = await api("sources/test", spec());
      status(r.ok ? `It answered “${r.reply}” in ${r.seconds} s.` : r.error, !r.ok);
    };
    $s(".save").onclick = async () => {
      const s = spec();
      if (kind !== "builtin") {
        const r = await api("sources/test", { ...s, model: "" });
        const place = r.where || "the internet";
        if (place !== "this PC" && !await confirmBox(place === "the internet" ? "Send this to the internet?" : "Use a server on your network?",
            `${R.jobs[job].title} will send ${SENDS[job]} to ${s.url}${place === "the internet" ? ", a server on the internet. Whoever runs it can read it" : ", a PC on your network"}. Only use servers you trust.`,
            "Use this server")) return;
      }
      const r = await api("sources/set", s);
      if (r.error) return status(r.error, true);
      toast(kind === "builtin" ? "Back to built in" : "Saved. Murmur uses your server now"); go("models");
    };
  });
}

/* the Speaking slot (on the Models page): Windows voices, Kokoro, or your own speech server */
const VOICE_ENGINES = { windows: "Windows voices", kokoro: "Natural voice (Kokoro)", server: "Your own server" };
async function voiceSlot(box) {
  const V = await api("voice");
  let engine = V.engine;
  const opts = (list, cur, auto) => `<option value="">${auto}</option>` +
    list.map(v => `<option value="${esc(v.id)}" ${v.id === cur ? "selected" : ""}>${esc(v.name)}</option>`).join("");
  const en = V.windows.filter(v => v.lang === "en"), ru = V.windows.filter(v => v.lang === "ru");
  const speeds = [[0.85, "Slower"], [1, "Normal"], [1.2, "Faster"], [1.4, "Fastest"]];
  box.innerHTML = `<section class="src" id="voiceSec"><h2>Voice replies</h2>
      <p class="faint">Murmur reads its answers out loud. Start talking and it stops.</p>
      <div class="r"><div><span>Read answers out loud</span></div>
        ${switchEl(V.on, "var(--agent)", 'id="vOn" aria-label="Read answers out loud"')}</div>
      <div class="seg" role="group" aria-label="Voice">${Object.entries(VOICE_ENGINES).map(([k, t]) =>
        `<button data-ve="${k}">${t}</button>`).join("")}</div>
      <div class="srcform" data-for="windows">
        <p class="faint">Built into Windows, nothing to download. More voices: Windows Settings › Time &amp; language › Speech.</p>
        <div class="r"><div><span>English voice</span></div><select id="vEn" aria-label="English voice">${opts(en, V.windows_en, en.length ? "Automatic" : "None installed")}</select></div>
        <div class="r"><div><span>Russian voice</span></div><select id="vRu" aria-label="Russian voice">${opts(ru, V.windows_ru, ru.length ? "Automatic" : "None installed")}</select></div>
      </div>
      <div class="srcform" data-for="kokoro">
        <p class="faint">A small, natural-sounding model that runs on your processor, no graphics memory. English only: Russian answers
          keep the Windows voice. ${V.kokoro_ready ? "Downloaded." : "A one-time download of about 115 MB."}</p>
        <div class="r"><div><span>Voice</span></div><select id="vKo" aria-label="Kokoro voice">${V.kokoro_voices.map(v =>
          `<option value="${v.id}" ${v.id === V.kokoro ? "selected" : ""}>${esc(v.name)}</option>`).join("")}</select></div>
        <div class="row" ${V.kokoro_ready ? "hidden" : ""}><button class="ghost" id="vGet">Download the voice</button></div>
      </div>
      <div class="srcform" data-for="server">
        <p class="faint">Any speech server that speaks the OpenAI format (/v1/audio/speech), for example a bigger voice model on your own PC.
          The text of each answer goes to that server.</p>
        <div class="r"><div><span>Address</span><small>Its address, like http://192.168.1.20:8880</small></div>
          <input type="text" id="vUrl" value="${esc(V.server.url || "")}" spellcheck="false" aria-label="Speech server address"></div>
        <div class="r"><div><span>Voice name</span><small>As the server calls it. Empty: its default</small></div>
          <input type="text" id="vVoice" value="${esc(V.server.voice || "")}" spellcheck="false" aria-label="Voice name"></div>
        <div class="r"><div><span>Model</span><small>Only if the server asks for one</small></div>
          <input type="text" id="vModel" value="${esc(V.server.model || "")}" spellcheck="false" aria-label="Speech model"></div>
        <div class="r"><div><span>Key</span><small>Only if the server asks for one. Stays on this PC.</small></div>
          <input type="password" id="vKey" value="${esc(V.server.key || "")}" autocomplete="off" aria-label="Speech server key"></div>
      </div>
      <div class="r"><div><span>Speed</span></div><select id="vSpeed" aria-label="Speed">${speeds.map(([s, t]) =>
        `<option value="${s}" ${Math.abs(s - V.speed) < 0.01 ? "selected" : ""}>${t}</option>`).join("")}</select></div>
      <div class="row"><button class="ghost" id="vTestEn">Hear English</button><button class="ghost" id="vTestRu">Hear Russian</button></div>
      <p class="status faint" id="vStatus" aria-live="polite"></p>
      <div class="row end"><button class="primary" id="vSave">Save</button></div></section>`;
  const status = (t, bad) => { $("#vStatus").textContent = t; $("#vStatus").classList.toggle("bad", !!bad); };
  const paint = () => {
    box.querySelectorAll("[data-ve]").forEach(b => b.setAttribute("aria-pressed", b.dataset.ve === engine));
    box.querySelectorAll("[data-for]").forEach(f => f.hidden = f.dataset.for !== engine);
  };
  paint();
  box.querySelectorAll("[data-ve]").forEach(b => b.onclick = () => { engine = b.dataset.ve; status(""); paint(); });
  const spec = () => ({ engine, windows_en: $("#vEn").value, windows_ru: $("#vRu").value, kokoro: $("#vKo").value,
    speed: parseFloat($("#vSpeed").value),
    server: { url: $("#vUrl").value.trim(), voice: $("#vVoice").value.trim(), model: $("#vModel").value.trim(), key: $("#vKey").value } });
  const test = async lang => {
    if (engine === "kokoro" && !V.kokoro_ready && lang === "en") return status("Download the voice first.", true);
    status("Making the voice…");
    const r = await api("voice/test", { lang, ...spec() });
    status(r.error || (engine === "kokoro" && lang === "ru" ? "Russian uses the Windows voice." : ""), !!r.error);
  };
  $("#vTestEn").onclick = () => test("en");
  $("#vTestRu").onclick = () => test("ru");
  $("#vGet").onclick = async () => {
    $("#vGet").disabled = true;
    await api("install", { model: "kokoro" });
    const tick = async () => {
      const j = ((await api("install/status")).jobs || {}).kokoro || {};
      if (j.state === "running") { status(`Downloading… ${Math.round(100 * (j.done || 0) / (j.total || 1))}%`); return setTimeout(tick, 800); }
      if (j.state === "error") { $("#vGet").disabled = false; return status(j.error || "The download failed. Try again.", true); }
      toast("Natural voice downloaded"); go("models");
    };
    tick();
  };
  $("#vSave").onclick = async () => {
    const s = spec();
    if (engine === "server" && s.server.url && !/^(https?:\/\/)?(localhost|127\.|\[::1\])/.test(s.server.url) &&
        !await confirmBox("Send answers to this server?", `The text of Murmur's answers will go to ${s.server.url}. Whoever runs it can read them. Only use servers you trust.`, "Use this server")) return;
    if (engine === "kokoro" && !V.kokoro_ready) return status("Download the voice first, or pick Windows voices.", true);
    const r = await api("voice/set", { on: $("#vOn").checked, ...s });
    if (r.error) return status(r.error, true);
    toast($("#vOn").checked ? "Voice replies on" : "Voice replies off"); go("models");
  };
}

/* ------------------------------------------------------------------ timeline (replaces the Memory page) */
const TL = { day: null, items: [], i: -1, cache: new Map(), days: [] };
const hhmm = ts => new Date(ts * 1000).toLocaleTimeString("en-GB", { hour: "2-digit", minute: "2-digit" });
const isoDay = d => `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
async function timeline(main, at) {
  const M0 = await api("memory");
  const paused = M0.paused_until * 1000 > Date.now();
  const day = at ? isoDay(new Date(at * 1000)) : (TL.day || isoDay(new Date()));
  main.innerHTML = `<div class="page wide"><header class="tl-head"><div><h1>Timeline</h1>
      <p class="mute">${M0.on ? `${M0.stats.entries.toLocaleString()} moments of text${M0.stats.frames ? ` and ${M0.stats.frames.toLocaleString()} screenshots` : ""}, ${M0.stats.mb} MB, only on this PC.` : "Screen memory isn't added. Add it in Modules to fill your Timeline."}${paused ? " Paused for now." : ""}</p></div>
      <div class="row"><button class="ghost" id="pause">${paused ? "Resume" : "Pause for 1 hour"}</button><button class="ghost danger" id="forget">Delete everything</button></div></header>
    <div class="tl-search"><input type="search" id="tq" placeholder="Search everything you saw and heard (names, words, links)" aria-label="Search your memory"><div class="tl-hits" id="hits" hidden></div></div>
    <div class="tl-day"><button class="ghost small" id="prev" aria-label="Previous day">‹</button><strong id="dayLbl"></strong><button class="ghost small" id="next" aria-label="Next day">›</button></div>
    <div class="viewer" id="viewer"><p class="empty">Loading…</p></div>
    <div class="tl-info"><div id="info" class="mute"></div>
      <div class="row"><button class="ghost small" id="copy">Copy text</button><button class="ghost small" id="showText">Show text</button>
        <button class="ghost small danger" id="delHour">Delete this hour</button><button class="ghost small danger" id="delDay">Delete this day</button></div></div>
    <pre class="tl-text" id="tltext" hidden></pre>
    <div class="strip" id="strip" tabindex="0" role="slider" aria-label="Scroll through the day (arrow keys)"></div>
    <div class="legend" id="legend"></div></div>`;
  $("#pause").onclick = async () => { await api("memory/pause", { minutes: paused ? 0 : 60 }); toast(paused ? "Memory resumed" : "Paused for 1 hour"); go("timeline"); };
  $("#forget").onclick = async () => {
    if (!await confirmBox("Delete all memory?", "All remembered text and screenshots are deleted from this PC. This can't be undone.", "Delete everything")) return;
    await api("memory/forget", { confirm: true }); toast("Memory deleted"); TL.day = null; go("timeline"); };
  $("#prev").onclick = () => stepDay(-1); $("#next").onclick = () => stepDay(1);
  $("#copy").onclick = async () => { const t = await itemText(TL.items[TL.i]); await window.pywebview.api.copy(t); toast("Copied"); };
  $("#showText").onclick = async () => { const p = $("#tltext"); if (!p.hidden) { p.hidden = true; return; } p.textContent = await itemText(TL.items[TL.i]) || "(no text)"; p.hidden = false; };
  $("#delHour").onclick = () => delRange(3600); $("#delDay").onclick = () => delRange(86400);
  const strip = $("#strip");
  const pick = ev => { if (!$("#lane")) return; const r = $("#lane").getBoundingClientRect(); const ts = TL.start + (ev.clientX - r.left) / r.width * (TL.end - TL.start); show(nearest(ts)); };
  strip.onmousedown = ev => { pick(ev); const mv = e => pick(e); window.addEventListener("mousemove", mv); window.addEventListener("mouseup", () => window.removeEventListener("mousemove", mv), { once: true }); };
  strip.onkeydown = ev => { if (ev.key === "ArrowLeft") show(TL.i - 1); else if (ev.key === "ArrowRight") show(TL.i + 1); else return; ev.preventDefault(); };
  const tq = $("#tq"), hits = $("#hits");
  tq.addEventListener("keydown", async ev => {
    if (ev.key === "Escape") { hits.hidden = true; return; }
    if (ev.key !== "Enter") return;
    const q = tq.value.trim(); if (!q) { hits.hidden = true; return; }
    const r = await api("memory/search?q=" + encodeURIComponent(q));
    const seen = new Set(); const list = r.hits.filter(h => { const k = h.app + h.title + Math.round(h.ts / 300); if (seen.has(k)) return false; seen.add(k); return true; });
    hits.innerHTML = list.length ? "" : `<p class="empty">Nothing found for “${esc(q)}”.</p>`;
    list.slice(0, 40).forEach(h => {
      const b = document.createElement("button"); b.className = "hit";
      b.innerHTML = `<small>${when(h.ts)}, ${esc(appName(h.app))}${h.title && h.title.toLowerCase() !== appName(h.app).toLowerCase() ? ", " + esc(h.title) : ""}</small><span>${esc(h.snippet).replace(/\[/g, "<mark>").replace(/\]/g, "</mark>")}</span>`;
      b.onclick = () => { hits.hidden = true; loadDay(isoDay(new Date(h.ts * 1000)), h.ts); };
      hits.appendChild(b);
    });
    hits.hidden = false;
  });
  await loadDay(day, at);
  strip.focus({ preventScroll: true });
}
async function loadDay(day, at) {
  const r = await api("timeline/day?date=" + day);
  TL.day = r.date; TL.items = r.items; TL.days = r.days; TL.i = -1;
  const d = new Date(r.date + "T00:00:00");
  $("#dayLbl").textContent = r.date === isoDay(new Date()) ? "Today" : d.toLocaleDateString("en-GB", { weekday: "long", day: "numeric", month: "long" });
  $("#prev").disabled = !r.days.some(x => x < r.date); $("#next").disabled = !r.days.some(x => x > r.date);
  const strip = $("#strip"), legend = $("#legend");
  if (!TL.items.length) {
    strip.innerHTML = ""; legend.innerHTML = "";
    $("#viewer").innerHTML = `<p class="empty">Nothing remembered on this day.</p>`; $("#info").textContent = ""; return;
  }
  const h0 = new Date(TL.items[0].ts * 1000); h0.setMinutes(0, 0, 0);
  const h1 = new Date(TL.items[TL.items.length - 1].ts * 1000); h1.setMinutes(0, 0, 0); h1.setHours(h1.getHours() + 1);
  TL.start = h0 / 1000; TL.end = h1 / 1000;
  const x = ts => ((ts - TL.start) / (TL.end - TL.start) * 100).toFixed(3) + "%";
  let html = TL.items.map(it => `<i class="${it.kind}" style="left:${x(it.ts)};background:${it.color}"></i>`).join("");
  for (let t = TL.start; t <= TL.end; t += 3600) html += `<b style="left:${x(t)}">${hhmm(t)}</b>`;
  strip.innerHTML = `<div class="lane" id="lane">${html}<span class="mark" id="mark"></span></div>`;
  const count = {}; TL.items.forEach(it => { count[it.app] = (count[it.app] || 0) + 1; });
  legend.innerHTML = Object.entries(count).sort((a, b) => b[1] - a[1]).slice(0, 6).map(([a]) =>
    `<span><i style="background:${TL.items.find(it => it.app === a).color}"></i>${esc(a)}</span>`).join("");
  show(at ? nearest(at, true) : TL.items.length - 1);
}
function nearest(ts, preferFrame) {
  let best = 0, bd = Infinity;
  TL.items.forEach((it, k) => { const d = Math.abs(it.ts - ts) - (preferFrame && it.kind === "frame" && Math.abs(it.ts - ts) < 120 ? 1e6 : 0); if (d < bd) { bd = d; best = k; } });
  return best;
}
async function show(k) {
  if (!TL.items.length) return;
  k = Math.max(0, Math.min(TL.items.length - 1, k)); if (k === TL.i) return;
  TL.i = k; const it = TL.items[k];
  $("#mark").style.left = ((it.ts - TL.start) / (TL.end - TL.start) * 100) + "%";
  $("#info").innerHTML = `<strong>${hhmm(it.ts)}</strong> ${esc(it.app)}${it.title ? ", " + esc(it.title) : ""}`;
  $("#tltext").hidden = true;
  const v = $("#viewer");
  if (it.kind === "text") { v.innerHTML = `<div class="textshot">${esc(it.text)}</div>`; return; }
  let f = TL.cache.get(it.id);
  if (!f) { f = await api("frame?id=" + it.id); TL.cache.set(it.id, f); if (TL.cache.size > 60) TL.cache.delete(TL.cache.keys().next().value); }
  if (TL.i !== k) return;                     // moved on while loading
  v.innerHTML = f.jpg ? `<img alt="Screenshot of ${esc(it.app)} at ${hhmm(it.ts)}" src="data:image/jpeg;base64,${f.jpg}">` : `<p class="empty">This screenshot was deleted.</p>`;
}
async function itemText(it) { if (!it) return ""; if (it.kind === "text") return it.text; const f = TL.cache.get(it.id) || await api("frame?id=" + it.id); return f.text || ""; }
function stepDay(dir) {
  const other = dir < 0 ? TL.days.filter(x => x < TL.day).sort().pop() : TL.days.filter(x => x > TL.day).sort()[0];
  if (other) loadDay(other);
}
async function delRange(span) {
  const it = TL.items[TL.i]; if (!it) return;
  let since, until, what;
  if (span === 3600) { const h = new Date(it.ts * 1000); h.setMinutes(0, 0, 0); since = h / 1000; until = since + 3600; what = `everything from ${hhmm(since)} to ${hhmm(until)}`; }
  else { since = new Date(TL.day + "T00:00:00") / 1000; until = since + 86400; what = `everything from ${$("#dayLbl").textContent.toLowerCase() === "today" ? "today" : $("#dayLbl").textContent}`; }
  if (!await confirmBox("Delete from your memory?", `Screenshots and text: ${what}. This can't be undone.`, "Delete")) return;
  await api("timeline/delete", { since, until, confirm: true }); TL.cache.clear(); toast("Deleted"); loadDay(TL.day);
}

/* ------------------------------------------------------------------ words: dictionary, snippets, styles */
const STYLE_NAMES = { neutral: "Normal", casual: "Casual chat", formal: "Formal", code: "Code", prompt: "AI prompt", verbatim: "Exactly as said" };
async function words(main) {
  const [C, L] = await Promise.all([api("config"), api("learn")]);
  const styleSel = (v, attrs = "") => `<select ${attrs}>${Object.entries(STYLE_NAMES).map(([k, t]) => `<option value="${k}" ${k === v ? "selected" : ""}>${t}</option>`).join("")}</select>`;
  const snipRow = (k = "", v = "") => `<div class="pair"><input type="text" class="k" value="${esc(k)}" placeholder="When you say…" aria-label="Trigger phrase"><textarea class="v" rows="2" placeholder="…Murmur types this" aria-label="Text to type">${esc(v)}</textarea><button class="ghost small" data-del aria-label="Delete">Delete</button></div>`;
  const styleRow = (k = "", v = "neutral", ph = "") => `<div class="pair two"><input type="text" class="k" value="${esc(k)}" placeholder="${ph}" aria-label="App or site">${styleSel(v, 'class="v" aria-label="Style"')}<button class="ghost small" data-del aria-label="Delete">Delete</button></div>`;
  main.innerHTML = `<div class="page"><header><h1>Words</h1><p class="mute">How Murmur spells, expands and writes for you.</p></header><div class="settings">
    ${L.words.length ? `<section><h2>Words you say often</h2><p class="faint">Add them so they're always spelled right.</p>
      <div class="row">${L.words.map(w => `<button class="ghost" data-addword="${esc(w)}">Add ${esc(w)}</button>`).join("")}</div></section>` : ""}
    <section><h2>Dictionary</h2><p class="faint">Names and terms, one per line. They help both hearing and spelling.</p>
      <textarea id="dict" style="min-height:150px">${esc((C.dictionary || []).join("\n"))}</textarea>
      <div class="row end"><button class="primary" id="saveDict">Save dictionary</button></div></section>
    <section><h2>Snippets</h2><p class="faint">Say a phrase and Murmur types the text instead, like your sign-off or address.</p>
      <div id="snips" class="pairs">${Object.entries(C.snippets || {}).map(([k, v]) => snipRow(k, v)).join("")}</div>
      <div class="row end"><button class="ghost" id="addSnip">Add a snippet</button><button class="primary" id="saveSnips">Save snippets</button></div></section>
    <section><h2>Styles</h2><p class="faint">How Murmur writes in each app. Prompt mode always writes AI prompts; these apply in Everyday mode.</p>
      <div class="r"><div><span>Everywhere else</span><small>When no app or site below matches</small></div>${styleSel(C.default_style, 'id="defStyle" aria-label="Default style"')}</div>
      <h3 class="sub">Apps</h3><div id="apps" class="pairs">${Object.entries(C.app_styles || {}).map(([k, v]) => styleRow(k, v, "app.exe")).join("")}</div>
      <h3 class="sub">Sites and window titles</h3><div id="sites" class="pairs">${Object.entries(C.title_styles || {}).map(([k, v]) => styleRow(k, v, "word in the title, like gmail")).join("")}</div>
      <div class="row end"><button class="ghost" id="addApp">Add an app</button><button class="ghost" id="addSite">Add a site</button><button class="primary" id="saveStyles">Save styles</button></div></section>
  </div></div>`;
  const wireDel = root => root.querySelectorAll("[data-del]").forEach(b => b.onclick = () => b.parentElement.remove());
  wireDel(main);
  const add = (id, html) => { const box = $(id); box.insertAdjacentHTML("beforeend", html); wireDel(box); box.lastElementChild.querySelector("input").focus(); };
  $("#addSnip").onclick = () => add("#snips", snipRow());
  $("#addApp").onclick = () => add("#apps", styleRow("", "casual", "app.exe"));
  $("#addSite").onclick = () => add("#sites", styleRow("", "casual", "word in the title, like gmail"));
  const pairs = (id, lower) => Object.fromEntries([...$(id).querySelectorAll(".pair")].map(p => [p.querySelector(".k").value.trim(), p.querySelector(".v").value])
    .filter(([k]) => k).map(([k, v]) => [lower ? k.toLowerCase() : k, v]));
  $("#saveDict").onclick = async () => { await api("settings", { dictionary: [...new Set($("#dict").value.split("\n").map(s => s.trim()).filter(Boolean))] }); toast("Dictionary saved"); };
  $("#saveSnips").onclick = async () => { await api("settings", { snippets: pairs("#snips", true) }); toast("Snippets saved"); };
  $("#saveStyles").onclick = async () => { await api("settings", { default_style: $("#defStyle").value, app_styles: pairs("#apps", true), title_styles: pairs("#sites", true) }); toast("Styles saved"); };
  main.querySelectorAll("[data-addword]").forEach(b => b.onclick = async () => {
    await api("settings", { dictionary: [...new Set([...(C.dictionary || []), b.dataset.addword])] }); toast(`Added ${b.dataset.addword}`); go("words"); });
}

/* ------------------------------------------------------------------ check: is it really done? */
const CK = { target: "", name: "", request: "", folder: "", timer: 0 };
const baseName = p => String(p || "").replace(/[\\/]+$/, "").split(/[\\/]/).pop();
const didText = s => esc((s.charAt(0).toUpperCase() + s.slice(1)).replace(/ \(the (first|last) of \d+ lines like this\)/, "")).replace(/(?:text box|text area|number box|password box|email box|search box|date box|button|link|clickable|list) (&quot;)/g, "$1").replace(/&quot;(.*?)&quot;/g, "<b>$1</b>").replace(/&#39;(.*?)&#39;/g, "<b>$1</b>");
const STATE = { problem: ["Problem", "bad"], look: ["Look at this", "maybe"], fine: ["Looks right", "good"], unsure: ["Couldn't tell", "dunno"], "": ["Waiting", "wait"] };

async function check(main, open) {
  clearTimeout(CK.timer);
  const D = await api("check");
  if (D.running) return checkLive(main);
  if (open) return checkReport(main, open);
  main.innerHTML = `<div class="page"><header><h1>Is it really done?</h1>
      <p class="mute wide-line">Your AI says the app works. Murmur opens it in a hidden browser, uses it the way a person would, and shows you what really happened.</p>
      <p class="faint wide-line">Early version. The pictures are always real, but the judgment comes from a small model on your PC: it misses some problems and sometimes worries about nothing. In our test it caught 21 of 30 broken apps and raised a false alarm on 7 of 30 working ones.</p></header>
    <form class="ck-form" id="ckf">
      <div class="block"><label for="ckt">The app</label>
        <div class="ck-apps" id="ckapps" aria-live="polite"><span class="faint">Looking for apps running on this PC…</span></div>
        <div class="row nowrap"><input type="text" id="ckt" placeholder="localhost:3000, or choose a page file" value="${esc(CK.target)}" spellcheck="false" autocomplete="off">
          <button type="button" class="ghost" id="ckfile">Choose a page…</button></div></div>
      <div class="block"><label for="ckr">What did you ask your AI for?</label>
        <textarea id="ckr" placeholder="A to-do list where I can add tasks, tick them off and delete them. It has to remember everything.">${esc(CK.request)}</textarea>
        <p class="faint">Say it like you said it to your AI${has("dictation") ? ": press the mouse button and talk" : ""}. Murmur only checks what you asked for.</p></div>
      <div class="row"><button class="primary" id="ckgo">Check it</button>
        <span class="faint">It really uses the app, so it can add, change and delete things in it. Takes 5 to 15 minutes; you can do something else meanwhile.</span></div>
      ${D.judge_at && D.judge_at !== "this PC" ? `<p class="ck-away">The texts on your app's pages and what you asked for go to your model ${esc(D.judge)} on ${esc(D.judge_at)}, because you chose it on the Models page. Pictures stay here.</p>` : ""}
      <p class="status bad" id="ckerr" role="alert" hidden></p>
    </form>
    ${D.reports.length ? `<section class="ck-past"><h2>Earlier checks</h2><div class="rows">${D.reports.slice(0, 8).map(r => `
      <button class="r ck-row" data-id="${esc(r.id)}"><div><span>${esc(r.title || r.url)}</span><small>${when(r.ts)}: ${esc(r.request.slice(0, 90))}${r.request.length > 90 ? "…" : ""}</small></div>
        <em class="ck-state ${r.verdict === "problem" ? "bad" : r.verdict === "look" ? "maybe" : r.verdict === "fine" ? "good" : "dunno"}">${r.verdict === "problem" ? `${r.problems} problem${r.problems > 1 ? "s" : ""}` : r.verdict === "look" ? "Something to look at" : r.verdict === "fine" ? "No problem found" : "Couldn't tell"}</em></button>`).join("")}</div></section>` : ""}
    <section class="ck-save" id="cksave"></section></div>`;
  const err = m => { const e = $("#ckerr"); e.textContent = m || ""; e.hidden = !m; };
  $("#ckt").oninput = () => { CK.target = $("#ckt").value; mark(); };
  $("#ckr").oninput = () => { CK.request = $("#ckr").value; };
  $("#ckfile").onclick = async () => { const f = await window.pywebview.api.pick("page"); if (f) { $("#ckt").value = CK.target = f; mark(); } };
  $("#ckf").onsubmit = async ev => {
    ev.preventDefault(); err("");
    const b = $("#ckgo"); b.disabled = true;
    const r = await api("check/start", { target: $("#ckt").value, request: $("#ckr").value });
    b.disabled = false;
    if (r.error) return err(r.error);
    go("check");
  };
  main.querySelectorAll(".ck-row").forEach(b => b.onclick = () => go("check:" + b.dataset.id));
  const mark = () => main.querySelectorAll("#ckapps button").forEach(b => b.setAttribute("aria-pressed", b.dataset.url === $("#ckt").value));
  savePoints($("#cksave"));
  const apps = (await api("check/apps")).apps;
  const box = $("#ckapps"); if (!box) return;
  box.innerHTML = apps.length ? apps.map(a => `<button type="button" class="ghost small" data-url="${esc(a.url)}" aria-pressed="false">${esc(a.title)} <span class="faint">${esc(a.url.replace(/^http:\/\/|\/$/g, ""))}</span></button>`).join("")
    : `<span class="faint">No running app found. Start yours (your AI knows how), or choose its page file.</span>`;
  box.querySelectorAll("button").forEach(b => b.onclick = () => { $("#ckt").value = CK.target = b.dataset.url; mark(); });
  if (apps.length === 1 && !$("#ckt").value) { $("#ckt").value = CK.target = apps[0].url; }
  mark();
}

/* the check while it runs: what Murmur sees right now */
async function checkLive(main) {
  main.innerHTML = `<div class="page"><header><h1>Murmur is using your app</h1><p class="mute" id="ckdoing">Opening it…</p></header>
    <div class="ck-live"><div class="ck-frame big" id="ckpic"><p class="faint">The first picture comes in a moment.</p></div>
      <ol class="ck-plan" id="ckplan"></ol></div>
    <div class="row"><button class="ghost" id="ckstop">Stop</button><span class="faint">You can close this window or do something else. Murmur tells you when it's done.</span></div></div>`;
  $("#ckstop").onclick = async () => { $("#ckstop").disabled = true; $("#ckdoing").textContent = "Stopping…"; await api("check/stop", {}); };
  let shown = "";
  const tick = async () => {
    if (page !== "check" || !$("#ckplan")) return;
    const s = await api("check/status"), n = s.now;
    if (!s.running) return go(n && n.id && n.error !== "stopped" ? "check:" + n.id : "check");
    $("#ckplan").innerHTML = n.plan.map((c, i) => { const now = i === n.check && !c.state; const [t, k] = now ? ["Trying it", "now"] : STATE[c.state] || STATE[""];
      return `<li class="${k}"><q>${esc(c.quote)}</q><em class="ck-state ${k}">${t}</em>${c.state === "problem" || c.state === "look" ? `<p class="ck-found">${esc(c.saw)}</p><p class="faint">${c.state === "look" ? "I expected" : "Should be"}: ${esc(c.should)}</p>` : ""}</li>`; }).join("") || `<li class="wait">Reading what you asked for…</li>`;
    const last = n.steps[n.steps.length - 1];
    if (!$("#ckstop").disabled) $("#ckdoing").innerHTML = n.stage === "start" ? "Waking up the model…" : n.stage === "plan" ? "Deciding what to try…" : n.stage === "judge" ? `Thinking about what it saw${n.of ? `, step ${n.at} of ${n.of}` : ""}…` : last ? didText(last) : "Looking at the page…";
    if (n.picture && n.picture !== shown) {
      const r = await api(`check/picture?id=${n.id}&name=${n.picture}`);
      if (r.jpg && $("#ckpic")) { shown = n.picture; $("#ckpic").innerHTML = frame(r.jpg, n.point); }
    }
    CK.timer = setTimeout(() => tick().catch(() => {}), 900);
  };
  await tick();
}
const frame = (jpg, p, alt = "The page as Murmur saw it") => `<img src="data:image/jpeg;base64,${jpg}" alt="${esc(alt)}">${p ? `<i class="ring" style="left:${p[0] / 11}%;top:${p[1] / 7.6}%"></i>` : ""}`;

async function checkReport(main, id) {
  const r = await api("check/report?id=" + encodeURIComponent(id));
  if (r.error && !r.checks) { main.innerHTML = `<p class="empty">${esc(r.error)}</p>`; return; }
  const bad = r.checks.filter(c => c.state === "problem").length, look = r.checks.filter(c => c.state === "look").length, fine = r.checks.filter(c => c.state === "fine").length;
  const head = bad ? `I found ${bad === 1 ? "a problem" : bad + " problems"}` : look ? (look === 1 ? "One thing to look at" : `${look} things to look at`) : r.verdict === "fine" ? "I found no problem" : r.error ? "I couldn't finish" : "I couldn't tell";
  const sub = bad ? `${fine ? `${fine} other thing${fine > 1 ? "s" : ""} looked right. ` : ""}Look at the pictures to see if you agree.` : look ? "I'm not sure this is wrong. The pictures show what happened, so you can decide in a moment." : r.verdict === "fine" ? `I tried ${fine === 1 ? "one thing" : fine + " things"} and each did what you asked for. That doesn't prove that everything works: it misses about one broken app in six.` : r.error && r.error !== "stopped" ? r.error : "See below for what I tried.";
  main.innerHTML = `<div class="page"><header><button class="ghost small ck-back" id="ckback">All checks</button><h1>${head}</h1><p class="mute wide-line">${esc(sub)}</p>
      <p class="faint">${esc(r.title)}, ${when(r.ts)}, took ${r.seconds < 90 ? r.seconds + " seconds" : Math.round(r.seconds / 60) + " minutes"}. You asked for: “${esc(r.request)}”</p></header>
    ${r.checks.map((c, k) => { const [t, cls] = STATE[c.state] || STATE.unsure; return `
    <section class="ck-one ${cls}"><header><h2>“${esc(c.quote)}”</h2><em class="ck-state ${cls}">${t}</em></header>
      ${c.state === "problem" || c.state === "look" ? `<div class="ck-told"><div><p class="label">What happened</p><p>${esc(c.saw)}</p></div><div><p class="label">${c.state === "look" ? "What I expected" : "What should happen"}</p><p>${esc(c.should)}</p></div></div>
      <div class="row"><button class="primary small" data-copy="${k}">Copy for your AI</button><button class="ghost small" data-again="${k}">Is it fixed?</button><span class="faint">${c.sure ? "This is a fact from the page itself." : c.state === "look" ? "Only if you agree." : "This is Murmur's judgment."}</span></div>${againBox(c.again)}` : c.state === "unsure" ? `<p class="mute">${esc(c.saw)}</p>` : ""}
      <div class="ck-strip" tabindex="0" aria-label="What Murmur did, step by step">${[c.record, ...c.record.steps].map((s, i) => `
        <figure class="${c.step === i - 1 && c.state !== "fine" && c.step !== null ? "here" : ""}"><div class="ck-frame" data-pic="${esc(s.picture || "")}" data-pt="${s.point ? s.point.join(",") : ""}"></div>
          <figcaption>${i ? `${i}. ${didText(s.did)}` : "The page at the start"}${s.problem ? ` <span class="faint">(wasn't possible)</span>` : ""}</figcaption></figure>`).join("")}</div></section>`; }).join("")}
    <div class="row"><button class="ghost" id="ckagain">Check again</button><button class="ghost danger" id="ckdel">Delete this report</button></div></div>`;
  $("#ckback").onclick = () => go("check");
  $("#ckagain").onclick = () => { CK.target = /^file:/.test(r.url) ? decodeURIComponent(r.url.replace(/^file:\/\/\//, "")) : r.url; CK.request = r.request; go("check"); };
  $("#ckdel").onclick = async () => { if (await confirmBox("Delete this report?", "The report and its pictures are deleted from this PC.", "Delete")) { await api("check/delete", { id, confirm: true }); go("check"); } };
  main.querySelectorAll("[data-copy]").forEach(b => b.onclick = async () => { await window.pywebview.api.copy(r.checks[b.dataset.copy].for_ai); toast("Copied. Paste it to your AI"); });
  main.querySelectorAll("[data-again]").forEach(b => b.onclick = async () => {
    const s0 = await api("check/again", { id, k: +b.dataset.again });
    if (s0.error) return toastLong(s0.error);
    main.querySelectorAll("[data-again], #ckagain, #ckdel").forEach(x => x.disabled = true); b.textContent = "Trying the same steps…";
    for (;;) {
      await new Promise(r => setTimeout(r, 500));
      const s = await api("check/status");
      if (!s.running) { if (!b.isConnected) return; if (s.now && s.now.error && s.now.error !== "stopped") toastLong(s.now.error); const y = $("#main").scrollTop; await checkReport(main, id); $("#main").scrollTop = y; return; }
      if (s.now.steps.length && b.isConnected) b.textContent = `Step ${s.now.steps.length}…`;
    }
  });
  main.querySelectorAll(".ck-strip").forEach(s => { const h = s.querySelector(".here"); if (h) s.scrollLeft = h.offsetLeft - s.offsetLeft - 40; });
  const load = async el => { if (!el.dataset.pic || el.dataset.done) return; el.dataset.done = 1;
    const p = await api(`check/picture?id=${encodeURIComponent(id)}&name=${el.dataset.pic}`);
    if (p.jpg) { el.innerHTML = frame(p.jpg, el.dataset.pt ? el.dataset.pt.split(",").map(Number) : null); el.onclick = () => bigPicture(el.innerHTML, el.parentElement.classList.contains("ck-again") ? el.nextElementSibling.querySelector("p").innerHTML : el.nextElementSibling.innerHTML); } };
  const io = new IntersectionObserver(es => es.forEach(e => { if (e.isIntersecting) { io.unobserve(e.target); load(e.target).catch(() => {}); } }), { root: $("#main"), rootMargin: "300px" });
  main.querySelectorAll(".ck-frame").forEach(el => io.observe(el));
}
const AGAIN = { same: ["Not fixed: the same steps give the same result", "bad"], fixed: ["Fixed: this looks right now", "good"], other: ["It changed, but it still doesn't look right", "maybe"], unsure: ["I couldn't repeat the steps", "dunno"] };
const againBox = a => { if (!a) return ""; const [t, cls] = AGAIN[a.state] || AGAIN.unsure; const last = a.record && a.record.steps.length ? a.record.steps[a.record.steps.length - 1] : a.record;
  return `<div class="ck-again ${cls}"><div class="ck-frame" data-pic="${esc(last && last.picture || "")}" data-pt="${last && last.point ? last.point.join(",") : ""}"></div>
    <div><em class="ck-state ${cls}">${t}</em><p>${esc(a.saw)}</p>${a.should ? `<p class="mute">What I expected: ${esc(a.should)}</p>` : ""}<p class="faint">Tried again ${when(a.ts).replace(/^[TY]/, c => c.toLowerCase())}</p></div></div>`; };
function bigPicture(html, caption) {
  const d = document.createElement("dialog"); d.className = "ck-zoom"; d.innerHTML = `<div class="ck-frame big">${html}</div><p>${caption}</p>`;
  d.onclick = () => d.close(); d.onclose = () => d.remove(); document.body.appendChild(d); d.showModal();
}

/* save points: the project from before the AI touched it */
async function savePoints(box) {
  const D = await api("save?folder=" + encodeURIComponent(CK.folder)); if (!box.isConnected) return;
  CK.folder = D.folder || "";
  const others = D.projects.filter(p => p.exists && p.folder !== D.folder);
  box.innerHTML = `<header><h2>Save points</h2><p class="mute wide-line">A copy of your project from before the AI changes it. If it breaks or deletes something, go back.</p></header>
    ${D.folder ? `<div class="ck-proj"><div><strong>${esc(baseName(D.folder))}</strong><small class="faint">${esc(D.folder)}</small></div>
      <div class="row"><button class="primary small" id="spnow">Save now</button>${others.length ? `<select id="spother" aria-label="Another project"><option value="">Other projects</option>${others.map(p => `<option value="${esc(p.folder)}">${esc(p.name)}</option>`).join("")}</select>` : ""}<button class="ghost small" id="sppick">Choose a folder…</button></div></div>
    ${D.error ? `<p class="status bad">${esc(D.error)}</p>` : `<div class="rows"><div class="r"><div><span>Save by itself</span><small>Every ${S.savepoint_minutes || 5} minutes, when something changed. These are kept for a week.</small></div>${switchEl(D.auto, "var(--agent)", 'id="spauto" aria-label="Save by itself"')}</div>
      ${D.points.slice(0, 12).map(p => `<div class="r"><div><span>${esc(p.label || (p.auto ? "Saved by itself" : "Saved"))}</span><small>${when(p.ts)}, ${p.count} file${p.count === 1 ? "" : "s"}${p.big.length ? `, without ${p.big.length} very big one${p.big.length > 1 ? "s" : ""}` : ""}</small></div><button class="ghost small" data-back="${esc(p.id)}" data-when="${when(p.ts).replace(/^[TY]/, c => c.toLowerCase())}">Go back to this</button></div>`).join("") || `<p class="empty">No save point yet. Make one before you give your AI the next task.</p>`}</div>`}`
    : `<div class="row"><button class="ghost" id="sppick">Choose your project's folder…</button></div>`}`;
  const again = () => savePoints(box);
  const pick = $("#sppick", box); pick.onclick = async () => { const f = await window.pywebview.api.pick("folder"); if (!f) return; const r = await api("save/create", { folder: f, label: "First save point" }); if (r.error) return toastLong(r.error); CK.folder = r.point.folder; toast("Saved"); again(); };
  const other = $("#spother", box); if (other) other.onchange = () => { if (other.value) { CK.folder = other.value; again(); } };
  const now = $("#spnow", box); if (now) now.onclick = async () => { now.disabled = true; const r = await api("save/create", { folder: D.folder, label: "" }); if (r.error) toastLong(r.error); else toast(`Saved ${r.point.count} files`); again(); };
  const auto = $("#spauto", box); if (auto) auto.onchange = async () => { const r = await api("save/auto", { folder: D.folder, on: auto.checked }); if (r.error) toastLong(r.error); };
  box.querySelectorAll("[data-back]").forEach(b => b.onclick = async () => {
    const c = await api("save/compare", { folder: D.folder, id: b.dataset.back }); if (c.error) return toastLong(c.error);
    const n = c.changed.length + c.deleted.length + c.new.length; if (!n) return toast("Nothing changed since then");
    const names = (l, t) => l.length ? `${t}: ${l.slice(0, 5).join(", ")}${l.length > 5 ? ` and ${l.length - 5} more` : ""}\n` : "";
    if (!await confirmBox(`Go back to ${b.dataset.when}?`, names(c.changed, "Changed back") + names(c.deleted, "Comes back") + names(c.new, "Goes away") + "\nHow it is now is saved first, so you can undo this.", "Go back")) return;
    const r = await api("save/restore", { folder: D.folder, id: b.dataset.back, confirm: true });
    if (r.error) return toastLong(r.error);
    toastLong(r.failed.length ? `Went back, but ${r.failed.length} file${r.failed.length > 1 ? "s" : ""} couldn't be changed: ${r.failed.slice(0, 2).map(f => f.file).join(", ")}` : `Your project is as it was ${b.dataset.when}`); again();
  });
}
function toastLong(m) { toast(m); const t = $("#toast"); clearTimeout(t._h); t._h = setTimeout(() => t.classList.remove("show"), 6000); }

/* ------------------------------------------------------------------ settings */
async function settings(main) {
  const [C, O] = await Promise.all([api("config"), api("options")]);
  const sw = (key, on, title) => switchEl(on, "var(--voice)", `data-set="${key}" aria-label="${esc(title)}"`);
  const row = (key, title, sub, ctl) => `<div class="r"><div><span>${esc(title)}</span>${sub ? `<small>${esc(sub)}</small>` : ""}</div>${ctl ?? sw(key, !!C[key], title)}</div>`;
  const sel = (key, opts, val = C[key], title = key) => `<select data-set="${key}" aria-label="${esc(title)}">${opts.map(([v, t]) => `<option value="${esc(v)}" ${String(val) === String(v) ? "selected" : ""}>${esc(t)}</option>`).join("")}</select>`;
  const hk = (key, title, sub) => row(key, title, sub, `<input type="text" class="hotkey" data-hotkey="${key}" value="${esc(C[key] || "")}" aria-label="${esc(title)}" spellcheck="false">`);
  const langs = (C.languages || []).join(",");
  const voice = (S.added || []).includes("dictation");
  main.innerHTML = `<div class="page"><header><h1>Settings</h1><p class="mute">Changes apply at once.</p></header><div class="settings">
    ${voice ? `<section><h2>Talking</h2><div class="rows">
      ${row("mouse_buttons", "Mouse side buttons", "They stop doing Back and Forward while Murmur runs")}
      ${row("mouse_dictate_button", "Button that starts talking", "The other one presses Enter", sel("mouse_dictate_button", [["x1", "Rear button (near your palm)"], ["x2", "Front button"]]))}
      ${row("microphone", "Microphone", "", sel("microphone", [["", "Windows default"], ...O.microphones.map(m => [m.id, m.name])], C.microphone ?? ""))}
      ${row("languages", "Languages you speak", "Murmur listens for these", sel("languages", [["", "Any language"], ["en,ru", "English and Russian"], ["en", "English only"], ["ru", "Russian only"]], langs))}
      ${row("mic_keep_warm_seconds", "Keep the microphone ready after talking", "The next press starts instantly", sel("mic_keep_warm_seconds", [[0, "Off"], [60, "1 minute"], [300, "5 minutes"], [-1, "Always"]]))}
      ${row("sounds", "Sounds", "A soft click when Murmur starts and stops listening")}
    </div></section>
    <section><h2>Shortcuts</h2><p class="faint">Type keys joined with +, like ctrl+windows, rctrl, f9 or ctrl+space.</p><div class="rows">
      ${hk("hotkey_dictate", "Talk", "Hold to talk, or double-tap for hands-free")}
      ${hk("hotkey_command", "Edit selected text", "Hold, then say what to change")}
      ${hk("hotkey_paste_last", "Paste the last dictation again")}
      ${hk("hotkey_mode_toggle", "Switch Everyday and Prompt mode")}
    </div></section>
    <section><h2>Typing</h2><div class="rows">
      ${row("insert_method", "Put text in by", "Use typing if an app blocks paste", sel("insert_method", [["paste", "Pasting"], ["type", "Typing it"]]))}
      ${row("restore_clipboard", "Restore my clipboard after pasting")}
      ${row("add_trailing_space", "Space after each dictation", "Useful when you dictate several sentences in a row")}
      ${row("spoken_newlines", "Say “new line” for line breaks")}
      ${row("popup_when_no_textbox", "No text box selected: show the text with Copy and Insert")}
      ${row("indicator_position", "Indicator position", "", sel("indicator_position", ["bottom", "top", "left", "right", "bottom-left", "bottom-right", "top-left", "top-right"].map(p => [p, p[0].toUpperCase() + p.slice(1).replace("-", " ")])))}
      ${row("show_idle_pill", "Small marker while idle", "Click it for your last dictation")}
    </div></section>
    <section><h2>Cleanup</h2><div class="rows">
      ${row("llm_model", "Cleanup model", "The light one uses a third of the graphics memory and is a little less exact", sel("llm_model", [["murmur-editor-v3-15b", "Standard (1.7 GB)"], ["murmur-editor-s05v4-soup-taught", "Light (0.55 GB)"]]))}
      ${row("polish", "How much it rewrites", "Smart understands what you meant; Only the basics fixes punctuation and filler words", sel("polish", [["smart", "Smart"], ["light", "Only the basics"]]))}
      ${row("keep_audio", "Keep recordings of your dictations", "For playing them back in History, 7 days")}
      ${row("remove_fillers", "Remove “um” and “uh”", "Even when AI cleanup is off")}
      ${row("keep_history", "Keep a history of your dictations", "Off: nothing you say is saved, and History stays empty")}
      ${row("history_days", "Keep the text of your dictations for", "Then only the numbers stay, for your stats", sel("history_days", [[1, "1 day"], [7, "7 days"], [30, "30 days"], [90, "90 days"]]))}
    </div></section>` : ""}
    <section><h2>Memory</h2><div class="rows">
      ${row("memory_days", "Keep remembered text for", "", sel("memory_days", [[7, "7 days"], [14, "14 days"], [30, "30 days"], [90, "90 days"]]))}
      ${row("frames_days", "Keep screenshots for", "Only with Screenshots and Timeline", sel("frames_days", [[3, "3 days"], [7, "7 days"], [14, "14 days"], [30, "30 days"]]))}
      ${row("frames_max_gb", "Disk space for screenshots", "The oldest go first when it's full", sel("frames_max_gb", [[1, "1 GB"], [5, "5 GB"], [20, "20 GB"]]))}
    </div></section>
    <section><h2>Windows</h2><div class="rows">
      ${row("start_with_windows", "Start Murmur when Windows starts", "", sw("start_with_windows", O.startup, "Start with Windows"))}
    </div></section>
    ${voice ? `<section><h2>Speech recognition</h2><div class="rows">
      ${row("whisper_model", "Model", "Turbo is the best speed and accuracy; others download when chosen", sel("whisper_model", [["large-v3-turbo", "Large v3 turbo"], ["large-v3", "Large v3 (slower)"], ["distil-large-v3", "Distil large v3 (English)"], ["medium", "Medium"], ["small", "Small (lightest)"]]))}
      ${row("device", "Run it on", "", sel("device", [["auto", "Graphics card if possible"], ["cuda", "Graphics card"], ["cpu", "Processor"]]))}
    </div></section>` : ""}
    <section><h2>Your data</h2><div class="row"><button class="ghost" id="data">Open the data folder</button>
      <button class="ghost" id="setupAgain">Run the first-time setup again</button></div></section>
  </div></div>`;
  const NUM = ["memory_days", "frames_days", "mic_keep_warm_seconds", "history_days", "frames_max_gb"];
  main.querySelectorAll("[data-set]").forEach(el => el.addEventListener("change", async () => {
    const k = el.dataset.set; let v = el.type === "checkbox" ? el.checked : el.value;
    if (NUM.includes(k)) v = Number(v);
    if (k === "languages") v = v ? v.split(",") : [];
    if (k === "microphone") v = v === "" ? null : Number(v);
    const r = await api("settings", { [k]: v });
    toast(r.error ? r.error : r.reloading ? "Saved. Reloading speech recognition…" : "Saved");
  }));
  main.querySelectorAll("[data-hotkey]").forEach(el => {
    const save = async () => {
      if (el.value.trim() === (C[el.dataset.hotkey] || "")) return;
      const r = await api("settings", { [el.dataset.hotkey]: el.value.trim().toLowerCase() });
      el.classList.toggle("bad", !!r.error);
      if (r.error) toast(r.error); else { C[el.dataset.hotkey] = el.value.trim().toLowerCase(); toast("Shortcut saved"); }
    };
    el.addEventListener("change", save); el.addEventListener("keydown", e => { if (e.key === "Enter") el.blur(); });
  });
  $("#data").onclick = () => api("action", { name: "open_data" });
  $("#setupAgain").onclick = () => firstRun();
}

/* ------------------------------------------------------------------ type to Murmur (on Home) */
const convo = [];          // this window's questions and answers
function askBar() {
  if (!(S.added || []).includes("ask")) return "";
  return `<form class="askbar" id="askForm" autocomplete="off">
      <input type="text" id="askIn" placeholder="Type to Murmur: open YouTube, remind me in 10 minutes, what was that link…" aria-label="Type to Murmur">
      <button class="primary" type="submit">Ask</button></form>
    <div class="convo" id="convo" aria-live="polite">${convo.map(turnHtml).join("")}</div>`;
}
function turnHtml(t) {
  return `<div class="turn"><p class="q">${esc(t.q)}</p>${t.a == null ? `<p class="a mute">Thinking…</p>` :
    `<p class="a">${esc(t.a)}</p>${t.buttons && t.buttons.length ? `<div class="row">${t.buttons.map(b => `<button class="ghost small" data-k="${b.key}" data-i="${b.i}">${esc(b.label)}</button>`).join("")}</div>` : ""}
     ${t.seconds != null ? `<p class="faint">${t.seconds} s</p>` : ""}`}</div>`;
}
function wireAsk() {
  const f = $("#askForm"); if (!f) return;
  const box = $("#convo");
  const paint = () => { box.innerHTML = convo.slice(-6).map(turnHtml).join(""); wireButtons(); };
  const wireButtons = () => box.querySelectorAll("[data-k]").forEach(b => b.onclick = async () => {
    const r = await api("ask/button", { key: b.dataset.k, i: Number(b.dataset.i) });
    toast(r.error || r.text || "Done"); b.disabled = true; });
  wireButtons();
  f.onsubmit = async ev => {
    ev.preventDefault();
    const q = $("#askIn").value.trim(); if (!q) return;
    $("#askIn").value = "";
    const t = { q, a: null }; convo.push(t); paint();
    const r = await api("ask", { text: q });
    Object.assign(t, { a: r.text || r.error || "", buttons: r.buttons, seconds: r.seconds }); paint();
    if (r.timeline) go("timeline:" + Math.round(r.timeline));
  };
}

/* ------------------------------------------------------------------ share card: numbers only, drawn here, never uploaded */
const CARD = { period: "week", format: "post", langs: true, apps: false, link: false, data: null };
const LANG_NAMES = { en: "English", ru: "Russian", kk: "Kazakh", de: "German", fr: "French", es: "Spanish", uk: "Ukrainian", tr: "Turkish" };
const TYPING_WPM = 40;                       // average typing speed, the same baseline as "time saved"
const andList = a => a.length < 2 ? a.join("") : a.slice(0, -1).join(", ") + " and " + a[a.length - 1];
async function share(main) {
  main.innerHTML = `<div class="page wide"><header><h1>Share your ${CARD.period}</h1>
      <p class="mute">An image with your numbers only. No dictated words, no window titles. It stays on this PC until you post it.</p></header>
    <div class="share">
      <div class="card-wrap"><canvas id="card" role="img"></canvas></div>
      <div class="share-side">
        <div class="seg" role="group" aria-label="Period"><button data-period="week">This week</button><button data-period="month">This month</button></div>
        <div class="seg" role="group" aria-label="Shape"><button data-format="post">Post</button><button data-format="story">Story</button></div>
        <div class="rows">
          <div class="r"><div><span>Languages</span><small>Which languages you talked in</small></div>${switchEl(CARD.langs, "var(--voice)", 'data-opt="langs" aria-label="Show languages"')}</div>
          <div class="r"><div><span>Apps</span><small>Your top three apps, by name</small></div>${switchEl(CARD.apps, "var(--voice)", 'data-opt="apps" aria-label="Show apps"')}</div>
          <div class="r"><div><span>Link to Murmur</span><small>Its GitHub page, so people can get it</small></div>${switchEl(CARD.link, "var(--voice)", 'data-opt="link" aria-label="Show the link to Murmur"')}</div>
        </div>
        <div class="row"><button class="primary" id="copyImg">Copy image</button><button class="ghost" id="saveImg">Save image</button></div>
        <p class="faint" id="saved" hidden></p>
      </div></div></div>`;
  const paint = async () => {
    main.querySelectorAll("[data-period]").forEach(b => b.setAttribute("aria-pressed", b.dataset.period === CARD.period));
    main.querySelectorAll("[data-format]").forEach(b => b.setAttribute("aria-pressed", b.dataset.format === CARD.format));
    main.querySelector("h1").textContent = `Share your ${CARD.period}`;
    CARD.data = await api("share?period=" + CARD.period);
    drawCard($("#card"), CARD.data, CARD);
    const empty = !CARD.data.words;
    $("#copyImg").disabled = $("#saveImg").disabled = empty;
  };
  main.querySelectorAll("[data-period]").forEach(b => b.onclick = () => { CARD.period = b.dataset.period; paint(); });
  main.querySelectorAll("[data-format]").forEach(b => b.onclick = () => { CARD.format = b.dataset.format; paint(); });
  main.querySelectorAll("[data-opt]").forEach(el => el.onchange = () => { CARD[el.dataset.opt] = el.checked; drawCard($("#card"), CARD.data, CARD); });
  const png = () => $("#card").toDataURL("image/png").split(",")[1];
  $("#copyImg").onclick = async () => toast(await window.pywebview.api.copy_png(png()) ? "Copied. Paste it into any chat or post" : "Couldn't use the clipboard. Try again");
  $("#saveImg").onclick = async () => {
    const path = await window.pywebview.api.save_png(png());
    const p = $("#saved"); p.hidden = false;
    p.innerHTML = `Saved to Pictures\\Murmur. <button class="ghost small" id="showSaved">Show in folder</button>`;
    $("#showSaved").onclick = () => window.pywebview.api.show_file(path);
    toast("Image saved");
  };
  await paint();
}

function drawCard(cv, d, o) {
  const W = 1080, H = o.format === "story" ? 1920 : 1350, story = o.format === "story";
  cv.width = W; cv.height = H;
  const x = cv.getContext("2d");
  const C = { night: "#171d2e", line: "#33405f", ink: "#edf1fa", mute: "#9aa6c2", faint: "#6c7896", bar: "#5b86f0", today: "#edf1fa" };
  const F = (w, px, fam = "Display") => `${w} ${px}px "Segoe UI Variable ${fam}", "Segoe UI", sans-serif`;
  const n = v => v.toLocaleString("en-GB");
  x.fillStyle = C.night; x.fillRect(0, 0, W, H);
  const M = 84;                                                  // outer margin
  // brand: the same waveform mark as the app
  x.save(); x.translate(M, 92); x.scale(1.5, 1.5);
  x.strokeStyle = "#7aa2ff"; x.lineWidth = 2.6; x.lineJoin = x.lineCap = "round";
  x.stroke(new Path2D("M2 12h4l3-7 4 14 4-18 4 22 4-16 3 9 3-4h7")); x.restore();
  x.fillStyle = C.ink; x.font = F(600, 40); x.textBaseline = "middle"; x.fillText("Murmur", M + 76, 110);
  const days = d.days, first = new Date(days[0].date + "T12:00"), last = new Date(days[days.length - 1].date + "T12:00");
  const range = first.getMonth() === last.getMonth()
    ? `${first.getDate()}–${last.getDate()} ${last.toLocaleDateString("en-GB", { month: "long" })}`
    : `${first.toLocaleDateString("en-GB", { day: "numeric", month: "short" })} – ${last.toLocaleDateString("en-GB", { day: "numeric", month: "short" })}`;
  x.textAlign = "right"; x.fillStyle = C.mute; x.font = F(500, 30, "Text"); x.fillText(range, W - M, 110); x.textAlign = "left";
  cv.setAttribute("aria-label", `Murmur, ${range}: ${n(d.words)} words spoken, ${d.wpm} words a minute, ${d.saved_minutes} minutes saved.`);
  if (!d.words) {
    x.fillStyle = C.ink; x.font = F(600, 64); x.fillText(`No dictations this ${d.period} yet.`, M, H / 2 - 40);
    x.fillStyle = C.mute; x.font = F(400, 34, "Text"); x.fillText("Talk to Murmur a little, then come back.", M, H / 2 + 40);
    return;
  }
  // hero
  let y = story ? 420 : 330;
  x.textBaseline = "alphabetic"; x.fillStyle = C.ink;
  let hero = story ? 230 : 200;                                  // shrink very big numbers to fit
  do { x.font = F(600, hero); hero -= 10; } while (x.measureText(n(d.words)).width > W - 2 * M && hero > 80);
  x.fillText(n(d.words), M - 8, y);
  y += 72; x.fillStyle = C.mute; x.font = F(400, 44, "Text");
  x.fillText(`words I said instead of typing this ${d.period}`, M, y);
  const extra = [];
  const langs = Object.keys(d.languages || {});
  if (o.langs && langs.length) extra.push("in " + andList(langs.map(l => LANG_NAMES[l] || l.toUpperCase())));
  if (o.apps && d.apps.length) extra.push("mostly in " + andList(d.apps.map(appName)));
  x.font = F(400, 36, "Text"); x.fillStyle = C.faint;
  const lines = x.measureText(extra.join(", ")).width <= W - 2 * M ? [extra.join(", ")] : extra;   // too long: one per line
  lines.forEach(t => { y += 52; x.fillText(t, M, y, W - 2 * M); });
  // figures
  const figs = [];
  if (d.wpm) figs.push([String(d.wpm), "words a minute when I talk"]);
  if (d.wpm > TYPING_WPM) figs.push([`${(d.wpm / TYPING_WPM).toFixed(1)}×`, `faster than typing (${TYPING_WPM} wpm)`]);
  if (d.saved_minutes) figs.push([d.saved_minutes >= 120 ? `${(d.saved_minutes / 60).toFixed(1)} h` : `${d.saved_minutes} min`, "of typing saved"]);
  if (d.streak > 1) figs.push([`${d.streak} days`, "in a row"]);
  // waveform: one capsule per day, length = words that day (the app's own Home chart)
  const rowH = story ? 180 : 150, rows = Math.ceil(Math.min(4, figs.length) / 2);
  const fy = H - (story ? 270 : 230) - (rows - 1) * rowH;              // first row of figures
  const top = y + (story ? 140 : 96), ht = Math.max(160, Math.min(story ? 640 : 340, fy - 150 - top)), mid = top + ht / 2;
  const slot = (W - 2 * M) / days.length, bw = Math.min(days.length > 10 ? 18 : 64, slot * 0.62);
  const max = Math.max(1, ...days.map(v => v.words)), peak = days.findIndex(v => v.words === max);
  x.strokeStyle = C.line; x.setLineDash([6, 8]); x.lineWidth = 2;
  x.beginPath(); x.moveTo(M, mid); x.lineTo(W - M, mid); x.stroke(); x.setLineDash([]);
  days.forEach((v, i) => {
    const cx = M + slot * i + slot / 2, h = Math.max(bw * 0.35, v.words / max * ht);
    x.fillStyle = i === days.length - 1 ? C.today : v.words ? C.bar : C.line;
    x.beginPath(); x.roundRect(cx - bw / 2, mid - h / 2, bw, h, bw / 2); x.fill();
  });
  // labels: the peak's number, and the days under the chart
  const pcx = M + slot * peak + slot / 2, ph = Math.max(bw * 0.35, ht);
  x.fillStyle = C.ink; x.font = F(600, 30, "Text"); x.textAlign = peak === 0 ? "left" : peak === days.length - 1 ? "right" : "center";
  x.fillText(`${n(max)} words`, peak === 0 ? pcx - bw / 2 : peak === days.length - 1 ? pcx + bw / 2 : pcx, mid - ph / 2 - 22);
  x.font = F(500, 26, "Text"); x.fillStyle = C.faint;
  days.forEach((v, i) => {
    const end = days.length - 1, weekly = (end - i) % 7 === 0 && i > 3;     // every 7 days back from today, clear of the first label
    const show = days.length <= 10 || i === 0 || i === end || weekly;
    if (!show) return;
    const lbl = i === days.length - 1 ? "Today" : days.length <= 10 ? v.day : new Date(v.date + "T12:00").getDate();
    x.textAlign = days.length > 10 && i === 0 ? "left" : days.length > 10 && i === days.length - 1 ? "right" : "center";
    const cx = M + slot * i + slot / 2;
    x.fillText(lbl, x.textAlign === "left" ? cx - bw / 2 : x.textAlign === "right" ? cx + bw / 2 : cx, top + ht + 56);
  });
  x.textAlign = "left";
  const colW = (W - 2 * M) / 2;
  figs.slice(0, 4).forEach(([big, small], i) => {
    const fx = M + (i % 2) * colW, yy = fy + Math.floor(i / 2) * rowH;
    x.fillStyle = C.ink; x.font = F(600, 76); x.fillText(big, fx, yy);
    x.fillStyle = C.mute; x.font = F(400, 30, "Text"); x.fillText(small, fx, yy + 48);
  });
  // footer
  x.strokeStyle = C.line; x.lineWidth = 2; x.beginPath(); x.moveTo(M, H - 150); x.lineTo(W - M, H - 150); x.stroke();
  x.fillStyle = C.mute; x.font = F(400, 30, "Text");
  x.fillText("Murmur turns speech into text on my own PC. Nothing leaves it.", M, H - 92);
  if (o.link) { x.fillStyle = C.ink; x.font = F(600, 30, "Text"); x.fillText("github.com/AmireNuradil/murmur", M, H - 48); }
}

/* ------------------------------------------------------------------ first run */
async function firstRun() {
  M = await api("modules");
  const rec = M.recommended;
  let step = 0, choice = "recommended", chosenLang = (S.languages || []).join(",") || "en,ru";
  const custom = new Set(rec.modules);
  const el = document.createElement("div"); el.className = "setup"; document.body.appendChild(el);
  const name = id => M.modules.find(m => m.id === id).name;
  const voice = () => (S.added || []).includes("dictation") || (S.installing || []).includes("whisper") && custom.has("dictation") && choice !== "empty";
  const steps = () => [build, ...(voice() ? [languages, tryIt] : []), done];
  function build() {
    const size = downloadSize(rec.modules);
    return `<h1>Build your Murmur.</h1>
      <p class="mute">Murmur starts empty. You decide what it does; everything runs on this PC.</p>
      <div class="choice" id="choice">
        <button data-v="recommended" aria-pressed="${choice === "recommended"}"><strong>Recommended</strong>
          <span class="faint">${esc(rec.modules.map(name).join(", "))}${size ? `. Downloads ${size.toFixed(1)} GB` : ""}</span></button>
        <button data-v="custom" aria-pressed="${choice === "custom"}"><strong>Choose myself</strong><span class="faint">Pick each module now</span></button>
        <button data-v="empty" aria-pressed="${choice === "empty"}"><strong>Start empty</strong><span class="faint">Nothing runs. Add modules later in Modules</span></button>
      </div>
      ${choice === "custom" ? `<div class="pillars">${M.pillars.map(p => `<section class="pillar" style="--c:${PILLAR_COLOR[p.id]}"><header><h2>${esc(p.name)}</h2></header>
        ${M.modules.filter(m => m.pillar === p.id).map(m => `<div class="r"><div><span>${esc(m.name)}</span>${m.privacy === "screenshots" ? `<small>Keeps screenshots</small>` : m.privacy === "audio" ? `<small>Includes others in calls</small>` : ""}</div>
          ${switchEl(custom.has(m.id), PILLAR_COLOR[m.pillar], `data-pick="${m.id}" aria-label="${esc(m.name)}"`)}</div>`).join("")}</section>`).join("")}</div>` : ""}
      <p class="faint">${esc(rec.why)}</p>`;
  }
  function languages() {
    return `<h1>Which languages do you speak?</h1><p class="mute">Murmur listens for these.</p>
      <div class="choice" id="lang">${[["en,ru", "English and Russian", "Switches by itself"], ["en", "English", ""], ["ru", "Русский", ""]]
        .map(([v, t, s]) => `<button data-v="${v}" aria-pressed="${v === chosenLang}"><strong>${t}</strong><span class="faint">${s}</span></button>`).join("")}</div>`;
  }
  function tryIt() {
    return `<h1>Try it. Say anything.</h1>
      <p class="mute">Click the microphone, talk for a few seconds (try “um so let's meet at 2, actually 3”), then click again.</p>
      <button class="mic" id="mic" aria-label="Start talking"><svg viewBox="0 0 24 24"><path d="M12 15a3 3 0 0 0 3-3V6a3 3 0 1 0-6 0v6a3 3 0 0 0 3 3Zm5-3a5 5 0 0 1-10 0H5a7 7 0 0 0 6 6.9V21h2v-2.1A7 7 0 0 0 19 12h-2Z"/></svg></button>
      <div class="heard" id="heard"><p class="faint">What you said, and what Murmur would type, appear here.</p></div>`;
  }
  function done() {
    if (!voice()) return `<h1>Your Murmur is ready, and empty.</h1>
      <p class="mute">Nothing runs until you add it. Open Modules to add dictation, memory or the agent whenever you want.</p>`;
    return `<h1>You're ready.</h1>
      <div class="rows">
        <div class="r"><div><span>Mouse rear side button</span><small>Click to start talking, click again to insert</small></div></div>
        <div class="r"><div><span>Hold <kbd>Ctrl</kbd> + <kbd>Win</kbd></span><small>Talk while holding, let go to insert</small></div></div>
        ${custom.has("ask") || choice === "recommended" ? `<div class="r"><div><span>Start with “Murmur, …”</span><small>Ask a question, open something, set a timer</small></div></div>` : ""}
        <div class="r"><div><span><kbd>Ctrl</kbd> + <kbd>Alt</kbd> + <kbd>M</kbd></span><small>Switch between Everyday and Prompt mode</small></div></div>
      </div>`;
  }
  const render = () => {
    const list = steps(), cur = list[step];
    el.innerHTML = `<div class="setup-in"><div class="steps" aria-label="Step ${step + 1} of ${list.length}">${list.map((_, i) => `<i class="${i <= step ? "done" : ""}"></i>`).join("")}</div>
      ${cur()}
      <div class="row end">${step > 0 ? `<button class="ghost" id="back">Back</button>` : ""}<button class="primary" id="next">${cur === done ? "Start using Murmur" : "Continue"}</button></div></div>`;
    $("#back", el) && ($("#back", el).onclick = () => { step--; render(); });
    $("#next", el).onclick = next;
    el.querySelectorAll("#choice button").forEach(b => b.onclick = () => { choice = b.dataset.v; render(); });
    el.querySelectorAll("#lang button").forEach(b => b.onclick = () => { chosenLang = b.dataset.v; render(); });
    el.querySelectorAll("[data-pick]").forEach(inp => inp.addEventListener("change", () => {
      const m = M.modules.find(x => x.id === inp.dataset.pick);
      if (inp.checked) [m.id, ...m.requires].forEach(id => custom.add(id)); else [m.id, ...m.needed_by].forEach(id => custom.delete(id));
      render();
    }));
    if (cur === tryIt) wireMic();
  };
  async function next() {
    const cur = steps()[step];
    if (cur === build) {
      const mids = choice === "recommended" ? rec.modules : choice === "custom" ? [...custom] : [];
      if (mids.includes("timeline") && !await confirmBox("Keep screenshots?", "Screenshots and Timeline keeps a screenshot whenever your screen changes, on this PC only, encrypted, for 7 days. You can remove it any time.", "Keep screenshots")) return;
      if (mids.includes("audio") && !await confirmBox("Remember what is said?", "Audio memory turns speech in videos, lessons and calls into text (never your microphone, never the audio). Other people in a call are included: tell them, and follow your school's or company's rules.", "Add it")) return;
      const r = await api("setup", { choice, modules: mids });
      if (r.installing.length) watchInstalls();
      await refreshState();
      if (mids.includes("dictation")) S.added = [...new Set([...(S.added || []), "dictation"])];
    }
    if (cur === languages) await api("config", { languages: chosenLang.split(",") });
    if (cur === done) { await api("action", { name: "first_run_done" }); el.remove(); go("home"); return; }
    step++; render();
  }
  function wireMic() {
    const mic = $("#mic", el), heard = $("#heard", el); let recording = false, timer;
    if ((S.installing || []).includes("whisper")) {        // first start: speech recognition is still downloading
      mic.disabled = true;
      heard.innerHTML = `<p class="mute">Getting speech recognition ready (one time)…</p>${progress({ id: "whisper", done: 0, total: 1.6e9, step: "Starting" })}`;
      const t = setInterval(async () => {
        if (!el.isConnected) return clearInterval(t);
        let r; try { r = await api("install/status"); } catch (e) { return; }
        const j = r.jobs.whisper;
        if (j && j.state === "running") { const p = heard.querySelector("[data-job]"); if (p) p.outerHTML = progress(j); return; }
        clearInterval(t);
        S.installing = (S.installing || []).filter(x => x !== "whisper");
        if (j && j.state === "error") { heard.innerHTML = `<p>Speech recognition didn't download: ${esc(j.error)} Continue, and add Dictation again later in Modules.</p>`; return; }
        render();
      }, 800);
      return;
    }
    mic.onclick = async () => {
      if (!recording) {
        const r = await api("try/start", {}); if (r.error) return toast(r.error);
        recording = true; mic.classList.add("live"); mic.setAttribute("aria-label", "Stop talking");
        heard.innerHTML = `<p class="mute">Listening… click the microphone again when you're done.</p>`;
        timer = setInterval(async () => { const l = await api("level"); mic.style.setProperty("--lv", Math.min(1, l.level * 12)); }, 120);
      } else {
        recording = false; clearInterval(timer); mic.classList.remove("live"); mic.setAttribute("aria-label", "Start talking");
        heard.innerHTML = `<p class="mute">Turning it into text…</p>`;
        const r = await api("try/stop", {});
        if (r.error || !r.raw) { heard.innerHTML = `<p>${esc(r.error || "Murmur didn't hear anything. Check that the right microphone is the Windows default, then try again.")}</p>`; return; }
        const d = wordDiff(r.raw, r.text);
        heard.innerHTML = `<div><p class="label">You said</p><p class="said">${d.said}</p></div>
          <div><p class="label">Murmur types</p><p class="typed">${d.typed}</p></div><p class="faint">${r.duration} s of speech, ready in ${r.seconds} s.</p>`;
      }
    };
  }
  render();
}

/* ------------------------------------------------------------------ start */
window.addEventListener("pywebviewready", async () => {
  document.querySelectorAll("#nav button").forEach(b => b.onclick = () => go(b.dataset.page));
  $("#modeBtn").onclick = async () => { await api("action", { name: "mode" }); setTimeout(refreshState, 300); };
  $("#listenBtn").onclick = async () => { await api("action", { name: "pause" }); await refreshState(); if (page === "home") go("home"); };
  $("#startBtn").onclick = async () => { $("#startBtn").textContent = "Starting…"; const ok = await window.pywebview.api.start_murmur(); $("#startBtn").textContent = "Start Murmur"; if (ok) boot(); };
  boot();
});
async function boot() {
  try {
    await refreshState();
    const start = await window.pywebview.api.start_page();
    go(start || "home");
    if (!S.first_run_done) firstRun();
  } catch (e) { /* offline screen is showing */ }
  setInterval(() => refreshState().catch(() => {}), 5000);
  setInterval(async () => {                 // the tray or a voice command asked this open window for a page
    try { const r = await api("nav"); if (r.page) go(r.page); } catch (e) { /* offline */ }
  }, 1000);
}
