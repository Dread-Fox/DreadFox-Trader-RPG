"""The app's 🗡 Enchanted Items page: every item the Fox forged and crowned, and where each one is switched ON.

The owl hunts strategies with the backtest; the Fox forges the best into enchanted items and crowns them. Here:
Top: one row per item (name, kind, bars, lore), and under it one row per ticker it is crowned on: ON (deployed:
the item watcher trades it there with real money) or OFF (in the arsenal), whether it is the ticker's champion,
pinned, switched off by you, and any open trade. Switch ON/OFF toggles the selected ticker. One item is ON per
ticker (switching one on offers to switch the other off). An item you switch OFF stays off for the Fox until you
switch it on again. Hand to Fox recalls it and gives its open trade to the Fox.
Bottom: the challengers waiting to be crowned (forged items, former champions and the owl's latest blueprints),
each with its backtest evidence; Crown… makes a qualifying one the champion and switches it ON at once.
"""
import tkinter as tk
from datetime import datetime
from tkinter import messagebox, simpledialog, ttk

from dreadfox import game, gadgets, kinds, workshop
from dreadfox.theme import BG, EDGE, GOLD, MUTED, PANEL, SELECT, TEXT, cell_tooltips

WHO = {"fox": "🦊 Fox", "user": "👤 you", "warden": "🦉 owl", "owl": "🦉 owl"}
OK, WARN = "#7ed957", "#e0904a"
ON_BG, OFF_BG, BLUE = "#3f9a49", "#5a4a68", "#6aa8e8"


def _when(ts: str) -> str:
    try:
        return datetime.fromisoformat(str(ts).replace("Z", "+00:00")).astimezone().strftime("%a %d %b")
    except ValueError:
        return str(ts or "")[:10]


def _assign_shortfall(a: dict, d: dict | None = None) -> str:
    """The evidence-bar shortfall from an assignment's stored backtest (no new backtest)."""
    bt = a.get("backtest") or {}
    if not bt.get("full"):
        return "no backtest yet"
    champ = None
    if bt.get("baseline_score") is not None:
        champ = {"full": {"score": bt["baseline_score"]}, "out_of_sample": {"score": bt.get("baseline_oos_score") or 0}}
    d = d or gadgets.load()
    tf = (d["recipes"].get(a.get("gid"), {}).get("recipe") or {}).get("tf")
    return gadgets.shortfall({"challenger": {"full": bt["full"], "out_of_sample": bt.get("oos") or {}}, "champion": champ}, tf)


def challenger_rows(d: dict | None = None) -> list:
    """Every challenger: waiting enchanted items + the owl's latest blueprints not yet crowned."""
    d = d or gadgets.load()
    out = []
    for a in gadgets.challengers(d) + gadgets.formers(d):
        r = d["recipes"].get(a["gid"], {}).get("recipe", {})
        bt = a.get("backtest") or {}
        f, o = bt.get("full") or {}, bt.get("oos") or {}
        miss = _assign_shortfall(a, d)
        out.append({"src": a["gid"], "symbol": a["symbol"], "title": r.get("title") or r.get("name") or a["gid"],
                    "kind": r.get("kind"), "tf": r.get("tf", "1d"),
                    "from": "former champion" if a.get("former_champion") else "enchanted item",
                    "trades": f.get("trades"), "oos_trades": o.get("trades"), "ret": f.get("total_return_pct"),
                    "bh": f.get("buy_hold_pct"), "score": f.get("score"), "champ": bt.get("baseline_score"),
                    "qualifies": not miss, "missing": miss, "recipe": r, "lore": r.get("lore", "")})
    bps = workshop.blueprints()
    latest = max((b["day"] for b in bps), default=None)
    for b in bps:
        if b["status"] != "new" or b["day"] != latest:
            continue
        f = ((b.get("stats") or {}).get("strategy") or {}).get("full") or {}
        out.append({"src": b["id"], "symbol": b["symbol"], "title": b.get("title", "?"), "kind": b.get("kind"),
                    "tf": b.get("tf"), "from": f"owl's blueprint ({b['day']})", "trades": b.get("trades"),
                    "oos_trades": b.get("oos_trades"), "ret": f.get("total_return_pct"), "bh": f.get("buy_hold_pct"),
                    "score": b.get("score"), "champ": b.get("champion_score"), "qualifies": bool(b.get("beats")),
                    "missing": "" if b.get("beats") else (b.get("shortfall") or "the champion holds"),
                    "recipe": b["recipe"], "lore": b.get("comment", "")})
    return out


class StagingPage:                                           # kept name: the app builds it as the Enchanted Items page
    """A clean list like the browser's: one row per item and ticker with an ON / OFF button pair; click a row for
    its details. The challengers waiting to be crowned open below with "Challengers"."""

    def __init__(self, parent, app):
        self.app, F, px = app, app.F, app.px
        self.F, self.px = F, px
        self.frame = pg = tk.Frame(parent, bg=BG)
        from dreadfox import controls
        self.controls = controls
        head = tk.Frame(pg, bg=BG)
        head.pack(fill="x", padx=px(12), pady=(px(10), px(4)))
        tk.Label(head, text="🗡 Enchanted Items", fg=GOLD, bg=BG, font=F(13, "bold")).pack(side="left")
        tk.Button(head, text="⚒ Forge now", bg=PANEL, fg=TEXT, font=F(10), relief="flat",
                  command=lambda: controls.forge_now(self.app, self.forge_lbl)).pack(side="right")
        self.forge_lbl = tk.Label(head, text="", fg=MUTED, bg=BG, font=F(9))
        self.forge_lbl.pack(side="right", padx=px(8))

        stats = tk.Frame(pg, bg=BG)
        stats.pack(fill="x", padx=px(12), pady=(px(4), px(8)))
        self.stat = {}
        for i, (k, label, col) in enumerate((("on", "items ON", OK), ("off", "ticker switches ON", TEXT),
                                             ("open", "trades open", TEXT), ("classic", "tickers on Fox Classic", TEXT))):
            tile = tk.Frame(stats, bg=PANEL, padx=px(12), pady=px(8))
            tile.grid(row=0, column=i, sticky="nsew", padx=(0 if i == 0 else px(8), 0))
            stats.grid_columnconfigure(i, weight=1, uniform="tile")
            self.stat[k] = tk.Label(tile, text="–", fg=col, bg=PANEL, font=F(16, "bold"), anchor="w")
            self.stat[k].pack(fill="x")
            tk.Label(tile, text=label, fg=MUTED, bg=PANEL, font=F(9), anchor="w").pack(fill="x")

        bar = tk.Frame(pg, bg=BG)
        bar.pack(fill="x", padx=px(12), pady=(0, px(8)))
        seg = tk.Frame(bar, bg=PANEL, padx=px(3), pady=px(3))
        seg.pack(side="left")
        self.show, self.tabs = "all", {}
        for k, label in (("all", "All"), ("on", "ON"), ("off", "OFF")):
            b = tk.Button(seg, text=label, font=F(10), relief="flat", bd=0, padx=px(12), pady=px(3),
                          command=lambda k=k: self._set_show(k))
            b.pack(side="left")
            self.tabs[k] = b
        self.search = tk.StringVar()
        ent = tk.Entry(bar, textvariable=self.search, bg=PANEL, fg=TEXT, insertbackground=TEXT, relief="flat",
                       font=F(10), highlightthickness=1, highlightbackground=EDGE, highlightcolor=GOLD, width=26)
        ent.pack(side="left", padx=px(8), ipady=px(4))
        self._hint(ent, "Search item or ticker")
        self.search.trace_add("write", lambda *a: self._render())
        self.ch_btn = tk.Button(bar, text="Challengers ▸", bg=PANEL, fg=TEXT, font=F(10), relief="flat",
                                command=self._toggle_challengers)
        self.ch_btn.pack(side="right")
        self.rt_btn = tk.Button(bar, text="↻ Re-test now", bg=PANEL, fg=TEXT, font=F(10), relief="flat",
                                command=self._retest)
        self.rt_btn.pack(side="right", padx=(0, px(8)))
        self.rt_lbl = tk.Label(bar, text="", fg=MUTED, bg=BG, font=F(9))
        self.rt_lbl.pack(side="right", padx=(0, px(6)))
        self.msg = tk.Label(bar, text="", fg=MUTED, bg=BG, font=F(9), anchor="w")
        self.msg.pack(side="left", padx=px(8), fill="x", expand=True)

        self.pw = pw = tk.PanedWindow(pg, orient="vertical", bg=BG, sashwidth=px(5), bd=0)
        pw.pack(fill="both", expand=True, padx=px(12), pady=(0, px(10)))
        lf = tk.Frame(pw, bg=BG)
        self.cv = tk.Canvas(lf, bg=BG, highlightthickness=0)
        sb = ttk.Scrollbar(lf, orient="vertical", command=self.cv.yview)
        self.cv.configure(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y")
        self.cv.pack(side="left", fill="both", expand=True)
        self.inner = tk.Frame(self.cv, bg=BG)
        self._win = self.cv.create_window(0, 0, window=self.inner, anchor="nw")
        self.inner.bind("<Configure>", lambda e: self.cv.configure(scrollregion=self.cv.bbox("all")))
        self.cv.bind("<Configure>", lambda e: self.cv.itemconfigure(self._win, width=e.width))
        self.cv.bind("<Enter>", lambda e: self._wheel(True))
        self.cv.bind("<Leave>", lambda e: self._wheel(False))
        pw.add(lf, stretch="always", minsize=px(160))

        self.chal = tk.Frame(pw, bg=BG)
        cbar = tk.Frame(self.chal, bg=BG)
        cbar.pack(fill="x", pady=(px(6), px(2)))
        self.ch_title = tk.Label(cbar, text="Waiting to be crowned", fg=GOLD, bg=BG, font=F(10, "bold"))
        self.ch_title.pack(side="left")
        tk.Button(cbar, text="Crown…", bg=GOLD, fg=BG, font=F(9, "bold"), relief="flat", command=self._crown).pack(side="right")
        tk.Button(cbar, text="Results…", bg=PANEL, fg=TEXT, font=F(9), relief="flat",
                  command=self._ch_results).pack(side="right", padx=(0, px(4)))
        self.ct = self._table(self.chal, [("sym", "Ticker"), ("name", "Challenger"), ("score", "Score vs champion"),
                                          ("verdict", "Evidence")], [70, 300, 150, 460])
        self.ct.tag_configure("ok", foreground=OK)
        self.ct.tag_configure("muted", foreground=MUTED)
        cell_tooltips(self.ct, F)
        self.ct.bind("<Double-1>", lambda e: self._ch_results())
        self.chal_shown = False

        self.items, self.ch_all, self.ch_rows, self.opened, self._seen = [], [], {}, set(), None
        self._set_show("all", render=False)
        self.tick()

    # ---------- helpers ----------
    def _hint(self, ent, text):
        def show(_=None):
            if not self.search.get():
                ent.delete(0, "end")
                ent.insert(0, text)
                ent.config(fg=MUTED)
                ent._hint = True
        def hide(_=None):
            if getattr(ent, "_hint", False):
                ent._hint = False
                ent.delete(0, "end")
                ent.config(fg=TEXT)
        ent.bind("<FocusIn>", hide)
        ent.bind("<FocusOut>", show)
        self._hint_text = text
        show()

    def _query(self) -> str:
        q = self.search.get()
        return "" if q == self._hint_text else q.strip().upper()

    def _wheel(self, on):
        if on:
            self.cv.bind_all("<Button-4>", lambda e: self.cv.yview_scroll(-3, "units"))
            self.cv.bind_all("<Button-5>", lambda e: self.cv.yview_scroll(3, "units"))
            self.cv.bind_all("<MouseWheel>", lambda e: self.cv.yview_scroll(-3 if e.delta > 0 else 3, "units"))
        else:
            for seq in ("<Button-4>", "<Button-5>", "<MouseWheel>"):
                self.cv.unbind_all(seq)

    def _table(self, parent, cols, widths):
        fr = tk.Frame(parent, bg=BG)
        fr.pack(fill="both", expand=True)
        tv = ttk.Treeview(fr, columns=[c for c, _ in cols], show="headings", selectmode="browse")
        for (c, t), w in zip(cols, widths):
            tv.heading(c, text=t)
            tv.column(c, width=self.px(w), minwidth=self.px(30), anchor="w", stretch=True)
        sb = ttk.Scrollbar(fr, orient="vertical", command=tv.yview)
        tv.configure(yscrollcommand=sb.set)
        tv.pack(side="left", fill="both", expand=True)
        sb.pack(side="right", fill="y")
        return tv

    def _set_show(self, k, render=True):
        self.show = k
        for key, b in self.tabs.items():
            b.config(bg=SELECT if key == k else PANEL, fg=GOLD if key == k else TEXT,
                     activebackground=SELECT, activeforeground=GOLD)
        if render:
            self._render()

    def _toggle_challengers(self):
        self.chal_shown = not self.chal_shown
        if self.chal_shown:
            self.pw.add(self.chal, stretch="always", minsize=self.px(140))
            self._load_challengers()
        else:
            self.pw.forget(self.chal)
        self.ch_btn.config(text="Challengers ▾" if self.chal_shown else "Challengers ▸")

    # ---------- data ----------
    def tick(self):
        if self.app.page == "staging":
            self.load()
            st = self.controls.forge_status()
            self.forge_lbl.config(text=st, fg=GOLD if "is forging" in st else "#e0724a" if "FAILED" in st else MUTED)
        self.app.root.after(5000, self.tick)

    def load(self, force=False):
        from dreadfox import gadget_exec
        files = (gadgets.LIB, gadgets.CHAMPS, workshop.DIR, gadget_exec.STATE_F)
        sig = tuple(f.stat().st_mtime if f.exists() else 0 for f in files) + (datetime.now().minute // 5,)
        if not force and sig == self._seen:
            return
        self._seen = sig
        d = gadgets.load()
        rt = gadgets.retest_all()                          # fresh every 30 minutes (under a second for all items)
        try:
            asof = datetime.fromisoformat(rt["ts"]).astimezone().strftime("%a %d %b %H:%M")
        except (KeyError, ValueError):
            asof = "–"
        self.rt_lbl.config(text=f"backtests as of {asof}")
        self.items = gadgets.catalog(d, gadget_exec.open_trades())
        self.ch_all = challenger_rows(d)
        cfg = gadgets.cfg()
        self.items = [it for it in self.items if it["tickers"]]
        rows = [t for it in self.items for t in it["tickers"]]
        on_items = sum(1 for it in self.items if it["on"])
        assets = game.cfg().get("assets", {})
        universe = {s for s, a in assets.items() if a.get("enabled", True) and not a.get("unknown")}
        on_syms = {t["symbol"] for t in rows if t["on"]}
        self.stat["on"].config(text=str(on_items))
        self.stat["off"].config(text=f"{len(on_syms)}/{len(rows)}")
        self.stat["open"].config(text=f"{len(gadget_exec.open_trades())}/{cfg['max_open']}")
        self.stat["classic"].config(text=str(len(universe - on_syms)))
        self.counts = {"all": len(self.items), "on": on_items, "off": len(self.items) - on_items}
        for k, label in (("all", "All"), ("on", "ON"), ("off", "OFF")):
            self.tabs[k].config(text=f"{label} {self.counts[k]}")
        q = sum(1 for x in self.ch_all if x["qualifies"])
        self.ch_btn.config(text=f"Challengers {len(self.ch_all)} ({q} qualify) " + ("▾" if self.chal_shown else "▸"))
        self._render()
        if self.chal_shown:
            self._load_challengers()

    # ---------- the list ----------
    def _render(self):
        F, px = self.F, self.px
        y = self.cv.yview()[0]
        self._hot = None
        for w in self.inner.winfo_children():
            w.destroy()
        q = self._query() if hasattr(self, "_hint_text") else ""
        items = [it for it in self.items if (self.show == "all" or (self.show == "on") == (it["on"] > 0))
                 and (not q or q in it["title"].upper() or any(q in t["symbol"] for t in it["tickers"]))]
        items.sort(key=lambda it: (-len(it["tickers"]), it["title"].lower()))
        if not items:
            tk.Label(self.inner, text="Nothing matches." if self.items else
                     "No enchanted items yet: the Fox forges them from the Warden's blueprints.",
                     fg=MUTED, bg=BG, font=F(10), pady=px(16)).pack(fill="x")
        for it in items:
            self._card(it)
        self.inner.update_idletasks()
        self.cv.configure(scrollregion=self.cv.bbox("all"))
        self.cv.yview_moveto(y)

    def _onoff(self, parent, on, part, bg, act, big=False):
        F, px = self.F, self.px
        sw = tk.Frame(parent, bg=GOLD if part else EDGE, padx=1, pady=1)
        for label, val in (("ON", True), ("OFF", False)):
            sel = not part and on == val
            tk.Button(sw, text=label, font=F(10 if big else 9, "bold"), relief="flat", bd=0, width=5,
                      pady=px(5 if big else 3), bg=(ON_BG if val else OFF_BG) if sel else bg,
                      fg="#ffffff" if sel else MUTED, activebackground=(ON_BG if val else OFF_BG) if sel else SELECT,
                      activeforeground="#ffffff" if sel else TEXT, cursor="arrow" if sel else "hand2",
                      command=(lambda: None) if sel else (lambda v=val: act(v))).pack(side="left")
        return sw

    def _card(self, it):
        F, px = self.F, self.px
        HEAD = "#1d1727"
        n, on = len(it["tickers"]), it["on"]
        part = 0 < on < n
        card = tk.Frame(self.inner, bg=PANEL)
        card.pack(fill="x", pady=(0, px(10)))
        tk.Frame(card, bg=OK if on else EDGE, width=px(3)).pack(side="left", fill="y")
        box = tk.Frame(card, bg=PANEL)
        box.pack(side="left", fill="x", expand=True)
        # the item's header with its overall switch
        head = tk.Frame(box, bg=HEAD, padx=px(10), pady=px(10))
        head.pack(fill="x")
        hr = tk.Frame(head, bg=HEAD)
        hr.pack(fill="x")
        self._onoff(hr, on > 0, part, HEAD, lambda v: self._switch_whole(it, v), big=True).pack(side="right")
        tk.Label(hr, text="partly ON" if part else "all tickers", fg=MUTED, bg=HEAD, font=F(9)).pack(side="right", padx=px(8))
        if it.get("home"):
            tk.Button(hr, text="📈 Report", bg=SELECT, fg=TEXT, font=F(9), relief="flat", padx=px(8),
                      command=lambda: self._results(it, {"symbol": it["home"]})).pack(side="right", padx=(px(6), 0))
        ko = f"item|{it['gid']}"
        more = tk.Label(hr, text="▾" if ko in self.opened else "▸", fg=MUTED, bg=HEAD, font=F(10))
        more.pack(side="right", padx=px(6))
        tk.Label(hr, text=kinds.icon(it.get("kind"), "✦"), fg=TEXT, bg=HEAD, font=F(15), width=2).pack(side="left")
        txt = tk.Frame(hr, bg=HEAD)
        txt.pack(side="left", fill="x", expand=True, padx=(px(6), 0))
        tk.Label(txt, text=it["title"], fg=TEXT, bg=HEAD, font=F(11, "bold"), anchor="w").pack(fill="x")
        meta = tk.Frame(txt, bg=HEAD)
        meta.pack(fill="x")
        tk.Label(meta, text=f"{kinds.name_of(it.get('kind'))} · {it['tf']} · {it['gid']}", fg=MUTED, bg=HEAD,
                 font=F(9)).pack(side="left")
        tk.Label(meta, text=f" used on {n} tickers " if n > 1 else " 1 ticker ", fg=GOLD if n > 1 else TEXT,
                 bg=SELECT, font=F(8)).pack(side="left", padx=(px(6), 0))
        tk.Label(meta, text=f" {on}/{n} ON ", fg=OK if on else TEXT, bg=SELECT, font=F(8)).pack(side="left", padx=(px(6), 0))
        for w in [hr, txt, more, meta] + list(txt.winfo_children()) + list(meta.winfo_children()):
            w.bind("<Button-1>", lambda e: self._open(ko))
        if ko in self.opened:
            det = tk.Frame(head, bg=HEAD)
            det.pack(fill="x", padx=(px(36), 0), pady=(px(6), 0))
            for text, col in ((f"Origin: {it['origin']['text']}", MUTED), (it.get("lore", ""), TEXT),
                              ("Rules: " + gadgets.recipes.describe(gadgets.load()["recipes"][it["gid"]]["recipe"]), MUTED)):
                if text:
                    lb = tk.Label(det, text=text, fg=col, bg=HEAD, font=F(9), anchor="w", justify="left")
                    lb.pack(fill="x")
                    lb.bind("<Configure>", lambda e, lb=lb: lb.config(wraplength=max(100, e.width - 4)))
        # a switch for every ticker it trades
        for t in it["tickers"]:
            self._sub(box, it, t)

    def _sub(self, box, it, t):
        F, px = self.F, self.px
        k = f"{it['gid']}|{t['symbol']}"
        tk.Frame(box, bg=EDGE, height=1).pack(fill="x")
        row = tk.Frame(box, bg=PANEL, padx=px(10), pady=px(6))
        row.pack(fill="x")
        top = tk.Frame(row, bg=PANEL)
        top.pack(fill="x", padx=(px(36), 0))
        self._onoff(top, t["on"], False, PANEL, lambda v: self._switch(it, t, v)).pack(side="right")
        tk.Button(top, text="📈", bg=SELECT, fg=TEXT, font=F(9), relief="flat", padx=px(6),
                  command=lambda: self._results(it, t)).pack(side="right", padx=(px(8), 0))
        r = t.get("now")
        eg = tk.Frame(top, bg=PANEL, width=px(230))
        eg.pack(side="right", padx=(px(10), px(4)))
        if not r or r.get("error"):
            tk.Label(eg, text="not tested" if not r else "no test", fg=MUTED if not r else WARN, bg=PANEL,
                     font=F(9), anchor="e").pack(fill="x")
        else:
            tk.Label(eg, text=f"{'✓' if r['beats'] else '⚠'} {r['edge']:+.1f}", fg=OK if r["beats"] else WARN, bg=PANEL,
                     font=F(10, "bold"), anchor="e").pack(fill="x")
            tk.Label(eg, text=f"vs {r['vs_title']}"[:40], fg=MUTED, bg=PANEL, font=F(8), anchor="e").pack(fill="x")
        more = tk.Label(top, text="▾" if k in self.opened else "▸", fg=MUTED, bg=PANEL, font=F(10))
        more.pack(side="right", padx=px(10))
        row.mark = tk.Frame(top, bg=PANEL, width=px(4))         # the hover marker: the only thing hover repaints
        row.mark.pack(side="left", fill="y", padx=(0, px(6)))
        tk.Label(top, text="●" if t["on"] else "○", fg=OK if t["on"] else MUTED, bg=PANEL, font=F(10)).pack(side="left")
        tk.Label(top, text=t["symbol"], fg=GOLD, bg=PANEL, font=F(11, "bold"), width=6, anchor="w").pack(side="left", padx=(px(4), 0))
        tags = [("♛ champion", GOLD, t["champion"]), ("backup", TEXT, t["former"] and not t["champion"]),
                ("📌 pinned", TEXT, t["pinned"]), ("off by you", WARN, bool(t["user_off"]) and not t["on"]),
                ("🎯 target", OK, t.get("target") is True), ("not a target", MUTED, t.get("target") is False),
                (f"trade open · {t['open_trade']['qty']:g} @ {t['open_trade']['entry']:.2f}" if t["open_trade"] else "",
                 BLUE, bool(t["open_trade"]))]
        for text, col, yes in tags:
            if yes:
                tk.Label(top, text=f" {text} ", fg=col, bg=SELECT, font=F(8)).pack(side="left", padx=(px(6), 0))
        for w in [row, top, more] + [c for c in top.winfo_children() if isinstance(c, tk.Label)]:
            w.bind("<Button-1>", lambda e: self._open(k))
        row.bind("<Enter>", lambda e: self._hover_in(row))      # the row only: crossing its own labels is not leaving
        row.bind("<Leave>", lambda e: self._hover_out(row))
        if k in self.opened:
            det = tk.Frame(row, bg=PANEL)
            det.pack(fill="x", padx=(px(36), 0), pady=(px(4), 0))
            if t.get("target") is not None:
                tk.Label(det, text=(f"🎯 The Fox is targeting {t['symbol']}: {t.get('target_why', '')}" if t["target"] else
                                    "Not a target now (no War Council budget for its sector, no shares of his own): "
                                    "the Fox keeps items OFF here. Your own switch still works."),
                         fg=OK if t["target"] else MUTED, bg=PANEL, font=F(9), anchor="w", justify="left",
                         wraplength=px(700)).pack(fill="x")
            if r and not r.get("error"):
                tk.Label(det, text=(f"✓ Beats {r['vs_title']} on the latest backtest" if r["beats"] else
                                    f"⚠ Does not beat {r['vs_title']}: {r['missing']}"),
                         fg=OK if r["beats"] else WARN, bg=PANEL, font=F(9, "bold"), anchor="w").pack(fill="x")
                grid = tk.Frame(det, bg=PANEL)
                grid.pack(fill="x", pady=(px(4), px(4)))
                pc = lambda v: "–" if v is None else f"{v:+.1f}%"
                cells = (("Edge", f"{r['edge']:+.1f}", OK if r["edge"] >= 0 else "#e0524a", ""),
                         ("Score", f"{r['score']:.1f}", TEXT, f"vs {r['vs_score']}"),
                         ("Out-of-sample", f"{r['oos']:.1f}", TEXT if r["oos"] > 0 else "#e0524a", f"vs {r['vs_oos']}"),
                         ("Return", pc(r["ret"]), OK if (r["ret"] or 0) >= 0 else "#e0524a", f"buy & hold {pc(r['bh'])}"),
                         ("Win rate", "–" if r["win"] is None else f"{r['win']:.0f}%", TEXT,
                          f"{r['trades']} trades ({r['oos_trades']} oos)"),
                         ("Max drawdown", f"{r['dd']:.1f}%", TEXT, ""))
                for i, (lab, val, col, sub) in enumerate(cells):
                    c = tk.Frame(grid, bg=SELECT, padx=px(8), pady=px(4))
                    c.grid(row=0, column=i, sticky="nsew", padx=(0, px(6)))
                    grid.grid_columnconfigure(i, weight=1, uniform="c")
                    tk.Label(c, text=lab, fg=MUTED, bg=SELECT, font=F(8), anchor="w").pack(fill="x")
                    tk.Label(c, text=val, fg=col, bg=SELECT, font=F(11, "bold"), anchor="w").pack(fill="x")
                    if sub:
                        tk.Label(c, text=sub, fg=MUTED, bg=SELECT, font=F(8), anchor="w").pack(fill="x")
                extra = (f"Backtest {r['from']} → {r['to']} · compared with what trades {t['symbol']} otherwise "
                         f"({r['vs_title']}) on the same history",)
            else:
                extra = ("Not re-tested yet." if not r else r["error"],)
            for text in extra + (
                         f"{'ON' if t['on'] else 'OFF'} since {_when(t['since'])}"
                         + (f" by {WHO.get(t['by'], t['by'])}" if t["by"] else "") + (f": {t['why']}" if t["why"] else ""),):
                lb = tk.Label(det, text=text, fg=MUTED, bg=PANEL, font=F(9), anchor="w", justify="left")
                lb.pack(fill="x")
                lb.bind("<Configure>", lambda e, lb=lb: lb.config(wraplength=max(100, e.width - 4)))
            btns = tk.Frame(det, bg=PANEL)
            btns.pack(fill="x", pady=(px(6), 0))
            tk.Button(btns, text="Backtest results…", bg=SELECT, fg=TEXT, font=F(9), relief="flat",
                      command=lambda: self._results(it, t)).pack(side="left")
            if t["open_trade"]:
                tk.Button(btns, text="Hand trade to Fox", bg=SELECT, fg=TEXT, font=F(9), relief="flat",
                          command=lambda: self._takeover(it, t)).pack(side="left", padx=(px(6), 0))

    def _retest(self):
        self.rt_btn.config(text="testing…", state="disabled")
        self.app.root.update_idletasks()
        try:
            r = gadgets.retest_all(force=True)
            self.msg.config(text=f"re-tested {len(r['rows'])} item/ticker pairs", fg=MUTED)
        except Exception as e:
            self.msg.config(text=f"re-test failed: {e}", fg=WARN)
        self.rt_btn.config(text="↻ Re-test now", state="normal")
        self.load(force=True)

    def _switch_whole(self, it, on):
        n = len(it["tickers"])
        msg = (f"Turn “{it['title']}” ON for all {n} of its tickers?\n\nIt will trade each of them with real money by "
               "its rules (guards, wards and the Oath apply)." if on else
               f"Turn “{it['title']}” OFF for all its tickers?\n\nNo new buys anywhere. Open trades still exit by its "
               "rules. The Fox won't turn it back on.")
        if not messagebox.askyesno("Turn ON" if on else "Turn OFF", msg, parent=self.app.root):
            return
        why = "turned on for all tickers by the user" if on else "turned off for all tickers by the user"
        try:
            r = gadgets.switch_item(it["gid"], on, why, by="user")
            if on and r["conflicts"]:
                lst = "\n".join(f"{x['symbol']}: {x['title']}" for x in r["conflicts"])
                if messagebox.askyesno("One item per ticker", f"Another item is ON for:\n{lst}\n\nTurn those OFF and "
                                       "this one ON there too?", parent=self.app.root):
                    r2 = gadgets.switch_item(it["gid"], True, why, by="user", replace=True)
                    r["changed"] += r2["changed"]
                    r["skipped"] += r2["skipped"]
            text = (f"{it['title']}: {'ON' if on else 'OFF'} for {', '.join(r['changed'])}" if r["changed"]
                    else f"{it['title']}: nothing changed")
            if r["skipped"]:
                text += "; not changed: " + "; ".join(f"{x['symbol']} ({x['why']})" for x in r["skipped"])
            self.msg.config(text=text, fg=WARN if r["skipped"] else (OK if on else MUTED))
        except ValueError as e:
            self.msg.config(text=str(e), fg=WARN)
        self.load(force=True)

    # Row hover marker. Tk sends Leave/Enter every time the pointer crosses from a row into one of its own labels;
    # the marker changes only when the pointer really enters another row or leaves the list.
    def _hover_in(self, row):
        if getattr(self, "_hot", None) is row:
            return
        if getattr(self, "_hot", None) is not None:
            self._paint(self._hot, False)
        self._hot = row
        self._paint(row, True)

    def _hover_out(self, row):
        def check():
            if getattr(self, "_hot", None) is not row:
                return
            try:
                x, y = row.winfo_pointerxy()
                w = row.winfo_containing(x, y)
            except (tk.TclError, KeyError):
                w = None
            while w is not None and w is not row:
                w = w.master
            if w is None:                                   # really outside the row
                self._paint(row, False)
                self._hot = None
        row.after(40, check)

    @staticmethod
    def _paint(row, on):
        """Hover shows a gold bar at the row's left edge. Only that bar is repainted: recolouring the row's labels
        made Tk erase and redraw their text on every hover, which flickered into garbled numbers on some displays."""
        try:
            if row.winfo_exists():
                row.mark.config(bg=GOLD if on else PANEL)
        except (tk.TclError, AttributeError):
            pass

    def _open(self, k):
        self.opened.symmetric_difference_update({k})
        self._render()

    # ---------- actions ----------
    def _switch(self, it, t, on):
        g, s = it["gid"], t["symbol"]
        msg = (f"Turn ON “{it['title']}” for {s}?\n\nIt will trade {s} with real money by its rules (guards, wards "
               "and the Oath apply)." if on else
               f"Turn OFF “{it['title']}” for {s}?\n\nNo new buys. An open trade still exits by its rules. The Fox "
               "won't turn it back on.")
        if not messagebox.askyesno("Turn ON" if on else "Turn OFF", msg, parent=self.app.root):
            return
        why = "turned on by the user" if on else "turned off by the user"
        try:
            if on:
                try:
                    gadgets.deploy(g, s, why, by="user")
                except ValueError as e:
                    if "already ON for" not in str(e) or not messagebox.askyesno(
                            "One item per ticker", f"{str(e).split(':')[0]}.\n\nTurn that one OFF and this one ON?",
                            parent=self.app.root):
                        raise
                    gadgets.deploy(g, s, why, by="user", replace=True)
            else:
                gadgets.recall(g, s, why, by="user")
            self.msg.config(text=f"{it['title']} is {'ON' if on else 'OFF'} for {s}", fg=OK if on else MUTED)
        except ValueError as e:
            if "already ON for" not in str(e):
                self.msg.config(text=str(e), fg=WARN)
        self.load(force=True)

    def _takeover(self, it, t):
        if not messagebox.askyesno("Hand trade to Fox", f"Turn {it['title']} OFF for {t['symbol']} and hand its open "
                                   "trade to the Fox? He then manages those shares himself.", parent=self.app.root):
            return
        from dreadfox import gadget_exec
        try:
            self.msg.config(text=gadget_exec.takeover(it["gid"], t["symbol"], "handed to the Fox by the user", by="user"),
                            fg=MUTED)
        except ValueError as e:
            self.msg.config(text=str(e), fg=WARN)
        self.load(force=True)

    def _results(self, it, t):
        from dreadfox.workshop_page import open_results
        rec = gadgets.load()["recipes"][it["gid"]]["recipe"]
        open_results(self.app, t["symbol"], rec, it["title"], it.get("kind") or "", it.get("lore", ""),
                     f"{it['gid']} on {t['symbol']}")

    # ---------- challengers ----------
    def _load_challengers(self):
        rows = sorted(self.ch_all, key=lambda x: (not x["qualifies"], x["symbol"], -(x.get("score") or -1e9)))
        self.ct.delete(*self.ct.get_children())
        self.ch_rows = {}
        for n, x in enumerate(rows):
            iid = f"{x['src']}|{x['symbol']}|{n}"
            self.ch_rows[iid] = x
            self.ct.insert("", "end", iid=iid, tags=("ok",) if x["qualifies"] else ("muted",), values=(
                x["symbol"], f"{kinds.icon(x.get('kind'), '·')} {x['title']}", f"{x.get('score')} vs {x.get('champ')}",
                "✓ qualifies: can be crowned" if x["qualifies"] else f"missing: {x['missing']}"))

    def _ch_sel(self):
        sel = self.ct.selection()
        if not sel or sel[0] not in self.ch_rows:
            self.msg.config(text="select a challenger first", fg=WARN)
            return None
        return self.ch_rows[sel[0]]

    def _crown(self):
        x = self._ch_sel()
        if not x:
            return
        if not x["qualifies"]:
            self.msg.config(text=f"{x['title']} does not qualify: {x['missing']}", fg=WARN)
            return
        if not messagebox.askyesno(
                "Crown", f"Crown “{x['title']}” on {x['symbol']}?\n\nIt becomes {x['symbol']}'s champion and turns ON "
                         "at once: it trades with real money by its rules (guards, wards and the Oath apply). The item "
                         "ON there before is turned off.", parent=self.app.root):
            return
        self.msg.config(text="checking the evidence again…", fg=MUTED)
        self.app.root.update_idletasks()
        try:
            self.msg.config(text=workshop.crown_user(
                x["src"], x["symbol"], "crowned by the user on the Enchanted Items page",
                confirm=lambda q: messagebox.askyesno("Crown anyway?", q, parent=self.app.root)), fg=GOLD)
        except ValueError as e:
            self.msg.config(text=str(e), fg=WARN)
        self.load(force=True)

    def _ch_results(self):
        x = self._ch_sel()
        if x:
            from dreadfox.workshop_page import open_results
            open_results(self.app, x["symbol"], x["recipe"], x["title"], x.get("kind") or "", x.get("lore", ""),
                         f"challenger {x['src']}")
