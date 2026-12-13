"""Rerun every combination on a shorter window (default 22 Jun – 11 Dec 2026, the window of docs/NIFTY_rule_combinations_6m.xlsx).
Usage: .venv/bin/python research/s05/window.py 2026-06-22  → data/research/s05/combos_<date>.pkl"""
import pickle, sys, time
from datetime import date
from multiprocessing import get_context
sys.path.insert(0, ".")
import research.s05.combos as C

START = date.fromisoformat(sys.argv[1] if len(sys.argv) > 1 else "2026-06-22")
_load = C.load


def load():
    days, out, packs = _load()
    return [d for d in days if d["date"] >= START], out, packs


C.load = load

if __name__ == "__main__":
    t0 = time.time()
    with get_context("fork").Pool(8, initializer=C.init) as pool:
        allr = [r for part in pool.imap_unordered(C.run_fam, range(1, 64)) for r in part]
    pickle.dump(allr, open(f"{C.D}combos_{START}.pkl", "wb"))
    print("saved", len(allr), f"{time.time() - t0:.0f}s")
