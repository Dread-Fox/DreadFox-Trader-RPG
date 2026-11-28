// Dread Fox battlefield: bulls (bids) vs bears (asks) from the Level 2 order book.
const W = 960, H = 480, CX = W / 2, GROUND_Y = 300;
const qs = new URLSearchParams(location.search);
let symbol = (qs.get("s") || "AGQ").toUpperCase();
const demoForced = qs.get("demo") === "1";
let scene, armies = null, frame = 0;

const fmt = (n, d = 2) => (n == null ? "—" : Number(n).toLocaleString(undefined, { minimumFractionDigits: d, maximumFractionDigits: d }));

class Battle extends Phaser.Scene {
  preload() {
    for (const f of [0, 1]) {
      this.load.image(`bull_${f}`, `/static/sprites/bull_${f}.png`);
      this.load.image(`bear_${f}`, `/static/sprites/bear_${f}.png`);
    }
    this.load.image("banner_bull", "/static/sprites/banner_bull.png");
    this.load.image("banner_bear", "/static/sprites/banner_bear.png");
  }
  create() {
    scene = this;
    const g = this.add.graphics();
    g.fillGradientStyle(0x1b2a1c, 0x1b2a1c, 0x2a2016, 0x2a2016, 1);       // sky -> earth
    g.fillRect(0, 0, W, H);
    g.fillStyle(0x23331f, 1).fillRect(0, GROUND_Y - 40, W, H - GROUND_Y + 40);
    this.powerBar = this.add.graphics();
    this.frontLine = this.add.graphics();
    this.midText = this.add.text(CX, 70, "", { fontFamily: "monospace", fontSize: "15px", color: "#e8d9b0" }).setOrigin(0.5);
    this.msg = this.add.text(CX, GROUND_Y - 20, "", { fontFamily: "monospace", fontSize: "18px", color: "#a08f9f", align: "center" }).setOrigin(0.5);
    this.layer = this.add.container(0, 0);
    this.time.addEvent({ delay: 280, loop: true, callback: () => {
      frame ^= 1;
      this.layer.each(c => c.each && c.each(s => s.texture && s.unitKind && s.setTexture(`${s.unitKind}_${frame}`)));
    }});
    poll();
    this.time.addEvent({ delay: 3000, loop: true, callback: poll });
  }
}

function regimentSize(qty, largest) { return Math.max(1, Math.min(9, Math.round(9 * Math.sqrt(qty / largest)))); }

function draw(b) {
  const s = scene;
  s.layer.removeAll(true);
  s.powerBar.clear(); s.frontLine.clear(); s.msg.setText("");
  if (b.status !== "ok") {
    s.midText.setText("");
    s.msg.setText(`No battle on the field\n${b.reason || ""}`);
    return;
  }
  // power bar (top): green share vs red share
  const bw = 600, bx = CX - bw / 2, by = 28;
  s.powerBar.fillStyle(0x231b2b, 1).fillRect(bx - 2, by - 2, bw + 4, 22);
  s.powerBar.fillStyle(0x3fa34d, 1).fillRect(bx, by, bw * b.bull_share, 18);
  s.powerBar.fillStyle(0xc0302a, 1).fillRect(bx + bw * b.bull_share, by, bw * (1 - b.bull_share), 18);
  s.midText.setText(`🐂 $${fmt(b.bull_power, 0)}  ·  real mid ${fmt(b.real_mid ?? b.mid, 2)}  ·  $${fmt(b.bear_power, 0)} 🐻`);

  // the front shifts toward the weaker army
  const front = CX + (b.bull_share - 0.5) * 260;
  s.frontLine.lineStyle(2, 0xd9a441, 0.7);
  for (let y = 110; y < H - 20; y += 14) s.frontLine.lineBetween(front, y, front, y + 7);

  const largest = Math.max(1, ...b.bulls.concat(b.bears).map(r => r.qty));
  const place = (regs, side) => {
    const dir = side === "bull" ? -1 : 1;
    regs.forEach((r, i) => {
      const x = front + dir * (50 + i * 78);
      if (x < 20 || x > W - 20) return;
      const col = s.add.container(x, 0);
      const n = r.real ? regimentSize(r.qty, largest) : Math.min(3, r.levels);
      for (let k = 0; k < n; k++) {
        const u = s.add.image((k % 2) * 10 * dir, GROUND_Y + 60 - k * 22, `${side}_${frame}`).setScale(0.75);
        u.unitKind = side;
        if (!r.real) u.setAlpha(0.22).setTint(0x9fb0ff);
        col.add(u);
        s.tweens.add({ targets: u, y: u.y - 3, duration: 400 + Math.random() * 300, yoyo: true, repeat: -1 });
      }
      if (i === 0 && r.real) col.add(s.add.image(-dir * 18, GROUND_Y + 60 - n * 22 - 24, `banner_${side}`).setScale(0.8));
      const color = side === "bull" ? "#7fd48a" : "#ff8a7a";
      const label = r.real || r.levels === 1 ? fmt(r.price, 2) : `${fmt(r.price, 2)}…${fmt(r.price_to, 2)}`;
      col.add(s.add.text(0, GROUND_Y + 92, label, { fontFamily: "monospace", fontSize: r.real ? "12px" : "10px", color }).setOrigin(0.5));
      col.add(s.add.text(0, GROUND_Y + 108, r.real ? `×${fmt(r.qty, 0)}` : `👻 ${r.levels} lvl`, { fontFamily: "monospace", fontSize: "11px", color: r.real ? "#e8d9b0" : "#7f7a99" }).setOrigin(0.5));
      s.layer.add(col);
    });
  };
  place(b.bulls, "bull");
  place(b.bears, "bear");
}

async function poll() {
  try {
    const r = await fetch(`/api/battle/${symbol}${demoForced ? "?demo=1" : ""}`);
    const b = await r.json();
    document.getElementById("sym").textContent = symbol;
    document.getElementById("px").textContent = b.last ? `$${fmt(b.last)}` : "";
    const src = document.getElementById("src");
    src.textContent = b.source === "live" ? "LIVE" : `DEMO${b.live_reason ? " (market closed)" : ""}`;
    src.className = b.source === "live" ? "live" : "demo";
    document.getElementById("verdict").textContent = b.verdict ? `⚔ ${b.verdict}` : "";
    document.getElementById("ts").textContent = b.spread_pct != null ? `spread ${b.spread_pct}% · ${new Date().toLocaleTimeString()}` : "";
    if (scene) draw(b);
  } catch (e) {
    document.getElementById("verdict").textContent = `⚠ ${e}`;
  }
}

async function buildPicker() {
  const list = await (await fetch("/api/tickers")).json();
  const p = document.getElementById("picker");
  p.innerHTML = "";
  for (const t of list) {
    const btn = document.createElement("button");
    btn.textContent = t.symbol;
    btn.className = `${t.group} ${t.symbol === symbol ? "on" : ""}`;
    btn.onclick = () => { symbol = t.symbol; history.replaceState(null, "", `?s=${symbol}${demoForced ? "&demo=1" : ""}`); buildPicker(); poll(); };
    p.appendChild(btn);
  }
}

buildPicker();
new Phaser.Game({ type: Phaser.AUTO, parent: "game", width: W, height: H, backgroundColor: "#0d0a12",
  pixelArt: true, scale: { mode: Phaser.Scale.FIT, autoCenter: Phaser.Scale.CENTER_BOTH }, scene: Battle });
