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
    ("Strategy", "strategy.initial_stop_pct", "Blood Price stop below cost (%) [Oath off]", "num", None),
    ("Strategy", "strategy.trail_trigger_pct", "Goal that starts the trailing stop (%)", "num", None),
    ("Strategy", "strategy.trail_pct", "Trailing stop distance (%)", "num", None),
    ("Strategy", "strategy.time_stop_days", "Time stop (trading days before goal)", "int", None),

    ("Iron Purse", "iron_purse.enabled", "⚜ Oath of the Iron Purse: never sell at a loss", "bool", None),
    ("Iron Purse", "iron_purse.activate_pct", "Ratchet wakes at gain (%)", "num", None),
    ("Iron Purse", "iron_purse.min_lock_pct", "Smallest gain the stop locks (%)", "num", None),
    ("Iron Purse", "iron_purse.min_raise_pct", "Raise the stop in steps of at least (% of cost)", "num", None),
    ("Iron Purse", "iron_purse.auto_ratchet", "Watcher raises stops by itself", "bool", None),
    ("Iron Purse", "atr.trail_mult", "Trailing stop width (x ATR)", "num", None),
    ("Iron Purse", "atr.interval", "ATR bar size", "choice", ["5minute", "10minute", "hour", "day"]),
    ("Iron Purse", "atr.span", "ATR history window", "choice", ["day", "week", "month"]),
    ("Iron Purse", "atr.period", "ATR period (bars)", "int", None),
    ("Iron Purse", "atr.min_trail_pct", "Narrowest trailing stop (%)", "num", None),
    ("Iron Purse", "atr.max_trail_pct", "Widest trailing stop (%)", "num", None),

    ("Sectors", "dividend_capture.enabled", "🌊 Tide Harvest: capture income-ETF dividends", "bool", None),
    ("Sectors", "dividend_capture.buy_window_trading_days", "Tide Harvest: buy within N trading days of ex-date", "int", None),
    ("Sectors", "dividend_capture.applies_to_user_holdings", "Tide Harvest: also cycle income ETFs I bought", "bool", None),

    ("After hours", "leveraged_exit.enabled", "Exit leveraged no-24h ETFs before cutoff", "bool", None),
    ("After hours", "leveraged_exit.cutoff_mt", "Cutoff (Mountain time, HH:MM)", "time", None),
    ("After hours", "leveraged_exit.scale_out_start_mt", "Scale-out starts (Mountain time)", "time", None),
    ("After hours", "leveraged_exit.min_gain_pct", "Clean win: min gain above avg cost (%)", "num", None),
    ("After hours", "leveraged_exit.price_band", "Sell price band", "choice", ["mid_to_ask", "mid_only", "ask_only"]),
    ("After hours", "leveraged_exit.final_sweep_minutes", "Final sweep to bid (min before cutoff)", "int", None),
    ("After hours", "leveraged_exit.ask_before_loss", "Ask me before selling at a loss", "bool", None),
    ("After hours", "leveraged_exit.no_reply_default", "If I don't reply by the cutoff (hold = the Oath)", "choice", ["hold"]),
    ("After hours", "orderbook.use_for_exits", "Read the order book for exits", "bool", None),
    ("After hours", "orderbook.use_for_entries", "Read the order book for entries", "bool", None),
    ("After hours", "orderbook.window_pct", "Book window around mid (%)", "num", None),
    ("After hours", "orderbook.ignore_levels_below_pct_of_largest", "Ignore levels smaller than (% of largest)", "num", None),

    ("Levels", "exposure.max_total_invested_pct", "Exposure ceiling (% of HP; >100 = margin)", "num", None),
    ("Levels", "sizing.position_pct_of_hp", "Max per order (% of HP)", "num", None),
    ("Levels", "level_curve.first_threshold", "Level 2 at account value ($)", "num", None),
    ("Levels", "level_curve.step_growth", "Each next step grows by (x)", "num", None),
    ("Levels", "level_curve.demotion_buffer_pct", "Demotion buffer below threshold (%)", "num", None),
    ("Levels", "promotion_gates.min_closed_trades_at_level", "Promotion: min closed raids at level", "int", None),
    ("Levels", "promotion_gates.max_rule_breaks_at_level", "Promotion: max rule breaks", "int", None),
    ("Levels", "health.wounded_drawdown_pct", "Wounded at drawdown (%)", "num", None),
    ("Levels", "health.critical_drawdown_pct", "Critical at drawdown (%)", "num", None),
    ("Levels", "sizing.wounded_multiplier", "Trade size when wounded (x)", "num", None),

    ("Sectors", "sector_weights.lookback_days", "War Council: strength lookback (days)", "int", None),
    ("Sectors", "sector_weights.overweight_trim_pct", "War Council: trim when over budget by (%)", "num", None),
    ("Sectors", "classify.dividend_stock_min_yield_pct", "Dividend stock (amulet) from yield (%)", "num", None),
    ("Sectors", "classify.auto_add_traded_tickers", "Auto-classify tickers I trade", "bool", None),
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

    ("Warden", "warden.enabled", "🦉 The Warden reviews the Fox's trades", "bool", None),
    ("Warden", "warden.strictness", "Strictness", "choice", ["lenient", "standard", "strict"]),
    ("Warden", "warden.earnings_blackout_trading_days", "Veto if earnings within (trading days)", "int", None),
    ("Warden", "warden.veto_structural_news", "Veto on structural news (fraud, bankruptcy, guidance)", "bool", None),
    ("Warden", "warden.veto_doctrine", "Veto on a doctrine rule [standard/strict]", "bool", None),
    ("Warden", "warden.veto_memory_lessons", "Veto on an evidenced memory lesson [standard/strict]", "bool", None),
    ("Warden", "warden.review_tide_harvest", "Also review Tide Harvest buys", "bool", None),
    ("Warden", "warden.review_war_council_sells", "Also review War Council trims/rotations", "bool", None),
    ("Warden", "warden.review_chat_orders", "Also review orders I give in chat", "bool", None),
    ("Warden", "warden.xp_correct_veto", "Warden XP for a veto that proved right", "int", None),
    ("Warden", "warden.xp_wrong_veto", "Warden XP for a veto that proved wrong", "int", None),

    ("Risk", "brink_ward.enabled", "🛡 Brink Ward: guard against margin calls", "bool", None),
    ("Risk", "brink_ward.block_pct", "Brink Ward: block buys + alert when cushion below (% of equity)", "num", None),
    ("Risk", "brink_ward.sell_pct", "Brink Ward: sell gains when cushion below (% of equity)", "num", None),
    ("Risk", "windfall.enabled", "Windfall: wake the Fox when room opens under the ceiling", "bool", None),
    ("Risk", "windfall.min_room_dollars", "Windfall: minimum room ($)", "num", None),
    ("Risk", "sizing.allow_margin", "Buys may use margin", "bool", None),
    ("Risk", "daily_loss_limit.pct_of_hp", "Daily loss limit (% of HP)", "num", None),
    ("Risk", "loss_review.required", "Review every losing close in memory", "bool", None),
    ("Risk", "scalping.enabled", "⚡ Quick Strikes (VWAP scalps in the top uptrend sectors)", "bool", None),
    ("Risk", "scalping.executor", "Quick Strikes placed by", "choice", ["fox", "watcher"]),
    ("Risk", "scalping.start_profile.take_profit_pct", "Quick Strike target (%)", "num", None),
    ("Risk", "scalping.start_profile.max_pct_of_hp_per_scalp", "Quick Strike max size (% of HP)", "num", None),
    ("Risk", "scalping.start_profile.max_scalps_per_day", "Max Quick Strikes per day", "int", None),
    ("Risk", "scalping.min_hit_rate", "Only tickers whose VWAP pullbacks hit the target at least (0-1)", "num", None),
    ("Risk", "scalping.top_sectors", "Only in the top N uptrend sectors", "int", None),
    ("Risk", "scalping.eod_cancel_et", "Unfilled targets become holdings at (ET, HH:MM)", "time", None),
    ("Risk", "scalping.start_profile.liquid_only", "Liquid, non-leveraged tickers only", "bool", None),

    ("Iron Purse", "iron_purse.stop_mode", "Stop style", "choice", ["trend_atr", "ladder"]),
    ("Iron Purse", "iron_purse.lock_ladder", "Lock ladder [[gain %, share locked], ...] (ladder style)", "json", None),

    ("Patience", "patience.enabled", "🏹 Hunter's Patience: smarter handling of held positions", "bool", None),
    ("Patience", "patience.activate_atr_mult", "Stop starts once gain ≥ (x daily ATR)", "num", None),
    ("Patience", "patience.k_by_trend.strong_up", "Stop distance in a strong uptrend (x daily ATR)", "num", None),
    ("Patience", "patience.k_by_trend.up", "Stop distance in an uptrend (x daily ATR)", "num", None),
    ("Patience", "patience.k_by_trend.weakening", "Stop distance when the trend weakens (x daily ATR)", "num", None),
    ("Patience", "patience.k_by_trend.down", "Stop distance in a downtrend (x daily ATR)", "num", None),
    ("Patience", "patience.adx_strong", "ADX for a 'strong' trend", "num", None),
    ("Patience", "patience.protect_in_uptrend.trims", "Uptrend: no War Council trims", "bool", None),
    ("Patience", "patience.protect_in_uptrend.time_stop", "Uptrend: no time stop", "bool", None),
    ("Patience", "patience.protect_in_uptrend.harvest_exit", "Uptrend: no Tide Harvest exit", "bool", None),
    ("Patience", "patience.protect_in_uptrend.rotation", "Uptrend: no rotation out", "bool", None),
    ("Patience", "patience.stretch.enabled", "Take a partial at extreme stretch", "bool", None),
    ("Patience", "patience.stretch.rsi_above", "Stretch: RSI(14) above", "num", None),
    ("Patience", "patience.stretch.ema20_atr_above", "Stretch: price above EMA20 by (x ATR)", "num", None),
    ("Patience", "patience.stretch.fraction", "Stretch: share of position to sell", "num", None),
    ("Patience", "patience.stretch.cooldown_trading_days", "Stretch: wait between partials (trading days)", "int", None),
    ("Patience", "patience.pyramid.enabled", "Add to winners on pullbacks to EMA20", "bool", None),
    ("Patience", "patience.pyramid.max_adds", "Most adds per position", "int", None),
    ("Patience", "patience.pyramid.size_fraction_of_original", "Each add at most (x original size)", "num", None),
    ("Patience", "patience.pyramid.ema20_touch_pct", "Pullback counts within (%) of EMA20", "num", None),
    ("Sectors", "sector_weights.fox_tilt_range", "War Council: Fox tilt range [min, max]", "json", None),
    ("Sectors", "sector_weights.exclude_leveraged_from_score", "War Council: ignore leveraged ETFs in strength", "bool", None),
    ("Triggers", "triggers.active_hours_et", "Watcher active hours ET [start, end]", "json", None),
    ("Triggers", "triggers.position_pnl_marks_pct", "Wake at position gain/loss marks (%)", "json", None),

    ("Levels", "xp.clean_trade", "XP: clean trade", "int", None),
    ("Levels", "xp.per_r", "XP: per R gained", "int", None),
    ("Levels", "xp.r_clip", "XP: R counted at most", "num", None),
    ("Levels", "xp.disciplined_stop", "XP: stopped out as planned", "int", None),
    ("Levels", "xp.rule_break", "XP: rule break", "int", None),
    ("Levels", "promotion_gates.require_healthy", "Promotion: must be healthy", "bool", None),

    ("Alerts", "notifications.channel", "Phone push channel", "choice", ["none", "ntfy", "pushover", "telegram"]),
    ("Alerts", "notifications.ntfy_topic", "ntfy topic (private name)", "text", None),
    ("Alerts", "notifications.pushover_user", "Pushover user key", "text", None),
    ("Alerts", "notifications.telegram_chat", "Telegram chat id", "text", None),
]
TABS = ["Controls", "Strategy", "Iron Purse", "Patience", "Warden", "Risk", "Skills", "After hours", "Levels", "Sectors",
        "Triggers", "Alerts", "All settings"]

# settings that exist in config.json but that no code acts on yet (shown with a warning in the panel)
NOT_ENFORCED = ("daily_loss_limit.scope", "daily_loss_limit.on_hit", "leveraged_exit.price_band", "leveraged_exit.applies_to",
                "orderbook.use_for_exits", "orderbook.use_for_entries", "orderbook.window_pct",
                "orderbook.seller_heavy_entry", "rotation", "gadgets", "day_trading", "display", "web_game",
                "loss_review", "skills", "skills_control", "dividends", "starting_grounds", "exposure.mode",
                "sessions.premarket.time_mt", "sessions.open.time_mt", "sessions.preclose.time_mt", "sessions.close.time_mt",
                "notifications.reply_method", "notifications.ntfy_reply_topic", "notifications.pushover_user",
                "notifications.telegram_chat", "sizing.margin_borrow_limit", "brink_ward.overrides_patience",
                "sector_weights.mode", "scale_out", "dividend_capture.budget", "dividend_capture.sell_rule",
                "scalping.tuned_by", "scalping.bounds")


def not_enforced(path: str) -> bool:
    return any(path == p or path.startswith(p + ".") or (p.endswith("_") and path.startswith(p))
               for p in NOT_ENFORCED)


def config_leaves(d, pre=""):
    """Every editable setting path in config.json (notes starting with '_' excluded)."""
    for k, v in d.items():
        if k.startswith("_"):
            continue
        path = f"{pre}{k}"
        if isinstance(v, dict) and v:
            yield from config_leaves(v, path + ".")
        else:
            yield path


def kind_of(v) -> str:
    if isinstance(v, bool):
        return "bool"
    if isinstance(v, int):
        return "int"
    if isinstance(v, float):
        return "num"
    if isinstance(v, str):
        return "text"
    return "json"                                   # lists, null, empty dicts


def covered_elsewhere(path: str) -> bool:
    """Edited by a dedicated table instead of a field."""
    return path.startswith("assets.") or (path.startswith("slots.") and path.endswith(".capacity_by_level"))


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


class VTabs(tk.Frame):
    """Vertical tab list (used inside the app, where 13 tabs don't fit across). Notebook-like API:
    add(frame, text=...), select(frame) / select() -> current id, tab(id, "text")."""

    def __init__(self, master, F):
        super().__init__(master, bg=BG)
        self.F = F
        self.side = tk.Frame(self, bg=PANEL)
        self.side.pack(side="left", fill="y")
        self.btns, self.texts, self.cur = {}, {}, None

    def add(self, fr, text=""):
        b = tk.Button(self.side, text=text, anchor="w", bg=PANEL, fg=TEXT, relief="flat", font=self.F(10),
                      activebackground="#2a2033", command=lambda f=fr: self.select(f))
        b.pack(fill="x", ipady=2)
        self.btns[str(fr)], self.texts[str(fr)] = b, text
        if self.cur is None:
            self.select(fr)

    def select(self, fr=None):
        if fr is None:
            return str(self.cur)
        if self.cur is not None:
            self.cur.pack_forget()
            self.btns[str(self.cur)].config(bg=PANEL, fg=TEXT)
        self.cur = fr
        fr.pack(side="left", fill="both", expand=True)
        self.btns[str(fr)].config(bg="#2a2033", fg=GOLD)

    def tab(self, tab_id, option):
        return self.texts.get(str(tab_id), "")


class ControlPanel:
    def __init__(self, master, F, open_tab=None, embed=False):
        """embed=True: build inside `master` (a page of the app) instead of a separate window."""
        self.F = F
        self.embed = embed
        if embed:
            self.top = tk.Frame(master, bg=BG)
            self.top.pack(fill="both", expand=True)
        else:
            self.top = tk.Toplevel(master, bg=BG)
            self.top.title("Dread Fox · Control panel")
        self.cfg = load()
        st = ttk.Style(self.top)
        st.theme_use("clam")
        st.configure("TNotebook", background=BG, borderwidth=0)
        st.configure("TNotebook.Tab", background=PANEL, foreground=TEXT, font=F(11), padding=(8, 4))
        st.map("TNotebook.Tab", background=[("selected", "#2a2033")], foreground=[("selected", GOLD)])
        self.top.option_add("*TCombobox*Listbox.font", F(10))
        bar = tk.Frame(self.top, bg=BG)                       # Save bar first, anchored to the bottom
        bar.pack(side="bottom", fill="x", padx=6, pady=(0, 6))
        self.nb = VTabs(self.top, F) if embed else ttk.Notebook(self.top)
        self.nb.pack(fill="both", expand=True, padx=6, pady=6)
        self.vars, self.frames, self.outer = {}, {}, {}
        for t in TABS:
            outer = tk.Frame(self.nb, bg=BG)
            self.nb.add(outer, text=t)
            self.outer[t] = outer
            # tabs scroll when the window is short (Sectors and All settings scroll on their own)
            self.frames[t] = outer if t in ("Sectors", "All settings") else self._scroll(outer)
        self._controls(self.frames["Controls"])
        for tab, path, label, kind, opts in FIELDS:
            self._field(self.frames[tab], path, label, kind, opts)
        self._skills(self.frames["Skills"])
        self._all_settings(self.frames["All settings"])
        self._assets(self.frames["Sectors"])
        self._levels_table(self.frames["Levels"])
        tk.Button(bar, text="Save", command=self._save, bg=GOLD, fg=BG, font=F(12, "bold")).pack(side="right")
        if not embed:
            tk.Button(bar, text="Close", command=self.top.destroy, bg=PANEL, fg=TEXT, font=F(12)).pack(side="right", padx=6)
        else:
            tk.Button(bar, text="Reload", command=self.reload, bg=PANEL, fg=TEXT, font=F(12)).pack(side="right", padx=6)
        self.status = tk.Label(bar, text="", bg=BG, fg=MUTED, font=F(10))
        self.status.pack(side="left")
        if open_tab in TABS:
            self.top.after(300, lambda: self.nb.select(self.outer[open_tab]))

    # ---------- generic fields ----------
    def _row(self, parent, label, unconfirmed):
        row = tk.Frame(parent, bg=BG)
        row.pack(fill="x", padx=10, pady=2)
        tk.Label(row, text=("⚠ " if unconfirmed else "") + label, bg=BG, fg=WARN if unconfirmed else TEXT,
                 font=self.F(10), anchor="w", width=62).pack(side="left")
        return row

    def _field(self, parent, path, label, kind, opts):
        val = get_path(self.cfg, path)
        if not_enforced(path):
            label += "  (not enforced yet)"
        row = self._row(parent, label, path in self.cfg.get("_unconfirmed", []))
        if kind == "bool":
            v = tk.BooleanVar(value=bool(val))
            toggle(row, v, self.F).pack(side="left")
        elif kind == "choice":
            v = tk.StringVar(value=str(val))
            ttk.Combobox(row, textvariable=v, values=opts, state="readonly", width=28, font=self.F(10)).pack(side="left")
        elif kind == "json":
            v = tk.StringVar(value=json.dumps(val, ensure_ascii=False))
            tk.Entry(row, textvariable=v, width=30, bg=PANEL, fg=TEXT, insertbackground=TEXT,
                     font=self.F(10)).pack(side="left", fill="x", expand=True)
        else:
            v = tk.StringVar(value="" if val is None else str(val))
            tk.Entry(row, textvariable=v, width=14 if kind != "text" else 30, bg=PANEL, fg=TEXT,
                     insertbackground=TEXT, font=self.F(10)).pack(side="left")
        self.vars[path] = (v, kind)

    # ---------- skills ----------
    def _skills(self, fr):
        tk.Label(fr, text="Skill labels (not enforced yet: use each feature's own switch, e.g. Risk → Quick Strikes)",
                 bg=BG, fg=GOLD, font=self.F(10, "bold")).pack(anchor="w", padx=10, pady=(10, 2))
        for key, sk in self.cfg.get("skills", {}).items():
            self._field(fr, f"skills.{key}.active", f"{sk.get('label', key)}: {sk.get('desc', '')[:60]}", "bool", None)

    # ---------- every other setting, generated from config.json ----------
    def _scroll(self, fr):
        cv = tk.Canvas(fr, bg=BG, highlightthickness=0)
        sb = tk.Scrollbar(fr, orient="vertical", command=cv.yview)
        inner = tk.Frame(cv, bg=BG)
        inner.bind("<Configure>", lambda e: cv.configure(scrollregion=cv.bbox("all")))
        cv.create_window((0, 0), window=inner, anchor="nw")
        cv.configure(yscrollcommand=sb.set,
                     height=tkfont.Font(font=self.F(10)).metrics("linespace") * 24)
        cv.pack(side="left", fill="both", expand=True)
        sb.pack(side="right", fill="y")
        cv._scrollable = True                              # found by the wheel handler below
        if not getattr(self, "_wheel_bound", False):
            self._wheel_bound = True
            self.top.bind_all("<Button-4>", lambda e: self._wheel(e, -3), add="+")
            self.top.bind_all("<Button-5>", lambda e: self._wheel(e, 3), add="+")
        return inner

    def _wheel(self, e, n):
        """Scroll the scrollable list under the pointer (works over rows too, any tab)."""
        try:
            w = self.top.winfo_containing(e.x_root, e.y_root)
        except (KeyError, tk.TclError):
            return
        while w is not None:
            if getattr(w, "_scrollable", False):
                w.yview_scroll(n, "units")
                return
            w = w.master

    def _all_settings(self, fr):
        tk.Label(fr, text="Every other setting in config.json (lists and empty values as JSON). "
                          "Tickers and slot counts are in their own tables.",
                 bg=BG, fg=GOLD, font=self.F(10, "bold")).pack(anchor="w", padx=10, pady=(10, 2))
        inner = self._scroll(fr)
        section = None
        for path in config_leaves(self.cfg):
            if path in self.vars or covered_elsewhere(path):
                continue
            top = path.split(".")[0]
            if top != section:
                section = top
                tk.Label(inner, text=f"— {top} —", bg=BG, fg=GOLD, font=self.F(10, "bold")).pack(
                    anchor="w", padx=10, pady=(8, 0))
                note = self.cfg.get(top, {}).get("_note") if isinstance(self.cfg.get(top), dict) else None
                if note:
                    tk.Label(inner, text=note, bg=BG, fg=MUTED, font=self.F(9), justify="left",
                             wraplength=tkfont.Font(font=self.F(9)).measure("0") * 110).pack(anchor="w", padx=14)
            self._field(inner, path, path, kind_of(get_path(self.cfg, path)), None)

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
        tk.Label(fr, text="Universe · tick what the Fox may trade; the item type decides the equipment slot",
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
        heads = ["on", "ticker", "sector · element", "lev", "24h", "div", "item type"]
        for j, h in enumerate(heads):
            tk.Label(inner, text=h, bg=BG, fg=MUTED, font=self.F(9)).grid(row=0, column=j, padx=3, sticky="w")
        item_types = list(self.cfg.get("item_types", {}))
        self.asset_vars = {}
        for i, (t, a) in enumerate(sorted(self.cfg["assets"].items(), key=lambda x: (x[1]["sectors"][0], x[0])), 1):
            vs = {"enabled": tk.BooleanVar(value=a.get("enabled", True)),
                  "leveraged": tk.BooleanVar(value=bool(a.get("leveraged"))),
                  "trades_24h": tk.StringVar(value={True: "yes", False: "no", None: "?"}[a.get("trades_24h")]),
                  "dividend": tk.BooleanVar(value=bool(a.get("dividend"))),
                  "item_type": tk.StringVar(value=a.get("item_type", "stock"))}
            toggle(inner, vs["enabled"], self.F).grid(row=i, column=0, pady=1)
            fg = WARN if a.get("special") else TEXT
            tk.Label(inner, text=t, bg=BG, fg=fg, font=self.F(10, "bold")).grid(row=i, column=1, sticky="w")
            info = game.asset_info(t, self.cfg)
            tk.Label(inner, text=f"{info['sector']} · {info['element_icon']} {info['element']}"
                     + ("  (auto)" if a.get("auto") else ""), bg=BG, fg=info.get("element_color") or MUTED,
                     font=self.F(9)).grid(row=i, column=2, sticky="w")
            toggle(inner, vs["leveraged"], self.F).grid(row=i, column=3, padx=1)
            ttk.Combobox(inner, textvariable=vs["trades_24h"], values=["yes", "no", "?"], width=3,
                         state="readonly", font=self.F(10)).grid(row=i, column=4, padx=1)
            toggle(inner, vs["dividend"], self.F).grid(row=i, column=5, padx=1)
            ttk.Combobox(inner, textvariable=vs["item_type"], values=item_types, width=14, state="readonly",
                         font=self.F(10)).grid(row=i, column=6, padx=1)
            self.asset_vars[t] = vs

    # ---------- slot capacity table ----------
    def _levels_table(self, fr):
        tk.Label(fr, text="Equipment slots open per level (more items than slots = Encumbered)",
                 bg=BG, fg=GOLD, font=self.F(10, "bold")).pack(anchor="w", padx=10, pady=(10, 2))
        g = tk.Frame(fr, bg=BG)
        g.pack(anchor="w", padx=10)
        self.slot_vars = {}
        levels = self.cfg["levels"]
        tk.Label(g, text="slot", bg=BG, fg=MUTED, font=self.F(9)).grid(row=0, column=0, sticky="w")
        for j, row in enumerate(levels, 1):
            tk.Label(g, text=f"L{row['level']}", bg=BG, fg=MUTED, font=self.F(9)).grid(row=0, column=j, padx=4)
        r = 1
        for slot, meta in self.cfg.get("slots", {}).items():
            if slot.startswith("_"):
                continue
            tk.Label(g, text=f"{meta['label']} ({meta['role']})", bg=BG, fg=TEXT, font=self.F(10)).grid(
                row=r, column=0, sticky="w")
            caps = meta.get("capacity_by_level", [])
            vs = []
            for j in range(len(levels)):
                v = tk.StringVar(value=str(caps[j] if j < len(caps) else (caps[-1] if caps else 0)))
                tk.Entry(g, textvariable=v, width=4, bg=PANEL, fg=TEXT, insertbackground=TEXT,
                         font=self.F(10)).grid(row=r, column=j + 1, padx=2)
                vs.append(v)
            self.slot_vars[slot] = vs
            r += 1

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
                elif kind == "json":
                    val = json.loads(raw)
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
                a["item_type"] = vs["item_type"].get()
                a["inverse"] = a["item_type"] == "hedge"
            for slot, vs in self.slot_vars.items():
                new["slots"][slot]["capacity_by_level"] = [max(0, int(float(v.get()))) for v in vs]
        except (ValueError, KeyError, json.JSONDecodeError) as e:
            messagebox.showerror("Not saved", f"Invalid value: {e}", parent=self.top)
            return
        if new["strategy"]["initial_stop_pct"] <= 0 or not 0 < new["exposure"]["max_total_invested_pct"] <= 1000:
            messagebox.showerror("Not saved", "Stop must be > 0 and the exposure ceiling 1–1000%", parent=self.top)
            return
        if new["iron_purse"]["activate_pct"] <= new["iron_purse"]["min_lock_pct"]:
            messagebox.showerror("Not saved", "The ratchet must wake above the smallest lock", parent=self.top)
            return
        new["_unconfirmed"] = []                       # saving = the user has reviewed every setting
        save(new, old)
        self.cfg = new
        self._say(f"Saved {datetime.now():%H:%M:%S}. The Fox uses these from his next run.")

    def select(self, tab):
        if tab in self.outer:
            self.nb.select(self.outer[tab])

    def reload(self):
        """Embedded: rebuild every tab from config.json (e.g. after a chat Apply)."""
        master, tab = self.top.master, None
        try:
            tab = self.nb.tab(self.nb.select(), "text")
        except tk.TclError:
            pass
        self.top.destroy()
        self.__init__(master, self.F, tab, embed=True)

    def _say(self, msg):
        self.status.config(text=msg)


class Inventory:
    """90s-RPG equipment screen: holdings equipped in slots around the Fox."""
    # column (0 = left, 1 = centre, 2 = right), row (0..3)
    LAYOUT = {"weapon": (0, 0), "helmet": (1, 0), "amulet": (2, 0),
              "shield": (0, 1), "gauntlets": (2, 1),
              "greaves": (2, 2),
              "armor": (1, 3)}

    def __init__(self, master, F, portrait_img, embed=False, portrait_loader=None):
        """embed=True: fills `master` (a page of the app) and rescales its layout to the space it gets.
        portrait_loader(height) -> PhotoImage lets the embedded screen resize the portrait too."""
        self.base_F = F
        self.base_k = getattr(F, "scale", 1.0)
        self.embed = embed
        self.portrait_loader = portrait_loader
        if embed:
            self.top = tk.Frame(master, bg=BG)
            self.top.pack(fill="both", expand=True)
        else:
            self.top = tk.Toplevel(master, bg=BG)
            self.top.title("Dread Fox · Inventory")
        self.portrait = portrait_img
        self._rescale(self.base_k)
        self.cv = tk.Canvas(self.top, width=self.W, height=self.H, bg=BG, highlightthickness=0)
        self.cv.pack(fill="both", expand=embed)
        if embed:
            self.cv.bind("<Configure>", self._on_resize)
        self.draw()

    def _rescale(self, k):
        """Layout scale k: box sizes and text both follow it (design size 760 x 660 at k = 1)."""
        import tkinter.font as tkfont
        ratio = k / self.base_k if self.base_k else 1.0
        self.k = k
        self.F = lambda size, *st: self.base_F(size * ratio, *st)
        self.lh = tkfont.Font(font=self.F(10)).metrics("linespace") + 2
        self.W, self.H = round(760 * k), round(660 * k)
        if self.portrait_loader and self.embed:
            self.portrait = self.portrait_loader(max(40, round(self.H * 0.45)))

    def _on_resize(self, e):
        k = max(0.3, min(e.width / 760, e.height / 660))
        if abs(k - self.k) / self.k < 0.04:
            return
        if getattr(self, "_rs", None):
            self.top.after_cancel(self._rs)
        self._rs = self.top.after(120, lambda: (self._rescale(k), self.draw(schedule=False)))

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

    def draw(self, schedule=True):
        if not self.cv.winfo_exists():
            return
        cfg = load()
        out = game.sync()
        sheet = out["sheet"]
        acct = sheet.get("account") or {"positions": [], "cash": 0}
        hb = game.health_bar(sheet, cfg["start_hp"], color=False)
        lvl = sheet["level"]
        held = {p["symbol"]: p for p in acct["positions"]}
        trend_arrows = {}
        try:                                   # cached daily trend (no network here): ⇈ ↑ ↘ ↓
            from dreadfox import indicators
            cache = json.loads(indicators.CACHE.read_text()) if indicators.CACHE.exists() else {}
            for sym, ent in cache.items():
                th = indicators.trend_health(ent["bars"], cfg.get("patience", {}))
                if th:
                    trend_arrows[sym] = indicators.ARROW[th["trend"]]
        except Exception:
            pass
        by_slot = {}
        for sym, p in held.items():
            by_slot.setdefault(game.asset_info(sym, cfg)["slot"], []).append(p)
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
            meta = cfg["slots"].get(slot, {"label": slot, "role": ""})
            cap = game.slot_capacity(slot, lvl, cfg)
            items = by_slot.get(slot, [])
            locked = cap == 0
            lines = []
            for p in items:
                pnl = (p["price"] - p["avg_cost"]) * p["qty"]
                el = game.asset_info(p["symbol"], cfg)
                arrow = trend_arrows.get(p["symbol"], "")
                lines.append((f"{el['element_icon']} {p['symbol']}{arrow} ×{p['qty']:g}  ${p['qty'] * p['price']:,.0f}  {pnl:+,.0f}",
                              BAR["gold"] if pnl >= 0 else BAR["red"]))
            y = top0 + row * rowh
            if row == 3:                                   # armor sits just above the backpack
                n_bp = 3 + len(by_slot.get("backpack", []))
                bp_h = self.lh * (n_bp + 1) + round(8 * k)
                y = self.H - M - bp_h - round(8 * k) - (self.lh * (1 + max(1, len(lines))) + round(8 * k))
            enc = cap is not None and len(items) > cap
            self._box(xs[col], y, BW, f"{meta['label']} {len(items)}/{cap}"
                      + ("  ⚠ ENCUMBERED" if enc else "  (full)" if cap is not None and len(items) == cap and cap else "")
                      + ("  🔒" if locked else ""),
                      lines, locked, meta.get("role", ""))
        # backpack + potions along the bottom
        watch = [t for t in out["limits"]["allowlist"] if t not in held]
        mana = acct.get("buying_power")
        bp = [(f"🧪 Mana (buying power)  ${mana:,.0f}" if mana is not None else "🧪 Mana: awaiting next run",
               BAR["mana"]),
              (f"💰 Cash  ${acct['cash']:,.0f}   ·   Scouting {len(watch)} tickers in "
               f"{len({game.asset_info(t, cfg)['sector'] for t in watch})} sectors", BAR["cash"])]
        bp += [(f"{p['symbol']} ×{p['qty']:g}  (unclassified: set its item type in Control → Sectors)", WARN)
               for p in by_slot.get("backpack", [])]
        ip = cfg.get("iron_purse", {})
        bp.append((("⚜ " + ip.get("label", "Iron Purse") + ": sworn (never sells at a loss)") if ip.get("enabled")
                   else "🩸 Blood Price: classic stop below cost", GOLD if ip.get("enabled") else BAR["red"]))
        self._box(M, self.H - (self.lh * (len(bp) + 1) + round(8 * k)) - M, W - 2 * M, "Backpack", bp, False, "")
        if schedule:                                     # one refresh loop (resizes redraw without scheduling)
            self.top.after(5000, self.draw)
