"""Dread Fox Trader: the desktop app (a normal window: resize, minimize, behind other windows).

Pages (sidebar): Overview (the Fox, the Warden, HP/mana, stats, chat) · Chat · Scanner ·
Inventory · Control. The layout adapts to the window: two columns when wide, one when narrow;
sprites, bars and the inventory rescale with the space they get. Text follows the desktop's
scaling; Ctrl + / Ctrl - / Ctrl 0 zoom the whole app. Text size alone (on top of the zoom) is set in
Control > Controls > Interface, or with Ctrl ] / Ctrl [ (Ctrl \\ resets it).

  .venv/bin/python -m dreadfox.app [--page=chat|scanner|items|inventory|control]
"""
import json
import os
import sys
import threading
import time
import tkinter as tk
import tkinter.font as tkfont
from datetime import datetime, timezone
from pathlib import Path
from tkinter import ttk

from PIL import Image, ImageSequence, ImageTk

from dreadfox import chat as chat_mod, game, skin, theme
from dreadfox.widget import (AGENT_STATE, ANIM, BAR, BG, GOLD_T, MUTED, PANEL, PRICES, STATES, TEXT, WARDEN_C,
                             _text_factor, load_frames)

HERE = Path(__file__).resolve().parent
PREFS = game.STATE / "app_window.json"
KILL = HERE / "KILL"
ICON = skin.icon()
PAGES = [("overview", "🦊", "Overview"), ("chat", "💬", "Chat"), ("scanner", "📡", "Scanner"),
         ("battle", "⚔", "Battlefield"), ("warden", "🦉", "Warden"), ("staging", "🗡", "Enchanted Items"), ("workshop", "⚗", "Workshop"), ("inventory", "🎒", "Inventory"), ("control", "⚙", "Control")]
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


TEXT_MIN, TEXT_MAX, TEXT_STEP = 0.6, 3.0, 0.1


def clamp_text_scale(v) -> float:
    try:
        v = float(v)
    except (TypeError, ValueError):
        return 1.0
    return round(min(TEXT_MAX, max(TEXT_MIN, v)), 2)


def text_scale() -> float:
    """The saved text-size multiplier (1.0 = normal), independent of the whole-app zoom."""
    return clamp_text_scale(_prefs().get("text_scale", 1.0))



def run_trading_loop(app):
    """The Overview's ▶ Run trading loop: start a full Fox trading loop (session 'manual') now."""
    from tkinter import messagebox
    from dreadfox import actions
    if not messagebox.askyesno("Run trading loop", "Start a full trading loop now?\n\nThe Fox checks the account, "
                               "margin, news, his enchanted items and virtual trailing orders, then makes the trades "
                               "his rules call for — with real money (outside regular hours: virtual trailing orders "
                               "only). It runs on his model and reports in chat.", parent=app.root):
        return
    try:
        actions.start_manual_loop(where="the app")
    except RuntimeError as e:
        messagebox.showinfo("Fox run", str(e), parent=app.root)


class WardenChatView:
    """Talk to the Warden (on the Warden page): strategy ideas he breeds and backtests in the lab."""

    def __init__(self, parent, app):
        from dreadfox import warden_chat as wc
        self.wc = wc
        F, px = app.F, app.px
        self.app = app
        self.box = tk.Frame(parent, bg=BG)
        head = tk.Frame(self.box, bg=BG)
        head.pack(fill="x")
        tk.Label(head, text="💬 Talk to the Warden", fg=WARDEN_C, bg=BG, font=F(11, "bold")).pack(side="left")
        tk.Button(head, text="Clear", bg=PANEL, fg=TEXT, font=F(9), command=self._clear).pack(side="right")
        self.note = tk.Label(self.box, text="", fg=MUTED, bg=BG, font=F(9), justify="left", anchor="w")
        self.note.pack(fill="x", pady=(px(2), 0))
        self.note.bind("<Configure>", lambda e: self.note.config(wraplength=max(100, e.width - px(4))))
        self.log = tk.Text(self.box, width=1, height=10, wrap="word", bg=PANEL, fg=TEXT, relief="flat", font=F(10),
                           padx=px(6), pady=px(4), highlightthickness=0, cursor="arrow")
        self.log.pack(fill="both", expand=True, pady=(px(4), px(4)))
        self.log.tag_configure("user", foreground="#9fd0f0")
        self.log.tag_configure("warden", foreground=TEXT)
        self.log.tag_configure("system", foreground=MUTED)
        self.log.tag_configure("who_user", foreground="#9fd0f0", font=F(10, "bold"))
        self.log.tag_configure("who_warden", foreground=WARDEN_C, font=F(10, "bold"))
        self.log.tag_configure("gap", spacing1=px(6))
        self.log.tag_configure("bold", font=F(10, "bold"))
        self.log.tag_configure("showall", foreground="#9fd0f0", underline=True)
        self.log.tag_bind("showall", "<Button-1>", lambda e: (wc.show_all(), self.refresh(True)))
        self.log.config(state="disabled")
        self.status = tk.Label(self.box, text="", fg=GOLD_T, bg=BG, font=F(9), anchor="w")
        self.status.pack(fill="x")
        row = tk.Frame(self.box, bg=BG)
        row.pack(fill="x", pady=(px(4), 0))
        self.entry = tk.Text(row, width=1, height=3, wrap="word", bg=PANEL, fg=TEXT, insertbackground=GOLD_T,
                             relief="flat", font=F(10), highlightthickness=1, highlightcolor=GOLD_T,
                             highlightbackground="#3a2a3f", padx=px(4), pady=px(3))
        self.entry.pack(side="left", fill="x", expand=True)
        self.entry.bind("<Return>", self._enter)
        tk.Button(row, text="Send", command=self.send, bg=GOLD_T, fg=BG, relief="flat", activebackground="#f0c060",
                  font=F(10, "bold")).pack(side="left", fill="y", padx=(px(4), 0))
        tk.Label(self.box, text="Enter sends · Shift+Enter = new line", fg=MUTED, bg=BG, font=F(8),
                 anchor="w").pack(fill="x")
        self._seen = None
        self.refresh(True)

    def _enter(self, e):
        if e.state & 0x1:                                    # Shift+Enter: a new line
            return None
        self.send()
        return "break"

    def send(self):
        text = self.entry.get("1.0", "end").strip()
        if not text:
            return
        try:
            self.wc.send(text)
            self.entry.delete("1.0", "end")            # only once it was sent: a refused message stays to fix
        except Exception as e:
            self.status.config(text=f"⚠ {e}")
        self.refresh(True)

    def _clear(self):
        self.wc.clear_view()
        self.refresh(True)

    def refresh(self, force=False):
        from dreadfox import brain
        wc = self.wc
        busy = wc.busy()
        m = (wc.HISTORY.stat().st_mtime if wc.HISTORY.exists() else 0, wc.view_from(), busy)
        self.status.config(text="the Warden is working (breeding and backtesting can take a few minutes)…" if busy else "")
        if not force and m == self._seen:
            return
        self._seen = m
        try:
            desc = brain.describe("warden", job="warden")
        except Exception:
            desc = "?"
        self.note.config(text="He breeds and backtests strategies in the lab (no quota; tonight's hunt is untouched) and "
                              "hands one to the Fox as a blueprint only when you agree. He never trades or switches "
                              f"items. Brain: {desc}")
        log = self.log
        at_end = log.yview()[1] > 0.98
        log.config(state="normal")
        log.delete("1.0", "end")
        hid = wc.hidden_count()
        if hid:
            log.insert("end", f"· {hid} earlier messages hidden (the Warden still remembers them) — ", "system")
            log.insert("end", "show them", "showall")
            log.insert("end", "\n", "system")
        rows = wc.visible(60)
        for h in rows:
            if h["role"] == "user":
                log.insert("end", "You: ", ("who_user", "gap"))
                log.insert("end", h["text"] + "\n", "user")
            elif h["role"] == "warden":
                log.insert("end", "🦉 Warden: ", ("who_warden", "gap"))
                for i, part in enumerate((h["text"] + "\n").replace("`", "").split("**")):   # **bold** as bold
                    log.insert("end", part, ("warden", "bold") if i % 2 else "warden")
            else:
                log.insert("end", "· " + h["text"] + "\n", ("system", "gap"))
        if not rows:
            log.insert("end", "Ask him what he would try on a ticker, describe an idea for him to build and backtest, "
                              "or ask why a strategy won.", "system")
        log.tag_raise("showall")
        log.config(state="disabled")
        if at_end or force:
            log.see("end")


class ChatView:
    """Chat log + pending setting changes (Apply/Reject) + entry. Several can exist (Overview, Chat page)."""

    def __init__(self, parent, app, lines=8):
        F, px = app.F, app.px
        self.app = app
        self.box = tk.Frame(parent, bg=BG)
        head = tk.Frame(self.box, bg=BG)
        head.pack(fill="x")
        tk.Label(head, text="💬 Talk to the Fox", fg=GOLD_T, bg=BG, font=F(10, "bold")).pack(side="left")
        tk.Button(head, text="▶ Run trading loop", bg=PANEL, fg=TEXT, font=F(9), activebackground=GOLD_T,
                  command=lambda: run_trading_loop(app)).pack(side="left", padx=(px(10), 0))
        tk.Button(head, text="Clear", bg=PANEL, fg=TEXT, font=F(9), command=self._clear).pack(side="right")
        self.status = tk.Label(head, text="", fg=MUTED, bg=BG, font=F(9))
        self.status.pack(side="right", padx=(0, px(6)))
        self.log = tk.Text(self.box, width=1, height=lines, wrap="word", bg=PANEL, fg=TEXT, relief="flat",
                           font=F(10), padx=px(6), pady=px(4), highlightthickness=0,
                           cursor="arrow")
        self.log.pack(fill="both", expand=True, pady=(px(2), px(4)))
        for tag, col in (("user", "#9fd0f0"), ("fox", TEXT), ("system", MUTED), ("warden", WARDEN_C)):
            self.log.tag_configure(tag, foreground=col)
        for tag, col in (("who_user", "#9fd0f0"), ("who_fox", GOLD_T), ("who_warden", WARDEN_C)):
            self.log.tag_configure(tag, foreground=col, font=F(10, "bold"))
        self.log.tag_configure("showall", foreground="#9fd0f0", underline=True)
        self.log.tag_bind("showall", "<Button-1>", lambda e: self._show_all())
        self.log.tag_bind("showall", "<Enter>", lambda e: self.log.config(cursor="hand2"))
        self.log.tag_bind("showall", "<Leave>", lambda e: self.log.config(cursor="arrow"))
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
        try:
            chat_mod.send(text)
            self.var.set("")                           # only once it was sent: a refused message stays to fix
        except Exception as e:
            self.status.config(text=f"⚠ {e}")
        self.app.refresh_chats(force=True)

    def _clear(self):
        """Clear the chat panes only: the conversation stays in the log, so the Fox keeps his context."""
        chat_mod.clear_view()
        self.app.refresh_chats(force=True)

    def _show_all(self):
        chat_mod.show_all()
        self.app.refresh_chats(force=True)

    def refresh(self, force=False):
        from dreadfox import settings as st
        m = chat_mod.HISTORY.stat().st_mtime if chat_mod.HISTORY.exists() else 0
        if force or m != self._seen_hist:
            self._seen_hist = m
            rows = chat_mod.visible(60)
            log = self.log
            at_end = log.yview()[1] > 0.98
            log.config(state="normal")
            log.delete("1.0", "end")
            hid = chat_mod.hidden_count()
            if hid:
                log.insert("end", f"· {hid} earlier messages hidden (the Fox still remembers them) — ", "system")
                log.insert("end", "show them", "showall")
                log.insert("end", "\n", "system")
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
            log.tag_raise("showall")
            log.config(state="disabled")
            if at_end or force:
                log.see("end")
        self.status.config(text="the Fox is thinking…" if chat_mod.busy() else "")
        from dreadfox import approvals, confirmations as cf
        pm = (st.PENDING.stat().st_mtime if st.PENDING.exists() else 0,
              approvals.F.stat().st_mtime if approvals.F.exists() else 0, len(approvals.pending()),
              cf.F.stat().st_mtime if cf.F.exists() else 0)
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
            for item in cf.pending():                    # skills/spells the Fox prepared on your command
                fr = tk.Frame(self.pending, bg=PANEL)
                fr.pack(fill="x", pady=(self.app.px(2), 0))
                tk.Label(fr, text=f"{item['title']}?\n{item['detail']}", fg=GOLD_T, bg=PANEL, font=self.app.F(9),
                         anchor="w", justify="left",
                         wraplength=max(100, self.box.winfo_width() - self.app.px(170))).pack(
                    side="left", fill="x", expand=True, padx=self.app.px(4))
                tk.Button(fr, text="No", bg="#2a2033", fg=TEXT, relief="flat", font=self.app.F(9),
                          command=lambda i=item["id"]: self.app.confirm(i, False)).pack(side="right", padx=2)
                tk.Button(fr, text="Yes", bg="#3fa34d", fg=BG, relief="flat", font=self.app.F(9, "bold"),
                          command=lambda i=item["id"]: self.app.confirm(i, True)).pack(side="right", padx=2)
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
        self.text_scale = text_scale()                           # text only, on top of the zoom
        T = self.text_scale
        self.F = lambda size, *st: ("DejaVu Sans Mono", -max(6, round(size * S * T * tf / fscale)), *st)
        self.F.scale = S * T * tf
        p = _prefs()
        self.root.geometry(p.get("geometry") or f"{round(1050 * S)}x{round(720 * S)}")
        self.root.minsize(round(380 * S), round(340 * S))
        self.root.protocol("WM_DELETE_WINDOW", self.close)
        for seq, z in (("<Control-plus>", 1.15), ("<Control-equal>", 1.15), ("<Control-minus>", 1 / 1.15),
                       ("<Control-0>", None)):
            self.root.bind(seq, lambda e, z=z: self.rezoom(z))
        for seq, d in (("<Control-bracketright>", TEXT_STEP), ("<Control-bracketleft>", -TEXT_STEP),
                       ("<Control-backslash>", None)):
            self.root.bind(seq, lambda e, d=d: self.set_text_scale(1.0 if d is None else self.text_scale + d))
        self._style()

        self.root.grid_columnconfigure(1, weight=1)
        self.root.grid_rowconfigure(0, weight=1)
        self.side = tk.Frame(self.root, bg=PANEL)
        self.body = tk.Frame(self.root, bg=BG)
        self.side.grid(row=0, column=0, sticky="ns")      # the page menu on the left (also in the web copy)
        self.body.grid(row=0, column=1, sticky="nsew")
        self.body.grid_rowconfigure(0, weight=1)
        self.body.grid_columnconfigure(0, weight=1)
        self.nav, self.pages, self.page = {}, {}, None
        tk.Frame(self.side, bg=PANEL, height=self.px(10)).pack(fill="x")
        for key, icon, label in PAGES:
            b = theme.NavItem(self.side, f"{icon}  {label}", lambda k=key: self.show(k), self.F(11), self.S)
            b.pack(fill="x", pady=(self.px(2), 0))
            self.nav[key] = (b, icon, label)
        self.rh_btn = tk.Button(self.side, text="● Robinhood", anchor="w", bg=PANEL, fg=MUTED,
                                font=self.F(10), padx=self.px(15), command=self.reconnect)
        self.rh_btn.pack(side="bottom", fill="x", pady=(0, self.px(8)), ipady=self.px(4))
        self.rh = {"status": "unknown", "detail": ""}
        self.pause_btn = tk.Button(self.side, text="⏸  Pause", anchor="w", bg=PANEL, fg=TEXT,
                                   font=self.F(11), padx=self.px(15), command=self.toggle_pause)
        self.pause_btn.pack(side="bottom", fill="x", pady=(0, self.px(2)), ipady=self.px(6))
        tk.Frame(self.side, bg=theme.EDGE, height=1).pack(side="bottom", fill="x", padx=self.px(10),
                                                         pady=(0, self.px(6)))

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
        self._live_poller()

    # ---------- helpers ----------
    def px(self, v):
        return round(v * self.S)

    def _style(self):
        st = theme.apply(self.root, self.F, self.S)
        rh = tkfont.Font(font=self.F(10)).metrics("linespace") + self.px(8)
        st.configure("Treeview", font=self.F(10), rowheight=rh)
        st.configure("Treeview.Heading", font=self.F(10, "bold"))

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

    def set_text_scale(self, value):
        """Change the text size only (graphics keep their size) and rebuild the window with it."""
        v = clamp_text_scale(value)
        if v == self.text_scale:
            return
        _save_prefs(text_scale=v, geometry=self.root.geometry())
        self.root.destroy()
        os.execv(sys.executable, [sys.executable, "-m", "dreadfox.app", f"--page={self.page}"])

    def close(self):
        _save_prefs(geometry=self.root.geometry())
        self.root.destroy()

    # ---------- pages ----------
    def show(self, key):
        if key not in self.pages:
            builder = {"chat": self._build_chat_page, "scanner": self._build_scanner, "battle": self._build_battle, "warden": self._build_warden, "workshop": self._build_workshop, "staging": self._build_staging,
                       "inventory": self._build_inventory, "control": self._build_control}[key]
            builder()
        for k, fr in self.pages.items():
            if k == key:
                fr.grid(row=0, column=0, sticky="nsew")
            else:
                fr.grid_remove()
        for k, (b, _, _) in self.nav.items():
            b.select(k == key)
        self.page = key
        if key == "scanner":
            self._scanner_load(force=True)
            self._news_load(force=True)
        if key == "battle":
            self._battle_poll()
        if key == "warden":
            self._warden_load(force=True)
        if key == "workshop":
            self.workshop.load(force=True)
        if key == "staging":
            self.staging.load(force=True)

    def _on_root_resize(self, e):
        if e.widget is not self.root:
            return
        compact = e.width < self.px(760)
        if compact != self.compact:
            self.compact = compact
            for k, (b, icon, label) in self.nav.items():
                b.btn.config(text=icon if compact else f"{icon}  {label}")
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
        self.vt_box = tk.Frame(self.ov_left, bg=PANEL, padx=px(6), pady=px(4))   # pending virtual trailing orders
        self.vt_rows = {}                                         # id -> (label, canvas)
        self.ov_left.bind("<Configure>", lambda e: self._wrap_vtrails(e.width), add="+")
        self._vt_seen = None
        for cv in (self.bar, self.mana_bar):
            cv.bind("<Configure>", lambda e: self.hb and self._draw_bar())
        R.bind("<Configure>", lambda e: self._wrap_right(e.width))
        pg.bind("<Configure>", lambda e: self.banner.config(wraplength=max(200, e.width - self.px(30))))
        cv_ = ChatView(R, self, lines=6)
        cv_.box.pack(fill="both", expand=True, padx=px(8), pady=(0, px(8)))
        self.chats.append(cv_)
        self._layout_overview()

    @staticmethod
    def pending_vtrails() -> list:
        """Virtual trailing orders still pending: active, handed over, or fired and not yet filled."""
        try:
            items = json.loads((game.STATE / "vtrails.json").read_text())
        except (OSError, ValueError):
            return []
        return [v for v in items if v.get("status") in ("active", "handed_over")
                or (v.get("status") == "triggered" and not v.get("filled"))]

    @staticmethod
    def vtrail_line(v: dict) -> str:
        side = "SELL" if v["side"] == "sell" else "BUY"
        anchor = "high" if v["side"] == "sell" else "low"
        cmp = "≤" if v["side"] == "sell" else "≥"
        try:
            chk = datetime.fromisoformat(v.get("last_check") or v["created"]).astimezone().strftime("%H:%M:%S")
        except (KeyError, ValueError):
            chk = "?"
        head = f"🛡 {v['symbol']} {side} {v['qty']} · trail {v['trail_pct']:g}%"
        st = v.get("status")
        if st == "handed_over":
            return f"{head} · now a Robinhood trailing stop ({v.get('handed_pct')}%) for regular hours"
        if st == "triggered":
            return f"{head} · FIRED at {v.get('fired_price', 0):,.2f}: limit order working, not filled yet"
        last = v.get("last_price")
        txt = f"{head} · {anchor} {v['anchor']:,.2f} → fires {cmp} {v['level']:,.2f}"
        if last:
            txt += f" · now {last:,.2f} ({abs(last / v['level'] - 1) * 100:.2f}% away) · {chk}"
        else:
            txt += " · waiting for the first check"
        if v.get("waiting"):
            txt += f" · held: {v['waiting']}"
        return txt

    @classmethod
    def vtrail_lines(cls) -> list:
        return [cls.vtrail_line(v) for v in cls.pending_vtrails()]

    def _draw_vtrails(self):
        """Below the avatar: one line + a mini chart per pending virtual trailing order."""
        items = self.pending_vtrails()
        ids = [v["id"] for v in items]
        for vid in list(self.vt_rows):
            if vid not in ids:
                for w in self.vt_rows.pop(vid):
                    w.destroy()
        if not items:
            if self.vt_box.winfo_ismapped():
                self.vt_box.pack_forget()
            return
        if not getattr(self, "_vt_title", None):
            self._vt_title = tk.Label(self.vt_box, text="Pending virtual trailing orders (price checked every 10 s)",
                                      fg=MUTED, bg=PANEL, font=self.F(8), anchor="w")
            self._vt_title.pack(fill="x")
        for v in items:
            if v["id"] not in self.vt_rows:
                row = tk.Frame(self.vt_box, bg=PANEL)
                row.pack(fill="x", pady=(self.px(3), 0))
                tk.Button(row, text="Cancel", bg=BG, fg="#e0904a", font=self.F(9), padx=self.px(6),
                          command=lambda vid=v["id"]: self._cancel_vtrail(vid)).pack(side="right", anchor="n")
                lbl = tk.Label(row, text="", fg=TEXT, bg=PANEL, font=self.F(9), justify="left", anchor="w")
                lbl.pack(side="left", fill="x", expand=True)
                cv = tk.Canvas(self.vt_box, height=self.px(70), bg=BG, highlightthickness=0)
                cv.pack(fill="x", pady=(self.px(1), self.px(2)))
                cv.bind("<Configure>", lambda e, vid=v["id"]: self._draw_vtrail_chart(vid))
                self.vt_rows[v["id"]] = (row, cv, lbl)
            _, cv, lbl = self.vt_rows[v["id"]]
            lbl.config(text=self.vtrail_line(v))
            cv._vt = v
            self._draw_vtrail_chart(v["id"])
        if not self.vt_box.winfo_ismapped():
            self.vt_box.pack(fill="x", padx=self.px(8), pady=(self.px(2), self.px(8)), after=self.canvas)
        self._wrap_vtrails(self.ov_left.winfo_width())

    def _wrap_vtrails(self, width):
        for _, _, lbl in self.vt_rows.values():
            lbl.config(wraplength=max(120, width - self.px(110)))       # room for the Cancel button

    def _cancel_vtrail(self, vid):
        """The Overview's Cancel on a pending virtual trailing order (and its working limit order, if it fired)."""
        from tkinter import messagebox
        v = next((x for x in self.pending_vtrails() if x["id"] == vid), None)
        if not v:
            return
        what = f"{'sell' if v['side'] == 'sell' else 'buy'} {v['qty']} {v['symbol']} ({v['trail_pct']:g}% trail)"
        extra = ("\n\nIt has already fired: its limit order at Robinhood is cancelled too (shares that already "
                 "filled stay)." if v.get("status") == "triggered" else "")
        if not messagebox.askyesno("Cancel virtual trailing order", f"Cancel the virtual trailing {what}?{extra}",
                                   parent=self.root):
            return
        try:
            from rh_individual import vtrail
            vtrail.cancel(vid, "cancelled by the user on the Overview")
            chat_mod.append("system", f"🛡 You cancelled the virtual trailing {what} ({vid}).", note=True)
        except Exception as ex:
            messagebox.showerror("Cancel", f"Could not cancel {vid}: {ex}", parent=self.root)
        self._vt_seen = None                                            # redraw at the next refresh

    def _draw_vtrail_chart(self, vid):
        """Mini chart: the last ~12 trading hours (5-min closes, all sessions) then the 30-s checks since the
        order was set; from that point the stop level (dashed, ratcheting) and the high/low it trails (dotted),
        a faint mark where it was set, a dot at the current price. Points are evenly spaced (no weekend gaps)."""
        if vid not in self.vt_rows:
            return
        cv = self.vt_rows[vid][1]
        v = getattr(cv, "_vt", None)
        cv.delete("all")
        w, h = cv.winfo_width(), cv.winfo_height()
        if not v or w < 40:
            return
        raw = v.get("hist") or []
        hist = []                                              # 10-s checks in 5-min steps (like the bars), live last
        for r in raw[:-1]:
            if hist and r[0] // 300 == hist[-1][0] // 300:
                hist[-1] = r
            else:
                hist.append(r)
        hist += raw[-1:]
        t_set = hist[0][0] if hist else 0
        bars = [b_ for b_ in (v.get("bars") or []) if not hist or b_[0] < t_set]
        series = [(b_[0], b_[1], None, None) for b_ in bars] + [tuple(r) for r in hist]
        f = self.F(8)
        if len(series) < 2:
            cv.create_text(w // 2, h // 2, text="collecting prices…", fill=MUTED, font=f)
            return
        vals = [x for r in series for x in r[1:4] if x is not None]
        lo, hi = min(vals), max(vals)
        pad = (hi - lo) * 0.10 or hi * 0.002
        lo, hi = lo - pad, hi + pad
        lx, rx, ty, by = self.px(4), w - self.px(96), self.px(12), h - self.px(4)
        n = len(series)
        X = lambda i: lx + (rx - lx) * i / (n - 1)
        Y = lambda p: by - (by - ty) * (p - lo) / (hi - lo)
        stop_col, anchor_col, price_col = "#e0524a", GOLD_T, "#cfd8e3"
        k = len(bars)                                          # index where the order was set
        if k and hist:
            xs = X(k)
            cv.create_line(xs, ty - self.px(8), xs, by, fill=MUTED, dash=(1, 2))
            try:
                t_lab = datetime.fromisoformat(v["created"]).astimezone().strftime("%H:%M")
            except (KeyError, ValueError):
                t_lab = datetime.fromtimestamp(t_set).strftime("%H:%M")
            cv.create_text(xs, ty - self.px(8), text="set " + t_lab,
                           fill=MUTED, font=f, anchor="nw" if xs < (lx + rx) / 2 else "ne")
            t0 = datetime.fromtimestamp(series[0][0]).strftime("%a %H:%M")
            cv.create_text(lx, ty - self.px(8), text=t0, fill=MUTED, font=f, anchor="nw")
        if hist:                                               # where the stop and the trailed high are NOW
            cv.create_line(lx, Y(hist[-1][3]), rx, Y(hist[-1][3]), fill=anchor_col, width=1, dash=(1, 3))
            cv.create_line(lx, Y(hist[-1][2]), rx, Y(hist[-1][2]), fill=stop_col, width=1, dash=(2, 4))
        if len(hist) >= 2:                                     # and how the stop ratcheted since it was set
            cv.create_line(*[c for i in range(k, n) for c in (X(i), Y(series[i][2]))], fill=stop_col, width=2,
                           dash=(4, 3))
        cv.create_line(*[c for i in range(n) for c in (X(i), Y(series[i][1]))], fill=price_col, width=2)
        x, y = X(n - 1), Y(series[-1][1])
        cv.create_oval(x - 4, y - 4, x + 4, y + 4, fill=price_col, outline=BG, width=2)
        last = hist[-1] if hist else series[-1]
        lab = [(Y(last[1]), f"{last[1]:,.2f}", TEXT)]
        if hist:
            lab += [(Y(last[2]), f"stop {last[2]:,.2f}", TEXT),
                    (Y(last[3]), f"{'high' if v['side'] == 'sell' else 'low'} {last[3]:,.2f}", MUTED)]
        placed = []
        for yy, text, col in sorted(lab):                     # keep the labels from overlapping
            yy = max(ty + 5, min(by - 5, yy))
            for p_ in placed:
                if abs(yy - p_) < 10:
                    yy = p_ + 10
            placed.append(yy)
            cv.create_text(rx + self.px(4), yy, text=text, fill=col, font=f, anchor="w")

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
        step = self.px(24)                                # re-render the avatar only on a real size change
        new_h = max(60, min(h - self.px(8), round(w * 0.95)) // step * step)
        if new_h == self.sprite_h and self.anim_key:
            self.canvas.coords(self.sprite_id, w // 2, h // 2)
            self.canvas.coords(self.owl_id, w - self.px(6), h - self.px(4))
            return
        self.sprite_h = new_h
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
        if ck not in self.cache:                           # decode + scale off the window's thread (it took up to
            if getattr(self, "_loading", None) != ck:      # ~1 s and froze the window); keep animating meanwhile
                self._loading = ck
                threading.Thread(target=self._prepare_anim, args=(ck,), daemon=True).start()
            return
        self.anim_key, self.frame_i = key, 0
        if self.after_id:
            self.root.after_cancel(self.after_id)
        self._tick()

    def _prepare_anim(self, ck):
        from dreadfox.widget import prepare_frames
        try:
            prep = prepare_frames(skin.anim(ck[0]), ck[1])
        except Exception:
            prep = None
        try:
            self.root.after(0, lambda: self._anim_ready(ck, prep))
        except RuntimeError:                               # the window was closed meanwhile
            pass

    def _anim_ready(self, ck, prep):
        from dreadfox.widget import to_photos
        self._loading = None
        if prep is None or ck[1] != self.sprite_h:         # failed, or resized again meanwhile: try the new size
            self.root.after(50, self._ensure_anim)
            return
        self.cache = {k: v for k, v in self.cache.items() if k[1] == self.sprite_h}
        self.cache[ck] = to_photos(prep)
        self._ensure_anim()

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
            im = Image.open(skin.anim(key))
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
            ("warden_idle" if self.agent.get("state") == "ponder" or self._owl_studying() else None)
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

    def _owl_studying(self) -> bool:
        """The owl sits beside the Fox while his nightly study runs."""
        try:
            from dreadfox import warden_study
            return json.loads(warden_study.STATUS.read_text()).get("state") in ("studying", "hunting")
        except (OSError, ValueError):
            return False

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
            pend = float((s.get("account") or {}).get("pending_deposits") or 0)
            self.mana_lbl.config(text=f"mana ${hb['mana']:,.0f} free of ${hb['peak_mana']:,.0f} · "
                                      + (f"live estimate {asof}" if hb.get("mana_estimate") else f"as of {asof}") + "\n"
                                      + (f"borrowed on margin ${hb['borrowed']:,.0f}" if hb["borrowed"] > 0
                                         else f"cash ${hb['cash']:,.0f}, no margin used")
                                      + (f" · deposit pending ${pend:,.0f}" if pend > 0 else ""))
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

    @staticmethod
    def running_session():
        """(session, since HH:MM) of the Fox's run in progress, else None (state/run_current.json, live pid)."""
        f = game.STATE / "run_current.json"
        try:
            r = json.loads(f.read_text())
            os.kill(int(r["pid"]), 0)
            since = datetime.fromisoformat(r["since"].replace("Z", "+00:00")).astimezone().strftime("%H:%M")
            return r.get("session", "?"), since
        except (OSError, ValueError, KeyError, TypeError):
            return None

    def _draw_msg(self):
        a = self.agent
        try:
            ts = datetime.fromisoformat(a["ts"]).astimezone().strftime("%H:%M")
        except (KeyError, ValueError):
            ts = ""
        run = self.running_session()
        self._run_seen = run
        head = f"🦊 RUNNING: {run[0]} session since {run[1]}  ·  " if run else ""
        self.msg.config(text=head + f"[{a.get('state', 'idle')}{' ' + ts if ts else ''}] {a.get('message', '')}".strip(),
                        fg=GOLD_T if run else TEXT)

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
                             ("d1", "Today"), ("w1", "1 week"), ("m1", "1 month"), ("m3", "3 months"),
                             ("mtf", "Combined"), ("up", "Uptrend"), ("weight", "Budget"),
                             ("pref", "Preferred"), ("act", "Actual")],
                            [30, 190, 110, 55, 85, 85, 85, 85, 70, 65, 60, 70, 60])
        self.tv_set = table([("score", "Score"), ("sym", "Ticker"), ("sector", "Sector"), ("type", "Setup"),
                             ("reason", "Why")], [55, 80, 160, 110, 420])
        self.tv_qs = table([("sym", "⚡ Quick Strike"), ("sector", "Sector"), ("hit", "Hit rate"),
                            ("n", "Pullbacks"), ("ready", "Ready now")], [110, 160, 80, 80, 90])
        # the news desk: the latest headlines for every ticker in the universe (dreadfox/news.py)
        nf = tk.Frame(pw, bg=BG)
        nh = tk.Frame(nf, bg=BG)
        nh.pack(fill="x", pady=(px(4), px(2)))
        tk.Label(nh, text="📰 Latest news across the universe", fg=GOLD_T, bg=BG, font=F(11, "bold")).pack(side="left")
        self.news_st = tk.Label(nh, text="", fg=MUTED, bg=BG, font=F(9))
        self.news_st.pack(side="left", padx=px(10))
        self.news_btn = tk.Button(nh, text="Check now", bg=PANEL, fg=TEXT, relief="flat", font=F(9),
                                  command=self._news_sweep)
        self.news_btn.pack(side="right")
        self.news_q = tk.StringVar()
        ent = tk.Entry(nh, textvariable=self.news_q, width=8, bg=PANEL, fg=TEXT, insertbackground=TEXT, font=F(9),
                       relief="flat")
        ent.pack(side="right", padx=px(6))
        tk.Label(nh, text="Ticker", fg=MUTED, bg=BG, font=F(9)).pack(side="right")
        self.news_q.trace_add("write", lambda *a: self._news_load(force=True))
        ni = tk.Frame(nf, bg=BG)
        ni.pack(fill="both", expand=True)
        self.tv_news = ttk.Treeview(ni, columns=("when", "syms", "src", "title"), show="headings")
        for c, title, w in (("when", "Published", 150), ("syms", "Tickers", 120), ("src", "Source", 130),
                            ("title", "Headline (double-click to open)", 640)):
            self.tv_news.heading(c, text=title)
            self.tv_news.column(c, width=px(w), minwidth=px(30), stretch=c == "title", anchor="w")
        sbn = ttk.Scrollbar(ni, orient="vertical", command=self.tv_news.yview)
        self.tv_news.configure(yscrollcommand=sbn.set)
        self.tv_news.pack(side="left", fill="both", expand=True)
        sbn.pack(side="right", fill="y")
        self.tv_news.tag_configure("mine", foreground=GOLD_T)
        self.tv_news.bind("<Double-1>", self._news_open)
        pw.add(nf, stretch="always")
        self._news_urls, self._news_seen = {}, None
        for tv in (self.tv_sec, self.tv_set, self.tv_qs, self.tv_news):
            theme.cell_tooltips(tv, F)
        self.root.after(30000, self._news_tick)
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
        from dreadfox import balance as _bal
        pref, act = _bal.load(), _bal.actual()
        for sec, r in b["sectors"].items():
            icon = skin.element(c, sec).get("icon", "·")
            tf = r.get("tf") or {}
            cell = lambda n: (f"{tf[n]['rs']:+.1f}% #{tf[n].get('rank', '-')}" if (tf.get(n) or {}).get("rs") is not None
                              else "–")
            pv = (pref.get("targets") or {}).get(sec)
            self.tv_sec.insert("", "end", tags=(r["state"],), values=(
                r["rank"], f"{icon} {sec}", r["state"].replace("_", " "), f"{r['score']:+.1f}", cell("1d"), cell("1w"),
                cell("1m"), cell("3m"), f"#{r.get('mtf_rank', '-')}", f"{r['uptrend_share']:.0%}",
                f"{w.get(sec, {}).get('weight', 0):.0%}", "–" if pv is None else f"{pv:g}%", f"{act.get(sec, 0):g}%"))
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

    def _news_tick(self):
        if self.page == "scanner":
            self._news_load()
        self.root.after(30000, self._news_tick)

    def _news_load(self, force=False):
        from dreadfox import news
        if "scanner" not in self.pages:
            return
        m = news.STORE.stat().st_mtime if news.STORE.exists() else 0
        if not force and m == self._news_seen:
            return
        self._news_seen = m
        q = self.news_q.get().strip().upper()
        v = news.view(limit=200, symbol=q or None)
        sw = v["sweep"]
        if sw:
            age = (time.time() - datetime.fromisoformat(sw["ts"].replace("Z", "+00:00")).timestamp()) / 60
            txt = (f"{sw['tickers']} tickers swept {age:.0f} min ago · {sw['fetched']} headlines, {sw['new']} new · "
                   f"{v['stored']} kept (14 days)" + (f" · ⚠ {sw['error_count']} tickers failed" if sw.get("error_count") else "")
                   + (" · ⚠ STALE: is the watcher running?" if age > 30 else ""))
        else:
            txt = "no sweep yet: the watcher sweeps every few minutes (or press Check now)"
        self.news_st.config(text=txt, fg="#e0904a" if (not sw or sw.get("error_count") or "STALE" in txt) else MUTED)
        self.tv_news.delete(*self.tv_news.get_children())
        self._news_urls = {}
        for x in v["items"]:
            try:
                when = datetime.fromisoformat(x["published_at"].replace("Z", "+00:00")).astimezone().strftime("%a %d %b %H:%M")
            except ValueError:
                when = x["published_at"]
            iid = self.tv_news.insert("", "end", tags=("mine",) if x["watched"] else (), values=(
                when, ", ".join(x["symbols"][:5]), x.get("source", ""), x["title"]))
            self._news_urls[iid] = x.get("url")

    def _news_open(self, e):
        import webbrowser
        iid = self.tv_news.identify_row(e.y)
        if iid and self._news_urls.get(iid):
            webbrowser.open(self._news_urls[iid])

    def _news_sweep(self):
        self.news_btn.config(state="disabled", text="Checking…")

        def work():
            err = None
            try:
                from dreadfox import news
                news.sweep()
            except Exception as e:
                err = e
            self.root.after(0, lambda: (self.news_btn.config(state="normal", text="Check now"),
                                        self._news_load(force=True),
                                        err and self.news_st.config(text=f"⚠ check failed: {err}", fg="#e0904a")))
        threading.Thread(target=work, daemon=True).start()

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
        from PIL import Image as _I
        im = _I.open(skin.anim(key)).convert("RGBA")          # the first frame only (not the whole animation)
        im = im.resize((round(im.width * h / im.height), h), _I.LANCZOS)
        base = _I.new("RGBA", im.size, BG)
        base.alpha_composite(im)
        return ImageTk.PhotoImage(base.convert("RGB"))

    # ---------- the Warden: studies, notes, gadget pipeline ----------
    def _build_warden(self):
        F, px = self.F, self.px
        pg = tk.Frame(self.body, bg=BG)
        self.pages["warden"] = pg
        hp = tk.PanedWindow(pg, orient="horizontal", bg=BG, sashwidth=px(5), bd=0)
        hp.pack(fill="both", expand=True)
        owl = tk.Frame(hp, bg=BG)                             # right: talk to the Warden
        pg = tk.Frame(hp, bg=BG)                              # left: the hunt, waiting items, blueprints
        hp.add(pg, stretch="always", minsize=px(500))
        hp.add(owl, stretch="never", minsize=px(320), width=max(px(420), int(self.root.winfo_width() * 0.3)))
        self.owl_chat = WardenChatView(owl, self)
        self._owl_w = 0

        def _sash(e):                                         # the chat takes about 30% of the width (drag to change;
            if e.width > px(900) and abs(e.width - self._owl_w) > px(80):    # resizing the window resets it)
                self._owl_w = e.width
                hp.after_idle(lambda w=e.width: hp.sash_place(0, int(w * 0.7), 0))
        hp.bind("<Configure>", _sash, add="+")
        self.owl_chat.box.pack(fill="both", expand=True, padx=(0, px(10)), pady=px(10))
        head = tk.Frame(pg, bg=BG)
        head.pack(fill="x", padx=px(10), pady=(px(8), px(2)))
        tk.Label(head, text="🦉 The Warden", fg=WARDEN_C, bg=BG, font=F(13, "bold")).pack(side="left")
        self.wd_status = tk.Label(head, text="", fg=MUTED, bg=BG, font=F(9))
        self.wd_status.pack(side="left", padx=px(10))
        from dreadfox import controls
        tk.Button(head, text="Forge now", bg=PANEL, fg=TEXT, font=F(10),
                  command=lambda: controls.forge_now(self, self.wd_msg)).pack(side="right")
        self.wd_btn = tk.Button(head, text="Hunt now…", bg=PANEL, fg=TEXT, font=F(10),
                                command=lambda: controls.hunt_dialog(self, self.wd_msg))
        self.wd_btn.pack(side="right", padx=(0, px(6)))
        self.wd_sum = tk.Label(pg, text="", fg=TEXT, bg=PANEL, font=F(10), justify="left", anchor="w",
                               padx=px(10), pady=px(8))
        self.wd_sum.pack(fill="x", padx=px(10), pady=px(4))
        self.wd_sum.bind("<Configure>", lambda e: self.wd_sum.config(wraplength=max(100, e.width - px(24))))
        bar = tk.Frame(pg, bg=BG)
        bar.pack(fill="x", padx=px(10))
        tk.Label(bar, text="🏆 Best strategies ever found  (beat their champion when found; best edge first)", fg=GOLD_T,
                 bg=BG, font=F(10, "bold")).pack(side="left")
        self.wd_msg = tk.Label(bar, text="", fg=MUTED, bg=BG, font=F(9))
        self.wd_msg.pack(side="left", padx=px(8))
        tk.Button(bar, text="Crown…", bg=PANEL, fg=TEXT, font=F(9),
                  command=lambda: self._warden_act("crown")).pack(side="right", padx=(px(4), 0))
        tk.Button(bar, text="Results…", bg=PANEL, fg=TEXT, font=F(9),
                  command=lambda: self._warden_gadget_results()).pack(side="right", padx=(px(4), 0))
        self.wd_hall_tf = tk.StringVar(value="All")
        tf_box = ttk.Combobox(bar, textvariable=self.wd_hall_tf, state="readonly", width=5,
                              values=["All", "1m", "5m", "10m", "30m", "1h", "1d"])
        tf_box.pack(side="right", padx=(px(4), 0))
        tf_box.bind("<<ComboboxSelected>>", lambda e: self._warden_load(force=True))
        tk.Label(bar, text="bars:", fg=MUTED, bg=BG, font=F(9)).pack(side="right")
        pw = tk.PanedWindow(pg, orient="vertical", bg=BG, sashwidth=px(5), bd=0)
        pw.pack(fill="both", expand=True, padx=px(10), pady=(px(4), px(10)))

        def table(cols, widths):
            fr = tk.Frame(pw, bg=BG)
            tv = ttk.Treeview(fr, columns=[c for c, _ in cols], show="headings", selectmode="browse")
            for (c, title), w in zip(cols, widths):
                tv.heading(c, text=title)
                tv.column(c, width=px(w), minwidth=px(30), stretch=True, anchor="w")
            sb = ttk.Scrollbar(fr, orient="vertical", command=tv.yview)
            tv.configure(yscrollcommand=sb.set)
            tv.pack(side="left", fill="both", expand=True)
            sb.pack(side="right", fill="y")
            pw.add(fr, stretch="always")
            return tv
        self.wd_tv = table([("rank", "#"), ("name", "Strategy"), ("sym", "Ticker"), ("tf", "Bars"), ("found", "Found"),
                            ("edge", "Edge"), ("oos", "Out-of-sample"), ("trades", "Trades (oos)"),
                            ("ret", "Return"), ("status", "Now")],
                           [35, 300, 60, 45, 95, 90, 100, 95, 85, 190])
        self._wd_hall = {}
        det = tk.Frame(pw, bg=BG)
        tk.Label(det, text="Selected (click a row above or below to read it in full)", bg=BG, fg=MUTED,
                 font=F(9), anchor="w").pack(fill="x")
        self.wd_detail = tk.Label(det, text="", bg=PANEL, fg=TEXT, font=F(10), justify="left", anchor="nw",
                                  padx=px(10), pady=px(8))
        self.wd_detail.pack(fill="both", expand=True)
        self.wd_detail.bind("<Configure>", lambda e: self.wd_detail.config(wraplength=max(100, e.width - px(24))))
        lh = tkfont.Font(font=F(10)).metrics("linespace")
        pw.add(det, stretch="never", minsize=lh * 4, height=lh * 8 + px(24))
        bbar = tk.Frame(pw, bg=BG)
        tk.Label(bbar, text="The owl's named strategies for the Fox (he crowns those whose evidence clears the bar)", fg=GOLD_T, bg=BG,
                 font=F(10, "bold")).pack(side="left")
        tk.Button(bbar, text="Crown…", bg=PANEL, fg=TEXT, font=F(9), command=self._warden_forge).pack(side="right")
        tk.Button(bbar, text="Results…", bg=PANEL, fg=TEXT, font=F(9),
                  command=self._warden_bp_results).pack(side="right", padx=(0, px(4)))
        tk.Label(bbar, text="double-click a row for its trades and charts · click a column to sort", fg=MUTED, bg=BG,
                 font=F(8)).pack(side="right", padx=px(8))
        pw.add(bbar, stretch="never")
        self.wd_notes = table([("sym", "Ticker"), ("name", "Name"), ("tf", "Bars"), ("trades", "Trades (oos)"),
                               ("ret", "Return"), ("bh", "Buy & hold"), ("win", "Win rate"), ("avg", "Avg trade"),
                               ("dd", "Max DD"), ("score", "Score vs champion"), ("status", "Status"),
                               ("ind", "Indicators ▸ (expand the row)"), ("note", "The owl's explanation")],
                              [55, 220, 40, 85, 70, 75, 65, 70, 60, 125, 65, 260, 420])
        self.wd_notes.configure(show="tree headings")         # ▸ expands a strategy into its exact rules
        self.wd_notes.column("#0", width=px(26), minwidth=px(26), stretch=False)
        self.wd_notes.heading("#0", text="")
        self.wd_notes.tag_configure("rule", foreground="#b9a7d6")
        self._sortable(self.wd_notes)
        self.wd_notes.bind("<Double-1>", lambda e: self._warden_bp_results())
        self.wd_tv.bind("<Double-1>", lambda e: self._warden_gadget_results())
        for tv in (self.wd_tv, self.wd_notes):
            theme.cell_tooltips(tv, F)
        for tag, col in (("deployed", "#7ed957"), ("live", "#b8e07a"), ("candidate", TEXT),
                         ("retired", MUTED), ("ready", "#9fd0f0"), ("champion", GOLD_T)):
            self.wd_tv.tag_configure(tag, foreground=col)
        self._wd_seen, self._wd_open = None, set()
        self.wd_notes.bind("<<TreeviewSelect>>", lambda e: self._warden_bp_detail())
        self.wd_tv.bind("<<TreeviewSelect>>", lambda e: self._warden_detail())
        self._warden_tick()

    def _build_staging(self):
        from dreadfox.staging_page import StagingPage
        self.staging = StagingPage(self.body, self)
        self.pages["staging"] = self.staging.frame

    def _build_workshop(self):
        from dreadfox.workshop_page import WorkshopPage
        self.workshop = WorkshopPage(self.body, self)
        self.pages["workshop"] = self.workshop.frame

    def _warden_detail(self):
        """The selected hall-of-fame strategy in full."""
        sel = self.wd_tv.selection()
        e = self._wd_hall.get(sel[0]) if sel else None
        if not e:
            return
        from dreadfox import kinds as _k, recipes as _r
        lines = [f"{e['title']} ({_k.icon(e.get('kind'))} {_k.name_of(e.get('kind'))}, {e['src']}) on {e['symbol']}, "
                 f"{e.get('tf')} bars · found {e.get('found') or '?'} · now: {e.get('status')}"]
        if e.get("comment"):
            lines.append(e["comment"])
        lines.append(f"Rules: {_r.describe(e['recipe'])}")
        lines.append(f"Backtest when found: score {e['score']} vs the champion's {e['champion_score']} (edge +{e['edge']}) · "
                     f"out-of-sample {e.get('oos')} · {e.get('trades')} trades ({e.get('oos_trades')} out-of-sample) · "
                     f"return {e.get('ret')}% (buy & hold {e.get('bh')}%) · win rate {e.get('win')}% · max drawdown {e.get('dd')}%")
        self.wd_detail.config(text="\n".join(lines))

    def _warden_bp_detail(self):
        from dreadfox import workshop
        sel = [x.split("#")[0] for x in self.wd_notes.selection()]
        b = next((x for x in workshop.blueprints() if sel and x["id"] == sel[0]), None)
        if not b:
            return
        self.wd_detail.config(text="\n".join([
            f"{__import__('dreadfox.kinds', fromlist=['icon']).icon(b.get('kind'), '')} {b.get('title', '?')} "
            f"({__import__('dreadfox.kinds', fromlist=['name_of']).name_of(b.get('kind'))}) for "
            f"{b['symbol']} · blueprint {b['id']} · " + ({"crowned": "crowned as ", "forged": "handed in as "}.get(b["status"], "") + b["gadget"] if b.get("gadget") else "waiting for the Fox"),
            f"The owl: {b.get('comment') or '-'}",
            f"Rules: {b.get('rules')}",
            f"Bred from {'+'.join(b.get('families') or [])} on {b.get('tf')} bars"
            + (f", filter {','.join(b['filters'])}" if b.get("filters") else "")
            + (f", style {b['style']}" if b.get("style", "free") != "free" else ""),
            f"Backtest: score {b.get('score')} (out-of-sample {b.get('oos')}) vs the champion's {b.get('champion_score')} "
            f"on the same history → " + ("beats it" if b.get("beats") else "the champion holds")
            + f" · {b.get('trades', '?')} trades, {b.get('oos_trades', '?')} out-of-sample"
            + ("" if b.get("beats") else f" · missing: {b.get('shortfall') or 'a better score than the champion'}"),
            self._results_line(b)]))

    @staticmethod
    def _results_line(b):
        f = ((b.get("stats") or {}).get("strategy") or {}).get("full") or {}
        if not f:
            return ""
        per = f"{str(f.get('from', ''))[:10]} → {str(f.get('to', ''))[:10]}"
        return (f"Results {per}: total return {f.get('total_return_pct')}% vs buy & hold {f.get('buy_hold_pct')}% · "
                f"win rate {f.get('win_rate')}% · avg trade {f.get('avg_trade_pct')}% · max drawdown "
                f"{f.get('max_drawdown_pct')}% · in the market {f.get('exposure_pct')}% of the time  (double-click for every trade)")

    def _sortable(self, tv):
        """Click a column heading to sort by it (again to reverse); numbers sort as numbers."""
        state = {"col": None, "rev": False}

        def key(v):
            t = str(v).replace("%", "").replace("+", "").split(" ")[0].replace(",", "")
            try:
                return (0, float(t))
            except ValueError:
                return (1, str(v).lower())

        def sort(col):
            state["rev"] = not state["rev"] if state["col"] == col else col not in ("sym", "name", "tf", "status", "note", "ind")
            state["col"] = col
            rows = [(key(tv.set(i, col)), i) for i in tv.get_children("")]
            rows.sort(reverse=state["rev"])
            for n, (_, i) in enumerate(rows):
                tv.move(i, "", n)
        for c in tv["columns"]:
            tv.heading(c, command=lambda c=c: sort(c))

    def _warden_bp_results(self):
        from dreadfox import workshop
        from dreadfox.workshop_page import open_results
        sel = [x.split("#")[0] for x in self.wd_notes.selection()]
        b = next((x for x in workshop.blueprints() if sel and x["id"] == sel[0]), None)
        if not b:
            self.wd_msg.config(text="select one of the owl's strategies first", fg="#e0904a")
            return
        open_results(self, b["symbol"], b["recipe"], b.get("title", ""), b.get("kind", ""), b.get("comment", ""),
                     f"blueprint {b['id']}")

    def _warden_gadget_results(self):
        from dreadfox.workshop_page import open_results
        sel = self.wd_tv.selection()
        e = self._wd_hall.get(sel[0]) if sel else None
        if not e:
            self.wd_msg.config(text="select a strategy first", fg="#e0904a")
            return
        open_results(self, e["symbol"], e["recipe"], e["title"], e.get("kind", ""), e.get("comment", ""),
                     f"{e['src']} · found {e.get('found')}")

    def _warden_forge(self):
        """Crown the selected blueprint (refused, with what is missing, if its evidence falls short)."""
        from tkinter import messagebox
        from dreadfox import workshop
        sel = [x.split("#")[0] for x in self.wd_notes.selection()]
        if not sel:
            self.wd_msg.config(text="select one of the owl's strategies first", fg="#e0904a")
            return
        b = next((x for x in workshop.blueprints() if x["id"] == sel[0]), None)
        if not b or b["status"] != "new":
            self.wd_msg.config(text="that one was already handed in or crowned", fg="#e0904a")
            return
        if not b.get("beats"):
            self.wd_msg.config(text=f"it does not qualify: {b.get('shortfall') or 'the champion holds'}", fg="#e0904a")
            return
        if not messagebox.askyesno("Crown", f"Crown “{b.get('title')}” on {b['symbol']}? It becomes the champion "
                                   "and is DEPLOYED at once: the item watcher trades it with real money (guards, wards "
                                   "and the Oath apply).", parent=self.root):
            return
        try:
            self.wd_msg.config(text=workshop.crown_user(
                sel[0], b["symbol"], "crowned by the user on the Warden page",
                confirm=lambda q: messagebox.askyesno("Crown anyway?", q, parent=self.root)), fg=GOLD_T)
        except ValueError as e:
            self.wd_msg.config(text=str(e), fg="#e0904a")
        self._warden_load(force=True)

    def _warden_tick(self):
        if self.page == "warden":
            self._warden_load()
            self.owl_chat.refresh()
        self.root.after(4000, self._warden_tick)

    def _warden_load(self, force=False):
        from dreadfox import brain, gadgets, warden_study as ws
        from dreadfox import workshop as _wsh
        files = (gadgets.LIB, gadgets.NOTES, ws.STATUS, _wsh.HALL, _wsh.BLUEPRINTS)
        w = (self.sheet or {}).get("warden") or {}
        sig = tuple(f.stat().st_mtime if f.exists() else 0 for f in files) + (w.get("xp"), w.get("title"))
        if not force and sig == self._wd_seen:
            return
        self._wd_seen = sig
        try:
            stt = json.loads(ws.STATUS.read_text())
        except (OSError, ValueError):
            stt = {"state": "idle", "detail": "no study yet"}
        busy = stt.get("state") in ("studying", "hunting")
        self.wd_status.config(text=(f"Lv{w.get('level', 1)} {w.get('title', '')} · XP {w.get('xp', 0)} · "
                                    f"{stt.get('state')}: {stt.get('detail', '')} · brain {brain.describe('warden')}"),
                              fg=GOLD_T if busy else ("#e0724a" if stt.get("state") == "failed" else MUTED))
        self.wd_btn.config(state="disabled" if busy else "normal", text="Hunting…" if busy else "Hunt now…")
        try:
            n = json.loads(gadgets.NOTES.read_text())
        except (OSError, ValueError):
            n = {}
        self.wd_sum.config(text=(f"Hunt for {n.get('for_day', n.get('date', ''))}:  {n.get('summary', '')}" if n else
                                 "No hunt yet. The Warden hunts every hour while the market is closed, or press Hunt now."))
        from dreadfox import workshop as _ws
        sel = self.wd_tv.selection()
        self.wd_tv.delete(*self.wd_tv.get_children())
        tf = self.wd_hall_tf.get()
        rows = _ws.hall(limit=25, tf=None if tf == "All" else tf)
        self._wd_hall = {}
        pct = lambda v: "–" if v is None else f"{v:+.1f}%"
        for n, e in enumerate(rows, 1):
            iid = e["hid"]
            self._wd_hall[iid] = e
            icon = __import__("dreadfox.kinds", fromlist=["icon"]).icon(e.get("kind"), "·")
            tag = "deployed" if str(e["status"]).startswith("ON") else "ready" if e.get("crownable") else "live"
            self.wd_tv.insert("", "end", iid=iid, tags=(tag,), values=(
                n, f"{icon} {e['title']}", e["symbol"], e.get("tf"), e.get("found") or "",
                f"+{e['edge']}", e.get("oos"), f"{e.get('trades')} ({e.get('oos_trades')})", pct(e.get("ret")),
                e.get("status")))
        if not rows:
            self.wd_msg.config(text="no strategy on these bars has beaten its champion yet", fg=MUTED)
        if sel and self.wd_tv.exists(sel[0]):
            self.wd_tv.selection_set(sel[0])
        self._wd_open = {i for i in self.wd_notes.get_children() if self.wd_notes.item(i, "open")}
        self.wd_notes.delete(*self.wd_notes.get_children())
        from dreadfox import workshop
        bps = workshop.blueprints()
        latest = max((b["day"] for b in bps), default=None)
        for b in sorted((b for b in bps if b["day"] == latest or b["status"] == "new"),
                        key=lambda b: (b["status"] != "new", not b.get("beats"), b["symbol"])):
            icon = __import__("dreadfox.kinds", fromlist=["icon"]).icon(b.get("kind"), "·")
            thin = (b.get("trades") or 0) < 5 or not b.get("oos_trades")
            f = ((b.get("stats") or {}).get("strategy") or {}).get("full") or {}
            pct = lambda v: "–" if v is None else f"{v:+.1f}%"
            self.wd_notes.insert("", "end", iid=b["id"], tags=("live",) if b.get("beats") and not thin else
                                 ("thin",) if thin else (), values=(
                b["symbol"], f"{icon} {b.get('title', '?')}", b.get("tf"),
                f"{b.get('trades', '?')} ({b.get('oos_trades', '?')})" + (" thin" if thin else ""),
                pct(f.get("total_return_pct")), pct(f.get("buy_hold_pct")),
                "–" if f.get("win_rate") is None else f"{f['win_rate']:.0f}%", pct(f.get("avg_trade_pct")),
                "–" if f.get("max_drawdown_pct") is None else f"{f['max_drawdown_pct']:.1f}%",
                f"{b.get('score')} vs {b.get('champion_score')}",
                ({"forged": "challenger", "crowned": "♛ crowned"}.get(b["status"], b["status"]) if b["status"] != "new" else ("✓ qualifies" if b.get("beats") else "waiting")),
                gadgets.recipes.indicator_summary(b["recipe"]), b.get("comment", "")), open=b["id"] in self._wd_open)
            for n, (role, tf, rule, words) in enumerate(gadgets.recipes.parts(b["recipe"])):
                self.wd_notes.insert(b["id"], "end", iid=f"{b['id']}#{n}", tags=("rule",), values=(
                    "", role, tf, "", "", "", "", "", "", "", "", rule, words))
        self.wd_notes.tag_configure("live", foreground="#b8e07a")
        self.wd_notes.tag_configure("thin", foreground=MUTED)

    def _warden_study(self):
        import subprocess
        self.wd_btn.config(state="disabled", text="Studying…")
        subprocess.Popen([sys.executable, "-m", "dreadfox.warden_study"], cwd=HERE.parent,
                         start_new_session=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.root.after(1500, lambda: self._warden_load(force=True))

    def _warden_act(self, what):
        """Crown the selected hall-of-fame strategy (only one still waiting in the latest blueprints can be)."""
        from tkinter import messagebox
        from dreadfox import workshop
        sel = self.wd_tv.selection()
        e = self._wd_hall.get(sel[0]) if sel else None
        if not e:
            self.wd_msg.config(text="select a strategy first", fg="#e0904a")
            return
        if not e.get("crownable"):
            self.wd_msg.config(text=f"{e['title']} is {e['status']}: only a strategy still waiting can be crowned "
                                    "(switch items on the 🗡 Enchanted Items page)", fg="#e0904a")
            return
        if not messagebox.askyesno("Crown", f"Crown “{e['title']}” on {e['symbol']}? If its backtest evidence clears "
                                   "the bar it becomes the champion and is DEPLOYED at once (real money; guards, wards "
                                   "and the Oath apply).", parent=self.root):
            return
        try:
            self.wd_msg.config(text=workshop.crown_user(
                e["src"], e["symbol"], "crowned by the user from the hall of fame",
                confirm=lambda q: messagebox.askyesno("Crown anyway?", q, parent=self.root)), fg=GOLD_T)
        except ValueError as err:
            self.wd_msg.config(text=str(err), fg="#e0904a")
        self._warden_load(force=True)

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
        look = tk.Frame(pg, bg=BG)
        look.pack(fill="x", padx=12, pady=(8, 0))
        with skin.raw():                                  # the skins' own names, as they call themselves
            tk.Label(look, text=f"Look: {skin.info()['name']}", bg=BG, fg=MUTED, font=self.F(9)).pack(side="left")
            tk.Button(look, text=f"🎨 Switch to {skin.info(skin.other())['name']}", bg=PANEL, fg=TEXT,
                      font=self.F(9), command=self._change_look).pack(side="left", padx=8)
        self.control = ControlPanel(pg, self.F, embed=True, app=self)

    def _change_look(self):
        """Control → Look: a one-click toggle, like light/dark mode. The window reopens in the other look
        (the browser app follows on its next reload; phone alerts and the Fox's next run use it right away)."""
        skin.choose(skin.other())
        self.root.destroy()
        os.execv(sys.executable, [sys.executable, "-m", "dreadfox.app", "--page=control"])

    def _live_poller(self):
        """Background: the account from Robinhood every app.live_refresh_s seconds (default 15), so the Overview
        is current between the Fox's runs. Never on the window's thread."""
        def loop():
            from dreadfox import live
            while True:
                try:
                    if self.rh.get("status") != "needs_login":
                        live.poll()
                except Exception:
                    pass
                time.sleep(live.interval_s())
        threading.Thread(target=loop, daemon=True, name="live-poller").start()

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
            from dreadfox import rh_link
            st = rh_link.check()
            self.root.after(0, lambda: self._rh_show(st))
        threading.Thread(target=work, daemon=True).start()
        if not getattr(self, "_rh_timer", None):           # one 5-minute loop (a manual check doesn't start another)
            def again():
                self._rh_timer = None
                self._rh_check()
            self._rh_timer = self.root.after(5 * 60 * 1000, again)

    def _rh_show(self, st):
        self.rh = st
        col = {"connected": "#3fa34d", "needs_login": "#e0524a", "offline": "#e0904a",
               "connecting": "#d9a441"}.get(st["status"], MUTED)
        label = {"connected": "Robinhood", "needs_login": "Reconnect", "offline": "Offline",
                 "connecting": "Connecting…"}.get(st["status"], "Robinhood")
        self.rh_btn.config(text="●" if self.compact else f"●  {label}", fg=col)

    def setup_checklist(self):
        """First start: what still needs connecting (the same checklist as the browser app). Stays open beside the
        app and ticks itself off; each button opens the Control sub menu where that login happens."""
        import threading
        from dreadfox import first_setup
        if getattr(self, "_setup_win", None) and self._setup_win.winfo_exists():
            self._setup_win.lift()
            return
        self.show("control")
        self.control.open_tab("Robinhood")
        w = self._setup_win = tk.Toplevel(self.root)
        w.title("Get connected")
        w.configure(bg=BG)
        w.transient(self.root)
        tk.Label(w, text="Get connected", bg=BG, fg=GOLD_T, font=self.F(14, "bold")).pack(anchor="w", padx=14,
                                                                                    pady=(12, 2))
        tk.Label(w, text="Three logins and the Fox is ready. Each opens in Control; this list ticks itself off.",
                 bg=BG, fg=MUTED, font=self.F(9)).pack(anchor="w", padx=14, pady=(0, 8))
        rows = {}
        for key, title, tab in (("robinhood", "1. Robinhood: log in (your trading account is found by itself)",
                                 "Robinhood"),
                                ("claude", "2. Claude: sign in with your Claude subscription (the Fox's brain)",
                                 "Brain"),
                                ("alerts", "3. Phone alerts: in the ntfy app, subscribe to your topic", "Alerts")):
            r = tk.Frame(w, bg=PANEL)
            r.pack(fill="x", padx=14, pady=3)
            mark = tk.Label(r, text="○", bg=PANEL, fg=MUTED, font=self.F(12, "bold"), width=2)
            mark.pack(side="left", padx=(6, 2), pady=6)
            txt = tk.Label(r, text=title, bg=PANEL, fg=TEXT, font=self.F(10), anchor="w", justify="left")
            txt.pack(side="left", fill="x", expand=True)
            tk.Button(r, text="Open", bg=BG, fg=TEXT, font=self.F(9), relief="flat", cursor="hand2",
                      command=lambda t=tab: (self.show("control"), self.control.open_tab(t))).pack(side="right",
                                                                                                padx=6)
            rows[key] = (mark, txt, title)
        foot = tk.Label(w, text="", bg=BG, fg="#e0a040", font=self.F(9), justify="left")
        foot.pack(anchor="w", padx=14, pady=(8, 2))
        tk.Button(w, text="Close", bg=PANEL, fg=TEXT, font=self.F(9), relief="flat",
                  command=w.destroy).pack(anchor="e", padx=14, pady=(0, 12))

        def paint(st):
            if not w.winfo_exists():
                return
            done = {"robinhood": st["robinhood"] and st["account"], "claude": st["claude"], "alerts": True}
            for k, (mark, txt, title) in rows.items():
                extra = {"robinhood": f"  ({st['account_hint']})" if st["account_hint"] else "",
                         "alerts": f"\n    topic: {st['alerts_topic']}"}.get(k, "")
                ok = done[k] if k != "alerts" else None
                mark.config(text="✓" if ok else ("•" if ok is None else "○"), fg="#7ed957" if ok else MUTED)
                txt.config(text=title + extra)
            foot.config(text="Trading is paused: when you're ready, press ▶ Resume trading in Control."
                        if st["paused"] else "")
            w.after(5000, refresh)

        def refresh():
            if w.winfo_exists():
                threading.Thread(target=lambda: (lambda st: w.after(0, lambda: paint(st)))(first_setup.status()),
                                 daemon=True).start()
        refresh()

    def reconnect(self):
        """The sidebar's Robinhood light: open Control → Robinhood (status, log in, log out)."""
        self.show("control")
        self.control.open_tab("Robinhood")

    def confirm(self, cid, yes):
        """Yes / No on a skill or spell change the Fox prepared on your command."""
        from tkinter import messagebox
        from dreadfox import confirmations as cf
        try:
            cf.answer(cid, yes)
        except Exception as e:
            messagebox.showerror("Not applied", str(e), parent=self.root)
        self.refresh_chats(force=True)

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
        self.pause_btn.config(text=icon if self.compact else f"{icon}  {label}",
                              fg="#e0904a" if paused else TEXT)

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
            vf = game.STATE / "vtrails.json"
            vsig = vf.stat().st_mtime if vf.exists() else 0
            if vsig != self._vt_seen:
                self._vt_seen = vsig
                self._draw_vtrails()
            if self.running_session() != getattr(self, "_run_seen", None):
                self._draw_msg()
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

    def _start_freeze_recorder(self, limit_s: float = 1.0):
        """Diagnostics: if the window's thread stops responding for more than limit_s, write down what it was
        doing (its Python stack, and the other threads') to dreadfox/logs/app_freezes.log."""
        import traceback
        beat = {"t": time.monotonic(), "logged": False}

        def tick():
            beat["t"] = time.monotonic()
            beat["logged"] = False
            self.root.after(200, tick)

        main_id = threading.main_thread().ident

        def watch():
            log = HERE / "logs" / "app_freezes.log"
            while True:
                time.sleep(0.25)
                stall = time.monotonic() - beat["t"]
                if stall > limit_s and not beat["logged"]:
                    beat["logged"] = True
                    frames = sys._current_frames()
                    out = [f"=== {datetime.now():%F %T} window not responding for {stall:.1f} s (page {self.page}) ==="]
                    out += ["--- window thread ---"] + traceback.format_stack(frames.get(main_id))[-12:]
                    for tid, fr in frames.items():
                        if tid not in (main_id, threading.get_ident()):
                            out += [f"--- thread {tid} ---"] + traceback.format_stack(fr)[-5:]
                    try:
                        log.parent.mkdir(exist_ok=True)
                        with log.open("a") as f:
                            f.write("\n".join(x.rstrip() for x in out) + "\n")
                    except OSError:
                        pass
        tick()
        threading.Thread(target=watch, daemon=True, name="freeze-recorder").start()

    def run(self):
        self._start_freeze_recorder()
        self.root.mainloop()


def main(argv):
    import socket
    lock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    try:
        lock.bind("\0dreadfox-app")
    except OSError:
        print("Dread Fox Trader is already running.")
        return 0
    if not skin.chosen():                  # first start: pick the look, then start again in it
        from dreadfox import skin_chooser
        if not skin_chooser.ask():
            return 0
        lock.close()
        os.execv(sys.executable, [sys.executable, "-m", "dreadfox.app", *argv])
    skin.install_tk()
    page = next((a.split("=", 1)[1] for a in argv if a.startswith("--page=")), "overview")
    page = {"items": "staging", "champions": "staging"}.get(page, page)
    from dreadfox import first_setup
    setup = first_setup.status()
    app = App("control" if not setup["done"] and page == "overview" else page)
    if not setup["done"]:                  # a new computer: connect Robinhood, Claude and phone alerts
        app.root.after(800, app.setup_checklist)
    app.run()
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
