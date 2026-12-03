"""Manual triggers in the app: start an owl hunt, or the Fox's forge, by hand."""
import json
import subprocess
import sys
import tkinter as tk
from datetime import datetime
from tkinter import messagebox, ttk

from dreadfox import game
from dreadfox.theme import BG, GOLD, MUTED, PANEL, TEXT

ROOT = game.STATE.parent.parent


def _run(args: list):
    from dreadfox import brain
    subprocess.Popen([sys.executable, "-m", "dreadfox.warden_study", *args], cwd=ROOT, env=brain.child_env(),
                     start_new_session=True, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                     stderr=subprocess.DEVNULL)


def hunt_running() -> bool:
    try:
        from dreadfox import warden_study
        return json.loads(warden_study.STATUS.read_text()).get("state") == "hunting"
    except (OSError, ValueError):
        return False


def forge_status() -> str:
    from dreadfox import warden_study
    try:
        st = json.loads(warden_study.FORGE_STATUS.read_text())
    except (OSError, ValueError):
        return "the Fox has not forged yet"
    try:
        t = datetime.fromisoformat(st["ts"].replace("Z", "+00:00")).astimezone()
        when = f"{t:%a %H:%M}"
    except (KeyError, ValueError):
        when = "?"
    if warden_study.forge_running():
        return f"🦊 the Fox is forging (since {when})"
    return {"done": f"last forge finished {when}", "failed": f"last forge FAILED {when} (see the logs)"}.get(
        st.get("state"), f"forge: {st.get('state')} {when}")


def forge_now(app, msg_label=None):
    from dreadfox import warden_study
    if warden_study.forge_running():
        messagebox.showinfo("Forge", "The Fox is already forging.", parent=app.root)
        return
    if not messagebox.askyesno("Forge now", "Start the Fox's forge now?\n\nHe reads the owl's line-up and notes, crowns "
                               "the most effective strategy per ticker where the backtest evidence clears the bar "
                               "(Fox Classic stays otherwise), deploys/recalls enchanted items and may change unlocked settings. It runs on his model (a full session) and "
                               "reports in chat.", parent=app.root):
        return
    _run(["--forge-now"])
    if msg_label is not None:
        msg_label.config(text="🦊 the Fox's forge is starting…", fg=GOLD)


def hunt_dialog(app, msg_label=None):
    """Ask what to hunt, then start the owl's hunt in the background."""
    if hunt_running():
        messagebox.showinfo("Hunt", "The owl is already hunting.", parent=app.root)
        return
    F, px = app.F, app.px
    w = tk.Toplevel(app.root, bg=BG)
    w.title("Start an owl hunt")
    w.transient(app.root)
    tk.Label(w, text="🦉 Start an owl hunt by hand", bg=BG, fg=GOLD, font=F(12, "bold")).pack(anchor="w", padx=px(14),
                                                                                             pady=(px(12), px(4)))
    tk.Label(w, text="He creates, names and explains a strategy per ticker for the next trading day. Works any time,\n"
                     "even while the market is open (it is research only). Uses the owl's model (light).",
             bg=BG, fg=MUTED, font=F(9), justify="left").pack(anchor="w", padx=px(14))
    try:
        from dreadfox import warden_study
        pend = warden_study.pending()
    except Exception:
        pend = None
    if pend:
        txt = (f"{len(pend['todo'])} of {pend['total']} tickers still need a strategy for {pend['day']}."
               if pend["todo"] else
               f"Every ticker already has a strategy for {pend['day']} ({pend['done']} of {pend['total']}"
               + (f"; {len(pend['deferred'])} deferred for lack of history: {', '.join(pend['deferred'])}"
                  if pend["deferred"] else "") + "). Pick a re-hunt to breed fresh ones.")
        tk.Label(w, text=txt, bg=BG, fg=GOLD if pend["todo"] else "#e0904a", font=F(9), justify="left",
                 wraplength=px(560)).pack(anchor="w", padx=px(14), pady=(px(6), 0))
    mode = tk.StringVar(value="all" if pend and not pend["todo"] else "missing")
    box = tk.Frame(w, bg=PANEL, padx=px(10), pady=px(8))
    box.pack(fill="x", padx=px(14), pady=px(8))
    for val, text in (("missing", "Only tickers still missing a strategy for the next trading day"),
                      ("all", "Re-hunt every ticker in the universe (a fresh strategy each)"),
                      ("held", "Re-hunt the tickers I hold"),
                      ("custom", "Re-hunt these tickers:")):
        tk.Radiobutton(box, text=text, variable=mode, value=val, bg=PANEL, fg=TEXT, selectcolor=BG,
                       activebackground=PANEL, activeforeground=GOLD, font=F(10), anchor="w",
                       highlightthickness=0).pack(fill="x", anchor="w")
    syms = tk.StringVar()
    ent = tk.Entry(box, textvariable=syms, bg=BG, fg=TEXT, insertbackground=TEXT, font=F(10), width=40)
    ent.pack(anchor="w", padx=(px(24), 0), pady=(0, px(4)))
    syms.trace_add("write", lambda *a: syms.get().strip() and mode.set("custom"))   # typing tickers picks this option
    tk.Label(box, text="e.g. MU, SQQQ, ZSL", bg=PANEL, fg=MUTED, font=F(8)).pack(anchor="w", padx=(px(24), 0))
    tk.Label(w, text="When the hunt is done, the Fox's forge starts automatically and reports on the Overview.",
             bg=BG, fg=MUTED, font=F(9)).pack(anchor="w", padx=px(14))
    err = tk.Label(w, text="", bg=BG, fg="#e0904a", font=F(9))
    err.pack(anchor="w", padx=px(14))

    def go():
        args = ["--force"]
        m = mode.get()
        if syms.get().strip() and m == "missing":           # tickers typed: the user means a re-hunt of them
            m = "custom"
        if m == "missing" and pend and not pend["todo"]:
            err.config(text=f"Nothing to hunt: every ticker already has a strategy for {pend['day']}. "
                            "Pick a re-hunt instead.")
            return
        if m in ("all", "held", "custom"):
            args.append("--redo")
        if m == "held":
            from dreadfox import warden_study
            held = warden_study.symbols("held")
            if not held:
                err.config(text="you hold nothing right now")
                return
            args += ["--tickers", ",".join(held)]
        elif m == "custom":
            lst = [x.strip().upper() for x in syms.get().replace(" ", ",").split(",") if x.strip()]
            if not lst:
                err.config(text="type at least one ticker")
                return
            args += ["--tickers", ",".join(lst)]
        _run(args)
        w.destroy()
        if msg_label is not None:
            msg_label.config(text="🦉 the owl is starting a hunt…", fg=GOLD)
    bar = tk.Frame(w, bg=BG)
    bar.pack(fill="x", padx=px(14), pady=px(12))
    tk.Button(bar, text="Start hunt", bg=GOLD, fg=BG, font=F(10, "bold"), command=go).pack(side="right")
    tk.Button(bar, text="Cancel", bg=PANEL, fg=TEXT, font=F(10), command=w.destroy).pack(side="right", padx=px(6))
    w.grab_set()
