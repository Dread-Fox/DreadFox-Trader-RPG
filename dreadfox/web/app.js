// Dread Fox in the browser: the desktop app's pages, like for like, served by dreadfox/web.py.
const $ = s => document.querySelector(s);
const esc = s => String(s ?? "").replace(/[&<>"']/g, c => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
const usd = (v, d=0) => v == null ? "–" : (v < 0 ? "-$" : "$") + Math.abs(v).toLocaleString(undefined, {minimumFractionDigits:d, maximumFractionDigits:d});
const pct = (v, d=2) => v == null ? "–" : (v > 0 ? "+" : "") + (+v).toFixed(d) + "%";
const num = (v, d=2) => v == null ? "–" : (+v).toFixed(d);
const cls = v => v == null ? "" : v >= 0 ? "good" : "bad";
const when = t => t ? String(t).replace("T", " ").slice(0, 16) : "–";
const q = s => `'${esc(String(s).replace(/\\/g, "\\\\").replace(/'/g, "\\'"))}'`;   // a JS string inside an onclick

const PAGES = [["overview", "🦊", "Overview"], ["chat", "💬", "Chat"], ["scanner", "📡", "Scanner"], ["battle", "⚔", "Battlefield"],
               ["warden", "🦉", "Warden"], ["champions", "🏆", "Champions"], ["workshop", "⚗", "Workshop"],
               ["inventory", "🎒", "Inventory"], ["control", "⚙", "Control"]];
let tab = "overview", S = null;

async function get(p) {
  const r = await fetch("/api/" + p, {cache:"no-store"});
  let j; try { j = await r.json(); } catch (e) { throw new Error(`the server answered ${r.status}`); }
  if (!r.ok) throw new Error(j.error || r.status); return j;
}
async function post(p, body={}) {
  const r = await fetch("/api/" + p, {method:"POST", headers:{"content-type":"application/json", "X-Fox":"1"}, body:JSON.stringify(body)});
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
    fs = Date.now() < foxOnce.until ? `/anim/${fox}.webp?play=${encodeURIComponent(foxOnce.id)}` : "/anim/idle.webp";
  } else fs = `/anim/${portrait ? sp.portrait : fox}.webp`;
  if (f.getAttribute("src") !== fs) f.setAttribute("src", fs);
  // the owl: idle loops beside the Fox; a nod or veto plays once and holds its last frame
  if (sp.owl && !portrait) {
    if (sp.owl !== "warden_idle" && !owlOnce.startsWith(sp.owl + "@")) owlOnce = sp.owl + "@" + Date.now();
    if (sp.owl === "warden_idle") owlOnce = "";
    const os = sp.owl === "warden_idle" ? "/anim/warden_idle.webp" : `/anim/${sp.owl}.webp?play=${encodeURIComponent(owlOnce)}`;
    if (!(o.getAttribute("src") || "").startsWith(`/anim/${sp.owl}.webp`)) o.setAttribute("src", os);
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
  const sig = JSON.stringify([c.messages.length, c.messages.at(-1)?.ts, c.busy, c.hidden]);
  if (sig === chatSig && !scroll) return;
  const first = chatSig === ""; chatSig = sig;
  $("#hidden-note").innerHTML = c.hidden ? `<div class="muted small" style="margin-bottom:6px">${c.hidden} earlier messages hidden (the Fox still remembers them) — <span class="tap" onclick="post('chat/showall').then(()=>renderChat(true))">show them</span></div>` : "";
  let h = "";
  for (const m of c.messages) {
    const who = m.role === "user" ? "" : m.role === "fox" ? (m.note ? "📜 Fox (from his run)" : "Fox") : m.role === "warden" ? "🦉 Warden" : "";
    h += `<div class="msg ${esc(m.role)}">${who ? `<span class="who">${who}: </span>` : ""}${esc(m.text)}</div>`;
  }
  if (c.busy) h += `<div class="msg system">the Fox is thinking…</div>`;
  const atEnd = box.scrollTop + box.clientHeight >= box.scrollHeight - 60;
  box.innerHTML = h;
  if (scroll || atEnd || first) box.scrollTop = box.scrollHeight;
}
async function clearChat() { await post("chat/clear"); renderChat(true); }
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
  $("#main").innerHTML = h;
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
async function warden() {
  const w = await get("warden");
  const st = w.status || {}, fg = w.forge || {};
  let h = `<div class="grid2"><div class="card"><h2 class="owl">🦉 The Warden · Lv${w.warden.level ?? "?"} ${esc(w.warden.title || "")}</h2>
      <div>hunt: <b>${esc(st.state)}</b> <span class="muted">${esc(st.detail || "")} · ${when(st.ts)}</span></div>
      <div>forge: <b class="${fg.state === "failed" ? "warn" : ""}">${esc(fg.state || "–")}</b> <span class="muted">${when(fg.ts)}${fg.exit ? ` (exit ${fg.exit}${fg.exit === 124 ? ": ran out of time" : ""})` : ""}</span></div>
      <div class="btns" style="margin-top:10px"><button onclick="doAct('hunt','Start an owl hunt for the tickers still missing a strategy?')">🦉 Hunt now</button>
        <button onclick="doAct('forge','Start the Fox\\'s forge on the Warden\\'s last hunt now?')">⚒ Forge now</button></div></div>
    <div class="card"><h2 class="owl">The owl's notes ${w.for_day ? `<span class="muted small">for ${esc(w.for_day)}</span>` : ""}</h2><div class="pre small scroll" style="max-height:220px">${esc(w.summary || "No notes yet.")}</div></div></div>`;
  h += `<div class="card"><h2>Enchanted items (${w.items.length})</h2>` + table(["", "Item", "Ticker", "Stage", ["Score", 1], ["Out-of-sample", 1], "Evidence", "Actions"], w.items.map(it =>
    `<tr><td>${esc(it.icon)}</td><td><span class="tap" onclick="results(${q(it.gid)},${q(it.symbol)})">${esc(it.title)}</span>${it.champion ? ' <span class="pill gold">champion</span>' : ""}<br><span class="muted small">${esc(it.lore)}</span></td>
     <td>${esc(it.symbol)}</td><td>${esc(it.stage)}</td><td class="num">${num(it.score)}</td><td class="num">${num(it.oos)}</td>
     <td class="small ${String(it.evidence).startsWith("✓") ? "good" : "muted"}">${esc(it.evidence)}</td><td><div class="btns">${itemButtons(it)}</div></td></tr>`)) + `</div>`;
  h += `<div class="card"><h2>Blueprints from the last hunt (${w.blueprints.length})</h2>` + table(["", "Blueprint", "Ticker", "Bars", ["Trades", 1], ["Return", 1], ["Buy & hold", 1], ["Win", 1], ["Score", 1], ["Champion", 1], "Status", ""], w.blueprints.map(b =>
    `<tr><td>${esc(b.icon)}</td><td><span class="tap" onclick="results(${q(b.id)},${q(b.symbol)})">${esc(b.title || b.id)}</span><br><span class="muted small">${esc(b.comment)}</span>
       ${b.shortfall ? `<br><span class="warn small">${esc(b.shortfall)}</span>` : ""}</td><td>${esc(b.symbol)}</td><td>${esc(b.tf)}</td>
     <td class="num">${b.trades ?? "–"} <span class="muted small">(${b.oos_trades ?? 0} oos)</span></td><td class="num ${cls(b.ret)}">${pct(b.ret, 1)}</td><td class="num">${pct(b.bh, 1)}</td>
     <td class="num">${b.win == null ? "–" : Math.round(b.win) + "%"}</td><td class="num">${num(b.score)}</td><td class="num">${num(b.champion_score)}</td>
     <td>${b.beats ? '<span class="pill good">beats</span>' : `<span class="pill">${esc(b.status)}</span>`}</td>
     <td><button class="sm" onclick="crown(${q(b.id)},${q(b.symbol)},${q(b.title || b.id)})">Crown</button></td></tr>`)) + `</div>`;
  $("#main").innerHTML = h;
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

// ======================= Champions =======================
async function champions() {
  const c = await get("champions"), bar = c.bar;
  let h = `<div class="card small muted">To be crowned a challenger must beat the champion by ${bar.beat_by}% on the same history, with at least ${bar.min_trades} trades
           (${bar.min_oos} out-of-sample) and no trade left open below −${bar.max_open_loss}%.</div>`;
  h += `<div class="card"><h2>Champion per ticker (${c.rows.length})</h2>` + table(["Ticker", "Kind", "Champion", "Stage", "Crowned", "Waiting challengers"], c.rows.map(r =>
    `<tr><td><b>${esc(r.symbol)}</b></td><td>${esc(r.kind)}</td>
     <td><span class="tap" onclick="results(${q(r.gid === "classic" ? "champion" : r.gid)},${q(r.symbol)})">${esc(r.name)}</span>
       <span class="tap small" onclick="explain(${q(r.gid)},${q(r.symbol)})">how it works</span>${r.why ? `<br><span class="muted small">${esc(r.why)}</span>` : ""}</td>
     <td>${esc(r.stage)}</td><td class="small">${esc(r.crowned_at)} ${r.by ? `<span class="muted">by ${esc(r.by)}</span>` : ""}</td>
     <td class="small">${r.waiting ? `${r.waiting} · <span class="${r.best.includes("QUALIFIES") ? "good" : "muted"}">${esc(r.best)}</span>` : '<span class="muted">none</span>'}</td></tr>`)) + `</div>`;
  h += `<div class="card"><h2>Challengers (${c.challengers.length})</h2>` + table(["Challenger", "Ticker", "From", "Bars", ["Trades", 1], ["Return", 1], ["Buy & hold", 1], ["Score", 1], ["Champion", 1], "Verdict", ""], c.challengers.map(x =>
    `<tr><td><span class="tap" onclick="results(${q(x.src)},${q(x.symbol)})">${esc(x.title)}</span><br><span class="muted small">${esc(x.lore)}</span></td>
     <td>${esc(x.symbol)}</td><td class="small">${esc(x.from)}</td><td>${esc(x.tf)}</td><td class="num">${x.trades ?? "–"} <span class="muted small">(${x.oos_trades ?? 0})</span></td>
     <td class="num ${cls(x.ret)}">${pct(x.ret, 1)}</td><td class="num">${pct(x.bh, 1)}</td><td class="num">${num(x.score)}</td><td class="num">${num(x.champ)}</td>
     <td class="small">${x.qualifies ? '<span class="good">QUALIFIES</span>' : `<span class="muted">${esc(x.missing)}</span>`}</td>
     <td><button class="sm ${x.qualifies ? "primary" : ""}" onclick="crown(${q(x.src)},${q(x.symbol)},${q(x.title)})">Crown</button></td></tr>`)) + `</div>`;
  $("#main").innerHTML = h;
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
      <div class="muted small" style="margin:8px 0 4px">Indicator families (pick 2-4; for uptrend_swing: one trend + oscillators)</div>
      <div class="scroll" style="max-height:200px;border:1px solid var(--edge);border-radius:8px;padding:6px">${fam}</div>
      <div class="btns" style="margin-top:8px"><button class="primary" onclick="evolveNow(this)" ${labBusy ? "disabled" : ""}>${labBusy ? "Breeding…" : "Evolve"}</button>
        <button onclick="tuneNow(this)" ${labBusy ? "disabled" : ""}>Tune the champion</button><span class="small muted" id="w-msg"></span></div></div>
    <div class="card"><h2>Workshop log</h2><div class="scroll" style="max-height:330px">` +
      w.events.map(e => `<div class="small" style="padding:3px 0;border-bottom:1px solid var(--edge)"><span class="muted">${when(e.ts)} · ${esc(e.by)} · ${esc(e.cmd)}</span>
        ${e.symbol ? `<b>${esc(e.symbol)}</b>` : ""} ${esc(e.text)}</div>`).join("") + `</div></div></div>`;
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
    if (col === 1 && row === 3) cols[1].push(`<img class="eqportrait" src="/still/${esc(v.portrait)}.png?h=420" alt="The Fox">`);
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
     <div class="eqgrid">${cols.map(c => `<div class="eqcol">${c.join("")}</div>`).join("")}</div>${box("Backpack", bp, false, "")}</div>`;
  wireTips();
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
  const top = `<div class="grid3">
    <div class="card"><div class="row"><h2 style="margin:0">Trading</h2><span class="${s.paused ? "warn" : "good"}">${s.paused ? "PAUSED" : "active"}</span></div>
      <div class="btns" style="margin-top:8px"><button class="${s.paused ? "primary" : "danger"}" onclick="pause(${!s.paused})">${s.paused ? "▶ Resume trading" : "⏸ Pause all trading"}</button></div></div>
    <div class="card"><h2>The Fox</h2><div class="btns"><button onclick="runLoop()">▶ Run trading loop</button>
      <button onclick="doAct('forge','Start the Fox\\'s forge now? He crowns the most effective strategy per ticker.')">⚒ Forge now</button></div>
      <div class="btns" style="margin-top:8px"><select id="sess"><option>premarket</option><option>open</option><option>preclose</option><option>close</option><option selected>event</option></select>
        <button onclick="runSession()">Run session now</button></div></div>
    <div class="card"><h2 class="owl">The Warden</h2><div class="btns"><button onclick="doAct('hunt','Start an owl hunt for the tickers still missing a strategy?')">🦉 Hunt now</button></div></div></div>`;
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
async function runSession() {
  const s = $("#sess").value;
  if (!confirm(`Start a '${s}' run now? It can place real orders.`)) return;
  try { const r = await post("run-session", {session: s}); alert(r.message); } catch (e) { alert(e.message); }
}

let M = null, sub = "Strategy", changes = {values:{}, assets:{}, slots:{}}, filter = "", ctlTop = "";
const nChanges = () => Object.keys(changes.values).length + Object.keys(changes.assets).length + Object.keys(changes.slots).length;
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
function sectorsHtml() {
  let h = `<div class="card"><h2>Add tickers</h2><div class="btns"><input id="addsyms" placeholder="e.g. TSLA, XLE, GLD" autocapitalize="characters" style="flex:1;min-width:180px">
     <input id="addwhy" placeholder="why (optional)" style="flex:2;min-width:180px"><button class="primary" onclick="addTickers()">Add</button></div>
     <div class="small muted" id="addmsg" style="margin-top:6px">looked up and classified on Robinhood</div></div>
     <div class="muted small" style="margin:6px 0">Universe: tick what the Fox may trade; the item type decides the equipment slot.</div><div class="grid2">`;
  for (const a0 of M.assets) {
    const a = {...a0, ...(changes.assets[a0.symbol] || {})}, s = q(a.symbol);
    const stock = a.item_type === "stock" || a.item_type === "dividend_stock";
    h += `<div class="sect"><div class="row"><b>${esc(a.symbol)}${a.added_by === "fox" ? " 🦊" : ""}</b><span class="small muted">${esc(a.sector)} · ${esc(a.element)}</span></div>
      <div class="grid">
        <button class="tog ${a.enabled ? "on" : ""}" onclick="setAsset(${s},'enabled',!this.classList.contains('on'));settings()">${a.enabled ? "trades" : "OFF"}</button>
        <select onchange="setAsset(${s},'item_type',this.value);settings()">${M.item_types.map(t => `<option ${t === a.item_type ? "selected" : ""}>${esc(t)}</option>`).join("")}</select>
        ${stock ? `<span class="small muted" style="align-self:center">not leveraged</span>` :
          `<button class="tog ${a.leveraged ? "on" : ""}" onclick="setAsset(${s},'leveraged',!this.classList.contains('on'));settings()">lev ${a.leveraged ? "ON" : "OFF"}</button>`}
        <select onchange="setAsset(${s},'trades_24h',this.value)">${["yes", "no", "?"].map(o => `<option value="${o}" ${o === a.trades_24h ? "selected" : ""}>24h: ${o}</option>`).join("")}</select>
        <button class="tog ${a.dividend ? "on" : ""}" onclick="setAsset(${s},'dividend',!this.classList.contains('on'));settings()">div ${a.dividend ? "ON" : "OFF"}</button>
      </div></div>`;
  }
  return h + `</div>`;
}
function setAsset(sym, k, v) {
  const base = M.assets.find(a => a.symbol === sym);
  const c0 = changes.assets[sym] || {enabled: base.enabled, leveraged: base.leveraged, trades_24h: base.trades_24h, dividend: base.dividend, item_type: base.item_type};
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
function brainHtml() {
  const B = M.brain; let h = "";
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
  try { const r = await post("settings/save", changes);
        changes = {values:{}, assets:{}, slots:{}}; M = await get("settings"); render(); alert(`Saved ${r.saved} change(s). The Fox uses them from his next run.`); }
  catch (e) { alert("Not saved: " + e.message); }
}
function discard() { if (confirm("Discard your unsaved changes?")) { changes = {values:{}, assets:{}, slots:{}}; render(); } }
window.addEventListener("beforeunload", e => { if (nChanges()) { e.preventDefault(); e.returnValue = ""; } });

// ======================= menu, routing, refresh =======================
const pages = {overview, chat, scanner, battle, warden, champions, workshop, inventory, control};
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
