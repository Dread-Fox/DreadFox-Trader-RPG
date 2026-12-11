"""The desktop Inventory's "Active enchanted items" list: one row per item ON a ticker; a row opens to the item's
live chart (dreadfox/item_chart.py, the same data the browser app draws): candles, its backtest's buys ▲ and
sells ▼, every indicator and rule it runs on, each rule's state bar by bar and its live values now."""
import queue
import threading
import tkinter as tk

from dreadfox import item_chart

BG, PANEL, PANE = "#0d0a12", "#17121f", "#16111f"
CHART_BG, GRID, MUTED, TEXT, GOLD = "#120e19", "#2e2540", "#a08f9f", "#e8d9b0", "#d9a441"
UP, DOWN, YES, NO, NA = "#5fbf6a", "#d0584f", "#3fa34d", "#3a1d24", "#2a2433"
REFRESH_MS = 60000


def _num(v, d=2):
    return "–" if v is None else f"{v:,.{d}f}"


def _when(t):
    return str(t or "–").replace("T", " ")[:16]


class ActiveItems:
    """A frame (placed on the Inventory canvas) listing the active items; rows open to their live charts."""

    def __init__(self, master, F, on_size=None):
        self.F, self.on_size = F, on_size
        self.frame = tk.Frame(master, bg=PANEL, highlightbackground="#5a4a3f", highlightthickness=2)
        tk.Label(self.frame, text="🗡 Active enchanted items", bg=PANEL, fg=GOLD, font=F(10, "bold"),
                 anchor="w").pack(fill="x", padx=6, pady=(4, 0))
        self.intro = tk.Label(self.frame, bg=PANEL, fg=MUTED, font=F(9), anchor="w", justify="left", text=(
            "Every item that is ON a ticker now. Open one for its live chart: the bars the item watcher reads, its "
            "backtest's buys ▲ and sells ▼, every indicator and rule it runs on (green = the rule holds at that "
            "bar) and the state of each rule at the last closed bar. Refreshes every minute while open."))
        self.intro.pack(fill="x", padx=6)
        self.list = tk.Frame(self.frame, bg=PANEL)
        self.list.pack(fill="x", padx=6, pady=(2, 6))
        self.status = tk.Label(self.list, text="loading…", bg=PANEL, fg=MUTED, font=F(9), anchor="w")
        self.status.pack(fill="x")
        self.rows, self.keys, self.n = {}, None, 240
        self.q = queue.Queue()
        self.width = 600
        self.frame.after(200, self._poll)
        self._load_list()

    # ---- background work, results handed back through a queue (Tk calls stay on the main thread) ----
    def _bg(self, fn, done):
        def run():
            try:
                self.q.put((done, fn(), None))
            except Exception as e:                       # noqa: BLE001
                self.q.put((done, None, e))
        threading.Thread(target=run, daemon=True).start()

    def _poll(self):
        if not self.frame.winfo_exists():
            return
        try:
            while True:
                done, res, err = self.q.get_nowait()
                done(res, err)
        except queue.Empty:
            pass
        self.frame.after(200, self._poll)

    def set_width(self, w):
        w = max(360, int(w))
        if abs(w - self.width) > 8:
            self.width = w
            self.intro.config(wraplength=w - 20)
            for r in self.rows.values():
                if r["open"] and r.get("view"):
                    self._render(r)

    def _load_list(self):
        self._bg(item_chart.active, self._got_list)
        self.frame.after(REFRESH_MS, self._tick)

    def _tick(self):
        if not self.frame.winfo_exists():
            return
        self._load_list()
        for r in self.rows.values():
            if r["open"]:
                self._load_chart(r, quiet=True)

    def _got_list(self, items, err):
        if err:
            self.status.config(text=f"could not list the items: {err}")
            return
        keys = [f"{a['gid']}|{a['symbol']}" for a in items]
        if keys == self.keys:
            for a in items:
                self._title(self.rows[f"{a['gid']}|{a['symbol']}"], a)
            return
        self.keys = keys
        self.status.config(text="" if items else "No enchanted item is ON a ticker right now.")
        for k in list(self.rows):
            if k not in keys:
                self.rows.pop(k)["box"].destroy()
        for a in items:
            k = f"{a['gid']}|{a['symbol']}"
            if k not in self.rows:
                box = tk.Frame(self.list, bg=PANEL)
                head = tk.Label(box, bg=PANEL, font=self.F(10, "bold"), anchor="w", cursor="hand2", justify="left")
                head.pack(fill="x")
                body = tk.Frame(box, bg=PANEL)
                r = {"k": k, "gid": a["gid"], "sym": a["symbol"], "box": box, "head": head, "body": body,
                     "open": False, "view": None}
                head.bind("<Button-1>", lambda e, r=r: self._toggle(r))
                self.rows[k] = r
            self._title(self.rows[k], a)
        for k in keys:                                   # keep the list's order
            self.rows[k]["box"].pack_forget()
        for k in keys:
            self.rows[k]["box"].pack(fill="x", pady=1)
        self._sized()

    def _title(self, r, a):
        tr = a.get("open_trade")
        r["head"].config(fg=GOLD if tr else TEXT, text=(
            f"{'▾' if r['open'] else '▸'} {a['icon']} {a['symbol']} · {a['title']}  [{a['tf']}]"
            + ("  👑 champion" if a.get("champion") else "")
            + (f"  · holding {float(tr['qty']):g} @ {float(tr['entry']):.2f}" if tr else "  · waiting for its buy signal")))
        r["meta"] = a

    def _toggle(self, r):
        r["open"] = not r["open"]
        self._title(r, r["meta"])
        if r["open"]:
            r["body"].pack(fill="x", pady=(2, 8))
            self._load_chart(r)
        else:
            r["body"].pack_forget()
        self._sized()

    def _sized(self):
        if self.on_size:
            self.frame.after_idle(self.on_size)

    def _load_chart(self, r, quiet=False):
        if not quiet:
            for w in r["body"].winfo_children():
                w.destroy()
            tk.Label(r["body"], text=f"Replaying {r['sym']} with its latest bars…", bg=PANEL, fg=MUTED,
                     font=self.F(9), anchor="w").pack(fill="x")
            self._sized()
        n = self.n
        self._bg(lambda: item_chart.chart(r["gid"], r["sym"], n), lambda v, e, r=r: self._got_chart(r, v, e))

    def _got_chart(self, r, v, err):
        if not r["open"] or not r["box"].winfo_exists():
            return
        if err:
            for w in r["body"].winfo_children():
                w.destroy()
            tk.Label(r["body"], text=f"Could not chart it: {err}", bg=PANEL, fg=DOWN, font=self.F(9),
                     anchor="w").pack(fill="x")
            self._sized()
            return
        r["view"] = v
        self._render(r)

    # ---- the chart ----
    def _render(self, r):
        v, body, F = r["view"], r["body"], self.F
        for w in body.winfo_children():
            w.destroy()
        lv, st, tr = v["live"], v.get("stats") or {}, v.get("open_trade")
        top = tk.Frame(body, bg=PANEL)
        top.pack(fill="x")
        txt = (f"Last closed bar {_when(lv['bar'])} · close {_num(lv['close'])} · buy signal now: "
               f"{'YES' if lv['entry_now'] else 'no'} · sell signal now: {'YES' if lv['exits_now'] else 'no'}")
        if tr:
            txt += f" · holding {float(tr['qty']):g} @ {float(tr['entry']):.2f} for {tr.get('bars', 0)} bars"
            if tr.get("pending_exit"):
                txt += f" · selling: {tr['pending_exit']}"
        tk.Label(top, text=txt, bg=PANEL, fg=TEXT, font=F(9, "bold"), anchor="w", justify="left",
                 wraplength=self.width - 260).pack(side="left", fill="x", expand=True)
        for n in (600, 240, 120):
            b = tk.Label(top, text=f"{n} bars", bg=GOLD if self.n == n else "#2a2238", fg=BG if self.n == n else TEXT,
                         font=F(9), padx=6, cursor="hand2")
            b.pack(side="right", padx=2)
            b.bind("<Button-1>", lambda e, n=n, r=r: self._set_n(n, r))
        W = self.width - 16
        g = self._layout(v, W)
        cv = tk.Canvas(body, width=W, height=g["H"], bg=CHART_BG, highlightthickness=0)
        cv.pack(anchor="w", pady=4)
        self._draw(cv, v, W, g)
        tk.Label(body, bg=PANEL, fg=MUTED, font=F(9), anchor="w", justify="left", wraplength=W, text=(
            f"Backtest {_when(st.get('from'))} → {_when(st.get('to'))}: {st.get('trades') or 0} trades · win rate "
            f"{st.get('win_rate', '–')}% · return {_num(st.get('total_return_pct'), 1)}% vs buy & hold "
            f"{_num(st.get('buy_hold_pct'), 1)}% · max drawdown {st.get('max_drawdown_pct', '–')}%. "
            f"Rules: {v['rules_text']}")).pack(fill="x")
        tbl = tk.Frame(body, bg=PANEL)
        tbl.pack(fill="x", pady=(4, 0))
        for c_, h in enumerate(("Rule", "Now", "Live values", "What it checks")):
            tk.Label(tbl, text=h, bg=PANEL, fg=MUTED, font=F(9, "bold"), anchor="w").grid(row=0, column=c_, sticky="w",
                                                                                          padx=4)
        wl = max(160, (W - 260) // 2)
        for i, c in enumerate(v["conditions"], 1):
            role = ("↘ " if c["side"] == "sell" else "") + c["role"] + (f" [{c['tf']}]" if c["tf"] != v["tf"] else "")
            now = "?" if c["now"] is None else "✓ holds" if c["now"] else "✗ not yet"
            col = MUTED if c["now"] is None else YES if c["now"] else DOWN
            for c_, (t, fg, wrap) in enumerate(((role, TEXT, 0), (now, col, 0), (c["live"], TEXT, wl),
                                                (c["words"], MUTED, wl))):
                tk.Label(tbl, text=t, bg=PANEL, fg=fg, font=F(9, "bold" if c_ == 1 else ""), anchor="w",
                         justify="left", wraplength=wrap).grid(row=i, column=c_, sticky="nw", padx=4, pady=1)
        self._sized()

    def _set_n(self, n, r):
        self.n = n
        self._load_chart(r)

    @staticmethod
    def _layout(v, W):
        L, R, PH, SH, QH, G = 118, 62, 300, 13, 92, 10
        n = len(v["labels"])
        top2 = PH + G
        top3 = top2 + (1 + len(v["conditions"])) * SH + G
        H = top3 + len(v["panes"]) * (QH + G) + 18
        return {"L": L, "R": R, "PH": PH, "SH": SH, "QH": QH, "G": G, "top2": top2, "top3": top3, "H": H, "n": n,
                "X": lambda i: L + (W - L - R) * (i + 0.5) / n, "bw": max(1.0, (W - L - R) / n * 0.7)}

    def _draw(self, cv, v, W, g):
        F = self.F
        L, R, PH, SH, QH, G, n, X, bw = g["L"], g["R"], g["PH"], g["SH"], g["QH"], g["G"], g["n"], g["X"], g["bw"]
        px = [x for x in v["high"] + v["low"] + [y for o in v["overlays"] for y in o["data"]]
              + [ln["px"] for ln in v["lines"]] if x is not None]
        lo, hi = min(px), max(px)
        pad = (hi - lo) * 0.05 or 1
        lo, hi = lo - pad, hi + pad

        def Y(p):
            return 8 + (PH - 16) * (1 - (p - lo) / (hi - lo))
        for k in range(5):
            p = lo + (hi - lo) * k / 4
            cv.create_line(L, Y(p), W - R, Y(p), fill=GRID)
            cv.create_text(W - R + 4, Y(p), text=_num(p), fill=MUTED, font=F(8), anchor="w")
        cv.create_text(6, 10, text=f"{v['symbol']} {v['tf']}", fill=TEXT, font=F(9, "bold"), anchor="nw")
        for k, o in enumerate(v["overlays"]):
            cv.create_text(6, 26 + k * 13, text=o["name"][:20], fill=o["color"], font=F(8), anchor="nw")
        for i in range(n):
            o_, c_ = v["open"][i], v["close"][i]
            col = UP if c_ >= o_ else DOWN
            x = X(i)
            cv.create_line(x, Y(v["high"][i]), x, Y(v["low"][i]), fill=col)
            y1, y2 = Y(max(o_, c_)), Y(min(o_, c_))
            cv.create_rectangle(x - bw / 2, y1, x + bw / 2, max(y2, y1 + 1), fill=col, outline=col)

        def poly(data, Yf, color, w=1.6):
            seg = []
            for i, y in enumerate(data):
                if y is None:
                    if len(seg) >= 4:
                        cv.create_line(*seg, fill=color, width=w)
                    seg = []
                    continue
                seg += [X(i), Yf(y)]
            if len(seg) >= 4:
                cv.create_line(*seg, fill=color, width=w)
        for o in v["overlays"]:
            poly(o["data"], Y, o["color"])
        ly, lx = -99, 0                                  # labels of close lines step sideways
        for ln in sorted(v["lines"], key=lambda x: -x["px"]):
            y = Y(ln["px"])
            lx = lx + 230 if abs(y - ly) < 12 else 0
            ly = y
            cv.create_line(L, y, W - R, y, fill=ln["color"], dash=(5, 4))
            cv.create_text(L + 4 + lx, y - 3, text=ln["name"], fill=ln["color"], font=F(8), anchor="sw")
        for m in v["marks"]:
            x, y = X(m["i"]), Y(m["px"])
            if m["kind"] == "buy":
                cv.create_polygon(x - 6, y + 13, x + 6, y + 13, x, y + 3, fill="#7ed957", outline=BG)
            else:
                cv.create_polygon(x - 6, y - 13, x + 6, y - 13, x, y - 3, fill="#e0524a", outline=BG)
        cw = (W - L - R) / n

        def strip(label, states, y, strong=False):
            cv.create_text(L - 6, y + SH / 2, text=label[:20], fill=GOLD if strong else "#cbbfd6", font=F(8),
                           anchor="e")
            for i, b in enumerate(states):
                fill = NA if b is None else (GOLD if strong else YES) if b else NO
                cv.create_rectangle(L + cw * i, y + 1, L + cw * (i + 1) - 0.4, y + SH - 1, fill=fill, outline="")
        strip(f"BUY ({v['agree']} votes)" if v.get("agree") else "BUY (all rules)", v["entry"], g["top2"], True)
        for k, c in enumerate(v["conditions"]):
            strip(("↘ " if c["side"] == "sell" else "") + c["role"], c["states"], g["top2"] + (k + 1) * SH)
        for k, p in enumerate(v["panes"]):
            y0 = g["top3"] + k * (QH + G)
            vals = [x for s in p["series"] for x in s["data"] if x is not None] + p["levels"]
            if not vals:
                continue
            a, b = min(vals), max(vals)
            pd = (b - a) * 0.08 or 1
            a, b = a - pd, b + pd

            def Yq(q, y0=y0, a=a, b=b):
                return y0 + QH * (1 - (q - a) / (b - a))
            cv.create_rectangle(L, y0, W - R, y0 + QH, fill=PANE, outline="")
            cv.create_text(W - R + 4, y0 + 6, text=_num(b), fill=MUTED, font=F(8), anchor="w")
            cv.create_text(W - R + 4, y0 + QH - 4, text=_num(a), fill=MUTED, font=F(8), anchor="w")
            last = -99
            for lv in p["levels"]:
                cv.create_line(L, Yq(lv), W - R, Yq(lv), fill=GOLD, dash=(4, 3))
                if abs(Yq(lv) - last) >= 11:
                    cv.create_text(W - R + 4, Yq(lv), text=_num(lv), fill=GOLD, font=F(8), anchor="w")
                    last = Yq(lv)
            for s in p["series"]:
                poly(s["data"], Yq, s["color"], 1.3)
            cv.create_text(L - 6, y0 + 8, text=p["name"].split(": ")[0][:20], fill="#cbbfd6", font=F(8), anchor="e")
            for j, s in enumerate(p["series"]):
                cv.create_text(L - 6, y0 + 22 + j * 12, text=s["name"][:22], fill=s["color"], font=F(7), anchor="e")
        for k in range(5):
            i = round((n - 1) * k / 4)
            cv.create_text(X(i), g["H"] - 8, text=_when(v["labels"][i]), fill=MUTED, font=F(8),
                           anchor="w" if k == 0 else "e" if k == 4 else "center")
        xh = cv.create_line(0, 0, 0, g["H"] - 16, fill=MUTED, dash=(2, 3), state="hidden")
        tip_bg = cv.create_rectangle(0, 0, 0, 0, fill="#000000", outline="#5a4a3f", state="hidden")
        tip = cv.create_text(0, 0, text="", fill=TEXT, font=F(8), anchor="nw", state="hidden")
        pane_series = []
        for p in v["panes"]:
            for s in p["series"]:
                if s not in pane_series:
                    pane_series.append(s)

        def move(e):
            i = max(0, min(n - 1, int((e.x - L) / (W - L - R) * n)))
            x = X(i)
            cv.coords(xh, x, 0, x, g["H"] - 16)
            lines = [_when(v["labels"][i]),
                     f"O {_num(v['open'][i])} H {_num(v['high'][i])} L {_num(v['low'][i])} C {_num(v['close'][i])}"]
            lines += [("▲ backtest buy " if m["kind"] == "buy" else "▼ backtest sell ") + _num(m["px"])
                      for m in v["marks"] if m["i"] == i]
            lines += [f"{s['name']} {_num(s['data'][i])}" for s in v["overlays"] + pane_series]
            lines.append(f"buy signal {'✓' if v['entry'][i] else '✗'}")
            lines += [f"{'✓' if c['states'][i] else '✗'} {c['role']}" for c in v["conditions"]]
            cv.itemconfigure(tip, text="\n".join(lines), state="normal")
            bx = cv.bbox(tip)
            tw = bx[2] - bx[0] if bx else 160
            tx = x + 14 if x + 14 + tw < W else x - 14 - tw
            cv.coords(tip, tx, 8)
            bx = cv.bbox(tip)
            cv.coords(tip_bg, bx[0] - 4, bx[1] - 3, bx[2] + 4, bx[3] + 3)
            for it in (xh, tip_bg, tip):
                cv.itemconfigure(it, state="normal")
            cv.tag_raise(tip_bg)
            cv.tag_raise(tip)

        def leave(e):
            for it in (xh, tip_bg, tip):
                cv.itemconfigure(it, state="hidden")
        cv.bind("<Motion>", move)
        cv.bind("<Leave>", leave)
