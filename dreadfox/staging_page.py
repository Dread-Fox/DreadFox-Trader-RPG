"""The app's 🏆 Champions page: what governs each ticker now, and what is waiting to take over.

Top: one row per ticker in the universe: its champion (Fox Classic, his own rules, until an enchanted item is
crowned), whether that item is deployed (the item watcher trades it) or recalled, when, by whom and why it was
crowned, and the best challenger waiting.
Bottom: the challengers for the selected ticker (or all): the owl's latest strategies and enchanted items waiting
for a decision, each with its backtest evidence and either "qualifies" or exactly what it is missing against the
evidence bar (warden.study min_trades, min_oos_trades, beat_by). There is no paper trial: Crown… makes a qualifying
challenger the champion and deploys it at once.
"""
import tkinter as tk
from datetime import datetime
from tkinter import messagebox, simpledialog, ttk

from dreadfox import game, gadgets, kinds, workshop
from dreadfox.theme import BG, GOLD, MUTED, PANEL, TEXT, cell_tooltips

WHO = {"fox": "🦊 Fox", "user": "👤 you", "warden": "🦉 owl", "owl": "🦉 owl"}
OK, WARN = "#7ed957", "#e0904a"


def _when(ts: str) -> str:
    try:
        return datetime.fromisoformat(str(ts).replace("Z", "+00:00")).astimezone().strftime("%a %d %b")
    except ValueError:
        return str(ts or "")[:10]


def _assign_shortfall(a: dict) -> str:
    """The evidence-bar shortfall from an assignment's stored backtest (no new backtest)."""
    bt = a.get("backtest") or {}
    if not bt.get("full"):
        return "no backtest yet"
    champ = None
    if bt.get("baseline_score") is not None:
        champ = {"full": {"score": bt["baseline_score"]}, "out_of_sample": {"score": bt.get("baseline_oos_score") or 0}}
    return gadgets.shortfall({"challenger": {"full": bt["full"], "out_of_sample": bt.get("oos") or {}}, "champion": champ})


def challenger_rows(d: dict | None = None) -> list:
    """Every challenger: waiting enchanted items + the owl's latest blueprints not yet crowned."""
    d = d or gadgets.load()
    out = []
    for a in gadgets.challengers(d) + gadgets.formers(d):
        r = d["recipes"].get(a["gid"], {}).get("recipe", {})
        bt = a.get("backtest") or {}
        f, o = bt.get("full") or {}, bt.get("oos") or {}
        miss = _assign_shortfall(a)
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


class StagingPage:                                           # kept name: the app builds it as the Champions page
    def __init__(self, parent, app):
        self.app, F, px = app, app.F, app.px
        self.F = F
        self.frame = pg = tk.Frame(parent, bg=BG)
        head = tk.Frame(pg, bg=BG)
        head.pack(fill="x", padx=px(10), pady=(px(8), px(2)))
        tk.Label(head, text="🏆 Champions: what governs each ticker", fg=GOLD, bg=BG,
                 font=F(13, "bold")).pack(side="left")
        self.sub = tk.Label(head, text="", fg=MUTED, bg=BG, font=F(9))
        self.sub.pack(side="left", padx=px(10))
        from dreadfox import controls
        self.controls = controls
        tk.Button(head, text="Forge now", bg=PANEL, fg=TEXT, font=F(10),
                  command=lambda: controls.forge_now(self.app, self.forge_lbl)).pack(side="right")
        self.forge_lbl = tk.Label(head, text="", fg=MUTED, bg=BG, font=F(9))
        self.forge_lbl.pack(side="right", padx=px(8))
        self.rule = tk.Label(pg, text="", fg=MUTED, bg=BG, font=F(9), anchor="w", justify="left")
        self.rule.pack(fill="x", padx=px(10))
        self.rule.bind("<Configure>", lambda e: self.rule.config(wraplength=max(100, e.width - px(10))))

        pw = tk.PanedWindow(pg, orient="vertical", bg=BG, sashwidth=px(5), bd=0)
        pw.pack(fill="both", expand=True, padx=px(10), pady=(px(4), px(10)))

        top = tk.Frame(pw, bg=BG)
        tbar = tk.Frame(top, bg=BG)
        tbar.pack(fill="x")
        tk.Label(tbar, text="Champions (select a ticker to see its challengers below)", fg=GOLD, bg=BG,
                 font=F(10, "bold")).pack(side="left")
        for text, cmd in (("Recall", self._recall), ("Deploy", self._deploy), ("Results…", self._champ_results)):
            tk.Button(tbar, text=text, bg=PANEL, fg=TEXT, font=F(9), command=cmd).pack(side="right", padx=(px(4), 0))
        self.tv = self._table(top, [("sym", "Ticker"), ("kind", "Kind"), ("champ", "Champion"), ("state", "Status"),
                                    ("since", "Since"), ("by", "Crowned by"), ("why", "Why"),
                                    ("best", "Best challenger"), ("n", "Waiting")],
                              [60, 90, 230, 190, 85, 85, 280, 300, 60])
        self.tv.bind("<<TreeviewSelect>>", lambda e: self._load_challengers())
        self.tv.bind("<Double-1>", lambda e: self._champ_results())
        pw.add(top, stretch="always", minsize=px(140))

        bot = tk.Frame(pw, bg=BG)
        bbar = tk.Frame(bot, bg=BG)
        bbar.pack(fill="x")
        self.ch_title = tk.Label(bbar, text="Challengers", fg=GOLD, bg=BG, font=F(10, "bold"))
        self.ch_title.pack(side="left")
        self.msg = tk.Label(bbar, text="", fg=MUTED, bg=BG, font=F(9))
        self.msg.pack(side="left", padx=px(8))
        tk.Button(bbar, text="Crown…", bg=GOLD, fg=BG, font=F(9, "bold"), command=self._crown).pack(side="right")
        tk.Button(bbar, text="Results…", bg=PANEL, fg=TEXT, font=F(9),
                  command=self._ch_results).pack(side="right", padx=(0, px(4)))
        tk.Button(bbar, text="Show all", bg=PANEL, fg=TEXT, font=F(9),
                  command=self._show_all).pack(side="right", padx=(0, px(4)))
        self.ct = self._table(bot, [("sym", "Ticker"), ("name", "Strategy"), ("from", "From"), ("tf", "Bars"),
                                    ("trades", "Trades (oos)"), ("ret", "Return"), ("bh", "Buy & hold"),
                                    ("score", "Score vs champion"), ("verdict", "Evidence"), ("lore", "Explanation")],
                              [60, 230, 150, 45, 90, 70, 80, 130, 330, 380])
        self.ct.bind("<Double-1>", lambda e: self._ch_results())
        pw.add(bot, stretch="always", minsize=px(140))
        for tv in (self.tv, self.ct):
            tv.tag_configure("ok", foreground=OK)
            tv.tag_configure("item", foreground=GOLD)
            tv.tag_configure("muted", foreground=MUTED)
            cell_tooltips(tv, F)
        from dreadfox.theme import flow
        for fr_ in (head, tbar, bbar):                       # web copy: toolbars wrap instead of losing buttons
            flow(fr_)
        self.champ_rows, self.ch_rows, self.filter, self._seen = {}, {}, None, None
        self.tick()

    def _table(self, parent, cols, widths):
        fr = tk.Frame(parent, bg=BG)
        fr.pack(fill="both", expand=True, pady=(self.app.px(2), 0))
        tv = ttk.Treeview(fr, columns=[c for c, _ in cols], show="headings", selectmode="browse")
        for (c, t), w in zip(cols, widths):
            tv.heading(c, text=t)
            tv.column(c, width=self.app.px(w), minwidth=self.app.px(30), anchor="w", stretch=True)
        sb = ttk.Scrollbar(fr, orient="vertical", command=tv.yview)
        tv.configure(yscrollcommand=sb.set)
        tv.pack(side="left", fill="both", expand=True)
        sb.pack(side="right", fill="y")
        return tv

    def tick(self):
        if self.app.page == "staging":
            self.load()
            st = self.controls.forge_status()
            self.forge_lbl.config(text=st, fg=GOLD if "is forging" in st else "#e0724a" if "FAILED" in st else MUTED)
        self.app.root.after(5000, self.tick)

    def load(self, force=False):
        files = (gadgets.LIB, gadgets.CHAMPS, workshop.DIR)
        sig = tuple(f.stat().st_mtime if f.exists() else 0 for f in files) + (datetime.now().minute // 5,)
        if not force and sig == self._seen:
            return
        self._seen = sig
        beat_by, mt, mo = gadgets.evidence_bar()
        self.rule.config(text=f"No paper trial. Every forge (after each hunt) crowns, per ticker, the best challenger that clears the bar; a replaced champion stays as a former champion and is re-tested each forge. A strategy takes over a ticker only when its backtest beats the "
                              f"current champion on the same history: at least {mt} trades, {mo} out-of-sample trades, "
                              f"a positive out-of-sample result and a score at least {beat_by:g} higher. Crowning "
                              "(by the rule in the forge, or you with Crown…) deploys it at once. Without a better one, "
                              "Fox Classic (his own rules) governs.")
        d = gadgets.load()
        champs = gadgets.champions()
        ch = challenger_rows(d)
        self.ch_all = ch
        by_sym = {}
        for x in ch:
            by_sym.setdefault(x["symbol"], []).append(x)
        assets = game.cfg().get("assets", {})
        syms = sorted({t for t, a in assets.items() if a.get("enabled", True) and not a.get("unknown")} | set(champs))
        sel = self.tv.selection()
        self.tv.delete(*self.tv.get_children())
        self.champ_rows = {}
        crowned = deployed = 0
        for s in syms:
            c = champs.get(s) or {"gid": "classic"}
            g = c["gid"]
            a = d["assign"].get(gadgets.key(g, s)) if g != "classic" else None
            r = d["recipes"].get(g, {}).get("recipe", {}) if a else {}
            waiting = by_sym.get(s, [])
            best = max(waiting, key=lambda x: (x["qualifies"], x.get("score") or -1e9), default=None)
            if a:
                crowned += 1
                cr = a.get("crowned") or {}
                if a["stage"] == "deployed":
                    deployed += 1
                    state, tag = "deployed: the item watcher trades it", "item"
                else:
                    state, tag = f"{a['stage']}: Fox Classic trades meanwhile", "muted"
                name = f"{kinds.icon(r.get('kind'), '✦')} {r.get('title') or r.get('name') or g}"
                since, by, why = _when(cr.get("at") or c.get("since")), WHO.get(cr.get("by"), cr.get("by", "")), cr.get("why", "")
            else:
                state, tag = "default (his own rules)", ""
                name, since, by, why = "🦊 Fox Classic", "", "", ""
            self.champ_rows[s] = (s, g, a, r)
            self.tv.insert("", "end", iid=s, tags=(tag,) if tag else (), values=(
                s, kinds.name_of(kinds.kind_for(s)), name, state, since, by, why,
                (f"{best['title']}: " + ("QUALIFIES" if best["qualifies"] else best["missing"])) if best else "–",
                len(waiting) or ""))
        q = sum(1 for x in ch if x["qualifies"])
        self.sub.config(text=f"{len(syms)} tickers · {crowned} crowned ({deployed} deployed) · "
                             f"{len(syms) - crowned} on Fox Classic · {q} of {len(ch)} challengers qualify")
        if sel and self.tv.exists(sel[0]):
            self.tv.selection_set(sel[0])
        self._load_challengers()

    def _show_all(self):
        self.tv.selection_remove(*self.tv.selection())
        self.filter = None
        self._load_challengers()

    def _load_challengers(self):
        sel = self.tv.selection()
        self.filter = sel[0] if sel else None
        rows = [x for x in getattr(self, "ch_all", []) if not self.filter or x["symbol"] == self.filter]
        rows.sort(key=lambda x: (not x["qualifies"], x["symbol"], -(x.get("score") or -1e9)))
        self.ch_title.config(text=f"Challengers for {self.filter}" if self.filter else "Challengers (all tickers)")
        self.ct.delete(*self.ct.get_children())
        self.ch_rows = {}
        pct = lambda v: "–" if v is None else f"{v:+.1f}%"
        for n, x in enumerate(rows):
            iid = f"{x['src']}|{x['symbol']}|{n}"
            self.ch_rows[iid] = x
            self.ct.insert("", "end", iid=iid, tags=("ok",) if x["qualifies"] else ("muted",), values=(
                x["symbol"], f"{kinds.icon(x.get('kind'), '·')} {x['title']}", x["from"], x.get("tf") or "",
                f"{x.get('trades', '?')} ({x.get('oos_trades', '?')})", pct(x.get("ret")), pct(x.get("bh")),
                f"{x.get('score')} vs {x.get('champ')}",
                "✓ qualifies: can be crowned" if x["qualifies"] else f"missing: {x['missing']}", x.get("lore", "")))
        if not rows:
            self.ct.insert("", "end", iid="none", tags=("muted",), values=(
                self.filter or "", "no challengers waiting", "", "", "", "", "", "", "", ""))

    # ---------- actions ----------
    def _ch_sel(self):
        sel = self.ct.selection()
        if not sel or sel[0] not in self.ch_rows:
            self.msg.config(text="select a challenger first", fg=WARN)
            return None
        return self.ch_rows[sel[0]]

    def _champ_sel(self):
        sel = self.tv.selection()
        if not sel:
            self.msg.config(text="select a ticker first", fg=WARN)
            return None
        return self.champ_rows.get(sel[0])

    def _crown(self):
        x = self._ch_sel()
        if not x:
            return
        if not x["qualifies"]:
            self.msg.config(text=f"{x['title']} does not qualify: {x['missing']}", fg=WARN)
            return
        why = simpledialog.askstring(
            "Crown", f"Crown “{x['title']}” on {x['symbol']}?\n\nIt becomes {x['symbol']}'s champion and is DEPLOYED at "
                     "once: the item watcher trades it with real money by its rules (broker guards, wards and the "
                     "Oath apply). The previous champion item there is recalled.\n\nWhy (for the journal):",
            initialvalue="crowned by the user on the Champions page", parent=self.app.root)
        if why is None:
            return
        self.msg.config(text="checking the evidence again…", fg=MUTED)
        self.app.root.update_idletasks()
        try:
            self.msg.config(text=workshop.crown(x["src"], x["symbol"], why.strip() or "crowned by the user", by="user"),
                            fg=GOLD)
        except ValueError as e:
            self.msg.config(text=str(e), fg=WARN)
        self.load(force=True)

    def _recall(self):
        x = self._champ_sel()
        if not x:
            return
        s, g, a, r = x
        if not a or a["stage"] != "deployed":
            self.msg.config(text=f"nothing deployed on {s}", fg=WARN)
            return
        if not messagebox.askyesno("Recall", f"Recall {r.get('title')} from {s}? Its open trade stays; Fox Classic "
                                   "governs the ticker until it is deployed again.", parent=self.app.root):
            return
        try:
            gadgets.recall(g, s, "recalled by the user on the Champions page", by="user")
            self.msg.config(text=f"{r.get('title')} recalled from {s}", fg=MUTED)
        except ValueError as e:
            self.msg.config(text=str(e), fg=WARN)
        self.load(force=True)

    def _deploy(self):
        x = self._champ_sel()
        if not x:
            return
        s, g, a, r = x
        if not a or a["stage"] == "deployed":
            self.msg.config(text=f"{s}: no recalled champion item to deploy", fg=WARN)
            return
        if not messagebox.askyesno("Deploy", f"Deploy {r.get('title')} on {s}? The item watcher will trade it with "
                                   "real money by its rules (guards, wards and the Oath apply).", parent=self.app.root):
            return
        try:
            gadgets.deploy(g, s, "deployed by the user on the Champions page", by="user")
            self.msg.config(text=f"{r.get('title')} deployed on {s}", fg=GOLD)
        except ValueError as e:
            self.msg.config(text=str(e), fg=WARN)
        self.load(force=True)

    def _champ_results(self):
        x = self._champ_sel()
        if not x:
            return
        from dreadfox.workshop_page import open_results
        s, g, a, r = x
        rec = r or gadgets.champion_recipe(s)
        open_results(self.app, s, rec, rec.get("title") or "Fox Classic", rec.get("kind", ""), rec.get("lore", ""),
                     f"champion of {s}")

    def _ch_results(self):
        x = self._ch_sel()
        if x:
            from dreadfox.workshop_page import open_results
            open_results(self.app, x["symbol"], x["recipe"], x["title"], x.get("kind") or "", x.get("lore", ""),
                         f"challenger {x['src']}")
