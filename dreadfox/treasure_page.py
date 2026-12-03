"""The 🗺 Treasure Map window (desktop): mark your buys ▲ and sells ▼ on a chart, then let the search find the
indicator combinations that land closest to them (dreadfox/treasure.py). The browser app has the same window
(web/app.js, treasureMap).

Left click places an arrow of the chosen kind (right click: a sell), clicking it again removes it. The mouse
wheel zooms, dragging moves along, the slider under the chart too.
"""
import threading
import tkinter as tk
import tkinter.font as tkfont
from tkinter import messagebox, ttk

from dreadfox import treasure
from dreadfox.theme import BG, EDGE, GOLD, MUTED, PANEL, TEXT, cell_tooltips

UP, DOWN, BUY, SELL, BLUE, ORANGE, GRID = "#5aa874", "#c0504a", "#7ed957", "#e0524a", "#6aa8e8", "#e0904a", "#2e2540"
L_, R_, T_, B_ = 64, 10, 10, 24


class TreasureMap:
    def __init__(self, app, sym: str, tf: str = "1d"):
        self.app, self.F, px = app, app.F, app.px
        self.win = tk.Toplevel(app.root, bg=BG)
        self.win.geometry(f"{px(1250)}x{px(1000)}")
        self.poll_id = None
        self.win.protocol("WM_DELETE_WINDOW", self.close)
        self.load(sym, tf)

    # ---------- data ----------
    def load(self, sym, tf):
        for w in self.win.winfo_children():
            w.destroy()
        self.sym, self.tf = sym.upper(), tf
        self.win.title(f"🗺 Treasure Map · {self.sym} · {tf}")
        try:
            d = treasure.chart(self.sym, tf)
        except Exception as e:
            tk.Label(self.win, text=f"Could not load {self.sym}: {e}", bg=BG, fg=ORANGE, font=self.F(10)).pack(pady=20)
            return
        if len(d["dates"]) < 2:
            tk.Label(self.win, text=f"No stored {tf} bars for {self.sym} yet.", bg=BG, fg=ORANGE,
                     font=self.F(10)).pack(pady=20)
            return
        self.d, self.n = d, len(d["dates"])
        self._ext = set(d.get("ext") or [])
        pos = {x: i for i, x in enumerate(d["dates"])}
        self.buys = {pos[x] for x in d["buys"] if x in pos}
        self.sells = {pos[x] for x in d["sells"] if x in pos}
        self.v0, self.v1 = max(0, self.n - 260), self.n - 1
        self.overlay, self.hover, self.drag, self.save_id, self.result = None, None, None, None, None
        self.mode = tk.StringVar(value="buy")
        self.live, self.live_seq = d.get("live"), 0
        self._build()
        self.show_live()
        if d.get("result"):
            self.show_result(d["result"])
        if (d.get("status") or {}).get("state") == "running":
            self.poll()

    def _build(self):
        F, px = self.F, self.app.px
        head = tk.Frame(self.win, bg=BG)
        head.pack(fill="x", padx=px(12), pady=(px(10), px(2)))
        tk.Label(head, text=f"🗺 Treasure Map · {self.sym}", bg=BG, fg=GOLD, font=F(13, "bold")).pack(side="left")
        self.v_tf = tk.StringVar(value=self.tf)
        cb = ttk.Combobox(head, textvariable=self.v_tf, values=self.d["tfs"], width=8, state="readonly", font=F(9))
        cb.pack(side="left", padx=px(8))
        cb.bind("<<ComboboxSelected>>", lambda e: self.load(self.sym, self.v_tf.get()))
        tk.Label(head, text=("24h: with pre-market, after-hours and overnight candles (shaded); fits may trade then too"
                             if self.tf.startswith("24h:") else
                             "regular hours only" + ("; pick 24h:" + self.tf + " for the extended-hours candles"
                                                     if "24h:" + self.tf in self.d["tfs"] else "")) if self.tf != "1d" else "",
                 bg=BG, fg=MUTED, font=F(9)).pack(side="left", padx=px(4))
        bar = tk.Frame(self.win, bg=BG)
        bar.pack(fill="x", padx=px(12), pady=px(2))
        for val, txt in (("buy", "▲ Buy"), ("sell", "▼ Sell"), ("erase", "✖ Erase")):
            tk.Radiobutton(bar, text=txt, value=val, variable=self.mode, indicatoron=False, bg=PANEL, fg=TEXT,
                           selectcolor=GOLD, activebackground=PANEL, font=F(10), padx=px(10), pady=px(3),
                           command=self.draw).pack(side="left", padx=(0, px(2)))
        for txt, cmd in (("＋", lambda: self.zoom(0.5)), ("－", lambda: self.zoom(2)), ("All", lambda: self.view(0, self.n - 1))):
            tk.Button(bar, text=txt, bg=PANEL, fg=TEXT, font=F(10), command=cmd).pack(side="left", padx=(px(6), 0))
        self.count = tk.Label(bar, text="", bg=BG, fg=MUTED, font=F(9))
        self.count.pack(side="left", padx=px(10))
        tk.Button(bar, text="Clear arrows…", bg=PANEL, fg=TEXT, font=F(9), command=self.clear).pack(side="right")
        tk.Label(self.win, text="Left click places the arrow (right click: a sell); click it again to remove it. Wheel zooms, "
                                "drag moves along. Mark every trade you would want in the stretch you mark: signals where "
                                "you put no arrow count against a fit.", bg=BG, fg=MUTED, font=F(8), anchor="w",
                 justify="left").pack(fill="x", padx=px(12))
        self.cv = tk.Canvas(self.win, bg="#120e19", height=px(380), highlightthickness=0, cursor="crosshair")
        self.cv.pack(fill="x", padx=px(12), pady=(px(4), 0))
        self.cv.bind("<Configure>", lambda e: self.draw())
        self.cv.bind("<ButtonPress-1>", self._press)
        self.cv.bind("<B1-Motion>", self._motion)
        self.cv.bind("<ButtonRelease-1>", self._release)
        self.cv.bind("<Button-3>", lambda e: self._place(self.index_at(e.x), "sell"))
        self.cv.bind("<Motion>", self._hover)
        self.cv.bind("<Leave>", lambda e: (setattr(self, "hover", None), self.draw()))
        self.cv.bind("<MouseWheel>", lambda e: self.zoom(1.25 if e.delta < 0 else 0.8, self.index_at(e.x)))
        self.cv.bind("<Button-4>", lambda e: self.zoom(0.8, self.index_at(e.x)))
        self.cv.bind("<Button-5>", lambda e: self.zoom(1.25, self.index_at(e.x)))
        self.pan = tk.Scale(self.win, from_=0, to=self.n - 1, orient="horizontal", showvalue=False, bg=BG,
                            troughcolor=PANEL, highlightthickness=0, command=lambda v: self.view(
                                int(float(v)) - (self.v1 - self.v0), int(float(v))))
        self.pan.pack(fill="x", padx=px(12))
        lv = tk.Frame(self.win, bg=PANEL, padx=px(8), pady=px(4))
        lv.pack(fill="x", padx=px(12), pady=(px(2), 0))
        self.live_lbl = tk.Label(lv, text="", bg=PANEL, fg=TEXT, font=F(9), anchor="w", justify="left")
        self.live_lbl.pack(fill="x")
        self.live_warn = tk.Label(lv, text="", bg=PANEL, fg=ORANGE, font=F(8), anchor="w", justify="left")
        self.live_warn.pack(fill="x")
        self.fit_lbl = tk.Label(lv, text="", bg=PANEL, fg=TEXT, font=F(8), anchor="w", justify="left")
        self.fit_lbl.pack(fill="x")
        for w in (self.live_lbl, self.live_warn, self.fit_lbl):
            w.bind("<Configure>", lambda e, w=w: w.config(wraplength=max(100, e.width - 10)))
        run = tk.Frame(self.win, bg=BG)
        run.pack(fill="x", padx=px(12), pady=px(4))
        tk.Label(run, text="Hit within", bg=BG, fg=TEXT, font=F(9)).pack(side="left")
        self.v_tol = tk.StringVar(value="2 bars")
        cb_tol = ttk.Combobox(run, textvariable=self.v_tol, values=["0 bars", "1 bar", "2 bars", "3 bars", "5 bars"],
                              width=7, state="readonly", font=F(9))
        cb_tol.pack(side="left", padx=(px(4), px(12)))
        cb_tol.bind("<<ComboboxSelected>>", lambda e: self.refresh_live())
        tk.Label(run, text="Search for", bg=BG, fg=TEXT, font=F(9)).pack(side="left")
        self.v_bud = tk.StringVar(value="1 min")
        ttk.Combobox(run, textvariable=self.v_bud, values=["30 s", "1 min", "3 min", "10 min"], width=7,
                     state="readonly", font=F(9)).pack(side="left", padx=(px(4), px(12)))
        self.go = tk.Button(run, text="Find my pattern", bg=GOLD, fg=BG, font=F(10, "bold"), command=self.search)
        self.go.pack(side="left")
        self.st = tk.Label(self.win, text="", bg=BG, fg=TEXT, font=F(9), anchor="w", justify="left")
        self.st.pack(fill="x", padx=px(12))
        self.st.bind("<Configure>", lambda e: self.st.config(wraplength=max(100, e.width - 10)))
        # results
        self.info = tk.Label(self.win, text="", bg=BG, fg=MUTED, font=F(8), anchor="w", justify="left")
        self.info.pack(fill="x", padx=px(12))
        self.info.bind("<Configure>", lambda e: self.info.config(wraplength=max(100, e.width - 10)))
        nb = ttk.Notebook(self.win)
        nb.pack(fill="both", expand=True, padx=px(12), pady=(px(2), px(10)))
        self.tv_y = self._table(nb, "Your trades (as marked)", [
            ("in", "Bought", 150), ("pin", "At", 80), ("out", "Sold", 150), ("pout", "At", 80), ("ret", "Return", 80),
            ("bars", "Bars", 60), ("note", "", 300)])
        self.tv_y.tag_configure("win", foreground="#7ed957")
        self.tv_y.tag_configure("loss", foreground="#e0724a")
        self.nb = nb
        self.tv = self._table(nb, "Closest fits: whole strategies", [
            ("n", "#", 30), ("match", "Match", 60), ("test", "Held-out", 70), ("bh_", "Buys hit", 70),
            ("sh", "Sells hit", 70), ("tr", "Trades", 60), ("ret", "Return", 70), ("bh", "Buy & hold", 80),
            ("dd", "Max DD", 60), ("rules", "Rules", 640)])
        self.tv.bind("<<TreeviewSelect>>", lambda e: self._pick())
        self.tv_b = self._table(nb, "Best buy rules on their own", [
            ("match", "Match", 60), ("test", "Held-out", 70), ("hit", "Hit", 50), ("sig", "Signals", 60),
            ("off", "Avg bars off", 80), ("rules", "All of these at a bar's close", 800)])
        self.tv_s = self._table(nb, "Best sell rules on their own", [
            ("match", "Match", 60), ("test", "Held-out", 70), ("hit", "Hit", 50), ("sig", "Signals", 60),
            ("off", "Avg bars off", 80), ("rules", "All of these at a bar's close", 800)])
        sv = tk.Frame(self.win, bg=BG)
        sv.pack(fill="x", padx=px(12), pady=(0, px(10)))
        self.save_btn = tk.Button(sv, text="Save the selected fit and hand it to the Warden", bg=PANEL, fg=TEXT, font=F(10),
                                  command=self.save, state="disabled")
        self.save_btn.pack(side="left")
        tk.Label(sv, text="the Warden names it and hands it to the Fox to forge (his reply is in the Warden chat)", bg=BG, fg=MUTED,
                 font=F(8)).pack(side="left", padx=px(8))

    def _table(self, nb, title, cols):
        fr = tk.Frame(nb, bg=BG)
        tv = ttk.Treeview(fr, columns=[c for c, _, _ in cols], show="headings", selectmode="browse")
        for c, t, w in cols:
            tv.heading(c, text=t)
            tv.column(c, width=self.app.px(w), anchor="w", stretch=c == "rules")
        sb = ttk.Scrollbar(fr, orient="vertical", command=tv.yview)
        tv.configure(yscrollcommand=sb.set)
        tv.pack(side="left", fill="both", expand=True)
        sb.pack(side="right", fill="y")
        cell_tooltips(tv, self.F)
        nb.add(fr, text=title)
        return tv

    # ---------- view ----------
    def _pw(self):
        return max(10, self.cv.winfo_width() - L_ - R_)

    def view(self, a, b):
        span = b - a
        a = max(0, min(a, self.n - 1 - span))
        b = min(self.n - 1, a + span)
        self.v0, self.v1 = a, b
        if int(self.pan.get()) != b:
            self.pan.set(b)
        self.draw()

    def zoom(self, f, at=None):
        span = self.v1 - self.v0
        ns = max(15, min(self.n - 1, round(span * f)))
        c = at if at is not None else (self.v0 + self.v1) // 2
        k = (c - self.v0) / (span or 1)
        a = round(c - ns * k)
        self.view(a, a + ns)

    def index_at(self, x):
        span = self.v1 - self.v0
        return max(self.v0, min(self.v1, round(self.v0 + (x - L_) / self._pw() * span)))

    # ---------- mouse ----------
    def _press(self, e):
        self.drag = {"x": e.x, "v0": self.v0, "v1": self.v1, "moved": False}

    def _motion(self, e):
        if not self.drag:
            return
        dx = e.x - self.drag["x"]
        if abs(dx) > 4:
            self.drag["moved"] = True
        if self.drag["moved"]:
            span = self.drag["v1"] - self.drag["v0"]
            shift = round(-dx / self._pw() * span)
            self.view(self.drag["v0"] + shift, self.drag["v0"] + shift + span)

    def _release(self, e):
        if self.drag and not self.drag["moved"]:
            self._place(self.index_at(e.x), self.mode.get())
        self.drag = None

    def _place(self, i, mode):
        if mode == "erase":
            self.buys.discard(i)
            self.sells.discard(i)
        else:
            mine, other = (self.sells, self.buys) if mode == "sell" else (self.buys, self.sells)
            if i in mine:
                mine.discard(i)
            else:
                mine.add(i)
                other.discard(i)
        self.draw()
        if self.save_id:
            self.win.after_cancel(self.save_id)
        self.save_id = self.win.after(500, self.save_marks)

    def save_marks(self):
        self.save_id = None
        ds = lambda s: [self.d["dates"][i] for i in sorted(s)]
        try:
            treasure.save_marks(self.sym, self.tf, ds(self.buys), ds(self.sells))
        except Exception as e:
            self.count.config(text=f"NOT saved: {e}", fg=ORANGE)
            return
        self.refresh_live()

    # ---------- live: your arrows as trades, and what already matches them ----------
    def refresh_live(self):
        self.live_seq += 1
        seq, sym, tf = self.live_seq, self.sym, self.tf
        ds = lambda s: [self.d["dates"][i] for i in sorted(s)]
        b, s, tol = ds(self.buys), ds(self.sells), int(self.v_tol.get().split()[0])

        def work():                                      # off the window's thread: only hand the result over
            try:
                r = treasure.live(sym, tf, b, s, tol)
            except Exception:
                r = None
            self._live_box = (seq, r)
        self._live_box = None
        threading.Thread(target=work, daemon=True).start()
        self._wait_live(seq)

    def _wait_live(self, seq):
        """Pick up the background result on the window's own thread (Tk must not be touched from another)."""
        if seq != self.live_seq:
            return                                       # a newer refresh took over
        box = self._live_box
        if box is None:
            try:
                self.win.after(80, lambda: self._wait_live(seq))
            except tk.TclError:
                pass                                     # the window was closed
            return
        if box[0] == seq and self.win.winfo_exists():
            self.live = box[1]
            self.show_live()

    def show_live(self):
        o = (self.live or {}).get("outcome")
        f = lambda v, d=2: "–" if v is None else f"{v:+.{d}f}%"
        for x in self.tv_y.get_children():
            self.tv_y.delete(x)
        if not o or (not o["count"] and not o["open"]):
            self.live_lbl.config(text="Your trades show here as you mark them: each ▲ is paired with the next ▼ "
                                      "(filled at that bar's open, after costs).", fg=MUTED)
            self.live_warn.config(text="")
            self.fit_lbl.config(text="")
            self.draw()
            return
        txt = f"Your trades: {o['count']} closed"
        if o["count"]:
            txt += (f" ({o['wins']} won, {o['win_rate']}%) · average {f(o['avg_pct'])} · compounded "
                    f"{f(o['compound_pct'], 1)}")
        if o.get("buy_hold_pct") is not None:
            txt += f" vs buy & hold {f(o['buy_hold_pct'], 1)} ({str(o['from'])[:16]} → {str(o['to'])[:16]})"
        if o["count"]:
            txt += f" · best {f(o['best_pct'], 1)} · worst {f(o['worst_pct'], 1)} · held {o['avg_bars']} bars on average"
        if o["open"]:
            txt += f" · 1 still open: {f(o['open']['unrealized_pct'], 1)}" + (
                f" (all in, counting it: {f(o['with_open_pct'], 1)})" if o.get("with_open_pct") is not None else "")
        self.live_lbl.config(text=txt, fg=TEXT)
        warn = []
        if o["below_cost"]:
            warn.append(f"{o['below_cost']} sold below cost (dashed line): under the Oath the Fox would keep holding those instead.")
        if o["unused"]:
            warn.append(f"{o['unused']} arrow(s) unused: a ▲ while already holding or a ▼ while out.")
        self.live_warn.config(text="  ".join(warn))
        fits = []
        for side, key in (("▲ buys", "buy_fit"), ("▼ sells", "sell_fit")):
            rs = (self.live or {}).get(key) or []
            if rs:
                fits.append(f"{side}:\n" + "\n".join(f"   {x['match']:.2f} ({x['hit']}/{x['arrows']} hit, {x['signals']} signals)  "
                                                      + " & ".join(x["rules"]) for x in rs[:5]))
        self.fit_lbl.config(text=("Already matching (quick look at single conditions and pairs, updated as you mark; "
                                  "Find my pattern searches millions more)\n" + "\n".join(fits)) if fits else "")
        for x in o["trades"]:
            self.tv_y.insert("", "end", tags=("win" if x["ret_pct"] > 0 else "loss",), values=(
                str(x["in"]).replace("T", " ")[:16], f"{x['px_in']:,.2f}", str(x["out"]).replace("T", " ")[:16],
                f"{x['px_out']:,.2f}", f(x["ret_pct"]), x["bars"], "sold below cost: the Oath would hold" if x["below_cost"] else ""))
        if o["open"]:
            self.tv_y.insert("", "end", values=(str(o["open"]["in"]).replace("T", " ")[:16], f"{o['open']['px_in']:,.2f}",
                                                "still open", "", f(o["open"]["unrealized_pct"]), o["open"]["bars"], ""))
        self.draw()

    def clear(self):
        if messagebox.askyesno("Treasure Map", "Remove every arrow on this chart?", parent=self.win):
            self.buys.clear()
            self.sells.clear()
            self.draw()
            self.save_marks()

    def _hover(self, e):
        self.hover = self.index_at(e.x)
        self.draw()

    # ---------- drawing ----------
    def draw(self):
        cv = self.cv
        if not hasattr(self, "d"):
            return
        cv.delete("all")
        W, H = cv.winfo_width(), cv.winfo_height()
        if W < 80 or H < 60:
            return
        d, a, b = self.d, self.v0, self.v1
        span = max(1, b - a)
        lo = min(d["l"][a:b + 1])
        hi = max(d["h"][a:b + 1])
        pad = (hi - lo) * 0.08 or 1
        lo, hi = lo - pad, hi + pad
        X = lambda i: L_ + self._pw() * (i - a) / span
        Y = lambda v: T_ + (H - T_ - B_) * (1 - (v - lo) / (hi - lo))
        f8 = self.F(8)
        for k in range(5):
            v = lo + (hi - lo) * k / 4
            cv.create_line(L_, Y(v), W - R_, Y(v), fill=GRID)
            cv.create_text(L_ - 6, Y(v), text=f"{v:,.2f}", anchor="e", fill=MUTED, font=f8)
        for k in range(5):
            i = round(a + span * k / 4)
            cv.create_text(X(i), H - B_ / 2, text=str(d["dates"][i]).replace("T", " ")[:16], fill=MUTED, font=f8,
                           anchor="w" if k == 0 else "e" if k == 4 else "center")
        if d["warmup"] > a:
            cv.create_rectangle(L_, T_, X(min(d["warmup"], b)), H - B_, fill="#1a1524", outline="")
        ext = self._ext                                   # pre-market / after-hours / overnight: shaded
        if ext:
            hw = self._pw() / (span + 1) / 2
            i = a
            while i <= b:
                if i in ext:
                    j = i
                    while j + 1 <= b and j + 1 in ext:
                        j += 1
                    cv.create_rectangle(max(L_, X(i) - hw), T_, min(W - R_, X(j) + hw), H - B_, fill="#151d2b",
                                        outline="")
                    i = j + 1
                else:
                    i += 1
        bw = self._pw() / (span + 1)
        if bw >= 3:
            for i in range(a, b + 1):
                col = UP if d["c"][i] >= d["o"][i] else DOWN
                x = X(i)
                cv.create_line(x, Y(d["h"][i]), x, Y(d["l"][i]), fill=col)
                w = max(1, bw * 0.6) / 2
                y1, y2 = Y(max(d["o"][i], d["c"][i])), Y(min(d["o"][i], d["c"][i]))
                cv.create_rectangle(x - w, y1, x + w, max(y2, y1 + 1), fill=col, outline=col)
        else:
            pts = [c for i in range(a, b + 1) for c in (X(i), Y(d["c"][i]))]
            cv.create_line(*pts, fill="#cfd8e3", width=1.5)

        def tri(x, y, up, fill, outline, s=7):
            if up:
                p = (x, y + 3, x - s, y + 3 + s * 1.6, x + s, y + 3 + s * 1.6)
            else:
                p = (x, y - 3, x - s, y - 3 - s * 1.6, x + s, y - 3 - s * 1.6)
            cv.create_polygon(*p, fill=fill, outline=outline, width=2)
        o = (self.live or {}).get("outcome")
        if o:                                            # your arrows as trades: a line from each buy to its sell
            for x in o["trades"]:
                if x["i_out"] >= a and x["i_in"] <= b:
                    cv.create_line(X(x["i_in"]), Y(x["px_in"]), X(x["i_out"]), Y(x["px_out"]), width=1.5,
                                   fill="#5f9e4a" if x["ret_pct"] > 0 else "#a8473f",
                                   dash=(4, 3) if x["below_cost"] else None)
            if o["open"] and o["open"]["i_in"] <= b:
                cv.create_line(X(o["open"]["i_in"]), Y(o["open"]["px_in"]), X(self.n - 1), Y(d["c"][self.n - 1]),
                               fill="#a8843a", dash=(2, 4), width=1.5)
        for m in self.overlay or []:
            i = m.get("i")
            if i is not None and a <= i <= b:
                up = m["kind"] == "buy"
                tri(X(i), Y(d["l"][i]) + 16 if up else Y(d["h"][i]) - 16, up, "", BLUE if up else ORANGE, 6)
        for i in self.buys:
            if a <= i <= b:
                tri(X(i), Y(d["l"][i]), True, BUY, "#0d0a12")
        for i in self.sells:
            if a <= i <= b:
                tri(X(i), Y(d["h"][i]), False, SELL, "#0d0a12")
        if self.hover is not None and a <= self.hover <= b:
            i = self.hover
            x = X(i)
            cv.create_line(x, T_, x, H - B_, fill=MUTED, dash=(2, 3))
            lines = [str(d["dates"][i]).replace("T", " ")[:16], f"O {d['o'][i]:,.2f}  H {d['h'][i]:,.2f}",
                     f"L {d['l'][i]:,.2f}  C {d['c'][i]:,.2f}"] + (["▲ your buy"] if i in self.buys else []) + \
                (["▼ your sell"] if i in self.sells else [])
            f = tkfont.Font(font=f8)
            tw = max(f.measure(t) for t in lines) + 12
            th = len(lines) * f.metrics("linespace") + 8
            bx = x + 12 if x + 12 + tw < W else x - 12 - tw
            cv.create_rectangle(bx, T_, bx + tw, T_ + th, fill=BG, outline=EDGE)
            for k, t in enumerate(lines):
                cv.create_text(bx + 6, T_ + 4 + k * f.metrics("linespace"), text=t, anchor="nw", fill=TEXT, font=f8)
        self.count.config(fg=MUTED, text=f"{len(self.buys)} buys ▲ · {len(self.sells)} sells ▼"
                          + (" · hollow = the selected strategy's trades" if self.overlay else ""))

    # ---------- search ----------
    def search(self):
        if len(self.buys) < 3:
            messagebox.showinfo("Treasure Map", "Mark at least 3 buys ▲ first (sells ▼ too, ideally).", parent=self.win)
            return
        if self.save_id:
            self.win.after_cancel(self.save_id)
        self.save_marks()
        bud = {"30 s": 30, "1 min": 60, "3 min": 180, "10 min": 600}[self.v_bud.get()]
        tol = int(self.v_tol.get().split()[0])
        try:
            treasure.start(self.sym, self.tf, bud, tol)
        except Exception as e:
            messagebox.showerror("Treasure Map", str(e), parent=self.win)
            return
        self.poll()

    def poll(self):
        self.go.config(state="disabled")
        s = treasure.status(self.sym, self.tf)
        if s.get("state") == "running":
            best = "".join(f"\nbest {side} so far ({rs[0]['match']:.3f}): {' & '.join(rs[0]['rules'])}"
                           for side, rs in (s.get("best") or {}).items() if rs)
            self.st.config(fg=TEXT, text=f"⛏ {s.get('stage', '')}" + (f" ({s['side']} rules)" if s.get("side") else "")
                           + f" · {s.get('tested', 0):,} combinations tried"
                           + (f" · {s['rate']:,}/s" if s.get("rate") else "")
                           + (f" · {s['library']:,} conditions" if s.get("library") else "")
                           + (f" · {round(s['elapsed'])} of {s.get('budget_s')} s" if s.get("elapsed") is not None else "")
                           + best)
            self.poll_id = self.win.after(1000, self.poll)
            return
        self.poll_id = None
        self.go.config(state="normal")
        if s.get("state") == "failed":
            self.st.config(fg=ORANGE, text=s.get("error", "failed"))
            return
        if s.get("state") == "done":
            self.st.config(fg=TEXT, text=f"done: {s.get('tested', 0):,} combinations in {s.get('seconds')} s "
                                         f"({s.get('rate', 0):,}/s)")
            try:
                r = treasure.chart(self.sym, self.tf).get("result")
                if r:
                    self.show_result(r)
            except Exception:
                pass

    def show_result(self, r):
        self.result = r
        self.info.config(text=f"{r.get('tested', 0):,} combinations of {r['library']:,} conditions tried in {r.get('seconds')} s"
                         f" · judged {str(r['from'])[:16]} → {str(r['to'])[:16]} · a hit = within {r['tol']} bar(s)"
                         + (f" · arrows from {str(r['holdout_from'])[:16]} were held out (never seen by the search)"
                            if r.get("holdout_from") else " · too few arrows to hold some out (6+ needed)")
                         + (f" · {r['ignored_early']} arrow(s) in the warm-up stretch ignored" if r.get("ignored_early") else "")
                         + ". Select a row to see its trades (hollow) over your arrows.")
        m = lambda x: f"{x['hit']}/{x['arrows']}" if x else "–"
        f = lambda v, p=False: "–" if v is None else (f"{v:+.1f}%" if p else f"{v:.3f}")
        for tv in (self.tv, self.tv_b, self.tv_s):
            tv.delete(*tv.get_children())
        for k, s in enumerate(r.get("strategies") or []):
            self.tv.insert("", "end", iid=str(k), values=(
                k + 1, f(s["match"]), f(s.get("test_match")), m(s.get("buys")), m(s.get("sells")),
                f"{s['trades']}" + ("+1" if s.get("open") else ""), f(s.get("total_return_pct"), True),
                f(s.get("buy_hold_pct"), True), f"{s.get('max_drawdown_pct', 0):.1f}%", s["rules"]))
        for tv, key in ((self.tv_b, "buy_rules"), (self.tv_s, "sell_rules")):
            for x in r.get(key) or []:
                tv.insert("", "end", values=(f(x["match"]), f((x.get("test") or {}).get("match")),
                                             f"{round(x['recall'] * 100)}%", x["signals"], f"{x['avg_off']:.1f}",
                                             "  &  ".join(x["rules"])))
        if r.get("strategies"):
            self.tv.selection_set("0")

    def _pick(self):
        sel = self.tv.selection()
        if not sel or not self.result:
            return
        self.overlay = self.result["strategies"][int(sel[0])]["marks"]
        self.save_btn.config(state="normal")
        self.draw()

    def save(self):
        sel = self.tv.selection()
        if not sel:
            return
        try:
            rec = treasure.save(self.sym, self.tf, int(sel[0]) + 1)
        except Exception as e:
            messagebox.showerror("Treasure Map", str(e), parent=self.win)
            return
        messagebox.showinfo("Treasure Map", treasure.saved_message(rec), parent=self.win)

    def close(self):
        if self.poll_id:
            self.win.after_cancel(self.poll_id)
        if self.save_id:
            self.win.after_cancel(self.save_id)
            self.save_marks()
        self.win.destroy()


def open_map(app, sym: str, tf: str = "1d"):
    return TreasureMap(app, sym, tf)
