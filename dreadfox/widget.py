"""Dread Fox desktop widget (legacy). The desktop app `python -m dreadfox.app` replaces it; this module
stays for `set-state` (the Fox's runs use it) and shared drawing helpers.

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

from dreadfox import game, skin

HERE = Path(__file__).resolve().parent
ANIM = skin.anim_dir()                # the chosen skin's animations (DreadFox's when it has none)
STATE = HERE / "state"
AGENT_STATE = STATE / "agent_state.json"
PRICES = STATE / "prices.json"
WIDGET_POS = STATE / "widget_pos.json"
WIDGET_SCALE = STATE / "widget_scale.json"   # {"zoom": 1.0, "on_top": true}: user display prefs

STATES = ["idle", "review", "research", "ponder", "raid", "done"]
BG = "#0d0a12"
PANEL = "#17121f"
GOLD_T = skin.color("#d9a441")
TEXT = skin.color("#e8d9b0")
MUTED = skin.color("#a08f9f")
WARDEN_C = skin.color("#c9b27c")                 # the Warden's colour in the chat (old parchment gold)
BAR = {"cash": "#3fa34d", "gold": "#d9a440",   # gains stay gold in every skin (#d9a440: not the accent, so never repainted)
       "red": "#c0302a", "mana": "#2f6fe0", "edge": "#5a4a3f",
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


def prepare_frames(path: Path, height: int, bg=BG):
    """The slow part (decode + scale + composite): plain PIL work, safe off the window's thread."""
    im = Image.open(path)
    frames, durs = [], []
    for f in ImageSequence.Iterator(im):
        f = f.convert("RGBA")
        w = round(f.width * height / f.height)
        f = f.resize((w, height), Image.LANCZOS)
        base = Image.new("RGBA", f.size, bg)
        base.alpha_composite(f)
        frames.append(base.convert("RGB"))
        durs.append(max(30, f.info.get("duration", 90)))
    return frames, durs


def to_photos(prepared):
    """The quick part: Tk images (must run on the window's thread)."""
    frames, durs = prepared
    return [ImageTk.PhotoImage(f) for f in frames], durs


def load_frames(path: Path, height: int, bg=BG):
    return to_photos(prepare_frames(path, height, bg))


class Widget:
    def __init__(self):
        self.root = tk.Tk()
        self.root.title("Dread Fox")
        self.root.configure(bg=BG)
        self.on_top = bool(_prefs().get("on_top", True))
        # Always a window the window manager manages (a frameless override-redirect window never
        # gets keyboard focus on GNOME, so the chat box couldn't be typed into).
        # On top: kept above other windows (_NET_WM_STATE_ABOVE) with its title bar hidden.
        # Not on top: a normal window, so it can go behind others, minimize and Alt-Tab.
        self.root.overrideredirect(False)
        if self.on_top:
            self.root.after(150, self._undecorate)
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
        # the Warden (owl): appears beside the Fox during debates and right after his verdicts
        self.owl_h = round(SPRITE_H * 0.42)
        self.owl_id = self.canvas.create_image(W - px(14), SPRITE_H - px(4), anchor="se", state="hidden")
        self.owl_cache, self.owl_key, self.owl_i, self.owl_after = {}, None, 0, None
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
        self._build_chat(F)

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
        # screen coordinates (winfo_x/y are relative to the window manager's frame for managed windows)
        self._dx, self._dy = e.x_root - self.root.winfo_rootx(), e.y_root - self.root.winfo_rooty()

    def _drag(self, e):
        self.root.geometry(f"+{e.x_root - self._dx}+{e.y_root - self._dy}")

    def _drag_end(self, e):
        STATE.mkdir(exist_ok=True)
        WIDGET_POS.write_text(json.dumps({"x": self.root.winfo_rootx(), "y": self.root.winfo_rooty()}))

    def _undecorate(self):
        """Ask the window manager to drop the title bar (Motif hints: decorations = 0)."""
        import subprocess
        try:
            self.root.update_idletasks()
            # the window GNOME manages is Tk's wrapper: the parent of the root's own X window
            # (wm_frame() returns the window manager's outer frame instead, which ignores the hint)
            tree = subprocess.run(["xwininfo", "-tree", "-id", hex(self.root.winfo_id())],
                                  capture_output=True, text=True, timeout=3).stdout
            wid = next(l.split(":")[1].split()[0] for l in tree.splitlines() if "Parent window id" in l)
            subprocess.run(["xprop", "-id", wid, "-f", "_MOTIF_WM_HINTS", "32c", "-set", "_MOTIF_WM_HINTS",
                            "2, 0, 0, 0, 0"], check=False, timeout=3, capture_output=True)
            self.root.attributes("-topmost", True)
        except Exception:
            pass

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
            self.cache[key] = load_frames(skin.anim(key), SPRITE_H - px(10))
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
    # ---------- chat ----------
    def _build_chat(self, F):
        from dreadfox import chat as chat_mod
        self.chat_mod = chat_mod
        box = tk.Frame(self.root, bg=BG)
        box.pack(fill="both", expand=True, padx=px(8), pady=(0, px(8)))
        head = tk.Frame(box, bg=BG)
        head.pack(fill="x")
        tk.Label(head, text="💬 Talk to the Fox", fg=GOLD_T, bg=BG, font=F(10, "bold")).pack(side="left")
        self.chat_status = tk.Label(head, text="", fg=MUTED, bg=BG, font=F(9))
        self.chat_status.pack(side="right")
        self.chat_log = tk.Text(box, width=1, height=8, wrap="word", bg=PANEL, fg=TEXT, relief="flat", font=F(10),
                                padx=px(6), pady=px(4), highlightthickness=0, cursor="arrow")
        self.chat_log.pack(fill="both", expand=True, pady=(px(2), px(4)))
        self.chat_log.tag_configure("user", foreground="#9fd0f0")
        self.chat_log.tag_configure("fox", foreground=TEXT)
        self.chat_log.tag_configure("who_fox", foreground=GOLD_T, font=F(10, "bold"))
        self.chat_log.tag_configure("who_user", foreground="#9fd0f0", font=F(10, "bold"))
        self.chat_log.tag_configure("system", foreground=MUTED)
        self.chat_log.tag_configure("who_warden", foreground=WARDEN_C, font=F(10, "bold"))
        self.chat_log.tag_configure("warden", foreground=WARDEN_C)
        self.chat_log.config(state="disabled")
        self.pending_box = tk.Frame(box, bg=BG)
        self.pending_box.pack(fill="x")
        row = tk.Frame(box, bg=BG)
        row.pack(fill="x", pady=(px(4), 0))
        self.chat_var = tk.StringVar()
        self.chat_entry = tk.Entry(row, width=1, textvariable=self.chat_var, bg=PANEL, fg=TEXT, insertbackground=GOLD_T,
                                   relief="flat", font=F(10), highlightthickness=1, highlightcolor=GOLD_T,
                                   highlightbackground="#3a2a3f")
        self.chat_entry.pack(side="left", fill="x", expand=True, ipady=px(3))
        # a frameless (always-on-top) window gets no keyboard focus from the window manager: take it on click
        self.chat_entry.bind("<Button-1>", lambda e: (self.root.focus_force(), self.chat_entry.focus_set()))
        self.chat_entry.bind("<Return>", lambda e: self._chat_send())
        tk.Button(row, text="Send", command=self._chat_send, bg=GOLD_T, fg=BG, relief="flat",
                  activebackground="#f0c060", font=F(10, "bold")).pack(side="left", padx=(px(4), 0))
        self._chat_seen = None
        self._pending_seen = None

    def _chat_send(self):
        text = self.chat_var.get().strip()
        if not text:
            return
        self.chat_var.set("")
        try:
            self.chat_mod.send(text)
        except Exception as e:
            self.chat_status.config(text=f"⚠ {e}")
        self._chat_refresh(force=True)

    def _chat_refresh(self, force=False):
        hist_f = self.chat_mod.HISTORY
        if force or self._changed(hist_f):
            rows = self.chat_mod.history(40)
            log = self.chat_log
            log.config(state="normal")
            log.delete("1.0", "end")
            for h in rows:
                if h["role"] == "user":
                    log.insert("end", "You: ", "who_user")
                    log.insert("end", h["text"] + "\n", "user")
                elif h["role"] == "fox":
                    log.insert("end", "📜 Fox (from his run): " if h.get("note") else "Fox: ", "who_fox")
                    log.insert("end", h["text"] + "\n", "fox")
                elif h["role"] == "warden":
                    log.insert("end", "🦉 Warden: ", "who_warden")
                    log.insert("end", h["text"] + "\n", "warden")
                else:
                    log.insert("end", "· " + h["text"] + "\n", "system")
            if not rows:
                log.insert("end", "Ask the Fox anything, give him orders, or ask him to change a setting.", "system")
            log.config(state="disabled")
            log.see("end")
        self.chat_status.config(text="the Fox is thinking…" if self.chat_mod.busy() else "")
        from dreadfox import settings as st
        if force or self._changed(st.PENDING):
            for w in self.pending_box.winfo_children():
                w.destroy()
            for item in st._read(st.PENDING, []):
                fr = tk.Frame(self.pending_box, bg=PANEL)
                fr.pack(fill="x", pady=(px(2), 0))
                txt = f"⚙ {item['path']}: {item['old']} → {item['new']}" + ("  🔒" if item.get("locked") else "")
                tk.Label(fr, text=txt, fg=GOLD_T, bg=PANEL, font=self.F(9), anchor="w", justify="left",
                         wraplength=W - px(150)).pack(side="left", fill="x", expand=True, padx=px(4))
                tk.Button(fr, text="Reject", bg="#2a2033", fg=TEXT, relief="flat", font=self.F(9),
                          command=lambda i=item["id"]: self._pending(i, False)).pack(side="right", padx=px(2))
                tk.Button(fr, text="Apply", bg="#3fa34d", fg=BG, relief="flat", font=self.F(9, "bold"),
                          command=lambda i=item["id"]: self._pending(i, True)).pack(side="right", padx=px(2))

    def _pending(self, pid, ok):
        from dreadfox import settings as st
        try:
            if ok:
                it = st.apply(pid)
                self.chat_mod.append("system", f"Applied: {it['path']} {it['old']} → {it['new']}")
            else:
                st.reject(pid)
                self.chat_mod.append("system", f"Rejected change {pid}")
        except Exception as e:
            self.chat_mod.append("system", f"Could not apply {pid}: {e}")
        self.sheet = None                              # settings may change limits/HP display
        self._chat_refresh(force=True)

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
        try:
            self._chat_refresh()
            self._owl_update()
        except Exception as ex:
            self.chat_status.config(text=f"⚠ chat: {ex}")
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
            self.mana_lbl.config(text=f"mana ${hb['mana']:,.0f} free of ${hb['peak_mana']:,.0f} · {asof}\n"
                                      + (f"borrowed on margin ${hb['borrowed']:,.0f}" if hb["borrowed"] > 0
                                         else f"cash ${hb['cash']:,.0f}, no margin used"))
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
        wd = s.get("warden") or {}
        rec = wd.get("record", {})
        warden_line = (f"\n🦉 Warden Lv{wd.get('level', 1)} {wd.get('title', '')} · XP {wd.get('xp', 0)} · "
                       f"{rec.get('right', 0)}✓ {rec.get('wrong', 0)}✗" + (f" · {rec['pending']} pending"
                                                                          if rec.get("pending") else "")) if wd else ""
        self.info.config(text=f"{s['health']} (eyes {eye}) · XP {s['xp']} · {oath}{warden_line}\n"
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
    # ---------- the Warden ----------
    def _owl_frames(self, key):
        if key not in self.owl_cache:
            im = Image.open(skin.anim(key))
            frames, durs = [], []
            for f in ImageSequence.Iterator(im):
                f = f.convert("RGBA")
                f = f.resize((round(f.width * self.owl_h / f.height), self.owl_h), Image.NEAREST)
                frames.append(ImageTk.PhotoImage(f))            # keeps transparency over the Fox's canvas
                durs.append(max(40, f.info.get("duration", 100)))
            self.owl_cache[key] = (frames, durs)
        return self.owl_cache[key]

    def _owl_update(self):
        """Show the Warden while the Fox debates (ponder) and for 90 s after his last verdict."""
        last = None
        try:
            for h in reversed(self.chat_mod.history(20)):
                if h["role"] == "warden":
                    last = h
                    break
        except Exception:
            pass
        recent = False
        if last:
            try:
                recent = (datetime.now(timezone.utc) - datetime.fromisoformat(last["ts"])).total_seconds() < 90
            except ValueError:
                recent = False
        key = None
        if recent:
            key = "warden_veto" if last["text"].startswith("VETO") else "warden_nod"
        elif self.agent.get("state") == "ponder":
            key = "warden_idle"
        if key == self.owl_key:
            return
        self.owl_key, self.owl_i = key, 0
        if self.owl_after:
            self.root.after_cancel(self.owl_after)
            self.owl_after = None
        if key is None:
            self.canvas.itemconfig(self.owl_id, state="hidden")
            return
        self.canvas.itemconfig(self.owl_id, state="normal")
        self._owl_tick()

    def _owl_tick(self):
        frames, durs = self._owl_frames(self.owl_key)
        i = self.owl_i
        if self.owl_key != "warden_idle" and i >= len(frames):  # verdicts play once, then hold the last frame
            return
        self.canvas.itemconfig(self.owl_id, image=frames[i % len(frames)])
        self.owl_i = i + 1
        self.owl_after = self.root.after(durs[i % len(durs)], self._owl_tick)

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
            self.cache[key] = load_frames(skin.anim(key), h)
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
    skin.install_tk()                            # the chosen look's words and colours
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
