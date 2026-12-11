// Dread Fox in the browser: the desktop app's pages, like for like, served by dreadfox/web.py.
const $ = s => document.querySelector(s);
const esc = s => String(s ?? "").replace(/[&<>"']/g, c => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
const usd = (v, d=0) => v == null ? "–" : (v < 0 ? "-$" : "$") + Math.abs(v).toLocaleString(undefined, {minimumFractionDigits:d, maximumFractionDigits:d});
const pct = (v, d=2) => v == null ? "–" : (v > 0 ? "+" : "") + (+v).toFixed(d) + "%";
const num = (v, d=2) => v == null ? "–" : (+v).toFixed(d);
const cls = v => v == null ? "" : v >= 0 ? "good" : "bad";
const when = t => t ? String(t).replace("T", " ").slice(0, 16) : "–";
const q = s => `'${esc(String(s).replace(/\\/g, "\\\\").replace(/'/g, "\\'"))}'`;   // a JS string inside an onclick

// ======================= skins (DreadFox / Swifty), chosen on the first start =======================
// The server puts the chosen skin's word list in the page (window.SKIN). Every text the page shows is said in that
// skin's words as it appears; inputs, text the user types and anything marked .noskin stay as they are.
const SK = window.SKIN || {id: "dreadfox", chosen: true, words: [], skins: []};
const skinRx = SK.words.length ? new RegExp("(?<![\\w./@])(?:" + SK.words.map(w => w[0].replace(/[.*+?^${}()|[\]\\]/g, "\\$&")).join("|")
  + ")(?![\\w@]|\\.[A-Za-z_])", "g") : null;
const skinMap = new Map(SK.words);
const sk = s => (skinRx && typeof s === "string" && s) ? s.replace(skinRx, m => skinMap.get(m) ?? m) : s;
const SKIP = new Set(["SCRIPT", "STYLE", "TEXTAREA", "INPUT", "CODE"]);
function skinText(node) {
  const p = node.parentElement;
  if (!p || SKIP.has(p.tagName) || p.isContentEditable || p.closest(".noskin")) return;
  const v = node.nodeValue, t = sk(v);
  if (t === v) return;
  if (p.tagName === "OPTION" && !p.hasAttribute("value")) p.setAttribute("value", v);   // keep what gets saved
  node.nodeValue = t;
}
function skinTree(root) {
  if (!skinRx || !root) return;
  if (root.nodeType === 3) return skinText(root);
  if (root.nodeType !== 1 || root.closest?.(".noskin")) return;
  const w = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
  for (let n = w.nextNode(); n; n = w.nextNode()) skinText(n);
  for (const el of [root, ...root.querySelectorAll("[title],[placeholder],[alt]")])
    for (const a of ["title", "placeholder", "alt"]) if (el.hasAttribute?.(a)) { const v = el.getAttribute(a), t = sk(v); if (t !== v) el.setAttribute(a, t); }
}
if (skinRx) {
  new MutationObserver(ms => { for (const m of ms) {
    if (m.type === "characterData") skinText(m.target);
    else m.addedNodes.forEach(skinTree);
  } }).observe(document.documentElement, {childList: true, subtree: true, characterData: true});
  for (const f of ["alert", "confirm", "prompt"]) { const o = window[f].bind(window); window[f] = (msg, ...r) => o(sk(msg), ...r); }
  document.title = sk(document.title);
  skinTree(document.body);
}
const anim = (name, extra = "") => `/anim/${name}.webp?s=${SK.id}${extra ? "&" + extra : ""}`;   // per skin: no stale art
async function lookDialog(first = false) {
  const card = k => `<div class="card" style="flex:1;min-width:220px;text-align:center;border:2px solid ${k.id === SK.id && SK.chosen ? k.accent : "transparent"}">
      <img src="/still/portrait_healthy.png?h=240&s=${k.id}" alt="" style="max-width:100%;height:220px;object-fit:contain">
      <h2 style="color:${k.accent};margin:6px 0">${esc(k.name)}</h2><div class="small">${esc(k.tagline)}</div>
      <div class="small muted" style="margin-top:4px">Researcher: ${esc(k.warden.charAt(0).toUpperCase() + k.warden.slice(1))}</div>
      <div class="btns" style="justify-content:center;margin-top:10px"><button class="primary" style="background:${k.accent}" onclick="pickLook('${k.id}')">
        ${k.id === SK.id && SK.chosen ? "In use" : "Play as " + esc(k.name)}</button></div></div>`;
  modal(`<div class="noskin"><h2>Choose your look</h2>
    <div class="small muted">Same trading app, same rules and settings: only the characters, words, art and colours differ.
    You can switch it any time in Control → Look.</div>
    <div class="row" style="gap:12px;align-items:stretch;flex-wrap:wrap;margin-top:12px">${SK.skins.map(card).join("")}</div></div>`);
}
async function toggleLook() {                             // like light/dark mode: one click, the page reloads in the other look
  const other = SK.skins.find(k => k.id !== SK.id);
  if (other) pickLook(other.id);
}
async function pickLook(id) {
  if (id === SK.id && SK.chosen) return closeModal();
  try { await post("skin", {skin: id}); location.reload(); } catch (e) { alert(e.message); }
}

const PAGES = [["overview", "🦊", "Overview"], ["chat", "💬", "Chat"], ["scanner", "📡", "Scanner"], ["battle", "⚔", "Battlefield"],
               ["warden", "🦉", "Warden"], ["items", "🗡", "Enchanted Items"], ["workshop", "⚗", "Workshop"],
               ["inventory", "🎒", "Inventory"], ["control", "⚙", "Control"]];
let tab = "overview", S = null;

// "Failed to fetch": the request never reached the app. Behind Cloudflare Access that is almost always an expired
// sign-in (the redirect to the login page is blocked inside a page), otherwise the connection dropped. Nothing was
// done on the server, so reloading (and signing in again) is safe.
let offeredReload = false;
async function call(p, opts) {
  try { return await fetch("/api/" + p, opts); }
  catch (e) {
    const msg = navigator.onLine === false ? "you're offline: the request didn't reach the Dread Fox"
      : "couldn't reach the Dread Fox: your Cloudflare sign-in has probably expired (or the connection dropped). " +
        "Nothing was done. Reload the page to sign in again";
    if (!offeredReload && navigator.onLine !== false) {
      offeredReload = true;
      if (confirm(msg + ".\n\nReload now?")) location.reload();
    }
    throw new Error(msg);
  }
}
async function get(p) {
  const r = await call(p, {cache:"no-store"});
  let j; try { j = await r.json(); } catch (e) { throw new Error(`the server answered ${r.status}`); }
  if (!r.ok) throw new Error(j.error || r.status); return j;
}
async function post(p, body={}) {
  const r = await call(p, {method:"POST", headers:{"content-type":"application/json", "X-Fox":"1"}, body:JSON.stringify(body)});
  let j; try { j = await r.json(); } catch (e) { throw new Error(`the server answered ${r.status}`); }
  if (!r.ok) throw new Error(j.error || r.status); return j;
}
function modal(html) { $("#modal-inner").innerHTML = html; $("#modal").style.display = "block"; $("#modal .dialog").scrollTop = 0; }
function closeModal() { $("#modal").style.display = "none"; $("#modal-inner").innerHTML = ""; }
$("#modal").onclick = e => { if (e.target.id === "modal") closeModal(); };
document.addEventListener("keydown", e => { if (e.key === "Escape") closeModal(); });
async function job(id, onDone) {                          // poll a background job until it ends
  for (;;) {
    await new Promise(r => setTimeout(r, 2500));
    const j = await get("job?id=" + id);
    if (j.state !== "running") return onDone(j);
  }
}
const table = (heads, rows) => `<div class="tbl"><table><tr>${heads.map(h => {
  const [t, n] = Array.isArray(h) ? h : [h, false]; return `<th class="${n ? "num" : ""}">${t}</th>`; }).join("")}</tr>${rows.join("")}</table></div>`;

const BUILD = document.querySelector('meta[name="fox-build"]')?.content;
function header(s) {
  if (BUILD && s.build && s.build !== BUILD) { location.reload(); return; }   // the app was updated: load the new one
  $("#h-title").textContent = `🦊 Dread Fox · Lv${s.level} ${s.title}`;
  $("#h-sub").textContent = `HP ${usd(s.hp)} · ${s.health} · XP ${s.xp}` + (s.paused ? " · ⏸ TRADING PAUSED" : "") +
                            (s.running ? ` · 🦊 running ${s.running.session}` : "");
}

// ======================= Overview =======================
function spark(v) {
  const pts = v.series || []; if (pts.length < 2) return `<div class="muted small">collecting prices…</div>`;
  const vals = pts.map(p => p[1]).concat([v.level, v.anchor].filter(x => x != null));
  let lo = Math.min(...vals), hi = Math.max(...vals); const pad = (hi - lo) * 0.1 || hi * 0.002; lo -= pad; hi += pad;
  const W = 340, H = 84, R = 70, n = pts.length;
  const X = i => 4 + (W - R - 8) * i / (n - 1), Y = p => H - 6 - (H - 14) * (p - lo) / (hi - lo);
  const line = pts.map((p, i) => `${X(i).toFixed(1)},${Y(p[1]).toFixed(1)}`).join(" ");
  const k = v.set_index, last = pts[n - 1][1];
  let s = `<svg class="spark" viewBox="0 0 ${W} ${H}" preserveAspectRatio="none" role="img" aria-label="${esc(v.symbol)} price and stop">`;
  if (v.anchor != null) s += `<line x1="4" x2="${W - R}" y1="${Y(v.anchor)}" y2="${Y(v.anchor)}" stroke="#d9a441" stroke-width="1" stroke-dasharray="1 3"/>`;
  if (v.level != null) s += `<line x1="4" x2="${W - R}" y1="${Y(v.level)}" y2="${Y(v.level)}" stroke="#e0524a" stroke-width="2" stroke-dasharray="5 4"/>`;
  if (k > 0 && k < n) s += `<line x1="${X(k)}" x2="${X(k)}" y1="2" y2="${H}" stroke="#a08f9f" stroke-dasharray="1 2"/>`;
  s += `<polyline points="${line}" fill="none" stroke="#cfd8e3" stroke-width="2"/>`;
  s += `<circle cx="${X(n - 1)}" cy="${Y(last)}" r="4" fill="#cfd8e3" stroke="#0d0a12" stroke-width="2"/>`;
  let yp = Math.max(10, Math.min(H - 4, Y(last) + 4));
  let ys = v.level != null ? Math.max(10, Math.min(H - 4, Y(v.level) + 4)) : null;
  if (ys != null && Math.abs(yp - ys) < 13) { if (ys >= yp) { ys = Math.min(H - 2, yp + 13); if (ys - yp < 13) yp = ys - 13; }
                                             else { ys = Math.max(10, yp - 13); if (yp - ys < 13) yp = ys + 13; } }
  s += `<text x="${W - R + 6}" y="${yp}" fill="#e8d9b0" font-size="11">${last.toFixed(2)}</text>`;
  if (ys != null) s += `<text x="${W - R + 6}" y="${ys}" fill="#e8d9b0" font-size="10">stop ${(+v.level).toFixed(2)}</text>`;
  return s + `</svg>`;
}
function vtLine(v) {
  const cmp = v.side === "sell" ? "≤" : "≥";
  if (v.status === "handed_over") return `now a Robinhood trailing stop (${v.handed_pct}%) for regular hours`;
  if (v.status === "triggered") return `<span class="warn">FIRED at ${(+v.fired_price).toFixed(2)}: limit order working, not filled yet</span>`;
  let t = `${v.side === "sell" ? "high" : "low"} ${(+v.anchor).toFixed(2)} → fires ${cmp} ${(+v.level).toFixed(2)}`;
  if (v.last_price) {
    const past = v.side === "sell" ? v.last_price <= v.level : v.last_price >= v.level;
    t += ` · now ${(+v.last_price).toFixed(2)} ` + (past ? `<span class="warn">(past the trigger)</span>` : `(${Math.abs(v.last_price / v.level * 100 - 100).toFixed(2)}% away)`);
  }
  if (v.waiting) t += `<br><span class="warn small">held: ${esc(v.waiting)}</span>`;
  return t;
}
let portrait = false, foxOnce = {}, owlOnce = "", restTimer = null;
function setSprites(sp) {
  const f = $("#fox"), o = $("#owl"); if (!sp || !f) return;
  // as on the desktop: "done" and "raid" play once, then the Fox rests (idle) until his state changes again
  let fox = sp.fox, fs;
  if (sp.fox_ms && !portrait) {
    const id = `${sp.fox}@${sp.fox_since}`;
    if (foxOnce.id !== id) { foxOnce = {id, until: Date.now() + sp.fox_ms};
                             clearTimeout(restTimer); restTimer = setTimeout(() => setSprites(sp), sp.fox_ms + 50); }
    fs = Date.now() < foxOnce.until ? anim(fox, `play=${encodeURIComponent(foxOnce.id)}`) : anim("idle");
  } else fs = anim(portrait ? sp.portrait : fox);
  if (f.getAttribute("src") !== fs) f.setAttribute("src", fs);
  // the owl: idle loops beside the Fox; a nod or veto plays once and holds its last frame
  if (sp.owl && !portrait) {
    if (sp.owl !== "warden_idle" && !owlOnce.startsWith(sp.owl + "@")) owlOnce = sp.owl + "@" + Date.now();
    if (sp.owl === "warden_idle") owlOnce = "";
    const os = sp.owl === "warden_idle" ? anim("warden_idle") : anim(sp.owl, `play=${encodeURIComponent(owlOnce)}`);
    if (!(o.getAttribute("src") || "").startsWith(anim(sp.owl))) o.setAttribute("src", os);
    o.style.display = "block";
  } else { o.style.display = "none"; o.removeAttribute("src"); }
}
function togglePortrait() { portrait = !portrait; if (S) setSprites(S.sprites); }

// the desktop app's segmented RPG bars: HP (cash green, gold gains, red losses, dark damage) and mana (buying power)
function segBar(cols, total, kind) {
  let h = `<div class="segbar ${kind}" role="img" aria-label="${kind} bar">`;
  for (let k = 0; k < total; k++) h += `<i class="${cols[k] || (kind === "mana" ? "mana-empty" : "empty")}"></i>`;
  return h + `</div>`;
}
function rpgBars(s) {
  const b = s.bars; if (!b || !b.segments) return "";
  const hp = [].concat(Array(b.seg_cash || 0).fill("cash"), Array(b.seg_gold || 0).fill("gold"),
                       Array(b.seg_red || 0).fill("red"), Array(b.seg_damage || 0).fill("damage"));
  const mana = Array(Math.min(b.mana_segments || 0, b.segments)).fill("mana");
  const d = s.mana_ts ? new Date(s.mana_ts) : null;              // local time, like the desktop app ("Tue 06:01")
  const t = d && !isNaN(d) ? d.toLocaleString([], {weekday: "short", hour: "2-digit", minute: "2-digit", hour12: false}) : "?";
  const asof = (s.mana_estimate ? "live estimate " : "as of ") + t;
  return segBar(hp, b.segments, "hp") +
    `<div class="bar-lbl"><b>HP ${usd(b.equity)} / ${usd(b.peak_hp)}</b> &nbsp; cash ${usd(b.cash)}</div>` +
    ((b.gain_value || b.loss_value) ? `<div class="bar-lbl">${b.gain_value ? `<span class="gold">gold ${usd(b.gain_pnl)}</span>` : ""}
       ${b.loss_value ? `<span class="bad">&nbsp; red ${usd(b.loss_pnl)}</span>` : ""}</div>` : "") +
    segBar(mana, b.segments, "mana") +
    (b.mana != null
      ? `<div class="bar-lbl mana-lbl"><b>mana ${usd(b.mana)} free of ${usd(b.peak_mana)}</b> · ${asof}<br>
         <span class="small">${b.borrowed > 0 ? `borrowed on margin ${usd(b.borrowed)}` : `cash ${usd(b.cash)}, no margin used`}${s.pending_deposits > 0 ? ` · deposit pending ${usd(s.pending_deposits)}` : ""}</span></div>`
      : `<div class="bar-lbl mana-lbl">mana: waiting for the Fox's next run</div>`);
}
function overviewShell() {
  if ($("#ov")) return;
  $("#main").innerHTML = `<div class="ov" id="ov">
    <div><div class="stage"><img class="fox" id="fox" alt="The Fox" title="click: portrait / full figure" onclick="togglePortrait()">
         <img class="owl" id="owl" alt="The Warden"></div><div id="ov-left"></div></div>
    <div class="chatcol">${chatPanel()}</div></div>`;
  wireCompose();
}
async function overview() {
  overviewShell();
  const s = S = await get("state"); header(s); setSprites(s.sprites);
  let h = "";
  if (s.brink === "danger" || s.brink === "warning")
    h += `<div class="banner">⚠ Brink Ward ${s.brink.toUpperCase()}: margin cushion ${usd(s.cushion?.cushion)} (${s.cushion?.cushion_pct}% of equity) · borrowed ${usd(s.cushion?.borrowed)}${s.brink === "danger" ? " · new buys blocked; gains are sold when possible" : " · new buys blocked"}</div>`;
  if (s.running) h += `<div class="run">🦊 RUNNING: ${esc(s.running.session)} session since ${esc(s.running.since)}</div>`;
  if (s.claude_down) h += `<div class="run">🧠 Claude is unavailable: the Fox uses his local backup model</div>`;
  if (s.paused) h += `<div class="banner">⏸ All trading is paused (Control page)</div>`;
  h += `<div class="card">${rpgBars(s)}<div class="row"><span class="big">HP ${usd(s.hp)}</span><span class="muted">peak ${usd(s.peak_hp)} · next level at ${usd(s.next_level_at)}</span></div>
        <div class="row"><span>cash <b class="${s.cash < 0 ? "warn" : ""}">${usd(s.cash)}</b></span><span>invested ${usd(s.invested)}</span></div>
        <div class="small ${s.brink === "ok" ? "good" : "warn"}">🛡 Brink Ward ${esc(s.brink || "?")}: cushion ${s.cushion ? s.cushion.cushion_pct + "%" : "?"}</div></div>`;
  h += `<div class="card small"><span class="muted">[${esc(s.agent.state || "idle")}]</span> ${esc(s.agent.message || "")}</div>`;
  if (s.vtrails.length) {
    h += `<div class="card"><h2>Pending virtual trailing orders <span class="muted small">(checked every 10 s)</span></h2>`;
    for (const v of s.vtrails)
      h += `<div class="vt" style="margin-top:10px"><div class="row"><h3>🛡 ${esc(v.symbol)} ${v.side === "sell" ? "SELL" : "BUY"} ${v.qty} · trail ${v.trail_pct}%</h3>
            <button class="danger sm" onclick="cancelVt(${q(v.id)},${q(`${v.side} ${v.qty} ${v.symbol}`)},${v.status === "triggered"})">Cancel</button></div>
            <div class="small">${vtLine(v)}</div>${spark(v)}</div>`;
    h += `</div>`;
  }
  h += `<div class="card"><h2>Holdings</h2>` + table(["Ticker", ["Qty", 1], ["Price", 1], ["Value", 1], ["P/L", 1]], s.positions.map(p =>
         `<tr><td>${esc(p.symbol)}</td><td class="num">${p.qty}</td><td class="num">${num(p.price)}</td><td class="num">${usd(p.value)}</td>
          <td class="num ${cls(p.pnl)}">${usd(p.pnl)} <span class="small">${pct(p.pnl_pct)}</span></td></tr>`)) + `</div>`;
  try {
    const bv = await get("balance"), p = bv.preferred || {};
    const rs = (r, n) => (r.tf[n] && r.tf[n].rs != null) ? pct(r.tf[n].rs, 1) : "–";
    h += `<div class="card"><h2>Sector picture</h2><div class="muted small">vs ${esc(bv.benchmark)}; # = rank · preferred mix: ${p.targets ? esc(p.why || "") : "not set yet"}</div>` +
      table(["Sector", ["#", 1], ["1d", 1], ["1w", 1], ["1m", 1], ["3m", 1], ["Pref / actual", 1]], bv.rows.map(r =>
        `<tr><td>${esc(r.sector)} <span class="muted small">${esc((r.state || "").replace("_", " "))}</span></td><td class="num">${r.mtf_rank ?? "–"}</td>
         <td class="num">${rs(r, "1d")}</td><td class="num">${rs(r, "1w")}</td><td class="num">${rs(r, "1m")}</td><td class="num">${rs(r, "3m")}</td>
         <td class="num">${r.preferred == null ? "–" : r.preferred + "%"} / ${r.actual}%</td></tr>`)) + `</div>`;
  } catch (e) {}
  $("#ov-left").innerHTML = h;
  await renderChat();
}
async function cancelVt(id, what, fired) {
  if (!confirm(`Cancel the virtual trailing ${what}?` + (fired ? "\n\nIt has fired: its limit order at Robinhood is cancelled too." : ""))) return;
  try { await post("vtrail/cancel", {id}); } catch (e) { alert("Could not cancel: " + e.message); }
  render();
}

// ======================= Chat (also on the Overview) =======================
function chatPanel() {
  return `<div class="row" style="margin-bottom:8px"><h2 class="t" style="margin:0">💬 The Fox</h2><div class="btns">
      <button class="sm" onclick="runLoop()">▶ Run trading loop</button><button class="sm" onclick="clearChat()">Clear chat</button></div></div>
    <div id="hidden-note"></div><div class="chatbox" id="chatbox"></div>
    <div class="compose"><textarea id="msg" rows="2" placeholder="Talk to the Fox… (Enter sends, Shift+Enter = new line)"></textarea>
      <button class="primary" id="send">Send</button></div>`;
}
function wireCompose() {
  chatSig = "";
  const send = async () => {
    const t = $("#msg").value.trim(); if (!t) return;
    $("#send").disabled = true;
    try { await post("chat", {text: t}); $("#msg").value = ""; await renderChat(true); } catch (e) { alert(e.message); }
    $("#send").disabled = false; $("#msg").focus();
  };
  $("#send").onclick = send;
  $("#msg").onkeydown = e => { if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); send(); } };
}
let chatSig = "";
async function renderChat(scroll = false) {
  const box = $("#chatbox"); if (!box) return;
  const c = await get("chat");
  const sig = JSON.stringify([c.messages.length, c.messages.at(-1)?.ts, c.busy, c.hidden, (c.confirm || []).map(x => x.id), (c.proposals || []).map(x => x.id), (c.loss || []).map(x => x.id)]);
  if (sig === chatSig && !scroll) return;
  const first = chatSig === ""; chatSig = sig;
  $("#hidden-note").innerHTML = c.hidden ? `<div class="muted small" style="margin-bottom:6px">${c.hidden} earlier messages hidden (the Fox still remembers them) — <span class="tap" onclick="post('chat/showall').then(()=>renderChat(true))">show them</span></div>` : "";
  let h = "";
  for (const m of c.messages) {
    const who = m.role === "user" ? "" : m.role === "fox" ? (m.note ? "📜 Fox (from his run)" : "Fox") : m.role === "warden" ? "🦉 Warden" : "";
    h += `<div class="msg ${esc(m.role)}">${who ? `<span class="who">${who}: </span>` : ""}${esc(m.text)}</div>`;
  }
  if (c.busy) h += `<div class="msg system">the Fox is thinking…</div>`;
  for (const x of c.loss || []) {                    // the Oath forbids a loss: only the user can say sell
    h += `<div class="card" style="margin:6px 0;background:#3a1418"><div class="row"><div class="small" style="color:#f0b0a0">⚠ ${esc(x.reason)}. Sell ${esc(x.qty)} ${esc(x.symbol)} at a loss? (no answer = hold)</div>
      <div class="btns"><button class="sm" style="background:#c0302a" onclick="lossAnswer('${esc(x.id)}', true, '${esc(x.qty)} ${esc(x.symbol)}')">Sell at a loss</button>
      <button class="sm" onclick="lossAnswer('${esc(x.id)}', false)">Hold</button></div></div></div>`;
  }
  for (const x of c.proposals || []) {               // setting changes the Fox proposed: applied on Apply
    h += `<div class="card" style="margin:6px 0"><div class="row"><div class="small gold">⚙ ${esc(x.path)}: ${esc(JSON.stringify(x.old))} → ${esc(JSON.stringify(x.new))}${x.locked ? "  🔒" : ""}${x.why ? `<div class="muted">${esc(x.why)}</div>` : ""}</div>
      <div class="btns"><button class="sm primary" onclick="proposalAnswer('${esc(x.id)}', true)">Apply</button>
      <button class="sm" onclick="proposalAnswer('${esc(x.id)}', false)">Reject</button></div></div></div>`;
  }
  for (const x of c.confirm || []) {                 // skill/spell changes the Fox prepared: applied only on Yes
    h += `<div class="card spell proposed" style="margin:6px 0"><div class="row"><div><b class="gold">${esc(x.title)}?</b>
      <div class="small" style="white-space:pre-wrap">${esc(x.detail)}</div></div>
      <div class="btns"><button class="sm primary" onclick="confirmChange('${esc(x.id)}', true)">Yes</button>
      <button class="sm" onclick="confirmChange('${esc(x.id)}', false)">No</button></div></div></div>`;
  }
  const atEnd = box.scrollTop + box.clientHeight >= box.scrollHeight - 60;
  box.innerHTML = h;
  if (scroll || atEnd || first) box.scrollTop = box.scrollHeight;
}
async function clearChat() { await post("chat/clear"); renderChat(true); }
async function proposalAnswer(id, apply) {
  try { await post("chat/proposal", {id, apply}); } catch (e) { alert(e.message); }
  renderChat(true);
}
async function lossAnswer(id, sell, what) {
  if (sell && !confirm(`Sell ${what} below cost?`)) return;
  try { await post("chat/loss", {id, sell}); } catch (e) { alert(e.message); }
  renderChat(true);
}
async function confirmChange(id, yes) {
  try { await post("chat/confirm", {id, yes}); } catch (e) { alert(e.message); }
  renderChat(true);
}
async function chat() {
  if (!$("#chatbox") || !$(".chatpage")) { $("#main").innerHTML = `<div class="chatpage">${chatPanel()}</div>`; wireCompose(); }
  await renderChat();
}
async function runLoop() {
  if (!confirm("Start a full trading loop now?\n\nThe Fox checks the account, margin, news, his enchanted items and virtual trailing orders, then makes the trades his rules call for — with real money. He reports in chat.")) return;
  try { const r = await post("run-loop"); alert(r.message); } catch (e) { alert(e.message); }
}

// ======================= Scanner =======================
let scanBusy = false;
async function scanner() {
  const s = await get("scanner");
  const rs = (r, n) => (r.tf && r.tf[n] && r.tf[n].rs != null) ? `<span class="${cls(r.tf[n].rs)}">${pct(r.tf[n].rs, 1)}</span> <span class="muted small">#${r.tf[n].rank ?? "–"}</span>` : "–";
  let h = `<div class="row" style="margin-bottom:10px"><span class="muted small">Board from ${when(s.ts)} vs ${esc(s.benchmark)}${s.stale ? ` · <span class="warn">stale</span>` : ""}</span>
           <button onclick="rescan(this)" ${scanBusy ? "disabled" : ""}>${scanBusy ? "Scanning…" : "↻ Rescan now"}</button></div>`;
  h += `<div class="card"><h2>Sectors</h2>` + table(["Sector", ["Rank", 1], "State", ["Today", 1], ["1 week", 1], ["1 month", 1], ["3 months", 1], ["Combined", 1],
        ["Uptrends", 1], ["Budget", 1], ["Preferred", 1], ["Actual", 1]], s.sectors.map(r =>
        `<tr><td>${esc(r.icon)} ${esc(r.sector)}${r.delevered ? ' <span class="pill warn">delevered</span>' : ""}</td><td class="num">${r.rank ?? "–"}</td>
         <td>${esc((r.state || "").replace("_", " "))}</td><td class="num">${rs(r, "1d")}</td><td class="num">${rs(r, "1w")}</td>
         <td class="num">${rs(r, "1m")}</td><td class="num">${rs(r, "3m")}</td><td class="num">#${r.mtf_rank ?? "–"}</td>
         <td class="num">${r.uptrend_share == null ? "–" : Math.round(r.uptrend_share * 100) + "%"}</td>
         <td class="num">${r.budget == null ? "–" : Math.round(r.budget * 100) + "%"}</td>
         <td class="num">${r.preferred == null ? "–" : r.preferred + "%"}</td><td class="num">${r.actual}%</td></tr>`)) + `</div>`;
  h += `<div class="grid2"><div class="card"><h2>Setups</h2>` + (s.setups.length ? `<div class="scroll">` + table(["Ticker", "Sector", "Setup", ["Score", 1], "Why"], s.setups.map(x =>
        `<tr><td><b>${esc(x.symbol)}</b></td><td>${esc(x.icon || "")} ${esc(x.sector)}</td><td>${esc((x.type || "").replace("_", " "))}</td>
         <td class="num">${x.score ?? "–"}</td><td class="small">${esc(x.reason)}</td></tr>`)) + `</div>` : `<div class="muted">No setups right now.</div>`) + `</div>`;
  h += `<div class="card"><h2>Quick strikes</h2>` + (s.quick_strikes.length ? table(["Ticker", "Sector", ["Hit rate", 1], ["Touches", 1], "Ready"], s.quick_strikes.map(x =>
        `<tr><td><b>${esc(x.symbol)}</b></td><td>${esc(x.sector)}</td><td class="num">${x.hit_rate == null ? "–" : Math.round(x.hit_rate * (x.hit_rate <= 1 ? 100 : 1)) + "%"}</td>
         <td class="num">${x.touches ?? "–"}</td><td>${x.ready ? '<span class="good">yes</span>' : '<span class="muted">no</span>'}</td></tr>`)) : `<div class="muted">No quick-strike candidates.</div>`) + `</div></div>`;
  h += `<div class="card" id="news-card"><div class="muted small">Loading the news…</div></div>`;
  $("#main").innerHTML = h;
  newsCard();
}
let newsSym = "", newsBusy = false;
async function newsCard() {
  let v; try { v = await get("news" + (newsSym ? "?sym=" + encodeURIComponent(newsSym) : "")); }
  catch (e) { const c = $("#news-card"); if (c) c.innerHTML = `<span class="err">News unavailable: ${esc(e.message)}</span>`; return; }
  const c = $("#news-card"); if (!c) return;
  const sw = v.sweep || {}, age = sw.ts ? (Date.now() - Date.parse(sw.ts)) / 60000 : null;
  const bad = !sw.ts || sw.error_count || age > 30;
  const st = sw.ts ? `${sw.tickers} tickers swept ${Math.round(age)} min ago · ${sw.fetched} headlines, ${sw.new} new · ${v.stored} kept (14 days)` +
      (sw.error_count ? ` · ⚠ ${sw.error_count} tickers failed` : "") + (age > 30 ? " · ⚠ STALE: is the watcher running?" : "")
    : "no sweep yet: the watcher sweeps every few minutes (or Check now)";
  c.innerHTML = `<div class="row"><h2 style="margin:0">📰 Latest news across the universe</h2>
      <div class="btns"><label class="small">Ticker <input id="news-sym" value="${esc(newsSym)}" style="width:90px" autocapitalize="characters"
        onchange="newsSym=this.value.trim().toUpperCase();newsCard()"></label>
      <button class="sm" onclick="newsSweep(this)" ${newsBusy ? "disabled" : ""}>${newsBusy ? "Checking…" : "Check now"}</button></div></div>
    <div class="small ${bad ? "warn" : "muted"}" style="margin:4px 0 6px">${esc(st)}. <span class="muted">Gold = a ticker you hold or have an open raid on. News doesn't wake the Fox:
      it waits here, and every loop gets the news since his previous one.</span></div>` +
    (v.items.length ? `<div class="scroll" style="max-height:520px">` + table(["Published", "Tickers", "Source", "Headline"], v.items.map(x =>
      `<tr${x.watched ? ' class="gold"' : ""}><td class="small" style="white-space:nowrap">${esc(new Date(Date.parse(x.published_at)).toLocaleString(undefined, {weekday: "short", month: "short", day: "numeric", hour: "2-digit", minute: "2-digit"}))}</td>
       <td class="small">${esc(x.symbols.slice(0, 5).join(", "))}</td><td class="small muted">${esc(x.source)}</td>
       <td>${x.url ? `<a href="${esc(x.url)}" target="_blank" rel="noopener noreferrer" style="color:inherit">${esc(x.title)}</a>` : esc(x.title)}
         ${x.summary ? `<div class="small muted">${esc(x.summary.slice(0, 220))}${x.summary.length > 220 ? "…" : ""}</div>` : ""}</td></tr>`)) + `</div>`
      : `<div class="muted">No headlines${newsSym ? " for " + esc(newsSym) : ""} yet.</div>`);
}
async function newsSweep(btn) {
  newsBusy = true; btn.disabled = true; btn.textContent = "Checking…";
  try { const r = await post("news/sweep"); await job(r.job, j => { if (j.state === "failed") alert("News check failed: " + j.error); }); }
  catch (e) { alert(e.message); }
  newsBusy = false; if (tab === "scanner") newsCard();
}
async function rescan(btn) {
  scanBusy = true; btn.disabled = true; btn.textContent = "Scanning…";
  try { const r = await post("scanner/rescan"); await job(r.job, j => { if (j.state === "failed") alert("Rescan failed: " + j.error); }); }
  catch (e) { alert(e.message); }
  scanBusy = false; if (tab === "scanner") render();
}

// ======================= Battlefield (the desktop's battle scene, same art) =======================
let battleSym = null, BT = null, btFrame = 0;
const VW = 960, VH = 480, GROUND = 300, ART = {};
for (const n of ["bull_0", "bull_1", "bear_0", "bear_1", "banner_bull", "banner_bear"])
  for (const g of ["", "_ghost"]) { if (g && n.startsWith("banner")) continue;
    const im = new Image(); im.onload = () => drawBattle(); im.src = `/battle/${n}${g}.png`; ART[n + g] = im; }
async function battle() {
  const b = await get("battle" + (battleSym ? "?sym=" + encodeURIComponent(battleSym) : ""));
  if (tab !== "battle") return;
  battleSym = b.symbol; BT = b;
  if (!$("#bt-cv")) {
    $("#main").innerHTML = `<div class="row" style="margin-bottom:8px"><div class="btns"><select id="bt-sym" onchange="battleSym=this.value;BT=null;drawBattle();render()"></select>
        <span class="pill" id="bt-src"></span><b class="big" id="bt-px"></b><b class="gold" id="bt-verdict"></b></div><span class="muted small" id="bt-ts"></span></div>
      <canvas id="bt-cv" style="width:100%;display:block;border-radius:10px"></canvas>
      <div class="muted small" style="margin:6px 2px">Each regiment is a price level; real levels hold ≥ the anti-spoofing share of the largest one, tiny ladders are ghost squads (no power). The front leans toward the weaker army.</div>
      <details class="card"><summary class="gold">Order book levels</summary><div id="bt-tables" style="margin-top:8px"></div></details>`;
    new ResizeObserver(() => drawBattle()).observe($("#bt-cv"));
  }
  $("#bt-sym").innerHTML = b.tickers.map(t => `<option ${t === b.symbol ? "selected" : ""}>${esc(t)}</option>`).join("");
  const live = b.source === "live";
  $("#bt-src").textContent = live ? "LIVE" : "DEMO (market closed)"; $("#bt-src").style.background = live ? "#3fa34d" : "#e0904a"; $("#bt-src").style.color = "#fff";
  $("#bt-px").textContent = b.last ? usd(b.last, 2) : ""; $("#bt-verdict").textContent = b.verdict ? "⚔ " + b.verdict : "";
  $("#bt-ts").textContent = (b.spread_pct != null ? `spread ${b.spread_pct}% · ` : "") + new Date().toLocaleTimeString();
  const maxq = Math.max(1, ...[...(b.bulls || []), ...(b.bears || [])].map(x => x.qty * x.price));
  const side = (rows, color) => table(["Price", ["Shares", 1], ["Away", 1], ""], (rows || []).map(x =>
    `<tr><td class="lvl"><div class="bar" style="width:${Math.max(3, x.qty * x.price / maxq * 100)}%;background:${color}"></div>
      ${num(x.price)}${x.price_to ? `–${num(x.price_to)}` : ""}</td><td class="num">${x.qty}</td><td class="num">${num(x.dist_pct)}%</td>
      <td class="small ${x.real ? "" : "muted"}">${x.real ? "real" : `👻 ${x.levels} levels`}</td></tr>`));
  $("#bt-tables").innerHTML = `<div class="grid2"><div><h2 class="good">🐂 Bulls (bids)</h2>${side(b.bulls, "#2f7a3a")}</div><div><h2 class="bad">🐻 Bears (asks)</h2>${side(b.bears, "#8a2a2a")}</div></div>`;
  drawBattle();
}
function drawBattle() {
  const cv = $("#bt-cv"); if (!cv || tab !== "battle") return;
  const dpr = window.devicePixelRatio || 1, w = cv.clientWidth, h = Math.max(220, Math.min(window.innerHeight - 190, w * VH / VW));
  if (cv.width !== Math.round(w * dpr) || cv.height !== Math.round(h * dpr)) { cv.width = Math.round(w * dpr); cv.height = Math.round(h * dpr); cv.style.height = h + "px"; }
  const c = cv.getContext("2d"); c.setTransform(dpr, 0, 0, dpr, 0, 0); c.imageSmoothingEnabled = false;
  const k = Math.min(w / VW, h / VH), ox = (w - VW * k) / 2, oy = (h - VH * k) / 2, X = x => ox + x * k, Y = y => oy + y * k;
  c.fillStyle = "#0d0a12"; c.fillRect(0, 0, w, h);
  for (let i = 0; i < 24; i++) {                                    // sky -> earth gradient
    const t = i / 23, m = (a, b) => Math.round(a + (b - a) * t);
    c.fillStyle = `rgb(${m(0x1b, 0x2a)},${m(0x2a, 0x20)},${m(0x1c, 0x16)})`;
    c.fillRect(X(0), Y(VH * i / 24), VW * k, VH * k / 24 + 1);
  }
  c.fillStyle = "#23331f"; c.fillRect(X(0), Y(GROUND - 40), VW * k, (VH - GROUND + 40) * k);
  const txt = (s, x, y, col, size, bold) => { c.fillStyle = col; c.font = `${bold ? "bold " : ""}${Math.max(9, size * k * 1.35)}px "DejaVu Sans Mono", monospace`;
                                               c.textAlign = "center"; c.textBaseline = "middle"; c.fillText(s, x, y); };
  const b = BT;
  if (!b) return txt("Gathering the armies…", X(VW / 2), Y(GROUND - 20), "#a08f9f", 13);
  if (b.status !== "ok") return txt("No battle on the field: " + (b.reason || ""), X(VW / 2), Y(GROUND - 20), "#a08f9f", 12);
  const bw = 600, bx = VW / 2 - 300, by = 28, share = b.bull_share;  // power bar
  c.fillStyle = "#231b2b"; c.fillRect(X(bx - 2), Y(by - 2), (bw + 4) * k, 22 * k);
  c.fillStyle = "#3fa34d"; c.fillRect(X(bx), Y(by), bw * share * k, 18 * k);
  c.fillStyle = "#c0302a"; c.fillRect(X(bx + bw * share), Y(by), bw * (1 - share) * k, 18 * k);
  txt(`🐂 ${usd(b.bull_power)}  ·  real mid ${num(b.real_mid || b.mid)}  ·  ${usd(b.bear_power)} 🐻`, X(VW / 2), Y(70), "#e8d9b0", 11);
  const front = VW / 2 + (share - 0.5) * 260;                      // the front leans toward the weaker army
  c.strokeStyle = "#d9a441"; c.lineWidth = Math.max(1, Math.round(2 * k));
  for (let y = 110; y < VH - 20; y += 14) { c.beginPath(); c.moveTo(X(front), Y(y)); c.lineTo(X(front), Y(y + 7)); c.stroke(); }
  const largest = Math.max(1, ...[...b.bulls, ...b.bears].map(r => r.qty));
  const put = (key, scale, x, y) => { const im = ART[key]; if (!im || !im.complete || !im.naturalWidth) return;
    const iw = im.naturalWidth * scale, ih = im.naturalHeight * scale; c.drawImage(im, x - iw / 2, y - ih / 2, iw, ih); };
  for (const [regs, sd] of [[b.bulls, "bull"], [b.bears, "bear"]]) {
    const d = sd === "bull" ? -1 : 1;
    regs.forEach((r, i) => {
      const x = front + d * (50 + i * 78); if (x < 20 || x > VW - 20) return;
      const n = r.real ? Math.max(1, Math.min(9, Math.round(9 * Math.sqrt(r.qty / largest)))) : Math.min(3, r.levels);
      for (let u = 0; u < n; u++) {
        const bob = 3 * Math.sin((btFrame + u + i) * 1.7);
        put(`${sd}_${btFrame}${r.real ? "" : "_ghost"}`, 0.75 * k, X(x + (u % 2) * 10 * d), Y(GROUND + 60 - u * 22 + bob));
      }
      if (i === 0 && r.real) put(`banner_${sd}`, 0.8 * k, X(x - d * 18), Y(GROUND + 60 - n * 22 - 24));
      txt(r.real || r.levels === 1 ? num(r.price) : `${num(r.price)}…${num(r.price_to)}`, X(x), Y(GROUND + 92), sd === "bull" ? "#7fd48a" : "#ff8a7a", r.real ? 9 : 8);
      txt(r.real ? `×${Math.round(r.qty).toLocaleString()}` : `👻 ${r.levels} lvl`, X(x), Y(GROUND + 108), r.real ? "#e8d9b0" : "#7f7a99", 9);
    });
  }
}
setInterval(() => { if (tab === "battle" && BT && !document.hidden) { btFrame ^= 1; drawBattle(); } }, 280);   // units march in place

// ======================= Warden =======================
// ======================= Talk to the Warden (on the Warden page) =======================
function owlPanel() {
  return `<div class="row" style="margin-bottom:8px"><h2 class="owl" style="margin:0">💬 Talk to the Warden</h2><div class="btns">
      <button class="sm" onclick="post('warden_chat/clear').then(()=>renderOwl(true))">Clear</button></div></div>
    <div class="muted small" id="owl-brain" style="margin-bottom:6px"></div>
    <div id="owl-hidden"></div><div class="chatbox" id="owlbox"></div>
    <div class="compose"><textarea id="owlmsg" rows="2" placeholder="Ask the Warden about a strategy idea… (Enter sends, Shift+Enter = new line)"></textarea>
      <button class="primary" id="owlsend">Send</button></div>`;
}
function wireOwl() {
  owlSig = "";
  const send = async () => {
    const t = $("#owlmsg").value.trim(); if (!t) return;
    $("#owlsend").disabled = true;
    try { await post("warden_chat", {text: t}); $("#owlmsg").value = ""; await renderOwl(true); } catch (e) { alert(e.message); }
    $("#owlsend").disabled = false; $("#owlmsg").focus();
  };
  $("#owlsend").onclick = send;
  $("#owlmsg").onkeydown = e => { if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); send(); } };
}
let owlSig = "";
async function renderOwl(scroll = false) {
  const box = $("#owlbox"); if (!box) return;
  const c = await get("warden_chat");
  const sig = JSON.stringify([c.messages.length, c.messages.at(-1)?.ts, c.busy, c.hidden, (c.confirm || []).map(x => x.id), (c.proposals || []).map(x => x.id), (c.loss || []).map(x => x.id)]);
  if (sig === owlSig && !scroll) return;
  const first = owlSig === ""; owlSig = sig;
  $("#owl-brain").textContent = `He breeds and backtests strategies in the lab (no quota; tonight's hunt is untouched) and hands one to the Fox as a blueprint only when you agree. He never trades or switches items. Brain: ${c.brain}`;
  $("#owl-hidden").innerHTML = c.hidden ? `<div class="muted small" style="margin-bottom:6px">${c.hidden} earlier messages hidden (the Warden still remembers them) — <span class="tap" onclick="post('warden_chat/showall').then(()=>renderOwl(true))">show them</span></div>` : "";
  let h = "";
  for (const m of c.messages) {
    const who = m.role === "warden" ? "🦉 Warden" : "";
    const body = m.role === "warden" ? esc(m.text.replaceAll("`", "")).replace(/\*\*(.+?)\*\*/g, "<b>$1</b>") : esc(m.text);
    h += `<div class="msg ${esc(m.role)}">${who ? `<span class="who">${who}: </span>` : ""}${body}</div>`;
  }
  if (!c.messages.length) h += `<div class="msg system">Ask him what he would try on a ticker, describe an idea for him to build and backtest, or ask why a strategy won.</div>`;
  if (c.busy) h += `<div class="msg system">the Warden is working (breeding and backtesting can take a few minutes)…</div>`;
  const atEnd = box.scrollTop + box.clientHeight >= box.scrollHeight - 60;
  box.innerHTML = h;
  if (scroll || atEnd || first) box.scrollTop = box.scrollHeight;
}
setInterval(() => { if (tab === "warden" && !document.hidden) renderOwl().catch(() => {}); }, 3000);

async function warden() {
  const w = await get("warden");
  const st = w.status || {}, fg = w.forge || {};
  let h = `<div class="grid2"><div class="card"><h2 class="owl">🦉 The Warden · Lv${w.warden.level ?? "?"} ${esc(w.warden.title || "")}</h2>
      <div>hunt: <b>${esc(st.state)}</b> <span class="muted">${esc(st.detail || "")} · ${when(st.ts)}</span></div>
      <div>forge: <b class="${fg.state === "failed" ? "warn" : ""}">${esc(fg.state || "–")}</b> <span class="muted">${when(fg.ts)}${fg.exit ? ` (exit ${fg.exit}${fg.exit === 124 ? ": ran out of time" : ""})` : ""}</span></div>
      <div class="btns" style="margin-top:10px"><button onclick="huntDialog()">🦉 Hunt now</button>
        <button onclick="doAct('forge','Start the Fox\\'s forge on the Warden\\'s last hunt now?')">⚒ Forge now</button></div></div>
    <div class="card"><h2 class="owl">The owl's notes ${w.for_day ? `<span class="muted small">for ${esc(w.for_day)}</span>` : ""}</h2><div class="pre small scroll" style="max-height:220px">${esc(w.summary || "No notes yet.")}</div></div></div>`;
  h += `<div class="card" id="hall-card">${hallHtml(w.hall)}</div>`;
  h += `<div class="card"><h2>Blueprints from the last hunt (${w.blueprints.length})</h2>` + table(["", "Blueprint", "Ticker", "Bars", ["Trades", 1], ["Return", 1], ["Buy & hold", 1], ["Win", 1], ["Score", 1], ["Champion", 1], "Status", ""], w.blueprints.map(b =>
    `<tr><td>${esc(b.icon)}</td><td><span class="tap" onclick="results(${q(b.id)},${q(b.symbol)})">${esc(b.title || b.id)}</span><br><span class="muted small">${esc(b.comment)}</span>
       ${b.shortfall ? `<br><span class="warn small">${esc(b.shortfall)}</span>` : ""}</td><td>${esc(b.symbol)}</td><td>${esc(b.tf)}</td>
     <td class="num">${b.trades ?? "–"} <span class="muted small">(${b.oos_trades ?? 0} oos)</span></td><td class="num ${cls(b.ret)}">${pct(b.ret, 1)}</td><td class="num">${pct(b.bh, 1)}</td>
     <td class="num">${b.win == null ? "–" : Math.round(b.win) + "%"}</td><td class="num">${num(b.score)}</td><td class="num">${num(b.champion_score)}</td>
     <td>${b.beats ? '<span class="pill good">beats</span>' : `<span class="pill">${esc(b.status)}</span>`}</td>
     <td><button class="sm" onclick="crown(${q(b.id)},${q(b.symbol)},${q(b.title || b.id)})">Crown</button></td></tr>`)) + `</div>`;
  if (!$("#wd-main")) {                                     // the chat column stays put while the page refreshes
    $("#main").innerHTML = `<div class="wdwrap"><div id="wd-main"></div><div class="chatcol wdchat">${owlPanel()}</div></div>`;
    wireOwl();
  }
  $("#wd-main").innerHTML = h;
  renderOwl();
}
// ---- Hall of fame: the best strategies the Warden ever found (kept for good, unlike the nightly blueprints) ----
let hallTf = "", hallRows = [];
const TF_ORDER = ["1m", "5m", "10m", "30m", "1h", "1d"];
function hallHtml(rows) {
  if (rows) hallRows = rows;
  const tfs = [...new Set(hallRows.map(e => e.tf))].sort((a, b) => TF_ORDER.indexOf(a) - TF_ORDER.indexOf(b));
  const show = hallRows.filter(e => !hallTf || e.tf === hallTf).slice(0, 25);
  const chip = (v, label) => `<button class="sm ${hallTf === v ? "primary" : ""}" onclick="hallTf=${q(v)};$('#hall-card').innerHTML=hallHtml()">${label}</button>`;
  return `<h2>🏆 Best strategies ever found <span class="muted small">(${hallRows.length} so far)</span></h2>
    <div class="muted small">Every strategy that beat its ticker's champion when the Warden found it (also on unseen data, with enough trades), best edge first. Edge = its score minus the score of what traded that ticker then. Daily strategies are tested on years of history and intraday ones on weeks, so compare within one bar size. Crowned items and their ON/off switches are on <span class="tap" onclick="show('items')">🗡 Enchanted Items</span>.</div>
    <div class="btns" style="margin:8px 0">${chip("", "All")}${tfs.map(t => chip(t, t)).join("")}</div>` +
    table(["#", "Strategy", "Ticker", "Bars", "Found", ["Edge", 1], ["Out-of-sample", 1], ["Trades", 1], ["Return", 1], "Now", ""], show.map((e, i) =>
    `<tr><td class="muted">${i + 1}</td><td style="min-width:230px">${esc(e.icon)} <span class="tap" title="${esc(e.comment || "")}" onclick="results(${q(e.hid)},${q(e.symbol)})">${esc(e.title)}</span></td>
     <td>${esc(e.symbol)}</td><td>${esc(e.tf)}</td><td class="small nowrap">${esc(e.found || "")}</td>
     <td class="num nowrap" title="score ${num(e.score)} vs the champion's ${num(e.champion_score)}"><b class="good">+${num(e.edge)}</b></td><td class="num">${num(e.oos)}</td>
     <td class="num nowrap">${e.trades ?? "–"} <span class="muted small">(${e.oos_trades ?? 0} oos)</span></td><td class="num ${cls(e.ret)}">${pct(e.ret, 1)}</td>
     <td class="small ${String(e.status).startsWith("ON") ? "good" : ""}">${esc(e.status)}</td>
     <td>${e.crownable ? `<button class="sm" onclick="crown(${q(e.src)},${q(e.symbol)},${q(e.title)})">Crown</button>` : ""}</td></tr>`)) +
    `<div class="muted small" style="margin-top:6px">Click a strategy for its trades and charts; hover it for the owl's explanation.</div>`;
}
function itemButtons(it) {
  const a = (act, label, cl = "") => `<button class="sm ${cl}" onclick="itemAct(${q(act)},${q(it.gid)},${q(it.symbol)},${q(it.title)})">${label}</button>`;
  let b = "";
  if (!it.champion && it.stage !== "retired") b += `<button class="sm" onclick="crown(${q(it.gid)},${q(it.symbol)},${q(it.title)})">Crown</button>`;
  if (it.stage === "deployed") b += a("recall", "Recall") + a("takeover", "Hand to Fox");
  else if (it.stage !== "retired") b += a("deploy", "Deploy");
  if (it.stage !== "retired") b += a("retire", "Retire", "danger");
  return b;
}
const VERB = {deploy: "Deploy", recall: "Recall", retire: "Retire", takeover: "Recall and hand its open trade to the Fox"};
async function itemAct(action, src, sym, title) {
  const why = prompt(`${VERB[action]}: ${title} on ${sym}.\n\nWhy? (kept in the item's history)`, `${action} by the user`);
  if (why == null) return;
  try { const r = await post("item", {action, src, symbol: sym, why}); alert(r.message); } catch (e) { alert(e.message); }
  render();
}
async function crown(src, sym, title) {
  const why = prompt(`Crown ${title} as the champion strategy for ${sym}?\n\nIt becomes the item the Fox trades ${sym} with. Why?`, "crowned by the user");
  if (why == null) return;
  try { const r = await post("item", {action: "crown", src, symbol: sym, why}); alert(r.message); }
  catch (e) {
    if (!String(e.message).includes("does not qualify")) { alert(e.message); return render(); }
    if (confirm(`${e.message}\n\nCrown it anyway? It becomes ${sym}'s champion, trades with real money, and is PINNED: the evening forge will not replace it automatically and the Fox may not recall it. You can crown another item there at any time.`)) {
      try { const r = await post("item", {action: "crown", src, symbol: sym, why, force: true}); alert(r.message); } catch (e2) { alert(e2.message); }
    }
  }
  render();
}

// ======================= Enchanted Items =======================
// One card per item: an overall ON / OFF for the item, and under it a switch for every ticker it trades.
// ON = deployed: the item watcher trades it there with real money. One item is ON per ticker.
let itemFilter = "", itemShow = "all", itemOpen = new Set();
const onoff = (on, part, act) => `<div class="onoff ${part ? "part" : ""}">
  <button class="${on && !part ? "sel on" : ""}" ${on && !part ? "disabled" : ""} onclick="${act(true)}">ON</button>
  <button class="${!on && !part ? "sel off" : ""}" ${!on && !part ? "disabled" : ""} onclick="${act(false)}">OFF</button></div>`;
async function items() {
  const c = await get("items"), s = c.summary, fg = c.forge || {};
  const f = itemFilter.trim().toUpperCase();
  const all = c.items.filter(it => it.tickers.length);
  const nOnItems = all.filter(it => it.on).length;
  const list = all.filter(it => (itemShow === "all" || (itemShow === "on") === (it.on > 0))
      && (!f || it.title.toUpperCase().includes(f) || it.tickers.some(t => t.symbol.includes(f))))
    .sort((a, b) => b.tickers.length - a.tickers.length || a.title.localeCompare(b.title));
  const tab = (k, label, n) => `<button class="seg-tab ${itemShow === k ? "on" : ""}" onclick="itemShow='${k}';render()">${label} <span class="muted">${n}</span></button>`;
  const nTk = all.reduce((n, it) => n + it.tickers.length, 0), nTkOn = all.reduce((n, it) => n + it.on, 0);
  let h = `<div class="ei-top">
    <div class="ei-stats">
      <div><b class="good">${nOnItems}</b><span>items ON</span></div>
      <div><b>${nTkOn}<span class="muted" style="font-size:14px">/${nTk}</span></b><span>ticker switches ON</span></div>
      <div><b>${s.open_trades}</b><span>trades open</span></div>
      <div><b>${s.classic}</b><span>tickers on Fox Classic</span></div>
    </div>
    ${s.paused ? '<div class="warn small">⏸ Kill switch is on: items make no new buys.</div>' : ""}
    <div class="ei-bar">
      <div class="seg">${tab("all", "All", all.length)}${tab("on", "ON", nOnItems)}${tab("off", "OFF", all.length - nOnItems)}</div>
      <input id="ifilter" placeholder="Search item or ticker" value="${esc(itemFilter)}">
      <span class="ei-tested muted small">backtests as of ${c.retest_ts ? esc(new Date(c.retest_ts).toLocaleString([], {weekday:"short", day:"2-digit", month:"short", hour:"2-digit", minute:"2-digit"})) : "–"}
        <button class="sm" onclick="retestItems(this)">↻ Re-test now</button></span>
    </div></div>`;
  h += list.map(it => {
    const n = it.tickers.length, part = it.on > 0 && it.on < n;
    const subs = it.tickers.map(t => {
      const k = it.gid + "|" + t.symbol, open = itemOpen.has(k);
      const tags = [t.champion ? '<span class="tag gold">♛ champion</span>' : (t.former ? '<span class="tag">backup</span>' : ""),
                    t.pinned ? '<span class="tag">📌 pinned</span>' : "", !t.on && t.user_off ? '<span class="tag warn">off by you</span>' : "",
                    t.target === true ? `<span class="tag good" title="${esc(t.target_why)}">🎯 target</span>` : t.target === false ? '<span class="tag muted" title="The Fox only puts items to work on tickers he is targeting">not a target</span>' : "",
                    t.open_trade ? `<span class="tag blue">trade open · ${t.open_trade.qty} @ ${num(t.open_trade.entry)}</span>` : ""].join("");
      const r = t.now;
      const edge = !r ? `<div class="ei-edge muted small">not tested</div>` : r.error ? `<div class="ei-edge warn small" title="${esc(r.error)}">no test</div>`
        : `<div class="ei-edge" title="${esc(r.beats ? "beats " + r.vs_title : "does not beat " + r.vs_title + ": " + r.missing)}">
             <b class="${r.beats ? "good" : "warn"}">${r.beats ? "✓" : "⚠"} ${r.edge > 0 ? "+" : ""}${num(r.edge, 1)}</b>
             <span class="muted">vs ${esc(r.vs_title)}</span></div>`;
      return `<div class="ei-sub ${t.on ? "is-on" : ""}">
        <div class="ei-main" onclick="itemDetails(${q(k)})"><b class="ei-sym">${esc(t.symbol)}</b><span class="ei-meta">${tags}</span>
          <span class="ei-more muted">${open ? "▾" : "▸"}</span></div>
        <div class="ei-right"><button class="sm ei-rep" title="Backtest report: ${esc(it.title)} on ${esc(t.symbol)}" onclick="results(${q(it.gid)},${q(t.symbol)})">📈</button>${edge}${onoff(t.on, false, v => `toggleItem(${v},${q(it.gid)},${q(t.symbol)},${q(it.title)})`)}</div>
        ${open ? `<div class="ei-detail small">
          ${t.target === true ? `<div class="good">🎯 The Fox is targeting ${esc(t.symbol)}: ${esc(t.target_why)}</div>` : t.target === false ? `<div class="muted">Not a target now (no War Council budget for its sector, no shares of his own): the Fox keeps items OFF here. Your own switch still works.</div>` : ""}
          ${r && !r.error ? `<div class="ei-now">
            <div class="ei-verdict ${r.beats ? "good" : "warn"}">${r.beats ? `✓ Beats ${esc(r.vs_title)} on the latest backtest` : `⚠ Does not beat ${esc(r.vs_title)}: ${esc(r.missing)}`}</div>
            <div class="ei-grid">
              <div><span>Edge</span><b class="${r.edge >= 0 ? "good" : "bad"}">${r.edge > 0 ? "+" : ""}${num(r.edge, 1)}</b></div>
              <div><span>Score</span><b>${num(r.score, 1)}</b><i>vs ${num(r.vs_score, 1)}</i></div>
              <div><span>Out-of-sample</span><b class="${r.oos > 0 ? "" : "bad"}">${num(r.oos, 1)}</b><i>vs ${num(r.vs_oos, 1)}</i></div>
              <div><span>Return</span><b class="${cls(r.ret)}">${pct(r.ret, 1)}</b><i>buy & hold ${pct(r.bh, 1)}</i></div>
              <div><span>Win rate</span><b>${r.win == null ? "–" : Math.round(r.win) + "%"}</b><i>${r.trades} trades (${r.oos_trades} oos)</i></div>
              <div><span>Max drawdown</span><b>${num(r.dd, 1)}%</b></div>
            </div>
            <p class="muted">Backtest ${esc(r.from)} → ${esc(r.to)} · compared with what trades ${esc(t.symbol)} otherwise (${esc(r.vs_title)}) on the same history</p></div>`
          : `<p class="muted">${r ? esc(r.error) : "Not re-tested yet."}</p>`}
          <p class="muted">${t.on ? "ON" : "OFF"} since ${esc(when(t.since))}${t.by ? " by " + esc(t.by) : ""}${t.why ? ": " + esc(t.why) : ""}</p>
          <div class="btns" style="margin-top:6px"><button class="sm" onclick="results(${q(it.gid)},${q(t.symbol)})">Backtest results</button>
            ${t.open_trade ? `<button class="sm" onclick="itemAct('takeover',${q(it.gid)},${q(t.symbol)},${q(it.title)})">Hand trade to Fox</button>` : ""}</div></div>` : ""}
      </div>`;
    }).join("");
    const ko = "item|" + it.gid, about = itemOpen.has(ko);
    return `<div class="ei-card ${it.on ? "is-on" : ""}">
      <div class="ei-head">
        <div class="ei-main" onclick="itemDetails(${q(ko)})"><span class="ei-ic">${esc(it.icon)}</span>
          <div class="ei-text"><div class="ei-name">${esc(it.title)}</div>
            <div class="ei-meta">${esc(it.kind_name)} · ${esc(it.tf)} · ${esc(it.gid)}
              <span class="tag ${n > 1 ? "gold" : ""}">${n > 1 ? `used on ${n} tickers` : "1 ticker"}</span>
              <span class="tag ${it.on ? "good" : ""}">${it.on}/${n} ON</span></div></div>
          <span class="ei-more muted">${about ? "▾" : "▸"}</span></div>
        <div class="ei-master">${it.home ? `<button class="sm" title="Backtest report on ${esc(it.home)}, where it was bred" onclick="results(${q(it.gid)},${q(it.home)})">📈 Report</button>` : ""}
          <span class="muted small">${part ? "partly ON" : "all tickers"}</span>
          ${onoff(it.on > 0, part, v => `toggleWhole(${v},${q(it.gid)},${q(it.title)},${n})`)}</div>
        ${about ? `<div class="ei-detail small"><p class="muted">Origin: ${esc(it.origin.text)}</p>${it.lore ? `<p>${esc(it.lore)}</p>` : ""}<details><summary class="muted">Rules</summary>${esc(it.rules)}</details></div>` : ""}
      </div>
      <div class="ei-subs">${subs}</div></div>`;
  }).join("") || `<div class="card muted">${all.length ? "Nothing matches." : "No enchanted items yet: the Fox forges them from the Warden's blueprints."}</div>`;
  const ch = c.challengers, bar = c.bar, nq = ch.filter(x => x.qualifies).length;
  h += `<details class="card ei-chal"><summary><b class="gold">Waiting to be crowned</b> <span class="muted">${ch.length} challengers · ${nq} qualify</span></summary>
    <div class="muted small" style="margin:8px 0">Must beat the ticker's champion by ${bar.beat_by} with ≥${bar.min_trades} trades (${bar.min_oos} out-of-sample)${Object.keys(bar.by_tf||{}).length ? "; shorter charts: " + Object.entries(bar.by_tf).map(([t,[a,b]]) => `${t} ≥${a} (${b})`).join(", ") : ""}. Crowning turns it ON.
      <button class="sm" style="margin-left:8px" onclick="doAct('forge','Start the Fox\\'s forge on the Warden\\'s last hunt now?')">⚒ Forge now</button>
      <span>forge ${esc(fg.state || "–")} ${when(fg.ts)}</span></div>` +
    table(["Challenger", "Ticker", ["Score", 1], ["Champion", 1], "Verdict", ""], ch.sort((a, b) => b.qualifies - a.qualifies).map(x =>
    `<tr><td>${esc(x.icon)} <span class="tap" onclick="results(${q(x.src)},${q(x.symbol)})">${esc(x.title)}</span></td><td>${esc(x.symbol)}</td>
     <td class="num">${num(x.score)}</td><td class="num">${num(x.champ)}</td>
     <td class="small">${x.qualifies ? '<span class="good">qualifies</span>' : `<span class="muted">${esc(x.missing)}</span>`}</td>
     <td>${x.qualifies ? `<button class="sm primary" onclick="crown(${q(x.src)},${q(x.symbol)},${q(x.title)})">Crown</button>` : ""}</td></tr>`)) + `</details>`;
  const keep = document.querySelector(".ei-chal")?.open;
  $("#main").innerHTML = h;
  if (keep) document.querySelector(".ei-chal").open = true;
  const fi = $("#ifilter");
  fi.oninput = () => { itemFilter = fi.value; clearTimeout(window._ift); window._ift = setTimeout(() => render().then(() => { const n = $("#ifilter"); if (n) { n.focus(); n.setSelectionRange(n.value.length, n.value.length); } }), 250); };
}
async function toggleWhole(on, gid, title, n) {
  if (!confirm(on ? `Turn ${title} ON for all ${n} of its tickers?\n\nIt will trade each of them with real money by its rules (guards, wards and the Oath apply).`
                  : `Turn ${title} OFF for all its tickers?\n\nNo new buys anywhere. Open trades still exit by its rules. The Fox won't turn it back on.`)) return;
  const why = on ? "turned on for all tickers by the user" : "turned off for all tickers by the user";
  try {
    let r = await post("item", {action: on ? "item_on" : "item_off", src: gid, why});
    if (on && r.conflicts && r.conflicts.length) {
      const list = r.conflicts.map(x => `${x.symbol}: ${x.title}`).join("\n");
      if (confirm(`${r.changed.length ? r.message + "\n\n" : ""}Another item is ON for:\n${list}\n\nTurn those OFF and this one ON there too?`))
        r = await post("item", {action: "item_on", src: gid, why, replace: true});
    }
    if (r.skipped && r.skipped.length) alert(r.message);
  } catch (e) { alert(e.message); }
  render();
}
async function retestItems(btn) {
  btn.disabled = true; btn.textContent = "testing…";
  try { await post("item", {action: "retest"}); } catch (e) { alert(e.message); }
  render();
}
function itemDetails(k) { itemOpen.has(k) ? itemOpen.delete(k) : itemOpen.add(k); render(); }
async function toggleItem(on, gid, sym, title) {
  const msg = on ? `Turn ON ${title} for ${sym}?\n\nIt will trade ${sym} with real money by its rules (guards, wards and the Oath apply).`
                 : `Turn OFF ${title} for ${sym}?\n\nNo new buys. An open trade still exits by its rules. The Fox won't turn it back on.`;
  if (!confirm(msg)) return;
  const why = on ? "turned on by the user" : "turned off by the user";
  const send = replace => post("item", {action: on ? "deploy" : "recall", src: gid, symbol: sym, why, replace});
  try { await send(false); }
  catch (e) {
    if (on && String(e.message).includes("already ON for")) {
      if (confirm(`${e.message.split(":")[0]}.\n\nTurn that one OFF and this one ON?`)) { try { await send(true); } catch (e2) { alert(e2.message); } }
    } else alert(e.message);
  }
  render();
}

// ======================= Workshop =======================
let W = null, labBusy = false;
async function workshop() {
  const w = W = await get("workshop");
  const fam = Object.entries(w.families).map(([f, d]) => `<label class="small" style="display:block;padding:3px 0">
      <input type="checkbox" name="fam" value="${esc(f)}" ${["ma", "rsi", "bollinger"].includes(f) ? "checked" : ""} style="min-height:0"> <b>${esc(f)}</b> <span class="muted">${esc(d)}</span></label>`).join("");
  const opts = (xs, sel) => xs.map(x => `<option ${x === sel ? "selected" : ""}>${esc(x)}</option>`).join("");
  let h = `<div class="grid2"><div class="card"><h2>⚗ The tool: breed a strategy</h2>
      <div class="btns"><label>Ticker <input id="w-sym" list="w-syms" value="${esc(w.tickers[0] || "")}" style="width:110px" autocapitalize="characters"></label>
        <datalist id="w-syms">${w.tickers.map(t => `<option value="${esc(t)}">`).join("")}</datalist>
        <label>Style <select id="w-style">${Object.keys(w.styles).map(s => `<option value="${esc(s)}" title="${esc(w.styles[s])}">${esc(s)}</option>`).join("")}</select></label>
        <label>Trade on <select id="w-tf">${opts(w.tfs, "1d")}</select></label>
        <label>Trend filter <select id="w-flt">${opts(["none", ...w.tfs], "none")}</select></label></div>
      <div class="muted small" style="margin:8px 0 4px">Indicator families (pick 2-4; uptrend_swing: one trend + oscillators; multi_tf: 2-3 timeframes, each with its own rules from these families, buying when they agree)</div>
      <div class="scroll" style="max-height:200px;border:1px solid var(--edge);border-radius:8px;padding:6px">${fam}</div>
      <div class="btns" style="margin-top:8px"><button class="primary" onclick="evolveNow(this)" ${labBusy ? "disabled" : ""}>${labBusy ? "Breeding…" : "Evolve"}</button>
        <button onclick="tuneNow(this)" ${labBusy ? "disabled" : ""}>Tune the champion</button><span class="small muted" id="w-msg"></span></div></div>
    <div class="card"><h2>Workshop log</h2><div class="scroll" style="max-height:330px">` +
      w.events.map(e => `<div class="small" style="padding:3px 0;border-bottom:1px solid var(--edge)"><span class="muted">${when(e.ts)} · ${esc(e.by)} · ${esc(e.cmd)}</span>
        ${e.symbol ? `<b>${esc(e.symbol)}</b>` : ""} ${esc(e.text)}</div>`).join("") + `</div></div></div>`;
  h += `<div class="card"><h2>🗺 Treasure Map: work backwards from your trades</h2>
      <div class="small muted" style="margin-bottom:6px">Mark on a chart where you would have bought ▲ and sold ▼. The search then tries millions of indicator
        combinations and lists the ones whose signals land closest to your arrows, replayed as whole strategies you can save.</div>
      <div class="btns"><label>Ticker <input id="tm-sym" list="w-syms" value="${esc(w.tickers[0] || "")}" style="width:110px" autocapitalize="characters"></label>
        <label>Bars <select id="tm-tf">${opts(w.tfs, "1d")}</select></label>
        <button class="primary" onclick="treasureMap($('#tm-sym').value.trim().toUpperCase(), $('#tm-tf').value)">Open the map</button></div></div>`;
  h += `<div class="card"><h2>Lab runs</h2>` + table(["Run", "Ticker", "Families", "Bars", ["Trades", 1], ["Score", 1], ["Out-of-sample", 1], ["Champion", 1], "Verdict", "By", ""], w.lab.map(r =>
    `<tr><td class="small"><span class="tap" onclick="results(${q(r.id)},${q(r.symbol)})">${esc(r.id)}</span><br><span class="muted">${when(r.ts)}</span></td>
     <td><b>${esc(r.symbol)}</b></td><td class="small">${esc((r.families || []).join("+"))}${r.filters?.length ? ` · filter ${esc(r.filters.join(","))}` : ""}${r.style && r.style !== "free" ? ` · ${esc(r.style)}` : ""}</td>
     <td>${esc(r.tf)}</td><td class="num">${r.trades ?? "–"} <span class="muted small">(${r.oos_trades ?? 0})</span></td><td class="num">${num(r.score)}</td><td class="num">${num(r.oos)}</td>
     <td class="num">${num(r.champion_score)}</td><td>${r.beats ? '<span class="pill good">beats</span>' : '<span class="pill">holds</span>'}</td><td class="small">${esc(r.by)}</td>
     <td><button class="sm" onclick="handIn(${q(r.id)},${q(r.symbol)})">Hand in…</button></td></tr>`)) + `</div>`;
  $("#main").innerHTML = h;
}
async function labJob(r, label) {
  labBusy = true; $("#w-msg").textContent = `${label}… this can take a few minutes`;
  await job(r.job, j => {
    labBusy = false;
    if (j.state === "failed") alert(`${label} failed: ${j.error}`);
    else { const x = j.result || {}; alert(`${label} done${x.id ? ` (${x.id})` : ""}: score ${num(x.score)} vs the champion's ${num(x.champion_score)} → ${x.beats ? "BEATS the champion" : "the champion holds"}`); }
  });
  if (tab === "workshop") render();
}
async function evolveNow() {
  const fams = [...document.querySelectorAll("input[name=fam]:checked")].map(x => x.value);
  if (!fams.length) return alert("pick at least one indicator family");
  const flt = $("#w-flt").value;
  try { const r = await post("workshop/evolve", {symbol: $("#w-sym").value.trim(), families: fams, tf: $("#w-tf").value,
                                                 filters: flt === "none" ? [] : [flt], style: $("#w-style").value});
        labJob(r, "Evolve"); $("main button.primary").disabled = true; }
  catch (e) { alert(e.message); }
}
async function tuneNow() {
  const sym = $("#w-sym").value.trim(); if (!confirm(`Tune ${sym}'s champion (small changes to its numbers, judged on the same history)?`)) return;
  try { labJob(await post("workshop/tune", {symbol: sym}), "Tune"); } catch (e) { alert(e.message); }
}
async function handIn(id, sym) {
  const title = prompt(`Hand in ${id} (${sym}) to the Warden as an item. Give it a name:`); if (!title) return;
  const lore = prompt("A line of lore (how it fights), optional:", "") ?? "";
  try { const r = await post("workshop/handin", {lab_id: id, title, lore}); alert(r.message); } catch (e) { alert(e.message); }
  render();
}

// ======================= Treasure Map (work backwards from your arrows; dreadfox/treasure.py) =======================
let TM = null;
async function treasureMap(sym, tf) {
  if (!sym) return alert("pick a ticker");
  modal(`<div class="muted">Loading ${esc(sym)} ${esc(tf)} bars…</div>`);
  let d; try { d = await get(`treasure?sym=${encodeURIComponent(sym)}&tf=${encodeURIComponent(tf)}`); }
  catch (e) { return modal(`<span class="err">${esc(e.message)}</span>`); }
  if (d.dates.length < 2) return modal(`<span class="err">No stored ${esc(tf)} bars for ${esc(sym)} yet.</span>`);
  const n = d.dates.length, pos = {}; d.dates.forEach((x, i) => pos[x] = i);
  TM = {d, sym, tf, n, pos, buys: new Set(d.buys.map(x => pos[x]).filter(i => i != null)),
        sells: new Set(d.sells.map(x => pos[x]).filter(i => i != null)), mode: "buy",
        v0: Math.max(0, n - 260), v1: n - 1, overlay: null, sel: null, saveT: null, poll: null};
  const tfo = d.tfs.map(x => `<option ${x === tf ? "selected" : ""}>${esc(x)}</option>`).join("");
  modal(`<h2 class="t" style="font-size:17px">🗺 Treasure Map · ${esc(sym)}
      <select onchange="treasureMap(${q(sym)}, this.value)" style="min-height:30px">${tfo}</select>
      <span class="small muted" style="font-weight:normal">${tf.startsWith("24h:") ? "24h: with pre-market, after-hours and overnight candles (shaded); fits may trade then too"
        : tf === "1d" ? "" : "regular hours only" + (d.tfs.includes("24h:" + tf) ? `; pick 24h:${esc(tf)} for the extended-hours candles` : "")}</span></h2>
    <div class="btns" style="margin:4px 0 6px">
      <span class="seg"><button id="tm-m-buy" onclick="tmMode('buy')">▲ Buy</button><button id="tm-m-sell" onclick="tmMode('sell')">▼ Sell</button><button id="tm-m-erase" onclick="tmMode('erase')">✖ Erase</button></span>
      <button onclick="tmZoom(0.5)" title="zoom in">＋</button><button onclick="tmZoom(2)" title="zoom out">－</button><button onclick="tmAll()">All</button>
      <span class="small muted" id="tm-count"></span>
      <button onclick="tmClear()" class="sm">Clear arrows…</button></div>
    <div class="small muted">Click (or tap) a bar to place the arrow; click it again to remove it. Scroll to zoom, drag to move along.
      Mark every trade you would want in the stretch you mark: signals where you put no arrow count against a fit.</div>
    <div id="tm-box" style="position:relative;margin-top:6px"><canvas id="tm-cv" style="width:100%;height:380px;display:block;touch-action:none;cursor:crosshair;background:#120e19;border-radius:8px"></canvas>
      <div class="tip" id="tm-tip" style="position:absolute;pointer-events:none;background:#000c;border:1px solid var(--edge);border-radius:6px;padding:4px 7px;font-size:12px;display:none;white-space:nowrap"></div></div>
    <input type="range" id="tm-pan" min="0" max="${n - 1}" value="${n - 1}" style="width:100%" oninput="tmPan(+this.value)">
    <div id="tm-live" class="card" style="background:var(--bg);margin:6px 0"></div>
    <div class="btns" style="margin-top:6px"><label>Hit within <select id="tm-tol" onchange="tmSaveSoon()">${[0, 1, 2, 3, 5].map(x => `<option value="${x}" ${x === 2 ? "selected" : ""}>${x} bar${x === 1 ? "" : "s"}</option>`).join("")}</select></label>
      <label>Search for <select id="tm-bud"><option value="30">30 s</option><option value="60" selected>1 min</option><option value="180">3 min</option><option value="600">10 min</option></select></label>
      <button class="primary" id="tm-go" onclick="tmSearch()">Find my pattern</button><span class="small" id="tm-st"></span></div>
    <div id="tm-res"></div>`);
  tmMode("buy");
  TM.live = d.live; tmLive();
  const cv = $("#tm-cv");
  let drag = null;
  cv.onpointerdown = e => { cv.setPointerCapture(e.pointerId); drag = {x: e.clientX, v0: TM.v0, v1: TM.v1, moved: false}; };
  cv.onpointermove = e => {
    if (drag) {
      const r = cv.getBoundingClientRect(), dx = e.clientX - drag.x;
      if (Math.abs(dx) > 4) drag.moved = true;
      if (drag.moved) { const span = drag.v1 - drag.v0, shift = Math.round(-dx / tmPlotW(r.width) * span);
                        tmView(drag.v0 + shift, drag.v1 + shift); }
    }
    tmHover(e);
  };
  cv.onpointerup = e => { if (drag && !drag.moved) tmClick(e); drag = null; };
  cv.onpointerleave = () => { $("#tm-tip").style.display = "none"; TM.hover = null; tmDraw(); };
  cv.onwheel = e => { e.preventDefault(); const i = tmIndexAt(e); tmZoom(e.deltaY > 0 ? 1.25 : 0.8, i); };
  if (!window._tmResize) { window._tmResize = true; window.addEventListener("resize", () => TM && $("#tm-cv") && tmDraw()); }
  tmDraw();
  if (d.result) tmShowResult(d.result);
  if ((d.status || {}).state === "running") tmPoll();
}
const TM_L = 64, TM_R = 10, TM_T = 10, TM_B = 24;
function tmPlotW(w) { return w - TM_L - TM_R; }
function tmView(a, b) {
  const span = b - a; a = Math.max(0, Math.min(a, TM.n - 1 - span)); b = a + span;
  if (b > TM.n - 1) { b = TM.n - 1; a = Math.max(0, b - span); }
  TM.v0 = a; TM.v1 = b; $("#tm-pan").value = b; tmDraw();
}
function tmPan(b) { tmView(b - (TM.v1 - TM.v0), b); }
function tmZoom(f, at) {
  const span = TM.v1 - TM.v0, ns = Math.max(15, Math.min(TM.n - 1, Math.round(span * f)));
  const c = at ?? Math.round((TM.v0 + TM.v1) / 2), k = (c - TM.v0) / (span || 1);
  tmView(Math.round(c - ns * k), Math.round(c - ns * k) + ns);
}
function tmAll() { tmView(0, TM.n - 1); }
function tmMode(m) { TM.mode = m; for (const k of ["buy", "sell", "erase"]) { const b = $("#tm-m-" + k); if (b) b.classList.toggle("primary", k === m); } }
function tmIndexAt(e) {
  const cv = $("#tm-cv"), r = cv.getBoundingClientRect(), x = e.clientX - r.left;
  const span = TM.v1 - TM.v0; return Math.max(TM.v0, Math.min(TM.v1, Math.round(TM.v0 + (x - TM_L) / tmPlotW(r.width) * span)));
}
function tmClick(e) {
  const i = tmIndexAt(e), set = TM.mode === "sell" ? TM.sells : TM.buys;
  if (TM.mode === "erase") { TM.buys.delete(i); TM.sells.delete(i); }
  else if (set.has(i)) set.delete(i);
  else { set.add(i); (TM.mode === "sell" ? TM.buys : TM.sells).delete(i); }
  tmDraw(); tmSaveSoon();
}
function tmClear() { if (!confirm("Remove every arrow on this chart?")) return; TM.buys.clear(); TM.sells.clear(); tmDraw(); tmSaveSoon(); }
function tmSaveSoon() {
  clearTimeout(TM.saveT); TM.saving = "saving…"; tmDraw();
  TM.saveT = setTimeout(async () => {
    TM.saveT = null;
    const ds = s => [...s].sort((a, b) => a - b).map(i => TM.d.dates[i]);
    try { const r = await post("treasure/marks", {symbol: TM.sym, tf: TM.tf, buys: ds(TM.buys), sells: ds(TM.sells), tol: +($("#tm-tol")?.value ?? 2)});
          TM.saving = null; TM.live = r.live; tmLive(); }
    catch (e) { TM.saving = "NOT saved: " + e.message; }
    tmDraw();
  }, 600);
}
function tmHover(e) {
  const i = tmIndexAt(e), d = TM.d; TM.hover = i; tmDraw();
  const tip = $("#tm-tip"), box = $("#tm-box").getBoundingClientRect();
  tip.innerHTML = `<b>${esc(when(d.dates[i]))}</b><br>O ${num(d.o[i])} H ${num(d.h[i])}<br>L ${num(d.l[i])} C ${num(d.c[i])}` +
    (TM.buys.has(i) ? "<br>▲ your buy" : "") + (TM.sells.has(i) ? "<br>▼ your sell" : "");
  tip.style.display = "block";
  const x = e.clientX - box.left; tip.style.left = Math.min(x + 14, box.width - tip.offsetWidth - 4) + "px"; tip.style.top = "8px";
}
function tmDraw() {
  const cv = $("#tm-cv"); if (!cv || !TM) return;
  const dpr = window.devicePixelRatio || 1, W = cv.clientWidth, H = cv.clientHeight;
  cv.width = W * dpr; cv.height = H * dpr; const g = cv.getContext("2d"); g.scale(dpr, dpr); g.clearRect(0, 0, W, H);
  const d = TM.d, a = TM.v0, b = TM.v1, span = Math.max(1, b - a);
  let lo = Infinity, hi = -Infinity;
  for (let i = a; i <= b; i++) { lo = Math.min(lo, d.l[i]); hi = Math.max(hi, d.h[i]); }
  const pad = (hi - lo) * 0.08 || 1; lo -= pad; hi += pad;
  const X = i => TM_L + tmPlotW(W) * (i - a) / span, Y = v => TM_T + (H - TM_T - TM_B) * (1 - (v - lo) / (hi - lo));
  g.font = "11px monospace"; g.fillStyle = "#a08f9f"; g.strokeStyle = "#2e2540"; g.lineWidth = 1;
  for (let k = 0; k <= 4; k++) { const v = lo + (hi - lo) * k / 4, y = Y(v);
    g.beginPath(); g.moveTo(TM_L, y); g.lineTo(W - TM_R, y); g.stroke(); g.textAlign = "right"; g.fillText(num(v), TM_L - 6, y + 4); }
  for (let k = 0; k <= 4; k++) { const i = Math.round(a + span * k / 4);
    g.textAlign = k === 0 ? "left" : k === 4 ? "right" : "center"; g.fillText(String(d.dates[i]).replace("T", " ").slice(0, 16), X(i), H - 6); }
  if (d.warmup > a) { g.fillStyle = "#ffffff08"; g.fillRect(TM_L, TM_T, Math.max(0, X(Math.min(d.warmup, b)) - TM_L), H - TM_T - TM_B); }
  if (d.ext && d.ext.length) {                                    // pre-market / after-hours / overnight: shaded
    const ext = d._extSet || (d._extSet = new Set(d.ext)), hw = tmPlotW(W) / (span + 1) / 2; g.fillStyle = "#4a6fa51c";
    for (let i = a; i <= b; i++) { if (!ext.has(i)) continue; let j = i; while (j + 1 <= b && ext.has(j + 1)) j++;
      const x0 = Math.max(TM_L, X(i) - hw), x1 = Math.min(W - TM_R, X(j) + hw); g.fillRect(x0, TM_T, x1 - x0, H - TM_T - TM_B); i = j; } }
  const bw = tmPlotW(W) / (span + 1);
  if (bw >= 3) {                                                   // candles
    for (let i = a; i <= b; i++) {
      const up = d.c[i] >= d.o[i], x = X(i); g.strokeStyle = g.fillStyle = up ? "#5aa874" : "#c0504a";
      g.beginPath(); g.moveTo(x, Y(d.h[i])); g.lineTo(x, Y(d.l[i])); g.stroke();
      const y1 = Y(Math.max(d.o[i], d.c[i])), y2 = Y(Math.min(d.o[i], d.c[i])), w = Math.max(1, bw * 0.6);
      g.fillRect(x - w / 2, y1, w, Math.max(1, y2 - y1));
    }
  } else {                                                         // too many bars: the close line
    g.strokeStyle = "#cfd8e3"; g.lineWidth = 1.5; g.beginPath();
    for (let i = a; i <= b; i++) { const x = X(i), y = Y(d.c[i]); i === a ? g.moveTo(x, y) : g.lineTo(x, y); } g.stroke();
  }
  const tri = (x, y, up, fill, stroke, size = 7) => {
    g.beginPath();
    if (up) { g.moveTo(x, y + 3); g.lineTo(x - size, y + 3 + size * 1.6); g.lineTo(x + size, y + 3 + size * 1.6); }
    else { g.moveTo(x, y - 3); g.lineTo(x - size, y - 3 - size * 1.6); g.lineTo(x + size, y - 3 - size * 1.6); }
    g.closePath(); if (fill) { g.fillStyle = fill; g.fill(); } if (stroke) { g.strokeStyle = stroke; g.lineWidth = 2; g.stroke(); }
  };
  const oc = (TM.live || {}).outcome;                              // your arrows as trades: a line from each buy to its sell
  if (oc) {
    g.lineWidth = 1.5;
    for (const x of oc.trades) { if (x.i_out < a || x.i_in > b) continue;
      g.strokeStyle = x.ret_pct > 0 ? "#7ed95799" : "#e0524a99"; g.setLineDash(x.below_cost ? [4, 3] : []);
      g.beginPath(); g.moveTo(X(x.i_in), Y(x.px_in)); g.lineTo(X(x.i_out), Y(x.px_out)); g.stroke(); }
    if (oc.open && oc.open.i_in <= b) { g.strokeStyle = "#d9a44199"; g.setLineDash([2, 4]);
      g.beginPath(); g.moveTo(X(oc.open.i_in), Y(oc.open.px_in)); g.lineTo(X(TM.n - 1), Y(d.c[TM.n - 1])); g.stroke(); }
    g.setLineDash([]);
  }
  if (TM.overlay) {                                                // the selected strategy's real trades, hollow
    for (const m of TM.overlay) if (m.i != null && m.i >= a && m.i <= b)
      tri(X(m.i), m.kind === "buy" ? Y(d.l[m.i]) + 16 : Y(d.h[m.i]) - 16, m.kind === "buy", null, m.kind === "buy" ? "#6aa8e8" : "#e0904a", 6);
  }
  for (const i of TM.buys) if (i >= a && i <= b) tri(X(i), Y(d.l[i]), true, "#7ed957", "#0d0a12");
  for (const i of TM.sells) if (i >= a && i <= b) tri(X(i), Y(d.h[i]), false, "#e0524a", "#0d0a12");
  if (TM.hover != null && TM.hover >= a && TM.hover <= b) { g.strokeStyle = "#a08f9f"; g.setLineDash([2, 3]); g.lineWidth = 1;
    g.beginPath(); g.moveTo(X(TM.hover), TM_T); g.lineTo(X(TM.hover), H - TM_B); g.stroke(); g.setLineDash([]); }
  const c = $("#tm-count");
  if (c) c.textContent = `${TM.buys.size} buys ▲ · ${TM.sells.size} sells ▼` + (TM.saving ? ` · ${TM.saving}` : "") +
    (TM.overlay ? " · hollow = the selected strategy's trades" : "");
}
function tmLive() {
  const box = $("#tm-live"); if (!box) return;
  const L = TM.live, o = L && L.outcome;
  if (!o || (!o.count && !o.open)) {
    box.innerHTML = `<span class="small muted">Your trades show here as you mark them: each ▲ is paired with the next ▼ (filled at that bar's open, after costs).</span>`;
    tmDraw(); return;
  }
  let h = `<div><b class="gold">Your trades:</b> ${o.count} closed` + (o.count ? ` (${o.wins} won, ${o.win_rate}%) · average <b class="${cls(o.avg_pct)}">${pct(o.avg_pct)}</b> ·
    compounded <b class="${cls(o.compound_pct)}">${pct(o.compound_pct, 1)}</b>` : "") +
    (o.buy_hold_pct != null ? ` vs buy & hold <b>${pct(o.buy_hold_pct, 1)}</b> <span class="muted">(${esc(when(o.from))} → ${esc(when(o.to))})</span>` : "") +
    (o.count ? ` · best ${pct(o.best_pct, 1)} · worst ${pct(o.worst_pct, 1)} · held ${o.avg_bars} bars on average` : "") +
    (o.open ? ` · <span class="gold">1 still open: ${pct(o.open.unrealized_pct, 1)}</span>` + (o.with_open_pct != null ? ` (all in, counting it: ${pct(o.with_open_pct, 1)})` : "") : "") + `</div>`;
  if (o.below_cost) h += `<div class="small warn">${o.below_cost} sold below cost (dashed line): under the Oath the Fox would keep holding those instead.</div>`;
  if (o.unused) h += `<div class="small muted">${o.unused} arrow(s) unused: a ▲ while already holding or a ▼ while out.</div>`;
  if (o.count) h += `<details ${TM.detOpen ? "open" : ""} ontoggle="TM.detOpen = this.open"><summary class="small">Every trade (${o.count})</summary>` + table(["Bought", ["At", 1], "Sold", ["At", 1], ["Return", 1], ["Bars", 1]],
    o.trades.map(x => `<tr><td class="small">${esc(when(x.in))}</td><td class="num">${num(x.px_in)}</td><td class="small">${esc(when(x.out))}</td>
      <td class="num">${num(x.px_out)}</td><td class="num ${cls(x.ret_pct)}">${pct(x.ret_pct)}${x.below_cost ? " ⚠" : ""}</td><td class="num">${x.bars}</td></tr>`)) + `</details>`;
  const fit = (side, rs) => rs && rs.length ? `<div class="small" style="margin-top:4px"><b>${side === "buy" ? "▲ buys" : "▼ sells"}:</b> ` +
    rs.map(x => `<div style="padding-left:12px"><b>${num(x.match, 2)}</b> <span class="muted">(${x.hit}/${x.arrows} hit, ${x.signals} signals)</span> ${esc(x.rules.join(" & "))}</div>`).join("") + `</div>` : "";
  if (L.buy_fit || L.sell_fit) h += `<div style="margin-top:6px"><b class="gold">Already matching</b> <span class="small muted">(quick look at single conditions and pairs, updated as you mark;
    Find my pattern searches millions more)</span>${fit("buy", L.buy_fit)}${fit("sell", L.sell_fit)}</div>`;
  box.innerHTML = h; tmDraw();
}
async function tmSearch() {
  if (TM.buys.size < 3) return alert("Mark at least 3 buys ▲ first (sells ▼ too, ideally).");
  clearTimeout(TM.saveT);
  const ds = s => [...s].sort((a, b) => a - b).map(i => TM.d.dates[i]);
  try {
    await post("treasure/marks", {symbol: TM.sym, tf: TM.tf, buys: ds(TM.buys), sells: ds(TM.sells)});
    await post("treasure/search", {symbol: TM.sym, tf: TM.tf, budget: +$("#tm-bud").value, tol: +$("#tm-tol").value});
  } catch (e) { return alert(e.message); }
  tmPoll();
}
function tmPoll() {
  const sym = TM.sym, tf = TM.tf; $("#tm-go").disabled = true; clearInterval(TM.poll);
  TM.poll = setInterval(async () => {
    if (!TM || TM.sym !== sym || TM.tf !== tf || !$("#tm-st")) return clearInterval(TM?.poll);
    let s; try { s = await get(`treasure_status?sym=${encodeURIComponent(sym)}&tf=${encodeURIComponent(tf)}`); } catch (e) { return; }
    const best = s.best ? Object.entries(s.best).map(([side, rs]) => rs[0] ? `<br><span class="muted">best ${side} so far (${num(rs[0].match, 3)}):</span> ${esc(rs[0].rules.join(" & "))}` : "").join("") : "";
    if (s.state === "running") {
      $("#tm-st").innerHTML = `⛏ ${esc(s.stage || "")}${s.side ? ` (${esc(s.side)} rules)` : ""} · ${(s.tested || 0).toLocaleString()} combinations tried` +
        (s.rate ? ` · ${(+s.rate).toLocaleString()}/s` : "") + (s.library ? ` · ${s.library.toLocaleString()} conditions` : "") +
        (s.elapsed != null ? ` · ${Math.round(s.elapsed)} of ${s.budget_s} s` : "") + best;
      return;
    }
    clearInterval(TM.poll); $("#tm-go").disabled = false;
    if (s.state === "failed") { $("#tm-st").innerHTML = `<span class="err">${esc(s.error || "failed")}</span>`; return; }
    $("#tm-st").textContent = s.state === "done" ? `done: ${(s.tested || 0).toLocaleString()} combinations in ${s.seconds} s (${(s.rate || 0).toLocaleString()}/s)` : "";
    try { const d = await get(`treasure?sym=${encodeURIComponent(sym)}&tf=${encodeURIComponent(tf)}`); if (d.result) tmShowResult(d.result); } catch (e) {}
  }, 1000);
}
function tmShowResult(r) {
  TM.result = r;
  const m = x => x ? `${x.hit}/${x.arrows}` : "–";
  let h = `<h2 class="t" style="margin-top:14px">Closest fits: whole strategies (best buy rules × best sell rules, replayed with the Oath)</h2>
    <div class="small muted">${(r.tested || 0).toLocaleString()} combinations of ${r.library.toLocaleString()} conditions tried in ${r.seconds} s · judged ${esc(when(r.from))} → ${esc(when(r.to))}` +
    ` · a hit = within ${r.tol} bar${r.tol === 1 ? "" : "s"}` + (r.holdout_from ? ` · arrows from ${esc(when(r.holdout_from))} were held out (never seen by the search)` : " · too few arrows to hold some out (6+ needed)") +
    (r.ignored_early ? ` · ${r.ignored_early} arrow(s) in the warm-up stretch ignored` : "") + `. Click a row to see its trades (hollow) over your arrows.</div>`;
  h += table(["#", ["Match", 1], ["Held-out", 1], ["Buys hit", 1], ["Sells hit", 1], ["Trades", 1], ["Return", 1], ["Buy & hold", 1], ["Max DD", 1], "Rules", ""],
    (r.strategies || []).map((s, k) => `<tr class="tmrow" style="cursor:pointer" id="tm-r${k}" onclick="tmPick(${k})"><td>${k + 1}</td><td class="num"><b>${num(s.match, 3)}</b></td><td class="num">${s.test_match == null ? "–" : num(s.test_match, 3)}</td>
      <td class="num">${m(s.buys)}</td><td class="num">${m(s.sells)}</td><td class="num">${s.trades}${s.open ? "+1" : ""}</td><td class="num ${cls(s.total_return_pct)}">${pct(s.total_return_pct, 1)}</td>
      <td class="num">${pct(s.buy_hold_pct, 1)}</td><td class="num">${num(s.max_drawdown_pct, 1)}%</td><td class="small">${esc(s.rules)}</td>
      <td><button class="sm" onclick="event.stopPropagation();tmSave(${k + 1})">Save → Warden</button></td></tr>`));
  const rules = (side, rs) => `<details style="margin-top:8px"><summary class="gold">Best ${side} rules on their own (${rs.length})</summary>` +
    table([["Match", 1], ["Held-out", 1], ["Hit", 1], ["Signals", 1], ["Avg bars off", 1], "All of these at a bar's close"],
      rs.map(x => `<tr><td class="num">${num(x.match, 3)}</td><td class="num">${x.test ? num(x.test.match, 3) : "–"}</td><td class="num">${Math.round(x.recall * 100)}%</td>
        <td class="num">${x.signals}</td><td class="num">${num(x.avg_off, 1)}</td><td class="small">${esc(x.rules.join("  &  "))}</td></tr>`)) + `</details>`;
  if (r.buy_rules) h += rules("buy", r.buy_rules);
  if (r.sell_rules) h += rules("sell", r.sell_rules);
  $("#tm-res").innerHTML = h;
  if ((r.strategies || []).length) tmPick(0);
}
function tmPick(k) {
  const s = TM.result.strategies[k]; TM.overlay = s.marks; TM.sel = k;
  document.querySelectorAll("#tm-res tr.tmrow").forEach((tr, j) => tr.style.background = j === k ? "var(--select)" : "");
  tmDraw();
}
async function tmSave(rank) {
  try { const r = await post("treasure/save", {symbol: TM.sym, tf: TM.tf, rank}); alert(r.message); }
  catch (e) { alert(e.message); }
}

// ======================= Results (the desktop's "Trades & results" window) =======================
let CW = 1000;                                                    // the chart width in pixels (set from the dialog)
function lineChart(id, labels, series, marks, fmt, height = 260) {
  const all = series.flatMap(s => s.data).concat((marks || []).map(m => m.px)).filter(v => v != null);
  if (labels.length < 2 || !all.length) return `<div class="muted">no bars</div>`;
  let lo = Math.min(...all), hi = Math.max(...all); const pad = (hi - lo) * 0.06 || 1; lo -= pad; hi += pad;
  const W = CW, H = height, L = 64, R = 10, T = 8, B = 24, n = labels.length;
  const X = i => L + (W - L - R) * i / (n - 1), Y = v => T + (H - T - B) * (1 - (v - lo) / (hi - lo));
  let s = `<svg viewBox="0 0 ${W} ${H}" style="height:${H}px">`;
  for (let g = 0; g <= 4; g++) { const v = lo + (hi - lo) * g / 4;
    s += `<line x1="${L}" x2="${W - R}" y1="${Y(v)}" y2="${Y(v)}" stroke="#2e2540" stroke-width="1"/><text x="${L - 6}" y="${Y(v) + 4}" text-anchor="end" fill="#a08f9f" font-size="11">${esc(fmt(v))}</text>`; }
  for (let g = 0; g <= 4; g++) { const i = Math.round((n - 1) * g / 4);
    s += `<text x="${X(i)}" y="${H - 6}" text-anchor="${g === 0 ? "start" : g === 4 ? "end" : "middle"}" fill="#a08f9f" font-size="11">${esc(String(labels[i]).slice(0, 10))}</text>`; }
  for (const se of series)
    s += `<polyline fill="none" stroke="${se.color}" stroke-width="2" points="${se.data.map((v, i) => v == null ? "" : `${X(i).toFixed(1)},${Y(v).toFixed(1)}`).join(" ")}"/>`;
  for (const m of marks || []) {
    const x = X(m.i), y = Y(m.px), up = m.kind === "buy";
    s += `<path d="M${x - 6},${up ? y + 12 : y - 12} L${x + 6},${up ? y + 12 : y - 12} L${x},${up ? y + 2 : y - 2} Z" fill="${up ? "#7ed957" : "#e0524a"}" stroke="#0d0a12" stroke-width="1"/>`;
  }
  s += `<line class="xh" x1="0" x2="0" y1="${T}" y2="${H - B}" stroke="#a08f9f" stroke-dasharray="2 3" visibility="hidden"/>`;
  return `<div class="chart" id="${id}">${s}</svg><div class="tip"></div></div>`;
}
function hoverChart(id, labels, series, fmt) {                     // crosshair + tooltip
  const box = document.getElementById(id); if (!box) return;
  const svg = box.querySelector("svg"), tip = box.querySelector(".tip"), xh = svg.querySelector(".xh"), n = labels.length;
  const L = 64, R = 10, W = CW;
  svg.onmousemove = e => {
    const r = svg.getBoundingClientRect(), vx = (e.clientX - r.left) / r.width * W;
    const i = Math.max(0, Math.min(n - 1, Math.round((vx - L) / (W - L - R) * (n - 1))));
    const x = L + (W - L - R) * i / (n - 1);
    xh.setAttribute("x1", x); xh.setAttribute("x2", x); xh.setAttribute("visibility", "visible");
    tip.innerHTML = `<b>${esc(labels[i])}</b><br>` + series.map(s => `<span style="color:${s.color}">■</span> ${esc(s.name)} ${fmt(s.data[i])}`).join("<br>");
    tip.style.display = "block";
    const px = e.clientX - box.getBoundingClientRect().left;
    tip.style.left = Math.min(px + 14, box.clientWidth - tip.offsetWidth - 4) + "px"; tip.style.top = "8px";
  };
  svg.onmouseleave = () => { tip.style.display = "none"; xh.setAttribute("visibility", "hidden"); };
}
async function results(src, sym) {
  modal(`<div class="muted">Replaying the strategy on ${esc(sym)}…</div>`);
  CW = Math.max(300, $("#modal .dialog").clientWidth - 40);
  let r; try { r = await get(`results?src=${encodeURIComponent(src)}&sym=${encodeURIComponent(sym)}`); }
  catch (e) { return modal(`<span class="err">Could not replay this strategy: ${esc(e.message)}</span>`); }
  const s = r.stats || {}, full = (s.strategy || {}).full || {}, ch = (s.champion || {}).full || {};
  const rows = [["Strategy: whole history", "strategy", "full"], ["Strategy: in-sample (bred on)", "strategy", "in_sample"],
                ["Strategy: out-of-sample (unseen)", "strategy", "out_of_sample"], [`Champion: ${s.champion_title || ""}`, "champion", "full"]];
  const pr = v => v == null ? "–" : pct(v, 1);
  let h = `<h2 class="t" style="font-size:17px">${esc(r.title)} on ${esc(r.symbol)} <span class="muted small">(${esc(r.tf)} bars)</span></h2>
    ${r.lore ? `<div class="small" style="margin-bottom:4px">${esc(r.lore)}</div>` : ""}<div class="small muted">Rules: ${esc(r.rules)}</div>
    <div class="card" style="margin-top:10px;background:var(--select)"><b>${when(full.from)} → ${when(full.to)}:</b> ${full.trades ?? 0} trades · win rate ${full.win_rate == null ? "–" : full.win_rate + "%"} ·
      total return <b class="${cls(full.total_return_pct)}">${pr(full.total_return_pct)}</b> vs buy & hold ${pr(full.buy_hold_pct)} · max drawdown ${full.max_drawdown_pct ?? "–"}% |
      champion (${esc(s.champion_title || "")}) on the same stretch: ${pr(ch.total_return_pct)} from ${ch.trades ?? 0} trades</div>`;
  h += table(["", "Period", ["Trades", 1], ["Win rate", 1], ["Avg trade", 1], ["Total return", 1], ["Max drawdown", 1], ["Profit factor", 1], ["Buy & hold", 1], ["In the market", 1], ["Still open", 1]],
    rows.map(([label, who, part]) => { const x = ((s[who] || {})[part]) || {}, o = x.open;
      return `<tr><td>${esc(label)}</td><td class="small">${when(x.from)} → ${when(x.to)}</td><td class="num">${x.trades ?? 0}</td><td class="num">${x.win_rate == null ? "–" : x.win_rate + "%"}</td>
        <td class="num">${pr(x.avg_trade_pct)}</td><td class="num ${cls(x.total_return_pct)}">${pr(x.total_return_pct)}</td><td class="num">${x.max_drawdown_pct ?? "–"}%</td>
        <td class="num">${x.profit_factor ?? "–"}</td><td class="num">${pr(x.buy_hold_pct)}</td><td class="num">${x.exposure_pct ?? "–"}%</td>
        <td class="num">${o ? `${pr(o.unrealized_pct)} (${o.bars} bars)` : "–"}</td></tr>`; }));
  const pxS = [{name: r.symbol, color: "#cfd8e3", data: r.price}], eqS = [{name: "strategy", color: "#6aa8e8", data: r.strategy}, {name: "buy & hold", color: "#e0904a", data: r.buyhold}];
  h += `<h2 class="t" style="margin-top:14px">Price, with every buy ▲ and sell ▼</h2>` + lineChart("c-px", r.labels, pxS, r.marks, v => num(v));
  h += `<h2 class="t" style="margin-top:12px">Return on this history: strategy vs buy & hold</h2>
        <div class="legend"><span><i style="background:#6aa8e8"></i>strategy</span><span><i style="background:#e0904a"></i>buy & hold</span></div>` + lineChart("c-eq", r.labels, eqS, [], v => pct(v, 1), 200);
  h += `<h2 class="t" style="margin-top:12px">Every trade (${r.trades.length} closed${r.open ? ", 1 still open" : ""})</h2>` +
    table(["In", "Out", ["Buy", 1], ["Sell", 1], ["Return", 1], ["Bars", 1], "Why it left"], r.trades.map(t =>
      `<tr><td class="small">${when(t.in)}</td><td class="small">${when(t.out)}</td><td class="num">${num(t.px_in)}</td><td class="num">${num(t.px_out)}</td>
       <td class="num ${cls(t.ret_pct)}">${pct(t.ret_pct)}</td><td class="num">${t.bars}</td><td class="small">${esc(t.why)}</td></tr>`));
  modal(h);
  hoverChart("c-px", r.labels, pxS, v => num(v)); hoverChart("c-eq", r.labels, eqS, v => pct(v, 1));
}
async function explain(key, sym) {
  modal(`<div class="muted">loading…</div>`);
  try { const r = await get(`explain?key=${encodeURIComponent(key)}&sym=${encodeURIComponent(sym)}`); modal(`<div class="pre">${esc(r.text)}</div>`); }
  catch (e) { modal(`<span class="err">${esc(e.message)}</span>`); }
}

// ======================= Inventory (the desktop's equipment screen, the portrait under the helmet) =======================
async function inventory() {
  const v = await get("inventory");
  const GOLD = "#d9a441", RED = "#c0302a", MUT = "#a08f9f", TXT = "#e8d9b0";
  const line = (t, col, tip) => `<div class="eqline" style="color:${col}">${esc(t)}${tip ? ` <span class="tipq" data-key="${esc(tip[0])}" data-sym="${esc(tip[1] || "")}">ⓘ</span>` : ""}</div>`;
  const box = (title, lines, locked, role) => `<div class="eqbox ${locked ? "locked" : ""}"><div class="eqtitle">${esc(title)}</div>${lines.join("") || `<div class="eqline" style="color:${MUT};font-weight:normal">${locked ? "" : esc(role)}</div>`}</div>`;
  const cols = [[], [], []];
  for (const [slot, [col, row]] of Object.entries(v.layout).sort((x, y) => x[1][1] - y[1][1])) {
    const s = v.slots[slot] || {label: slot, role: "", cap: 0, items: []}, items = s.items, cap = s.cap, lines = [];
    if (col === 1 && row === 3) cols[1].push(`<img class="eqportrait" src="/still/${esc(v.portrait)}.png?h=420&s=${SK.id}" alt="The Fox">`);
    for (const it of items) {
      lines.push(line(`${it.icon} ${it.symbol}${it.arrow || ""} ×${+it.qty.toFixed(6)}  ${usd(it.value)}  ${(Math.round(it.pnl) >= 0 ? "+" : "-") + Math.abs(Math.round(it.pnl)).toLocaleString()}`, it.pnl >= 0 ? GOLD : RED));
      if (it.acquired) lines.push(line(`   ↳ ${it.acquired}`, it.master ? GOLD : MUT));
      if (it.governing) lines.push(line(`   ⚙ ${it.governing}`, TXT, [it.key || "classic", it.symbol]));
    }
    let wt = "";
    if (s.item_cap != null && items.length) {
      wt = `  ·  weight ${usd(s.weight)}/${Math.round(s.total_cap).toLocaleString()}` + (s.overweight ? "  ⚠ OVERWEIGHT" : "");
      const one = s.label.endsWith("s") ? s.label.slice(0, -1).toLowerCase() : s.label.toLowerCase();
      lines.push(line(`   one ${one} at most ${usd(s.item_cap)}` + (s.heavy?.length ? `; over it: ${s.heavy.join(", ")}` : ""), s.heavy?.length || s.overweight ? RED : MUT));
    }
    const enc = cap != null && items.length > cap;
    cols[col].push(box(`${s.label} ${items.length}/${cap}` + wt + (enc ? "  ⚠ ENCUMBERED" : cap != null && items.length === cap && cap ? "  (full)" : "") + (s.locked ? "  🔒" : ""),
                       lines, s.locked, s.role));
    if (col === 0 && row === 1 && v.active.length) {                // the strategies at work, under the shield (as on the desktop)
      const al = [];
      for (const a of v.active) { al.push(line(`• ${a.name}`, GOLD, a.key ? [a.key, null] : null)); al.push(line(`   ${Array.isArray(a.tickers) ? a.tickers.join(", ") : a.tickers}`, MUT)); }
      cols[0].push(box("Active strategies", al, false, ""));
    }
  }
  const bp = [line(v.mana != null ? `🧪 Mana (buying power)  ${usd(v.mana)}` : "🧪 Mana: awaiting next run", "#2f6fe0"),
              line(`💰 Cash  ${usd(v.cash)}   ·   Scouting ${v.scouting} tickers in ${v.scout_sectors} sectors`, "#3fa34d")];
  for (const it of (v.slots.backpack?.items || [])) bp.push(line(`${it.symbol} ×${it.qty}  (unclassified: set its item type in Control → Sectors)`, "#e0904a"));
  bp.push(line(v.oath ? `⚜ ${v.purse_label}: sworn (never sells at a loss)` : "🩸 Blood Price: classic stop below cost", v.oath ? GOLD : RED));
  $("#main").innerHTML = `<div class="equip"><div class="eqhead">DREAD FOX · Lv${v.level} · HP ${usd(v.hp)}</div>
     <div class="eqgrid">${cols.map(c => `<div class="eqcol">${c.join("")}</div>`).join("")}</div>${box("Backpack", bp, false, "")}
     <div class="eqbox" style="margin-top:12px"><div class="eqtitle">🗡 Active enchanted items</div>
       <div class="small muted" style="margin:2px 0 6px">Every item that is ON a ticker now. Open one for its live chart: the bars the item watcher reads, its backtest's buys ▲ and sells ▼, every indicator and rule it runs on (green = the rule holds at that bar) and the state of each rule at the last closed bar. Refreshes every minute while open.</div>
       <div id="actitems" class="muted small">loading…</div></div></div>`;
  wireTips();
  activeItems();
}
// ---- the active enchanted items, each with its live chart (the desktop's Inventory has the same list) ----
const IC = {open: new Map(), n: 240, timer: null};
async function activeItems() {
  const el = $("#actitems"); if (!el) return;
  let r; try { r = await get("active_items"); } catch (e) { el.innerHTML = `<span class="err">${esc(e.message)}</span>`; return; }
  if (!r.items.length) { el.innerHTML = "No enchanted item is ON a ticker right now."; return; }
  el.classList.remove("muted", "small");
  el.innerHTML = r.items.map(a => { const k = `${a.gid}|${a.symbol}`, tr = a.open_trade;
    return `<details class="icitem" data-k="${esc(k)}" ${IC.open.has(k) ? "open" : ""}><summary class="eqline" style="cursor:pointer;color:${tr ? "#d9a441" : "#e8d9b0"}">${esc(a.icon)} ${esc(a.symbol)} · ${esc(a.title)} <span class="muted small">[${esc(a.tf)}]${a.champion ? " 👑 champion" : ""}${tr ? ` · holding ${+(+tr.qty).toFixed(4)} @ ${num(tr.entry)}` : " · waiting for its buy signal"}</span></summary>
      <div class="icbody" style="margin:6px 0 10px"></div></details>`; }).join("");
  for (const d of el.querySelectorAll("details.icitem")) {
    d.ontoggle = () => { const k = d.dataset.k; if (d.open) { IC.open.set(k, true); icLoad(d); } else IC.open.delete(k); };
    if (d.open) icLoad(d);
  }
  clearInterval(IC.timer);
  IC.timer = setInterval(() => { if (tab !== "inventory" || !$("#actitems")) return clearInterval(IC.timer);
    for (const d of document.querySelectorAll("details.icitem[open]")) icLoad(d, true); }, 60000);
}
async function icLoad(d, quiet) {
  const [gid, sym] = d.dataset.k.split("|"), body = d.querySelector(".icbody");
  if (!quiet) body.innerHTML = `<div class="muted small">Replaying ${esc(sym)} with its latest bars…</div>`;
  let v; try { v = await get(`item_chart?gid=${encodeURIComponent(gid)}&sym=${encodeURIComponent(sym)}&n=${IC.n}`); }
  catch (e) { body.innerHTML = `<span class="err">Could not chart it: ${esc(e.message)}</span>`; return; }
  const W = Math.max(360, body.clientWidth || d.clientWidth - 10);
  body.innerHTML = icHtml(v, W);
  icHover(body, v, W);
  for (const b of body.querySelectorAll("button[data-n]")) b.onclick = () => { IC.n = +b.dataset.n; icLoad(d); };
}
function icLayout(v, W) {
  const L = 118, R = 62, n = v.labels.length, PH = 300, SH = 13, QH = 92, G = 10;
  const strips = 1 + v.conditions.length, top2 = PH + G, top3 = top2 + strips * SH + G;
  const H = top3 + v.panes.length * (QH + G) + 18;
  return {L, R, n, PH, SH, QH, G, top2, top3, H, X: i => L + (W - L - R) * (i + 0.5) / n, bw: Math.max(1, (W - L - R) / n * 0.7)};
}
function icHtml(v, W) {
  const g = icLayout(v, W), {L, R, n, PH, SH, QH, G, top2, top3, H, X, bw} = g;
  const lv = v.live, st = v.stats || {}, tr = v.open_trade;
  const prices = v.high.concat(v.low).concat(v.overlays.flatMap(o => o.data)).concat(v.lines.map(l => l.px)).filter(x => x != null && isFinite(x));
  let lo = Math.min(...prices), hi = Math.max(...prices); const pad = (hi - lo) * 0.05 || 1; lo -= pad; hi += pad;
  const Y = p => 8 + (PH - 16) * (1 - (p - lo) / (hi - lo));
  let s = `<svg viewBox="0 0 ${W} ${H}" style="width:100%;height:${H}px;display:block;background:#120e19;border-radius:8px">`;
  for (let k = 0; k <= 4; k++) { const p = lo + (hi - lo) * k / 4;
    s += `<line x1="${L}" x2="${W - R}" y1="${Y(p)}" y2="${Y(p)}" stroke="#2e2540"/><text x="${W - R + 4}" y="${Y(p) + 4}" fill="#a08f9f" font-size="10">${esc(num(p))}</text>`; }
  s += `<text x="6" y="16" fill="#e8d9b0" font-size="11" font-weight="bold">${esc(v.symbol)} ${esc(v.tf)}</text>`;
  v.overlays.forEach((o, k) => s += `<text x="6" y="${32 + k * 13}" fill="${o.color}" font-size="10">${esc(o.name.slice(0, 20))}</text>`);
  for (let i = 0; i < n; i++) {                                   // candles
    const up = v.close[i] >= v.open[i], c = up ? "#5fbf6a" : "#d0584f", x = X(i);
    s += `<line x1="${x}" x2="${x}" y1="${Y(v.high[i])}" y2="${Y(v.low[i])}" stroke="${c}"/>`;
    const y1 = Y(Math.max(v.open[i], v.close[i])), y2 = Y(Math.min(v.open[i], v.close[i]));
    s += `<rect x="${x - bw / 2}" y="${y1}" width="${bw}" height="${Math.max(1, y2 - y1)}" fill="${c}"/>`;
  }
  const poly = (data, Yf, color, w = 1.6) => { let d = "", on = false;
    data.forEach((y, i) => { if (y == null || !isFinite(y)) { on = false; return; } d += `${on ? "L" : "M"}${X(i).toFixed(1)},${Yf(y).toFixed(1)}`; on = true; });
    return d ? `<path d="${d}" fill="none" stroke="${color}" stroke-width="${w}"/>` : ""; };
  for (const o of v.overlays) s += poly(o.data, Y, o.color);
  let ly = -99, lx = 0;                                           // labels of close lines step sideways
  for (const l of [...v.lines].sort((a, b) => b.px - a.px)) { const y = Y(l.px);
    lx = Math.abs(y - ly) < 12 ? lx + 230 : 0; ly = y;
    s += `<line x1="${L}" x2="${W - R}" y1="${y}" y2="${y}" stroke="${l.color}" stroke-dasharray="5 4"/><text x="${L + 4 + lx}" y="${y - 3}" fill="${l.color}" font-size="10">${esc(l.name)}</text>`; }
  for (const m of v.marks) { const x = X(m.i), y = Y(m.px), up = m.kind === "buy";
    s += `<path d="M${x - 6},${up ? y + 13 : y - 13} L${x + 6},${up ? y + 13 : y - 13} L${x},${up ? y + 3 : y - 3} Z" fill="${up ? "#7ed957" : "#e0524a"}" stroke="#0d0a12"/>`; }
  const strip = (label, states, y, strong) => {
    let t = `<text x="${L - 6}" y="${y + SH - 3}" text-anchor="end" fill="${strong ? "#d9a441" : "#cbbfd6"}" font-size="10">${esc(label.slice(0, 20))}</text>`;
    const cw = (W - L - R) / n;
    states.forEach((b, i) => t += `<rect x="${L + cw * i}" y="${y + 1}" width="${Math.max(1, cw - 0.4)}" height="${SH - 2}" fill="${b == null ? "#2a2433" : b ? (strong ? "#d9a441" : "#3fa34d") : "#3a1d24"}"/>`);
    return t; };
  s += strip(v.agree ? `BUY (${v.agree} votes)` : "BUY (all rules)", v.entry, top2, true);
  v.conditions.forEach((c, k) => s += strip(`${c.side === "sell" ? "↘ " : ""}${c.role}`, c.states, top2 + (k + 1) * SH));
  v.panes.forEach((p, k) => {
    const y0 = top3 + k * (QH + G), vals = p.series.flatMap(x => x.data).concat(p.levels).filter(x => x != null && isFinite(x));
    if (!vals.length) return;
    let a = Math.min(...vals), b = Math.max(...vals); const pd = (b - a) * 0.08 || 1; a -= pd; b += pd;
    const Yq = q => y0 + QH * (1 - (q - a) / (b - a));
    s += `<rect x="${L}" y="${y0}" width="${W - L - R}" height="${QH}" fill="#16111f"/>`;
    s += `<text x="${W - R + 4}" y="${y0 + 10}" fill="#a08f9f" font-size="10">${esc(num(b))}</text><text x="${W - R + 4}" y="${y0 + QH}" fill="#a08f9f" font-size="10">${esc(num(a))}</text>`;
    let lastY = -99;
    for (const l of p.levels) { const yl = Yq(l);
      s += `<line x1="${L}" x2="${W - R}" y1="${yl}" y2="${yl}" stroke="#d9a441" stroke-dasharray="4 3"/>`;
      if (Math.abs(yl - lastY) >= 11) { s += `<text x="${W - R + 4}" y="${yl + 4}" fill="#d9a441" font-size="10">${esc(num(l))}</text>`; lastY = yl; } }
    for (const x of p.series) s += poly(x.data, Yq, x.color, 1.3);
    const nm = p.name.split(": "); s += `<text x="${L - 6}" y="${y0 + 12}" text-anchor="end" fill="#cbbfd6" font-size="10">${esc((nm[0] || "").slice(0, 20))}</text>`;
    p.series.forEach((x, j) => s += `<text x="${L - 6}" y="${y0 + 26 + j * 12}" text-anchor="end" fill="${x.color}" font-size="9">${esc(x.name.slice(0, 22))}</text>`);
  });
  for (let k = 0; k <= 4; k++) { const i = Math.round((n - 1) * k / 4);
    s += `<text x="${X(i)}" y="${H - 5}" text-anchor="${k === 0 ? "start" : k === 4 ? "end" : "middle"}" fill="#a08f9f" font-size="10">${esc(String(v.labels[i]).replace("T", " ").slice(0, 16))}</text>`; }
  s += `<line class="xh" x1="0" x2="0" y1="0" y2="${H - 16}" stroke="#a08f9f" stroke-dasharray="2 3" visibility="hidden"/></svg>`;
  const yes = b => b == null ? `<span class="muted">?</span>` : b ? `<b class="good">✓ holds</b>` : `<span class="bad">✗ not yet</span>`;
  let h = `<div class="small" style="margin-bottom:6px"><b>Last closed bar ${esc(String(lv.bar).replace("T", " ").slice(0, 16))}</b> · close ${num(lv.close)} ·
     buy signal now: ${lv.entry_now ? `<b class="good">YES</b>` : "no"} · sell signal now: ${lv.exits_now ? `<b class="bad">YES</b>` : "no"}
     ${tr ? ` · <b style="color:#d9a441">holding ${+(+tr.qty).toFixed(4)} @ ${num(tr.entry)}</b> for ${tr.bars} bars${tr.pending_exit ? ` · <span class="bad">selling: ${esc(tr.pending_exit)}</span>` : ""}` : ""}
     <span class="btns" style="float:right">${[120, 240, 600].map(k => `<button data-n="${k}" class="${IC.n === k ? "primary" : ""}" style="padding:2px 8px">${k} bars</button>`).join("")}</span></div>`;
  h += `<div class="chart" style="position:relative">${s}<div class="tip"></div></div>`;
  h += `<div class="small muted" style="margin:6px 0">Backtest ${esc(when(st.from))} → ${esc(when(st.to))}: ${st.trades ?? 0} trades · win rate ${st.win_rate ?? "–"}% · return ${st.total_return_pct == null ? "–" : pct(st.total_return_pct, 1)} vs buy &amp; hold ${st.buy_hold_pct == null ? "–" : pct(st.buy_hold_pct, 1)} · max drawdown ${st.max_drawdown_pct ?? "–"}%. Rules: ${esc(v.rules_text)}</div>`;
  h += table(["Rule", "Now", "Live values", "What it checks"], v.conditions.map(c =>
    `<tr><td class="small">${c.side === "sell" ? "↘ " : ""}${esc(c.role)}${c.tf !== v.tf ? ` [${esc(c.tf)}]` : ""}</td><td class="small">${yes(c.now)}</td><td class="small">${esc(c.live)}</td><td class="small muted">${esc(c.words)}</td></tr>`));
  return h;
}
function icHover(body, v, W) {
  const box = body.querySelector(".chart"), svg = box?.querySelector("svg"); if (!svg) return;
  const tip = box.querySelector(".tip"), xh = svg.querySelector(".xh"), {L, R, n, H} = icLayout(v, W);
  svg.onmousemove = e => {
    const r = svg.getBoundingClientRect(), vx = (e.clientX - r.left) / r.width * W;
    const i = Math.max(0, Math.min(n - 1, Math.floor((vx - L) / (W - L - R) * n))), x = L + (W - L - R) * (i + 0.5) / n;
    xh.setAttribute("x1", x); xh.setAttribute("x2", x); xh.setAttribute("visibility", "visible");
    const mk = v.marks.filter(m => m.i === i).map(m => `${m.kind === "buy" ? "▲ backtest buy" : "▼ backtest sell"} ${num(m.px)}`);
    tip.innerHTML = `<b>${esc(String(v.labels[i]).replace("T", " ").slice(0, 16))}</b><br>O ${num(v.open[i])} H ${num(v.high[i])} L ${num(v.low[i])} C ${num(v.close[i])}` +
      (mk.length ? `<br>${mk.join("<br>")}` : "") +
      v.overlays.map(o => `<br><span style="color:${o.color}">■</span> ${esc(o.name)} ${o.data[i] == null ? "–" : num(o.data[i])}`).join("") +
      v.panes.flatMap(p => p.series).filter((x, j, a) => a.indexOf(x) === j).map(o => `<br><span style="color:${o.color}">■</span> ${esc(o.name)} ${o.data[i] == null ? "–" : num(o.data[i])}`).join("") +
      `<br><b>buy signal ${v.entry[i] ? "✓" : "✗"}</b>` + v.conditions.map(c => `<br>${c.states[i] ? "✓" : "✗"} ${esc(c.role)}`).join("");
    tip.style.display = "block";
    const px = e.clientX - box.getBoundingClientRect().left;
    tip.style.left = (px + 14 + tip.offsetWidth < box.clientWidth ? px + 14 : Math.max(0, px - 14 - tip.offsetWidth)) + "px"; tip.style.top = "8px";
  };
  svg.onmouseleave = () => { tip.style.display = "none"; xh.setAttribute("visibility", "hidden"); };
}
let tipEl = null;
function wireTips() {                                              // hover = the desktop's popup; tap = the full text
  for (const el of document.querySelectorAll(".tipq")) {
    const key = el.dataset.key, sym = el.dataset.sym;
    el.onclick = () => explain(key, sym);
    el.onmouseenter = async e => {
      tipEl?.remove(); tipEl = document.createElement("div"); tipEl.className = "hovertip"; tipEl.textContent = "…";
      document.body.appendChild(tipEl);
      const place = () => { const r = el.getBoundingClientRect(); tipEl.style.left = Math.min(r.right + 10, innerWidth - tipEl.offsetWidth - 8) + "px";
                            tipEl.style.top = (r.bottom + tipEl.offsetHeight + 12 < innerHeight ? r.bottom + 6 : Math.max(8, r.top - tipEl.offsetHeight - 6)) + "px"; };
      place();
      try { const r = await get(`explain?key=${encodeURIComponent(key)}&sym=${encodeURIComponent(sym)}`); if (tipEl) { tipEl.textContent = r.text; place(); } }
      catch (err) { if (tipEl) tipEl.textContent = "(could not explain: " + err.message + ")"; }
    };
    el.onmouseleave = () => { tipEl?.remove(); tipEl = null; };
  }
}

// ======================= Control: the buttons + every setting =======================
async function control() {
  const s = S || await get("state");
  if (!M) M = await get("settings");
  const top = `<div class="grid3">
    <div class="card"><div class="row"><h2 style="margin:0">Trading</h2><span class="${s.paused ? "warn" : "good"}">${s.paused ? "PAUSED" : "active"}</span></div>
      <div class="btns" style="margin-top:8px"><button class="${s.paused ? "primary" : "danger"}" onclick="pause(${!s.paused})">${s.paused ? "▶ Resume trading" : "⏸ Pause all trading"}</button></div></div>
    <div class="card"><h2>The Fox</h2><div class="btns"><button onclick="runLoop()">▶ Run trading loop</button>
      <button onclick="doAct('forge','Start the Fox\\'s forge now? He crowns the most effective strategy per ticker.')">⚒ Forge now</button></div>
      <div class="btns" style="margin-top:8px"><select id="sess">${(M ? M.sessions.runnable : ["premarket", "open", "preclose", "close", "event"]).map(n => `<option ${n === "event" ? "selected" : ""}>${esc(n)}</option>`).join("")}</select>
        <button onclick="runSession()">Run session now</button></div></div>
    <div class="card"><h2 class="owl">The Warden</h2><div class="btns"><button onclick="huntDialog()">🦉 Hunt now</button></div></div>
    <div class="card"><h2>Look</h2><div class="small muted noskin">The characters, words, art and colours: ${esc(SK.skins.find(k => k.id === SK.id)?.name || "Dread Fox")}.</div>
      <div class="btns noskin" style="margin-top:8px"><button onclick="toggleLook()">🎨 Switch to ${esc(SK.skins.find(k => k.id !== SK.id)?.name || "")}</button></div></div></div>`;
  await settings(false, top);
}
async function pause(on) {
  if (!confirm(on ? "Pause ALL trading (the kill switch)?" : "Resume trading?")) return;
  try { await post("pause", {on}); S = await get("state"); header(S); render(); } catch (e) { alert(e.message); }
}
async function doAct(what, msg) {
  if (!confirm(msg)) return;
  try { const r = await post(what); alert(r.message || "started"); } catch (e) { alert(e.message); }
}
// ---- Hunt now: what to hunt (same choices as the desktop app); says so when there is nothing to do ----
async function huntDialog() {
  modal(`<div class="muted">Checking tonight's hunt…</div>`);
  let p = null; try { p = await get("hunt_pending"); } catch (e) {}
  const state = p ? (p.todo.length ? `${p.todo.length} of ${p.total} tickers still need a strategy for ${esc(p.day)}.`
      : `Every ticker already has a strategy for ${esc(p.day)} (${p.done} of ${p.total}${p.deferred.length ? `; ${p.deferred.length} deferred for lack of history: ${esc(p.deferred.join(", "))}` : ""}). Pick a re-hunt to breed fresh ones.`) : "";
  const opt = (v, label, on) => `<label class="row" style="justify-content:flex-start;gap:8px;margin:4px 0"><input type="radio" name="hmode" value="${v}" ${on ? "checked" : ""}> ${label}</label>`;
  modal(`<h2 class="owl">🦉 Start an owl hunt</h2>
    <div class="small muted">He creates, names and explains a strategy per ticker for the next trading day. Research only, so it works any time. When the hunt is done, the Fox's forge starts automatically.</div>
    ${state ? `<div class="card small" style="margin:8px 0">${state}</div>` : ""}
    ${opt("missing", "Only tickers still missing a strategy", !p || p.todo.length)}${opt("all", "Re-hunt every ticker (a fresh strategy each)", p && !p.todo.length)}
    ${opt("held", "Re-hunt the tickers I hold")}${opt("custom", "Re-hunt these tickers:")}
    <input id="htick" placeholder="e.g. MU, SQQQ, ZSL" style="margin-left:24px;width:60%" oninput="document.querySelector('input[name=hmode][value=custom]').checked=true">
    <div class="btns" style="margin-top:12px;justify-content:flex-end"><button onclick="closeModal()">Cancel</button><button class="primary" onclick="huntGo()">Start hunt</button></div>`);
}
async function huntGo() {
  const mode = document.querySelector("input[name=hmode]:checked").value;
  try { const r = await post("hunt", {mode, tickers: $("#htick").value}); closeModal(); alert(r.message); if (tab === "warden") warden(); }
  catch (e) { alert(e.message); }
}
async function runSession() {
  const s = $("#sess").value;
  if (!confirm(`Start a '${s}' run now? It can place real orders.`)) return;
  try { const r = await post("run-session", {session: s}); alert(r.message); } catch (e) { alert(e.message); }
}

let M = null, sub = "Strategy", changes = {values:{}, assets:{}, slots:{}, sessions:null}, filter = "", ctlTop = "";
const nChanges = () => Object.keys(changes.values).length + Object.keys(changes.assets).length + Object.keys(changes.slots).length + (changes.sessions ? 1 : 0);
function bar() {
  const n = nChanges(); $("#savebar").style.display = n && tab === "control" ? "flex" : "none";
  $("#savecount").textContent = `${n} unsaved change${n === 1 ? "" : "s"}`;
}
function setVal(path, val, kind) { changes.values[path] = [val, kind]; bar(); const el = document.querySelector(`[data-path="${CSS.escape(path)}"]`); if (el) el.classList.add("dirty"); }
function cur(f) { return f.path in changes.values ? changes.values[f.path][0] : f.value; }
function input(f) {
  const v = cur(f), p = q(f.path);
  if (f.kind === "bool") return `<button class="tog ${v ? "on" : ""}" onclick="this.classList.toggle('on');this.textContent=this.classList.contains('on')?'ON':'OFF';setVal(${p},this.classList.contains('on'),'bool')">${v ? "ON" : "OFF"}</button>`;
  if (f.kind === "choice") return `<select onchange="setVal(${p},this.value,'choice')">${(f.opts || []).map(o => `<option ${String(o) === String(v) ? "selected" : ""}>${esc(o)}</option>`).join("")}</select>`;
  if (f.kind === "json") return `<textarea onchange="setVal(${p},this.value,'json')">${esc(JSON.stringify(v))}</textarea>`;
  if (f.kind === "int" || f.kind === "num") return `<input type="number" step="any" inputmode="decimal" value="${esc(v ?? "")}" onchange="setVal(${p},this.value,'${f.kind}')">`;
  return `<input type="text" value="${esc(v ?? "")}" onchange="setVal(${p},this.value,'${f.kind}')">`;
}
function fieldHtml(f) {
  const badges = (f.locked ? `<span class="badge">🔒 yours only</span>` : "") + (f.not_enforced ? `<span class="badge">not enforced yet</span>` : "");
  return `<div class="field ${f.unconfirmed ? "unconf" : ""} ${f.path in changes.values ? "dirty" : ""}" data-path="${esc(f.path)}">
            <label>${f.unconfirmed ? "⚠ " : ""}${esc(f.label)}${badges}</label><div>${input(f)}</div></div>`;
}
let lastSub = null;
async function settings(reload = false, top = null) {
  if (top != null) ctlTop = top;
  if (!M || reload) M = await get("settings");
  const keepY = sub === lastSub ? window.scrollY : 0; lastSub = sub;
  let h = ctlTop + `<div class="chips">${M.tabs.map(t => `<button class="${t === sub ? "on" : ""}" onclick="sub=${q(t)};settings()">${esc(t)}</button>`).join("")}</div>`;
  if (M.unconfirmed) h += `<div class="small warn" style="margin-bottom:6px">⚠ ${M.unconfirmed} settings still need your decision (orange).</div>`;
  if (sub === "Sectors") h += sectorsHtml();
  else if (sub === "Levels") h += levelsHtml();
  else if (sub === "Brain") h += brainHtml();
  else if (sub === "Robinhood") h += robinhoodHtml();
  else if (sub === "Packs") h += packsHtml();
  else if (sub === "Sessions") h += sessionsHtml();
  else if (sub === "Spells") h += spellsHtml();
  else if (sub === "Skills") h += skillsHtml();
  else {
    if (sub === "All settings")
      h += `<input type="search" placeholder="Search settings…" value="${esc(filter)}" oninput="filter=this.value;settingsList()" style="width:100%;margin-bottom:6px">`;
    h += `<div class="card" id="flist">${listHtml(M.fields[sub] || [])}</div>`;
  }
  $("#main").innerHTML = h; bar(); window.scrollTo(0, keepY);
}
function listHtml(fs) {
  if (sub !== "All settings") return fs.map(fieldHtml).join("") || `<div class="muted">No settings here.</div>`;
  const ql = filter.toLowerCase(); let out = "", sec = null, n = 0;
  for (const f of fs) {
    if (ql && !(f.path + " " + f.label).toLowerCase().includes(ql)) continue;
    if (++n > 500) break;
    const tp = f.path.split(".")[0];
    if (tp !== sec) { sec = tp; out += `<h2 class="sec">${esc(tp)}</h2>`; }
    out += fieldHtml(f);
  }
  return out || `<div class="muted">Nothing matches.</div>`;
}
function settingsList() { $("#flist").innerHTML = listHtml(M.fields["All settings"] || []); }
let secOpen = {}, secFind = "";
function sectorsHtml() {
  let h = `<div class="card"><h2>Add tickers</h2><div class="btns"><input id="addsyms" placeholder="e.g. TSLA, XLE, GLD" autocapitalize="characters" style="flex:1;min-width:180px">
     <input id="addwhy" placeholder="why (optional)" style="flex:2;min-width:180px"><button class="primary" onclick="addTickers()">Add</button></div>
     <div class="small muted" id="addmsg" style="margin-top:6px">looked up and classified on Robinhood</div></div>
     <div class="row" style="margin:10px 0 6px;gap:8px;flex-wrap:wrap"><div class="muted small" style="flex:1;min-width:220px">Universe by sector: switch on what the Fox may trade; the item type decides the equipment slot.</div>
       <input type="search" placeholder="Find a ticker…" value="${esc(secFind)}" oninput="secFind=this.value;secFilter()" style="width:170px">
       <button class="sm" onclick="secAll(true)">Expand all</button><button class="sm" onclick="secAll(false)">Collapse all</button></div>`;
  const A = Object.fromEntries(M.assets.map(a0 => [a0.symbol, {...a0, ...(changes.assets[a0.symbol] || {})}]));
  for (const g of M.sector_groups) {
    const on = g.symbols.filter(t => A[t].enabled).length, open = secOpen[g.sector] !== false;
    h += `<details class="secgrp" data-sec="${esc(g.sector)}" ${open ? "open" : ""} ontoggle="secOpen[this.dataset.sec]=this.open" style="--el:${esc(g.color || "#a08f9f")}">
      <summary><span class="secicon">${esc(g.icon)}</span><b>${esc(g.sector)}</b><span class="small muted">${esc(g.element || "")}</span>
        <span class="small ${on ? "good" : "muted"}" style="margin-left:auto">${on} of ${g.symbols.length} trading</span></summary>
      <div class="sechead small muted"><span>ticker</span><span>trades</span><span>item type</span><span>leveraged</span><span>24h</span><span>dividend</span></div>`;
    for (const t of g.symbols) {
      const a = A[t], s = q(t), stock = a.item_type === "stock" || a.item_type === "dividend_stock", also = g.also[t];
      h += `<div class="secrow ${a.enabled ? "" : "off"}" data-sym="${esc(t)}">
        <div class="sym"><b>${esc(t)}</b>${a.added_by === "fox" ? ` <span title="added by the Fox">🦊</span>` : ""}${a.auto ? ` <span class="small muted">auto</span>` : ""}
          ${also ? `<div class="small muted">also in ${esc(also.join(", "))}</div>` : ""}${exdivHtml(t)}</div>
        <button class="tog ${a.enabled ? "on" : ""}" onclick="setAsset(${s},'enabled',!this.classList.contains('on'));settings()">${a.enabled ? "trades" : "OFF"}</button>
        <select onchange="setAsset(${s},'item_type',this.value);settings()">${M.item_types.map(x => `<option ${x === a.item_type ? "selected" : ""}>${esc(x)}</option>`).join("")}</select>
        ${stock ? `<span class="small muted na">not lev.</span>` :
          `<button class="tog ${a.leveraged ? "on" : ""}" onclick="setAsset(${s},'leveraged',!this.classList.contains('on'));settings()">lev ${a.leveraged ? "ON" : "OFF"}</button>`}
        <select onchange="setAsset(${s},'trades_24h',this.value)">${["yes", "no", "?"].map(o => `<option value="${o}" ${o === a.trades_24h ? "selected" : ""}>24h: ${o}</option>`).join("")}</select>
        <span class="small ${a.dividend ? "good" : "muted"} na" title="from Robinhood's dividend data, updated every night">${a.dividend ? "pays div." : "no div."}</span>
      </div>`;
    }
    h += `</details>`;
  }
  setTimeout(secFilter, 0);
  return h;
}
function exdivHtml(t) {
  const d = (M.exdiv || {})[t]; if (!d) return "";
  const soon = d.days_to_ex <= 3;
  return `<div class="small ${soon ? "gold" : "muted"}" title="${d.estimated ? esc("estimated, not declared yet: " + (d.basis || "from how often it pays")) : "declared ex-dividend date (Robinhood)"}${d.frequency ? " · pays " + esc(d.frequency.toLowerCase()) : ""}">💰 ${esc(d.label)}</div>`;
}
function secAll(open) { for (const g of M.sector_groups) secOpen[g.sector] = open; settings(); }
function secFilter() {
  const f = secFind.trim().toUpperCase();
  document.querySelectorAll(".secgrp").forEach(d => {
    let n = 0;
    d.querySelectorAll(".secrow").forEach(r => { const hit = !f || r.dataset.sym.includes(f); r.style.display = hit ? "" : "none"; n += hit; });
    d.style.display = n ? "" : "none";
    if (f && n) d.open = true;
  });
}
function setAsset(sym, k, v) {
  const base = M.assets.find(a => a.symbol === sym);
  const c0 = changes.assets[sym] || {enabled: base.enabled, leveraged: base.leveraged, trades_24h: base.trades_24h, item_type: base.item_type};
  changes.assets[sym] = {...c0, [k]: v}; bar();
}
async function addTickers() {
  const syms = $("#addsyms").value.trim(); if (!syms) { $("#addmsg").textContent = "type one or more tickers"; return; }
  $("#addmsg").textContent = "looking them up…";
  try {
    const r = await post("universe/add", {symbols: syms, why: $("#addwhy").value});
    $("#addmsg").textContent = [...r.added.map(x => `added ${x.symbol} (${x.sector}, ${x.item_type}${x.review ? ", NEEDS REVIEW" : ", tradable"})`),
      ...r.already.map(x => `${x}: already in the universe`), ...r.problems].join(" · ");
    M = await get("settings");
  } catch (e) { $("#addmsg").textContent = e.message; }
}
function levelsHtml() {
  let h = `<div class="card"><h2>Equipment slots open per level</h2><div class="muted small">more items than slots = Encumbered</div>`;
  h += `<div class="caps small muted" style="margin-top:8px">${M.levels.map(l => `<span>L${l.level}</span>`).join("")}</div>`;
  for (const sl of M.slots) {
    const caps = changes.slots[sl.slot] || sl.caps;
    h += `<div style="margin-top:8px"><div class="small">${esc(sl.label)} <span class="muted">(${esc(sl.role)})</span></div><div class="caps">` +
      M.levels.map((l, j) => `<input type="number" inputmode="numeric" value="${caps[j] ?? caps.at(-1) ?? 0}" onchange="setCap(${q(sl.slot)},${j},this.value)">`).join("") + `</div></div>`;
  }
  return h + `</div>`;
}
function setCap(slot, j, v) {
  const sl = M.slots.find(x => x.slot === slot);
  const caps = [...(changes.slots[slot] || M.levels.map((l, i) => sl.caps[i] ?? sl.caps.at(-1) ?? 0))];
  caps[j] = v; changes.slots[slot] = caps; bar();
}
// ---- Spells: the hard-coded powers; each switch is the setting the code reads (saved with Save) ----
function spellsHtml() {
  let h = `<div class="small muted" style="margin-bottom:8px">Spells are code that acts by itself: the broker's guards and the watcher refuse, place or move orders whatever the Fox decides, on every order path (his own orders, virtual trailing orders, enchanted items). When you tell him to in chat, the Fox switches them, tunes their numbers and casts any kind of custom spell you describe: a guard (refuse or cap orders, optionally only while conditions hold) an action (sell, trailing stop, raise the stop, buy or alert on your holdings or watchlist when its conditions hold) or a script (a Python tool he writes that calls outside APIs in a sandbox, reaching only the hosts you approved, and shares facts such as the next ex-dividend date with Tide Harvest and the other spells; your API keys go in ~/.config/dreadfox/spell_secrets.json). Each one waits for your Yes in the chat, which shows a script's full code; an approved script reads your account live and trades as its design allows (the hours and daily order limit you approved); every order an action or script spell places still passes every guard and the Oath. Code that only gives the Fox numbers to weigh is a skill (Skills tab). Saved with Save.</div>`, kind = null;
  for (const sp of M.spells) {
    if (sp.kind !== kind) { kind = sp.kind; h += `<h2 class="sec">${esc(M.spell_kinds[kind])}</h2>`; }
    const v = sp.path in changes.values ? changes.values[sp.path][0] : sp.on, p = q(sp.path);
    h += `<div class="card spell ${sp.path in changes.values ? "dirty" : ""}" data-path="${esc(sp.path)}"><div class="row"><b>${esc(sp.icon)} ${esc(sp.name)}</b>
      <button class="tog ${v ? "on" : ""}" onclick="this.classList.toggle('on');this.textContent=this.classList.contains('on')?'ON':'OFF';setVal(${p},this.classList.contains('on'),'bool')">${v ? "ON" : "OFF"}</button></div>
      <div class="small" style="margin-top:4px">${esc(sp.desc)}</div><div class="small muted" style="margin-top:4px">enforced by: ${esc(sp.enforced_by)} · setting ${esc(sp.path)}</div></div>`;
  }
  return h + spellSugHtml();
}
// ---- Spell suggestions: the Fox suggests, the user reviews (acts at once); approved = on the to-build list ----
const SUG_ST = {waiting: ["warn", "waiting for your review"], approved: ["good", "approved: waiting to be built in code"],
                built: ["good", "built"], rejected: ["muted", "rejected"]};
function spellSugHtml() {
  const rows = M.spell_suggestions || [];
  let h = `<h2 class="sec">Suggested spells</h2><div class="small muted" style="margin-bottom:8px">When the Fox finds a pattern in his memory that code should handle by itself, or you ask for something custom spells can't express, he suggests a spell here. Nothing is saved as a spell until you review it. Approve puts it on the to-build list: it becomes real (with its own switch above) once it is built in code. Buttons here act at once.</div>`;
  if (!rows.length) return h + `<div class="card muted">No suggestions yet. Ask the Fox in chat for a spell, or he will suggest one when his memory shows a pattern that needs code.</div>`;
  for (const x of rows) {
    const id = q(x.id), [cls, label] = SUG_ST[x.status] || ["muted", x.status];
    const btns = x.status === "waiting"
      ? `<button class="sm primary" onclick="sugAct('approve',${id})">Approve</button><button class="sm danger" onclick="sugAct('reject',${id})">Reject</button>`
      : `<button class="sm danger" onclick="confirm('Remove ${esc(x.name).replace(/'/g, "")} from the list?') && sugAct('delete',${id})">Remove</button>`;
    h += `<div class="card spell ${x.status === "waiting" ? "proposed" : ""}"><div class="row"><div><b class="gold">✨ ${esc(x.name)}</b>
      <span class="small ${cls}">${esc(x.id)} · ${esc(M.spell_kinds[x.kind] || x.kind)} · ${label}${x.spell ? " (" + esc(x.spell) + ")" : ""}</span></div><div class="btns">${btns}</div></div>
      <div class="small" style="margin-top:4px"><b>When:</b> ${esc(x.when)}</div><div class="small"><b>Does:</b> ${esc(x.does)}</div>
      ${x.applies_to ? `<div class="small"><b>Applies to:</b> ${esc(x.applies_to)}</div>` : ""}${x.switch ? `<div class="small muted">suggested switch: ${esc(x.switch)}</div>` : ""}
      <div class="small muted" style="margin-top:4px">${x.source === "memory" ? "from the Fox's memory: " + esc((x.evidence || []).join(", ")) : "from your words: “" + esc(x.user_words || "") + "”"}${x.why ? "<br>why: " + esc(x.why) : ""}</div></div>`;
  }
  return h;
}
async function sugAct(what, id) {
  try { await post("spells/" + what, {id}); M = await get("settings"); settings(); } catch (e) { alert(e.message); }
}
// ---- Skills: layers on the Fox's prompt; only the user confirms, switches, orders or deletes (acts at once) ----
function skillsHtml() {
  let h = `<div class="small muted" style="margin-bottom:8px">Skills are layers of instructions on the Fox's prompt before every trading loop and chat reply, highest rank first (a higher skill wins; inside a skill rules beat directions beat augmentations). They never block an order by themselves: spells do that. The Fox proposes them from patterns in his memory; a proposal does nothing until you Confirm it. When you tell him to in chat, he creates, edits and switches skills himself, at once (your words are checked against your messages). These buttons act at once.</div>`;
  if (!M.skills.length) h += `<div class="card muted">No skills yet. Describe one to the Fox in chat, or ask him to look for patterns in his memory.</div>`;
  for (const sk of M.skills) {
    const st = sk.status, id = q(sk.id), sc = sk.scope || {};
    const scope = ["tickers", "sectors", "sessions"].filter(k => (sc[k] || []).length).map(k => sc[k].join(", ")).join("; ") || "everywhere";
    const btns = st === "proposed"
      ? `<button class="sm primary" onclick="skillAct('confirm',${id})">Confirm</button><button class="sm danger" onclick="skillAct('reject',${id})">Reject</button>`
      : `<button class="sm" onclick="skillAct('${st === "active" ? "off" : "on"}',${id})">${st === "active" ? "Turn off" : "Turn on"}</button>
         <button class="sm" onclick="skillAct('up',${id})">▲</button><button class="sm" onclick="skillAct('down',${id})">▼</button>
         ${sk.builtin ? "" : `<button class="sm danger" onclick="confirm('Delete the skill ${esc(sk.name).replace(/'/g, "")}?') && skillAct('delete',${id})">Delete</button>`}`;
    h += `<div class="card skill ${st}"><div class="row"><div><b class="gold">${st !== "proposed" ? "#" + sk.rank + " " : ""}${esc(sk.name)}</b>
        <span class="small ${st === "active" ? "good" : st === "proposed" ? "warn" : "muted"}">${esc(sk.id)} · ${st === "proposed" ? "waiting for your Confirm" : st}${sk.revises ? " · changes " + esc(sk.revises) : ""}${sk.builtin ? " · built-in: code computes its numbers" : ""}</span></div>
        <div class="btns">${btns}</div></div><div class="small muted">applies to: ${esc(scope)}</div>`;
    for (const [k, label] of Object.entries(M.skill_layers))
      if ((sk[k] || []).length) h += `<div class="small" style="margin-top:6px"><b>${esc(label)}</b><ul>${sk[k].map(x => `<li>${esc(x)}</li>`).join("")}</ul></div>`;
    h += `<div class="small muted">${sk.source === "memory" ? "from the Fox's memory: " + esc((sk.evidence || []).join(", ")) : "you defined it: “" + esc(sk.user_words || "") + "”"}${sk.why ? "<br>why: " + esc(sk.why) : ""}</div></div>`;
  }
  return h;
}
async function skillAct(what, id) {
  try { await post("skills/" + what, {id}); M = await get("settings"); settings(); } catch (e) { alert(e.message); }
}
// ---- Sessions: when each of the Fox's loops runs (same rules as the desktop app; checked again on Save) ----
const SESS_TAG = {event: "triggered: the watcher wakes the Fox", forge: "triggered: after the Warden's hunt", manual: "triggered: Run trading loop"};
function sessRows() { return changes.sessions ? changes.sessions : M.sessions.rows; }
function sessEdit(name, k, v) {
  if (!changes.sessions) changes.sessions = JSON.parse(JSON.stringify(M.sessions.rows));
  const r = changes.sessions.find(x => x.name === name); if (r) r[k] = v; bar();
}
function sessAt(at) {
  const m = String(at).trim().toLowerCase().match(/^(?:(open|close)\s*([+-])\s*(\d{1,3})|(\d{1,2}):(\d{2}))$/);
  if (!m) return null;
  if (m[1]) { const n = +m[3] * (m[2] === "+" ? 1 : -1); return Math.abs(n) > 600 ? null : n ? `${Math.abs(n)} min ${n < 0 ? "before" : "after"} the ${m[1]}` : `at the ${m[1]}`; }
  return +m[4] > 23 || +m[5] > 59 ? null : `${m[4].padStart(2, "0")}:${m[5]} MT`;
}
function sessDescribe(r) {
  const t = sessAt(r.at); if (!t) return `<span class="warn">⚠ time '${esc(r.at)}': use HH:MM (Mountain), or open±minutes / close±minutes (e.g. open-45, close+10)</span>`;
  if (!r.days.length) return `<span class="warn">⚠ pick at least one day</span>`;
  if (!/:/.test(r.at) && r.when !== "market open today") return `<span class="warn">⚠ a time from the open/close needs 'market open today'</span>`;
  const D = M.sessions.days, d = r.days.join() === D.slice(0, 5).join() ? "Mon-Fri" : r.days.length === 7 ? "every day" : r.days.join(", ");
  const w = {"market open today": "market days only", "market open tomorrow": "only before a market day", "any day": "even when the market is closed"}[r.when];
  let tt = t; const ev = +(r.every || 0);
  if (ev) {
    if (!Number.isInteger(ev) || ev < 15 || ev > 240) return `<span class="warn">⚠ repeat every must be 0 (once) or 15-240 minutes</span>`;
    const u = sessAt(r.until || "close-60"); if (!u) return `<span class="warn">⚠ until '${esc(r.until)}': use HH:MM (Mountain), or open±minutes / close±minutes</span>`;
    if (!/:/.test(r.until || "close-60") && r.when !== "market open today") return `<span class="warn">⚠ an until time from the open/close needs 'market open today'</span>`;
    tt = `every ${ev} min from ${t} until ${u}`;
  }
  return `→ ${esc(tt)}, ${esc(d)}, ${esc(w)}${r.enabled ? "" : " (OFF)"}`;
}
function sessionsHtml() {
  const S_ = M.sessions; let h = `<div class="small muted" style="margin-bottom:8px">When the Fox runs his loops. Scheduled sessions are booked every day at 00:05 MT (and again when you Save here).
    <b>Time</b>: HH:MM Mountain, or minutes from the market's open/close (open-45, close+10: half days shift with it). <b>Repeat</b>: run again every N minutes (15-240) until the until time, like the intraday check; a repeat within 10 minutes of another session is left out, and one is skipped while another run is still going. <b>Runs on</b>: market days only, the evening before a market day (like Sunday's overnight session), or any day.
    <b>May buy</b>: whether the run may open new trades (managing exits is always allowed). <b>Focus</b>: what the run is for; the Fox reads it at the start of the run.</div>`;
  for (const r of sessRows()) {
    const n = q(r.name), sch = r.kind === "scheduled";
    h += `<div class="card"><div class="row"><div><b class="gold">${esc(r.name)}</b> <span class="small muted">${sch ? (r.builtin ? "built-in" : "yours") : esc(SESS_TAG[r.name] || "triggered")}</span></div>
      <div class="btns">${sch ? `<button class="tog ${r.enabled ? "on" : ""}" onclick="sessEdit(${n},'enabled',!this.classList.contains('on'));settings()">${r.enabled ? "ON" : "OFF"}</button>` : ""}
      ${sch && !r.builtin ? `<button class="sm danger" onclick="sessDelete(${n})">Delete</button>` : ""}</div></div>`;
    if (sch) {
      h += `<div class="field"><label>Time</label><div><input type="text" value="${esc(r.at)}" style="max-width:120px" onchange="sessEdit(${n},'at',this.value.trim().toLowerCase());settings()"></div></div>
        <div class="field"><label>Runs on</label><div><select onchange="sessEdit(${n},'when',this.value);settings()">${S_.when.map(w => `<option ${w === r.when ? "selected" : ""}>${esc(w)}</option>`).join("")}</select></div></div>
        <div class="field"><label>Repeat</label><div class="btns"><span class="small muted">every</span><input type="number" min="0" max="240" step="5" value="${+(r.every || 0)}" style="max-width:80px" onchange="sessEdit(${n},'every',Math.max(0, parseInt(this.value, 10) || 0));settings()"><span class="small muted">min until</span><input type="text" value="${esc(r.until || "close-60")}" style="max-width:120px" onchange="sessEdit(${n},'until',this.value.trim().toLowerCase());settings()"><span class="small muted">(0 = run once)</span></div></div>
        <div class="field"><label>Days</label><div class="btns">${S_.days.map(d => `<button class="sm tog ${r.days.includes(d) ? "on" : ""}" onclick="sessDay(${n},'${d}')">${d}</button>`).join("")}</div></div>
        <div class="small muted" style="margin:2px 0 6px">${sessDescribe(r)}</div>`;
    }
    h += `<div class="field"><label>May buy</label><div><button class="tog ${r.entries ? "on" : ""}" onclick="sessEdit(${n},'entries',!this.classList.contains('on'));settings()">${r.entries ? "ON" : "OFF"}</button></div></div>
      <div class="field"><label>Focus</label><div><textarea onchange="sessEdit(${n},'focus',this.value)">${esc(r.focus)}</textarea></div></div></div>`;
  }
  h += `<div class="card"><h2>Add a session</h2><div class="btns"><input id="newsess" placeholder="name, e.g. lunch" autocapitalize="none" style="flex:1;min-width:160px">
    <button class="primary" onclick="sessAdd()">+ Add</button></div><div class="small muted" id="sessmsg" style="margin-top:6px">2-20 lowercase letters or digits, starting with a letter. Set its time and focus, then Save.</div></div>`;
  return h;
}
function sessDay(name, d) {
  const r = sessRows().find(x => x.name === name), days = r.days.includes(d) ? r.days.filter(x => x !== d) : [...r.days, d];
  sessEdit(name, "days", M.sessions.days.filter(x => days.includes(x))); settings();
}
function sessAdd() {
  const name = $("#newsess").value.trim().toLowerCase();
  if (!/^[a-z][a-z0-9]{1,19}$/.test(name)) { $("#sessmsg").textContent = "Use 2-20 lowercase letters or digits, starting with a letter."; return; }
  if (sessRows().some(x => x.name === name) || M.sessions.reserved.includes(name)) { $("#sessmsg").textContent = `'${name}' is already taken.`; return; }
  if (!changes.sessions) changes.sessions = JSON.parse(JSON.stringify(M.sessions.rows));
  changes.sessions.push({name, kind: "scheduled", builtin: false, enabled: true, at: "12:00", days: M.sessions.days.slice(0, 5),
                         when: "market open today", entries: false, focus: ""});
  bar(); settings();
}
function sessDelete(name) {
  if (!confirm(`Delete the '${name}' session? (takes effect when you Save)`)) return;
  if (!changes.sessions) changes.sessions = JSON.parse(JSON.stringify(M.sessions.rows));
  changes.sessions = changes.sessions.filter(x => x.name !== name); bar(); settings();
}
// ---- which Claude account pays for the brains (main / backup), with sign-in by link + code ----
let LOGIN = null;
async function accountsCard() {
  const box = $("#acct"); if (!box) return;
  let a; try { a = await get("accounts"); } catch (e) { box.innerHTML = `<span class="err">${esc(e.message)}</span>`; return; }
  const act = a.active.active;
  let h = `<h2>Claude account (whose usage the brains use)</h2><div class="small muted" style="margin-bottom:8px">Main = your usual Claude login (shared with your own Claude Code). Backup = a second account signed in only for the Fox. Takes effect from the next run or chat reply. Connect the Robinhood connector in the backup account's claude.ai settings too.</div>`;
  for (const [name, label] of Object.entries(a.labels)) {
    const i = a.accounts[name], on = act === name;
    h += `<div class="sect"><div class="row"><b>${esc(label)}</b>${on ? '<span class="pill good">● in use</span>' : ""}</div>
      <div class="small ${i.logged_in ? "" : "warn"}">${i.logged_in ? `signed in as ${esc(i.email)} (${esc(i.plan || i.method)})` : "not signed in"}</div>
      <div class="btns" style="margin-top:6px">
        ${on ? "" : `<button class="sm primary" ${i.logged_in ? "" : "disabled"} onclick="useAccount(${q(name)})">Use this account</button>`}
        <button class="sm" onclick="startLogin(${q(name)})">${i.logged_in ? "Log in again" : "Log in"}</button>
        ${i.logged_in ? `<button class="sm danger" onclick="logoutAccount(${q(name)})">Log out</button>` : ""}</div></div>`;
  }
  if (a.active.at) h += `<div class="small muted">switched ${esc(a.active.by || "")} ${when(a.active.at)}${a.active.why ? ": " + esc(a.active.why) : ""}</div>`;
  h += `<div id="loginbox"></div>`;
  box.innerHTML = h; drawLogin();
}
async function useAccount(name) {
  try { await post("brain/account", {name}); } catch (e) { alert(e.message); }
  accountsCard();
}
async function logoutAccount(name) {
  if (!confirm(`Log out of the ${name} Claude account?` + (name === "main" ? "\n\nThis is your usual Claude login: it also logs out your own Claude Code on the PC." : ""))) return;
  try { await post("brain/logout", {name}); } catch (e) { alert(e.message); }
  accountsCard();
}
async function startLogin(name) {
  LOGIN = {account: name, state: "starting"}; drawLogin();
  try { LOGIN = await post("brain/login", {name}); } catch (e) { LOGIN = {account: name, state: "failed", last_line: e.message}; }
  drawLogin(); pollLogin();
}
function drawLogin() {
  const box = $("#loginbox"); if (!box || !LOGIN) return;
  const L = LOGIN;
  if (L.state === "done") { box.innerHTML = `<div class="card good">Signed in to the ${esc(L.account)} account.</div>`; return; }
  if (L.state === "failed" || L.state === "timed out") { box.innerHTML = `<div class="card warn">Sign-in ${esc(L.state)}: ${esc(L.last_line || "")}</div>`; return; }
  box.innerHTML = `<div class="card"><b>Sign in: ${esc(L.account)} account</b>
    <ol class="small" style="padding-left:18px"><li>Open the link and sign in with the <b>${esc(L.account)}</b> account.</li>
    <li>Claude shows a code: paste it below and submit.</li></ol>
    ${L.url ? `<div class="btns"><a href="${esc(L.url)}" target="_blank" rel="noopener"><button class="sm primary">Open Claude's sign-in</button></a></div>` : '<div class="muted small">starting…</div>'}
    <div class="btns" style="margin-top:8px"><input id="lcode" placeholder="paste the code" style="flex:1;min-width:200px"><button class="sm" onclick="sendCode()">Submit code</button></div>
    <div class="small muted" id="lmsg">${esc(L.last_line || "")}</div></div>`;
}
async function sendCode() {
  const c = $("#lcode").value.trim(); if (!c || !LOGIN) return;
  try { LOGIN = {...LOGIN, ...(await post("brain/login/code", {id: LOGIN.id, code: c}))}; } catch (e) { $("#lmsg").textContent = e.message; return; }
  $("#lmsg").textContent = "code sent; finishing…";
}
async function pollLogin() {
  while (LOGIN && LOGIN.id && !["done", "failed", "timed out", "unknown"].includes(LOGIN.state)) {
    await new Promise(r => setTimeout(r, 2000));
    try { const r = await get("login?id=" + LOGIN.id); const keep = $("#lcode") ? $("#lcode").value : "";
          const changed = r.state !== LOGIN.state || r.url !== LOGIN.url; LOGIN = {...LOGIN, ...r};
          if (changed) { drawLogin(); if ($("#lcode")) $("#lcode").value = keep; } } catch (e) { break; }
  }
  if (LOGIN && LOGIN.state === "done") { accountsCard(); if (setupWaiting) setTimeout(setupCheck, 1500); }
}

// ---- Robinhood: the broker link (the same as Control → Robinhood in the desktop app; both use rh_link) ----
let RH = null;
// ---- Packs: share spells, skills and enchanted items (the same as the desktop app's Control → Packs) ----
function packsHtml() {
  return `<div class="card"><h2>Packs: share spells, skills and enchanted items</h2>
    <div class="small muted" style="margin-bottom:8px">A pack holds your custom spells, your skills, your crowned and ON enchanted items (with their backtests) and the tickers and inverse pairs they use. Never your logins, account numbers, trades, memory, chat or standing orders.
      Importing adds only what this install doesn't have yet and never changes what it has. <b>Everything arrives switched OFF</b>: spells off, skills off, items crowned but off, tickers with trading off. Nothing trades until you switch it on (Spells, Skills, Inventory, Sectors).</div>
    <div class="field"><label>Import from</label><div><input id="packsrc" type="text" value="${esc(M.pack_url || "")}" autocapitalize="none"></div></div>
    <div class="small muted">A file path on this PC or a link. The link already filled in is the owner's published pack (GitHub Release).</div>
    <div class="btns" style="margin-top:8px"><button class="primary" onclick="packAct('import')">Import</button>
      <button onclick="packAct('export')">Export my pack</button><a class="small" href="/api/pack" download="dreadfox-pack.json">Download my pack</a></div>
    <div id="packout" class="small" style="margin-top:8px"></div></div>`;
}
async function packAct(what) {
  if (what === "import" && !confirm("Add this pack's spells, skills, items and tickers to this install? Everything arrives switched OFF, and nothing you already have is changed.")) return;
  const o = $("#packout"); o.innerHTML = `<span class="muted">${what === "import" ? "Importing" : "Exporting"}…</span>`;
  try {
    const r = await post("pack/" + what, what === "import" ? {src: $("#packsrc").value.trim()} : {});
    if (r.added) {
      const a = r.added, sk = Object.values(r.skipped).reduce((n, v) => n + v.length, 0);
      o.textContent = `Import: added ${a.spells.length} spell(s), ${a.skills.length} skill(s), ${a.items.length} item(s), ${a.tickers.length} ticker(s), ${a.pairs.length} pair(s), all switched off${sk ? `; already here: ${sk}` : ""}`;
      M = await get("settings");
    } else o.textContent = `Exported: ${r.path} (${r.spells.length} spell(s), ${r.skills.length} skill(s), ${r.items.length} item(s), ${r.tickers.length} ticker(s), ${r.pairs.length} pair(s))`;
  } catch (e) { o.innerHTML = `<span class="err">${esc(e.message)}</span>`; }
}
function robinhoodHtml() {
  setTimeout(rhCard, 0);
  return `<div class="card" id="rhcard"><span class="muted">checking the Robinhood link…</span></div>
    <div class="card"><h2>Log in</h2>
      <div class="small muted" style="margin-bottom:8px">Your Robinhood email and password. Robinhood then texts or emails you a code, or asks you to approve the login in its app. Once it accepts, the session and your login are saved privately on the PC so the loops can renew the session by themselves.</div>
      <div class="field"><label>Robinhood email</label><div><input id="rhemail" type="email" autocomplete="username" autocapitalize="none" placeholder="you@example.com"></div></div>
      <div class="field"><label>Password</label><div><input id="rhpw" type="password" autocomplete="current-password"></div></div>
      <div class="btns" style="margin-top:6px"><button class="primary" onclick="rhLogin(false)">Log in</button></div>
      <div id="rhjob"></div>
      <div class="small muted" style="margin-top:8px">Your password goes only to Robinhood's login and is saved in a file on the PC that only you can read. It is never shown again. An authenticator-app key in that file, if you set one up, fills in codes by itself.</div></div>`;
}
async function rhCard() {
  const box = $("#rhcard"); if (!box) return;
  box.innerHTML = `<span class="muted">checking the Robinhood link…</span>`;
  let i; try { i = await get("robinhood"); } catch (e) { box.innerHTML = `<span class="err">${esc(e.message)}</span>`; return; }
  const st = {connected: ["good", "● Linked: the session is accepted"], offline: ["warn", "● Offline: no network to check"],
              needs_login: ["bad", "● Not linked: log in below"]}[i.status] || ["muted", "● unknown"];
  const L = i.last;
  box.innerHTML = `<h2>Robinhood broker link</h2>
    <div class="small muted" style="margin-bottom:8px">The Fox and his loops trade through this login. Log out unlinks the broker: nothing trades until you log in again.</div>
    <div class="${st[0]}"><b>${st[1]}</b>${i.detail ? ` <span class="small">(${esc(i.detail)})</span>` : ""}</div>
    <div class="small">Saved login: ${i.email && i.password_saved ? `${esc(i.email)} (password saved)` : "none"}</div>
    <div class="small">Verification: ${esc(i.method)}</div>
    <div class="small">Saved session: ${i.session_saved ? "since " + when(i.session_since) : "none"}</div>
    ${L ? `<div class="small muted">Last change: ${esc(L.status)} by ${esc(L.by || "")} ${when(L.ts)}${L.detail ? " (" + esc(L.detail) + ")" : ""}</div>` : ""}
    <div class="btns" style="margin-top:8px"><button class="sm" onclick="rhCard()">Check now</button>
      ${i.email && i.password_saved ? `<button class="sm" onclick="rhLogin(true)">Reconnect with the saved login</button>` : ""}
      ${i.session_saved || i.email ? `<button class="sm danger" onclick="rhLogout()">Log out</button>` : ""}</div>`;
}
function rhDraw() {
  const box = $("#rhjob"); if (!box || !RH) return;
  const cls = RH.state === "done" ? "good" : (RH.state === "failed" || RH.state === "unknown") ? "warn" : "";
  box.innerHTML = `<div class="small ${cls}" style="margin-top:8px">${esc(RH.message || "")}</div>` +
    (RH.state === "code" ? `<div class="btns" style="margin-top:6px"><input id="rhcode" inputmode="numeric" autocomplete="one-time-code" placeholder="${esc(RH.kind || "")} code" style="width:140px">
      <button class="sm primary" onclick="rhCode()">Submit code</button></div>` : "");
}
async function rhLogin(saved) {
  const email = saved ? "" : $("#rhemail").value.trim(), password = saved ? "" : $("#rhpw").value;
  if (!saved && !(email && password)) { RH = {state: "failed", message: "Enter your Robinhood email and password."}; rhDraw(); return; }
  RH = {state: "starting", message: "Logging in to Robinhood…"}; rhDraw();
  try { RH = await post("robinhood/login", {email, password}); } catch (e) { RH = {state: "failed", message: e.message}; }
  if ($("#rhpw")) $("#rhpw").value = "";                       // never keep the password on the page
  rhDraw(); rhPoll();
}
async function rhCode() {
  const c = ($("#rhcode") || {}).value || ""; if (!c.trim() || !RH) return;
  try { RH = await post("robinhood/login/code", {id: RH.id, code: c}); } catch (e) { RH = {...RH, message: e.message}; }
  rhDraw(); rhPoll();
}
let rhPolling = false;
async function rhPoll() {
  if (rhPolling) return; rhPolling = true;
  try {
    while (RH && RH.id && ["starting", "code", "approve"].includes(RH.state)) {
      await new Promise(r => setTimeout(r, 2000));
      let r; try { r = await get("robinhood/login?id=" + RH.id); } catch (e) { break; }
      const changed = r.state !== RH.state || r.message !== RH.message; RH = {...RH, ...r};
      if (changed) rhDraw();                                    // a code being typed stays
    }
  } finally { rhPolling = false; }
  if (RH && ["done", "failed"].includes(RH.state)) rhCard();
  if (RH && RH.state === "done" && setupWaiting) setTimeout(setupCheck, 1500);
}
async function rhLogout() {
  if (!confirm("Log out of Robinhood?\n\nThis unlinks the broker: the session is ended at Robinhood and your saved email and password are forgotten. Nothing trades until you log in again.")) return;
  try { await post("robinhood/logout"); RH = {state: "done", message: "Logged out."}; } catch (e) { RH = {state: "failed", message: e.message}; }
  rhDraw(); rhCard();
}

function brainHtml() {
  const B = M.brain; let h = `<div class="card" id="acct"><span class="muted">checking the Claude accounts…</span></div>`;
  setTimeout(accountsCard, 0);
  const au = changes.values["brain.claude_account.auto_switch"]?.[0] ?? !!(B.claude_account || {}).auto_switch;
  h += `<div class="card"><div class="field"><label>Switch to the backup Claude account automatically when the main one is out of usage<br><span class="small muted">Retries the run there at once; the main account is re-checked every 30 minutes and taken back when it answers. Only after both fail do jobs use their local backup model.</span></label>
    <div><button class="tog ${au ? "on" : ""}" onclick="this.classList.toggle('on');this.textContent=this.classList.contains('on')?'ON':'OFF';setVal('brain.claude_account.auto_switch',this.classList.contains('on'),'bool')">${au ? "ON" : "OFF"}</button></div></div></div>`;
  if (B.status && B.status.down) h += `<div class="banner">⚠ Claude is marked UNAVAILABLE since ${esc((B.status.since || "").slice(0, 16))}: jobs with a backup use it.</div>`;
  h += `<div class="small muted" style="margin-bottom:8px">Claude Code stays the harness; this picks the model behind it. Takes effect from the next run or chat reply after Save.</div><div class="grid2">`;
  const bf = (path, label, val, opts, listId) => {
    const v = path in changes.values ? changes.values[path][0] : val;
    const inp = opts ? `<select onchange="setVal(${q(path)},this.value,'text')">${opts.map(o => `<option value="${esc(o)}" ${String(o) === String(v) ? "selected" : ""}>${esc(o || "(none)")}</option>`).join("")}</select>`
                     : `<input type="text" value="${esc(v)}" ${listId ? `list="${listId}"` : ""} onchange="setVal(${q(path)},this.value,'text')">`;
    return `<div class="field" data-path="${esc(path)}"><label>${label}</label><div>${inp}</div></div>`;
  };
  for (const [role, title] of Object.entries(B.role_titles)) {
    const c = B.roles[role];
    h += `<div class="card"><h2>${esc(title)}</h2>` +
      bf(`brain.${role}.provider`, "Provider", c.provider, B.providers) +
      bf(`brain.${role}.model`, `Model <span class="tap small" onclick="loadModels('m-${role}','brain.${role}.provider')">↻ load models</span>`, c.model, null, `m-${role}`) +
      `<datalist id="m-${role}">${B.claude_models.map(m => `<option value="${esc(m)}">`).join("")}</datalist>` +
      bf(`brain.${role}.effort`, "Effort (thinking; lower = fewer tokens)", c.effort, B.efforts) +
      bf(`brain.${role}.fallback_model`, "Fallback model when busy (Claude only, optional)", c.fallback_model || "", ["", ...B.claude_models.slice(1)]);
    for (const jb of (role === "run" ? ["run", "forge"] : [role])) {
      const bk = B.backup[jb] || {}, lbl = {run: ": trading loops", forge: ": forge loop"}[jb] || "";
      h += bf(`brain.backup.${jb}.provider`, `Backup when Claude is unavailable${lbl}`, bk.provider || "", ["", "lmstudio", "ollama"]) +
           bf(`brain.backup.${jb}.model`, `Backup model${lbl} <span class="tap small" onclick="loadModels('b-${jb}','brain.backup.${jb}.provider')">↻ load models</span>`, bk.model || "", null, `b-${jb}`) +
           `<datalist id="b-${jb}"></datalist>`;
    }
    h += `<div class="btns" style="margin-top:8px"><button onclick="testBrain('${role}', this)">Test this brain (saved settings)</button></div><div class="small muted" id="t-${role}"></div></div>`;
  }
  const alt = changes.values["brain.local.allow_trading_runs"]?.[0] ?? B.local.allow_trading_runs;
  h += `<div class="card"><h2>Local models (optional)</h2>` +
    bf("brain.local.lmstudio_url", "LM Studio server", B.local.lmstudio_url) + bf("brain.local.ollama_url", "Ollama server", B.local.ollama_url) +
    `<div class="field"><label>Allow a local model to run trading sessions (real orders) as the MAIN model</label>
      <div><button class="tog ${alt ? "on" : ""}" onclick="this.classList.toggle('on');this.textContent=this.classList.contains('on')?'ON':'OFF';setVal('brain.local.allow_trading_runs',this.classList.contains('on'),'bool')">${alt ? "ON" : "OFF"}</button></div></div></div>`;
  return h + `</div>`;
}
async function loadModels(listId, providerPath) {
  const el = document.querySelector(`[data-path="${providerPath}"] select`);
  const provider = el ? el.value : "";
  if (!provider) { alert("choose a provider first"); return; }
  try { const r = await get(`models?provider=${encodeURIComponent(provider)}`);
        document.getElementById(listId).innerHTML = r.models.map(m => `<option value="${esc(m)}">`).join("");
        alert(r.error ? r.error : `${r.models.length} model(s) on ${provider}: click the model box to pick`); }
  catch (e) { alert(e.message); }
}
async function testBrain(role, btn) {
  btn.disabled = true; $(`#t-${role}`).textContent = "asking… (a few tokens)";
  try { const r = await post("brain/test", {role}); $(`#t-${role}`).textContent = (r.ok ? "✓ " : "✗ ") + r.message; }
  catch (e) { $(`#t-${role}`).textContent = "✗ " + e.message; }
  btn.disabled = false;
}
async function saveSettings() {
  const body = {...changes, sessions: changes.sessions ? Object.fromEntries(changes.sessions.map(({name, kind, builtin, describe, ...r}) => [name, r])) : null};
  try { const r = await post("settings/save", body);
        changes = {values:{}, assets:{}, slots:{}, sessions:null}; M = await get("settings"); render(); alert(`Saved ${r.saved} change(s). The Fox uses them from his next run.` + (r.replanned ? " Today's sessions are being booked again." : "")); }
  catch (e) { alert("Not saved: " + e.message); }
}
function discard() { if (confirm("Discard your unsaved changes?")) { changes = {values:{}, assets:{}, slots:{}, sessions:null}; render(); } }
window.addEventListener("beforeunload", e => { if (nChanges()) { e.preventDefault(); e.returnValue = ""; } });

// ======================= menu, routing, refresh =======================
const pages = {overview, chat, scanner, battle, warden, items, workshop, inventory, control};
const REFRESH = {overview: 5000, chat: 3000, battle: 3000, scanner: 60000};   // the others refresh when opened
let busy = false;
async function render() {
  if (busy) return; busy = true;
  try { await pages[tab](); }
  catch (e) { if (!$("#main").innerHTML || tab !== "overview") $("#main").innerHTML = `<div class="card err">${esc(e.message)}</div>`; }
  busy = false;
}
$("#nav").innerHTML = `<div class="brand">🦊 Dread Fox</div>` + PAGES.map(([k, ic, label]) =>
  `<button data-tab="${k}"><span class="ic">${ic}</span><span>${label}</span></button>`).join("");
function show(t, push = true) {
  if (t === "champions") t = "items";                     // the old name of the Enchanted Items page
  if (!pages[t]) t = "overview";
  if (tab === "control" && t !== "control" && nChanges() && !confirm("You have unsaved settings. Leave them for now? (they stay until you Save or Discard)")) return;
  tab = t;
  document.querySelectorAll("nav button").forEach(x => x.classList.toggle("on", x.dataset.tab === t));
  if (push) history.replaceState(null, "", "#" + t + (t === "control" ? "/" + encodeURIComponent(sub) : ""));
  $("#main").innerHTML = ""; chatSig = ""; closeModal(); bar(); window.scrollTo(0, 0); render();
}
document.querySelectorAll("nav button").forEach(b => b.onclick = () => show(b.dataset.tab));
setInterval(() => {
  if (document.hidden || $("#modal").style.display === "block") return;
  const every = REFRESH[tab]; if (!every) return;
  const now = Date.now(); if (now - (window._last || 0) < every - 200) return;
  window._last = now;
  if (tab === "control" || (document.activeElement && ["INPUT", "SELECT"].includes(document.activeElement.tagName))) return;
  render();
}, 1000);
setInterval(() => { if (!document.hidden && tab !== "overview") get("state").then(s => { S = s; header(s); }).catch(() => {}); }, 15000);
document.addEventListener("visibilitychange", () => { if (!document.hidden) render(); });
{ const [want, sub0] = location.hash.slice(1).split("/"); if (sub0) sub = decodeURIComponent(sub0); show(want || "overview", false); }
get("state").then(s => { S = s; header(s); }).catch(() => {});
if (!SK.chosen) lookDialog(true);                         // first start: pick DreadFox or Swifty
else setupCheck();                                        // then: connect Robinhood, Claude and phone alerts

// First start on a new computer: the same checklist as the desktop app (dreadfox/first_setup.py). It stays up and
// ticks itself off while the user logs in; each button opens the Control sub menu where that login happens.
let setupTimer = null, setupWaiting = false;   // waiting: the user went to log in; the list returns when a login finishes
async function setupCheck(force = false) {
  let st;
  try { st = await get("setup"); } catch (e) { return; }
  const open = $("#modal").style.display === "block" && $("#setupbox");
  if (st.done && !force) { if (open) closeModal(); clearTimeout(setupTimer); return; }
  if (!open && $("#modal").style.display === "block") { setupTimer = setTimeout(setupCheck, 5000); return; }
  const row = (ok, title, tab, extra = "") => `<div class="card" style="display:flex;align-items:center;gap:10px;margin:6px 0">
      <b style="width:1.4em;color:${ok ? "#7ed957" : "var(--muted)"}">${ok === null ? "•" : ok ? "✓" : "○"}</b>
      <div style="flex:1">${title}${extra ? `<div class="small muted">${extra}</div>` : ""}</div>
      <button class="sm" onclick="sub=${q(tab)};closeModal();clearTimeout(setupTimer);setupWaiting=true;show('control')">Open</button></div>`;
  modal(`<div id="setupbox"><h2>Get connected</h2><div class="small muted">Three logins and the Fox is ready. Each opens in Control; this list ticks itself off.</div>
    ${row(st.robinhood && st.account, "1. Robinhood: log in (your trading account is found by itself)", "Robinhood", st.account_hint)}
    ${row(st.claude, "2. Claude: sign in with your Claude subscription (the Fox's brain)", "Brain")}
    ${row(null, "3. Phone alerts: in the ntfy app, subscribe to your topic", "Alerts", "topic: " + esc(st.alerts_topic))}
    ${st.paused ? `<div class="small warn" style="margin-top:8px">Trading is paused: when you're ready, press ▶ Resume trading in Control.</div>` : ""}
    <div class="btns" style="justify-content:flex-end;margin-top:8px"><button onclick="closeModal();clearTimeout(setupTimer)">Close</button></div></div>`);
  clearTimeout(setupTimer); setupTimer = setTimeout(setupCheck, 5000);
}
