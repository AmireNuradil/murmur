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
  "code.exe": "VS Code", "claude.exe": "Claude", "winword.exe": "Word", "discord.exe": "Discord", "murmur": "Murmur" }[a] ||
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
  $("#editionLbl").textContent = S.edition === "full" ? "Murmur Full" : "Murmur Light";
}
function go(p) {
  page = p;
  document.querySelectorAll("#nav button").forEach(b => b.setAttribute("aria-current", b.dataset.page === p ? "page" : "false"));
  const main = $("#main"); main.innerHTML = ""; main.scrollTop = 0;
  ({ home, modules, history, memory, agent, settings }[p] || home)(main).catch(e => { if (e.message !== "offline") main.innerHTML = `<p class="empty">Couldn't load this page: ${esc(e.message)}</p>`; });
}

/* ------------------------------------------------------------------ home */
async function home(main) {
  await refreshState();
  const st = S.stats, week = S.week, max = Math.max(1, ...week.map(d => d.words));
  const total = week.reduce((a, d) => a + d.words, 0);
  const hk = S.hotkeys.hotkey_dictate.replace("windows", "Win").replace("ctrl", "Ctrl").replace(/\+/g, " + ");
  const greet = (() => { const h = new Date().getHours(); return h < 5 ? "Late night" : h < 12 ? "Good morning" : h < 18 ? "Good afternoon" : "Good evening"; })();
  main.innerHTML = `<div class="page">
    <div class="hello"><h1>${greet}.</h1>
      <p class="mute">${S.paused ? "Murmur is paused. Press Listening in the corner to turn it back on." :
        `Press the mouse side button or hold <kbd>${esc(hk)}</kbd>, talk, and the text appears where your cursor is.`}</p></div>
    <div class="wave" role="img" aria-label="Words dictated per day this week">${week.map((d, i) => `
      <div class="bar ${i === 6 ? "today" : ""}" tabindex="0"><em>${d.words.toLocaleString()} words</em>
        <i style="height:${Math.max(3, Math.round(d.words / max * 100))}%"></i><b>${i === 6 ? "Today" : d.day}</b></div>`).join("")}</div>
    <div class="figures">
      <div><strong>${total.toLocaleString()}</strong><span>words this week</span></div>
      <div><strong>${st.words.toLocaleString()}</strong><span>words since you started</span></div>
      <div><strong>${st.wpm || "–"}</strong><span>words a minute when you talk</span></div>
      <div><strong>${st.saved_minutes} min</strong><span>saved compared with typing</span></div>
    </div>
    <div class="say">
      <section style="--c:var(--voice)"><h3>Talk instead of typing</h3>
        <p><q>so um let's meet at 2, actually 3</q> becomes “So let's meet at 3.”</p>
        <p>Say <q>new line</q>, <q>scratch that</q>, or end with <q>press enter</q> to send.</p></section>
      <section style="--c:var(--memory)"><h3>Find what you saw</h3>
        <p><q>Murmur, what was that link I saw this morning?</q></p>
        <p><q>Murmur, what was I doing at 3 pm?</q> opens the Timeline there.</p></section>
      <section style="--c:var(--agent)"><h3>Let it do things</h3>
        <p><q>Murmur, open YouTube and set a timer for 10 minutes</q></p>
        <p><q>Murmur, when I say study mode, open Notion</q> teaches a skill.</p></section>
    </div></div>`;
}

/* ------------------------------------------------------------------ modules */
async function modules(main) {
  main.innerHTML = `<div class="page"><header><h1>Modules</h1><p class="mute">Turn on what you want Murmur to do. Everything runs on this PC.</p></header><p class="empty">Checking this PC…</p></div>`;
  const M = await api("modules");
  const hw = M.hardware, rec = M.recommended;
  const by = id => M.modules.find(m => m.id === id);
  const card = m => {
    const c = PILLAR_COLOR[m.pillar];
    const off = m.requires.filter(r => !by(r).on).map(r => by(r).name);
    return `<article class="mod ${m.on ? "on" : ""}" style="--c:${c}" data-id="${m.id}">
      <div class="top"><h3>${esc(m.name)}</h3>${m.core ? `<span class="tag">Always on</span>` :
        switchEl(m.on, c, `aria-label="${esc(m.name)}" data-mod="${m.id}"`)}</div>
      <p class="does">${esc(m.does)}</p>
      ${m.privacy === "screenshots" ? `<p><span class="tag warn">Keeps screenshots</span></p>` : ""}
      ${m.privacy === "audio" ? `<p><span class="tag warn">Includes other people in calls</span></p>` : ""}
      ${m.missing.length ? `<p class="need">Needs ${m.missing.map(x => `${esc(x.name)} (${x.size_gb} GB)`).join(", ")}</p>` : ""}
      ${off.length && !m.on ? `<p class="faint">Turns on ${esc(off.join(" and "))} too.</p>` : ""}
      <details><summary>What it costs and keeps</summary>
        ${m.examples.map(e => `<p class="ex">${esc(e)}</p>`).join("")}
        <dl><dt>Costs</dt><dd>${esc(m.cost)}</dd><dt>Keeps</dt><dd>${esc(m.keeps)}</dd></dl></details>
    </article>`;
  };
  main.innerHTML = `<div class="page"><header><h1>Modules</h1>
      <p class="mute">Turn on what you want Murmur to do. Everything runs on this PC; nothing is sent anywhere.</p></header>
    <div class="hw"><strong>${esc(hw.gpu || "No NVIDIA graphics card")}</strong>
      <span>${hw.vram_gb ? hw.vram_gb + " GB graphics memory, " : ""}${hw.ram_gb} GB memory, ${hw.disk_free_gb} GB free disk</span>
      <span class="faint">${esc(rec.why)}</span></div>
    <div class="pillars">${M.pillars.map(p => `<section class="pillar" style="--c:${PILLAR_COLOR[p.id]}">
      <header><h2>${esc(p.name)}</h2><p class="mute">${esc(p.line)}</p></header>
      ${M.modules.filter(m => m.pillar === p.id).map(card).join("")}</section>`).join("")}</div></div>`;
  main.querySelectorAll("input[data-mod]").forEach(inp => inp.addEventListener("change", async () => {
    const m = by(inp.dataset.mod), on = inp.checked;
    if (on && m.privacy === "screenshots" && !await confirmBox("Keep screenshots?",
      "Murmur will keep a screenshot whenever your screen changes (about every 5 s while you work, slower for videos) and read its text.\n\nThey stay on this PC, encrypted for your Windows account, for 7 days or up to 5 GB. Password managers, private windows, sign-in pages and full-screen games are skipped. You can delete any hour from the Timeline.", "Keep screenshots")) { inp.checked = false; return; }
    if (on && m.privacy === "audio" && !await confirmBox("Remember what is said?",
      "Murmur will turn speech in videos, lessons and calls playing on this PC into text. It never uses your microphone and never keeps the audio.\n\n" + m.warning, "Turn on")) { inp.checked = false; return; }
    await api("module", { id: m.id, on });
    toast(on ? `${m.name} is on` : `${m.name} is off`);
    go("modules");
  }));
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
    b.innerHTML = `<small>${when(e.ts)}, ${esc(appName(e.app))}${e.style === "ask" ? ", asked Murmur" : ""}</small><span>${esc(e.text || e.raw || "(nothing heard)")}</span>`;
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

/* ------------------------------------------------------------------ memory */
async function memory(main) {
  const M = await api("memory");
  const st = M.stats, paused = M.paused_until * 1000 > Date.now();
  main.innerHTML = `<div class="page"><header><h1>Memory</h1>
      <p class="mute">${M.on ? `${st.entries.toLocaleString()} moments of text${st.frames ? ` and ${st.frames.toLocaleString()} screenshots` : ""}, ${st.mb} MB on this PC.` :
        "Screen memory is off. Turn it on in Modules to search what you saw."}${paused ? " Paused for now." : ""}</p></header>
    <div class="row" style="margin-bottom:18px">
      <button class="primary" id="tl">Open the Timeline</button>
      <button class="ghost" id="pause">${paused ? "Resume" : "Pause for 1 hour"}</button>
      <button class="ghost danger" id="forget">Delete everything</button></div>
    <input type="search" id="mq" placeholder="Search everything you saw and heard (names, words, links)">
    <div class="hits" id="hits"></div></div>`;
  $("#tl").onclick = () => api("timeline", {});
  $("#pause").onclick = async () => { await api("memory/pause", { minutes: paused ? 0 : 60 }); toast(paused ? "Memory resumed" : "Paused for 1 hour"); go("memory"); };
  $("#forget").onclick = async () => {
    if (!await confirmBox("Delete all memory?", "All remembered text and screenshots are deleted from this PC. This can't be undone.", "Delete everything")) return;
    await api("memory/forget", { confirm: true }); toast("Memory deleted"); go("memory");
  };
  const box = $("#hits");
  $("#mq").addEventListener("keydown", async ev => {
    if (ev.key !== "Enter") return;
    const q = ev.target.value.trim(); if (!q) return;
    const r = await api("memory/search?q=" + encodeURIComponent(q));
    const seen = []; const hits = r.hits.filter(h => { const k = h.app + h.title + Math.round(h.ts / 300); if (seen.includes(k)) return false; seen.push(k); return true; });
    box.innerHTML = hits.length ? "" : `<p class="empty">Nothing found for “${esc(q)}”.</p>`;
    hits.slice(0, 50).forEach(h => {
      const b = document.createElement("button"); b.className = "hit"; b.style.textAlign = "left";
      const snip = esc(h.snippet).replace(/\[/g, "<mark>").replace(/\]/g, "</mark>");
      b.innerHTML = `<small>${when(h.ts)}, ${esc(appName(h.app))}${h.title && h.title.toLowerCase() !== appName(h.app).toLowerCase() ? ", " + esc(h.title) : ""}</small><span>${snip}</span>`;
      b.title = "Open this moment in the Timeline"; b.onclick = () => api("timeline", { at: h.ts });
      box.appendChild(b);
    });
  });
  $("#mq").focus();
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

/* ------------------------------------------------------------------ settings */
async function settings(main) {
  const C = await api("config");
  const L = await api("learn");
  const row = (key, title, sub, kind = "bool", opts = null) => {
    let ctl;
    if (kind === "bool") ctl = switchEl(!!C[key], "var(--voice)", `data-key="${key}" aria-label="${esc(title)}"`);
    else ctl = `<select data-key="${key}" aria-label="${esc(title)}">${opts.map(([v, t]) => `<option value="${esc(v)}" ${String(C[key]) === String(v) ? "selected" : ""}>${esc(t)}</option>`).join("")}</select>`;
    return `<div class="r"><div><span>${esc(title)}</span>${sub ? `<small>${esc(sub)}</small>` : ""}</div>${ctl}</div>`;
  };
  const langs = (C.languages || []).join(",");
  main.innerHTML = `<div class="page"><header><h1>Settings</h1></header><div class="settings">
    <section><h2>Talking</h2><div class="rows">
      ${row("mouse_buttons", "Mouse side buttons", "Rear button starts and stops talking, front button presses Enter")}
      <div class="r"><div><span>Languages you speak</span><small>Murmur listens for these</small></div>
        <select id="langs"><option value="">Any language</option><option value="en,ru" ${langs === "en,ru" ? "selected" : ""}>English and Russian</option>
        <option value="en" ${langs === "en" ? "selected" : ""}>English only</option><option value="ru" ${langs === "ru" ? "selected" : ""}>Russian only</option></select></div>
      ${row("sounds", "Sounds", "A soft click when Murmur starts and stops listening")}
      ${row("add_trailing_space", "Space after each dictation", "Useful when you dictate several sentences in a row")}
      ${row("indicator_position", "Indicator position", "", "select", ["bottom", "top", "left", "right", "bottom-left", "bottom-right", "top-left", "top-right"].map(p => [p, p[0].toUpperCase() + p.slice(1).replace("-", " ")]))}
    </div></section>
    <section><h2>Cleanup</h2><div class="rows">
      ${row("llm_model", "Cleanup model", "The light one uses a third of the graphics memory and is a little less exact", "select",
        [["murmur-editor-v3-15b", "Standard (1.7 GB)"], ["murmur-editor-s05v4-soup-taught", "Light (0.55 GB)"]])}
      ${row("polish", "How much it rewrites", "Smart understands what you meant; Only the basics fixes punctuation and filler words", "select", [["smart", "Smart"], ["light", "Only the basics"]])}
    </div></section>
    <section><h2>Memory</h2><div class="rows">
      ${row("memory_days", "Keep remembered text for", "", "select", [[7, "7 days"], [14, "14 days"], [30, "30 days"], [90, "90 days"]])}
      ${row("frames_days", "Keep screenshots for", "Only when Screenshots and Timeline is on", "select", [[3, "3 days"], [7, "7 days"], [14, "14 days"], [30, "30 days"]])}
      ${row("keep_audio", "Keep recordings of your dictations", "For playing them back in History, 7 days")}
    </div></section>
    ${L.words.length ? `<section><h2>Words you say often</h2><p class="faint">Add them to your dictionary so they're always spelled right.</p>
      <div class="row">${L.words.map(w => `<button class="ghost" data-add="${esc(w)}">Add ${esc(w)}</button>`).join("")}</div></section>` : ""}
    <section><h2>Dictionary</h2><p class="faint">Names and terms, one per line. They help both hearing and spelling.</p>
      <textarea id="dict" style="min-height:140px">${esc((C.dictionary || []).join("\n"))}</textarea>
      <div class="row end"><button class="primary" id="saveDict">Save dictionary</button></div></section>
    <section><h2>Your data</h2><div class="row"><button class="ghost" id="data">Open the data folder</button>
      <button class="ghost" id="setupAgain">Run the first-time setup again</button></div></section>
  </div></div>`;
  main.querySelectorAll("[data-key]").forEach(el => el.addEventListener("change", async () => {
    let v = el.type === "checkbox" ? el.checked : el.value;
    if (["memory_days", "frames_days"].includes(el.dataset.key)) v = Number(v);
    await api("config", { [el.dataset.key]: v }); toast("Saved");
  }));
  $("#langs").onchange = async e => { await api("config", { languages: e.target.value ? e.target.value.split(",") : [] }); toast("Saved"); };
  $("#saveDict").onclick = async () => { await api("config", { dictionary: [...new Set($("#dict").value.split("\n").map(s => s.trim()).filter(Boolean))] }); toast("Dictionary saved"); };
  main.querySelectorAll("[data-add]").forEach(b => b.onclick = async () => {
    await api("config", { dictionary: [...new Set([...(C.dictionary || []), b.dataset.add])] }); toast(`Added ${b.dataset.add}`); go("settings"); });
  $("#data").onclick = () => api("action", { name: "open_data" });
  $("#setupAgain").onclick = () => firstRun();
}

/* switching a module on also switches on what it needs; off also switches off what needs it */
function linkSwitches(root, M, inp) {
  const box = id => root.querySelector(`[data-pick="${id}"]`);
  const mod = M.modules.find(m => m.id === inp.dataset.pick);
  if (inp.checked) mod.requires.forEach(r => { const b = box(r); if (b) b.checked = true; });
  else M.modules.filter(m => m.requires.includes(mod.id)).forEach(m => { const b = box(m.id); if (b) b.checked = false; });
}

/* ------------------------------------------------------------------ first run */
async function firstRun() {
  const M = await api("modules");
  const rec = new Set(M.recommended.modules);
  let step = 0, chosenLang = (S.languages || []).join(",") || "en,ru";
  const el = document.createElement("div"); el.className = "setup"; document.body.appendChild(el);
  const steps = [
    () => `<h1>Murmur types what you say, in any app, on this PC only.</h1>
      <p class="mute">Which languages do you speak? Murmur listens for these.</p>
      <div class="choice" id="lang">${[["en,ru", "English and Russian", "Switches by itself"], ["en", "English", ""], ["ru", "Русский", ""]]
        .map(([v, t, s]) => `<button data-v="${v}" aria-pressed="${v === chosenLang}"><strong>${t}</strong><span class="faint">${s}</span></button>`).join("")}</div>`,
    () => `<h1>Try it. Say anything.</h1>
      <p class="mute">Click the microphone, talk for a few seconds (try “um so let's meet at 2, actually 3”), then click again.</p>
      <button class="mic" id="mic" aria-label="Start talking"><svg viewBox="0 0 24 24"><path d="M12 15a3 3 0 0 0 3-3V6a3 3 0 1 0-6 0v6a3 3 0 0 0 3 3Zm5-3a5 5 0 0 1-10 0H5a7 7 0 0 0 6 6.9V21h2v-2.1A7 7 0 0 0 19 12h-2Z"/></svg></button>
      <div class="heard" id="heard"><p class="faint">What you said, and what Murmur would type, appear here.</p></div>`,
    () => `<h1>Choose what Murmur does.</h1><p class="mute">${esc(M.recommended.why)} You can change this any time in Modules.</p>
      <div class="pillars">${M.pillars.map(p => `<section class="pillar" style="--c:${PILLAR_COLOR[p.id]}"><header><h2>${esc(p.name)}</h2><p class="mute">${esc(p.line)}</p></header>
        ${M.modules.filter(m => m.pillar === p.id).map(m => `<div class="r"><div><span>${esc(m.name)}</span>${m.privacy === "screenshots" ? `<small>Keeps screenshots</small>` : m.privacy === "audio" ? `<small>Includes others in calls</small>` : ""}</div>
          ${m.core ? `<span class="tag">Always on</span>` : switchEl(m.on || rec.has(m.id), PILLAR_COLOR[m.pillar], `data-pick="${m.id}" aria-label="${esc(m.name)}"`)}</div>`).join("")}</section>`).join("")}</div>`,
    () => `<h1>You're ready.</h1>
      <div class="rows">
        <div class="r"><div><span>Mouse rear side button</span><small>Click to start talking, click again to insert</small></div></div>
        <div class="r"><div><span>Hold <kbd>Ctrl</kbd> + <kbd>Win</kbd></span><small>Talk while holding, let go to insert</small></div></div>
        <div class="r"><div><span>Start with “Murmur, …”</span><small>Ask a question, open something, set a timer</small></div></div>
        <div class="r"><div><span><kbd>Ctrl</kbd> + <kbd>Alt</kbd> + <kbd>M</kbd></span><small>Switch between Everyday and Prompt mode</small></div></div>
      </div>`,
  ];
  const render = () => {
    el.innerHTML = `<div class="setup-in"><div class="steps" aria-label="Step ${step + 1} of 4">${steps.map((_, i) => `<i class="${i <= step ? "done" : ""}"></i>`).join("")}</div>
      ${steps[step]()}
      <div class="row end">${step > 0 ? `<button class="ghost" id="back">Back</button>` : ""}<button class="primary" id="next">${step === 3 ? "Start using Murmur" : "Continue"}</button></div></div>`;
    $("#back", el) && ($("#back", el).onclick = () => { step--; render(); });
    $("#next", el).onclick = next;
    if (step === 0) el.querySelectorAll("#lang button").forEach(b => b.onclick = () => { chosenLang = b.dataset.v; render(); });
    if (step === 1) wireMic();
    if (step === 2) el.querySelectorAll("[data-pick]").forEach(inp => inp.addEventListener("change", () => linkSwitches(el, M, inp)));
  };
  async function next() {
    if (step === 0) await api("config", { languages: chosenLang.split(",") });
    if (step === 2) {
      const picks = [...el.querySelectorAll("[data-pick]")];
      const shots = picks.find(p => p.dataset.pick === "timeline" && p.checked && !M.modules.find(m => m.id === "timeline").on);
      if (shots && !await confirmBox("Keep screenshots?", "Screenshots and Timeline keeps a screenshot whenever your screen changes, on this PC only, for 7 days. You can turn it off any time.", "Keep screenshots")) return;
      for (const p of picks) await api("module", { id: p.dataset.pick, on: p.checked });
    }
    if (step === 3) { await api("action", { name: "first_run_done" }); el.remove(); go("home"); return; }
    step++; render();
  }
  function wireMic() {
    const mic = $("#mic", el), heard = $("#heard", el); let rec = false, timer;
    mic.onclick = async () => {
      if (!rec) {
        const r = await api("try/start", {}); if (r.error) return toast(r.error);
        rec = true; mic.classList.add("live"); mic.setAttribute("aria-label", "Stop talking");
        heard.innerHTML = `<p class="mute">Listening… click the microphone again when you're done.</p>`;
        timer = setInterval(async () => { const l = await api("level"); mic.style.setProperty("--lv", Math.min(1, l.level * 12)); }, 120);
      } else {
        rec = false; clearInterval(timer); mic.classList.remove("live"); mic.setAttribute("aria-label", "Start talking");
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
}
