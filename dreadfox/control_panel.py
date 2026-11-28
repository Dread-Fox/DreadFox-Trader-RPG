"""Dread Fox control panel + inventory screen (opened from the desktop widget).

Every setting lives in config.json. Saving validates types, keeps a backup and
logs each change to state/config_changes.jsonl. Settings still awaiting the
user's decision are flagged with a warning badge until saved once.
"""
import json
import subprocess
import tkinter as tk
import tkinter.font as tkfont
from datetime import datetime, timezone
from pathlib import Path
from tkinter import messagebox, ttk

from dreadfox import game

HERE = Path(__file__).resolve().parent
CONFIG = HERE / "config.json"
CHANGES = game.STATE / "config_changes.jsonl"
KILL = HERE / "KILL"

BG, PANEL, GOLD, TEXT, MUTED, WARN = "#0d0a12", "#17121f", "#d9a441", "#e8d9b0", "#a08f9f", "#e0904a"
BAR = {"cash": "#3fa34d", "gold": "#d9a441", "red": "#c0302a", "mana": "#2f6fe0"}

# (tab, path, label, kind, options)  kind: num | int | bool | text | choice | time
FIELDS = [
    ("Strategy", "strategy.dip_pct_below_20d_high", "Dip below 20-day high (%)", "num", None),
    ("Strategy", "strategy.require_close_above_prior_high", "Require bounce above yesterday's high", "bool", None),
    ("Strategy", "strategy.initial_stop_pct", "Stop below average cost (%)", "num", None),
    ("Strategy", "strategy.trail_trigger_pct", "Goal that starts the trailing stop (%)", "num", None),
    ("Strategy", "strategy.trail_pct", "Trailing stop distance (%)", "num", None),
    ("Strategy", "strategy.time_stop_days", "Time stop (trading days before goal)", "int", None),

    ("After hours", "leveraged_exit.enabled", "Exit leveraged no-24h ETFs before cutoff", "bool", None),
    ("After hours", "leveraged_exit.cutoff_mt", "Cutoff (Mountain time, HH:MM)", "time", None),
    ("After hours", "leveraged_exit.scale_out_start_mt", "Scale-out starts (Mountain time)", "time", None),
    ("After hours", "leveraged_exit.min_gain_pct", "Clean win: min gain above avg cost (%)", "num", None),
    ("After hours", "leveraged_exit.price_band", "Sell price band", "choice", ["mid_to_ask", "mid_only", "ask_only"]),
    ("After hours", "leveraged_exit.final_sweep_minutes", "Final sweep to bid (min before cutoff)", "int", None),
    ("After hours", "leveraged_exit.ask_before_loss", "Ask me before selling at a loss", "bool", None),
    ("After hours", "leveraged_exit.no_reply_default", "If I don't reply by the cutoff", "choice", ["hold", "close"]),
    ("After hours", "orderbook.use_for_exits", "Read the order book for exits", "bool", None),
    ("After hours", "orderbook.use_for_entries", "Read the order book for entries", "bool", None),
    ("After hours", "orderbook.window_pct", "Book window around mid (%)", "num", None),
    ("After hours", "orderbook.ignore_levels_below_pct_of_largest", "Ignore levels smaller than (% of largest)", "num", None),

    ("Levels", "exposure.max_total_invested_pct", "Max total invested (% of HP)", "num", None),
    ("Levels", "exposure.mode", "How the cap scales with level", "choice",
     ["fixed_total_split_by_sectors", "grows_with_level_up_to_max"]),
    ("Levels", "level_curve.first_threshold", "Level 2 at account value ($)", "num", None),
    ("Levels", "level_curve.step_growth", "Each next step grows by (x)", "num", None),
    ("Levels", "level_curve.demotion_buffer_pct", "Demotion buffer below threshold (%)", "num", None),
    ("Levels", "promotion_gates.min_closed_trades_at_level", "Promotion: min closed raids at level", "int", None),
    ("Levels", "promotion_gates.max_rule_breaks_at_level", "Promotion: max rule breaks", "int", None),
    ("Levels", "health.wounded_drawdown_pct", "Wounded at drawdown (%)", "num", None),
    ("Levels", "health.critical_drawdown_pct", "Critical at drawdown (%)", "num", None),
    ("Levels", "sizing.wounded_multiplier", "Trade size when wounded (x)", "num", None),

    ("Sectors", "rotation.auto_rotate", "Rotate sectors without asking", "bool", None),
    ("Sectors", "rotation.old_sector_must_be_in_gain", "Before rotating, old sector must be in gain", "choice",
     ["every_position", "sector_total"]),

    ("Triggers", "triggers.move_from_prev_close_pct", "Wake on move from previous close (%)", "num", None),
    ("Triggers", "triggers.move_step_pct", "…and again every further (%)", "num", None),
    ("Triggers", "triggers.near_stop_pct", "Wake when within (%) of a stop", "num", None),
    ("Triggers", "triggers.min_minutes_between_event_runs", "Min minutes between event runs", "int", None),
    ("Triggers", "triggers.cooldown_minutes_per_trigger", "Cooldown per trigger (minutes)", "int", None),
    ("Triggers", "triggers.max_event_runs_per_day", "Max event runs per day", "int", None),
    ("Triggers", "triggers.poll_quotes_sec", "Price check interval (seconds)", "int", None),
    ("Triggers", "triggers.poll_news_sec", "News check interval (seconds)", "int", None),

    ("Alerts", "notifications.channel", "Phone push channel", "choice", ["none", "ntfy", "pushover", "telegram"]),
    ("Alerts", "notifications.ntfy_topic", "ntfy topic (private name)", "text", None),
    ("Alerts", "notifications.pushover_user", "Pushover user key", "text", None),
    ("Alerts", "notifications.telegram_chat", "Telegram chat id", "text", None),
]
TABS = ["Controls", "Strategy", "After hours", "Levels", "Sectors", "Triggers", "Alerts"]


def get_path(d, path):
    for k in path.split("."):
        d = d[k]
    return d


def set_path(d, path, v):
    ks = path.split(".")
    for k in ks[:-1]:
        d = d[k]
    d[ks[-1]] = v


def load():
    return json.loads(CONFIG.read_text())


def save(cfg, old, reason="control panel"):
    (game.STATE / "config.backup.json").write_text(json.dumps(old, indent=2))
    CONFIG.write_text(json.dumps(cfg, indent=2) + "\n")
    ts = datetime.now(timezone.utc).isoformat(timespec="seconds")
    with CHANGES.open("a") as f:
        f.write(json.dumps({"ts": ts, "by": "user", "via": reason}) + "\n")
    game.sync()


def toggle(parent, var, F):
    """Big, readable ON/OFF switch bound to a BooleanVar (Tk checkmarks vanish on dark HiDPI themes)."""
    b = tk.Button(parent, width=4, relief="flat", font=F(10, "bold"))

    def paint(*_):
        on = var.get()
        b.config(text="ON" if on else "OFF", bg=GOLD if on else "#2a2033", fg=BG if on else MUTED,
                 activebackground=GOLD if on else "#2a2033")
    b.config(command=lambda: (var.set(not var.get()), paint()))
    var.trace_add("write", paint)
    paint()
    return b


class ControlPanel:
    def __init__(self, master, F, open_tab=None):
        self.F = F
        self.top = tk.Toplevel(master, bg=BG)
        self.top.title("Dread Fox · Control panel")
        self.cfg = load()
        st = ttk.Style(self.top)
        st.theme_use("clam")
        st.configure("TNotebook", background=BG, borderwidth=0)
        st.configure("TNotebook.Tab", background=PANEL, foreground=TEXT, font=F(11), padding=(8, 4))
        st.map("TNotebook.Tab", background=[("selected", "#2a2033")], foreground=[("selected", GOLD)])
        self.top.option_add("*TCombobox*Listbox.font", F(10))
        self.nb = ttk.Notebook(self.top)
        self.nb.pack(fill="both", expand=True, padx=6, pady=6)
        self.vars, self.frames = {}, {}
        for t in TABS:
            fr = tk.Frame(self.nb, bg=BG)
            self.nb.add(fr, text=t)
            self.frames[t] = fr
        self._controls(self.frames["Controls"])
        for tab, path, label, kind, opts in FIELDS:
            self._field(self.frames[tab], path, label, kind, opts)
        self._assets(self.frames["Sectors"])
        self._levels_table(self.frames["Levels"])
        bar = tk.Frame(self.top, bg=BG)
        bar.pack(fill="x", padx=6, pady=(0, 6))
        tk.Button(bar, text="Save", command=self._save, bg=GOLD, fg=BG, font=F(12, "bold")).pack(side="right")
        tk.Button(bar, text="Close", command=self.top.destroy, bg=PANEL, fg=TEXT, font=F(12)).pack(side="right", padx=6)
        self.status = tk.Label(bar, text="", bg=BG, fg=MUTED, font=F(10))
        self.status.pack(side="left")
        if open_tab in TABS:
            self.top.after(300, lambda: self.nb.select(self.frames[open_tab]))

    # ---------- generic fields ----------
    def _row(self, parent, label, unconfirmed):
        row = tk.Frame(parent, bg=BG)
        row.pack(fill="x", padx=10, pady=2)
        tk.Label(row, text=("⚠ " if unconfirmed else "") + label, bg=BG, fg=WARN if unconfirmed else TEXT,
                 font=self.F(10), anchor="w", width=46).pack(side="left")
        return row

    def _field(self, parent, path, label, kind, opts):
        val = get_path(self.cfg, path)
        row = self._row(parent, label, path in self.cfg.get("_unconfirmed", []))
        if kind == "bool":
            v = tk.BooleanVar(value=bool(val))
            toggle(row, v, self.F).pack(side="left")
        elif kind == "choice":
            v = tk.StringVar(value=str(val))
            ttk.Combobox(row, textvariable=v, values=opts, state="readonly", width=28, font=self.F(10)).pack(side="left")
        else:
            v = tk.StringVar(value="" if val is None else str(val))
            tk.Entry(row, textvariable=v, width=14, bg=PANEL, fg=TEXT, insertbackground=TEXT,
                     font=self.F(10)).pack(side="left")
        self.vars[path] = (v, kind)

    # ---------- controls tab ----------
    def _controls(self, fr):
        sheet = game.sync()["sheet"]
        tk.Label(fr, text=game.status_line(sheet, self.cfg["start_hp"], color=False), bg=BG, fg=TEXT,
                 font=self.F(10), wraplength=tkfont.Font(font=self.F(10)).measure("0") * 80, justify="left").pack(fill="x", padx=10, pady=8)
        paused = KILL.exists()
        self.pause_btn = tk.Button(fr, text=("▶ Resume trading" if paused else "⏸ Pause all trading (kill switch)"),
                                   command=self._toggle_pause, bg=PANEL, fg=TEXT, font=self.F(11))
        self.pause_btn.pack(anchor="w", padx=10, pady=4)
        row = tk.Frame(fr, bg=BG)
        row.pack(anchor="w", padx=10, pady=4)
        self.sess = tk.StringVar(value="event")
        ttk.Combobox(row, textvariable=self.sess, values=["premarket", "open", "preclose", "close", "event"],
                     state="readonly", width=12, font=self.F(10)).pack(side="left")
        tk.Button(row, text="Run session now", command=self._run_now, bg=PANEL, fg=TEXT,
                  font=self.F(11)).pack(side="left", padx=6)
        lv = tk.Button(fr, text=f"★ Approve level {sheet['approved_level'] + 1}",
                       command=lambda: self._approve(sheet), bg=GOLD if sheet["promotion_ready"] else PANEL,
                       fg=BG if sheet["promotion_ready"] else MUTED, font=self.F(11),
                       state="normal" if sheet["promotion_ready"] else "disabled")
        lv.pack(anchor="w", padx=10, pady=4)
        n = len(self.cfg.get("_unconfirmed", []))
        if n:
            tk.Label(fr, text=f"⚠ {n} settings still need your decision (orange). Review and Save to confirm.",
                     bg=BG, fg=WARN, font=self.F(10)).pack(anchor="w", padx=10, pady=8)

    def _toggle_pause(self):
        if KILL.exists():
            KILL.unlink()
            self.pause_btn.config(text="⏸ Pause all trading (kill switch)")
            self._say("Trading resumed")
        else:
            KILL.write_text(f"paused by user {datetime.now().isoformat()}\n")
            self.pause_btn.config(text="▶ Resume trading")
            self._say("Trading paused: no runs or orders until resumed")

    def _run_now(self):
        s = self.sess.get()
        if messagebox.askyesno("Run now", f"Start a '{s}' run now? It can place real orders.", parent=self.top):
            subprocess.Popen([str(HERE / "run_fox.sh"), s], cwd=HERE.parent)
            self._say(f"'{s}' run started")

    def _approve(self, sheet):
        nxt = sheet["approved_level"] + 1
        if messagebox.askyesno("Level up", f"Approve promotion to level {nxt}?", parent=self.top):
            game.append("level_up", level=nxt, add_grounds={}, approved_by="user", via="control panel")
            game.sync()
            self._say(f"Promoted to level {nxt}")

    # ---------- sectors / assets ----------
    def _assets(self, fr):
        tk.Label(fr, text="Universe · tick what the Fox may trade; set each ticker's flags and equipment slot",
                 bg=BG, fg=GOLD, font=self.F(10, "bold")).pack(anchor="w", padx=10, pady=(10, 2))
        box = tk.Frame(fr, bg=BG)
        box.pack(fill="both", expand=True, padx=10)
        cv = tk.Canvas(box, bg=BG, highlightthickness=0, height=tkfont.Font(font=self.F(10)).metrics("linespace") * 22)
        sb = tk.Scrollbar(box, orient="vertical", command=cv.yview)
        inner = tk.Frame(cv, bg=BG)
        inner.bind("<Configure>", lambda e: cv.configure(scrollregion=cv.bbox("all")))
        cv.create_window((0, 0), window=inner, anchor="nw")
        cv.configure(yscrollcommand=sb.set)
        cv.pack(side="left", fill="both", expand=True)
        sb.pack(side="right", fill="y")
        heads = ["on", "ticker", "sectors", "lev", "24h", "div", "slot"]
        for j, h in enumerate(heads):
            tk.Label(inner, text=h, bg=BG, fg=MUTED, font=self.F(9)).grid(row=0, column=j, padx=3, sticky="w")
        slots = list(self.cfg["slots"])
        self.asset_vars = {}
        for i, (t, a) in enumerate(sorted(self.cfg["assets"].items(), key=lambda x: (x[1]["sectors"][0], x[0])), 1):
            vs = {"enabled": tk.BooleanVar(value=a.get("enabled", True)),
                  "leveraged": tk.BooleanVar(value=bool(a.get("leveraged"))),
                  "trades_24h": tk.StringVar(value={True: "yes", False: "no", None: "?"}[a.get("trades_24h")]),
                  "dividend": tk.BooleanVar(value=bool(a.get("dividend"))),
                  "slot": tk.StringVar(value=a.get("slot", "backpack"))}
            toggle(inner, vs["enabled"], self.F).grid(row=i, column=0, pady=1)
            fg = WARN if a.get("special") else TEXT
            tk.Label(inner, text=t, bg=BG, fg=fg, font=self.F(10, "bold")).grid(row=i, column=1, sticky="w")
            tk.Label(inner, text=" + ".join(a["sectors"]), bg=BG, fg=MUTED, font=self.F(9)).grid(row=i, column=2, sticky="w")
            toggle(inner, vs["leveraged"], self.F).grid(row=i, column=3, padx=1)
            ttk.Combobox(inner, textvariable=vs["trades_24h"], values=["yes", "no", "?"], width=3,
                         state="readonly", font=self.F(10)).grid(row=i, column=4, padx=1)
            toggle(inner, vs["dividend"], self.F).grid(row=i, column=5, padx=1)
            ttk.Combobox(inner, textvariable=vs["slot"], values=slots, width=10, state="readonly",
                         font=self.F(10)).grid(row=i, column=6, padx=1)
            self.asset_vars[t] = vs

    # ---------- levels table ----------
    def _levels_table(self, fr):
        tk.Label(fr, text="Per level: sectors at once · cap per sector (% of HP) · positions",
                 bg=BG, fg=GOLD, font=self.F(10, "bold")).pack(anchor="w", padx=10, pady=(10, 2))
        g = tk.Frame(fr, bg=BG)
        g.pack(anchor="w", padx=10)
        self.level_vars = []
        for j, h in enumerate(["lvl", "title", "sectors", "cap %", "positions"]):
            tk.Label(g, text=h, bg=BG, fg=MUTED, font=self.F(9)).grid(row=0, column=j, padx=4, sticky="w")
        for i, row in enumerate(self.cfg["levels"], 1):
            tk.Label(g, text=row["level"], bg=BG, fg=TEXT, font=self.F(10)).grid(row=i, column=0)
            tk.Label(g, text=row["title"], bg=BG, fg=TEXT, font=self.F(10)).grid(row=i, column=1, sticky="w")
            vs = [tk.StringVar(value=str(row.get(k))) for k in ("max_sectors", "sector_cap_pct", "max_positions")]
            for j, v in enumerate(vs):
                tk.Entry(g, textvariable=v, width=6, bg=PANEL, fg=TEXT, insertbackground=TEXT,
                         font=self.F(10)).grid(row=i, column=j + 2, padx=2)
            self.level_vars.append(vs)

    # ---------- save ----------
    def _save(self):
        old = load()
        new = json.loads(json.dumps(old))
        try:
            for path, (v, kind) in self.vars.items():
                raw = v.get()
                if kind == "num":
                    val = float(raw)
                elif kind == "int":
                    val = int(float(raw))
                elif kind == "bool":
                    val = bool(raw)
                elif kind == "time":
                    datetime.strptime(raw, "%H:%M")
                    val = raw
                else:
                    val = raw
                set_path(new, path, val)
            for t, vs in self.asset_vars.items():
                a = new["assets"][t]
                a["enabled"] = vs["enabled"].get()
                a["leveraged"] = vs["leveraged"].get()
                a["trades_24h"] = {"yes": True, "no": False, "?": None}[vs["trades_24h"].get()]
                a["dividend"] = vs["dividend"].get()
                a["slot"] = vs["slot"].get()
            for row, vs in zip(new["levels"], self.level_vars):
                row["max_sectors"], row["sector_cap_pct"], row["max_positions"] = \
                    int(vs[0].get()), float(vs[1].get()), int(vs[2].get())
                row["max_total_invested_pct"] = round(row["max_sectors"] * row["sector_cap_pct"], 1)
        except (ValueError, KeyError) as e:
            messagebox.showerror("Not saved", f"Invalid value: {e}", parent=self.top)
            return
        if new["strategy"]["initial_stop_pct"] <= 0 or new["exposure"]["max_total_invested_pct"] > 100:
            messagebox.showerror("Not saved", "Stop must be > 0 and max invested ≤ 100%", parent=self.top)
            return
        new["_unconfirmed"] = []                       # saving = the user has reviewed every setting
        save(new, old)
        self.cfg = new
        self._say(f"Saved {datetime.now():%H:%M:%S}. The Fox uses these from his next run.")

    def _say(self, msg):
        self.status.config(text=msg)


class Inventory:
    """90s-RPG equipment screen: holdings equipped in slots around the Fox."""
    # column (0 = left, 1 = centre, 2 = right), row (0..3)
    LAYOUT = {"ring": (0, 0), "helmet": (1, 0), "amulet": (2, 0),
              "main_hand": (0, 1), "off_hand": (2, 1),
              "gauntlets": (0, 2), "greaves": (2, 2),
              "armor": (1, 3)}

    def __init__(self, master, F, portrait_img):
        import tkinter.font as tkfont
        self.F = F
        self.lh = tkfont.Font(font=F(10)).metrics("linespace") + 2
        self.top = tk.Toplevel(master, bg=BG)
        self.top.title("Dread Fox · Inventory")
        k = self.k = getattr(F, "scale", 1.0)
        self.W, self.H = round(760 * k), round(660 * k)
        self.cv = tk.Canvas(self.top, width=self.W, height=self.H, bg=BG, highlightthickness=0)
        self.cv.pack()
        self.portrait = portrait_img
        self.draw()

    def _box(self, x, y, w, title, lines, locked, role):
        cv, lh = self.cv, self.lh
        k = self.k
        h = lh * (1 + max(1, len(lines))) + round(8 * k)
        cv.create_rectangle(x, y, x + w, y + h, fill="#141018" if locked else PANEL, outline="#5a4a3f", width=max(2, round(2 * k)))
        cv.create_text(x + 6 * k, y + 4 * k, anchor="nw", text=title, fill=MUTED if locked else GOLD, font=self.F(10, "bold"))
        if not lines:
            cv.create_text(x + 6 * k, y + 4 * k + lh, anchor="nw", text="" if locked else role, fill=MUTED, font=self.F(9))
        for i, (txt, col) in enumerate(lines):
            cv.create_text(x + 6 * self.k, y + 4 * self.k + lh * (i + 1), anchor="nw", text=txt, fill=col, font=self.F(10, "bold"))
        return h

    def draw(self):
        cfg = load()
        out = game.sync()
        sheet = out["sheet"]
        acct = sheet.get("account") or {"positions": [], "cash": 0}
        hb = game.health_bar(sheet, cfg["start_hp"], color=False)
        lvl = sheet["level"]
        held = {p["symbol"]: p for p in acct["positions"]}
        by_slot = {}
        for sym, p in held.items():
            slot = cfg["assets"].get(sym, {}).get("slot", "backpack")
            by_slot.setdefault(slot, []).append(p)
        k = self.k
        cv, W, M, BW = self.cv, self.W, round(12 * k), round(220 * k)
        cv.delete("all")
        cv.create_text(W // 2, round(16 * k), text=f"DREAD FOX · Lv{lvl} · HP ${hb['equity']:,.0f}", fill=GOLD,
                       font=self.F(13, "bold"))
        top0, rowh = round(40 * k), round(120 * k)
        if self.portrait:
            cv.create_image(W // 2, top0 + rowh * 1.5 + 20 * k, image=self.portrait)
        xs = [M, (W - BW) // 2, W - M - BW]
        for slot, (col, row) in self.LAYOUT.items():
            meta = cfg["slots"].get(slot, {"label": slot, "unlock_level": 1, "role": ""})
            locked = lvl < meta["unlock_level"]
            items = by_slot.get(slot, [])
            lines = []
            for p in items:
                pnl = (p["price"] - p["avg_cost"]) * p["qty"]
                lines.append((f"{p['symbol']} ×{p['qty']:g}  ${p['qty'] * p['price']:,.0f}  {pnl:+,.0f}",
                              BAR["gold"] if pnl >= 0 else BAR["red"]))
            y = top0 + row * rowh
            if row == 3:                                   # armor sits just above the backpack
                n_bp = 2 + len(by_slot.get("backpack", []))
                bp_h = self.lh * (n_bp + 1) + round(8 * k)
                y = self.H - M - bp_h - round(8 * k) - (self.lh * (1 + max(1, len(lines))) + round(8 * k))
            self._box(xs[col], y, BW, meta["label"] + (f"  🔒 Lv{meta['unlock_level']}" if locked else "")
                      + ("  ⚠ over-equipped" if locked and items else ""),
                      lines, locked, meta.get("role", ""))
        # backpack + potions along the bottom
        watch = [t for t in out["limits"]["allowlist"] if t not in held]
        mana = acct.get("buying_power")
        bp = [(f"🧪 Mana (buying power)  ${mana:,.0f}" if mana is not None else "🧪 Mana: awaiting next run",
               BAR["mana"]),
              (f"💰 Cash  ${acct['cash']:,.0f}   ·   Watching: " + (", ".join(watch) or "—"), BAR["cash"])]
        bp += [(f"{p['symbol']} ×{p['qty']:g}  (no slot set)", WARN) for p in by_slot.get("backpack", [])]
        self._box(M, self.H - (self.lh * (len(bp) + 1) + round(8 * k)) - M, W - 2 * M, "Backpack", bp, False, "")
        self.top.after(5000, self.draw)
