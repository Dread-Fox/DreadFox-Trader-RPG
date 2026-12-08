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
inventory, elements per sector, and a companion, **the Warden**, a stern old owl who researches new strategies each night and leaves him notes.

Three kinds of things decide what happens:

| Who | Does what | Can it be overruled? |
|---|---|---|
| **Code** (deterministic) | computes signals, plans, budgets, stops; the watcher; the wards; the broker guards | only by you, through settings |
| **The Fox** (Claude) | runs the plan, weighs the Warden's notes, trades live enchanted items, writes memory, talks to you | his trades must pass the broker guards |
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

### Choose your look: Dread Fox or Swifty
The first time the app starts (desktop or browser) it asks which look you want:
- **Dread Fox**: the fox outlaw and the Warden, a stern old owl (gold).
- **Swifty**: a purple fox pilot of the VMM-364 Purple Foxes, with **Overwatch**, the squadron's intelligence
  officer (purple). Enchanted items are *drones*, spells are *protocols*, skills are *tactics*, the War Council is
  *Theater Command*, mana is *fuel* and the Oath is *Hold the Line*.

Only what you see and how the characters talk changes: the art, words, colours, item kinds, sector elements, phone
alerts, and the Fox's and the Warden's persona. Commands, settings keys, `config.json` and every rule are the same,
so both looks trade the same way. Change it any time in **Control → Look** (the desktop app restarts in the new
look; reload the browser app). The choice is per machine (`dreadfox/state/skin.json`);
`python -m dreadfox.skin set swifty|dreadfox` sets it from a terminal. Swifty's words, art and persona are in
`dreadfox/skins/swifty/`.

## 3. The desktop app

A normal window: resize it, minimize it, put it behind other windows. Text follows your desktop's scaling;
**Ctrl + / Ctrl − / Ctrl 0** zoom the whole app. To change **only the text size** (pictures and bars stay
put), use Control → Controls → *Interface → Text size* (60–300%), or **Ctrl ] / Ctrl [ / Ctrl \\** for
bigger / smaller / normal. The two stack: zoom scales everything, text size scales the text on top. The layout adapts: two columns when wide; one column and an
icon-only sidebar when narrow.

| Page | What you see / do |
|---|---|
| 🦊 **Overview** | The animated Fox (double-click: portrait), the Warden beside him while he studies or speaks, HP bar, mana bar, stats, the Fox's current status, the **Brink Ward** line, and a chat panel. A **red banner** appears whenever a ward warns. |
| 💬 **Chat** | The full conversation with the Fox (§5). Setting proposals show **Apply / Reject**; Twilight loss questions show **Sell at a loss / Hold**. |
| 📡 **Scanner** | Sectors ranked with state and War Council budget, the top setups, and Quick Strike candidates with hit rates. **Rescan now** refreshes. At the bottom, **📰 Latest news across the universe**: the news desk's headlines for every ticker in the universe (gold = held or an open raid; filter by ticker; double-click / click to open the article; **Check now** sweeps at once) and the sweep's health (when, how many tickers, failures, STALE if the watcher's sweep stopped). The watcher sweeps every `triggers.poll_news_sec` (5 min) around the clock, weekends included; news does not wake the Fox (Control → Triggers → News wakes the Fox, off): it is kept, and every Fox loop's prompt lists everything found since his previous loop (`python -m dreadfox.news show SYM` for a ticker's stored headlines). |
| ⚔ **Battlefield** | The live Level 2 order book of any ticker as a battle: bulls (bids) vs bears (asks). See below. |
| 🦉 **Warden** | The latest hunt's summary, **Hunt now**, and **🏆 Best strategies ever found**: the top 25 strategies the Warden has ever found that beat their ticker's champion when found (also out-of-sample, with the crowning bar's trade counts), best **edge** first (its score minus the score of what traded that ticker then). Each row shows the bars, the day found, out-of-sample score, trades, return and where it stands now (*ON*, *in the arsenal*, *crowned*, *qualifies: not crowned yet*; ♛ = the ticker's champion). Filter by bar size (daily strategies are tested on years of history and intraday ones on weeks, so their edges are not on the same scale); click one for its trades and charts; **Crown** works on one still waiting. Kept for good in `state/warden/hall_of_fame.json` (top 300; nightly blueprints are only kept for ~9 nights). Waiting challengers are on 🗡 **Enchanted Items**; the owl's blueprints below. |
| ⚙ **Control → Warden: "Also breed and test strategies whose indicators read pre-market, after-hours and overnight bars"** | On (the default): every intraday strategy is bred and backtested twice, with regular-hours indicators and with around-the-clock indicators (Robinhood's pre-market, after-hours and overnight bars, saved each evening in `state/bars/ext/`), and the better on the same calendar window is kept. Its rules then read "`· 24h indicators`". Each strategy keeps the session it was proven on, in its backtests and when the item watcher trades it. Trades always stay in regular hours: decisions only at bars that end 9:30-16:00 ET, fills and stops only on regular-session bars (an overnight gap fills at the next open). Existing items are regular-hours strategies. |
| ⚗ **Workshop → Style "multi_tf"** | Breeds strategies where 2 or 3 timeframes work together. Each timeframe gets its own set of rules from the chosen families (any indicator, trend, named setup or price-action rule), e.g. a daily trend, an hourly momentum turn and a 30-minute oversold trigger. A timeframe "agrees" when all of its rules hold; the strategy buys when all the timeframes agree, or any 2 of 3 (the breeder tries both). Coarser bars count only once they have closed. With no trend-filter timeframe it adds a middle one and the daily. The owl, the Fox and the Warden can pin families to timeframes, `workshop evolve SYM ma@1d,macd@1h,rsi@30m` (at most 3 timeframes; it trades the finest). In the rules, each timeframe's rules sit in `{…}` and `[1d] …` marks a rule read on daily bars. |
| ⚗ **Strategy rules: logic, sell preconditions, behaviours** | Recipes can combine rules with `all`, `any`, `not`, `within N bars` (it happened recently) and `held_for N bars` (it has held for a while), nested up to 3 deep. A trend rule can require a minimum slope. A sell rule can have a precondition: `armed` sells on its trigger only once the precondition has held at some bar since the buy (e.g. "once price has been above the 150 and 78 SMA, sell when Supertrend turns down"); `all` needs both at the same bar. Behaviours that can be switched on per strategy: a minimum hold before sell rules count; a cooldown before buying again after a sell; and **scaling in** (`max_layers` 2–5): keep buying on each new buy signal while the position is open, each buy a slice of the full size, optionally spaced out or only lower than the last buy, with targets and the Oath floor on the average cost and any sell selling every slice. A dip buy does not touch a trailing stop: it keeps the highest price since the first buy and switches on from the first buy's price, as if the dip buys had not happened. With 24-hour indicators, sell rules also watch pre-market, after-hours and overnight bars, and a sell decided there happens at the next open. The Fox, the Warden and the breeder can all use them; `workshop blocks` lists them with a worked example. |
| 🕰 **Enchanted items outside regular hours** | Setting *Enchanted items trade in* (Warden page): regular, extended (pre-market 7:00–9:30 and after-hours 16:00–20:00 ET) or 24h (also the overnight 24 Hour Market, on tickers Robinhood lists for it). It is a ceiling: an item trades outside regular hours only if it was proven that way. Every breed and test tries both and keeps the full-session version only when it is at least as good on the whole history and out of sample; its rules then say "trades outside regular hours". Outside regular hours items use limit orders at the bid/ask midpoint walked toward a fill (unfilled rest cancelled), with every guard, the Oath, a spread limit and half size overnight; the backtester fills them the same way at *Extra backtest cost* more per side. The watcher runs items through the overnight market too. |
| 🦉 **Warden** (💬 Talk to the Warden) | A chat with the owl beside the page: ask what he would try on a ticker, describe an idea, or ask why a strategy won. He looks at charts, breeds strategies (`workshop evolve`) and backtests recipes (`workshop test`) in the lab: lab runs L-… with no quota, and tonight's hunt is untouched. Only when you agree, he hands one to the Fox as a blueprint (`workshop propose`, id `B-<day>-<SYM>-W1`); it joins the current line-up and the Fox's forge starts on it right away (if a forge or hunt is running, the watcher starts it as soon as that is done, checking every 3 minutes); the forge crowns it only if its evidence clears the bar. He never trades, switches items, crowns or changes settings. He thinks on his own brain (Control → Brain → The Warden, with its local backup). **Clear** hides the pane, but he still remembers the conversation. Log: `dreadfox/logs/warden-chat-*.log`. |
| 🦉 **Warden** (blueprints) | The owl's named strategies: name (⚔ item / ✨ spell), bars, score vs the champion, trades (out-of-sample; *thin* = under 5 or none out-of-sample), status (✓ qualifies / waiting / crowned) and his explanation. **Crown…** crowns a qualifying one yourself (it is deployed at once). |
| 🗡 **Enchanted Items** | Every item the Fox forged and crowned: its name, kind, bars, lore and rules, and under it each ticker it is crowned on with an **ON/OFF switch** (ON = deployed: the item watcher trades it there with real money; OFF stops new buys, an open trade still exits by the item's rules), its scores vs the champion, ♛ champion / 📌 pinned / former champion / ⛔ switched off by you, and its open trade (**Hand to Fox**). **One item is ON per ticker**: switching one on offers to switch the other off. **An item you switch OFF stays off for the Fox** until you switch it on again (he can suggest it, not do it). **The Fox only puts items to work on tickers he is targeting** (a sector the War Council funds, or a ticker he holds shares of his own in), so items don't fight each other for mana: a **🎯 target** / **not a target** tag on each ticker row says which, he switches OFF items on tickers that are not targets in his item checks, and an item crowned on one stays OFF until it becomes a target. Your own switches are not limited. `python -m dreadfox.items targets` lists the targets and the items to put away. Below, the **challengers waiting to be crowned** (the owl's latest blueprints, forged items, former champions), each with its evidence: *✓ qualifies* or exactly what it is missing; **Crown…** (switches it ON at once), **Results…**, **Forge now** and the forge's status. **Current backtest per ticker:** each ticker row shows the item's **edge** on the latest bars (its score minus the score of what would trade that ticker otherwise: the item ON there, or Fox Classic, on the same history) with ✓ when it still clears the evidence bar and ⚠ when it does not; open the row for the score, out-of-sample result, return vs buy & hold, win rate, trades and max drawdown, and the reason. Raw scores are not comparable between items (bar size and history length differ), so compare edges. Refreshed every night after the hunt, at every forge and every 30 minutes; **↻ Re-test now** refreshes at once. Same list from a terminal: `python -m dreadfox.items catalog` (`items retest` to refresh); switch with `items on|off GID SYM "why"`. |
| ⚗ **Workshop** | The Warden's hunt as it happens and his tool in your hands. **The tool**: pick a ticker, a style, the bars to trade on, a trend-filter timeframe and indicator families, then **Evolve** (your runs don't use the owl's quota) and **Hand in…** to name it like he does. The **compound** family breeds from 12 compound setups, each several indicators in one rule with every setting tunable (the breeder nudges them): RSI pullback in an uptrend, squeeze breakout (Bollinger inside Keltner, then a break up), Bollinger reversion with RSI, MACD crossing up below zero, Stochastic oversold cross, Donchian breakout with ADX, volume breakout, ATR dip in an EMA uptrend, higher-low bounce, oversold and overbought confluence (N of RSI, Stochastic, Williams %R, CCI, MFI) and the chandelier exit The **rsi** family also uses the RSI's derivative: `rsi_slope` (how many points RSI moved over `lag` bars: turning up, falling hard) and `rsi_accel` (is that slope speeding up). The **ichimoku** family reads the cloud the classic ways, every length (tenkan / kijun / senkou, classic 9 / 26 / 52) tunable: price above / inside / below the cloud, TK crosses by strength (anywhere, not against the cloud, or the strong one beyond it), kumo breakouts and breakdowns, kumo twists (the cloud ahead changing colour, read without look-ahead), the lagging span free of price and cloud, kijun bounces, and the all-bullish / all-bearish signal (N of the four agreeing); plus the cloud's top, bottom, future spans, thickness and lagging-span gap as lines to compare. **Ported from the old Indicator Forge (DreadFoxTrader 1.0), every number tunable:** TTM Squeeze (**ttm** family: squeeze on, fired long / short, long / short trend, momentum turns; Bollinger and Keltner lengths and widths, momentum length), Heikin-Ashi (**heikin_ashi**: runs, flips, strong candles without a wick; doji tolerance), relative volume (**rel_volume**), the moving-average ribbon (**ribbon**: short / medium / long, SMA / EMA / WMA, stacked or not, and turning) and moving-average / MACD slopes; Ichimoku's displacement as its own setting and its finer readings (delayed TK crosses, twists coming, extended from the cloud, stretched from the kijun, flat kijun, tenkan accelerating, deep / shallow in the cloud, breaks with momentum, retests that hold or fail, cloud and kijun rejections, the lagging span blocked, thin-to-thick and expanding / contracting clouds, bullish / bearish turning neutral, stacks weakening; plus kijun / cloud distance, cloud position and the cloud-ahead gap as lines); Bollinger squeeze releases and band walks; VWAP pullback holds, reclaims, losses and band, distance from VWAP; Donchian channel trend with price above / below its midline, and position in the channel. The breeder wraps about a third of its conditions in logic (within N bars, held for N bars, not, any of two) to find sequences and vetoes, and when it nudges a number it reaches nested conditions too (a setting both sides of a comparison share moves together). (`workshop blocks` lists their settings and ranges). **Hunt log**: every command the owl, the automatic fallback or you ran, live. **Evolutions**: every bred strategy; select one for its rules, lore, runners-up and three charts: fitness by generation, the price with its buys ▲ and sells ▼, and its return against buy & hold (hover for values). **🗺 Treasure Map…** works backwards from your own trades: mark where you would have bought ▲ and sold ▼ on a candle chart (click to place, click again to remove, wheel or ＋/－ to zoom, drag to move along; arrows save themselves per ticker and timeframe). Every arrow updates, at once, **your trades** (each ▲ paired with the next ▼, filled at that bar's open after costs: each return, win rate, compounded vs buy & hold, trades the Oath would not sell flagged, a line from each buy to its sell on the chart) and **already matching** (a quick fit of the single conditions and the most promising pairs). Then **Find my pattern**. It brute-forces a few thousand indicator conditions (every indicator at several settings and levels, crosses, rising/falling, the named setups, the compound setups at several tunes, "within N bars", the daily picture on intraday charts) and every AND of up to 4 of them, about a million combinations a second on all cores, and scores each by how closely its signals land on your arrows (a hit = the fill within N bars; both how many arrows it hit and how few signals it wasted count; signals while your arrows have you holding, or flat, are no miss). With 6+ arrows the latest quarter is held out as a test. The best buy and sell rules are replayed together as whole strategies with the Oath; pick one to see its real trades (hollow) over your arrows, and **Save → Warden** makes it a lab run and posts it in the Warden chat as your request to name it and hand it to the Fox (`workshop propose`), so he forges it as a new enchanted item; the Warden answers in his chat with the name. **Around the clock:** every intraday timeframe also comes as **24h:TF** (e.g. 24h:5m), with the pre-market, after-hours and overnight candles (shaded); its fits read those candles and may trade outside regular hours, as far as Control's trading-hours setting allows (the replay uses it). Plain TF = regular-hours candles only. Same window in the browser (Workshop → Treasure Map). Command line: `python -m dreadfox.treasure search SYM [TF] --budget 60 --tol 2`. |
| 🎒 **Inventory** | Equipment screen: holdings in slots by item type, element icon and trend arrow per item; under each, **how it was acquired** (the strategy that bought most of it: an enchanted item, Fox Classic and its setup, Quick Strike, Tide Harvest, Hunter's Patience add, or **(Master acquisition)** when you bought more than half yourself; `python -m dreadfox.acquired` shows the split). **One pool:** shares you buy are the Fox's to manage too: within minutes the watcher adopts them into his journal at your average cost (he tells you in chat), and from then on he trades and reports them like his own; the label still says you bought them, encumbrance, the backpack (mana, cash, the Oath). |
| ⚙ **Control** | Every setting (§10), with tabs down the left, **Save** and **Reload** at the bottom. The **Controls** tab has the kill switch, *Run session now*, *Approve level* and *Interface → Text size*. |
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

**Scheduled sessions (Control → Sessions).** Every day at 00:05 MT the scheduler (`dreadfox-scheduler.timer`,
`dreadfox/schedule_today.py`) reads the real market calendar and books that day's sessions as one-shot timers
(`dreadfox-<session>-<date>`). Saving the Sessions page books the rest of today again at once. Each scheduled
session has **On/Off**, a **time** (`HH:MM` Mountain, or minutes from the open/close such as `open-45` and
`close+10`, so half days shift automatically), **days**, **runs on** (market days only / the evening before a market
day / any day), **may buy** and a **focus** (the Fox reads it at the start of the run). You can **add your own
sessions** (as many as you like; name = lowercase letters/digits) and delete them; the built-ins can only be retimed or
turned off. `sessions` is locked: the Fox cannot change it. The defaults:

| Session | When | Buys? | Focus |
|---|---|---|---|
| premarket | open − 45 min | no | news, filings, pre-market moves, game plan |
| open | open + 10 min | no | gaps, fills, stops |
| preclose | close − 30 min | **yes** | main entry window: candidates, deploy/recall enchanted items, raids |
| close | close + 10 min | no | reconcile, memory, handoff |
| overnight | Sun 18:15, only before a market day | **yes** | the 24 Hour Market: limit orders, half size |
| *yours* | the time you set | your choice (off by default) | your focus; in the overnight market it follows the overnight rules |
| event / manual | the watcher's trigger / Run trading loop | **yes** | no time of their own: only *may buy* and *focus* are edited |
| forge | after the Warden's hunt | no | the Fox's evening workshop: crown the most effective strategy per ticker (backtest evidence, no paper trial), deploy/recall, settings |
| warden | hourly while closed | no | the Warden's hunt: one blueprint per ticker before the next trading day |

**The watcher** (no AI) runs weekdays 04:00–20:00 ET and checks prices every minute. It **wakes the Fox**
(an *event* run, where buying is allowed) on:

| Trigger | When |
|---|---|
| move | a ticker moves ±3% from yesterday's close, then every further ±2% |
| pnl | a holding crosses ±5% / ±10% against your cost |
| near_stop | a raid's price is within 1% of its stop |
| vanished | a raid's shares are gone (stop filled / sold) |
| news | a new headline on a holding or open raid: **off** by default (`triggers.news_wakes_fox`); news then waits for his next loop, which lists everything found since his previous one |
| scan | the intraday scan (every 15 min) found a strong new setup in a funded sector |
| scalp | a Quick Strike is ready (VWAP pullback), when the Quick Strike Autopilot spell is off |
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

**Spells, enchanted items and skills.** Three different things shape what the Fox does:

| | What it is | Enforced by | Comes from | Switched by |
|---|---|---|---|---|
| **Spells** (Control → Spells) | code that acts by itself, whatever the Fox decides: guards (Oath of the Iron Purse, Brink Ward, Daily Loss Ward, Twilight Exit, Patience Stops) and an automation (Quick Strike Autopilot) | code: the broker's guards and the watcher, on every order path (his own orders, virtual trailing orders, enchanted items) | code; the Fox can only **suggest** new ones, for your review | you; each switch is the setting the code reads |
| **Enchanted items** (🗡 page) | independent trading scripts | the item watcher, under every spell's guards | the Warden's hunts and the forge (or crafted from your design in chat) | the Fox in his loops (or you) |
| **Skills** (Control → Skills) | layers of instructions on the Fox's prompt before every trading loop and chat reply: rules (must / must not), directions (prefer), augmentations (adjust size, timing, stops), optionally scoped to tickers, sectors or sessions | the Fox's judgement only (they never block an order) | the Fox proposes them from patterns in his memory (citing their ids) or from what you define to him in chat (quoting you) | you: a proposal does nothing until you **Confirm** it; then on/off, ▲▼ rank, delete |

Precedence: spells and the broker's guards above everything; then skills by rank (a higher skill wins); inside a
skill, rules beat directions beat augmentations. When a skill shapes an order the Fox tags its reason
`[skills: SK-…]`, and the order journal and the trade's record keep the ids (`skills` field). The skills live in
`dreadfox/skills.json`; `python -m dreadfox.skills list` and `python -m dreadfox.spells` show them.

**The test** for spell vs skill: if the code *acts* by itself (refuses, places, cancels or moves orders), it is a
spell; if it only *computes numbers* for the Fox to weigh, it is a skill; if it only wakes him, it is a trigger
(Windfall, Control → Triggers).

**Spell suggestions.** The Fox cannot write a spell, but he can suggest one: in the evening forge when a pattern
in his memory held across trades and needs code to act by itself (citing the memory ids), or in chat when you ask
for one or describe something that should be enforced every time (quoting you). A suggestion says *when* (the
condition the code would watch for) and *does* (what the code would do to orders), and is saved only as **waiting
for your review** in Control → Spells → *Suggested spells*: **Approve** or **Reject** (or **Remove** one from the
list). Approved means "build it": a spell is code, so it goes on the to-build list and works only once someone
changes the code (then `python -m dreadfox.spells built SUG-ID SPELL_ID` marks it built and it gets its own switch).
At most 3 wait at once; the forge suggests at most one a night. `python -m dreadfox.spells suggestions` lists them
(stored in `dreadfox/spell_suggestions.json`).

**Built-in skills: War Council, Dip Hunter, Market Scanner, Hunter's Patience, Quick Strikes, Tide Harvest.** Their
numbers come from code (sector budgets, entry candidates, the scanner board, partials and adds, Quick Strike rows,
dividend-capture rows), and how the Fox uses them is a skill like any other: ranked, editable with the Fox in chat
(a revision waits for your Confirm), switchable. Switching one off in Control → Skills also switches its code off
(`sector_weights.enabled`, `strategy.enabled`, `scanner.enabled`, `patience.plan_enabled`, `scalping.enabled`,
`dividend_capture.enabled`). They cannot be deleted. Hunter's Patience and Quick Strikes each keep a code half as a
spell: **Patience Stops** (trend-scaled stops the watcher places; the Brink Ward skips uptrend winners) and
**Quick Strike Autopilot** (the watcher places ready strikes itself instead of waking the Fox). Unfilled Quick
Strike targets are always released at the close. One code limit stays: the Fox (not you) may switch enchanted items on only on War Council targets.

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
- **The Warden** speaks in the chat in his own words (🦉, parchment gold): a short summary after each hunt; the item watcher posts each enchanted item trade (⚙).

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

**The Warden** — a stern old owl in spectacles with a ring of keys: the Fox's pet and strategy researcher. He thinks
on his own model (Control → Brain → The Warden; haiku at low effort by default) and never trades. See §6a for his
hunt and the enchanted item pipeline. The Fox reads his notes when a trigger wakes him and decides for himself;
there is no debate during a run. He earns XP when the Fox crowns an enchanted item from his blueprint (+10) and loses some when a
live one is retired (−5); old judged vetoes still count. His titles: Night Watch → Keeper of the Ledger → Grand Auditor → Owl of the Iron Gate → Elder Warden.

## 6a. Who decides: the Fox, advised by the Warden

**The Fox is the agent.** He trades, crowns enchanted items, deploys and recalls them, changes his unlocked
settings and tunes his own rules. **The Warden is his research assistant**: each night he studies every ticker and
hands the Fox *blueprints* and notes. They are supporting advice; the Fox weighs them against his own memories and
results and may ignore them.

**Champions.** Each ticker's benchmark is its **champion**, the best strategy found so far. It starts as
**Fox Classic**, the Fox's own rules as the backtester replays them: his four daily setups as alternatives
(dip-bounce, breakout, trend pullback, reversal) and Hunter's Patience exits (ATR trail scaled by the trend after a
1× ATR gain, never below the Oath floor, no time stop in an uptrend). War Council budgets, slots, the exposure
ceiling and wards are portfolio rules, and Quick Strikes, Tide Harvest, pyramid adds and stretch partials are
separate skills, so they are not part of the per-ticker replay. An enchanted item takes the crown (♛) only when the Fox crowns it **and** its backtest evidence clears the bar
against the current champion on the same stretch of history: at least `warden.study.min_trades` (10) trades,
`min_oos_trades` (3) out-of-sample trades (on daily bars; short charts hold only weeks of history, so
`min_trades_by_tf` / `min_oos_trades_by_tf` ask for fewer: 5 trades on 1m, 5m and 10m, 7 on 30m, 8 on 1h,
and 2 out-of-sample on all of them), a positive out-of-sample result and a score at least `beat_by` (5)
higher (all locked: yours). There is **no paper trial**: a waiting period could hide a strong strategy, so the
evidence is the backtest and the Fox's judgement. Crowning deploys it at once. Where nothing better is proven,
Fox Classic stays in charge.

**1. The Warden's hunt** (every hour while the market is closed; `dreadfox-warden.timer`; stops when every
universe ticker has a blueprint for the next trading day):
- saves today's bars into the archive (1-min, 5-min, 10-min, 30-min, hourly, daily; a timeframe is used once it has
  enough history, `warden.study.min_history_days`);
- in batches of 8 tickers, on his own model, with one tool (the workshop): reads the briefing and charts, picks
  indicator families, timeframes and a style, lets the **evolution engine** breed the best strategy (generations of
  mutation, crossover and selection, judged on held-out data), **names it as an enchanted item** (kind by asset type, name from the ticker and the strategy; see below) and
  **explains it** to the Fox (what it does, why it might suit the ticker, any warning): a *blueprint*. Undone tickers
  get an automatic evolution named by rule;
- writes notes for the Fox; when **every ticker has a strategy** (the full line-up), it **starts the Fox's forge**
  and says so in chat.

**2. The Fox's forge** (an evening session, market closed, `dreadfox/FOX_FORGE.md`; no orders):
- reads the notes, the blueprints and the challengers; recalls memory;
- **trusts the backtest:** the forge starts with the rule (`workshop crown-qualifying`): on every ticker the best
  challenger that clears the bar (the owl's line-up, waiting items and **former champions**, re-tested on fresh
  history) is crowned and deployed. A replaced champion is kept as a former champion and wins its crown back when it
  beats the new one. The Fox recalls a crowned item only for a concrete outside fact (halt, merger, corporate action);
- can also crown his own edit (`workshop test`), breeding (`workshop evolve`) or **Fox Classic tuned for one ticker**
  (`workshop tune`), named by him (`workshop crown L-... SYM "<Name>" "<why>"`), refused with what is missing unless
  it clears the bar. A crowned item is deployed at once and the ticker's previous champion item is recalled (kept as a
  former champion); the 🗡 Enchanted Items page shows the result;
- deploys arsenal champions for tomorrow; changes unlocked settings with a
  reason; records lessons; reports in chat.

**3. Trading.** The **item watcher** trades deployed enchanted items by their rules (entries on bar close, exits by
target / trailing / Hunter's Patience / time stop / exit signal / flat-by-the-close; at most 5% of HP per buy, 3
enchanted item trades at once; every guard, ward and the Oath) and posts each trade in chat. The Fox's runs read the
Warden's notes, deploy/recall, and trade his own rules; a ticker whose deployed champion is an enchanted item shows as
`champion_item` in his plan.

**Enchanted items.** A strategy that becomes the Fox's is an *enchanted item*. Its **kind** follows what the ticker
is (`python -m dreadfox.kinds` lists every ticker's): ⚔ Item = a company's stock · 📿 Charm = a dividend stock ·
✨ Spell = a leveraged ETF · 🌑 Hex = an inverse/bear ETF · 🌀 Chaos rune = a volatility ETF/ETN · 🗡 Enchanted weapon =
a single-stock leveraged ETF · 🚩 Banner = a broad index ETF · 🔰 Sigil = a sector ETF · ⚱ Elixir = a commodity ETF ·
🛡 Ward = a bond ETF · 🏆 Chalice = an income/covered-call ETF · 🔮 Arcane rune = a crypto ETF · 🏰 Deed = a REIT ·
🗿 Foreign relic = an ADR; and, for markets the Fox doesn't trade yet, 📜 Scroll = an option, 🪨 Runestone = a crypto
coin, 🔭 Prophecy = a future, 👁 Omen = an event contract. The owl **names** each item from what the ticker is and what
the strategy does (e.g. SQQQ → *Hex of the Falling Nasdaq Storm*).

**Isolation.** Every agent session (the Fox's runs, chat and forge, the owl's hunt, the Brain tests) starts with
Claude Code's project memory and CLAUDE.md files switched off (`CLAUDE_CODE_DISABLE_AUTO_MEMORY`,
`CLAUDE_CODE_DISABLE_CLAUDE_MDS`, `autoMemoryEnabled: false`) and no installed skills or slash commands
(`--disable-slash-commands`). They can read only inside the project folder (`Read(./**)`, never a bare `Read`), and deny rules block the
developer's notes, Claude Code's transcripts and config, keys and your other projects even if asked. They see only
their own instructions and the Fox's own memory; set in one place,
`dreadfox/brain.py` (`ISOLATION_ENV`, `ISOLATION_ARGS`).

**Adding tickers.** Control → Sectors → **Add tickers**: type one or more (e.g. `TSLA, XLE`), optionally why, **Add**.
Each is checked on Robinhood (must exist and be tradable), classified (sector, item type, leveraged/inverse,
dividend), saved with its bars and name, and is **tradable right away** if the classification is sure; an uncertain
one comes in with trading off (shown in orange) until you review it. The Fox can do the same:
`python -m dreadfox.universe add SYM "<why>"` in his runs, forge or chat, with a reason, as many as
needed (no daily limit), optionally with `--sector "<Sector>"`; his additions show a 🦊 and are announced in chat.
He also files tickers himself: `python -m dreadfox.universe sector "<Sector>" SYM [SYM ...] "<why>"` moves them into
one of the universe's catalogued sectors (no new sectors; `universe sectors` lists them). Filing a needs-review ticker
settles its review and makes it tradable; a ticker you switched off stays off. Each filing is announced in chat (🗂)
and logged in state/config_changes.jsonl.
`python -m dreadfox.universe list-added` lists who added what and why. A new ticker joins the **owl's hunt** at the next hourly run while
the market is closed (its 5 years of daily bars are saved when it is added), even if trading on it is still off for
your review; tickers you switched off yourself are not hunted.

**Proven items across tickers.** Each night, after the hunt, the owl **cross-checks** every new strategy (and every
proven item) on all the other tickers in the universe that have enough history at its timeframe; where it beats
that ticker's champion (same history, also out-of-sample, enough trades) it is listed as "also works on". An
enchanted item the Fox crowned is **proven**: `python -m dreadfox.items proven` lists them and the
tickers each fits, and `items use GID SYM "why"` uses one on another ticker, allowed only where it fits there now
(checked again at that moment), and then deploys it. The **Inventory** shows, under each holding, how it was acquired
(↳) and what governs it now (⚙: an enchanted item with an open trade or deployed on it, else Fox Classic rules),
plus an **Active strategies** panel: each strategy in use and its tickers.

**The Fox's loops.** Every session tells him which loop he is in and what it is for: *scheduled*
(premarket/open/preclose/close), *event* (a watcher trigger), *forge* (evening workshop, no orders) and *chat*
(orders only when you ask). In scheduled and event loops he places his own trades whenever a rule or skill calls for
it, and every prompt lists **his enchanted items at work** (deployed enchanted items, their open trades, today's enchanted item orders).
`raid plan` splits each holding into `item_qty` and `own_qty` and caps suggested sells to his own shares, so he
never sells or doubles what an enchanted item is trading; he reports his actions and his enchanted items' separately.

**By hand.** **Hunt now…** (Warden and Workshop pages) starts an owl hunt any time, even while the market is open:
only the tickers still missing a strategy, a re-hunt of every ticker, of your holdings, or of tickers you type (a
re-hunt gives each a fresh blueprint; one the Fox already crowned or handed in is kept), optionally followed by the Fox's
forge. **Forge now** (Warden and Enchanted Items pages) starts the Fox's forge at once (never two at a time; it waits for a
running trading session). The Enchanted Items page shows the forge's status. From a terminal:
`python -m dreadfox.warden_study --force [--redo] [--tickers MU,SQQQ] [--then-forge]` and
`python -m dreadfox.warden_study --forge-now`.

**Settings.** The Fox changes **unlocked** settings himself (`settings set`, logged, shown in chat, undoable with
`settings revert <id>`); **locked** settings (`locked_settings`: exposure, loss limit, slots, Iron Purse, leveraged
exit, the Brain, enchanted item sizing, the evidence bar, ...) he can only propose for your Apply.

**Virtual trailing orders** (`rh_individual/vtrail.py`, service `dreadfox-vtrail`): outside regular hours
Robinhood's stop and trailing orders don't work, so the app keeps trailing stops (sells) and trailing buys itself:
every 10 s it reads the live 24-hour price, follows the high (sell) or low (buy), and when the trail fires sends a
limit order for the current session (overnight / extended / regular), at the midpoint walked toward the bid or ask,
with every guard and the Oath. At the regular open a trailing sell becomes a real Robinhood trailing stop at the
same level; after 16:00 ET the app takes it back. Commands: `broker vtrail-sell|vtrail-buy SYM QTY PCT "why"`,
`vtrails`, `vtrail-cancel ID`. They only work while this PC is on and online.

**Sunday overnight session** (Control → Sessions → overnight: Sundays 18:15 MT, only before a trading Monday): the Fox
trades in Robinhood's 24 Hour Market with limit orders only (`overnight-buy`/`overnight-sell`, half size, midpoint
walked toward the far side, no buy if the spread is over 1%), can change/cancel orders and deploy/recall items.
Settings `overnight.*` are locked (yours).

**No paper trial** (since 2026-11-29): `gadgets.gate` is "backtest evidence, the Fox confirms".

**The backtest is honest about the Oath:** fills at the next bar's open, costs charged, nothing sold below cost
(a bad entry is held under water and shows as drawdown). Score = total return − ½ × max drawdown + ½ × the loss of
a still-open trade; "beats the champion" needs ≥5 more points on the same history, better out-of-sample, both
positive, ≥5 trades.

**Indicators:** SMA, EMA, WMA, VWAP, MACD, RSI, Stochastic, StochRSI, Williams %R, CCI, MFI, ROC, ADX/±DI, Aroon,
Parabolic SAR, Bollinger (bands, %B, width), Keltner, Donchian, Ichimoku, OBV, Chaikin Money Flow, ATR / ATR %,
Supertrend, volume, price action. Styles: `free`, or `uptrend_swing` (trade only while a long-term uptrend filter
holds; buy oversold dips, sell overbought spikes).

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
run, and the Fox doesn't skip it (earnings, news, doctrine, lessons, the Warden's notes). Size = the smallest of: 20% of HP per order (halved when wounded), the sector's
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
each at most half the original size (budgets apply; the Fox weighs it like an entry).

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
holdings **in gain** by trailing stop, biggest gains first, until back at 10%. **The Fox's shares go first:** your own shares (the ones not in his journal) are sold only when his can't restore the cushion, and the alert then says "YOUR". **Hunter's Patience overrides it:** winners in a strong uptrend are not sold; if only those are left in gain, it sells a small slice (`last_resort_step_pct`, 10%, at least 1 share) of the largest winner per check. It cannot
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
when promotion is ready). **Interface → Text size**: A− / A+ in 10% steps, *Reset* to 100%, *Apply* reopens the
window with the new size (saved in `dreadfox/state/app_window.json`, not in `config.json`). Desktop app only.

### Strategy (`strategy.*`)
| Setting | Meaning |
|---|---|
| `dip_pct_below_20d_high` | How far (%) below the 20-day high counts as a dip for a *dip_bounce* setup. Default 5. |
| `require_close_above_prior_high` | The dip must be trading above yesterday's high (the bounce). |
| `initial_stop_pct` | Blood Price only: the stop below cost at entry (−3%). Also the "−stop" used to judge old Warden vetoes. |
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
| `enabled` | The Warden studies each night and writes notes. Off = no studies (the Fox runs on his own). |
| `study.scope` | Which tickers he hunts: `universe` (enabled tickers), `held` or `both`. |
| `study.tickers_per_session`, `study.max_sessions_per_night` | 8 tickers per owl session; at most 10 sessions per night (usage cap; leftovers wait for the next night). |
| `study.stop_before_open_min` | Stop hunting this long before the open (60). |
| `study.min_trades`, `study.beat_by` | Beating a champion needs ≥10 trades on daily bars (fewer on short charts, see below) and a score ≥5 points higher (and better out-of-sample, both positive). |
| `study.cost_bps` | Backtest costs per side (5 bp). |
| `study.min_history_days.*` | Trading days of archived bars before a timeframe is used (intraday 20, hourly 40, daily 250). |
| `study.min_trades`, `study.min_oos_trades`, `study.beat_by` | The evidence bar to crown a strategy (locked: yours): ≥10 backtest trades, ≥3 out-of-sample (daily; per bar size in `study.min_trades_by_tf` / `min_oos_trades_by_tf`: 5 trades on 1m–10m, 7 on 30m, 8 on 1h, 2 out-of-sample), positive out-of-sample, score ≥5 above the champion. No paper trial. |
| `gadgets.live.pct_of_hp`, `gadgets.live.max_open` | Deployed enchanted items: at most 5% of HP per buy, 3 enchanted item trades at once. |
| `xp_gadget_graduated`, `xp_gadget_retired_live` | His XP when an enchanted item from his blueprint is crowned (+10) / when a live one is retired (−5). |
| `review_chat_orders` | The Fox checks orders you give in chat first (earnings blackout, news, doctrine, lessons). Off by default. |
| `strictness`, `earnings_blackout_trading_days`, `veto_*`, `review_tide_harvest`, `review_war_council_sells` | From the retired in-run debate *(not enforced; the blackout days are still used by the chat check)*. |
| `xp_correct_veto`, `xp_wrong_veto`, `xp_neutral_veto` | XP per judged old veto (+5 / −5 / 0). |
| `judge_after_trading_days` | Days before an undecided veto is judged by the close (10). |
| `level_xp`, `titles` | His XP thresholds and titles per level. |

### Risk (`brink_ward.*`, `windfall.*`, `sizing.allow_margin`, `daily_loss_limit.*`, `loss_review.*`, `scalping.*`)
| Setting | Meaning |
|---|---|
| `brink_ward.enabled`, `block_pct`, `sell_pct` | Margin-call guard: block buys + alert below 10% cushion; sell gains below 3% (§9). |
| `brink_ward.overrides_patience`, `last_resort_step_pct` | false: Hunter's Patience protects strong-uptrend winners from the ward; last resort = a 10% slice of the largest winner per check |
| `windfall.enabled`, `min_room_dollars` | Windfall trigger (Control → Triggers): wake the Fox when ≥ $150 of room opens under the ceiling. |
| `sizing.allow_margin` | Buys may use margin buying power. |
| `daily_loss_limit.pct_of_hp` | No new buys after an equity drop of this % in a day (5). |
| `loss_review.required` | *(not enforced yet)* Analyse every losing close in memory. |
| `scalping.enabled` | the **Quick Strikes** built-in skill on/off (Control → Skills). |
| `scalping.autopilot` | the **Quick Strike Autopilot** spell (Control → Spells). Off: the watcher wakes the Fox to place a ready strike (~1 min); on: placed instantly by the rules. |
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
| `dividend_capture.enabled`, `buy_window_trading_days`, `applies_to_user_holdings`, `item_types` | the **Tide Harvest** skill on/off (Control → Skills), the buy window (3 days), whether your own income ETFs are cycled too, which item types count. |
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

### Brain (`brain.*`, locked: only you can change it)
Which model answers for each job. Claude Code stays the harness (tools, allowlists, guards, timeouts); only
the model behind it changes. Takes effect from the next run or chat reply after **Save**; each run's log line
shows `brain=…`.

| Setting | Meaning |
|---|---|
| `run.*` / `chat.*` | Set separately for **trading runs** and **chat replies**. |
| `provider` | `claude` (your Claude login, the default), or `lmstudio` / `ollama` (a local server). |
| `model` | Claude: `default` (Claude Code's choice), an alias that always means the newest of its family (`fable`, `opus`, `sonnet`, `haiku`), or a full id. Local: pick from **↻ Load models**. Smaller models use fewer tokens. |
| `effort` | How hard the model thinks: `default`, `low` … `max`. Lower = fewer tokens. |
| `fallback_model` | Claude model to use when the main one is busy (optional). |
| `local.lmstudio_url`, `local.ollama_url` | Where the local servers listen (defaults `http://localhost:1234`, `:11434`). |
| `local.allow_trading_runs` | Off (default): trading runs always use Claude, whatever is chosen. |

**Test this brain** sends one tiny prompt with the settings on screen (saved or not).

**Local models (optional):** start LM Studio's server or Ollama, load a model with a large context (64k+),
choose it with *Load models*. Claude Code then talks to `ANTHROPIC_BASE_URL` on your machine. In that mode
**your claude.ai connectors are off**, so the Fox has no Robinhood MCP tools (he is told to read positions and
prices with `rh_individual.broker`, and orders still go only through the broker and its guards). Local models
are weaker at long tool chains; try chat first.

**LM Studio checklist:** a loaded model is not enough. LM Studio's **API server** must be on (Developer → Start
server, the **Start server** button in Control → Brain, or `lms server start`), on the address in
`brain.local.lmstudio_url` (127.0.0.1:1234). The Fox's harness then reaches it through a local **bridge**
(`dreadfox/lmproxy.py`, 127.0.0.1:1240 for LM Studio, :1242 for Ollama, started automatically): Claude Code sends
system text mid-conversation, which strict chat templates (e.g. Qwen's) refuse; the bridge folds it into one system
prompt. Tool calls work as with Claude (Bash, Read and the Fox's commands); the claude.ai Robinhood connector does
not (the Fox uses the broker's commands instead). Load the model with a large context: a full Fox session needs far
more than 20k tokens (64k recommended).

### All settings — the rest
| Setting | Meaning |
|---|---|
| `mode` | `live` uses the real account for HP. (The broker's own `rh_individual/limits.json` `live` flag decides whether orders are sent or only journaled.) |
| `start_hp` | Minimum peak HP used for drawdown (2000). |
| `levels` | Level titles. |
| `memory.*` | The Fox's memory: token budget per run (8000), caps per kind, half-life (60 days), archive threshold, episode compression (90 days), and evidence/confidence needed to promote patterns → lessons → doctrine proposals. |
| `sessions.*` | Edited in Control → Sessions (not in All settings): `enabled`, `at`, `days`, `when`, `entries` (may buy), `focus`. See §4. |
| `item_types.*` | Item labels and which slot each type fills. |
| `slots.*.label/role` | Slot names. |
| `elements.*` | Element name, icon and colour per sector. |
| `locked_settings.paths` | Settings only you can change (Apply). |
| `skills.*`, `skills_control` | *(not enforced yet)* Skill labels; use each feature's own switch. |
| `display.*`, `dividends.*`, `day_trading.*`, `web_game.*`, `starting_grounds`, `exposure.mode`, `sizing.margin_borrow_limit` | *(not enforced yet)* Earlier designs and plans, kept for reference. |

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
| `dreadfox/brain.py` | Which model answers (Control → Brain); used by `run_fox.sh`, `chat_fox.sh` and the Warden |
| `dreadfox/warden_study.py`, `workshop.py`, `evolve.py` | The Warden's hunt; his tool; the evolution engine |
| `dreadfox/bars.py`, `ta.py`, `recipes.py`, `backtest.py` | The bar archive; the indicators; strategy recipes (multi-timeframe); the backtester |
| `dreadfox/gadgets.py` (CLI `dreadfox.items`), `gadget_exec.py`, `kinds.py` | Enchanted items: the pipeline and champions; the item watcher that trades deployed items; item kinds by asset type |
| `dreadfox/theme.py` | The app's look (flat dark controls, sidebar accent bars) |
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
.venv/bin/python -m dreadfox.brain test chat|run|warden       # one tiny prompt with the chosen brain
.venv/bin/python -m dreadfox.warden_study                     # the Warden's hunt now (--tickers A,B, --no-model)
.venv/bin/python -m dreadfox.workshop briefing|chart SYM      # the owl's tool
.venv/bin/python -m dreadfox.evolve MU rsi,bollinger --tf 1h --filter 1d   # one evolution by hand
.venv/bin/python -m dreadfox.bars collect|coverage SYM        # the bar archive
.venv/bin/python -m dreadfox.items list|champions|notes-md  # the enchanted item pipeline
.venv/bin/python -m dreadfox.backtest baseline MU AU          # the current rules, backtested
.venv/bin/python -m dreadfox.brain models claude|lmstudio|ollama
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
| No runs today | `systemctl --user list-timers` (scheduler at 00:05 MT; `python -m dreadfox.schedule_today --dry-run` shows the plan); the kill switch (`dreadfox/KILL`); `dreadfox/logs/raid-DATE.log`. |
| Mana looks stale | It updates at each Fox run (time shown); the Brink Ward line uses live prices during market hours. |
| "BLOCKED: …" in a log or chat | A broker guard or ward refused the order; the message says which. |
| Chat says "thinking…" for long | Replies time out after 10 min; see `dreadfox/logs/chat-DATE.log`. |
| A setting has no effect | Check its status in `docs/SETTINGS_INDEX.md` (*not enforced yet*). |

## Dread Fox in the browser (through a Cloudflare tunnel)

`https://zenkoagent.dreadfoxtrader.com/` is a browser version of the desktop app, page for page: **Overview** (the
Fox and the owl, HP, cash, margin and the Brink Ward, pending virtual trailing orders with charts and Cancel,
holdings, the sector picture, and the Fox's chat beside them), **Chat**, **Scanner** (all sectors on four timeframes,
setups, quick strikes, Rescan), **Battlefield** (the order book for any ticker, every 10 s), **Warden** (hunt and
forge status, the owl's notes, every enchanted item with Crown / Deploy / Recall / Hand to Fox / Retire, the last
hunt's blueprints), **Enchanted Items** (every crowned item with its ON/OFF switch per ticker, and every waiting challenger), **Workshop** (Evolve, Tune,
Hand in, the lab runs and the log), **Inventory** (the equipment slots and weights, what governs each holding, the
active strategies) and **Control** (Pause / Resume, Run trading loop, Run session, Forge now, Hunt now, and every
setting from the desktop's Control page). Clicking a strategy opens its **Trades & results** (stats, the price chart
with every buy and sell, strategy vs buy & hold, every trade). The menu is a column on the left on every screen size.
Open a page directly with `/#scanner`, `/#warden`, `/#control/Brain`, etc.; old `/m/` links still work.

It is served by `dreadfox.web` (`dreadfox-web.service`, 127.0.0.1:6090) and published by `dreadfox-tunnel.service`,
reads the same files and calls the same functions as the desktop app, so the two always agree. **Cloudflare Access**
decides who reaches it (the policies on the *zenkoagent* Access application: e.g. an IP allow/bypass rule for your
own connection, or the email one-time code); the app itself asks for nothing more. Actions need a header that other
websites cannot send, so a link or form elsewhere can't trigger one. Works only while this PC is on and online.

## Sector picture and the Fox's preferred balance

The scanner measures **every sector on four timeframes**: today (vs the prior close), 1 week, 1 month and 3 months,
each as the return vs SPY and the sector's rank, plus a **combined** rank (the average of the four). The Fox keeps a
**preferred balance**, the sector mix he would like (`dreadfox.balance set "Sector=%,..." "why"`, normalised to
100%, a reason required). Every trading loop and the forge show the sector picture with the preferred and the
actual mix and the gaps (Scanner page, the browser app's Overview, and his prompt). It is **guidance, one input among many**
(news, holdings, technicals, his enchanted items, the plan's orders): it never places or blocks an order, and the
War Council budgets stay the limits. He updates it in any loop when he has a reason, and reviews it each evening.

