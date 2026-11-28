"""Dread Fox desktop widget: animated sprite + health bar + status.

Run:        .venv/bin/python -m dreadfox.widget [--portrait]
Set state:  .venv/bin/python -m dreadfox.widget set-state research "Reading the news"
            (states: idle, review, research, ponder, raid, done)

Reads (refreshes every 2 s):
  journal.jsonl              -> HP, XP, level, health (via game.compute)
  state/prices.json          -> {symbol: last_price} for unrealized P&L (optional)
  state/agent_state.json     -> {"state": ..., "message": ..., "ts": ...}

Controls: drag to move · double-click to switch body/portrait · right-click for menu.
"""
import json
import sys
import tkinter as tk
from datetime import datetime, timezone
from pathlib import Path

from PIL import Image, ImageSequence, ImageTk

from dreadfox import game

HERE = Path(__file__).resolve().parent
ANIM = HERE / "assets" / "anim"
STATE = HERE / "state"
AGENT_STATE = STATE / "agent_state.json"
PRICES = STATE / "prices.json"
WIDGET_POS = STATE / "widget_pos.json"
WIDGET_SCALE = STATE / "widget_scale.json"   # {"zoom": 1.0, "on_top": true}: user display prefs

STATES = ["idle", "review", "research", "ponder", "raid", "done"]
BG = "#0d0a12"
PANEL = "#17121f"
GOLD_T = "#d9a441"
TEXT = "#e8d9b0"
MUTED = "#a08f9f"
BAR = {"cash": "#3fa34d", "gold": "#d9a441", "red": "#c0302a", "mana": "#2f6fe0", "edge": "#5a4a3f",
       "empty": "#231b2b", "damage": "#3a1418", "mana_empty": "#141c33"}
BASE_W = 300                      # layout designed at 1x; graphics multiply by S, text by S * TF
W = SPRITE_H = BASE_W
S = 1.0                           # system UI (graphics) scale x user zoom
TF = 1.0                          # system text-scaling factor (GNOME Accessibility > Large Text)


def _prefs() -> dict:
    try:
        return json.loads(WIDGET_SCALE.read_text())
    except (OSError, ValueError):
        return {}


def _save_prefs(**kw) -> None:
    STATE.mkdir(exist_ok=True)
    WIDGET_SCALE.write_text(json.dumps({**_prefs(), **kw}))


def _zoom() -> float:
    try:
        return float(_prefs().get("zoom", 1.0))
    except (TypeError, ValueError):
        return 1.0


def _text_factor() -> float:
    import subprocess
    try:
        out = subprocess.run(["gsettings", "get", "org.gnome.desktop.interface", "text-scaling-factor"],
                             capture_output=True, text=True, timeout=3).stdout
        return max(0.5, float(out.strip()))
    except (OSError, ValueError, subprocess.SubprocessError):
        return 1.0


def _set_scale(sys_text: float) -> None:
    """Match the desktop: sys_text is how much the system enlarges text (Xft.dpi / 96, measured);
    dividing out the text-scaling factor leaves the UI scale every other app's graphics use."""
    global S, TF, W, SPRITE_H
    TF = _text_factor()
    S = max(0.5, sys_text / TF) * _zoom()
    SPRITE_H = round(BASE_W * S)
    W = round(BASE_W * S * TF)    # panel width grows with text so labels fit like in other apps


def px(v: float) -> int:
    return round(v * S)


def set_state(state: str, message: str = "") -> None:
    if state not in STATES:
        raise SystemExit(f"state must be one of {STATES}")
    STATE.mkdir(exist_ok=True)
    AGENT_STATE.write_text(json.dumps({"state": state, "message": message,
                                       "ts": datetime.now(timezone.utc).isoformat(timespec="seconds")}))


def load_frames(path: Path, height: int, bg=BG):
    im = Image.open(path)
    frames, durs = [], []
    for f in ImageSequence.Iterator(im):
        f = f.convert("RGBA")
        w = round(f.width * height / f.height)
        f = f.resize((w, height), Image.LANCZOS)
        base = Image.new("RGBA", f.size, bg)
        base.alpha_composite(f)
        frames.append(ImageTk.PhotoImage(base.convert("RGB")))
        durs.append(max(30, f.info.get("duration", 90)))
    return frames, durs


class Widget:
    def __init__(self):
        self.root = tk.Tk()
        self.root.title("Dread Fox")
        self.root.configure(bg=BG)
        self.on_top = bool(_prefs().get("on_top", True))
        # On top: frameless overlay (GNOME always stacks these above other windows).
        # Not on top: a normal window, so it can go behind others, minimize and Alt-Tab.
        self.root.overrideredirect(self.on_top)
        # HiDPI desktops render text at a higher scale than images; measure and
        # compensate so text matches the pixel-art size.
        import tkinter.font as tkfont
        probe = tkfont.Font(family="DejaVu Sans Mono", size=-100)
        self._fscale = probe.metrics("linespace") / 117.0    # = system text scale (Xft.dpi / 96)
        _set_scale(self._fscale)
        F = lambda size, *style: ("DejaVu Sans Mono", -max(6, round(size * S * TF / self._fscale)), *style)
        F.scale = S * TF              # panels size their text boxes with this
        self.F = F
        self.root.attributes("-topmost", self.on_top)
        pos = json.loads(WIDGET_POS.read_text()) if WIDGET_POS.exists() else {"x": 60, "y": 60}
        self.root.geometry(f"+{pos['x']}+{pos['y']}")

        self.title = tk.Label(self.root, text="DREAD FOX", fg=GOLD_T, bg=BG, font=F(15, "bold"))
        self.title.pack(fill="x", pady=(px(6), 0))
        self.sub = tk.Label(self.root, text="", fg=MUTED, bg=BG, font=F(10))
        self.sub.pack(fill="x")
        self.canvas = tk.Canvas(self.root, width=W, height=SPRITE_H, bg=BG, highlightthickness=0)
        self.canvas.pack()
        self.sprite_id = self.canvas.create_image(W // 2, SPRITE_H // 2)
        self.bar = tk.Canvas(self.root, width=W - px(20), height=px(18), bg=BG, highlightthickness=0)
        self.bar.pack(pady=(px(2), px(2)))
        self.hp = tk.Label(self.root, text="", fg=TEXT, bg=BG, font=F(12, "bold"))
        self.hp.pack(fill="x")
        row = tk.Frame(self.root, bg=BG)
        row.pack()
        self.pnl = tk.Label(row, text="", fg=BAR["gold"], bg=BG, font=F(11, "bold"))
        self.pnl.pack(side="left", padx=px(8))
        self.pnl_red = tk.Label(row, text="", fg="#e0524a", bg=BG, font=F(11, "bold"))
        self.pnl_red.pack(side="left", padx=px(8))
        self.mana_bar = tk.Canvas(self.root, width=W - px(20), height=px(12), bg=BG, highlightthickness=0)
        self.mana_bar.pack(pady=(px(2), 0))
        self.mana_lbl = tk.Label(self.root, text="", fg=BAR["mana"], bg=BG, font=F(10, "bold"))
        self.mana_lbl.pack(fill="x")
        self.other_lbl = tk.Label(self.root, text="", fg=MUTED, bg=BG, font=F(9))
        self.other_lbl.pack(fill="x")
        self.info = tk.Label(self.root, text="", fg=MUTED, bg=BG, font=F(10), justify="center")
        self.info.pack(fill="x")
        self.msg = tk.Label(self.root, text="", fg=TEXT, bg=PANEL, font=F(10),
                            wraplength=W - px(36), justify="left", anchor="w", padx=px(6), pady=px(4))
        self.msg.pack(fill="x", padx=px(8), pady=(px(6), px(4)))
        btns = tk.Frame(self.root, bg=BG)
        btns.pack(fill="x", padx=px(8), pady=(0, px(8)))
        for label, cmd in (("⚙ Control", self.open_control), ("🎒 Inventory", self.open_inventory),
                           ("⏸ Pause", self.toggle_pause)):
            b = tk.Button(btns, text=label, command=cmd, bg=PANEL, fg=TEXT, activebackground="#2a2033",
                          activeforeground=GOLD_T, relief="flat", font=F(10))
            b.pack(side="left", expand=True, fill="x", padx=px(2))
            if "Pause" in label:
                self.pause_btn = b

        self.cache = {}
        self.view = "body"            # or "portrait"
        self.anim_key = None
        self.frame_i = 0
        self.after_id = None
        self.sheet = None
        self.agent = {"state": "idle", "message": ""}
        self._mt = {}

        for w in (self.root, self.canvas, self.title, self.sub, self.hp, self.info, self.msg, self.bar):
            w.bind("<ButtonPress-1>", self._drag_start)
            w.bind("<B1-Motion>", self._drag)
            w.bind("<ButtonRelease-1>", self._drag_end)
            w.bind("<Double-Button-1>", lambda e: self._toggle_view())
            w.bind("<Button-3>", self._menu)
        self.menu = tk.Menu(self.root, tearoff=0, bg=PANEL, fg=TEXT, font=F(11))
        self.menu.add_command(label="Control panel…", command=self.open_control)
        self.menu.add_command(label="Inventory…", command=self.open_inventory)
        self.menu.add_command(label="Body / portrait", command=self._toggle_view)
        self.top_var = tk.BooleanVar(value=self.on_top)
        self.menu.add_checkbutton(label="Always on top", variable=self.top_var,
                                  command=lambda: self._restart(on_top=self.top_var.get()))
        self.menu.add_separator()
        self.menu.add_command(label="Bigger  (+20%)", command=lambda: self._rezoom(1.2))
        self.menu.add_command(label="Smaller (-20%)", command=lambda: self._rezoom(1 / 1.2))
        self.menu.add_command(label="Reset size", command=lambda: self._rezoom(None))
        self.menu.add_separator()
        self.menu.add_command(label="Close", command=self.root.destroy)

        self.refresh()

    # ---------- window behaviour ----------
    def _drag_start(self, e):
        self._dx, self._dy = e.x_root - self.root.winfo_x(), e.y_root - self.root.winfo_y()

    def _drag(self, e):
        self.root.geometry(f"+{e.x_root - self._dx}+{e.y_root - self._dy}")

    def _drag_end(self, e):
        STATE.mkdir(exist_ok=True)
        WIDGET_POS.write_text(json.dumps({"x": self.root.winfo_x(), "y": self.root.winfo_y()}))

    def _rezoom(self, factor):
        """Save the new zoom and restart the widget so every size is rebuilt cleanly."""
        import os
        z = 1.0 if factor is None else min(4.0, max(0.4, _zoom() * factor))
        self._restart(zoom=round(z, 3))

    def _restart(self, **prefs):
        """Save display prefs and restart so the window is rebuilt with them."""
        import os
        _save_prefs(**prefs)
        self.root.destroy()
        os.execv(sys.executable, [sys.executable, "-m", "dreadfox.widget"])

    def _menu(self, e):
        self.menu.tk_popup(e.x_root, e.y_root)

    def _toggle_view(self):
        self.view = "portrait" if self.view == "body" else "body"
        self.anim_key = None

    # ---------- panels ----------
    def open_control(self, tab=None):
        from dreadfox.control_panel import ControlPanel
        ControlPanel(self.root, self.F, tab)

    def open_inventory(self):
        from dreadfox.control_panel import Inventory
        key = f"portrait_{self.sheet['health'] if self.sheet else 'healthy'}"
        if key not in self.cache:
            self.cache[key] = load_frames(ANIM / f"{key}.webp", SPRITE_H - px(10))
        Inventory(self.root, self.F, self.cache[key][0][0])

    def toggle_pause(self):
        kill = HERE / "KILL"
        if kill.exists():
            kill.unlink()
        else:
            kill.write_text(f"paused by user {datetime.now().isoformat()}\n")
        self._sync_pause()

    def _sync_pause(self):
        if hasattr(self, "pause_btn"):
            paused = (HERE / "KILL").exists()
            self.pause_btn.config(text="▶ Resume" if paused else "⏸ Pause",
                                  fg="#e0904a" if paused else TEXT)

    # ---------- data ----------
    def _changed(self, path: Path) -> bool:
        m = path.stat().st_mtime if path.exists() else 0
        if self._mt.get(path) != m:
            self._mt[path] = m
            return True
        return False

    def refresh(self):
        try:
            if (self._changed(game.JOURNAL) or self._changed(PRICES) or self._changed(game.ACCOUNT)
                    or self.sheet is None):
                c = game.cfg()
                acct, peak = game.load_account(c)
                self.sheet = game.compute(game.read_journal(), c, acct, peak)
                prices = json.loads(PRICES.read_text()) if PRICES.exists() else {}
                self.hb = game.health_bar(self.sheet, c["start_hp"], prices, color=False)
                self._draw_stats()
            if self._changed(AGENT_STATE) and AGENT_STATE.exists():
                self.agent = json.loads(AGENT_STATE.read_text())
                try:
                    age = (datetime.now(timezone.utc) - datetime.fromisoformat(self.agent["ts"])).total_seconds()
                    if self.agent.get("state") in ("done", "raid") and age > 120:
                        self.agent["state"] = "idle"           # old finale: just stand idle
                except (KeyError, ValueError):
                    pass
                self.anim_key = None
                self._draw_msg()
        except Exception as ex:                       # keep the widget alive on bad data
            self.msg.config(text=f"⚠ {type(ex).__name__}: {ex}")
        self._ensure_anim()
        self._sync_pause()
        self.root.after(2000, self.refresh)

    def _draw_stats(self):
        s, hb = self.sheet, self.hb
        self.title.config(text=f"DREAD FOX · Lv{s['level']}")
        self.sub.config(text=s["title"] + (" · DEMOTED" if s["demoted"] else ""))
        self.hp.config(text=f"HP ${hb['equity']:,.0f} / {hb['peak_hp']:,.0f}   cash ${hb['cash']:,.0f}")
        if hb.get("mana") is not None:
            try:
                asof = datetime.fromisoformat(hb["mana_ts"]).astimezone().strftime("%a %H:%M")
            except (TypeError, ValueError):
                asof = "?"
            self.mana_lbl.config(text=f"mana ${hb['mana']:,.0f} / {hb['peak_mana']:,.0f} · {asof}\n"
                                      f"(cash ${hb['cash']:,.0f} + margin ${hb['mana_margin']:,.0f})")
        else:
            self.mana_lbl.config(text="mana: waiting for the Fox's next run")
        oth = (s.get("account") or {}).get("other_accounts") or []
        self.other_lbl.config(text="   ".join(f"{o['label']} acct ${o['total_value']:,.2f}" for o in oth))
        self.pnl.config(text=(f"gold {hb['gain_pnl']:+,.0f}" if hb["gain_value"] else ""),)
        self.pnl_red.config(text=(f"red {hb['loss_pnl']:+,.0f}" if hb["loss_value"] else ""))
        c = game.cfg()
        held = [p["symbol"] for p in (s.get("account") or {}).get("positions", [])]
        els = []
        for sym in held:
            ic = game.asset_info(sym, c)["element_icon"]
            if ic not in els:
                els.append(ic)
        lim = game.limits_for(s, c)
        oath = "⚜ Iron Purse" if lim.get("iron_purse") else "🩸 Blood Price"
        eye = {"healthy": "amber", "wounded": "red", "critical": "dim"}[s["health"]]
        self.info.config(text=f"{s['health']} (eyes {eye}) · XP {s['xp']} · {oath}\n"
                              f"next level ${s['next_level_at']:,.0f} · {' '.join(els) or 'no gear'}"
                              + (f"\n⚠ ENCUMBERED: {', '.join(lim['encumbered'])}" if lim["encumbered"] else "")
                              + ("\n★ PROMOTION READY: awaiting your approval" if s["promotion_ready"] else ""))
        self._draw_bar()
        self.anim_key = None if self.view == "portrait" else self.anim_key

    def _draw_bar(self):
        hb = self.hb
        bw = int(self.bar["width"])
        bh = int(self.bar["height"])
        seg = (bw - 4) / hb["segments"]
        self.bar.delete("all")
        self.bar.create_rectangle(1, 1, bw - 1, bh - 1, outline=BAR["edge"], fill=BAR["empty"])
        cols = ([BAR["cash"]] * hb["seg_cash"] + [BAR["gold"]] * hb["seg_gold"] + [BAR["red"]] * hb["seg_red"]
                + [BAR["damage"]] * hb["seg_damage"])
        for k, col in enumerate(cols):
            x0 = 2 + k * seg
            self.bar.create_rectangle(x0, px(3), x0 + seg - 1, bh - px(3), outline="", fill=col)
        self._draw_mana(seg)

    def _draw_mana(self, seg):
        hb = self.hb
        n = hb.get("mana_segments") or 0
        bw, bh = int(self.mana_bar["width"]), int(self.mana_bar["height"])
        self.mana_bar.delete("all")
        self.mana_bar.create_rectangle(1, 1, bw - 1, bh - 1, outline=BAR["edge"], fill=BAR["empty"])
        for k in range(hb["segments"]):
            x0 = 2 + k * seg
            self.mana_bar.create_rectangle(x0, px(3), x0 + seg - 1, bh - px(3), outline="",
                                           fill=BAR["mana"] if k < n else BAR["mana_empty"])

    def _draw_msg(self):
        a = self.agent
        try:
            ts = datetime.fromisoformat(a["ts"]).astimezone().strftime("%H:%M")
        except (KeyError, ValueError):
            ts = ""
        self.msg.config(text=f"[{a.get('state', 'idle')}{' ' + ts if ts else ''}] {a.get('message', '')}".strip())

    # ---------- animation ----------
    def _ensure_anim(self):
        if self.view == "portrait":
            key = f"portrait_{self.sheet['health'] if self.sheet else 'healthy'}"
        else:
            key = self.agent.get("state", "idle")
            if key not in STATES:
                key = "idle"
        if key == self.anim_key:
            return
        if key not in self.cache:
            h = SPRITE_H - px(10)
            self.cache[key] = load_frames(ANIM / f"{key}.webp", h)
        self.anim_key, self.frame_i = key, 0
        if self.after_id:
            self.root.after_cancel(self.after_id)
        self._tick()

    def _tick(self):
        frames, durs = self.cache[self.anim_key]
        self.canvas.itemconfig(self.sprite_id, image=frames[self.frame_i])
        self.frame_i += 1
        if self.frame_i >= len(frames):
            self.frame_i = 0
            if self.anim_key == "done":          # walked away: return to idle
                self.agent = {**self.agent, "state": "idle"}
                self.anim_key = None
                self.after_id = self.root.after(400, self._ensure_anim)
                return
            if self.anim_key == "raid":          # strike plays a few times, then rests
                self._raid_loops = getattr(self, "_raid_loops", 0) + 1
                if self._raid_loops >= 3:
                    self._raid_loops = 0
                    self.agent = {**self.agent, "state": "idle"}
                    self.anim_key = None
                    self.after_id = self.root.after(200, self._ensure_anim)
                    return
        self.after_id = self.root.after(durs[self.frame_i - 1 if self.frame_i else -1], self._tick)

    def run(self):
        self.root.mainloop()


def main(argv):
    if argv[:1] == ["set-state"]:
        set_state(argv[1] if len(argv) > 1 else "idle", " ".join(argv[2:]))
        return 0
    import socket
    lock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    try:
        lock.bind("\0dreadfox-widget")          # abstract socket: freed automatically on exit
    except OSError:
        print("Dread Fox widget is already running.")
        return 0
    w = Widget()
    if "--portrait" in argv:
        w.view = "portrait"
    if "--open-control" in argv:
        w.root.after(800, w.open_control)
    for a in argv:
        if a.startswith("--tab="):
            w.root.after(800, lambda t=a[6:]: w.open_control(t))
    if "--open-inventory" in argv:
        w.root.after(800, w.open_inventory)
    w.run()
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
