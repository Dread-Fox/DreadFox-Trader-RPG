# Dread Fox Trader — Manual

> ⚠️ **Live trading software.** The Dread Fox places real orders on a real brokerage account, including on
> margin. Nothing here is financial advice. Every rule below limits risk; none removes it.

**Contents**
1. [What it is](#1-what-it-is)
2. [Install and first run](#2-install-and-first-run)
3. [The desktop app](#3-the-desktop-app)
4. [How the Fox runs](#4-how-the-fox-runs)
5. [Talking to the Fox](#5-talking-to-the-fox)
6. [The game layer](#6-the-game-layer)
7. [How he buys](#7-how-he-buys)
8. [How he holds and sells](#8-how-he-holds-and-sells)
9. [Safety: guards and wards](#9-safety-guards-and-wards)
10. [Settings reference](#settings-reference)
11. [Files and commands](#11-files-and-commands)
12. [Troubleshooting](#12-troubleshooting)

---

## 1. What it is

The **Dread Fox** is an autonomous trading avatar. He is *you, acting through him*: one Robinhood account,
one set of holdings; his HP is the real account value. He runs as headless **Claude Code** sessions that read
Robinhood data through the Robinhood connector and place orders through a guarded broker module
(`robin_stocks`). Around him sits a 90s-RPG game layer: HP and mana bars, XP and levels, an equipment
inventory, elements per sector, and a companion, **the Warden**, a stern old owl who argues against his raids.

Three kinds of things decide what happens:

| Who | Does what | Can it be overruled? |
|---|---|---|
| **Code** (deterministic) | computes signals, plans, budgets, stops; the watcher; the wards; the broker guards | only by you, through settings |
| **The Fox** (Claude) | runs the plan, holds the Attacker-vs-Warden debate, writes memory, talks to you | his trades must pass the broker guards |
| **You** | settings, Apply/Reject, level-ups, "sell at a loss?" clicks, chat orders, the kill switch | — |

The persona is decoration; boldness lives in the writing, never in the trades.

## 2. Install and first run

```bash
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
cp local.example.json local.json && chmod 600 local.json        # account numbers, ntfy topics (never committed)
```

**Robinhood login for robin_stocks.** Create `~/.config/rh_individual/credentials.env` (chmod 600) with
`RH_USERNAME=…` and `RH_PASSWORD=…`, optionally `RH_TOTP_SECRET=…` (your authenticator setup key, so logins
need no phone). Then `.venv/bin/python -m rh_individual.broker login` (or the app's **Robinhood** button).

**Claude Code** with the Robinhood connector is needed for the Fox's runs and chat.

**Background services** (systemd user units):
```bash
cp deploy/systemd/* ~/.config/systemd/user/ && systemctl --user daemon-reload
systemctl --user enable --now dreadfox-watcher.service dreadfox-scheduler.timer
```

**The app:** `.venv/bin/python -m dreadfox.app` (or the *Dread Fox Trader* launcher).

**Your universe:** import your ticker workbook (sheet "Ticker Universe": Sector / Category | Ticker | Notes):
`.venv/bin/python -m dreadfox.tools.import_universe PATH.xlsx --extra MU,NVDA` (see §7).

**Phone alerts:** set `notifications.channel = ntfy` and your private topic in `local.json`; install the
ntfy app and subscribe to that topic. Test: `.venv/bin/python -m dreadfox.notify "Dread Fox" "test"`.

## 3. The desktop app

A normal window: resize it, minimize it, put it behind other windows. Text follows your desktop's scaling;
**Ctrl + / Ctrl − / Ctrl 0** zoom the whole app. The layout adapts: two columns when wide; one column and an
icon-only sidebar when narrow.

| Page | What you see / do |
|---|---|
| 🦊 **Overview** | The animated Fox (double-click: portrait), the Warden beside him during debates and verdicts, HP bar, mana bar, stats, the Fox's current status, the **Brink Ward** line, and a chat panel. A **red banner** appears whenever a ward warns. |
| 💬 **Chat** | The full conversation with the Fox (§5). Setting proposals show **Apply / Reject**; Twilight loss questions show **Sell at a loss / Hold**. |
| 📡 **Scanner** | Sectors ranked with state and War Council budget, the top setups, and Quick Strike candidates with hit rates. **Rescan now** refreshes. |
| ⚔ **Battlefield** | The live Level 2 order book of any ticker as a battle: bulls (bids) vs bears (asks). See below. |
| 🎒 **Inventory** | Equipment screen: holdings in slots by item type, element icon and trend arrow per item, encumbrance, the backpack (mana, cash, the Oath). |
| ⚙ **Control** | Every setting (§10), with tabs down the left, **Save** and **Reload** at the bottom. The **Controls** tab has the kill switch, *Run session now* and *Approve level*. |
| Sidebar | **Pause** (kill switch) and the **Robinhood** connection light. |

**The Robinhood light.** Green = the saved session works; red = *Reconnect*; orange = offline. Clicking it logs in
again: if Robinhood sends an SMS/email code the app asks you for it; if it wants approval in the Robinhood app,
the button says so (2 minutes to approve).

**The Battlefield.** Each regiment is a price level within 3% of the mid price. A level is *real* only if its size
is at least `orderbook.ignore_levels_below_pct_of_largest` % of the largest level (anti-spoofing); smaller
levels (1-share ladders) are pale **ghost squads** with no power. The power bar compares real dollars on each
side; the dashed front line leans toward the weaker army; the verdict reads *Bulls hold the field* (≥60%),
*Bears press the attack* (≤40%) or *Stalemate*. Live data every 3 s; when the market is closed, tickers with a
stored demo book show **DEMO**.

## 4. How the Fox runs

**Scheduled sessions (weekdays).** At 05:30 MT the scheduler reads the real market calendar and books four runs.
Times follow the market's open/close, so half days shift automatically:

| Session | When | Buys? | Focus |
|---|---|---|---|
| premarket | open − 45 min | no | news, filings, pre-market moves, game plan |
| open | open + 10 min | no | gaps, fills, stops |
| preclose | close − 30 min | **yes** | main entry window: candidates, debate, raids |
| close | close + 10 min | no | reconcile, memory, handoff, judge the Warden's vetoes |

**The watcher** (no AI) runs weekdays 04:00–20:00 ET and checks prices every minute. It **wakes the Fox**
(an *event* run, where buying is allowed) on:

| Trigger | When |
|---|---|
| move | a ticker moves ±3% from yesterday's close, then every further ±2% |
| pnl | a holding crosses ±5% / ±10% against your cost |
| near_stop | a raid's price is within 1% of its stop |
| vanished | a raid's shares are gone (stop filled / sold) |
| news | a new headline on a holding (checked every 5 min) |
| scan | the intraday scan (every 15 min) found a strong new setup in a funded sector |
| scalp | a Quick Strike is ready (VWAP pullback), if Quick Strikes are placed by the Fox |
| windfall | rising prices opened room under the exposure ceiling |

Limits: ≥15 min between event runs, 30-min cooldown per trigger, ≤12 event runs a day, one run at a time.
Every run is capped at 40 minutes, so a hung run can never block the loop.

**The watcher also works on its own, every poll:** the Iron Purse stop ratchet (§8), the Brink Ward, the daily
loss limit and the windfall check (§9), the Twilight Exit (§8), Quick Strike end-of-day release, auto-classifying
any new ticker that appears in your account. Outside its hours it still re-checks the Brink Ward every 15 minutes
from the last account snapshot (read-only).

**The Fox never waits for you.** If a run needs a decision, he leaves a note in the chat (📜 *from his run*),
takes the safe default the rules define (usually *hold / don't open*), and finishes. Only level-ups and loss sales
wait for you, and both default to *no*.

## 5. Talking to the Fox

Type in the chat (Overview or Chat page). Each message starts a short Fox session (≤10 min, usually 20–60 s) that
sees your recent conversation, his status, memory, standing orders and pending proposals.

- **Questions:** anything — positions, the scanner, why he did something.
- **Orders:** "sell 5 MU", "buy NVDA" are placed **immediately**, through the same broker guards (allowlist, slots,
  ceiling, wards, the Oath). If a guard blocks an order he tells you which. (Set `warden.review_chat_orders` to
  make the Warden check your orders first.)
- **Settings:** "raise the exposure ceiling to 300%" → he *proposes* it; the chat shows **old → new** with
  **Apply / Reject**. Nothing changes until you click Apply (locked settings get a 🔒). Applied changes are backed
  up (`state/config.backup.json`) and logged (`state/config_changes.jsonl`).
- **Standing orders:** "don't touch SPCX this week" is saved and given to every later run until you cancel it.
- **The Warden** speaks in the chat in his own words (🦉, parchment gold): his side of each debate and his verdicts.

## 6. The game layer

**HP** = account value (cash + positions). The HP bar is split green (cash), gold (positions in gain) and red
(positions at a loss); the empty part is damage, i.e. drawdown from your peak.

**Mana** = buying power (cash + margin available), as reported by Robinhood at the Fox's last run. The mana bar
shows the share of your spending power still unused: *buying power ÷ (buying power + invested)*. The label shows
how much is **borrowed on margin**. (Mana refreshes at each Fox run; the time is shown next to it.)

**Health:** *healthy*; **wounded** at a 10% drawdown from peak (order size halved); **critical** at 20% (no new
buys). Eye glow: amber / red / dim.

**XP:** +10 per clean closed trade, +20 per R gained (up to 3 R), +5 for a planned stop-out, −100 per rule break.

**Levels** are earned by *realized capital*: Level 2 at $4,000, each later step 1.5× the previous one. Promotion
also needs ≥5 closed trades at the level, zero rule breaks and being healthy — and **your approval** (Control →
Controls → *Approve level*). Falling more than 15% below a level's threshold demotes. Levels decide how many
equipment slots are open.

**Equipment.** Each ticker's *item type* decides its slot:

| Item type | Slot | Examples |
|---|---|---|
| Blade (single stock) | Weapons | MU, NVDA, GD |
| Charm (dividend stock, yield ≥ 2.5%) | Amulets | AU, B, NTR |
| Mail (income ETF) | Armor | SCHD, JEPI, DIVO |
| Greaves (bond ETF) | Greaves | — |
| Shield (commodity / broad ETF) | Shield | SLV, BITO |
| Gauntlets (leveraged ETF) | Gauntlets | TQQQ, AGQ, UCO |
| Helm (inverse / hedge ETF) | Helmet | SQQQ, ZSL, DUST |

Slots open per level are in Control → Levels. When a slot type is **full** no new item of that type can be bought;
more items than slots (e.g. after a demotion) is **Encumbered**.

**Elements** mark sectors: ⚡ Lightning (Technology), ⚔ Steel (Defense), ☢ Radiant (Nuclear), ⛏ Ore (Gold &
Silver Miners), 🌾 Verdant (Agriculture), 🔥 Fire (Oil), ☀ Sun (Gold), 🌙 Moon (Silver), 🌑 Void (Crypto),
💧 Tide (Income), and more for sectors not yet in the universe.

**The Warden** — a stern old owl in spectacles with a ring of keys, perched on the crimson rule-book. In each
debate he argues against the raid and may veto it on the grounds his settings allow. Every veto is recorded at that
day's price and judged later (10 trading days): if the vetoed trade would have reached +6% before −3%, the veto
was **wrong** (−5 XP); if it would have hit −3% first, **right** (+5 XP); otherwise the closing price decides.
His titles: Night Watch → Keeper of the Ledger → Grand Auditor → Owl of the Iron Gate → Elder Warden.

## 7. How he buys

**The universe** is your workbook (63 tickers) in **market sectors**: Nuclear, Defense, Gold & Silver Miners,
Agriculture, Silver, Gold, Oil, Technology, Crypto, Income. Leveraged ETFs belong to the market they track (UCO/SCO
→ Oil, TQQQ/SQQQ → Technology, NUGT/DUST → Miners). Your workbook categories are kept as scanner *groups*.
New tickers that show up in your account are classified automatically: your universe file wins, else Robinhood's
industry (stocks) or fund description (ETFs); unclear ones are added switched off for your review.

**The sector scanner** looks at a year of daily bars for every ticker plus a live bar for today:

| Setup | Meaning |
|---|---|
| dip_bounce | ≥5% below its 20-day high and trading above yesterday's high (a dip that started to bounce) |
| breakout | a new 20-day high on ≥1.5× average volume, with the trend (Supertrend) up |
| trend_pullback | in an uptrend, pulled back to the 20-day average (EMA20) and bounced |
| reversal | sold off hard, RSI was oversold (< 35) and is turning up, a higher low, back above the 10-day average |

It also measures **relative strength vs the S&P 500** (20 and 60 days) and volume surges, and ranks every sector
(relative strength + share of members in uptrends; leveraged-only sectors are de-levered). Sector states:
**leading, strong, neutral, weak, sold_off, finding_support**.

**The War Council** turns that ranking into budgets: the exposure ceiling (§9) is split across sectors in
proportion to their positive scores; falling sectors get nothing; a sector **finding support** gets a minimum
10% so reversals can be bought. The Fox may *tilt* a sector 0.5×–1.5× with a written reason.

**A buy happens when** a ticker has a setup, its sector has budget room, its slot type isn't full, the exposure
ceiling and buying power allow at least one share, no ward blocks buying, it's the preclose session or an event
run, and the Warden doesn't veto. Size = the smallest of: 20% of HP per order (halved when wounded), the sector's
room, the ceiling's room and buying power.

**Tide Harvest (dividend capture).** Income ETFs are bought **only** in the last 3 trading days before their
ex-dividend date (from Robinhood; estimated from the payout schedule when the listed date has passed), using the
income sector's budget, and avoided otherwise.

**Quick Strikes (scalps).** In the top 3 *leading/strong* sectors, on liquid, uptrending, non-leveraged stocks you
don't already hold: the last 5 sessions of 5-minute bars are replayed to measure how often a pullback to VWAP
reached +0.5% before the close (**hit rate**). Tickers with ≥60% over ≥3 pullbacks qualify; when one pulls back
to a rising VWAP now, it's *ready*. He buys and immediately places a **limit sell at +0.5%** — never a stop (the
Oath). Targets not reached by 15:50 ET are cancelled and the shares become a normal holding. ≤10 a day; if
Robinhood refuses a day trade, Quick Strikes stop for the day.

**Pyramiding.** A holding in an uptrend that pulls back to its EMA20 and bounces may be added to, up to 2 times,
each at most half the original size (budgets and the Warden apply).

## 8. How he holds and sells

**⚜ The Oath of the Iron Purse (default on): he never sells below your average cost.** No stop at entry; the
broker refuses any stop, trailing stop, limit or market sell that could fill below cost. The only exception is a
loss sale *you* approve with a click. Switching the Oath off ("Blood Price") restores the classic −3% stop from
cost and a +6% switch to a 3% trailing stop.

**Hunter's Patience** reads each holding's daily trend — Supertrend (10, 3), ADX(14), EMA 20/50, RSI(14), MACD —
and grades it ⇈ strong uptrend, ↑ uptrend, ↘ weakening, ↓ downtrend.

- **The protective stop** (placed and only ever raised by the watcher) starts once a holding's best gain reaches
  **1× its daily ATR** (a normal day's range), then trails the peak by **k × daily ATR**: k = 3 in a strong
  uptrend, 2.5 in an uptrend, 1.5 when weakening, 1 in a downtrend — never below cost + 0.5%. (The older *ladder*
  style — start at +3%, lock 50%→75% of the peak gain — is still selectable.)
- **Winners are protected:** while a holding is in an uptrend there are no War Council trims, rotations, time
  stops or Tide Harvest exits; its trend stop alone decides. (The Brink Ward overrides this in a margin
  emergency.)
- **Stretch:** RSI > 80 or > 2.5 ATR above EMA20 → about ⅓ is sold by trailing stop; the rest rides (5-day
  cooldown).

**Selling is partial and by trailing stop.** A War Council *trim* sells only the shares that put a sector more than
25% over its budget; a *rotation* sells a weak sector's holding when a stronger one has room; both only in gain.
Trailing stops are **2× the hourly ATR** measured at the moment of the order (0.75%–15%), narrowed if needed so the
worst fill stays above cost; if even that doesn't fit, he waits. Shares already in one sell order are never put in
another (a fixed stop is re-placed on the rest).

**Time stop:** a raid that hasn't reached its goal in 10 trading days is closed — only if in gain, and never while
its uptrend is protected.

**Tide Harvest exit:** after the ex-date, an income ETF is sold by trailing stop once its price alone is back above
cost; while its next ex-date is within the buy window it's kept.

**Twilight Exit** (leveraged/inverse ETFs that don't trade 24 h; unknown counts as not 24 h): from 14:00 MT,
profitable ones get three staggered limit sells above the market (mid, ask, ask + half the spread, extended
hours); in the last 10 minutes before 18:00 MT one limit walks down to the bid — never below cost. A losing one
triggers a question (phone + app buttons): **Sell at a loss** or **Hold**; no answer = hold.

## 9. Safety: guards and wards

**Broker guards** (every order, in code — the Fox cannot get around them): the kill switch, the ticker allowlist,
whole shares, the per-order cap, slot capacity, "trading not allowed" when critical, the wards below, sell scope,
and the Oath.

**Exposure ceiling:** total positions ≤ 250% of account value (`exposure.max_total_invested_pct`; above 100% uses
margin). Above it nothing new is bought, and the War Council trims gains back toward it.

**🛡 Brink Ward** (margin-call guard). Cushion = equity − Robinhood's maintenance requirement (their per-stock
ratio, e.g. 30% on MU, 25% on income ETFs). Below **10%** of equity: no new buys + an alert. Below **3%**: it sells
holdings **in gain** by trailing stop, biggest gains first (even protected winners) until back at 10%. It cannot
sell at a loss, so with no gains it can only warn you. The Overview shows a red banner while it warns.

**Daily loss limit:** equity down 5% since the day's first watcher check → no new buys until tomorrow (exits and
stops still work) + alert.

**Windfall:** when rising prices open room under the ceiling, the Fox is woken to use it.

**Kill switch / Pause:** the sidebar's Pause (or Control → Controls) creates `dreadfox/KILL`: no runs, no orders
(the broker refuses everything) until you resume.

**Locked settings** (`locked_settings.paths`): the Fox can never change them; in chat he may only propose, and only
your Apply changes them.

---

## Settings reference

Every setting lives in `dreadfox/config.json` and can be changed in the app's **Control** page (named fields in the
tabs below; everything else in **All settings**). Save applies them from the Fox's next run (the watcher picks up
most at its next poll). The complete list with current values and enforcement status is in
**[docs/SETTINGS_INDEX.md](docs/SETTINGS_INDEX.md)**; settings marked *(not enforced yet)* are stored and shown but
no code acts on them today.

### Controls tab
Kill switch (Pause/Resume), **Run session now** (any session; it can place real orders), **Approve level N** (only
when promotion is ready).

### Strategy (`strategy.*`)
| Setting | Meaning |
|---|---|
| `dip_pct_below_20d_high` | How far (%) below the 20-day high counts as a dip for a *dip_bounce* setup. Default 5. |
| `require_close_above_prior_high` | The dip must be trading above yesterday's high (the bounce). |
| `initial_stop_pct` | Blood Price only: the stop below cost at entry (−3%). Also the "−stop" used to judge the Warden's vetoes. |
| `trail_trigger_pct` | Blood Price only: gain that switches a raid to a trailing stop (+6%). Also the "+goal" for veto judging. |
| `trail_pct` | Blood Price only: the trailing distance after the goal (3%). |
| `time_stop_days` | Trading days a raid may take to reach its goal before the time stop (10). |

### Iron Purse (`iron_purse.*`, `atr.*`)
| Setting | Meaning |
|---|---|
| `iron_purse.enabled` | **The Oath**: never sell below cost (default on). Off = Blood Price. |
| `iron_purse.stop_mode` | `trend_atr` (Hunter's Patience trend stop, default) or `ladder` (old fixed ladder). |
| `iron_purse.activate_pct`, `lock_ladder` | Ladder style: start at +3%; lock this share of the peak gain at each gain level, e.g. [[3, 0.5], [6, 0.6], [10, 0.75]]. |
| `iron_purse.min_lock_pct` | The smallest gain any stop locks above cost (0.5%). Also the Oath floor for trailing stops and the minimum gain for selling. |
| `iron_purse.min_raise_pct` | A stop is only raised in steps of at least this % of cost (avoids churning orders). |
| `iron_purse.auto_ratchet` | The watcher places/raises stops itself (otherwise the Fox does it in his runs). |
| `atr.interval`, `atr.span`, `atr.bounds`, `atr.period` | Bars used for trailing-stop width: hourly bars, last week, regular hours, ATR over 14 bars. |
| `atr.trail_mult` | Trailing width = this × ATR (2). |
| `atr.min_trail_pct`, `atr.max_trail_pct` | Narrowest / widest trailing stop (0.75% / 15%). |
| `atr.min_trail_pct_oath` | If the Oath leaves less room than this (0.5%), the sell waits. |

### Patience (`patience.*`)
| Setting | Meaning |
|---|---|
| `enabled` | Hunter's Patience on/off (trend grading, protection, stretch partials, adds). |
| `activate_atr_mult` | The trend stop starts when the best gain ≥ this × daily ATR% (1). |
| `k_by_trend.strong_up / up / weakening / down` | Trend stop distance in daily ATRs (3 / 2.5 / 1.5 / 1). |
| `adx_strong` | ADX needed (with price > EMA20 > EMA50 and MACD > 0) to call a trend *strong* (25). |
| `protect_in_uptrend.trims / time_stop / harvest_exit / rotation` | What an uptrend protects a holding from. |
| `stretch.enabled`, `rsi_above`, `ema20_atr_above` | Take a partial when RSI > 80 or price > 2.5 ATR above EMA20. |
| `stretch.fraction`, `cooldown_trading_days` | Share sold (⅓, always keeping ≥1 share) and the wait before another partial (5). |
| `pyramid.enabled`, `max_adds`, `size_fraction_of_original`, `ema20_touch_pct` | Add to uptrend winners on pullbacks: up to 2 adds, each ≤ ½ the original size, when the low comes within 1% of EMA20 and it bounces. |

### Warden (`warden.*`)
| Setting | Meaning |
|---|---|
| `enabled` | The Warden reviews trades. Off = no debate (broker guards still apply). |
| `strictness` | *lenient*: veto only for earnings and structural news; *standard*: + doctrine and evidenced lessons; *strict*: + any concrete red flag he can cite with data. |
| `earnings_blackout_trading_days` | Veto if earnings are within this many trading days (3). |
| `veto_structural_news`, `veto_doctrine`, `veto_memory_lessons` | Which veto grounds count. |
| `review_tide_harvest`, `review_war_council_sells`, `review_chat_orders` | What else he reviews besides new entries. Chat orders off by default (your orders go straight through). |
| `xp_correct_veto`, `xp_wrong_veto`, `xp_neutral_veto` | His XP per judged veto (+5 / −5 / 0). |
| `judge_after_trading_days` | Days before an undecided veto is judged by the close (10). |
| `level_xp`, `titles` | His XP thresholds and titles per level. |

### Risk (`brink_ward.*`, `windfall.*`, `sizing.allow_margin`, `daily_loss_limit.*`, `loss_review.*`, `scalping.*`)
| Setting | Meaning |
|---|---|
| `brink_ward.enabled`, `block_pct`, `sell_pct` | Margin-call guard: block buys + alert below 10% cushion; sell gains below 3% (§9). |
| `brink_ward.overrides_patience` | *(not enforced yet — it always overrides)* |
| `windfall.enabled`, `min_room_dollars` | Wake the Fox when ≥ $150 of room opens under the ceiling. |
| `sizing.allow_margin` | Buys may use margin buying power. |
| `daily_loss_limit.pct_of_hp` | No new buys after an equity drop of this % in a day (5). |
| `loss_review.required` | *(not enforced yet)* Analyse every losing close in memory. |
| `scalping.enabled` | **Quick Strikes** on/off. |
| `scalping.executor` | `fox`: the watcher wakes the Fox to place a ready strike (Warden checks earnings; ~1 min); `watcher`: placed instantly by the rules. |
| `scalping.start_profile.take_profit_pct` | The strike's target (+0.5%), placed as a limit sell. |
| `scalping.start_profile.max_pct_of_hp_per_scalp`, `max_scalps_per_day` | Size cap per strike (10% of HP) and daily limit (10). |
| `scalping.min_hit_rate`, `min_touches` | A ticker qualifies when ≥60% of ≥3 past VWAP pullbacks reached the target. |
| `scalping.top_sectors` | Only in the top N leading/strong sectors (3). |
| `scalping.eod_cancel_et` | Unfilled targets are cancelled and the shares kept from this time (15:50 ET). |
| `scalping.start_profile.liquid_only`, `scalping.min_price`, `scalping.min_avg_volume` | Only non-leveraged tickers ≥ $5 with ≥ 1 M shares/day. |
| `scalping.start_profile.vwap_touch_pct`, `lookback_days`, `scalping.every_min` | A pullback counts within 0.15% of VWAP; 5 sessions replayed; scanned every 5 min. |

### After hours (`leveraged_exit.*`, `orderbook.*`)
| Setting | Meaning |
|---|---|
| `leveraged_exit.enabled` | **Twilight Exit** on/off (§8). |
| `cutoff_mt`, `scale_out_start_mt` | Close by 18:00 MT; staggered sells start 14:00 MT. |
| `min_gain_pct` | Minimum gain over cost for the exit (0 = at or above cost). |
| `final_sweep_minutes` | Minutes before the cutoff when one limit walks to the bid (10). |
| `ask_before_loss`, `ask_minutes_before_cutoff`, `no_reply_default` | Ask you 30 min before the cutoff about losers; no reply = hold. |
| `price_band` | *(not enforced yet — the ladder is mid / ask / ask + half spread)* |
| `orderbook.ignore_levels_below_pct_of_largest` | Battlefield anti-spoofing: levels smaller than this % of the largest are ghosts (5). |
| `orderbook.use_for_exits / use_for_entries / window_pct / seller_heavy_entry` | *(not enforced yet)* Order-book-aware entries and exits. |

### Levels (`exposure.*`, `sizing.*`, `level_curve.*`, `promotion_gates.*`, `health.*`, `xp.*`, slot table)
| Setting | Meaning |
|---|---|
| `exposure.max_total_invested_pct` | **Exposure ceiling**: positions ≤ this % of account value (250; >100 = margin). |
| `sizing.position_pct_of_hp` | Per-order cap (% of HP) (20). |
| `sizing.wounded_multiplier` | Order size multiplier when wounded (0.5). |
| `level_curve.first_threshold`, `step_growth`, `demotion_buffer_pct` | Level 2 at $4,000 realized capital; each step ×1.5; demoted 15% below a threshold. |
| `promotion_gates.*` | Promotion needs ≥5 closed trades at the level, ≤0 rule breaks, healthy. |
| `health.wounded_drawdown_pct`, `critical_drawdown_pct` | Drawdown from peak for wounded (10%) and critical (20%). |
| `xp.*` | XP rules (§6). |
| Slot table | Equipment slots of each type open at each level. |

### Sectors (`sector_weights.*`, `classify.*`, `dividend_capture.*`, ticker table)
| Setting | Meaning |
|---|---|
| `sector_weights.fox_tilt_range` | How far the Fox may tilt a sector's weight ([0.5, 1.5]). |
| `sector_weights.overweight_trim_pct` | Trim a sector only when it's more than this % over budget (25). |
| `sector_weights.exclude_leveraged_from_score`, `lookback_days` | Used by the fallback War Council when the scanner is off. |
| `classify.dividend_stock_min_yield_pct` | Yield from which a stock is a Charm (amulet) (2.5). |
| `classify.auto_add_traded_tickers` | Auto-classify tickers that appear in your account. |
| `dividend_capture.enabled`, `buy_window_trading_days`, `applies_to_user_holdings`, `item_types` | **Tide Harvest** on/off, the buy window (3 days), whether your own income ETFs are cycled too, which item types count. |
| Ticker table | Per ticker: on/off, leveraged, 24-hour trading, dividend, item type. |
| `rotation.*` | *(not enforced yet — the War Council decides rotations)* |

### Triggers (`triggers.*`)
| Setting | Meaning |
|---|---|
| `move_from_prev_close_pct`, `move_step_pct` | Wake on ±3% from yesterday's close, then every further ±2%. |
| `position_pnl_marks_pct` | Wake when a holding crosses these gain/loss marks ([5, 10]). |
| `near_stop_pct` | Wake when within 1% of a raid's stop. |
| `min_minutes_between_event_runs`, `cooldown_minutes_per_trigger`, `max_event_runs_per_day` | 15 min, 30 min, 12 a day. |
| `poll_quotes_sec`, `poll_news_sec`, `active_hours_et` | Price check every 60 s, news every 300 s, 04:00–20:00 ET. |

### Scanner (`scanner.*`, in All settings)
| Setting | Meaning |
|---|---|
| `enabled`, `benchmark`, `rs_lookbacks` | Scanner on; relative strength vs SPY over 20 and 60 days. |
| `breakout.lookback`, `breakout.volume_mult` | Breakout = new 20-day high on ≥1.5× volume. |
| `pullback.ema20_touch_pct` | Trend pullback counts within 1% of EMA20. |
| `reversal.selloff_ret60_pct`, `selloff_ret20_pct` | "Sold off": ≤ −15% in 60 days, or ≤ −8% in 20 days and > 2 ATR under EMA50. |
| `reversal.oversold_rsi`, `rsi_lookback_days`, `rsi_turn_points` | RSI was < 35 within 10 days and has turned up ≥5 points. |
| `reversal.min_sector_share`, `min_weight` | A sector *finds support* when ≥30% of its members show reversals; it then gets ≥10% weight. |
| `volume_surge_mult` | Volume surge bonus at ≥2× average. |
| `intraday.wake_fox`, `every_min`, `min_score` | Intraday rescans every 15 min wake the Fox for setups scoring ≥70 in funded sectors. |
| `board_size` | Setups included in the plan (15). |

### Alerts (`notifications.*`)
| Setting | Meaning |
|---|---|
| `channel`, `ntfy_server` | `ntfy` sends phone alerts (topic in `local.json`); `none` = chat only. |
| `ntfy_topic` | Read from `local.json` (kept out of git). |
| `pushover_user`, `telegram_chat`, `reply_method`, `ntfy_reply_topic` | *(not enforced yet)* |

### All settings — the rest
| Setting | Meaning |
|---|---|
| `mode` | `live` uses the real account for HP. (The broker's own `rh_individual/limits.json` `live` flag decides whether orders are sent or only journaled.) |
| `start_hp` | Minimum peak HP used for drawdown (2000). |
| `levels` | Level titles. |
| `memory.*` | The Fox's memory: token budget per run (8000), caps per kind, half-life (60 days), archive threshold, episode compression (90 days), and evidence/confidence needed to promote patterns → lessons → doctrine proposals. |
| `sessions.*.entries` | Whether a session may buy (only preclose and event). `time_mt` and `focus` are descriptive *(not enforced: the scheduler uses the market calendar)*. |
| `item_types.*` | Item labels and which slot each type fills. |
| `slots.*.label/role` | Slot names. |
| `elements.*` | Element name, icon and colour per sector. |
| `locked_settings.paths` | Settings only you can change (Apply). |
| `skills.*`, `skills_control` | *(not enforced yet)* Skill labels; use each feature's own switch. |
| `display.*`, `dividends.*`, `day_trading.*`, `gadgets.*`, `web_game.*`, `starting_grounds`, `exposure.mode`, `sizing.margin_borrow_limit` | *(not enforced yet)* Earlier designs and plans, kept for reference. |

---

## 11. Files and commands

| Path | What |
|---|---|
| `dreadfox/app.py` | The desktop app |
| `dreadfox/config.json`, `universe.csv` | All settings; the ticker universe |
| `dreadfox/FOX_RUN.md`, `FOX_CHAT.md`, `persona.md` | The Fox's run and chat instructions; persona |
| `dreadfox/game.py` | Journal → character sheet, limits, slots |
| `dreadfox/signals.py`, `indicators.py` | Strategy math; technical indicators and trend health |
| `dreadfox/scanner.py`, `scalps.py`, `dividends.py` | Sector scanner; Quick Strikes; Tide Harvest calendar |
| `dreadfox/raid.py` | The daily plan, War Council, holdings review, records |
| `dreadfox/watcher.py`, `ratchet.py`, `wards.py`, `twilight.py` | The watcher and what it runs |
| `dreadfox/chat.py`, `settings.py`, `approvals.py`, `notify.py` | Chat, proposals/standing orders, loss approvals, phone alerts |
| `rh_individual/broker.py` | Guarded orders via robin_stocks |
| `deploy/systemd/` | Watcher, scheduler, per-session runner |

Not in the repo, by design: `local.json`, credentials, the trade journal, memory database, `dreadfox/state/`, logs.

```bash
.venv/bin/python -m dreadfox.app                              # the app
.venv/bin/python -m dreadfox.raid plan --session preclose     # what the rules say right now (JSON)
.venv/bin/python -m dreadfox.scanner board                    # sector ranking + top setups
.venv/bin/python -m dreadfox.scalps scan                      # Quick Strike candidates
.venv/bin/python -m dreadfox.dividends                        # ex-dividend calendar
.venv/bin/python -m dreadfox.game status                      # the Fox's status line
.venv/bin/python -m rh_individual.broker positions|stops SYM|auto-trail SYM|login
.venv/bin/python -m dreadfox.tools.import_universe FILE.xlsx  # re-import the universe
.venv/bin/python -m dreadfox.tools.settings_index             # regenerate docs/SETTINGS_INDEX.md
.venv/bin/python -m pytest dreadfox/ -q                       # tests
journalctl --user -u dreadfox-watcher -f                      # watcher log
```

## 12. Troubleshooting

| Symptom | Check |
|---|---|
| Robinhood light red / "login unavailable" in the watcher log | Click the light (Reconnect). After a reboot without network the watcher retries every 2 min. |
| No runs today | `systemctl --user list-timers` (scheduler at 05:30 MT); the kill switch (`dreadfox/KILL`); `dreadfox/logs/raid-DATE.log`. |
| Mana looks stale | It updates at each Fox run (time shown); the Brink Ward line uses live prices during market hours. |
| "BLOCKED: …" in a log or chat | A broker guard or ward refused the order; the message says which. |
| Chat says "thinking…" for long | Replies time out after 10 min; see `dreadfox/logs/chat-DATE.log`. |
| A setting has no effect | Check its status in `docs/SETTINGS_INDEX.md` (*not enforced yet*). |
