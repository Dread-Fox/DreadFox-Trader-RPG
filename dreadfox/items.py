"""Enchanted items: the Fox's tool for his strategies-as-items (same commands as dreadfox.gadgets).

  .venv/bin/python -m dreadfox.items list [candidate|live|deployed] | show GID | champions
  .venv/bin/python -m dreadfox.items deploy|recall|save|scrap GID SYM "why"
  .venv/bin/python -m dreadfox.items status        the enchanted items at work (open trades, today's orders)
"""
import sys

from dreadfox import gadget_exec, gadgets


def main(argv):
    if argv[:1] == ["status"]:
        print(gadget_exec.status_md())
        return 0
    return gadgets.main(argv)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
