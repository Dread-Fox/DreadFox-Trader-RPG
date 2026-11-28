"""Dread Fox Trader: the desktop app (a normal window: resize, minimize, behind other windows).

Pages (sidebar): Overview (the Fox, the Warden, HP/mana, stats, chat) · Chat · Scanner ·
Inventory · Control. The layout adapts to the window: two columns when wide, one when narrow;
sprites, bars and the inventory rescale with the space they get. Text follows the desktop's
scaling; Ctrl + / Ctrl - / Ctrl 0 zoom the whole app.

  .venv/bin/python -m dreadfox.app [--page=chat|scanner|inventory|control]
"""
import json
import os
import sys
import threading
import tkinter as tk
import tkinter.font as tkfont
from datetime import datetime, timezone
from pathlib import Path
from tkinter import ttk

from PIL import Image, ImageSequence, ImageTk

from dreadfox import chat as chat_mod, game
from dreadfox.widget import (AGENT_STATE, ANIM, BAR, BG, GOLD_T, MUTED, PANEL, PRICES, STATES, TEXT, WARDEN_C,
                             _text_factor, load_frames)

HERE = Path(__file__).resolve().parent
PREFS = game.STATE / "app_window.json"
KILL = HERE / "KILL"
ICON = HERE / "assets" / "icon.png"
PAGES = [("overview", "🦊", "Overview"), ("chat", "💬", "Chat"), ("scanner", "📡", "Scanner"),
         ("battle", "⚔", "Battlefield"), ("inventory", "🎒", "Inventory"), ("control", "⚙", "Control")]
BATTLE_ART = HERE / "assets" / "battle"
VW, VH, GROUND = 960, 480, 300          # battlefield design size (scaled to the page)


def time_since(t: float) -> float:
    import time
    return time.time() - t


def _prefs() -> dict:
    try:
        return json.loads(PREFS.read_text())
    except (OSError, ValueError):
        return {}


def _save_prefs(**kw):
    game.STATE.mkdir(exist_ok=True)
    PREFS.write_text(json.dumps({**_prefs(), **kw}))


class ChatView:
    """Chat log + pending setting changes (Apply/Reject) + entry. Several can exist (Overview, Chat page)."""

    def __init__(self, parent, app, lines=8):
        F, px = app.F, app.px
        self.app = app
        self.box = tk.Frame(parent, bg=BG)
        head = tk.Frame(self.box, bg=BG)
        head.pack(fill="x")
        tk.Label(head, text="💬 Talk to the Fox", fg=GOLD_T, bg=BG, font=F(10, "bold")).pack(side="left")
        self.status = tk.Label(head, text="", fg=MUTED, bg=BG, font=F(9))
        self.status.pack(side="right")
        self.log = tk.Text(self.box, width=1, height=lines, wrap="word", bg=PANEL, fg=TEXT, relief="flat",
                           font=F(10), padx=px(6), pady=px(4), highlightthickness=0, cursor="arrow")
        self.log.pack(fill="both", expand=True, pady=(px(2), px(4)))
        for tag, col in (("user", "#9fd0f0"), ("fox", TEXT), ("system", MUTED), ("warden", WARDEN_C)):
            self.log.tag_configure(tag, foreground=col)
        for tag, col in (("who_user", "#9fd0f0"), ("who_fox", GOLD_T), ("who_warden", WARDEN_C)):
            self.log.tag_configure(tag, foreground=col, font=F(10, "bold"))
        self.log.config(state="disabled")
        self.pending = tk.Frame(self.box, bg=BG)
        self.pending.pack(fill="x")
        row = tk.Frame(self.box, bg=BG)
        row.pack(fill="x", pady=(px(4), 0))
        self.var = tk.StringVar()
        self.entry = tk.Entry(row, width=1, textvariable=self.var, bg=PANEL, fg=TEXT, insertbackground=GOLD_T,
                              relief="flat", font=F(10), highlightthickness=1, highlightcolor=GOLD_T,
                              highlightbackground="#3a2a3f")
        self.entry.pack(side="left", fill="x", expand=True, ipady=px(3))
        self.entry.bind("<Return>", lambda e: self.send())
        tk.Button(row, text="Send", command=self.send, bg=GOLD_T, fg=BG, relief="flat", activebackground="#f0c060",
                  font=F(10, "bold")).pack(side="left", padx=(px(4), 0))
        self.box.bind("<Configure>", lambda e: self._wrap(e.width))
        self._seen_hist = self._seen_pend = None

    def _wrap(self, width):
        for fr in self.pending.winfo_children():
            for w in fr.winfo_children():
                if isinstance(w, tk.Label):
                    w.config(wraplength=max(100, width - self.app.px(170)))

    def send(self):
        text = self.var.get().strip()
        if not text:
            return
        self.var.set("")
        try:
            chat_mod.send(text)
        except Exception as e:
            self.status.config(text=f"⚠ {e}")
        self.app.refresh_chats(force=True)

    def refresh(self, force=False):
        from dreadfox import settings as st
        m = chat_mod.HISTORY.stat().st_mtime if chat_mod.HISTORY.exists() else 0
        if force or m != self._seen_hist:
            self._seen_hist = m
            rows = chat_mod.history(60)
            log = self.log
            at_end = log.yview()[1] > 0.98
            log.config(state="normal")
            log.delete("1.0", "end")
            for h in rows:
                if h["role"] == "user":
                    log.insert("end", "You: ", "who_user")
                    log.insert("end", h["text"] + "\n", "user")
                elif h["role"] == "fox":
                    log.insert("end", "📜 Fox (from his run): " if h.get("note") else "Fox: ", "who_fox")
                    log.insert("end", h["text"] + "\n", "fox")
                elif h["role"] == "warden":
                    log.insert("end", "🦉 Warden: ", "who_warden")
                    log.insert("end", h["text"] + "\n", "warden")
                else:
                    log.insert("end", "· " + h["text"] + "\n", "system")
            if not rows:
                log.insert("end", "Ask the Fox anything, give him orders, or ask him to change a setting.", "system")
            log.config(state="disabled")
            if at_end or force:
                log.see("end")
        self.status.config(text="the Fox is thinking…" if chat_mod.busy() else "")
        from dreadfox import approvals
        pm = (st.PENDING.stat().st_mtime if st.PENDING.exists() else 0,
              approvals.F.stat().st_mtime if approvals.F.exists() else 0, len(approvals.pending()))
        if force or pm != self._seen_pend:
            self._seen_pend = pm
            for w in self.pending.winfo_children():
                w.destroy()
            for item in approvals.pending():
                fr = tk.Frame(self.pending, bg="#3a1418")
                fr.pack(fill="x", pady=(self.app.px(2), 0))
                tk.Label(fr, text=f"⚠ {item['reason']}. Sell {item['qty']} {item['symbol']} at a loss? "
                                  "(no answer = hold)", fg="#f0b0a0", bg="#3a1418", font=self.app.F(9), anchor="w",
                         justify="left", wraplength=max(100, self.box.winfo_width() - self.app.px(220))).pack(
                    side="left", fill="x", expand=True, padx=self.app.px(4))
                tk.Button(fr, text="Hold", bg="#2a2033", fg=TEXT, relief="flat", font=self.app.F(9),
                          command=lambda i=item["id"]: self.app.loss(i, False)).pack(side="right", padx=2)
                tk.Button(fr, text="Sell at a loss", bg="#c0302a", fg=TEXT, relief="flat", font=self.app.F(9, "bold"),
                          command=lambda i=item["id"]: self.app.loss(i, True)).pack(side="right", padx=2)
            for item in st._read(st.PENDING, []):
                fr = tk.Frame(self.pending, bg=PANEL)
                fr.pack(fill="x", pady=(self.app.px(2), 0))
                txt = f"⚙ {item['path']}: {item['old']} → {item['new']}" + ("  🔒" if item.get("locked") else "")
                tk.Label(fr, text=txt, fg=GOLD_T, bg=PANEL, font=self.app.F(9), anchor="w", justify="left",
                         wraplength=max(100, self.box.winfo_width() - self.app.px(170))).pack(
                    side="left", fill="x", expand=True, padx=self.app.px(4))
                tk.Button(fr, text="Reject", bg="#2a2033", fg=TEXT, relief="flat", font=self.app.F(9),
                          command=lambda i=item["id"]: self.app.pending(i, False)).pack(side="right", padx=2)
                tk.Button(fr, text="Apply", bg="#3fa34d", fg=BG, relief="flat", font=self.app.F(9, "bold"),
                          command=lambda i=item["id"]: self.app.pending(i, True)).pack(side="right", padx=2)


class App:
    def __init__(self, page="overview"):
        self.root = tk.Tk(className="DreadFox")
        self.root.title("Dread Fox Trader")
        self.root.configure(bg=BG)
        try:
            self._icon = ImageTk.PhotoImage(Image.open(ICON).resize((128, 128)))
            self.root.iconphoto(True, self._icon)
        except Exception:
            pass
        probe = tkfont.Font(family="DejaVu Sans Mono", size=-100)
        fscale = probe.metrics("linespace") / 117.0              # the desktop's text scale (Xft.dpi / 96)
        tf = _text_factor()
        zoom = float(_prefs().get("zoom", 1.0))
        self.S = max(0.5, fscale / tf) * zoom                    # graphics scale = the desktop's UI scale
        S = self.S
        self.F = lambda size, *st: ("DejaVu Sans Mono", -max(6, round(size * S * tf / fscale)), *st)
        self.F.scale = S * tf
        p = _prefs()
        self.root.geometry(p.get("geometry") or f"{round(1050 * S)}x{round(720 * S)}")
        self.root.minsize(round(380 * S), round(340 * S))
        self.root.protocol("WM_DELETE_WINDOW", self.close)
        for seq, z in (("<Control-plus>", 1.15), ("<Control-equal>", 1.15), ("<Control-minus>", 1 / 1.15),
                       ("<Control-0>", None)):
            self.root.bind(seq, lambda e, z=z: self.rezoom(z))
        self._style()

        self.root.grid_columnconfigure(1, weight=1)
        self.root.grid_rowconfigure(0, weight=1)
        self.side = tk.Frame(self.root, bg=PANEL)
        self.side.grid(row=0, column=0, sticky="ns")
        self.body = tk.Frame(self.root, bg=BG)
        self.body.grid(row=0, column=1, sticky="nsew")
        self.body.grid_rowconfigure(0, weight=1)
        self.body.grid_columnconfigure(0, weight=1)
        self.nav, self.pages, self.page = {}, {}, None
        for key, icon, label in PAGES:
            b = tk.Button(self.side, text=f"{icon}  {label}", anchor="w", bg=PANEL, fg=TEXT, relief="flat",
                          activebackground="#2a2033", activeforeground=GOLD_T, font=self.F(11),
                          command=lambda k=key: self.show(k))
            b.pack(fill="x", padx=self.px(4), pady=(self.px(4), 0), ipady=self.px(6))
            self.nav[key] = (b, icon, label)
        self.rh_btn = tk.Button(self.side, text="● Robinhood", anchor="w", bg=PANEL, fg=MUTED, relief="flat",
                                activebackground="#2a2033", font=self.F(10), command=self.reconnect)
        self.rh_btn.pack(side="bottom", fill="x", padx=self.px(4), pady=(0, self.px(2)), ipady=self.px(4))
        self.rh = {"status": "unknown", "detail": ""}
        self.pause_btn = tk.Button(self.side, text="⏸  Pause", anchor="w", bg=PANEL, fg=TEXT, relief="flat",
                                   activebackground="#2a2033", font=self.F(11), command=self.toggle_pause)
        self.pause_btn.pack(side="bottom", fill="x", padx=self.px(4), pady=self.px(8), ipady=self.px(6))
        self.compact = None

        self.chats = []
        self.sheet = self.hb = None
        self.agent = {"state": "idle", "message": ""}
        self._mt = {}
        self._build_overview()
        self.root.bind("<Configure>", self._on_root_resize)
        self.show(page if page in dict((k, 1) for k, _, _ in PAGES) else "overview")
        self._draw_wards()
        self.refresh()
        self._rh_check()
        self._ward_check()

    # ---------- helpers ----------
    def px(self, v):
        return round(v * self.S)

    def _style(self):
        st = ttk.Style(self.root)
        st.theme_use("clam")
        rh = tkfont.Font(font=self.F(10)).metrics("linespace") + self.px(6)
        st.configure("Treeview", background=PANEL, fieldbackground=PANEL, foreground=TEXT, font=self.F(10),
                     rowheight=rh, borderwidth=0)
        st.configure("Treeview.Heading", background="#2a2033", foreground=GOLD_T, font=self.F(10, "bold"))
        st.map("Treeview", background=[("selected", "#3a2a4f")])
        st.configure("Vertical.TScrollbar", background=PANEL, troughcolor=BG)

    def _changed(self, path: Path) -> bool:
        m = path.stat().st_mtime if path.exists() else 0
        if self._mt.get(path) != m:
            self._mt[path] = m
            return True
        return False

    def rezoom(self, factor):
        z = 1.0 if factor is None else min(3.0, max(0.4, float(_prefs().get("zoom", 1.0)) * factor))
        _save_prefs(zoom=round(z, 3), geometry=self.root.geometry())
        self.root.destroy()
        os.execv(sys.executable, [sys.executable, "-m", "dreadfox.app", f"--page={self.page}"])

    def close(self):
        _save_prefs(geometry=self.root.geometry())
        self.root.destroy()

    # ---------- pages ----------
    def show(self, key):
        if key not in self.pages:
            builder = {"chat": self._build_chat_page, "scanner": self._build_scanner, "battle": self._build_battle,
                       "inventory": self._build_inventory, "control": self._build_control}[key]
            builder()
        for k, fr in self.pages.items():
            if k == key:
                fr.grid(row=0, column=0, sticky="nsew")
            else:
                fr.grid_remove()
        for k, (b, _, _) in self.nav.items():
            b.config(bg="#2a2033" if k == key else PANEL, fg=GOLD_T if k == key else TEXT)
        self.page = key
        if key == "scanner":
            self._scanner_load(force=True)
        if key == "battle":
            self._battle_poll()

    def _on_root_resize(self, e):
        if e.widget is not self.root:
            return
        compact = e.width < self.px(760)
        if compact != self.compact:
            self.compact = compact
            for k, (b, icon, label) in self.nav.items():
                b.config(text=icon if compact else f"{icon}  {label}")
            self._sync_pause()
            self._rh_show(self.rh)
            self._layout_overview()

    # ---------- overview ----------
    def _build_overview(self):
        F, px = self.F, self.px
        pg = tk.Frame(self.body, bg=BG)
        self.pages["overview"] = pg
        self.banner = tk.Label(pg, text="", bg="#8a1c1c", fg="#fff0e0", font=F(12, "bold"), anchor="w",
                               justify="left", padx=px(10), pady=px(6))
        self.ov_left = tk.Frame(pg, bg=BG)
        self.ov_right = tk.Frame(pg, bg=BG)
        self.title = tk.Label(self.ov_left, text="DREAD FOX", fg=GOLD_T, bg=BG, font=F(15, "bold"))
        self.title.pack(fill="x", pady=(px(6), 0))
        self.sub = tk.Label(self.ov_left, text="", fg=MUTED, bg=BG, font=F(10))
        self.sub.pack(fill="x")
        self.canvas = tk.Canvas(self.ov_left, bg=BG, highlightthickness=0, width=px(200), height=px(200))
        self.canvas.pack(fill="both", expand=True)
        self.sprite_id = self.canvas.create_image(0, 0, anchor="center")
        self.owl_id = self.canvas.create_image(0, 0, anchor="se", state="hidden")
        self.canvas.bind("<Configure>", self._on_canvas)
        self.canvas.bind("<Double-Button-1>", lambda e: self._toggle_view())
        self.view = "body"
        self.sprite_h = px(200)
        self.cache, self.owl_cache = {}, {}
        self.anim_key = self.owl_key = None
        self.frame_i = self.owl_i = 0
        self.after_id = self.owl_after = None
        self._canvas_job = None

        R = self.ov_right
        self.bar = tk.Canvas(R, height=px(18), bg=BG, highlightthickness=0)
        self.bar.pack(fill="x", padx=px(10), pady=(px(10), px(2)))
        self.hp = tk.Label(R, text="", fg=TEXT, bg=BG, font=F(12, "bold"))
        self.hp.pack(fill="x")
        row = tk.Frame(R, bg=BG)
        row.pack()
        self.pnl = tk.Label(row, text="", fg=BAR["gold"], bg=BG, font=F(11, "bold"))
        self.pnl.pack(side="left", padx=px(8))
        self.pnl_red = tk.Label(row, text="", fg="#e0524a", bg=BG, font=F(11, "bold"))
        self.pnl_red.pack(side="left", padx=px(8))
        self.mana_bar = tk.Canvas(R, height=px(12), bg=BG, highlightthickness=0)
        self.mana_bar.pack(fill="x", padx=px(10), pady=(px(4), 0))
        self.mana_lbl = tk.Label(R, text="", fg=BAR["mana"], bg=BG, font=F(10, "bold"))
        self.mana_lbl.pack(fill="x")
        self.other_lbl = tk.Label(R, text="", fg=MUTED, bg=BG, font=F(9))
        self.other_lbl.pack(fill="x")
        self.ward_lbl = tk.Label(R, text="", fg=MUTED, bg=BG, font=F(10, "bold"))
        self.ward_lbl.pack(fill="x")
        self.info = tk.Label(R, text="", fg=MUTED, bg=BG, font=F(10), justify="center")
        self.info.pack(fill="x")
        self.msg = tk.Label(R, text="", fg=TEXT, bg=PANEL, font=F(10), justify="left", anchor="w",
                            padx=px(6), pady=px(4))
        self.msg.pack(fill="x", padx=px(8), pady=(px(6), px(4)))
        for cv in (self.bar, self.mana_bar):
            cv.bind("<Configure>", lambda e: self.hb and self._draw_bar())
        R.bind("<Configure>", lambda e: self._wrap_right(e.width))
        pg.bind("<Configure>", lambda e: self.banner.config(wraplength=max(200, e.width - self.px(30))))
        cv_ = ChatView(R, self, lines=6)
        cv_.box.pack(fill="both", expand=True, padx=px(8), pady=(0, px(8)))
        self.chats.append(cv_)
        self._layout_overview()

    def _wrap_right(self, width):
        for lbl in (self.msg, self.info, self.mana_lbl, self.other_lbl, self.ward_lbl):
            lbl.config(wraplength=max(120, width - self.px(30)))

    def _layout_overview(self):
        pg = self.pages["overview"]
        for w in (self.ov_left, self.ov_right):
            w.grid_forget()
        for i in range(2):
            pg.grid_columnconfigure(i, weight=0)
            pg.grid_rowconfigure(i, weight=0)
        for i in range(3):
            pg.grid_rowconfigure(i, weight=0)
        self.banner.grid(row=0, column=0, columnspan=2, sticky="ew")   # shown only when a ward warns
        if not self.banner.cget("text"):
            self.banner.grid_remove()
        if self.compact:                                   # one column: Fox on top, stats + chat below
            self.ov_left.grid(row=1, column=0, sticky="nsew")
            self.ov_right.grid(row=2, column=0, sticky="nsew")
            pg.grid_columnconfigure(0, weight=1)
            pg.grid_rowconfigure(1, weight=2)
            pg.grid_rowconfigure(2, weight=3)
        else:                                              # two columns: Fox left, stats + chat right
            self.ov_left.grid(row=1, column=0, sticky="nsew")
            self.ov_right.grid(row=1, column=1, sticky="nsew")
            pg.grid_columnconfigure(0, weight=2)
            pg.grid_columnconfigure(1, weight=3)
            pg.grid_rowconfigure(1, weight=1)

    def _on_canvas(self, e):
        if self._canvas_job:
            self.root.after_cancel(self._canvas_job)
        self._canvas_job = self.root.after(150, lambda: self._resize_sprites(e.width, e.height))

    def _resize_sprites(self, w, h):
        self.sprite_h = max(60, min(h - self.px(8), round(w * 0.95)))
        self.canvas.coords(self.sprite_id, w // 2, h // 2)
        self.canvas.coords(self.owl_id, w - self.px(6), h - self.px(4))
        for job in (self.after_id, self.owl_after):       # stop pending frames before reloading at the new size
            if job:
                self.root.after_cancel(job)
        self.after_id = self.owl_after = None
        self.anim_key = self.owl_key = None

    def _toggle_view(self):
        self.view = "portrait" if self.view == "body" else "body"
        self.anim_key = None

    def _ensure_anim(self):
        key = f"portrait_{self.sheet['health'] if self.sheet else 'healthy'}" if self.view == "portrait" else \
            (self.agent.get("state", "idle") if self.agent.get("state", "idle") in STATES else "idle")
        if key == self.anim_key:
            return
        ck = (key, self.sprite_h)
        if ck not in self.cache:
            self.cache = {k: v for k, v in self.cache.items() if k[1] == self.sprite_h}
            self.cache[ck] = load_frames(ANIM / f"{key}.webp", self.sprite_h)
        self.anim_key, self.frame_i = key, 0
        if self.after_id:
            self.root.after_cancel(self.after_id)
        self._tick()

    def _tick(self):
        if (self.anim_key, self.sprite_h) not in self.cache:     # resized meanwhile: _ensure_anim restarts it
            self.after_id = None
            return
        frames, durs = self.cache[(self.anim_key, self.sprite_h)]
        self.canvas.itemconfig(self.sprite_id, image=frames[self.frame_i])
        self.frame_i += 1
        if self.frame_i >= len(frames):
            self.frame_i = 0
            if self.anim_key in ("done", "raid"):           # finales play, then rest
                self.agent = {**self.agent, "state": "idle"}
                self.anim_key = None
                self.after_id = self.root.after(400, self._ensure_anim)
                return
        self.after_id = self.root.after(durs[self.frame_i - 1 if self.frame_i else -1], self._tick)

    def _owl_frames(self, key):
        h = max(30, round(self.sprite_h * 0.42))
        ck = (key, h)
        if ck not in self.owl_cache:
            im = Image.open(ANIM / f"{key}.webp")
            frames, durs = [], []
            for f in ImageSequence.Iterator(im):
                f = f.convert("RGBA").resize((round(f.width * h / f.height), h), Image.NEAREST)
                frames.append(ImageTk.PhotoImage(f))
                durs.append(max(40, f.info.get("duration", 100)))
            self.owl_cache[ck] = (frames, durs)
        return self.owl_cache[ck]

    def _owl_update(self):
        last = next((h for h in reversed(chat_mod.history(20)) if h["role"] == "warden"), None)
        recent = False
        if last:
            try:
                recent = (datetime.now(timezone.utc) - datetime.fromisoformat(last["ts"])).total_seconds() < 90
            except ValueError:
                pass
        key = ("warden_veto" if last["text"].startswith("VETO") else "warden_nod") if recent else \
            ("warden_idle" if self.agent.get("state") == "ponder" else None)
        if key == self.owl_key:
            return
        self.owl_key, self.owl_i = key, 0
        if self.owl_after:
            self.root.after_cancel(self.owl_after)
            self.owl_after = None
        if key is None:
            self.canvas.itemconfig(self.owl_id, state="hidden")
            return
        self.canvas.itemconfig(self.owl_id, state="normal")
        self._owl_tick()

    def _owl_tick(self):
        if self.owl_key is None:
            self.owl_after = None
            return
        frames, durs = self._owl_frames(self.owl_key)
        i = self.owl_i
        if self.owl_key != "warden_idle" and i >= len(frames):
            return
        self.canvas.itemconfig(self.owl_id, image=frames[i % len(frames)])
        self.owl_i = i + 1
        self.owl_after = self.root.after(durs[i % len(durs)], self._owl_tick)

    def _draw_stats(self):
        s, hb = self.sheet, self.hb
        self.title.config(text=f"DREAD FOX · Lv{s['level']}")
        self.sub.config(text=s["title"] + (" · DEMOTED" if s["demoted"] else ""))
        self.hp.config(text=f"HP ${hb['equity']:,.0f} / {hb['peak_hp']:,.0f}   cash ${hb['cash']:,.0f}")
        if hb.get("mana") is not None:
            try:
                asof = datetime.fromisoformat(hb["mana_ts"]).astimezone().strftime("%a %H:%M")
            except (TypeError, ValueError):
                asof = "?"
            self.mana_lbl.config(text=f"mana ${hb['mana']:,.0f} free of ${hb['peak_mana']:,.0f} · {asof}\n"
                                      + (f"borrowed on margin ${hb['borrowed']:,.0f}" if hb["borrowed"] > 0
                                         else f"cash ${hb['cash']:,.0f}, no margin used"))
        else:
            self.mana_lbl.config(text="mana: waiting for the Fox's next run")
        oth = (s.get("account") or {}).get("other_accounts") or []
        self.other_lbl.config(text="   ".join(f"{o['label']} acct ${o['total_value']:,.2f}" for o in oth))
        self.pnl.config(text=(f"gold {hb['gain_pnl']:+,.0f}" if hb["gain_value"] else ""))
        self.pnl_red.config(text=(f"red {hb['loss_pnl']:+,.0f}" if hb["loss_value"] else ""))
        c = game.cfg()
        els = []
        for p in (s.get("account") or {}).get("positions", []):
            ic = game.asset_info(p["symbol"], c)["element_icon"]
            if ic not in els:
                els.append(ic)
        lim = game.limits_for(s, c)
        oath = "⚜ Iron Purse" if lim.get("iron_purse") else "🩸 Blood Price"
        eye = {"healthy": "amber", "wounded": "red", "critical": "dim"}[s["health"]]
        wd = s.get("warden") or {}
        rec = wd.get("record", {})
        warden = (f"\n🦉 Warden Lv{wd.get('level', 1)} {wd.get('title', '')} · XP {wd.get('xp', 0)} · "
                  f"{rec.get('right', 0)}✓ {rec.get('wrong', 0)}✗"
                  + (f" · {rec['pending']} pending" if rec.get("pending") else "")) if wd else ""
        self.info.config(text=f"{s['health']} (eyes {eye}) · XP {s['xp']} · {oath}{warden}\n"
                              f"next level ${s['next_level_at']:,.0f} · {' '.join(els) or 'no gear'}"
                              + (f"\n⚠ ENCUMBERED: {', '.join(lim['encumbered'])}" if lim["encumbered"] else "")
                              + ("\n★ PROMOTION READY: awaiting your approval" if s["promotion_ready"] else ""))
        self._draw_bar()

    def _draw_bar(self):
        hb = self.hb
        for cv, kind in ((self.bar, "hp"), (self.mana_bar, "mana")):
            bw, bh = max(cv.winfo_width(), 40), max(cv.winfo_height(), 8)
            seg = (bw - 4) / hb["segments"]
            cv.delete("all")
            cv.create_rectangle(1, 1, bw - 1, bh - 1, outline=BAR["edge"], fill=BAR["empty"])
            if kind == "hp":
                cols = ([BAR["cash"]] * hb["seg_cash"] + [BAR["gold"]] * hb["seg_gold"] +
                        [BAR["red"]] * hb["seg_red"] + [BAR["damage"]] * hb["seg_damage"])
            else:
                n = hb.get("mana_segments") or 0
                cols = [BAR["mana"] if k < n else BAR["mana_empty"] for k in range(hb["segments"])]
            pad = max(2, round(bh * 0.18))
            for k, col in enumerate(cols):
                x0 = 2 + k * seg
                cv.create_rectangle(x0, pad, x0 + seg - 1, bh - pad, outline="", fill=col)

    def _draw_wards(self):
        from dreadfox import wards
        st = wards._load()
        if not st.get("cushion"):
            self.ward_lbl.config(text="🛡 Brink Ward: checking…", fg=MUTED)
            self.banner.config(text="")
            self.banner.grid_remove()
            return
        cu, lvl = st["cushion"], st.get("brink", "ok")
        col = {"ok": "#3fa34d", "warning": "#e0904a", "danger": "#e0524a"}.get(lvl, MUTED)
        when = datetime.fromisoformat(st["ts"]).astimezone().strftime("%a %H:%M")
        halt = " · DAILY LOSS LIMIT: no buys today" if st.get("day_halt") and st.get("day_halt") == st.get("day") else ""
        live = st.get("source") == "live"
        self.ward_lbl.config(fg=col, text=f"🛡 Brink Ward {lvl.upper()}: cushion ${cu['cushion']:,.0f} "
                                         f"({cu['cushion_pct']}%)"
                                         + (f" · today {st.get('day_change_pct', 0):+.1f}% · room ${st.get('room', 0):,.0f}"
                                            if live else " · from the last account snapshot")
                                         + f" · {when}{halt}")
        if lvl in ("warning", "danger") or halt:
            b = self.F.scale
            msg = (f"⚠ BRINK WARD {lvl.upper()}: margin cushion ${cu['cushion']:,.0f} ({cu['cushion_pct']}% of equity "
                   f"${cu['equity']:,.0f}), borrowed ${cu['borrowed']:,.0f}. "
                   + ("Below Robinhood's maintenance requirement: a drop could bring a margin call. "
                      "New buys are blocked; gains are sold when possible (never at a loss)."
                      if lvl == "danger" else "New buys are blocked until the cushion is back above "
                      f"{game.cfg().get('brink_ward', {}).get('block_pct', 10)}%.") + halt)
            self.banner.config(text=msg, bg="#8a1c1c" if lvl == "danger" else "#7a4a10")
            self.banner.grid()
        else:
            self.banner.config(text="")
            self.banner.grid_remove()

    def _draw_msg(self):
        a = self.agent
        try:
            ts = datetime.fromisoformat(a["ts"]).astimezone().strftime("%H:%M")
        except (KeyError, ValueError):
            ts = ""
        self.msg.config(text=f"[{a.get('state', 'idle')}{' ' + ts if ts else ''}] {a.get('message', '')}".strip())

    # ---------- chat page ----------
    def _build_chat_page(self):
        pg = tk.Frame(self.body, bg=BG)
        self.pages["chat"] = pg
        cv = ChatView(pg, self, lines=20)
        cv.box.pack(fill="both", expand=True, padx=self.px(10), pady=self.px(10))
        self.chats.append(cv)
        cv.refresh(force=True)

    def refresh_chats(self, force=False):
        for c in self.chats:
            c.refresh(force)

    def pending(self, pid, ok):
        from dreadfox import settings as st
        try:
            if ok:
                it = st.apply(pid)
                chat_mod.append("system", f"Applied: {it['path']} {it['old']} → {it['new']}")
                if getattr(self, "control", None):
                    self.control.reload()
            else:
                st.reject(pid)
                chat_mod.append("system", f"Rejected change {pid}")
        except Exception as e:
            chat_mod.append("system", f"Could not apply {pid}: {e}")
        self.sheet = None
        self.refresh_chats(force=True)

    # ---------- scanner page ----------
    def _build_scanner(self):
        F, px = self.F, self.px
        pg = tk.Frame(self.body, bg=BG)
        self.pages["scanner"] = pg
        head = tk.Frame(pg, bg=BG)
        head.pack(fill="x", padx=px(10), pady=(px(8), px(4)))
        tk.Label(head, text="📡 Sector scanner", fg=GOLD_T, bg=BG, font=F(13, "bold")).pack(side="left")
        self.scan_ts = tk.Label(head, text="", fg=MUTED, bg=BG, font=F(9))
        self.scan_ts.pack(side="left", padx=px(10))
        self.scan_btn = tk.Button(head, text="Rescan now", bg=PANEL, fg=TEXT, relief="flat", font=F(10),
                                  command=self._scanner_rescan)
        self.scan_btn.pack(side="right")
        pw = tk.PanedWindow(pg, orient="vertical", bg=BG, sashwidth=px(5), bd=0)
        pw.pack(fill="both", expand=True, padx=px(10), pady=(0, px(10)))

        def table(cols, widths):
            fr = tk.Frame(pw, bg=BG)
            tv = ttk.Treeview(fr, columns=[c for c, _ in cols], show="headings")
            for (c, title), w in zip(cols, widths):
                tv.heading(c, text=title)
                tv.column(c, width=px(w), minwidth=px(30), stretch=True, anchor="w")
            sb = ttk.Scrollbar(fr, orient="vertical", command=tv.yview)
            tv.configure(yscrollcommand=sb.set)
            tv.pack(side="left", fill="both", expand=True)
            sb.pack(side="right", fill="y")
            pw.add(fr, stretch="always")
            return tv
        self.tv_sec = table([("rank", "#"), ("sector", "Sector"), ("state", "State"), ("score", "Score"),
                             ("rs20", "RS20"), ("rs60", "RS60"), ("up", "Uptrend"), ("sup", "Support"),
                             ("weight", "Budget")], [30, 190, 120, 60, 60, 60, 70, 70, 70])
        self.tv_set = table([("score", "Score"), ("sym", "Ticker"), ("sector", "Sector"), ("type", "Setup"),
                             ("reason", "Why")], [55, 80, 160, 110, 420])
        self.tv_qs = table([("sym", "⚡ Quick Strike"), ("sector", "Sector"), ("hit", "Hit rate"),
                            ("n", "Pullbacks"), ("ready", "Ready now")], [110, 160, 80, 80, 90])
        for tv in (self.tv_sec, self.tv_set, self.tv_qs):
            for tag, col in (("leading", "#7ed957"), ("strong", "#b8e07a"), ("finding_support", "#e0c060"),
                             ("sold_off", "#e0724a"), ("weak", "#c0606a"), ("neutral", TEXT)):
                tv.tag_configure(tag, foreground=col)
        self._scan_seen = None

    def _scanner_load(self, force=False):
        from dreadfox import scanner, signals
        if "scanner" not in self.pages or not scanner.BOARD.exists():
            return
        m = scanner.BOARD.stat().st_mtime
        if not force and m == self._scan_seen:
            return
        self._scan_seen = m
        b = json.loads(scanner.BOARD.read_text())
        c = game.cfg()
        w = signals.council_from_scanner(b["sectors"], {}, c.get("scanner", {}).get("reversal", {}).get("min_weight", 0.1))
        self.scan_ts.config(text=f"updated {datetime.fromisoformat(b['ts']).astimezone():%a %H:%M} · vs {b['benchmark']}")
        for tv in (self.tv_sec, self.tv_set, self.tv_qs):
            tv.delete(*tv.get_children())
        for sec, r in b["sectors"].items():
            icon = c.get("elements", {}).get(sec, {}).get("icon", "·")
            self.tv_sec.insert("", "end", tags=(r["state"],), values=(
                r["rank"], f"{icon} {sec}", r["state"].replace("_", " "), f"{r['score']:+.1f}", f"{r['rs20']:+.1f}",
                f"{r['rs60']:+.1f}", f"{r['uptrend_share']:.0%}", f"{r['reversal_share']:.0%}",
                f"{w.get(sec, {}).get('weight', 0):.0%}"))
        for x in b["setups"][:60]:
            st_ = b["sectors"].get(x["sector"], {}).get("state", "neutral")
            self.tv_set.insert("", "end", tags=(st_,), values=(f"{x['score']:.0f}", f"{x['icon']} {x['symbol']}",
                                                               x["sector"], x["type"].replace("_", " "), x["reason"]))
        from dreadfox import scalps
        if scalps.STATE_F.exists():
            qs = json.loads(scalps.STATE_F.read_text())
            for sym, x in sorted(qs["candidates"].items(), key=lambda kv: -(kv[1].get("hit_rate") or 0)):
                self.tv_qs.insert("", "end", tags=("leading" if x.get("ready") else "neutral",), values=(
                    sym, x["sector"], x.get("hit_rate"), x.get("touches"), "YES" if x.get("ready") else ""))

    def _scanner_rescan(self):
        self.scan_btn.config(state="disabled", text="Scanning…")

        def work():
            try:
                from dreadfox import scanner
                scanner.scan()
            except Exception as e:
                self.root.after(0, lambda: self.scan_ts.config(text=f"⚠ scan failed: {e}"))
            self.root.after(0, lambda: (self.scan_btn.config(state="normal", text="Rescan now"),
                                        self._scanner_load(force=True)))
        threading.Thread(target=work, daemon=True).start()

    # ---------- battlefield (Level 2 order book: bulls = bids, bears = asks) ----------
    def _build_battle(self):
        F, px = self.F, self.px
        pg = tk.Frame(self.body, bg=BG)
        self.pages["battle"] = pg
        head = tk.Frame(pg, bg=PANEL)
        head.pack(fill="x")
        tk.Label(head, text="⚔ BATTLEFIELD", fg=GOLD_T, bg=PANEL, font=F(12, "bold")).pack(side="left", padx=px(8))
        self.bt_sym = tk.StringVar()
        c = game.cfg()
        acct = json.loads(game.ACCOUNT.read_text()) if game.ACCOUNT.exists() else {}
        held = [p["symbol"] for p in acct.get("positions", [])]        # your holdings first
        rest = sorted(c["assets"], key=lambda t: (c["assets"][t]["sectors"][0], t))
        self.bt_list = held + [t for t in rest if t not in held]
        self.bt_sym.set(self.bt_list[0] if self.bt_list else "AGQ")
        cb = ttk.Combobox(head, textvariable=self.bt_sym, values=self.bt_list, width=8, font=F(11), state="readonly")
        cb.pack(side="left", padx=px(6), pady=px(4))
        cb.bind("<<ComboboxSelected>>", lambda e: self._battle_poll(force=True))
        self.bt_src = tk.Label(head, text="", bg=PANEL, fg=BG, font=F(9, "bold"), padx=px(4))
        self.bt_src.pack(side="left", padx=px(4))
        self.bt_px = tk.Label(head, text="", bg=PANEL, fg=TEXT, font=F(11, "bold"))
        self.bt_px.pack(side="left", padx=px(6))
        self.bt_verdict = tk.Label(head, text="", bg=PANEL, fg=GOLD_T, font=F(11, "bold"))
        self.bt_verdict.pack(side="left", padx=px(10))
        self.bt_ts = tk.Label(head, text="", bg=PANEL, fg=MUTED, font=F(9))
        self.bt_ts.pack(side="right", padx=px(8))
        self.bt_cv = tk.Canvas(pg, bg=BG, highlightthickness=0)
        self.bt_cv.pack(fill="both", expand=True)
        tk.Label(pg, text="Each regiment is a price level; real levels hold ≥ the anti-spoofing share of the largest "
                          "one, tiny ladders are ghost squads (no power). The front leans toward the weaker army.",
                 fg=MUTED, bg=BG, font=F(9), justify="left", anchor="w").pack(fill="x", padx=px(8), pady=px(4))
        self.bt_cv.bind("<Configure>", lambda e: self._battle_draw())
        self.bt_data, self.bt_frame, self.bt_img, self.bt_busy = None, 0, {}, False
        self._battle_anim()

    def _bt_sprite(self, key, scale, ghost=False):
        ck = (key, round(scale, 3), ghost)
        if ck not in self.bt_img:
            im = Image.open(BATTLE_ART / f"{key}.png").convert("RGBA")
            im = im.resize((max(1, round(im.width * scale)), max(1, round(im.height * scale))), Image.NEAREST)
            if ghost:                                    # phantom orders: pale blue, mostly transparent
                r, g, b, a = im.split()
                tint = Image.new("RGBA", im.size, (159, 176, 255, 0))
                im = Image.blend(im, tint, 0.45)
                im.putalpha(a.point(lambda v: v * 0.25))
            self.bt_img[ck] = ImageTk.PhotoImage(im)
        return self.bt_img[ck]

    def _battle_poll(self, force=False):
        if "battle" not in self.pages or self.bt_busy:
            return
        sym = self.bt_sym.get()
        self.bt_busy = True

        def work():
            from dreadfox.battle import DEMO, DEMO_QUOTES, battle_from_book
            c = game.cfg()
            try:
                import rh_individual.broker as broker
                broker.login()
                book = broker.rh.get_pricebook_by_symbol(sym) or {}
                quote = (broker.rh.get_quotes(sym) or [None])[0]
                b = {**battle_from_book(sym, book, quote, c), "source": "live"}
            except Exception as e:
                b = {"symbol": sym, "status": "error", "reason": f"{type(e).__name__}: {e}", "bulls": [],
                     "bears": [], "source": "live"}
            if b["status"] != "ok" and sym in DEMO:
                b = {**battle_from_book(sym, DEMO[sym], DEMO_QUOTES[sym], c), "source": "demo",
                     "live_reason": b.get("reason")}
            self.root.after(0, lambda: self._battle_got(b))
        threading.Thread(target=work, daemon=True).start()

    def _battle_got(self, b):
        self.bt_busy = False
        if b["symbol"] != self.bt_sym.get():
            return
        self.bt_data = b
        live = b.get("source") == "live"
        self.bt_src.config(text="LIVE" if live else "DEMO (market closed)", bg="#3fa34d" if live else "#e0904a")
        self.bt_px.config(text=f"${b['last']:,.2f}" if b.get("last") else "")
        self.bt_verdict.config(text=f"⚔ {b['verdict']}" if b.get("verdict") else "")
        self.bt_ts.config(text=(f"spread {b['spread_pct']}% · " if b.get("spread_pct") is not None else "")
                          + datetime.now().strftime("%H:%M:%S"))
        self._battle_draw()

    def _battle_anim(self):
        """Units march in place: swap frames and redraw (cheap: a few dozen items)."""
        if self.page == "battle" and self.bt_data:
            self.bt_frame ^= 1
            self._battle_draw()
        self.root.after(280, self._battle_anim)
        if self.page == "battle" and not self.bt_busy and \
                time_since(getattr(self, "_bt_last_poll", 0)) > 3:
            self._bt_last_poll = __import__("time").time()
            self._battle_poll()

    def _battle_draw(self):
        cv, b = self.bt_cv, self.bt_data
        w, h = max(cv.winfo_width(), 100), max(cv.winfo_height(), 60)
        k = min(w / VW, h / VH)
        ox, oy = (w - VW * k) / 2, (h - VH * k) / 2
        X = lambda x: ox + x * k
        Y = lambda y: oy + y * k
        cv.delete("all")
        steps = 24                                       # sky -> earth gradient
        for i in range(steps):
            t = i / (steps - 1)
            col = "#%02x%02x%02x" % tuple(round(a + (c_ - a) * t) for a, c_ in ((0x1b, 0x2a), (0x2a, 0x20), (0x1c, 0x16)))
            cv.create_rectangle(X(0), Y(VH * i / steps), X(VW), Y(VH * (i + 1) / steps) + 1, fill=col, outline="")
        cv.create_rectangle(X(0), Y(GROUND - 40), X(VW), Y(VH), fill="#23331f", outline="")
        if not b:
            cv.create_text(X(VW / 2), Y(GROUND - 20), text="Gathering the armies…", fill=MUTED, font=self.F(13))
            return
        if b["status"] != "ok":
            cv.create_text(X(VW / 2), Y(GROUND - 20), text=f"No battle on the field\n{b.get('reason', '')}",
                           fill=MUTED, font=self.F(12), justify="center")
            return
        bw, bx, by = 600, VW / 2 - 300, 28               # power bar
        share = b["bull_share"]
        cv.create_rectangle(X(bx - 2), Y(by - 2), X(bx + bw + 2), Y(by + 20), fill="#231b2b", outline="")
        cv.create_rectangle(X(bx), Y(by), X(bx + bw * share), Y(by + 18), fill="#3fa34d", outline="")
        cv.create_rectangle(X(bx + bw * share), Y(by), X(bx + bw), Y(by + 18), fill="#c0302a", outline="")
        cv.create_text(X(VW / 2), Y(70), fill=TEXT, font=self.F(11),
                       text=f"🐂 ${b['bull_power']:,.0f}  ·  real mid {(b.get('real_mid') or b['mid']):,.2f}  ·  "
                            f"${b['bear_power']:,.0f} 🐻")
        front = VW / 2 + (share - 0.5) * 260             # the front leans toward the weaker army
        for y in range(110, VH - 20, 14):
            cv.create_line(X(front), Y(y), X(front), Y(y + 7), fill=GOLD_T, width=max(1, round(2 * k)))
        largest = max([1] + [r["qty"] for r in b["bulls"] + b["bears"]])
        import math
        for regs, side in ((b["bulls"], "bull"), (b["bears"], "bear")):
            d = -1 if side == "bull" else 1
            for i, r in enumerate(regs):
                x = front + d * (50 + i * 78)
                if x < 20 or x > VW - 20:
                    continue
                n = max(1, min(9, round(9 * math.sqrt(r["qty"] / largest)))) if r["real"] else min(3, r["levels"])
                img = self._bt_sprite(f"{side}_{self.bt_frame}", 0.75 * k, ghost=not r["real"])
                for u in range(n):
                    bob = 3 * math.sin((self.bt_frame + u + i) * 1.7)
                    cv.create_image(X(x + (u % 2) * 10 * d), Y(GROUND + 60 - u * 22 + bob), image=img)
                if i == 0 and r["real"]:
                    cv.create_image(X(x - d * 18), Y(GROUND + 60 - n * 22 - 24),
                                    image=self._bt_sprite(f"banner_{side}", 0.8 * k))
                col = "#7fd48a" if side == "bull" else "#ff8a7a"
                label = f"{r['price']:,.2f}" if r["real"] or r["levels"] == 1 else \
                    f"{r['price']:,.2f}…{r['price_to']:,.2f}"
                cv.create_text(X(x), Y(GROUND + 92), text=label, fill=col, font=self.F(9 if r["real"] else 8))
                cv.create_text(X(x), Y(GROUND + 108), text=f"×{r['qty']:,.0f}" if r["real"] else f"👻 {r['levels']} lvl",
                               fill=TEXT if r["real"] else "#7f7a99", font=self.F(9))

    # ---------- inventory + control pages ----------
    def _portrait(self, h):
        key = f"portrait_{self.sheet['health'] if self.sheet else 'healthy'}"
        return load_frames(ANIM / f"{key}.webp", h)[0][0]

    def _build_inventory(self):
        from dreadfox.control_panel import Inventory
        pg = tk.Frame(self.body, bg=BG)
        self.pages["inventory"] = pg
        self.inventory = Inventory(pg, self.F, self._portrait(self.px(200)), embed=True,
                                   portrait_loader=self._portrait)

    def _build_control(self):
        from dreadfox.control_panel import ControlPanel
        pg = tk.Frame(self.body, bg=BG)
        self.pages["control"] = pg
        self.control = ControlPanel(pg, self.F, embed=True)

    def _ward_check(self):
        """Keep the Brink Ward status current even when the watcher sleeps (read-only)."""
        def work():
            try:
                from dreadfox import wards
                wards.status_from_account(max_age_min=10)
            except Exception:
                pass
        threading.Thread(target=work, daemon=True).start()
        self.root.after(5 * 60 * 1000, self._ward_check)

    # ---------- Robinhood connection ----------
    def _rh_check(self):
        """Background: is the saved session valid? (a read-only call; never starts a login)"""
        def work():
            import pickle
            import requests
            st = {"status": "needs_login", "detail": "no saved session"}
            try:
                d = pickle.load(open(Path.home() / ".config" / "rh_individual" / "robinhoodsession.pickle", "rb"))
                r = requests.get("https://api.robinhood.com/positions/?nonzero=true", timeout=15,
                                 headers={"Authorization": f"{d['token_type']} {d['access_token']}"})
                st = {"status": "connected" if r.status_code == 200 else "needs_login",
                      "detail": "" if r.status_code == 200 else f"session refused (HTTP {r.status_code})"}
            except requests.RequestException as e:
                st = {"status": "offline", "detail": f"no network: {type(e).__name__}"}
            except Exception as e:
                st = {"status": "needs_login", "detail": f"{type(e).__name__}: {e}"}
            self.root.after(0, lambda: self._rh_show(st))
        threading.Thread(target=work, daemon=True).start()
        self.root.after(5 * 60 * 1000, self._rh_check)

    def _rh_show(self, st):
        self.rh = st
        col = {"connected": "#3fa34d", "needs_login": "#e0524a", "offline": "#e0904a",
               "connecting": "#d9a441"}.get(st["status"], MUTED)
        label = {"connected": "Robinhood", "needs_login": "Reconnect", "offline": "Offline",
                 "connecting": "Connecting…"}.get(st["status"], "Robinhood")
        self.rh_btn.config(text="●" if self.compact else f"●  {label}", fg=col)

    def reconnect(self):
        """Log the broker in again (saved session first, then your credentials file). If Robinhood asks
        for an SMS/email code the app asks you for it; app approvals are waited for (2 minutes)."""
        import subprocess
        from tkinter import messagebox, simpledialog
        if self.rh.get("status") == "connected" and not messagebox.askyesno(
                "Robinhood", "The session is connected. Check it again anyway?", parent=self.root):
            return
        self._rh_show({"status": "connecting", "detail": ""})
        proc = subprocess.Popen([sys.executable, "-m", "rh_individual.broker", "login"], cwd=HERE.parent,
                                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)

        def ask_code(kind):
            code = simpledialog.askstring("Robinhood verification", f"Enter the {kind} code Robinhood sent you:",
                                          parent=self.root)
            try:
                proc.stdin.write(((code or "") + "\n").encode())
                proc.stdin.flush()
            except OSError:
                pass

        def work():
            buf = ""
            while True:
                ch = proc.stdout.read(1)
                if not ch:
                    break
                buf += ch.decode(errors="replace")
                low = buf.lower()
                if "verification code sent" in low and low.rstrip().endswith(":"):
                    kind = "SMS" if "sms" in low[-80:] else "email"
                    buf = ""
                    self.root.after(0, lambda k=kind: ask_code(k))
                elif "check robinhood app" in low:
                    buf = ""
                    self.root.after(0, lambda: self.rh_btn.config(text="●  Approve in the Robinhood app"))
            ok = proc.wait() == 0
            st = {"status": "connected" if ok else "needs_login", "detail": "" if ok else buf[-200:]}
            (game.STATE / "rh_status.json").write_text(json.dumps({**st, "by": "app",
                                                                   "ts": datetime.now().astimezone().isoformat()}))
            self.root.after(0, lambda: self._rh_show(st))
            if not ok:
                self.root.after(0, lambda: messagebox.showerror("Robinhood", f"Login failed:\n{buf[-400:]}",
                                                                parent=self.root))
        threading.Thread(target=work, daemon=True).start()

    def loss(self, rid, sell):
        from tkinter import messagebox
        from dreadfox import approvals
        if not sell:
            approvals.resolve(rid)
            chat_mod.append("system", "You chose to hold (the Oath stands).")
            self.refresh_chats(force=True)
            return
        item = next((r for r in approvals.pending() if r["id"] == rid), None)
        if not item or not messagebox.askyesno("Sell at a loss", f"Sell {item['qty']} {item['symbol']} below cost?\n"
                                               f"{item['reason']}", parent=self.root):
            return

        def work():
            try:
                approvals.sell_at_loss(rid)
                chat_mod.append("system", f"Sold {item['qty']} {item['symbol']} at a loss (your approval).")
            except Exception as e:
                chat_mod.append("system", f"Could not sell {item['symbol']}: {e}")
            self.root.after(0, lambda: self.refresh_chats(force=True))
        threading.Thread(target=work, daemon=True).start()

    # ---------- pause ----------
    def toggle_pause(self):
        if KILL.exists():
            KILL.unlink()
        else:
            KILL.write_text(f"paused by user {datetime.now().isoformat()}\n")
        self._sync_pause()

    def _sync_pause(self):
        paused = KILL.exists()
        icon, label = ("▶", "Resume") if paused else ("⏸", "Pause")
        self.pause_btn.config(text=icon if self.compact else f"{icon}  {label}", fg="#e0904a" if paused else TEXT)

    # ---------- loop ----------
    def refresh(self):
        try:
            if self._changed(game.JOURNAL) or self._changed(PRICES) or self._changed(game.ACCOUNT) \
                    or self._changed(game.CONFIG) or self.sheet is None:
                c = game.cfg()
                acct, peak = game.load_account(c)
                self.sheet = game.compute(game.read_journal(), c, acct, peak)
                prices = json.loads(PRICES.read_text()) if PRICES.exists() else {}
                self.hb = game.health_bar(self.sheet, c["start_hp"], prices, color=False)
                self._draw_stats()
            if self._changed(AGENT_STATE) and AGENT_STATE.exists():
                self.agent = json.loads(AGENT_STATE.read_text())
                try:
                    age = (datetime.now(timezone.utc) - datetime.fromisoformat(self.agent["ts"])).total_seconds()
                    if self.agent.get("state") in ("done", "raid") and age > 120:
                        self.agent["state"] = "idle"
                except (KeyError, ValueError):
                    pass
                self.anim_key = None
                self._draw_msg()
        except Exception as ex:
            self.msg.config(text=f"⚠ {type(ex).__name__}: {ex}")
        try:
            self.refresh_chats()
            self._owl_update()
            if self.page == "scanner":
                self._scanner_load()
        except Exception as ex:
            for c in self.chats:
                c.status.config(text=f"⚠ {ex}")
        try:
            from dreadfox import wards
            if self._changed(wards.STATE_F):
                self._draw_wards()
        except Exception:
            pass
        self._ensure_anim()
        self._sync_pause()
        self.root.after(2000, self.refresh)

    def run(self):
        self.root.mainloop()


def main(argv):
    import socket
    lock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    try:
        lock.bind("\0dreadfox-app")
    except OSError:
        print("Dread Fox Trader is already running.")
        return 0
    page = next((a.split("=", 1)[1] for a in argv if a.startswith("--page=")), "overview")
    App(page).run()
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
