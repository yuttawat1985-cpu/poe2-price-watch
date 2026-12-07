#!/usr/bin/env python3
"""Refresh the static site's item / mod / currency data from trade2.

Runs in GitHub Actions once a day (or by hand). Writes only docs/data/*.json.
"""
import json
import pathlib
import sys

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import app  # noqa: E402

DATA = HERE / "docs" / "data"
DATA.mkdir(parents=True, exist_ok=True)

app.ITEMS_FILE = str(DATA / "items.json")
app.STATS_FILE = str(DATA / "stats.json")

app.refresh_items(force=True)
app.refresh_stats(force=True)

(DATA / "currencies.json").write_text(
    json.dumps(app.CURRENCIES, ensure_ascii=False), encoding="utf-8")
(DATA / "th_mod_hints.json").write_text(
    json.dumps(app.TH_MOD_HINTS, ensure_ascii=False), encoding="utf-8")

items = json.loads((DATA / "items.json").read_text(encoding="utf-8"))
stats = json.loads((DATA / "stats.json").read_text(encoding="utf-8"))
print("items:", len(items.get("entries") or []),
      "categories:", len(items.get("categories") or []),
      "mods:", len(stats.get("entries") or []))
