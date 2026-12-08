"""The app's ⚗ Workshop page: the Warden's hunt as it happens, and his tool in your hands.

Left: the tool (pick a ticker, a style, the bars to trade, a trend-filter timeframe and indicator
families, then Evolve; Hand in… names the result like the owl does), the hunt's live log (every command
the owl, the automatic fallback or you ran) and every evolution (tonight's and earlier hunts', and yours).
Right: the selected evolution: its rules and lore, fitness by generation, the price with its buys and
sells, and its return against buy & hold, on the same history the tournament used.
"""
import json
import threading
import tkinter as tk
import tkinter.font as tkfont
from datetime import datetime
from tkinter import messagebox, simpledialog, ttk

from dreadfox import backtest, evolve, gadgets, game, recipes, workshop
from dreadfox.theme import BG, EDGE, GOLD, MUTED, PANEL, TEXT, cell_tooltips

# validated categorical slots for the dark panel (dataviz validator: all checks pass on #17121f)
BLUE, ORANGE, AQUA = "#3987e5", "#d95926", "#199e70"
GRID = "#2a2335"
WHO = {"owl": "🦉 owl", "auto": "⚙ auto", "user": "👤 you", "fox": "🦊 fox", "hunt": "· hunt"}


class LineChart:
    """A small line chart on a Tk canvas: recessive grid, legend for >= 2 series plus direct end labels,
    triangle markers with a surface ring, and a crosshair tooltip on hover."""

    def __init__(self, parent, F, title: str, fmt=lambda v: f"{v:,.2f}"):
        self.F, self.fmt = F, fmt
        self.wrap = tk.Frame(parent, bg=BG)
        tk.Label(self.wrap, text=title, bg=BG, fg=MUTED, font=F(9, "bold"), anchor="w").pack(fill="x")
        self.cv = tk.Canvas(self.wrap, bg=PANEL, height=10)
        self.cv.pack(fill="both", expand=True)
        self.series, self.markers, self.labels, self.empty = [], [], [], "select an evolution"
        self.cv.bind("<Configure>", lambda e: self.draw())
        self.cv.bind("<Motion>", self._hover)
        self.cv.bind("<Leave>", lambda e: self.cv.delete("hover"))

    def set(self, labels, series, markers=(), empty=""):
        """labels: x labels (dates); series: [(name, color, values)]; markers: [(i, value, 'buy'|'sell')]."""
        self.labels, self.series, self.markers, self.empty = labels, series, list(markers), empty
        self.draw()

    def _geom(self):
        w, h = self.cv.winfo_width(), self.cv.winfo_height()
        f = tkfont.Font(font=self.F(8))
        left = f.measure("-00,000.00") + 8
        right = (max(f.measure(n) for n, _, _ in self.series) + 22) if len(self.series) > 1 else 10
        top = f.metrics("linespace") + 8 if len(self.series) > 1 else 8
        return w, h, left, right, top, f.metrics("linespace") + 6

    def draw(self):
        cv = self.cv
        cv.delete("all")
        w, h, L, Rm, T, B = self._geom()
        n = len(self.labels)
        vals = [v for _, _, ys in self.series for v in ys if v is not None] + [m[1] for m in self.markers]
        if n < 2 or not vals or w < 80 or h < 40:
            cv.create_text(w / 2, h / 2, text=self.empty, fill=MUTED, font=self.F(9))
            return
        lo, hi = min(vals), max(vals)
        pad = (hi - lo) * 0.06 or 1
        lo, hi = lo - pad, hi + pad
        self._x = lambda i: L + (w - L - Rm) * i / (n - 1)
        self._y = lambda v: T + (h - T - B) * (1 - (v - lo) / (hi - lo))
        for k in range(4):                                   # recessive grid + y labels
            v = lo + (hi - lo) * k / 3
            y = self._y(v)
            cv.create_line(L, y, w - Rm, y, fill=GRID)
            cv.create_text(L - 4, y, text=self.fmt(v), anchor="e", fill=MUTED, font=self.F(8))
        for i in (0, n // 2, n - 1):                          # x labels: first, middle, last
            cv.create_text(self._x(i), h - B / 2, text=str(self.labels[i])[:16].replace("T", " "),
                           anchor="w" if i == 0 else "e" if i == n - 1 else "center", fill=MUTED, font=self.F(8))
        for name, color, ys in self.series:
            pts = []
            for i, v in enumerate(ys):
                if v is None:
                    if len(pts) >= 4:
                        cv.create_line(*pts, fill=color, width=2)
                    pts = []
                    continue
                pts += [self._x(i), self._y(v)]
            if len(pts) >= 4:
                cv.create_line(*pts, fill=color, width=2)
            if len(self.series) > 1 and ys and ys[-1] is not None:   # direct label at the line's end
                y = self._y(ys[-1])
                cv.create_rectangle(w - Rm + 6, y - 4, w - Rm + 14, y + 4, fill=color, outline="")
                cv.create_text(w - Rm + 17, y, text=name, anchor="w", fill=TEXT, font=self.F(8))
        if len(self.series) > 1:                              # legend, top left
            x = L
            for name, color, _ in self.series:
                cv.create_rectangle(x, 6, x + 10, 14, fill=color, outline="")
                cv.create_text(x + 14, 10, text=name, anchor="w", fill=TEXT, font=self.F(8))
                x += tkfont.Font(font=self.F(8)).measure(name) + 30
        for i, v, kind in self.markers:                       # ▲ buy below / ▼ sell above, 2px surface ring
            x, y = self._x(i), self._y(v)
            if kind == "buy":
                cv.create_polygon(x, y + 3, x - 6, y + 13, x + 6, y + 13, fill=AQUA, outline=PANEL, width=2)
            else:
                cv.create_polygon(x, y - 3, x - 6, y - 13, x + 6, y - 13, fill=ORANGE, outline=PANEL, width=2)

    def _hover(self, e):
        cv = self.cv
        cv.delete("hover")
        n = len(self.labels)
        if n < 2 or not self.series:
            return
        w, h, L, Rm, T, B = self._geom()
        if not (L <= e.x <= w - Rm):
            return
        i = max(0, min(n - 1, round((e.x - L) / (w - L - Rm) * (n - 1))))
        x = self._x(i)
        cv.create_line(x, T, x, h - B, fill=EDGE, tags="hover")
        lines = [str(self.labels[i]).replace("T", " ")[:16]]
        for name, color, ys in self.series:
            if i < len(ys) and ys[i] is not None:
                cv.create_oval(x - 4, self._y(ys[i]) - 4, x + 4, self._y(ys[i]) + 4, fill=color, outline=PANEL,
                               width=2, tags="hover")
                lines.append(f"{name}: {self.fmt(ys[i])}")
        lines += [f"{k}: {self.fmt(v)}" for j, v, k in self.markers if j == i]
        f = tkfont.Font(font=self.F(8))
        tw = max(f.measure(t) for t in lines) + 12
        th = len(lines) * f.metrics("linespace") + 8
        bx = x + 10 if x + 10 + tw < w else x - 10 - tw
        cv.create_rectangle(bx, T, bx + tw, T + th, fill=BG, outline=EDGE, tags="hover")
        for k, t in enumerate(lines):
            cv.create_text(bx + 6, T + 4 + k * f.metrics("linespace"), text=t, anchor="nw", fill=TEXT,
                           font=self.F(8), tags="hover")


class WorkshopPage:
    def __init__(self, parent, app):
        self.app, F, px = app, app.F, app.px
        self.F = F
        self.frame = pg = tk.Frame(parent, bg=BG)
        head = tk.Frame(pg, bg=BG)
        head.pack(fill="x", padx=px(10), pady=(px(8), px(4)))
        tk.Label(head, text="⚗ The Warden's Workshop", fg=GOLD, bg=BG, font=F(13, "bold")).pack(side="left")
        self.status = tk.Label(head, text="", fg=MUTED, bg=BG, font=F(9))
        self.status.pack(side="left", padx=px(10))
        from dreadfox import controls
        self.hunt_btn = tk.Button(head, text="Hunt now…", bg=PANEL, fg=TEXT, font=F(10),
                                  command=lambda: controls.hunt_dialog(self.app, self.status))
        self.hunt_btn.pack(side="right")
        pw = tk.PanedWindow(pg, orient="horizontal", bg=BG, sashwidth=px(5), bd=0)
        pw.pack(fill="both", expand=True, padx=px(10), pady=(0, px(10)))
        left = tk.Frame(pw, bg=BG)
        right = tk.Frame(pw, bg=BG)
        pw.add(left, stretch="always", minsize=px(380))
        pw.add(right, stretch="always", minsize=px(380))
        self._build_tool(left)
        lp = tk.PanedWindow(left, orient="vertical", bg=BG, sashwidth=px(5), bd=0)
        lp.pack(fill="both", expand=True, pady=(px(6), 0))
        self.log_tv = self._table(lp, [("t", "Time"), ("who", "Who"), ("sym", "Ticker"), ("what", "What")],
                                  [60, 70, 60, 420], "Hunt log (live)")
        self.ev_tv = self._table(lp, [("when", "When"), ("who", "Who"), ("sym", "Ticker"), ("name", "Strategy"),
                                      ("score", "Score vs champion")], [80, 60, 60, 260, 130], "Evolutions")
        for tag, col in (("beats", "#7ed957"), ("named", GOLD), ("error", "#e0724a"), ("hunt", MUTED)):
            self.log_tv.tag_configure(tag, foreground=col)
            self.ev_tv.tag_configure(tag, foreground=col)
        self.ev_tv.bind("<<TreeviewSelect>>", lambda e: self._select())
        self.ev_tv.bind("<Double-1>", lambda e: self._results())
        self._build_detail(right)
        self.entries, self._seen, self.lab_last = {}, None, None
        self.tick()

    # ---------- widgets ----------
    def _table(self, pw, cols, widths, title):
        fr = tk.Frame(pw, bg=BG)
        tk.Label(fr, text=title, bg=BG, fg=GOLD, font=self.F(10, "bold"), anchor="w").pack(fill="x")
        inner = tk.Frame(fr, bg=BG)
        inner.pack(fill="both", expand=True)
        tv = ttk.Treeview(inner, columns=[c for c, _ in cols], show="headings", selectmode="browse")
        for (c, t), w in zip(cols, widths):
            tv.heading(c, text=t)
            tv.column(c, width=self.app.px(w), minwidth=self.app.px(30), stretch=True, anchor="w")
        sb = ttk.Scrollbar(inner, orient="vertical", command=tv.yview)
        tv.configure(yscrollcommand=sb.set)
        tv.pack(side="left", fill="both", expand=True)
        sb.pack(side="right", fill="y")
        pw.add(fr, stretch="always")
        cell_tooltips(tv, self.F)
        return tv

    def _build_tool(self, parent):
        F, px = self.F, self.app.px
        box = tk.Frame(parent, bg=PANEL, padx=px(10), pady=px(8))
        box.pack(fill="x")
        tk.Label(box, text="The tool: breed a strategy yourself (lab runs; Hand in… makes it a named challenger to crown)", bg=PANEL,
                 fg=GOLD, font=F(10, "bold")).grid(row=0, column=0, columnspan=4, sticky="w", pady=(0, px(4)))
        uni = sorted(t for t, a in game.cfg().get("assets", {}).items() if a.get("enabled", True))
        self.v_sym = tk.StringVar(value=uni[0] if uni else "")
        self.v_style = tk.StringVar(value="uptrend_swing")
        self.v_tf = tk.StringVar(value="1d")
        self.v_flt = tk.StringVar(value="none")

        def row(r, c, label, var, values, width=10, state="readonly"):
            tk.Label(box, text=label, bg=PANEL, fg=TEXT, font=F(9)).grid(row=r, column=c, sticky="w", padx=(0, px(4)))
            cb = ttk.Combobox(box, textvariable=var, values=values, width=width, state=state, font=F(9))
            cb.grid(row=r, column=c + 1, sticky="w", pady=px(2), padx=(0, px(10)))
            return cb
        row(1, 0, "Ticker", self.v_sym, uni, 8, "normal").bind("<<ComboboxSelected>>", lambda e: self._tfs())
        row(1, 2, "Style", self.v_style, list(evolve.STYLES), 14)
        self.cb_tf = row(2, 0, "Trade on", self.v_tf, recipes.TFS, 8)
        self.cb_flt = row(2, 2, "Trend filter", self.v_flt, ["none"] + recipes.TFS, 8)
        tk.Label(box, text="Indicator families (pick 2-4; uptrend_swing: one trend + oscillators; multi_tf: 2-3 timeframes, each with its own rules from these families, buying when they agree)", bg=PANEL,
                 fg=MUTED, font=F(8)).grid(row=3, column=0, columnspan=4, sticky="w", pady=(px(4), 0))
        lf = tk.Frame(box, bg=PANEL)
        lf.grid(row=4, column=0, columnspan=4, sticky="we")
        self.fams = tk.Listbox(lf, selectmode="multiple", height=5, bg=BG, fg=TEXT, selectbackground="#3a2a4f",
                               selectforeground=GOLD, font=F(9), activestyle="none", exportselection=False,
                               highlightthickness=1, highlightbackground=EDGE, relief="flat")
        for f, d in evolve.FAMILIES.items():
            self.fams.insert("end", f"{f:13} {d}")
        for i, f in enumerate(evolve.FAMILIES):
            if f in ("ma", "rsi", "bollinger"):
                self.fams.selection_set(i)
        sb = ttk.Scrollbar(lf, orient="vertical", command=self.fams.yview)
        self.fams.configure(yscrollcommand=sb.set)
        self.fams.pack(side="left", fill="x", expand=True)
        sb.pack(side="right", fill="y")
        bar = tk.Frame(box, bg=PANEL)
        bar.grid(row=5, column=0, columnspan=4, sticky="we", pady=(px(6), 0))
        self.btn_evolve = tk.Button(bar, text="Evolve", bg=GOLD, fg=BG, font=F(10, "bold"), command=self._evolve)
        self.btn_evolve.pack(side="left")
        self.btn_hand = tk.Button(bar, text="Hand in…", bg=BG, fg=TEXT, font=F(10), command=self._hand_in,
                                  state="disabled")
        self.btn_hand.pack(side="left", padx=px(6))
        tk.Button(bar, text="🗺 Treasure Map…", bg=BG, fg=GOLD, font=F(10),
                  command=self._treasure).pack(side="left", padx=(0, px(6)))
        self.tool_msg = tk.Label(bar, text="", bg=PANEL, fg=MUTED, font=F(9), anchor="w")
        self.tool_msg.pack(side="left", padx=px(6))
        self._tfs()

    def _treasure(self):
        """Mark your own buys and sells on the chart; the search finds the indicator combinations closest to them."""
        from dreadfox import treasure_page
        sym = self.v_sym.get().strip().upper()
        if sym:
            treasure_page.open_map(self.app, sym, self.v_tf.get() or "1d")

    def _build_detail(self, parent):
        F, px = self.F, self.app.px
        top = tk.Frame(parent, bg=BG)
        top.pack(fill="x")
        self.d_title = tk.Label(top, text="Select an evolution", bg=BG, fg=GOLD, font=F(12, "bold"), anchor="w")
        self.d_title.pack(side="left", fill="x", expand=True)
        tk.Button(top, text="Trades & results…", bg=PANEL, fg=TEXT, font=F(9),
                  command=self._results).pack(side="right")
        self.current = None
        self.d_text = tk.Label(parent, text="", bg=BG, fg=TEXT, font=F(9), anchor="w", justify="left")
        self.d_text.pack(fill="x")
        self.d_text.bind("<Configure>", lambda e: self.d_text.config(wraplength=max(100, e.width - 10)))
        charts = tk.PanedWindow(parent, orient="vertical", bg=BG, sashwidth=px(4), bd=0)
        charts.pack(fill="both", expand=True, pady=(px(4), 0))
        self.c_fit = LineChart(charts, F, "Fitness of the best strategy, by generation (in-sample score)",
                               fmt=lambda v: f"{v:,.1f}")
        self.c_px = LineChart(charts, F, "Price, with the strategy's buys ▲ and sells ▼")
        self.c_eq = LineChart(charts, F, "Return on this history: strategy vs buy & hold (%)",
                              fmt=lambda v: f"{v:+,.1f}%")
        for c, h in ((self.c_fit, 1), (self.c_px, 2), (self.c_eq, 2)):
            charts.add(c.wrap, stretch="always", minsize=px(60 * h))

    # ---------- data ----------
    def _tfs(self):
        data = backtest.data_for(self.v_sym.get().upper())
        ok = workshop.usable_tfs(data)
        self.cb_tf.config(values=ok or ["1d"])
        if self.v_tf.get() not in ok and ok:
            self.v_tf.set(ok[-1])
        self.cb_flt.config(values=["none"] + ok)

    def tick(self):
        if self.app.page == "workshop":
            self.load()
        self.app.root.after(3000, self.tick)

    def load(self, force=False):
        files = [workshop.EVENTS, workshop.DIR, workshop.LAB, self._status_file()]
        sig = tuple(f.stat().st_mtime if f.exists() else 0 for f in files)
        if not force and sig == self._seen:
            return
        self._seen = sig
        try:
            st = json.loads(self._status_file().read_text())
        except (OSError, ValueError):
            st = {}
        busy = st.get("state") == "hunting"
        prog = f" · {st.get('done', 0)}/{st.get('total', '?')} tickers" if st.get("total") else ""
        self.status.config(text=f"{st.get('state', 'idle')}: {st.get('detail', '')}{prog}",
                           fg=GOLD if busy else MUTED)
        self.hunt_btn.config(state="disabled" if busy else "normal", text="Hunting…" if busy else "Hunt now…")
        self.log_tv.delete(*self.log_tv.get_children())
        for e in reversed(workshop.events(300)):
            t = datetime.fromisoformat(e["ts"]).astimezone()
            tag = ("error",) if e.get("state") == "error" else ("beats",) if e.get("beats") else \
                ("named",) if e["cmd"] == "name" else ("hunt",) if e.get("by") == "hunt" else ()
            self.log_tv.insert("", "end", tags=tag, values=(f"{t:%H:%M:%S}", WHO.get(e.get("by"), e.get("by")),
                                                            e.get("symbol", ""), f"{e['cmd']}: {e.get('text', '')}"))
        sel = self.ev_tv.selection()
        self.ev_tv.delete(*self.ev_tv.get_children())
        self.entries = {}
        for r in workshop.lab_runs():
            k = f"L|{r['id']}"
            self.entries[k] = {**r, "where": {"fox": "the Fox's forge", "user": "your lab"}.get(r.get("by"), "lab")}
            name = (r.get("named") or {}).get("title") or r["rules"]
            self._ev_row(k, r["ts"], r.get("by", "user"), r["symbol"], name, r)
        days = sorted((d for d in workshop.DIR.glob("*") if d.is_dir()), reverse=True)[:5] if workshop.DIR.exists() else []
        for d in days:
            for f in sorted(d.glob("*.json")):
                try:
                    h = json.loads(f.read_text())
                except (OSError, ValueError):
                    continue
                for i, t in enumerate(h.get("tries", [])):
                    k = f"H|{h['day']}|{h['symbol']}|{i}"
                    named = h.get("named") if h.get("best") and h["best"].get("ts") == t.get("ts") else None
                    self.entries[k] = {**t, "symbol": h["symbol"], "named": named, "where": f"hunt for {h['day']}"}
                    self._ev_row(k, t.get("ts", ""), t.get("by", "owl"), h["symbol"],
                                 (named or {}).get("title") or t["rules"], t)
        if sel and self.ev_tv.exists(sel[0]):
            self.ev_tv.selection_set(sel[0])

    def _ev_row(self, k, ts, who, sym, name, r):
        try:
            when = f"{datetime.fromisoformat(ts).astimezone():%a %H:%M}"
        except ValueError:
            when = ""
        tag = ("beats",) if r.get("beats") else ()
        self.ev_tv.insert("", "end", iid=k, tags=tag, values=(when, WHO.get(who, who), sym, name,
                                                              f"{r.get('score')} vs {r.get('champion_score')}"))

    @staticmethod
    def _status_file():
        from dreadfox import warden_study
        return warden_study.STATUS

    # ---------- the selected evolution ----------
    def _select(self):
        sel = self.ev_tv.selection()
        if not sel or sel[0] not in self.entries:
            return
        self.show(self.entries[sel[0]])

    def _results(self):
        e = self.current
        if not e:
            return
        named = e.get("named") or {}
        open_results(self.app, e["symbol"], e["recipe"], named.get("title", ""), named.get("kind", ""),
                     named.get("comment", ""), e.get("where", ""))

    def show(self, e: dict):
        self.current = e
        r, sym = e["recipe"], e["symbol"]
        named = e.get("named") or {}
        icon = __import__("dreadfox.kinds", fromlist=["icon"]).icon(named.get("kind"), "⚗")
        self.d_title.config(text=f"{icon} {named.get('title') or 'unnamed strategy'} · {sym} · {e.get('where', '')}")
        txt = []
        if named.get("lore"):
            txt.append(named["lore"])
        txt.append(f"Rules: {recipes.describe(r)}")
        txt.append(f"Bred by {WHO.get(e.get('by'), e.get('by', 'owl'))} from {'+'.join(e.get('families', []))} on "
                   f"{e.get('tf')} bars" + (f", trend filter {','.join(e['filters'])}" if e.get("filters") else "")
                   + (f", style {e['style']}" if e.get("style", "free") != "free" else "")
                   + f": {e.get('evaluated', '?')} strategies over {e.get('generations', '?')} generations.")
        txt.append(f"Score {e.get('score')} (out-of-sample {e.get('oos')}) vs the champion's {e.get('champion_score')} "
                   f"on the same history → " + ("BEATS the champion" if e.get("beats") else "the champion holds")
                   + (f" · stage: {named['stage']}" if named.get("stage") else ""))
        if e.get("top"):
            txt.append("Runners-up: " + " | ".join(f"{t['fitness']}: {t['rules'][:70]}" for t in e["top"][1:4]))
        self.d_text.config(text="\n".join(txt))
        fit = e.get("fitness") or []
        self.c_fit.set(list(range(1, len(fit) + 1)), [("fitness", BLUE, fit)],
                       empty="no fitness record for this run (bred before the Workshop page existed)")
        try:
            data = backtest.data_for(sym)
            st = backtest.settings()
            m = backtest.run(r, data, start=backtest.WARMUP, oath=st["oath"], min_lock_pct=st["min_lock_pct"],
                             cost_bps=st["cost_bps"], keep_curve=True, hours=backtest.hours_of(r, st),
                             ext_cost_bps=st.get("ext_cost_bps", 0.0))
        except Exception as ex:
            self.c_px.set([], [], empty=f"could not replay: {ex}")
            self.c_eq.set([], [], empty="")
            return
        curve = m.get("curve") or []
        first = backtest.WARMUP
        labels = [c[0] for c in curve]
        marks = []
        for t in m["trade_list"]:
            marks.append((t["i_in"] - first, t["px_in"], "buy"))
            marks.append((t["i_out"] - first, t["px_out"], "sell"))
        if m.get("open_at"):
            marks.append((m["open_at"]["i"] - first, m["open_at"]["px"], "buy"))
        marks = [mk for mk in marks if 0 <= mk[0] < len(curve)]
        self.c_px.set(labels, [(sym, MUTED, [c[3] for c in curve])], marks, empty="no bars")
        self.c_eq.set(labels, [("strategy", BLUE, [c[1] for c in curve]), ("buy & hold", ORANGE, [c[2] for c in curve])],
                      empty="no bars")

    # ---------- actions ----------
    def _evolve(self):
        fams = [list(evolve.FAMILIES)[i] for i in self.fams.curselection()]
        if not fams:
            self.tool_msg.config(text="pick at least one family", fg="#e0904a")
            return
        sym, tf, style = self.v_sym.get().upper(), self.v_tf.get(), self.v_style.get()
        flt = [] if self.v_flt.get() == "none" else [self.v_flt.get()]
        self.btn_evolve.config(state="disabled", text="Breeding…")
        self.tool_msg.config(text=f"breeding {'+'.join(fams)} on {sym} {tf}…", fg=GOLD)

        def work():
            try:
                rec = workshop.lab_evolve(sym, fams, tf, flt, style)
                res = (rec, None)
            except Exception as ex:
                res = (None, str(ex))
            self.app.root.after(0, lambda: self._evolved(*res))
        threading.Thread(target=work, daemon=True).start()

    def _evolved(self, rec, err):
        self.btn_evolve.config(state="normal", text="Evolve")
        if err:
            self.tool_msg.config(text=err, fg="#e0904a")
            return
        self.lab_last = rec
        self.btn_hand.config(state="normal")
        self.tool_msg.config(text=(f"{rec['evaluated']} strategies in {rec['seconds']}s: score {rec['score']} vs champion "
                                   f"{rec['champion_score']}" + (" — beats it" if rec["beats"] else "")),
                             fg="#7ed957" if rec["beats"] else MUTED)
        self.load(force=True)
        k = f"L|{rec['id']}"
        if self.ev_tv.exists(k):
            self.ev_tv.selection_set(k)
            self.ev_tv.see(k)
        self.show({**rec, "where": "your lab"})

    def _hand_in(self):
        rec = self.lab_last
        if not rec:
            return
        root = self.app.root
        from dreadfox import kinds
        kind = kinds.kind_for(rec["symbol"])
        title = simpledialog.askstring("Hand in", f"{rec['symbol']} makes a {kinds.label(kind)} "
                                       f"({kinds.table()[kind][2]}).\nName the enchanted item (what the ticker is + what "
                                       "the strategy does):", parent=root)
        if not title:
            return
        lore = simpledialog.askstring("Hand in", "One line of lore: what does it do?", parent=root) or ""
        try:
            stage = workshop.lab_hand_in(rec["id"], title, kind, lore)
        except Exception as ex:
            self.tool_msg.config(text=str(ex), fg="#e0904a")
            return
        self.btn_hand.config(state="disabled")
        self.tool_msg.config(text=stage + " (see the Enchanted Items page)", fg=GOLD)
        self.load(force=True)

    def _hunt(self):
        import subprocess
        import sys
        from dreadfox.app import HERE
        self.hunt_btn.config(state="disabled", text="Hunting…")
        subprocess.Popen([sys.executable, "-m", "dreadfox.warden_study"], cwd=HERE.parent, start_new_session=True,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


# ---------------- the results window: one strategy on one ticker, in full ----------------

def _fmt(v, pct=False, sign=False):
    if v is None:
        return "–"
    if isinstance(v, (int, float)):
        s = f"{v:+,.2f}" if sign else f"{v:,.2f}" if isinstance(v, float) else f"{v:,}"
        return s + ("%" if pct else "")
    return str(v)


def _when(d):
    return str(d).replace("T", " ").replace(":00Z", "")[:16] if d else "–"


def open_results(app, sym: str, recipe: dict, title: str = "", kind: str = "", explanation: str = "",
                 where: str = ""):
    """A window with everything about a strategy's backtest on a ticker: stats vs the champion on the same
    history, the price with every buy and sell, its return vs buy & hold, and the list of trades."""
    F, px = app.F, app.px
    win = tk.Toplevel(app.root, bg=BG)
    win.title(f"Backtest results · {title or 'strategy'} · {sym}")
    win.geometry(f"{px(1150)}x{px(820)}")
    from dreadfox import kinds as _k
    icon = _k.icon(kind, "⚗")
    tk.Label(win, text=f"{icon} {title or 'Unnamed strategy'} ({_k.name_of(kind) if kind else 'strategy'}) on {sym}" + (f" · {where}" if where else ""),
             bg=BG, fg=GOLD, font=F(13, "bold"), anchor="w").pack(fill="x", padx=px(12), pady=(px(10), 0))
    info = tk.Label(win, bg=BG, fg=TEXT, font=F(9), anchor="w", justify="left")
    info.pack(fill="x", padx=px(12))
    info.bind("<Configure>", lambda e: info.config(wraplength=max(100, e.width - 10)))
    lines = []
    if explanation:
        lines.append(f"The owl: {explanation}")
    lines.append(f"Rules: {recipes.describe(recipe)}")
    info.config(text="\n".join(lines))

    data = backtest.data_for(sym)
    st = backtest.settings()
    try:
        m = backtest.run(recipe, data, start=backtest.WARMUP, oath=st["oath"], min_lock_pct=st["min_lock_pct"],
                         cost_bps=st["cost_bps"], keep_curve=True, hours=backtest.hours_of(recipe, st),
                         ext_cost_bps=st.get("ext_cost_bps", 0.0))
        s = workshop.stats(recipe, sym, data)
    except Exception as ex:
        tk.Label(win, text=f"Could not replay this strategy: {ex}", bg=BG, fg="#e0904a", font=F(10)).pack(pady=px(20))
        return win
    full = (s.get("strategy") or {}).get("full") or {}
    verdict = tk.Label(win, bg=PANEL, fg=TEXT, font=F(10, "bold"), anchor="w", justify="left", padx=px(10), pady=px(6))
    verdict.pack(fill="x", padx=px(12), pady=(px(6), px(4)))
    ch = (s.get("champion") or {}).get("full") or {}
    verdict.config(text=(
        f"{_when(full.get('from'))} → {_when(full.get('to'))} ({recipe.get('tf', '1d')} bars):  "
        f"{full.get('trades', 0)} trades · win rate {_fmt(full.get('win_rate'), True)} · total return "
        f"{_fmt(full.get('total_return_pct'), True, True)} vs buy & hold {_fmt(full.get('buy_hold_pct'), True, True)} · "
        f"max drawdown {_fmt(full.get('max_drawdown_pct'), True)}  |  champion ({s.get('champion_title')}) on the same "
        f"stretch: {_fmt(ch.get('total_return_pct'), True, True)} from {ch.get('trades', 0)} trades"))

    # stats table
    cols = [("row", ""), ("period", "Period"), ("trades", "Trades"), ("win", "Win rate"), ("avg", "Avg trade"),
            ("ret", "Total return"), ("dd", "Max drawdown"), ("pf", "Profit factor"), ("bh", "Buy & hold"),
            ("mkt", "In the market"), ("open", "Still open")]
    tv = ttk.Treeview(win, columns=[c for c, _ in cols], show="headings", height=4)
    for (c, t), w in zip(cols, [190, 230, 60, 75, 80, 95, 100, 95, 90, 95, 120]):
        tv.heading(c, text=t)
        tv.column(c, width=px(w), anchor="w", stretch=True)
    for label, who, part in (("Strategy: whole history", "strategy", "full"),
                             ("Strategy: in-sample (bred on)", "strategy", "in_sample"),
                             ("Strategy: out-of-sample (unseen)", "strategy", "out_of_sample"),
                             (f"Champion: {s.get('champion_title')}", "champion", "full")):
        r = ((s.get(who) or {}).get(part)) or {}
        o = r.get("open")
        tv.insert("", "end", values=(
            label, f"{_when(r.get('from'))} → {_when(r.get('to'))}", r.get("trades", 0), _fmt(r.get("win_rate"), True),
            _fmt(r.get("avg_trade_pct"), True, True), _fmt(r.get("total_return_pct"), True, True),
            _fmt(r.get("max_drawdown_pct"), True), _fmt(r.get("profit_factor")), _fmt(r.get("buy_hold_pct"), True, True),
            _fmt(r.get("exposure_pct"), True), f"{_fmt(o['unrealized_pct'], True, True)} ({o['bars']} bars)" if o else "–"))
    tv.pack(fill="x", padx=px(12))
    cell_tooltips(tv, F)

    # charts + trade list
    pw = tk.PanedWindow(win, orient="vertical", bg=BG, sashwidth=px(5), bd=0)
    pw.pack(fill="both", expand=True, padx=px(12), pady=px(8))
    c_px = LineChart(pw, F, "Price, with every buy ▲ and sell ▼")
    c_eq = LineChart(pw, F, "Return on this history: strategy vs buy & hold (%)", fmt=lambda v: f"{v:+,.1f}%")
    pw.add(c_px.wrap, stretch="always", minsize=px(150))
    pw.add(c_eq.wrap, stretch="always", minsize=px(120))
    curve = m.get("curve") or []
    first = backtest.WARMUP
    labels = [c[0] for c in curve]
    marks = []
    for t in m["trade_list"]:
        marks += [(t["i_in"] - first, t["px_in"], "buy"), (t["i_out"] - first, t["px_out"], "sell")]
    if m.get("open_at"):
        marks.append((m["open_at"]["i"] - first, m["open_at"]["px"], "buy"))
    marks = [x for x in marks if 0 <= x[0] < len(curve)]
    c_px.set(labels, [(sym, MUTED, [c[3] for c in curve])], marks, empty="no bars")
    c_eq.set(labels, [("strategy", BLUE, [c[1] for c in curve]), ("buy & hold", ORANGE, [c[2] for c in curve])],
             empty="no bars")
    tf = tk.Frame(pw, bg=BG)
    tk.Label(tf, text=f"Every trade ({len(m['trade_list'])} closed" + (", 1 still open" if m.get("open") else "") + ")",
             bg=BG, fg=GOLD, font=F(10, "bold"), anchor="w").pack(fill="x")
    inner = tk.Frame(tf, bg=BG)
    inner.pack(fill="both", expand=True)
    tcols = [("n", "#"), ("in", "Bought"), ("pin", "At"), ("out", "Sold"), ("pout", "At"), ("ret", "Return"),
             ("bars", "Bars held"), ("why", "Why it sold")]
    tt = ttk.Treeview(inner, columns=[c for c, _ in tcols], show="headings")
    for (c, t), w in zip(tcols, [40, 150, 80, 150, 80, 80, 80, 260]):
        tt.heading(c, text=t)
        tt.column(c, width=px(w), anchor="w", stretch=True)
    tt.tag_configure("win", foreground="#7ed957")
    tt.tag_configure("loss", foreground="#e0724a")
    for k, t in enumerate(m["trade_list"], 1):
        tt.insert("", "end", tags=("win" if t["ret_pct"] > 0 else "loss",), values=(
            k, _when(t["in"]), f"{t['px_in']:,.2f}", _when(t["out"]), f"{t['px_out']:,.2f}", f"{t['ret_pct']:+.2f}%",
            t["bars"], t["why"]))
    if m.get("open"):
        o = m["open"]
        tt.insert("", "end", values=("open", _when(o["in"]), f"{m['open_at']['px']:,.2f}" if m.get("open_at") else "",
                                     "still held", "", f"{o['unrealized_pct']:+.2f}%", o["bars"], "not sold yet"))
    sb = ttk.Scrollbar(inner, orient="vertical", command=tt.yview)
    tt.configure(yscrollcommand=sb.set)
    tt.pack(side="left", fill="both", expand=True)
    sb.pack(side="right", fill="y")
    cell_tooltips(tt, F)
    pw.add(tf, stretch="always", minsize=px(120))
    return win
