"""Enchanted items: the Fox's tool for his strategies-as-items (same commands as dreadfox.gadgets).

  .venv/bin/python -m dreadfox.items list [candidate|live|deployed] | show GID | champions
  .venv/bin/python -m dreadfox.items deploy|recall|save|scrap GID SYM "why"
  .venv/bin/python -m dreadfox.items status        the enchanted items at work (open trades, today's orders)
  .venv/bin/python -m dreadfox.items takeover GID SYM "why"   recall the item from the ticker AND hand its open
                                                    trade to the Fox (he manages those shares himself)
  .venv/bin/python -m dreadfox.items release GID SYM "why"    only hand its open trade to the Fox
"""
import sys

from dreadfox import gadget_exec, gadgets


def main(argv):
    if argv[:1] == ["status"]:
        print(gadget_exec.status_md())
        return 0
    if argv[:1] in (["takeover"], ["release"]) and len(argv) >= 3:
        import os
        by = "fox" if os.environ.get("DREADFOX_WORKSHOP_SOURCE") == "fox" else "user"
        why = " ".join(argv[3:])
        if argv[0] == "takeover":
            print(gadget_exec.takeover(argv[1], argv[2], why, by))
        else:
            tr = gadget_exec.release(argv[1], argv[2], why, by)
            print(f"released {tr['qty']:g} shares to the Fox" if tr else "no open trade to release")
        return 0
    return gadgets.main(argv)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
