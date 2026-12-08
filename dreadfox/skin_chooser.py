"""The first-start question: which look the app has (DreadFox or Swifty). Also used by Control → Look.

ask() shows one window with a card per skin and saves the pick (dreadfox/state/skin.json).
Returns the chosen skin id, or None when the window was closed without a choice.
"""
import tkinter as tk

from PIL import Image, ImageTk

from dreadfox import skin

BG, PANEL, TEXT, MUTED = "#0d0a12", "#17121f", "#e8d9b0", "#a08f9f"


def _portrait(name: str, h: int):
    try:
        im = Image.open(skin.anim("portrait_healthy", name))
        im.seek(0)
        im = im.convert("RGBA")
        im.thumbnail((h, h))
        return ImageTk.PhotoImage(im)
    except Exception:
        return None


def ask(current: str | None = None, master=None) -> str | None:
    """Show the chooser; save and return the pick (None if closed). `current` marks the skin in use."""
    with skin.raw():                     # both skins shown as they call themselves, untranslated
        win, picked = _build(current, master)
    if master is not None:
        win.transient(master)
        win.grab_set()
        master.wait_window(win)
    else:
        win.mainloop()
    return picked["skin"]


def _build(current, master):
    win = tk.Toplevel(master) if master is not None else tk.Tk(className="DreadFox")
    win.title("Choose your look")
    win.configure(bg=BG)
    picked = {"skin": None}
    imgs = []

    tk.Label(win, text="Choose your look", bg=BG, fg=TEXT, font=("DejaVu Sans", 18, "bold")).pack(pady=(18, 2))
    tk.Label(win, text="Same trading app, same rules and settings: only the characters, words, art and colours differ.\n"
                       "You can change it later in Control → Look.",
             bg=BG, fg=MUTED, font=("DejaVu Sans", 10), justify="center").pack(pady=(0, 12))
    row = tk.Frame(win, bg=BG)
    row.pack(padx=18, pady=(0, 18))

    def pick(name):
        skin.choose(name)
        picked["skin"] = name
        win.destroy()

    for name in skin.available():
        i = skin.info(name)
        accent = skin.color("#d9a441", name)
        card = tk.Frame(row, bg=PANEL, highlightthickness=2,
                        highlightbackground=accent if name == current else PANEL)
        card.pack(side="left", padx=10, fill="y")
        img = _portrait(name, 220)
        if img:
            imgs.append(img)
            tk.Label(card, image=img, bg=PANEL).pack(padx=14, pady=(14, 6))
        tk.Label(card, text=i["name"], bg=PANEL, fg=accent, font=("DejaVu Sans", 15, "bold")).pack()
        tk.Label(card, text=i["tagline"], bg=PANEL, fg=skin.color("#e8d9b0", name), wraplength=240,
                 justify="center", font=("DejaVu Sans", 10)).pack(padx=12, pady=(4, 4))
        tk.Label(card, text=f"Researcher: {i['warden'][:1].upper() + i['warden'][1:]}", bg=PANEL,
                 fg=skin.color("#a08f9f", name), font=("DejaVu Sans", 9)).pack()
        label = "In use" if name == current else f"Play as {i['name']}"
        tk.Button(card, text=label, bg=accent, fg=BG, activebackground=accent, relief="flat",
                  font=("DejaVu Sans", 11, "bold"), padx=14, pady=6, cursor="hand2",
                  command=lambda n=name: pick(n)).pack(pady=(10, 14))
    win.imgs = imgs
    win.update_idletasks()
    win.geometry(f"+{max(0, (win.winfo_screenwidth() - win.winfo_reqwidth()) // 2)}"
                 f"+{max(0, (win.winfo_screenheight() - win.winfo_reqheight()) // 3)}")
    return win, picked


if __name__ == "__main__":
    print(ask(skin.current() if skin.chosen() else None))
