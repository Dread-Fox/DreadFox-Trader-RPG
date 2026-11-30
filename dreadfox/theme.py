"""Sleek dark look for the desktop app: flat, borderless controls, soft hover, gold accent bars.

apply(root, F) sets the defaults for every Tk/ttk widget created afterwards; nav_item() builds a
sidebar entry with the gold selection bar on its left.
"""
import os
import tkinter as tk
import tkinter.font as tkfont
from tkinter import ttk

BG, PANEL, TEXT, MUTED, GOLD = "#0d0a12", "#17121f", "#e8d9b0", "#a08f9f", "#d9a441"
SELECT = "#2a2033"        # selected item background
HOVER = "#221a2c"         # hovered item on a panel
EDGE = "#2e2540"          # hairline around inputs
THUMB = "#3a2f4a"         # scrollbar thumb


def shade(color: str, amt: float = 0.12) -> str:
    """Lighten (amt > 0) or darken (amt < 0) a #rrggbb colour."""
    try:
        r, g, b = (int(color[i:i + 2], 16) for i in (1, 3, 5))
    except (ValueError, TypeError, IndexError):
        return color
    f = (lambda c: c + (255 - c) * amt) if amt > 0 else (lambda c: c * (1 + amt))
    return "#%02x%02x%02x" % tuple(max(0, min(255, round(f(c)))) for c in (r, g, b))


def _hover(e):
    """Every button lights up a little on hover, whatever its own colour."""
    w = e.widget
    try:
        if str(w.cget("state")) == "disabled":
            return
        bg = w.cget("bg")
        if bg in (PANEL, BG):
            w.config(activebackground=HOVER, activeforeground=w.cget("fg"))
        else:
            w.config(activebackground=shade(bg, 0.15), activeforeground=w.cget("fg"))
    except tk.TclError:
        pass


def apply(root, F, S=1.0):
    px = lambda v: max(1, round(v * S))
    o = root.option_add
    for k, v in (("relief", "flat"), ("borderWidth", 0), ("highlightThickness", 0), ("cursor", "hand2"),
                 ("padX", px(10)), ("padY", px(4)), ("disabledForeground", "#5c5068"),
                 ("overRelief", "flat")):
        o(f"*Button.{k}", v)
    for k, v in (("relief", "flat"), ("borderWidth", 0), ("highlightThickness", px(1)),
                 ("highlightBackground", EDGE), ("highlightColor", GOLD), ("selectBackground", SELECT),
                 ("selectForeground", GOLD)):
        o(f"*Entry.{k}", v)
    o("*Text.highlightThickness", 0)
    o("*Text.borderWidth", 0)
    o("*Canvas.highlightThickness", 0)
    for k, v in (("background", PANEL), ("foreground", TEXT), ("selectBackground", SELECT),
                 ("selectForeground", GOLD), ("borderWidth", 0), ("relief", "flat")):
        o(f"*TCombobox*Listbox.{k}", v)
    root.bind_class("Button", "<Enter>", _hover, add="+")

    st = ttk.Style(root)
    st.theme_use("clam")
    flat = dict(bordercolor=EDGE, lightcolor=PANEL, darkcolor=PANEL, borderwidth=px(1), relief="flat")
    st.configure("TCombobox", fieldbackground=PANEL, background=PANEL, foreground=TEXT, arrowcolor=GOLD,
                 selectbackground=PANEL, selectforeground=TEXT, padding=px(4), arrowsize=px(12), **flat)
    st.map("TCombobox", fieldbackground=[("readonly", PANEL)], background=[("active", HOVER), ("readonly", PANEL)],
           foreground=[("readonly", TEXT)], bordercolor=[("focus", GOLD), ("active", THUMB)],
           arrowcolor=[("disabled", MUTED)])
    # thin arrowless scrollbars
    for orient, side in (("Vertical", "ns"), ("Horizontal", "ew")):
        st.layout(f"{orient}.TScrollbar", [(f"{orient}.Scrollbar.trough", {"sticky": side, "children": [
            (f"{orient}.Scrollbar.thumb", {"expand": "1", "sticky": "nswe"})]})])
        st.configure(f"{orient}.TScrollbar", troughcolor=BG, background=THUMB, bordercolor=BG, lightcolor=THUMB,
                     darkcolor=THUMB, gripcount=0, width=px(9), arrowsize=px(9), relief="flat")
        st.map(f"{orient}.TScrollbar", background=[("pressed", GOLD), ("active", shade(THUMB, 0.2))],
               lightcolor=[("pressed", GOLD), ("active", shade(THUMB, 0.2))],
               darkcolor=[("pressed", GOLD), ("active", shade(THUMB, 0.2))])
    st.configure("Treeview", background=PANEL, fieldbackground=PANEL, foreground=TEXT, bordercolor=BG,
                 lightcolor=PANEL, darkcolor=PANEL, borderwidth=0, relief="flat")
    st.configure("Treeview.Heading", background=SELECT, foreground=GOLD, relief="flat", borderwidth=0,
                 lightcolor=SELECT, darkcolor=SELECT, bordercolor=BG, padding=(px(6), px(4)))
    st.map("Treeview.Heading", background=[("active", shade(SELECT, 0.1))], relief=[("pressed", "flat")])
    st.map("Treeview", background=[("selected", "#3a2a4f")], foreground=[("selected", GOLD)])
    return st


class NavItem(tk.Frame):
    """A sidebar entry: gold bar on the left when selected, soft highlight on hover."""

    def __init__(self, master, text, command, font, S=1.0, ipady=6, fg=TEXT):
        super().__init__(master, bg=PANEL)
        self.bar = tk.Frame(self, bg=PANEL, width=max(2, round(3 * S)))
        self.bar.pack(side="left", fill="y")
        self.btn = tk.Button(self, text=text, anchor="w", bg=PANEL, fg=fg, font=font, command=command,
                             padx=round(12 * S))
        self.btn.pack(side="left", fill="both", expand=True, ipady=round(ipady * S))
        self.selected = False

    def select(self, on: bool):
        self.selected = on
        self.bar.config(bg=GOLD if on else PANEL)
        self.btn.config(bg=SELECT if on else PANEL, fg=GOLD if on else TEXT)


def cell_tooltips(tv, F, size: int = 10, wrap_chars: int = 90):
    """Hovering a table cell whose text is cut off shows the whole text, wrapped, in a small pop-up."""
    font = tkfont.Font(font=F(size))
    tip = {"win": None, "key": None}

    def hide(*_):
        if tip["win"] is not None:
            tip["win"].destroy()
        tip["win"], tip["key"] = None, None

    def motion(e):
        row, col = tv.identify_row(e.y), tv.identify_column(e.x)
        if not row or not col or tv.identify_region(e.x, e.y) != "cell":
            hide()
            return
        if (row, col) == tip["key"]:
            return
        hide()
        tip["key"] = (row, col)
        i = int(col[1:]) - 1
        vals = tv.item(row, "values")
        text = str(vals[i]) if i < len(vals) else ""
        if not text or font.measure(text) + 14 <= tv.column(tv["columns"][i], "width"):
            return                                          # it fits: nothing to show
        w = tk.Toplevel(tv)
        w.wm_overrideredirect(True)
        tk.Label(w, text=text, bg=BG, fg=TEXT, font=F(size - 1), justify="left", anchor="w",
                 wraplength=tkfont.Font(font=F(size - 1)).measure("0") * wrap_chars, padx=8, pady=6,
                 highlightthickness=1, highlightbackground=GOLD).pack()
        w.update_idletasks()
        x, y = e.x_root + 14, e.y_root + 16
        if x + w.winfo_width() > tv.winfo_screenwidth():
            x = max(0, e.x_root - w.winfo_width() - 8)
        if y + w.winfo_height() > tv.winfo_screenheight():
            y = max(0, e.y_root - w.winfo_height() - 8)
        w.geometry(f"+{x}+{y}")
        tip["win"] = w

    tv.bind("<Motion>", motion, add="+")
    tv.bind("<Leave>", hide, add="+")
    tv.bind("<ButtonPress>", hide, add="+")
    tv.bind("<MouseWheel>", hide, add="+")
    tv.bind("<Button-4>", hide, add="+")
    tv.bind("<Button-5>", hide, add="+")


# ---------------- the web copy (phone view through the tunnel) ----------------
REMOTE = os.environ.get("DREADFOX_REMOTE") == "1"


def flow(frame, gap: int = 3, force: bool = False):
    """Web copy only (or force): the frame's packed children flow onto more lines when they don't fit across,
    instead of the right-hand ones being pushed off the screen. Left-packed widgets first, then the right-packed
    ones in the order they appear on screen."""
    if not (REMOTE or force):
        return
    kids = frame.pack_slaves()
    if not kids:
        return
    side = {k: k.pack_info().get("side", "top") for k in kids}
    order = [k for k in kids if side[k] != "right"] + [k for k in kids if side[k] == "right"][::-1]
    for k in kids:
        k.pack_forget()
    frame.pack_propagate(False)
    t = tk.Text(frame, wrap="char", bd=0, highlightthickness=0, height=1, bg=frame.cget("bg"),
                cursor="none" if REMOTE else "arrow",
                padx=0, pady=0, takefocus=0)
    t.pack(fill="both", expand=True)
    for k in order:
        t.window_create("end", window=k, padx=gap, pady=2)
        k.lift(t)                                        # created before the text widget: bring it to the front
    t.config(state="disabled")
    seen = {"w": None}

    def fit(e=None):
        w = frame.winfo_width()
        if e is not None and w == seen["w"]:
            return
        seen["w"] = w
        frame.config(height=2000)
        t.update_idletasks()
        vis = [k for k in order if k.winfo_ismapped()]
        frame.config(height=(max((k.winfo_y() + k.winfo_height() for k in vis), default=24) + 4))
    frame.bind("<Configure>", lambda e: frame.after_idle(lambda: fit(e)), add="+")
    frame.after(150, fit)


def touch(root, px=lambda v: v):
    """Web copy (phone): one-finger drag scrolls whatever list, text or page is under the finger (a tap still
    clicks); no mouse cursor is drawn; scrollbars are thicker."""
    if not REMOTE:
        return
    st = ttk.Style(root)
    st.configure("Vertical.TScrollbar", arrowsize=px(18))
    st.configure("Horizontal.TScrollbar", arrowsize=px(18))
    state = {"w": None, "y": 0, "acc": 0.0, "moved": False}

    def scrollable(w):
        while w is not None:
            if isinstance(w, (tk.Entry, ttk.Entry, ttk.Combobox, ttk.Scrollbar, tk.Scrollbar, tk.Scale)):
                return None                              # typing / choosing / dragging a bar: not a scroll
            if isinstance(w, (tk.Text, tk.Listbox, ttk.Treeview)):
                return w
            if isinstance(w, tk.Canvas) and str(w.cget("scrollregion")).strip():
                y0, y1 = w.yview()
                if y1 - y0 < 0.999:                      # only when there is more to see
                    return w
            w = getattr(w, "master", None)
        return None

    def unit_px(w):
        if isinstance(w, ttk.Treeview):
            return int(float(ttk.Style(w).lookup("Treeview", "rowheight") or 20))
        try:
            return tkfont.Font(font=w.cget("font")).metrics("linespace")
        except tk.TclError:
            return 20

    def press(e):
        state.update(w=scrollable(e.widget), y=e.y_root, acc=0.0, moved=False)

    def drag(e):
        w = state["w"]
        if w is None:
            return
        dy = e.y_root - state["y"]
        state["y"] = e.y_root
        if not state["moved"] and abs(dy) < 4:
            return
        state["moved"] = True
        try:
            if isinstance(w, tk.Canvas):
                x0, y0, x1, y1 = (float(v) for v in str(w.cget("scrollregion")).split())
                w.yview_moveto(max(0.0, w.yview()[0] - dy / max(1.0, y1 - y0)))
            else:
                state["acc"] += dy
                u = unit_px(w)
                n = int(state["acc"] / u)
                if n:
                    w.yview_scroll(-n, "units")
                    state["acc"] -= n * u
        except tk.TclError:
            pass
        return "break" if isinstance(w, tk.Text) else None   # no text selection while scrolling

    root.option_add("*Cursor", "none")
    root.config(cursor="none")
    root.bind_all("<ButtonPress-1>", press, add="+")
    root.bind_all("<B1-Motion>", drag, add="+")

