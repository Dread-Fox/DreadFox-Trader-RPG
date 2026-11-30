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
    mode = tk.StringVar(value="missing")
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
    tk.Label(box, text="e.g. MU, SQQQ, ZSL", bg=PANEL, fg=MUTED, font=F(8)).pack(anchor="w", padx=(px(24), 0))
    then_forge = tk.BooleanVar(value=False)
    tk.Checkbutton(w, text="Start the Fox's forge when the hunt is done", variable=then_forge, bg=BG, fg=TEXT,
                   selectcolor=PANEL, activebackground=BG, activeforeground=GOLD, font=F(10),
                   highlightthickness=0).pack(anchor="w", padx=px(14))
    err = tk.Label(w, text="", bg=BG, fg="#e0904a", font=F(9))
    err.pack(anchor="w", padx=px(14))

    def go():
        args = ["--force"]
        m = mode.get()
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
        if then_forge.get():
            args.append("--then-forge")
        else:
            args.append("--no-forge")
        _run(args)
        w.destroy()
        if msg_label is not None:
            msg_label.config(text="🦉 the owl is starting a hunt…", fg=GOLD)
    bar = tk.Frame(w, bg=BG)
    bar.pack(fill="x", padx=px(14), pady=px(12))
    tk.Button(bar, text="Start hunt", bg=GOLD, fg=BG, font=F(10, "bold"), command=go).pack(side="right")
    tk.Button(bar, text="Cancel", bg=PANEL, fg=TEXT, font=F(10), command=w.destroy).pack(side="right", padx=px(6))
    w.grab_set()
