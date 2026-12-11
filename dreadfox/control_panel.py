"""Dread Fox control panel + inventory screen (opened from the desktop widget).

Every setting lives in config.json. Saving validates types, keeps a backup and
logs each change to state/config_changes.jsonl. Settings still awaiting the
user's decision are flagged with a warning badge until saved once.
"""
import json
import subprocess
import threading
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

from dreadfox import skin as _skin
BG, PANEL, WARN = "#0d0a12", "#17121f", "#e0904a"
GOLD, TEXT, MUTED = _skin.color("#d9a441"), _skin.color("#e8d9b0"), _skin.color("#a08f9f")
GOOD = "#7ed957"
BAR = {"cash": "#3fa34d", "gold": "#d9a440", "red": "#c0302a", "mana": "#2f6fe0"}

# (tab, path, label, kind, options)  kind: num | int | bool | text | choice | time
FIELDS = [
    ("Strategy", "strategy.dip_pct_below_20d_high", "Dip below 20-day high (%)", "num", None),
    ("Strategy", "strategy.require_close_above_prior_high", "Require bounce above yesterday's high", "bool", None),
    ("Strategy", "strategy.initial_stop_pct", "Blood Price stop below cost (%) [Oath off]", "num", None),
    ("Strategy", "strategy.trail_trigger_pct", "Goal that starts the trailing stop (%)", "num", None),
    ("Strategy", "strategy.trail_pct", "Trailing stop distance (%)", "num", None),
    ("Strategy", "strategy.time_stop_days", "Time stop (trading days before goal)", "int", None),
    ("Strategy", "scanner.strong_trend.enabled", "Strong-trend buys (no dip needed) are plan candidates", "bool", None),
    ("Strategy", "scanner.strong_trend.min_adx", "  ...an 'up' trend counts when ADX is at least", "num", None),
    ("Strategy", "scanner.strong_trend.max_rsi", "  ...not when RSI is above (stretched)", "num", None),
    ("Strategy", "scanner.strong_trend.min_rs20", "  ...beating the benchmark over 20 days by at least (%)", "num", None),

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
    ("Levels", "sizing.position_pct_of_hp", "Fox raid buy size (% of HP)", "num", None),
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
    ("Triggers", "windfall.enabled", "✨ Windfall: wake the Fox when room opens", "bool", None),
    ("Triggers", "windfall.min_room_dollars", "Windfall: minimum room ($)", "num", None),
    ("Triggers", "triggers.poll_quotes_sec", "Price check interval (seconds)", "int", None),
    ("Triggers", "triggers.poll_news_sec", "News check interval (seconds)", "int", None),
    ("Triggers", "triggers.news_wakes_fox", "News wakes the Fox (off: news waits for his next loop)", "bool", None),

    ("Warden", "warden.enabled", "🦉 The Warden hunts while the market is closed and advises the Fox", "bool", None),
    ("Warden", "warden.study.scope", "Hunt which tickers", "choice", ["universe", "both", "held"]),
    ("Warden", "warden.study.tickers_per_session", "Tickers per owl session", "int", None),
    ("Warden", "warden.study.max_sessions_per_night", "At most owl sessions per night (usage cap)", "int", None),
    ("Warden", "warden.study.stop_before_open_min", "Stop hunting this many minutes before the open", "int", None),
    ("Warden", "warden.study.min_trades", "Beat the champion: at least this many backtest trades (daily)", "int", None),
    ("Warden", "warden.study.min_oos_trades", "Beat the champion: at least this many out-of-sample trades", "int", None),
    *[("Warden", f"warden.study.min_trades_by_tf.{tf}", f"Beat the champion on {tf} bars: at least this many trades", "int", None)
      for tf in ("1m", "5m", "10m", "30m", "1h")],
    *[("Warden", f"warden.study.min_oos_trades_by_tf.{tf}", f"Beat the champion on {tf} bars: out-of-sample trades", "int", None)
      for tf in ("1m", "5m", "10m", "30m", "1h")],
    ("Warden", "warden.study.beat_by", "Beat the champion: score higher by", "num", None),
    ("Warden", "warden.study.cost_bps", "Backtest costs per side (basis points)", "num", None),
    ("Warden", "warden.study.extended_hours_indicators",
     "Also breed and test strategies whose indicators read pre-market, after-hours and overnight bars", "bool", None),
    ("Warden", "warden.study.min_history_days.1m", "History needed before using 1m bars (trading days)", "int", None),
    ("Warden", "warden.study.min_history_days.5m", "History needed before using 5m bars (trading days)", "int", None),
    ("Warden", "warden.study.min_history_days.10m", "History needed before using 10m bars (trading days)", "int", None),
    ("Warden", "warden.study.min_history_days.30m", "History needed before using 30m bars (trading days)", "int", None),
    ("Warden", "warden.study.min_history_days.1h", "History needed before using 1h bars (trading days)", "int", None),
    ("Warden", "warden.study.min_history_days.1d", "History needed before using 1d bars (trading days)", "int", None),
    ("Warden", "gadgets.live.pct_of_hp", "Enchanted item base buy size (% of HP, x its conviction; inverse pairs use their pair budget)", "num", None),
    ("Sectors", "pair_trading.enabled", "Inverse pairs: split the exposure ceiling across active pairs", "bool", None),
    ("Sectors", "pair_trading.default_bull_pct.bull", "Inverse pairs: bull side's starting share on bull-leaning pairs (%)", "num", None),
    ("Warden", "gadgets.live.weight_scaling",
     "Enchanted item buys grow with their sector's War Council weight (x weight / an equal share)", "bool", None),
    ("Warden", "gadgets.live.weight_mult_min", "  ...smallest multiplier (a lightly funded sector)", "num", None),
    ("Warden", "gadgets.live.weight_mult_max", "  ...largest multiplier (a heavily funded sector)", "num", None),
    ("Warden", "gadgets.live.trade_hours",
     "Enchanted items trade in (24h: the overnight market too where the ticker has it, else pre-market and "
     "after-hours)", "choice", ["regular", "extended", "24h"]),
    ("Warden", "gadgets.live.extended_cost_bps",
     "Extra backtest cost per side for fills outside regular hours (basis points; wider spreads)", "num", None),
    ("Warden", "warden.xp_gadget_graduated", "Warden XP when an item from his blueprint is crowned", "int", None),
    ("Warden", "warden.xp_gadget_retired_live", "Warden XP when a live enchanted item is retired", "int", None),
    ("Warden", "warden.review_chat_orders", "Check orders I give in chat (Fox, with the old veto grounds)", "bool", None),
    ("Warden", "warden.strictness", "Old in-run debate: strictness", "choice", ["lenient", "standard", "strict"]),
    ("Warden", "warden.earnings_blackout_trading_days", "Earnings blackout for chat-order checks (trading days)", "int", None),
    ("Warden", "warden.veto_structural_news", "Old debate: veto on structural news", "bool", None),
    ("Warden", "warden.veto_doctrine", "Old debate: veto on a doctrine rule", "bool", None),
    ("Warden", "warden.veto_memory_lessons", "Old debate: veto on an evidenced lesson", "bool", None),
    ("Warden", "warden.review_tide_harvest", "Old debate: review Tide Harvest buys", "bool", None),
    ("Warden", "warden.review_war_council_sells", "Old debate: review War Council sells", "bool", None),
    ("Warden", "warden.xp_correct_veto", "Warden XP for a veto that proved right", "int", None),
    ("Warden", "warden.xp_wrong_veto", "Warden XP for a veto that proved wrong", "int", None),

    ("Risk", "brink_ward.enabled", "🛡 Brink Ward: guard against margin calls", "bool", None),
    ("Risk", "brink_ward.overrides_patience", "Brink Ward may sell winners Patience Stops protects (off = Patience wins)", "bool", None),
    ("Risk", "brink_ward.last_resort_step_pct", "Brink Ward last resort: slice of the largest winner per check (%)", "num", None),
    ("Risk", "slots.weapon.max_item_pct_of_ceiling", "Weapons weight: one stock at most (% of the exposure ceiling)", "num", None),
    ("Risk", "slots.weapon.max_total_pct_of_ceiling", "Weapons weight: all stocks together at most (% of the exposure ceiling)", "num", None),
    ("Risk", "app.live_refresh_s", "Overview: read the account from Robinhood every (seconds, min 5)", "int", None),
    ("Risk", "brink_ward.block_pct", "Brink Ward: block buys + alert when cushion below (% of equity)", "num", None),
    ("Risk", "brink_ward.sell_pct", "Brink Ward: sell gains when cushion below (% of equity)", "num", None),
    ("Risk", "sizing.allow_margin", "Buys may use margin", "bool", None),
    ("Risk", "daily_loss_limit.pct_of_hp", "Daily loss limit (% of HP)", "num", None),
    ("Risk", "loss_review.required", "Review every losing close in memory", "bool", None),
    ("Risk", "scalping.start_profile.take_profit_pct", "Quick Strike target (%)", "num", None),
    ("Risk", "scalping.start_profile.max_pct_of_hp_per_scalp", "Quick Strike max size (% of HP)", "num", None),
    ("Risk", "scalping.start_profile.max_scalps_per_day", "Max Quick Strikes per day", "int", None),
    ("Risk", "scalping.min_hit_rate", "Only tickers whose VWAP pullbacks hit the target at least (0-1)", "num", None),
    ("Risk", "scalping.top_sectors", "Only in the top N uptrend sectors", "int", None),
    ("Risk", "scalping.eod_cancel_et", "Unfilled targets become holdings at (ET, HH:MM)", "time", None),
    ("Risk", "scalping.start_profile.liquid_only", "Liquid, non-leveraged tickers only", "bool", None),

    ("Iron Purse", "iron_purse.stop_mode", "Stop style", "choice", ["trend_atr", "ladder"]),
    ("Iron Purse", "iron_purse.lock_ladder", "Lock ladder [[gain %, share locked], ...] (ladder style)", "json", None),

    ("Patience", "patience.enabled", "🌲 Patience Stops (spell): trend-scaled stops, uptrend winners safe from the Brink Ward", "bool", None),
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
TABS = ["Controls", "Sessions", "Spells", "Skills", "Packs", "Strategy", "Iron Purse", "Patience", "Warden", "Risk", "After hours", "Levels", "Sectors",
        "Triggers", "Alerts", "Robinhood", "Brain", "All settings"]

# settings that exist in config.json but that no code acts on yet (shown with a warning in the panel)
NOT_ENFORCED = ("daily_loss_limit.scope", "daily_loss_limit.on_hit", "leveraged_exit.price_band", "leveraged_exit.applies_to",
                "orderbook.use_for_exits", "orderbook.use_for_entries", "orderbook.window_pct",
                "orderbook.seller_heavy_entry", "rotation", "gadgets.build_rate", "gadgets.composition",
                "gadgets.trial.max_rule_breaks", "warden.strictness", "warden.veto_", "warden.review_tide_harvest",
                "warden.review_war_council_sells", "day_trading", "display", "web_game",
                "loss_review", "dividends", "starting_grounds", "exposure.mode",
                "notifications.reply_method", "notifications.ntfy_reply_topic", "notifications.pushover_user",
                "notifications.telegram_chat", "sizing.margin_borrow_limit",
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
    try:
        from dreadfox import skills
        if path in skills.backed_paths():                  # built-in skills switch these (Control -> Skills)
            return True
    except Exception:
        pass
    return (path.startswith("assets.") or path.startswith("brain.") or path.startswith("sessions.")
            or (path.startswith("slots.") and path.endswith(".capacity_by_level")))


def sector_groups(cfg: dict) -> list:
    """The Sectors page's layout (desktop and browser): one group per sector, its element, and every ticker that
    belongs to it (a ticker in two sectors, e.g. a gold miner that pays income, is listed under both)."""
    els = cfg.get("elements", {})
    groups = {}
    for t, a in cfg.get("assets", {}).items():
        for sec in (a.get("sectors") or ["Unclassified"]):
            groups.setdefault(sec, []).append(t)
    out = []
    for sec in sorted(groups):
        el = els.get(sec) or els.get(sec.split(" - ")[0]) or els.get("Unclassified", {"name": "Mundane", "icon": "·"})
        k = sec if sec in els else (sec.split(" - ")[0] if sec.split(" - ")[0] in els else "Unclassified")
        el = _skin.element({"elements": {k: el}}, k)   # the chosen skin's element name and icon
        syms = sorted(groups[sec])
        out.append({"sector": sec, "element": el.get("name"), "icon": el.get("icon") or "·",
                    "color": el.get("color"), "symbols": syms,
                    "trading": sum(1 for t in syms if cfg["assets"][t].get("enabled", True)),
                    "also": {t: [x for x in cfg["assets"][t]["sectors"] if x != sec] for t in syms
                             if len(cfg["assets"][t].get("sectors") or []) > 1}})
    return out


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
    if cfg.get("sessions") != old.get("sessions"):        # new times / days / sessions: book today again
        try:
            from dreadfox import schedule_today
            schedule_today.replan_soon()
        except Exception:
            pass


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


def apply_settings(old: dict, values: dict, assets: dict | None = None, slots: dict | None = None,
                   reviewed_all: bool = False, sessions: dict | None = None) -> dict:
    """The Control page's rules for saving (shared by the desktop app and the phone app). values: {path: (raw, kind)};
    assets: {TICKER: {enabled, leveraged, trades_24h ('yes'|'no'|'?'), item_type}} (the dividend flag follows
    Robinhood's data: dividends.sync_flags); slots: {slot: [caps]};
    sessions: the whole Sessions page ({name: {...}}, see sessions.py), when it was edited.
    Returns the new config; raises ValueError with a readable reason."""
    new = json.loads(json.dumps(old))
    if sessions is not None:
        from dreadfox import sessions as sess
        note = old.get("sessions", {}).get("_note")
        new["sessions"] = sess.validate({k: v for k, v in sessions.items() if not k.startswith("_")})
        if note:
            new["sessions"] = {"_note": note, **new["sessions"]}
    try:
        for path, (raw, kind) in values.items():
            if kind == "num":
                val = float(raw)
            elif kind == "int":
                val = int(float(raw))
            elif kind == "bool":
                val = raw if isinstance(raw, bool) else str(raw).lower() in ("1", "true", "on", "yes")
            elif kind == "json":
                val = json.loads(raw) if isinstance(raw, str) else raw
            elif kind == "time":
                datetime.strptime(raw, "%H:%M")
                val = raw
            else:
                val = raw
            set_path(new, path, val)
        for t, vs in (assets or {}).items():
            a = new["assets"][t]
            a["enabled"] = bool(vs["enabled"])
            a["item_type"] = vs["item_type"]
            a["leveraged"] = bool(vs["leveraged"]) and a["item_type"] not in ("stock", "dividend_stock")
            a["trades_24h"] = {"yes": True, "no": False, "?": None}[vs["trades_24h"]]
            if "dividend" in vs:                        # older pages; now set from Robinhood's dividend data
                a["dividend"] = bool(vs["dividend"])
            a["inverse"] = a["item_type"] == "hedge"
        for slot, vs in (slots or {}).items():
            new["slots"][slot]["capacity_by_level"] = [max(0, int(float(v))) for v in vs]
    except (ValueError, KeyError, TypeError, json.JSONDecodeError) as e:
        raise ValueError(f"Invalid value: {e}")
    if new["strategy"]["initial_stop_pct"] <= 0 or not 0 < new["exposure"]["max_total_invested_pct"] <= 1000:
        raise ValueError("Stop must be > 0 and the exposure ceiling 1–1000%")
    if new["iron_purse"]["activate_pct"] <= new["iron_purse"]["min_lock_pct"]:
        raise ValueError("The ratchet must wake above the smallest lock")
    for role in ("run", "chat", "warden"):
        b = new.get("brain", {}).get(role, {})
        if b.get("provider", "claude") != "claude" and str(b.get("model", "default")).strip() in ("", "default"):
            raise ValueError(f"Brain: pick a {b['provider']} model for "
                             f"{ {'run': 'trading runs', 'chat': 'chat', 'warden': 'the Warden'}[role]} (Load models)")
    if reviewed_all:
        new["_unconfirmed"] = []                       # saving the whole page = the user has reviewed every setting
    else:
        new["_unconfirmed"] = [x for x in new.get("_unconfirmed", []) if x not in values]
    return new


class VTabs(tk.Frame):
    """Vertical tab list (used inside the app, where 13 tabs don't fit across). Notebook-like API:
    add(frame, text=...), select(frame) / select() -> current id, tab(id, "text")."""

    def __init__(self, master, F):
        super().__init__(master, bg=BG)
        self.F = F
        self.side = tk.Frame(self, bg=PANEL)
        self.side.pack(side="left", fill="y")                # the tab list on the left (also in the web copy)
        self.btns, self.texts, self.cur = {}, {}, None

    def add(self, fr, text=""):
        from dreadfox.theme import NavItem
        S = getattr(self.F, "scale", 1.0) or 1.0
        b = NavItem(self.side, text, lambda f=fr: self.select(f), self.F(10), min(S, 2.5), ipady=4)
        b.pack(fill="x", pady=(1, 0))

        self.btns[str(fr)], self.texts[str(fr)] = b, text
        if self.cur is None:
            self.select(fr)

    def select(self, fr=None):
        if fr is None:
            return str(self.cur)
        if self.cur is not None:
            self.cur.pack_forget()
            self.btns[str(self.cur)].select(False)
        self.cur = fr
        fr.pack(side="left", fill="both", expand=True, padx=(8, 0))
        self.btns[str(fr)].select(True)

    def tab(self, tab_id, option):
        return self.texts.get(str(tab_id), "")


class ControlPanel:
    def __init__(self, master, F, open_tab=None, embed=False, app=None):
        """embed=True: build inside `master` (a page of the app) instead of a separate window.
        app: the desktop App, when there is one (enables the Interface settings)."""
        self.F = F
        self.app = app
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
        self._spells(self.frames["Spells"])                  # after FIELDS: a spell's switch reuses its field's
        self._skills(self.frames["Skills"])
        self._sessions(self.frames["Sessions"])
        self._brain(self.frames["Brain"])
        self._robinhood(self.frames["Robinhood"])
        self._packs(self.frames["Packs"])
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

    # ---------- sessions: when each loop runs ----------
    def _sessions(self, fr):
        from dreadfox import sessions as sess
        self.sess_fr = fr
        self.sess_model = {k: dict(v) for k, v in sess.normalize(self.cfg.get("sessions", {})).items()
                           if not k.startswith("_")}
        self.sess_vars = {}
        self._sessions_draw()

    def _sessions_collect(self):
        """The Sessions page as shown (unsaved edits included)."""
        for name, vs in self.sess_vars.items():
            m = self.sess_model.get(name)
            if m is None:
                continue
            for k, v in vs.items():
                m[k] = [d for d, dv in v.items() if dv.get()] if k == "days" else v.get()
        return self.sess_model

    def _sessions_draw(self):
        from dreadfox import sessions as sess
        fr = self.sess_fr
        for w in fr.winfo_children():
            w.destroy()
        self.sess_vars = {}
        wrap = tkfont.Font(font=self.F(9)).measure("0") * 110

        def note(parent, text, fg=MUTED, bg=BG):
            tk.Label(parent, text=text, bg=bg, fg=fg, font=self.F(9), justify="left", anchor="w",
                     wraplength=wrap).pack(anchor="w", padx=10, pady=(0, 4))
        note(fr, "When the Fox runs his loops. Scheduled sessions are booked every day at 00:05 MT (and again when you "
                 "Save here). Time: HH:MM Mountain, or minutes from the market's open/close (open-45, close+10: half days "
                 "shift with it). Repeat: run again every N minutes (15-240) until the until time, like the intraday "
                 "check; a repeat within 10 minutes of another session is left out, and one is skipped while another run "
                 "is still going. Runs on: market days only, the evening before a market day (like Sunday's overnight "
                 "session), or any day. May buy: whether the run may open new trades (managing exits is always allowed). "
                 "Focus: what the run is for; the Fox reads it at the start of the run.")
        for name, m in self.sess_model.items():
            box = tk.Frame(fr, bg=PANEL)
            box.pack(fill="x", padx=10, pady=4)
            head = tk.Frame(box, bg=PANEL)
            head.pack(fill="x", padx=8, pady=(6, 2))
            tk.Label(head, text=name, bg=PANEL, fg=GOLD, font=self.F(11, "bold")).pack(side="left")
            scheduled = sess.kind(name) == "scheduled"
            tag = ("built-in" if name in sess.BUILTIN else "yours") if scheduled else {
                "event": "triggered: the watcher wakes the Fox", "forge": "triggered: after the Warden's hunt",
                "manual": "triggered: Run trading loop"}[name]
            tk.Label(head, text=f"  {tag}", bg=PANEL, fg=MUTED, font=self.F(9)).pack(side="left")
            vs = {}
            if scheduled and name not in sess.BUILTIN:
                tk.Button(head, text="Delete", bg=BG, fg=WARN, font=self.F(9),
                          command=lambda n=name: self._session_delete(n)).pack(side="right")
            if scheduled:
                vs["enabled"] = tk.BooleanVar(value=bool(m["enabled"]))
                toggle(head, vs["enabled"], self.F).pack(side="right", padx=(10, 0))
                row = tk.Frame(box, bg=PANEL)
                row.pack(fill="x", padx=8, pady=2)
                tk.Label(row, text="Time", bg=PANEL, fg=TEXT, font=self.F(10), width=8, anchor="w").pack(side="left")
                vs["at"] = tk.StringVar(value=m["at"])
                tk.Entry(row, textvariable=vs["at"], width=10, bg=BG, fg=TEXT, insertbackground=TEXT,
                         font=self.F(10)).pack(side="left")
                tk.Label(row, text="Runs on", bg=PANEL, fg=TEXT, font=self.F(10)).pack(side="left", padx=(14, 4))
                vs["when"] = tk.StringVar(value=m["when"])
                ttk.Combobox(row, textvariable=vs["when"], values=sess.WHEN, state="readonly", width=22,
                             font=self.F(10)).pack(side="left")
                row = tk.Frame(box, bg=PANEL)
                row.pack(fill="x", padx=8, pady=2)
                tk.Label(row, text="Repeat", bg=PANEL, fg=TEXT, font=self.F(10), width=8, anchor="w").pack(side="left")
                tk.Label(row, text="every", bg=PANEL, fg=MUTED, font=self.F(9)).pack(side="left")
                vs["every"] = tk.StringVar(value=str(m.get("every") or 0))
                tk.Entry(row, textvariable=vs["every"], width=5, bg=BG, fg=TEXT, insertbackground=TEXT,
                         font=self.F(10)).pack(side="left", padx=4)
                tk.Label(row, text="min until", bg=PANEL, fg=MUTED, font=self.F(9)).pack(side="left")
                vs["until"] = tk.StringVar(value=m.get("until") or "close-60")
                tk.Entry(row, textvariable=vs["until"], width=10, bg=BG, fg=TEXT, insertbackground=TEXT,
                         font=self.F(10)).pack(side="left", padx=4)
                tk.Label(row, text="(0 = run once)", bg=PANEL, fg=MUTED, font=self.F(9)).pack(side="left")
                row = tk.Frame(box, bg=PANEL)
                row.pack(fill="x", padx=8, pady=2)
                tk.Label(row, text="Days", bg=PANEL, fg=TEXT, font=self.F(10), width=8, anchor="w").pack(side="left")
                vs["days"] = {}
                for d in sess.DAYS:
                    dv = tk.BooleanVar(value=d in m["days"])
                    vs["days"][d] = dv
                    b = tk.Button(row, text=d, width=4, relief="flat", font=self.F(9))

                    def paint(*_, b=b, dv=dv):
                        b.config(bg=GOLD if dv.get() else BG, fg=BG if dv.get() else MUTED,
                                 activebackground=GOLD if dv.get() else BG)
                    b.config(command=lambda dv=dv: dv.set(not dv.get()))
                    dv.trace_add("write", paint)
                    paint()
                    b.pack(side="left", padx=1)
                desc = tk.Label(box, text="", bg=PANEL, fg=MUTED, font=self.F(9), anchor="w")
                desc.pack(anchor="w", padx=8)

                def show(*_, desc=desc, vs=vs, nm=name):
                    try:
                        cur = {"at": vs["at"].get(), "when": vs["when"].get(),
                               "days": [d for d, dv in vs["days"].items() if dv.get()],
                               "every": vs["every"].get().strip() or "0", "until": vs["until"].get()}
                        cur = sess.validate_one(nm, cur)
                        desc.config(text="→ " + sess.describe(cur) + ("" if vs["enabled"].get() else "  (OFF)"), fg=MUTED)
                    except ValueError as e:
                        desc.config(text="⚠ " + str(e), fg=WARN)
                for v in (vs["at"], vs["when"], vs["enabled"], vs["every"], vs["until"], *vs["days"].values()):
                    v.trace_add("write", show)
                show()
            row = tk.Frame(box, bg=PANEL)
            row.pack(fill="x", padx=8, pady=2)
            tk.Label(row, text="May buy", bg=PANEL, fg=TEXT, font=self.F(10), width=8, anchor="w").pack(side="left")
            vs["entries"] = tk.BooleanVar(value=bool(m["entries"]))
            toggle(row, vs["entries"], self.F).pack(side="left")
            row = tk.Frame(box, bg=PANEL)
            row.pack(fill="x", padx=8, pady=(2, 8))
            tk.Label(row, text="Focus", bg=PANEL, fg=TEXT, font=self.F(10), width=8, anchor="w").pack(side="left")
            vs["focus"] = tk.StringVar(value=m["focus"])
            tk.Entry(row, textvariable=vs["focus"], bg=BG, fg=TEXT, insertbackground=TEXT,
                     font=self.F(10)).pack(side="left", fill="x", expand=True)
            self.sess_vars[name] = vs
        add = tk.Frame(fr, bg=BG)
        add.pack(fill="x", padx=10, pady=(10, 12))
        tk.Label(add, text="Add a session:", bg=BG, fg=GOLD, font=self.F(10, "bold")).pack(side="left")
        nm = tk.StringVar()
        tk.Entry(add, textvariable=nm, width=18, bg=PANEL, fg=TEXT, insertbackground=TEXT,
                 font=self.F(10)).pack(side="left", padx=6)
        tk.Button(add, text="+ Add", bg=GOLD, fg=BG, font=self.F(10, "bold"),
                  command=lambda: self._session_add(nm.get())).pack(side="left")
        tk.Label(add, text="  name: lowercase letters/digits (e.g. lunch, midday2)", bg=BG, fg=MUTED,
                 font=self.F(9)).pack(side="left")

    def _session_add(self, name):
        from dreadfox import sessions as sess
        name = name.strip().lower()
        self._sessions_collect()
        if name in self.sess_model or name in sess.RESERVED:
            messagebox.showerror("Add a session", f"'{name}' is already taken.", parent=self.top)
            return
        if not sess.NAME_RE.match(name):
            messagebox.showerror("Add a session", "Use 2-20 lowercase letters or digits, starting with a letter.",
                                 parent=self.top)
            return
        self.sess_model[name] = sess.normalize({name: {"entries": False, "at": "12:00", "focus": ""}})[name]
        self._sessions_draw()
        self._say(f"Session '{name}' added: set its time and focus, then Save.")

    def _session_delete(self, name):
        if not messagebox.askyesno("Delete session", f"Delete the '{name}' session? (takes effect when you Save)",
                                   parent=self.top):
            return
        self._sessions_collect()
        self.sess_model.pop(name, None)
        self._sessions_draw()

    # ---------- spells: the hard-coded powers, each with its real switch ----------
    def _spells(self, fr):
        from dreadfox import spells
        wrap = tkfont.Font(font=self.F(9)).measure("0") * 100
        tk.Label(fr, text="Spells are code that acts by itself: the broker's guards and the watcher refuse, place or move orders whatever the Fox decides, on every order path (his own orders, virtual trailing orders, enchanted items). When you tell him to in chat, the Fox switches them, tunes their numbers and casts any kind of custom spell you describe: a guard (refuse or cap orders, optionally only while conditions hold) an action (sell, trailing stop, raise the stop, buy or alert on your holdings or watchlist when its conditions hold) or a script (a Python tool he writes that calls outside APIs in a sandbox, reaching only the hosts you approved, and shares facts such as the next ex-dividend date with Tide Harvest and the other spells; your API keys go in ~/.config/dreadfox/spell_secrets.json). Each one waits for your Yes in the chat, which shows a script's full code; an approved script reads your account live and trades as its design allows (the hours and daily order limit you approved); every order an action or script spell places still passes every guard and the Oath. Code that only gives the Fox numbers to weigh is a skill (Skills tab). Saved with Save.",
                 bg=BG, fg=MUTED, font=self.F(9), justify="left", wraplength=wrap).pack(anchor="w", padx=10, pady=(10, 4))
        kind = None
        for sp in spells.listing(self.cfg):
            if sp["kind"] != kind:
                kind = sp["kind"]
                tk.Label(fr, text=f"— {spells.KINDS[kind]} —", bg=BG, fg=GOLD,
                         font=self.F(10, "bold")).pack(anchor="w", padx=10, pady=(10, 2))
            box = tk.Frame(fr, bg=PANEL)
            box.pack(fill="x", padx=10, pady=3)
            head = tk.Frame(box, bg=PANEL)
            head.pack(fill="x", padx=8, pady=(6, 0))
            tk.Label(head, text=f"{sp['icon']}  {sp['name']}", bg=PANEL, fg=TEXT,
                     font=self.F(11, "bold")).pack(side="left")
            v = self.vars.get(sp["path"], (None,))[0]
            if v is None:                                # not on another tab: this tab owns the setting
                v = tk.BooleanVar(value=sp["on"])
                self.vars[sp["path"]] = (v, "bool")
            toggle(head, v, self.F).pack(side="right")
            tk.Label(box, text=sp["desc"], bg=PANEL, fg=TEXT, font=self.F(9), justify="left", anchor="w",
                     wraplength=wrap).pack(anchor="w", padx=8)
            tk.Label(box, text=f"enforced by: {sp['enforced_by']}  ·  setting {sp['path']}", bg=PANEL, fg=MUTED,
                     font=self.F(8), justify="left", anchor="w", wraplength=wrap).pack(anchor="w", padx=8, pady=(0, 6))
        self.sug_fr = tk.Frame(fr, bg=BG)
        self.sug_fr.pack(fill="x")
        self._spell_sug_draw()

    def _spell_sug_draw(self):
        """Spells the Fox suggested: the user approves (to build) or rejects; nothing is a spell before code."""
        from dreadfox import spells
        fr = self.sug_fr
        for w in fr.winfo_children():
            w.destroy()
        wrap = tkfont.Font(font=self.F(9)).measure("0") * 100
        tk.Label(fr, text="— Suggested spells —", bg=BG, fg=GOLD, font=self.F(10, "bold")).pack(anchor="w", padx=10,
                                                                                              pady=(14, 2))
        tk.Label(fr, text="When the Fox finds a pattern in his memory that code should handle by itself, or you ask for something custom spells can't express, he suggests a spell here. Nothing is saved as a spell until you review it. Approve puts it on the to-build list: it becomes real (with its own switch above) once it is built in code. Buttons here act at once.",
                 bg=BG, fg=MUTED, font=self.F(9), justify="left", wraplength=wrap).pack(anchor="w", padx=10, pady=(0, 4))
        rows = spells.suggestions()
        if not rows:
            tk.Label(fr, text="No suggestions yet. Ask the Fox in chat for a spell, or he will suggest one when his "
                              "memory shows a pattern that needs code.", bg=BG, fg=MUTED,
                     font=self.F(10)).pack(anchor="w", padx=10, pady=6)

        def act(sid, what):
            try:
                spells.review(sid, what)
            except (ValueError, KeyError) as e:
                messagebox.showerror("Spells", str(e), parent=self.top)
            self._spell_sug_draw()
        labels = {"waiting": (WARN, "waiting for your review"), "approved": (GOOD, "approved: waiting to be built in code"),
                  "built": (GOOD, "built"), "rejected": (MUTED, "rejected")}
        for x in rows:
            col, label = labels.get(x["status"], (MUTED, x["status"]))
            box = tk.Frame(fr, bg=PANEL, highlightthickness=1,
                           highlightbackground=col if x["status"] == "waiting" else PANEL)
            box.pack(fill="x", padx=10, pady=4)
            head = tk.Frame(box, bg=PANEL)
            head.pack(fill="x", padx=8, pady=(6, 2))
            tk.Label(head, text=f"✨ {x['name']}", bg=PANEL, fg=GOLD, font=self.F(11, "bold")).pack(side="left")
            tk.Label(head, text=f"  {x['id']} · {spells.KINDS.get(x['kind'], x['kind'])} · {label}"
                                + (f" ({x['spell']})" if x.get("spell") else ""),
                     bg=PANEL, fg=col, font=self.F(9)).pack(side="left")
            btn = lambda t, cmd, bg=BG, fg=TEXT: tk.Button(head, text=t, command=cmd, bg=bg, fg=fg, font=self.F(9))
            if x["status"] == "waiting":
                btn("Reject", lambda i=x["id"]: act(i, "reject"), fg=WARN).pack(side="right", padx=2)
                btn("Approve", lambda i=x["id"]: act(i, "approve"), bg=GOOD, fg=BG).pack(side="right", padx=2)
            else:
                btn("Remove", lambda i=x["id"], n=x["name"]: messagebox.askyesno(
                    "Remove", f"Remove '{n}' from the list?", parent=self.top) and act(i, "delete"),
                    fg=WARN).pack(side="right", padx=2)
            lines = [f"When: {x['when']}", f"Does: {x['does']}"] + ([f"Applies to: {x['applies_to']}"]
                                                                   if x.get("applies_to") else [])
            for line in lines:
                tk.Label(box, text=line, bg=PANEL, fg=TEXT, font=self.F(9), justify="left", anchor="w",
                         wraplength=wrap - 20).pack(anchor="w", padx=8)
            src = (f"from the Fox's memory: {', '.join(x.get('evidence', []))}" if x.get("source") == "memory"
                   else f"from your words: “{x.get('user_words', '')}”")
            extra = (f"\nsuggested switch: {x['switch']}" if x.get("switch") else "") + \
                    (f"\nwhy: {x['why']}" if x.get("why") else "")
            tk.Label(box, text=src + extra, bg=PANEL, fg=MUTED, font=self.F(9), justify="left", anchor="w",
                     wraplength=wrap).pack(anchor="w", padx=8, pady=(4, 6))

    # ---------- skills: layers on the Fox's prompt, confirmed by the user ----------
    def _skills(self, fr):
        self.skills_fr = fr
        self._skills_draw()

    def _skills_draw(self):
        from dreadfox import skills
        fr = self.skills_fr
        for w in fr.winfo_children():
            w.destroy()
        wrap = tkfont.Font(font=self.F(9)).measure("0") * 100
        tk.Label(fr, text="Skills are layers of instructions on the Fox's prompt before every trading loop and chat "
                          "reply, highest rank first (a higher skill wins; inside a skill rules beat directions beat "
                          "augmentations). They never block an order by themselves: spells do that. The Fox proposes "
                          "them from patterns in his memory; a proposal does nothing until you Confirm it. When you "
                          "tell him to in chat, he creates, edits and switches skills himself, at once (your words are "
                          "checked against your messages). Buttons here act at once (no Save needed).",
                 bg=BG, fg=MUTED, font=self.F(9), justify="left", wraplength=wrap).pack(anchor="w", padx=10, pady=(10, 4))
        rows = skills.ranked()
        if not rows:
            tk.Label(fr, text="No skills yet. Describe one to the Fox in chat, or ask him to look for patterns in his "
                              "memory.", bg=BG, fg=MUTED, font=self.F(10)).pack(anchor="w", padx=10, pady=8)

        def act(fn, *a):
            try:
                fn(*a)
            except (ValueError, KeyError) as e:
                messagebox.showerror("Skills", str(e), parent=self.top)
            self._skills_draw()
        for sk in rows:
            st = sk["status"]
            col = {"active": GOOD, "off": MUTED, "proposed": WARN}[st]
            box = tk.Frame(fr, bg=PANEL, highlightthickness=1, highlightbackground=col if st == "proposed" else PANEL)
            box.pack(fill="x", padx=10, pady=4)
            head = tk.Frame(box, bg=PANEL)
            head.pack(fill="x", padx=8, pady=(6, 2))
            rank = f"#{sk['rank']}  " if st != "proposed" else ""
            tk.Label(head, text=f"{rank}{sk['name']}", bg=PANEL, fg=GOLD, font=self.F(11, "bold")).pack(side="left")
            tk.Label(head, text=f"  {sk['id']} · {'waiting for your Confirm' if st == 'proposed' else st}"
                                + (f" · changes {sk['revises']}" if sk.get("revises") else "")
                                + (" · built-in: code computes its numbers" if sk.get("builtin") else ""),
                     bg=PANEL, fg=col, font=self.F(9)).pack(side="left")
            btn = lambda t, cmd, bg=BG, fg=TEXT: tk.Button(head, text=t, command=cmd, bg=bg, fg=fg, font=self.F(9))
            if st == "proposed":
                btn("Reject", lambda i=sk["id"]: act(skills.reject, i), fg=WARN).pack(side="right", padx=2)
                btn("Confirm", lambda i=sk["id"]: act(skills.confirm, i), bg=GOOD, fg=BG).pack(side="right", padx=2)
            else:
                if not sk.get("builtin"):
                    btn("Delete", lambda i=sk["id"], n=sk["name"]: messagebox.askyesno(
                        "Delete skill", f"Delete the skill '{n}'?", parent=self.top) and act(skills.delete, i),
                        fg=WARN).pack(side="right", padx=2)
                btn("▼", lambda i=sk["id"]: act(skills.move, i, 1)).pack(side="right", padx=1)
                btn("▲", lambda i=sk["id"]: act(skills.move, i, -1)).pack(side="right", padx=1)
                btn("Turn off" if st == "active" else "Turn on",
                    lambda i=sk["id"], on=st != "active": act(skills.switch, i, on)).pack(side="right", padx=4)
            sc = sk.get("scope", {})
            scope = "; ".join(", ".join(sc[k]) for k in ("tickers", "sectors", "sessions") if sc.get(k)) or "everywhere"
            tk.Label(box, text=f"applies to: {scope}", bg=PANEL, fg=MUTED, font=self.F(9)).pack(anchor="w", padx=8)
            for k, label in skills.LAYERS:
                if sk.get(k):
                    tk.Label(box, text=label, bg=PANEL, fg=TEXT, font=self.F(9, "bold")).pack(anchor="w", padx=8,
                                                                                              pady=(4, 0))
                    for line in sk[k]:
                        tk.Label(box, text="• " + line, bg=PANEL, fg=TEXT, font=self.F(9), justify="left",
                                 anchor="w", wraplength=wrap - 40).pack(anchor="w", padx=20)
            src = (f"from the Fox's memory: {', '.join(sk.get('evidence', []))}" if sk.get("source") == "memory"
                   else f"you defined it: “{sk.get('user_words', '')}”")
            tk.Label(box, text=src + (f"\nwhy: {sk['why']}" if sk.get("why") else ""), bg=PANEL, fg=MUTED,
                     font=self.F(9), justify="left", anchor="w", wraplength=wrap).pack(anchor="w", padx=8, pady=(4, 6))

    # ---------- Robinhood: the broker link ----------
    def _packs(self, fr):
        """Share spells, skills and enchanted items (dreadfox.pack): export yours, import someone's (all arrive OFF).
        The same as Control → Packs in the browser app."""
        from dreadfox import pack
        wrap = tkfont.Font(font=self.F(9)).measure("0") * 100

        def note(text, fg=MUTED):
            tk.Label(fr, text=text, bg=BG, fg=fg, font=self.F(9), justify="left", wraplength=wrap).pack(
                anchor="w", padx=10, pady=(0, 4))
        tk.Label(fr, text="— Packs: share spells, skills and enchanted items —", bg=BG, fg=GOLD,
                 font=self.F(10, "bold")).pack(anchor="w", padx=10, pady=(10, 2))
        note("A pack holds your custom spells, your skills, your crowned and ON enchanted items (with their backtests) "
             "and the tickers and inverse pairs they use. Never your logins, account numbers, trades, memory, chat or "
             "standing orders. Importing adds only what this install doesn't have yet and never changes what it has. "
             "Everything arrives switched OFF: spells off, skills off, items crowned but off, tickers with trading "
             "off. Nothing trades until you switch it on (Spells, Skills, Inventory, Sectors).")
        out = tk.Label(fr, text="", bg=BG, fg=TEXT, font=self.F(9), justify="left", anchor="w", wraplength=wrap)

        def show(title, r):
            if "added" in r:
                a = r["added"]
                txt = (f"{title}: added {len(a['spells'])} spell(s), {len(a['skills'])} skill(s), {len(a['items'])} "
                       f"item(s), {len(a['tickers'])} ticker(s), {len(a['pairs'])} pair(s), all switched off"
                       + (f"; already here: {sum(len(v) for v in r['skipped'].values())}" if any(r["skipped"].values())
                          else ""))
            else:
                txt = (f"{title}: {r['path']}\n{len(r['spells'])} spell(s), {len(r['skills'])} skill(s), "
                       f"{len(r['items'])} item(s), {len(r['tickers'])} ticker(s), {len(r['pairs'])} pair(s)")
            out.config(text=txt, fg=TEXT)

        def run(title, fn):
            out.config(text=f"{title}…", fg=MUTED)

            def work():
                try:
                    r = fn()
                    self.top.after(0, lambda: show(title, r))
                except Exception as e:
                    msg = f"{title} failed: {e}"
                    self.top.after(0, lambda: out.config(text=msg, fg=WARN))
            threading.Thread(target=work, daemon=True).start()
        row = tk.Frame(fr, bg=BG)
        row.pack(fill="x", padx=10, pady=(6, 2))
        tk.Label(row, text="Import from", bg=BG, fg=TEXT, font=self.F(10)).pack(side="left")
        src = tk.StringVar(value=pack.RELEASE_URL)
        tk.Entry(row, textvariable=src, bg=PANEL, fg=TEXT, insertbackground=TEXT,
                 font=self.F(9)).pack(side="left", fill="x", expand=True, padx=6)
        tk.Button(row, text="Import", bg=GOLD, fg=BG, font=self.F(10, "bold"),
                  command=lambda: messagebox.askyesno(
                      "Import a pack", "Add this pack's spells, skills, items and tickers to this install? Everything "
                      "arrives switched OFF, and nothing you already have is changed.", parent=self.top)
                  and run("Import", lambda: pack.import_(src.get()))).pack(side="left")
        note("A file path or a link. The link already filled in is the owner's published pack (GitHub Release).")
        row = tk.Frame(fr, bg=BG)
        row.pack(fill="x", padx=10, pady=(8, 2))
        tk.Button(row, text="Export my pack", bg=PANEL, fg=TEXT, font=self.F(10),
                  command=lambda: run("Exported", pack.export)).pack(side="left")
        tk.Label(row, text=f"  writes {pack.DEFAULT_OUT}", bg=BG, fg=MUTED, font=self.F(9)).pack(side="left")
        out.pack(anchor="w", padx=10, pady=(8, 10))

    def _robinhood(self, fr):
        """Log the broker in (Robinhood email + password, then a texted/emailed code or an app approval) or out.
        The same as Control → Robinhood in the browser app (both use dreadfox.rh_link)."""
        from dreadfox import rh_link

        def head(text):
            tk.Label(fr, text=f"— {text} —", bg=BG, fg=GOLD, font=self.F(10, "bold")).pack(anchor="w", padx=10,
                                                                                         pady=(10, 2))

        def note(text, parent=fr, fg=MUTED):
            tk.Label(parent, text=text, bg=parent["bg"], fg=fg, font=self.F(9), justify="left",
                     wraplength=tkfont.Font(font=self.F(9)).measure("0") * 100).pack(anchor="w", padx=10, pady=(0, 4))

        head("Robinhood broker link")
        note("The Fox and his loops trade through this login. Log in with your Robinhood email and password; "
             "Robinhood then texts or emails you a code, or asks you to approve the login in its app. Once it "
             "accepts, the session and your login are saved privately on this PC so the loops can renew the session "
             "by themselves. Log out unlinks the broker: nothing trades until you log in again.")
        card = tk.Frame(fr, bg=PANEL)
        card.pack(fill="x", padx=10, pady=(2, 6))
        lines = {}
        for k in ("status", "email", "method", "session", "last"):
            lines[k] = tk.Label(card, text="checking…" if k == "status" else "", bg=PANEL, fg=TEXT, font=self.F(10),
                                anchor="w", justify="left")
            lines[k].pack(anchor="w", padx=8, pady=(4 if k == "status" else 0, 0))
        btns = tk.Frame(card, bg=PANEL)
        btns.pack(anchor="w", padx=8, pady=(4, 8))

        head("Log in")
        form = tk.Frame(fr, bg=BG)
        form.pack(fill="x", padx=10)
        email, pw, code = tk.StringVar(), tk.StringVar(), tk.StringVar()
        for label, v, show in (("Robinhood email", email, ""), ("Password", pw, "•")):
            r = tk.Frame(form, bg=BG)
            r.pack(fill="x", pady=2)
            tk.Label(r, text=label, bg=BG, fg=TEXT, font=self.F(10), width=18, anchor="w").pack(side="left")
            tk.Entry(r, textvariable=v, show=show, font=self.F(10), width=40, bg=PANEL, fg=TEXT,
                     insertbackground=TEXT, relief="flat").pack(side="left")
        go = tk.Frame(form, bg=BG)
        go.pack(fill="x", pady=(4, 2))
        msg = tk.Label(fr, text="", bg=BG, fg=MUTED, font=self.F(10), anchor="w", justify="left")
        msg.pack(anchor="w", padx=10, pady=(4, 2))
        codebox = tk.Frame(fr, bg=BG)                         # shown only while Robinhood waits for a code
        tk.Label(codebox, text="Verification code", bg=BG, fg=TEXT, font=self.F(10), width=18,
                 anchor="w").pack(side="left")
        tk.Entry(codebox, textvariable=code, font=self.F(10), width=14, bg=PANEL, fg=TEXT, insertbackground=TEXT,
                 relief="flat").pack(side="left")
        job = {"id": None}

        def in_background(fn, done):
            """Run fn off the window thread; the window polls for the result (no Tk calls from the thread)."""
            box = {}

            def run():
                try:
                    box["v"] = fn()
                except Exception as e:
                    box["v"] = e
            threading.Thread(target=run, daemon=True).start()

            def wait():
                if "v" in box:
                    done(box["v"])
                elif fr.winfo_exists():
                    fr.after(150, wait)
            fr.after(150, wait)

        def draw(i):
            if not card.winfo_exists():
                return
            if isinstance(i, Exception):
                lines["status"].config(text=f"⚠ could not check: {i}", fg=WARN)
                return
            col = {"connected": GOOD, "offline": WARN}.get(i.get("status"), "#e0524a")
            word = {"connected": "● Linked: the session is accepted", "offline": "● Offline: no network to check",
                    "needs_login": "● Not linked: log in below"}.get(i.get("status"), "● unknown")
            lines["status"].config(text=word + (f" ({i['detail']})" if i.get("detail") else ""), fg=col)
            lines["email"].config(text="Saved login: " + (f"{i['email']} (password saved)" if i.get("email")
                                                           and i.get("password_saved") else "none"))
            lines["method"].config(text="Verification: " + i["method"])
            lines["session"].config(text="Saved session: " + (f"since {str(i['session_since'])[:16].replace('T', ' ')}"
                                                              if i.get("session_saved") else "none"))
            last = i.get("last") or {}
            lines["last"].config(text=(f"Last change: {last.get('status')} by {last.get('by')} "
                                       f"{str(last.get('ts', ''))[:16].replace('T', ' ')}"
                                       + (f" ({last['detail']})" if last.get("detail") else "")) if last else "",
                                 fg=MUTED)
            for w in btns.winfo_children():
                w.destroy()
            tk.Button(btns, text="Check now", font=self.F(9), bg=BG, fg=TEXT, command=refresh).pack(side="left",
                                                                                                padx=(0, 6))
            if i.get("email") and i.get("password_saved"):
                tk.Button(btns, text="Reconnect with the saved login", font=self.F(9), bg=BG, fg=TEXT,
                          command=lambda: start(saved=True)).pack(side="left", padx=(0, 6))
            if i.get("session_saved") or i.get("email"):
                tk.Button(btns, text="Log out", font=self.F(9), bg=BG, fg=WARN, command=logout).pack(side="left")

        def refresh():
            lines["status"].config(text="checking…", fg=MUTED)
            in_background(rh_link.info, draw)

        def show_job(r):
            if isinstance(r, Exception):
                msg.config(text=str(r), fg=WARN)
                return
            col = {"done": GOOD, "failed": WARN, "unknown": WARN}.get(r["state"], TEXT)
            msg.config(text=r["message"], fg=col)
            if r["state"] == "code":
                codebox.pack(anchor="w", padx=10, pady=(0, 6), after=msg)
            else:
                codebox.pack_forget()
            if r["state"] in ("starting", "code", "approve"):
                fr.after(1500, poll)
            else:
                job["id"] = None
                pw.set("")                                    # never keep the password on screen
                refresh()
                if self.app is not None and hasattr(self.app, "_rh_check"):
                    self.app._rh_check()                      # the sidebar light follows at once

        def poll():
            if job["id"] and fr.winfo_exists():
                in_background(lambda: rh_link.login_poll(job["id"]), show_job)

        def start(saved=False):
            e, p_ = ("", "") if saved else (email.get().strip(), pw.get())
            if not saved and not (e and p_):
                msg.config(text="Enter your Robinhood email and password.", fg=WARN)
                return
            msg.config(text="Logging in to Robinhood…", fg=TEXT)

            def started(r):
                if not isinstance(r, Exception):
                    job["id"] = r["id"]
                show_job(r)
            in_background(lambda: rh_link.login_start(e, p_, by="desktop app"), started)

        def send_code():
            if not job["id"] or not code.get().strip():
                return
            c = code.get()
            code.set("")
            in_background(lambda: rh_link.login_code(job["id"], c), show_job)

        def logout():
            if not messagebox.askyesno("Robinhood", "Log out of Robinhood?\n\nThis unlinks the broker: the session is "
                                       "ended at Robinhood and your saved email and password are forgotten. Nothing "
                                       "trades until you log in again.", parent=self.top):
                return
            in_background(lambda: rh_link.logout(by="desktop app"),
                          lambda r: (msg.config(text=("Logged out." if not isinstance(r, Exception) else str(r)),
                                                fg=TEXT if not isinstance(r, Exception) else WARN), refresh()))

        tk.Button(go, text="Log in", font=self.F(10, "bold"), bg=GOLD, fg=BG, command=start).pack(side="left")
        tk.Button(codebox, text="Submit code", font=self.F(9), bg=BG, fg=TEXT, command=send_code).pack(side="left",
                                                                                                    padx=6)
        note("Your password is sent only to Robinhood's login and saved in a file only you can read "
             "(~/.config/rh_individual/credentials.env). It is never shown again. An authenticator-app key in that "
             "file, if you set one up, fills in codes by itself.")
        self.rh_refresh = refresh
        refresh()

    # ---------- brain: which model answers ----------
    def _claude_accounts(self, fr, var, note):
        """Which Claude account pays for the brains: main (your usual login) or backup, with Log in / Log out."""
        from dreadfox import brain
        tk.Label(fr, text="— Claude account (whose usage the brains use) —", bg=BG, fg=GOLD,
                 font=self.F(10, "bold")).pack(anchor="w", padx=10, pady=(10, 2))
        note("Main = your usual Claude login (shared with your own Claude Code on this PC). Backup = a second Claude "
             "account signed in only for the Fox. Switching takes effect from the next run or chat reply. Connect the "
             "Robinhood connector in the backup account's claude.ai settings too, or the trading loops' portfolio "
             "steps fail while it is in use.")
        box = tk.Frame(fr, bg=BG)
        box.pack(fill="x", padx=10)
        rows = {}
        for name, label in brain.ACCOUNTS.items():
            r = tk.Frame(box, bg=PANEL)
            r.pack(fill="x", pady=2)
            tk.Label(r, text=label, bg=PANEL, fg=TEXT, font=self.F(10, "bold"), anchor="w").pack(anchor="w", padx=8,
                                                                                               pady=(4, 0))
            st = tk.Label(r, text="checking…", bg=PANEL, fg=MUTED, font=self.F(9), anchor="w")
            st.pack(anchor="w", padx=8)
            btns = tk.Frame(r, bg=PANEL)
            btns.pack(anchor="w", padx=8, pady=(2, 6))
            rows[name] = (st, btns)

        def in_background(fn, done):
            """Run fn off the window thread; the window polls for the result (no Tk calls from the thread)."""
            box_ = {}
            threading.Thread(target=lambda: box_.update(v=fn()), daemon=True).start()

            def check():
                if "v" in box_:
                    done(box_["v"])
                elif fr.winfo_exists():
                    fr.after(150, check)
            fr.after(150, check)

        def refresh():
            in_background(lambda: ({n: brain.account_status(n) for n in brain.ACCOUNTS}, brain.account_state()),
                          lambda v: draw(*v))

        def draw(info, active):
            for name, (st, btns) in rows.items():
                if not st.winfo_exists():
                    return
                i = info[name]
                on = active["active"] == name
                txt = (f"signed in as {i.get('email')} ({i.get('plan') or i.get('method')})" if i.get("logged_in")
                       else "not signed in")
                if on:
                    txt = "● IN USE · " + txt + (f" · switched {active.get('by', 'user')} {str(active.get('at', ''))[:16]}"
                                                 if active.get("at") else "")
                st.config(text=txt, fg=GOOD if on and i.get("logged_in") else (WARN if on else MUTED))
                for w in btns.winfo_children():
                    w.destroy()
                if not on:
                    tk.Button(btns, text="Use this account", font=self.F(9), bg=GOLD, fg=BG,
                              state="normal" if i.get("logged_in") else "disabled",
                              command=lambda n=name: use(n)).pack(side="left", padx=(0, 6))
                tk.Button(btns, text="Log in…" if not i.get("logged_in") else "Log in again…", font=self.F(9),
                          bg=BG, fg=TEXT, command=lambda n=name: login(n)).pack(side="left", padx=(0, 6))
                if i.get("logged_in"):
                    tk.Button(btns, text="Log out", font=self.F(9), bg=BG, fg=WARN,
                              command=lambda n=name: logout(n)).pack(side="left")

        def use(name):
            brain.set_account(name, by="user", why="switched in Control → Brain")
            refresh()

        def logout(name):
            from tkinter import messagebox
            extra = ("\n\nThis is your usual Claude login: it also logs out your own Claude Code on this PC."
                     if name == "main" else "")
            if not messagebox.askyesno("Log out", f"Log out of the {name} Claude account?" + extra, parent=self.top):
                return
            try:
                brain.logout(name)
            except Exception as e:
                messagebox.showerror("Log out", str(e), parent=self.top)
            refresh()

        def login(name):
            import webbrowser
            w = tk.Toplevel(self.top, bg=BG)
            w.title(f"Sign in: {name} Claude account")
            msg = tk.Label(w, text="Starting Claude's sign-in…", bg=BG, fg=TEXT, font=self.F(10), justify="left",
                           wraplength=560)
            msg.pack(anchor="w", padx=12, pady=(12, 4))
            url = tk.Entry(w, font=self.F(9), width=70, bg=PANEL, fg=TEXT, relief="flat")
            url.pack(fill="x", padx=12)
            bar = tk.Frame(w, bg=BG)
            bar.pack(fill="x", padx=12, pady=6)
            tk.Button(bar, text="Open the link", font=self.F(9), bg=GOLD, fg=BG,
                      command=lambda: url.get() and webbrowser.open(url.get())).pack(side="left")
            tk.Label(w, text="If Claude shows you a code instead of finishing by itself, paste it here:", bg=BG,
                     fg=MUTED, font=self.F(9)).pack(anchor="w", padx=12)
            code = tk.Entry(w, font=self.F(10), width=50, bg=PANEL, fg=TEXT, relief="flat")
            code.pack(fill="x", padx=12, pady=(2, 4))
            state = {"id": None}

            def send():
                if state["id"] and code.get().strip():
                    try:
                        brain.login_code(state["id"], code.get())
                        msg.config(text="Code sent; finishing…", fg=TEXT)
                    except Exception as e:
                        msg.config(text=str(e), fg=WARN)
            tk.Button(w, text="Submit code", font=self.F(9), bg=BG, fg=TEXT, command=send).pack(anchor="w", padx=12,
                                                                                               pady=(0, 12))

            def poll():
                if not w.winfo_exists() or not state["id"]:
                    return
                r = brain.login_poll(state["id"])
                if r["state"] == "done":
                    msg.config(text=f"Signed in to the {name} account. You can close this window.", fg=GOOD)
                    refresh()
                    return
                if r["state"] in ("failed", "timed out"):
                    msg.config(text=f"Sign-in {r['state']}: {r.get('last_line', '')}", fg=WARN)
                    return
                w.after(1000, poll)

            def started(r):
                state["id"] = r["id"]
                url.delete(0, "end")
                url.insert(0, r.get("url") or "")
                msg.config(text="Your browser should open Claude's sign-in page. Sign in with the "
                                f"{name} account (choose the right one if several are signed in). If it didn't open, "
                                "use the button or copy the link.", fg=TEXT)
                poll()

            def work():
                try:
                    return brain.login_start(name, open_browser=True)
                except Exception as e:
                    return e

            def got(r):
                if not w.winfo_exists():
                    return
                if isinstance(r, Exception):
                    msg.config(text=f"Could not start the sign-in: {r}", fg=WARN)
                else:
                    started(r)
            in_background(work, got)

        b = brain.cfg()
        auto = var("brain.claude_account.auto_switch", b["claude_account"].get("auto_switch"), "bool")
        row = self._row(fr, "Switch to the backup account automatically when the main one is out of usage", False)
        toggle(row, auto, self.F).pack(side="left")
        note("When on: a run that fails because the main account's usage ran out retries at once on the backup "
             "(if it is signed in); the main account is re-checked every 30 minutes and taken back when it answers. "
             "Only after both accounts fail do jobs fall back to their local backup model.")
        refresh()

    def _brain(self, fr):
        from dreadfox import brain
        b = brain.cfg()

        def note(text, fg=MUTED):
            tk.Label(fr, text=text, bg=BG, fg=fg, font=self.F(9), justify="left",
                     wraplength=tkfont.Font(font=self.F(9)).measure("0") * 100).pack(anchor="w", padx=10, pady=(0, 4))

        def var(path, val, kind="text"):
            v = tk.BooleanVar(value=bool(val)) if kind == "bool" else tk.StringVar(value=str(val))
            self.vars[path] = (v, kind)
            return v

        def current():
            """The brain settings as shown (unsaved edits included)."""
            out = brain.cfg()
            for path, (v, _) in self.vars.items():
                if path.startswith("brain."):
                    parts = path.split(".")[1:]
                    d = out
                    for k in parts[:-1]:
                        d = d.setdefault(k, {})
                    d[parts[-1]] = v.get()
            return out

        note("Claude Code stays the harness (tools, guards, timeouts); this picks the model behind it. "
             "Aliases (fable, opus, sonnet, haiku) always mean the newest of that family; 'default' = Claude "
             "Code's own choice. Smaller models and lower effort use fewer tokens. Takes effect from the next "
             "run or chat reply after Save; the logs show which brain answered.")
        st = brain.claude_status()
        if st.get("down"):
            note("⚠ Claude is marked UNAVAILABLE since " + str(st.get("since", ""))[:16] + " (" + st.get("reason", "")[:90]
                 + "): jobs with a backup model use it; re-checked every 10 minutes when a job starts.", WARN)
        self._claude_accounts(fr, var, note)
        lv = {}
        for role, title in brain.ALL_ROLES.items():
            c = b[role]
            if role in brain.PETS and role == next(iter(brain.PETS)):
                tk.Label(fr, text="Pets think on their own model (no tools, they never trade). "
                                  "A light model (haiku, low effort) keeps their token use small.",
                         bg=BG, fg=MUTED, font=self.F(9)).pack(anchor="w", padx=10, pady=(14, 0))
            tk.Label(fr, text=f"— {title} —", bg=BG, fg=GOLD, font=self.F(10, "bold")).pack(anchor="w", padx=10, pady=(10, 2))
            prov = var(f"brain.{role}.provider", c["provider"])
            row = self._row(fr, "Provider", False)
            ttk.Combobox(row, textvariable=prov, values=brain.PROVIDERS, state="readonly", width=12,
                         font=self.F(10)).pack(side="left")
            model = var(f"brain.{role}.model", c["model"])
            row = self._row(fr, "Model", False)
            mc = ttk.Combobox(row, textvariable=model, values=brain.list_models("claude"), width=34, font=self.F(10))
            mc.pack(side="left")
            msg = tk.Label(row, text="", bg=BG, fg=MUTED, font=self.F(9))

            def load(prov=prov, mc=mc, msg=msg):
                p = prov.get()
                if p == "claude":
                    mc.config(values=brain.list_models("claude"))
                    msg.config(text="", fg=MUTED)
                    return
                msg.config(text="asking the server…", fg=MUTED)
                url = self.vars[f"brain.local.{p}_url"][0].get()

                def work():
                    try:
                        ms = brain.list_models(p, url=url)
                        res = (ms, f"{len(ms)} model(s) on {p}" if ms else f"{p} is running but has no models", MUTED)
                    except Exception:
                        res = (None, brain.not_reachable_hint(p, url), WARN)
                    self.top.after(0, lambda: (mc.config(values=res[0]) if res[0] is not None else None,
                                               msg.config(text=res[1], fg=res[2])))
                threading.Thread(target=work, daemon=True).start()
            tk.Button(row, text="↻ Load models", command=load, bg=PANEL, fg=TEXT, font=self.F(9)).pack(side="left", padx=6)
            msg.pack(side="left")
            lv[role] = load
            prov.trace_add("write", lambda *_, load=load, model=model, prov=prov: (
                model.set("default" if prov.get() == "claude" else ""), load()))
            row = self._row(fr, "Effort (thinking; lower = fewer tokens)", False)
            ttk.Combobox(row, textvariable=var(f"brain.{role}.effort", c["effort"]), values=brain.EFFORTS,
                         state="readonly", width=12, font=self.F(10)).pack(side="left")
            row = self._row(fr, "Fallback model when busy (Claude only, optional)", False)
            ttk.Combobox(row, textvariable=var(f"brain.{role}.fallback_model", c["fallback_model"]),
                         values=[""] + brain.CLAUDE_MODELS[1:], width=34, font=self.F(10)).pack(side="left")
            for job in {"run": ["run", "forge"]}.get(role, [role]):     # the forge runs on the run settings
                self._backup_rows(fr, var, b, job)
            row = self._row(fr, "", False)
            res = tk.Label(row, text="", bg=BG, fg=MUTED, font=self.F(9), anchor="w", justify="left",
                           wraplength=tkfont.Font(font=self.F(9)).measure("0") * 60)

            def run_test(role=role, res=res):
                res.config(text="asking… (a few tokens)", fg=MUTED)
                snap = current()

                def work():
                    from dreadfox import brain as br
                    ok, out = br.test(role, snap)
                    self.top.after(0, lambda: res.config(text=("✓ " if ok else "✗ ") + out, fg=GOLD if ok else WARN))
                threading.Thread(target=work, daemon=True).start()
            tk.Button(row, text="Test this brain", command=run_test, bg=PANEL, fg=TEXT, font=self.F(10)).pack(side="left")
            res.pack(side="left", padx=8)

        tk.Label(fr, text="— Local models (optional) —", bg=BG, fg=GOLD, font=self.F(10, "bold")).pack(anchor="w", padx=10, pady=(14, 2))
        note("Start LM Studio's API server (a loaded model alone is not enough: Developer → Start server, the Start "
             "server button, or `lms server start`) or Ollama, load a model with a large context (64k+), then choose it "
             "above with Load models. The Fox's harness reaches it through a local bridge that reshapes requests for "
             "strict chat templates; tool calls work as with Claude. In this mode your claude.ai "
             "connectors are off, so the Fox has no Robinhood MCP tools (orders still go through the broker "
             "with its guards). Local models are weaker at long tool chains: try chat first.", WARN)
        row = self._row(fr, "LM Studio's API server", False)
        lms_msg = tk.Label(row, text="", bg=BG, fg=MUTED, font=self.F(9))

        def start_lms():
            import os
            import subprocess
            exe = os.path.expanduser("~/.lmstudio/bin/lms")
            try:
                out = subprocess.run([exe, "server", "start"], capture_output=True, text=True, timeout=60)
                txt = (out.stdout or out.stderr).strip().splitlines()
                lms_msg.config(text=txt[-1][:80] if txt else "started", fg=GOLD)
            except Exception as e:
                lms_msg.config(text=f"could not start it: {e}", fg=WARN)
        tk.Button(row, text="Start server", command=start_lms, bg=PANEL, fg=TEXT, font=self.F(9)).pack(side="left")
        lms_msg.pack(side="left", padx=6)
        for key, label in (("lmstudio_url", "LM Studio server"), ("ollama_url", "Ollama server")):
            row = self._row(fr, label, False)
            tk.Entry(row, textvariable=var(f"brain.local.{key}", b["local"][key]), width=30, bg=PANEL, fg=TEXT,
                     insertbackground=TEXT, font=self.F(10)).pack(side="left")
        row = self._row(fr, "Allow a local model to run trading sessions (real orders)", False)
        toggle(row, var("brain.local.allow_trading_runs", b["local"]["allow_trading_runs"], "bool"), self.F).pack(side="left")
        note("Off: trading runs use Claude, whatever is chosen above as their main model. (The backup below is "
             "separate: it runs trading loops only while Claude is unavailable.)")
        for role, load in lv.items():
            if b[role]["provider"] != "claude":
                load()

    def _backup_rows(self, fr, var, b, job):
        """Two rows under a job's Fallback: its local backup (provider + model) while Claude is unavailable."""
        from dreadfox import brain
        cur = b.get("backup", {}).get(job, {})
        label = {"run": "Backup when Claude is unavailable: trading loops",
                 "forge": "Backup when Claude is unavailable: forge loop"}.get(job, "Backup when Claude is unavailable")
        bprov = var(f"brain.backup.{job}.provider", cur.get("provider", ""))
        row = self._row(fr, label, False)
        ttk.Combobox(row, textvariable=bprov, values=["", "lmstudio", "ollama"], state="readonly", width=12,
                     font=self.F(10)).pack(side="left")
        bmodel = var(f"brain.backup.{job}.model", cur.get("model", ""))
        bmc = ttk.Combobox(row, textvariable=bmodel, values=[cur.get("model", "")], width=34, font=self.F(10))
        bmc.pack(side="left", padx=(6, 0))
        bmsg = tk.Label(row, text="", bg=BG, fg=MUTED, font=self.F(9))

        def bload():
            p_ = bprov.get()
            if not p_:
                bmsg.config(text="none: waits for Claude", fg=MUTED)
                return
            v = self.vars.get(f"brain.local.{p_}_url")       # the address field sits further down the page
            url = v[0].get() if v else brain.local_url(p_)

            def work():
                try:
                    ms = brain.list_models(p_, url=url)
                    r = (ms, "", MUTED)
                except Exception:
                    r = (None, f"{p_} not reachable", WARN)
                try:
                    self.top.after(0, lambda: (bmc.config(values=r[0]) if r[0] is not None else None,
                                               bmsg.config(text=r[1], fg=r[2])))
                except RuntimeError:                          # the window closed meanwhile
                    pass
            threading.Thread(target=work, daemon=True).start()
        tk.Button(row, text="↻", command=bload, bg=PANEL, fg=TEXT, font=self.F(9)).pack(side="left", padx=4)
        bmsg.pack(side="left")
        bprov.trace_add("write", lambda *_: (bmodel.set(""), bload()))
        bload()

    # ---------- every other setting, generated from config.json ----------
    def _scroll(self, fr):
        cv = tk.Canvas(fr, bg=BG, highlightthickness=0)
        sb = ttk.Scrollbar(fr, orient="vertical", command=cv.yview)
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
        from dreadfox import sessions as sess_
        ttk.Combobox(row, textvariable=self.sess, values=sess_.runnable(self.cfg.get("sessions", {})),
                     state="readonly", width=12, font=self.F(10)).pack(side="left")
        tk.Button(row, text="Run session now", command=self._run_now, bg=PANEL, fg=TEXT,
                  font=self.F(11)).pack(side="left", padx=6)
        lv = tk.Button(fr, text=f"★ Approve level {sheet['approved_level'] + 1}",
                       command=lambda: self._approve(sheet), bg=GOLD if sheet["promotion_ready"] else PANEL,
                       fg=BG if sheet["promotion_ready"] else MUTED, font=self.F(11),
                       state="normal" if sheet["promotion_ready"] else "disabled")
        lv.pack(anchor="w", padx=10, pady=4)
        if self.app is not None:
            self._interface(fr)
        n = len(self.cfg.get("_unconfirmed", []))
        if n:
            tk.Label(fr, text=f"⚠ {n} settings still need your decision (orange). Review and Save to confirm.",
                     bg=BG, fg=WARN, font=self.F(10)).pack(anchor="w", padx=10, pady=8)

    def _interface(self, fr):
        """Interface: text size on its own (the window, sprites and bars keep their size)."""
        from dreadfox.app import TEXT_MAX, TEXT_MIN, TEXT_STEP, clamp_text_scale
        app = self.app
        tk.Label(fr, text="— Interface —", bg=BG, fg=GOLD, font=self.F(10, "bold")).pack(anchor="w", padx=10, pady=(14, 2))
        row = tk.Frame(fr, bg=BG)
        row.pack(anchor="w", padx=10, pady=4)
        tk.Label(row, text="Text size", bg=BG, fg=TEXT, font=self.F(10)).pack(side="left", padx=(0, 8))
        want = tk.DoubleVar(value=app.text_scale)
        shown = tk.Label(row, bg=BG, fg=GOLD, font=self.F(11, "bold"), width=5)

        def show(*_):
            v = clamp_text_scale(want.get())
            changed = v != app.text_scale
            shown.config(text=f"{round(v * 100)}%")
            apply.config(state="normal" if changed else "disabled", bg=GOLD if changed else PANEL,
                         fg=BG if changed else MUTED)

        def step(d):
            want.set(clamp_text_scale(want.get() + d))
        tk.Button(row, text="A−", command=lambda: step(-TEXT_STEP), bg=PANEL, fg=TEXT, relief="flat",
                  font=self.F(10, "bold"), width=3).pack(side="left")
        shown.pack(side="left", padx=4)
        tk.Button(row, text="A+", command=lambda: step(TEXT_STEP), bg=PANEL, fg=TEXT, relief="flat",
                  font=self.F(12, "bold"), width=3).pack(side="left")
        tk.Button(row, text="Reset", command=lambda: want.set(1.0), bg=PANEL, fg=TEXT, relief="flat",
                  font=self.F(10)).pack(side="left", padx=(8, 0))
        apply = tk.Button(row, text="Apply", relief="flat", font=self.F(10, "bold"),
                          command=lambda: app.set_text_scale(want.get()))
        apply.pack(side="left", padx=(8, 0))
        want.trace_add("write", show)
        show()
        tk.Label(fr, text=f"Makes only the text bigger or smaller ({round(TEXT_MIN * 100)}–{round(TEXT_MAX * 100)}%); "
                          "pictures and bars stay the same. Apply reopens the window on this page. "
                          "Shortcuts: Ctrl ] bigger, Ctrl [ smaller, Ctrl \\ normal. "
                          "(Ctrl + / Ctrl − still zoom everything.)",
                 bg=BG, fg=MUTED, font=self.F(9), justify="left",
                 wraplength=tkfont.Font(font=self.F(9)).measure("0") * 80).pack(anchor="w", padx=10)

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
        add = tk.Frame(fr, bg=PANEL, padx=8, pady=6)
        add.pack(fill="x", padx=10, pady=(10, 0))
        tk.Label(add, text="Add tickers", bg=PANEL, fg=GOLD, font=self.F(10, "bold")).pack(side="left")
        syms_v, why_v = tk.StringVar(), tk.StringVar()
        tk.Entry(add, textvariable=syms_v, width=22, bg=BG, fg=TEXT, insertbackground=TEXT,
                 font=self.F(10)).pack(side="left", padx=6)
        tk.Label(add, text="why (optional)", bg=PANEL, fg=MUTED, font=self.F(9)).pack(side="left")
        tk.Entry(add, textvariable=why_v, width=30, bg=BG, fg=TEXT, insertbackground=TEXT,
                 font=self.F(10)).pack(side="left", padx=6)
        add_msg = tk.Label(add, text="e.g. TSLA, XLE, GLD — looked up and classified on Robinhood", bg=PANEL,
                           fg=MUTED, font=self.F(9))

        def do_add():
            import threading
            syms = [x for x in syms_v.get().replace(",", " ").split() if x.strip()]
            if not syms:
                add_msg.config(text="type one or more tickers", fg=WARN)
                return
            add_msg.config(text="looking them up…", fg=MUTED)

            def work():
                from dreadfox import universe
                try:
                    res = universe.add(syms, why_v.get(), by="user")
                    msg = "; ".join([f"added {x['symbol']} ({x['item_type']}"
                                     + (", NEEDS REVIEW: trading off" if x["review"] else "") + ")"
                                     for x in res["added"]] + [f"{s} already there" for s in res["already"]]
                                    + res["problems"])
                    ok = bool(res["added"])
                except Exception as e:
                    msg, ok = f"could not add: {e}", False
                self.top.after(0, lambda: (add_msg.config(text=msg, fg=GOLD if ok else WARN),
                                           self.reload() if ok and self.embed else None))
            threading.Thread(target=work, daemon=True).start()
        tk.Button(add, text="Add", command=do_add, bg=GOLD, fg=BG, font=self.F(10, "bold")).pack(side="left")
        add_msg.pack(side="left", padx=8)
        tk.Label(fr, text="Universe · tick what the Fox may trade; the item type decides the equipment slot",
                 bg=BG, fg=GOLD, font=self.F(10, "bold")).pack(anchor="w", padx=10, pady=(10, 2))
        box = tk.Frame(fr, bg=BG)
        box.pack(fill="both", expand=True, padx=10)
        cv = tk.Canvas(box, bg=BG, highlightthickness=0, height=tkfont.Font(font=self.F(10)).metrics("linespace") * 22)
        sb = ttk.Scrollbar(box, orient="vertical", command=cv.yview)
        inner = tk.Frame(cv, bg=BG)
        inner.bind("<Configure>", lambda e: cv.configure(scrollregion=cv.bbox("all")))
        cv.create_window((0, 0), window=inner, anchor="nw")
        cv.configure(yscrollcommand=sb.set)
        cv.pack(side="left", fill="both", expand=True)
        sb.pack(side="right", fill="y")
        heads = ["on", "ticker", "item type", "leveraged ETF", "24h", "dividend", "next ex-dividend", ""]
        for j, h in enumerate(heads):
            tk.Label(inner, text=h, bg=BG, fg=MUTED, font=self.F(9)).grid(row=0, column=j, padx=3, sticky="w")
        item_types = list(self.cfg.get("item_types", {}))
        self.asset_vars = {}
        for t, a in self.cfg["assets"].items():          # one set of switches per ticker, even when listed twice
            self.asset_vars[t] = {"enabled": tk.BooleanVar(value=a.get("enabled", True)),
                                  "leveraged": tk.BooleanVar(value=bool(a.get("leveraged"))),
                                  "trades_24h": tk.StringVar(value={True: "yes", False: "no", None: "?"}[a.get("trades_24h")]),
                                  "item_type": tk.StringVar(value=a.get("item_type", "stock"))}
        from dreadfox import dividends
        try:
            dividends.refresh_in_background(self.cfg)       # stale: fetched off the window thread (Reload shows it)
            exdiv = dividends.upcoming(self.cfg)
        except Exception:
            exdiv = {}
        i = 1
        for g in sector_groups(self.cfg):                 # tickers organised under each sector they belong to
            head = tk.Frame(inner, bg=PANEL)
            head.grid(row=i, column=0, columnspan=8, sticky="we", pady=(10 if i > 1 else 4, 2))
            tk.Label(head, text=f" {g['icon']}  {g['sector']}", bg=PANEL, fg=g.get("color") or GOLD,
                     font=self.F(11, "bold")).pack(side="left", padx=(4, 6), pady=3)
            tk.Label(head, text=g.get("element") or "", bg=PANEL, fg=MUTED, font=self.F(9)).pack(side="left")
            cnt = tk.Label(head, text="", bg=PANEL, font=self.F(9))
            cnt.pack(side="right", padx=8)

            def count(*_, g=g, cnt=cnt):
                n = sum(1 for t in g["symbols"] if self.asset_vars[t]["enabled"].get())
                if cnt.winfo_exists():
                    cnt.config(text=f"{n} of {len(g['symbols'])} trading", fg=GOOD if n else MUTED)
            for t in g["symbols"]:
                self.asset_vars[t]["enabled"].trace_add("write", count)
            count()
            i += 1
            for t in g["symbols"]:
                a, vs = self.cfg["assets"][t], self.asset_vars[t]
                toggle(inner, vs["enabled"], self.F).grid(row=i, column=0, pady=1, padx=(12, 0))
                fg = WARN if a.get("special") else TEXT
                tk.Label(inner, text=t + (" 🦊" if a.get("added_by") == "fox" else "") + ("  (auto)" if a.get("auto") else ""),
                         bg=BG, fg=WARN if not a.get("enabled", True) and a.get("added_by") else fg,
                         font=self.F(10, "bold")).grid(row=i, column=1, sticky="w", padx=(6, 0))
                ttk.Combobox(inner, textvariable=vs["item_type"], values=item_types, width=14, state="readonly",
                             font=self.F(10)).grid(row=i, column=2, padx=1)
                if a.get("item_type", "stock") in ("stock", "dividend_stock"):   # a company's stock is never leveraged
                    vs["leveraged"].set(False)
                    tk.Label(inner, text="–", bg=BG, fg=MUTED, font=self.F(10)).grid(row=i, column=3, padx=1)
                else:
                    toggle(inner, vs["leveraged"], self.F).grid(row=i, column=3, padx=1)
                ttk.Combobox(inner, textvariable=vs["trades_24h"], values=["yes", "no", "?"], width=3,
                             state="readonly", font=self.F(10)).grid(row=i, column=4, padx=1)
                tk.Label(inner, text="pays" if a.get("dividend") else "–", bg=BG,
                         fg=GOOD if a.get("dividend") else MUTED, font=self.F(10)).grid(row=i, column=5, padx=4)
                d = exdiv.get(t)
                if d:
                    tk.Label(inner, text="💰 " + d["label"], bg=BG, fg=GOLD if d["days_to_ex"] <= 3 else MUTED,
                             font=self.F(9)).grid(row=i, column=6, sticky="w", padx=6)
                also = g["also"].get(t)
                if also:
                    tk.Label(inner, text="also in " + ", ".join(also), bg=BG, fg=MUTED,
                             font=self.F(9)).grid(row=i, column=7, sticky="w", padx=6)
                i += 1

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
        values = {path: (v.get(), kind) for path, (v, kind) in self.vars.items()}
        assets = {t: {"enabled": vs["enabled"].get(), "leveraged": vs["leveraged"].get(),
                      "trades_24h": vs["trades_24h"].get(),
                      "item_type": vs["item_type"].get()} for t, vs in self.asset_vars.items()}
        slots = {slot: [v.get() for v in vs] for slot, vs in self.slot_vars.items()}
        try:
            new = apply_settings(old, values, assets, slots, reviewed_all=True, sessions=self._sessions_collect())
        except ValueError as e:
            messagebox.showerror("Not saved", str(e), parent=self.top)
            return
        save(new, old)
        self.cfg = new
        self._say(f"Saved {datetime.now():%H:%M:%S}. The Fox uses these from his next run."
                  + (" Today's sessions are being booked again." if new.get("sessions") != old.get("sessions") else ""))

    def select(self, tab):
        if tab in self.outer:
            self.nb.select(self.outer[tab])

    def open_tab(self, name: str):
        """Show one sub menu (e.g. the sidebar's Robinhood light opens "Robinhood")."""
        if name in self.outer:
            self.nb.select(self.outer[name])
            if name == "Robinhood" and getattr(self, "rh_refresh", None):
                self.rh_refresh()

    def reload(self):
        """Embedded: rebuild every tab from config.json (e.g. after a chat Apply)."""
        master, tab = self.top.master, None
        try:
            tab = self.nb.tab(self.nb.select(), "text")
        except tk.TclError:
            pass
        self.top.destroy()
        self.__init__(master, self.F, tab, embed=True, app=self.app)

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
        if embed:                                 # scrolls when the holdings don't fit on one screen
            self.sb = ttk.Scrollbar(self.top, orient="vertical", command=self.cv.yview)
            self.cv.configure(yscrollcommand=self.sb.set)
            self.sb.pack(side="right", fill="y")
            for seq, d in (("<Button-4>", -1), ("<Button-5>", 1)):
                self.cv.bind(seq, lambda e, d=d: self.cv.yview_scroll(d, "units"))
            self.cv.bind("<MouseWheel>", lambda e: self.cv.yview_scroll(-1 if e.delta > 0 else 1, "units"))
        self.cv.pack(fill="both", expand=embed)
        if embed:
            self.cv.bind("<Configure>", self._on_resize)
        self.tips, self._tip_win = {}, None                # canvas tag "tip:N" -> (key, symbol) for explain()
        self.cv.tag_bind("tip", "<Enter>", self._tip_show)
        self.cv.tag_bind("tip", "<Leave>", self._tip_hide)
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

    def _tip_show(self, e):
        """Hover popup: how this strategy/item works (acquired.explain)."""
        self._tip_hide()
        cur = self.cv.find_withtag("current")
        tag = next((t for t in self.cv.gettags(cur[0]) if t.startswith("tip:")), None) if cur else None
        if not tag or tag not in self.tips:
            return
        key, sym = self.tips[tag]
        try:
            from dreadfox import acquired
            text = acquired.explain(key, sym)
        except Exception as ex:
            text = f"(could not explain: {ex})"
        w = tk.Toplevel(self.cv)
        w.overrideredirect(True)
        w.attributes("-topmost", True)
        tk.Label(w, text=text, bg="#1e1828", fg=TEXT, font=self.base_F(10), justify="left", anchor="w",
                 wraplength=round(520 * self.base_k), padx=10, pady=8, relief="solid", bd=1).pack()
        w.update_idletasks()
        x, y = e.x_root + 16, e.y_root + 12
        sw, sh = w.winfo_screenwidth(), w.winfo_screenheight()
        x = min(x, sw - w.winfo_width() - 8)
        y = y if y + w.winfo_height() < sh - 8 else max(8, e.y_root - w.winfo_height() - 12)
        w.geometry(f"+{x}+{y}")
        self._tip_win = w
        self.cv.config(cursor="question_arrow")

    def _tip_hide(self, e=None):
        if self._tip_win is not None:
            try:
                self._tip_win.destroy()
            except tk.TclError:
                pass
            self._tip_win = None
        self.cv.config(cursor="")

    def _wrap(self, txt, width, font):
        """Word-wrap one line to the box width; continuation lines keep the line's indent plus two spaces."""
        if font.measure(txt) <= width:
            return [txt]
        lead = txt[:len(txt) - len(txt.lstrip())]
        indent = lead + "  "
        out, cur = [], lead
        for word in txt.lstrip().split(" "):
            cand = (cur + " " + word) if cur.strip() else cur + word
            if cur.strip() and font.measure(cand) > width:
                out.append(cur)
                cur = indent + word
            else:
                cur = cand
        out.append(cur)
        return out

    def _box(self, x, y, w, title, lines, locked, role):
        """A slot box; long lines wrap inside it. Returns its height."""
        import tkinter.font as tkfont
        cv, lh = self.cv, self.lh
        k = self.k
        font = tkfont.Font(font=self.F(10, "bold"))
        inner = w - round(12 * k)
        rows = []
        for ln in lines:
            txt, col, tip = (ln + (None,))[:3]
            tag = None
            if tip:
                tag = f"tip:{len(self.tips)}"
                self.tips[tag] = tip
                txt += "  ⓘ"
            rows += [(part, col, tag) for part in self._wrap(txt, inner, font)]
        title_rows = self._wrap(title, inner, tkfont.Font(font=self.F(10, "bold")))
        h = lh * (len(title_rows) + max(1, len(rows))) + round(8 * k)
        cv.create_rectangle(x, y, x + w, y + h, fill="#141018" if locked else PANEL, outline="#5a4a3f", width=max(2, round(2 * k)))
        for i, t in enumerate(title_rows):
            cv.create_text(x + 6 * k, y + 4 * k + lh * i, anchor="nw", text=t, fill=MUTED if locked else GOLD,
                           font=self.F(10, "bold"))
        top = y + 4 * k + lh * len(title_rows)
        if not rows:
            cv.create_text(x + 6 * k, top, anchor="nw", text="" if locked else role, fill=MUTED, font=self.F(9),
                           width=inner)
        for i, (txt, col, tag) in enumerate(rows):
            cv.create_text(x + 6 * k, top + lh * i, anchor="nw", text=txt, fill=col, font=self.F(10, "bold"),
                           tags=("tip", tag) if tag else ())
        return h

    def _items_sized(self):
        """The scroll area follows the active-items list as rows open and close."""
        if not self.cv.winfo_exists() or getattr(self, "items", None) is None:
            return
        self.cv.update_idletasks()
        bottom = self._items_y + self.items.frame.winfo_reqheight() + round(12 * self.k)
        self.cv.configure(scrollregion=(0, 0, self.W, max(self.H, bottom)))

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
        try:                                   # who bought each holding, and with which strategy
            from dreadfox import acquired
            lots = acquired.fox_lots()
            how = {sym: acquired.acquisition(sym, p["qty"], lots) for sym, p in held.items()}
            from dreadfox import gadgets as _g, gadget_exec as _x
            _d, _ot = _g.load(), _x.open_trades()
            gov = {sym: acquired.governing(sym, _d, _ot) for sym in held}
            govk = {sym: acquired.governing_key(sym, _d, _ot) for sym in held}
            active = acquired.active_strategies()
        except Exception:
            how, gov, govk, active = {}, {}, {}, []
        by_slot = {}
        for sym, p in held.items():
            by_slot.setdefault(game.asset_info(sym, cfg)["slot"], []).append(p)
        k = self.k
        cv, W, M, BW = self.cv, self.W, round(12 * k), round(220 * k)
        cv.delete("all")
        self.tips = {}
        self._tip_hide()
        cv.create_text(W // 2, round(16 * k), text=f"DREAD FOX · Lv{lvl} · HP ${hb['equity']:,.0f}", fill=GOLD,
                       font=self.F(13, "bold"))
        top0, rowh, gap = round(40 * k), round(120 * k), round(8 * k)
        xs = [M, (W - BW) // 2, W - M - BW]
        bottom = {0: top0 - gap, 1: top0 - gap, 2: top0 - gap}    # each column stacks its boxes (no overlap)
        for slot, (col, row) in self.LAYOUT.items():
            if col == 1 and row == 3 and self.portrait:             # the portrait sits under the helmet
                ph = self.portrait.height()
                ptop = max(bottom[1] + gap, top0 + rowh * 1.5 + 20 * k - ph / 2)
                cv.create_image(W // 2, ptop, image=self.portrait, anchor="n")
                bottom[1] = ptop + ph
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
                acq = how.get(p["symbol"])
                if acq and acq.get("label"):
                    lines.append((f"   ↳ {acq['label']}", GOLD if acq.get("master") else MUTED))
                if gov.get(p["symbol"]):
                    lines.append((f"   ⚙ {gov[p['symbol']]}", TEXT, (govk.get(p["symbol"], "classic"), p["symbol"])))
            y = max(top0 + row * rowh, bottom[col] + gap) if row < 3 else bottom[col] + gap
            enc = cap is not None and len(items) > cap
            sw = out["limits"].get("slots", {}).get(slot, {})
            wt = ""
            if sw.get("item_cap") is not None and items:          # weight vs the slot's limits
                wt = f"  ·  weight ${sw['weight']:,.0f}/{sw['total_cap']:,.0f}" + ("  ⚠ OVERWEIGHT" if sw.get("overweight") else "")
                lines.append((f"   one {meta['label'][:-1].lower() if meta['label'].endswith('s') else meta['label'].lower()} "
                              f"at most ${sw['item_cap']:,.0f}" + (f"; over it: {', '.join(sw['heavy'])}" if sw.get("heavy") else ""),
                              BAR["red"] if sw.get("heavy") or sw.get("overweight") else MUTED))
            bottom[col] = y + self._box(xs[col], y, BW, f"{meta['label']} {len(items)}/{cap}" + wt
                      + ("  ⚠ ENCUMBERED" if enc else "  (full)" if cap is not None and len(items) == cap and cap else "")
                      + ("  🔒" if locked else ""),
                      lines, locked, meta.get("role", ""))
        if active:                                       # which strategies are at work, and on which tickers
            alines = []
            for name, tick, key in active:               # full names: long ones wrap inside the box
                alines.append((f"• {name}", GOLD, (key, None)) if key else (f"• {name}", GOLD))
                alines.append((f"   {tick}", MUTED))
            y = max(top0 + 2 * rowh, bottom[0] + gap)
            bottom[0] = y + self._box(xs[0], y, BW, "Active strategies", alines, False, "")
        # backpack + potions along the bottom
        watch = [t for t in out["limits"]["allowlist"] if t not in held]
        mana = game.mana_of(acct)[0]
        bp = [(f"🧪 Mana (buying power)  ${mana:,.0f}" if mana is not None else "🧪 Mana: awaiting next run",
               BAR["mana"]),
              (f"💰 Cash  ${acct['cash']:,.0f}   ·   Scouting {len(watch)} tickers in "
               f"{len({game.asset_info(t, cfg)['sector'] for t in watch})} sectors", BAR["cash"])]
        bp += [(f"{p['symbol']} ×{p['qty']:g}  (unclassified: set its item type in Control → Sectors)", WARN)
               for p in by_slot.get("backpack", [])]
        ip = cfg.get("iron_purse", {})
        bp.append((("⚜ " + ip.get("label", "Iron Purse") + ": sworn (never sells at a loss)") if ip.get("enabled")
                   else "🩸 Blood Price: classic stop below cost", GOLD if ip.get("enabled") else BAR["red"]))
        bp_y = max(self.H - (self.lh * (len(bp) + 1) + round(8 * k)) - M, max(bottom.values()) + gap)
        bp_h = self._box(M, bp_y, W - 2 * M, "Backpack", bp, False, "")
        # the active enchanted items, each opening to its live chart (the browser app has the same list)
        if getattr(self, "items", None) is None:
            from dreadfox.item_chart_tk import ActiveItems
            self.items = ActiveItems(self.cv, self.base_F, on_size=self._items_sized)
        self.items.set_width(W - 2 * M)
        self._items_y = bp_y + bp_h + round(12 * k)
        cv.create_window(M, self._items_y, window=self.items.frame, anchor="nw", width=W - 2 * M)
        self._items_sized()
        if schedule:                                     # one refresh loop (resizes redraw without scheduling)
            self.top.after(5000, self.draw)
