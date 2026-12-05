#!/usr/bin/env python3
"""PoE2 Price Watch - price alerts for the official Path of Exile 2 trade site.

The app keeps a list of watched items, polls the official trade2 API on a
per-watch interval, stores a price history and raises a Windows toast / ntfy
push when a listing is at or below the wanted price.
"""

import hashlib
import json
import math
import os
import re
import statistics
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from collections import deque
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

BASE = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.path.join(BASE, "data")
ICON_DIR = os.path.join(DATA_DIR, "icons")
STATE_FILE = os.path.join(DATA_DIR, "state.json")
ITEMS_FILE = os.path.join(DATA_DIR, "items.json")
STATS_FILE = os.path.join(DATA_DIR, "stats.json")
PUBLIC_URL_FILE = os.path.join(DATA_DIR, "public_url.txt")
CONFIG_FILE = os.path.join(BASE, "config.json")
TOAST_PS1 = os.path.join(BASE, "toast.ps1")
INDEX_FILE = os.path.join(BASE, "index.html")

# Optional shared storage (Render Key Value or any Redis) so the watch list
# survives restarts and spin-downs on hosts without a persistent disk.
REDIS_URL = (os.environ.get("REDIS_URL") or "").strip()
REDIS_KEYS = {STATE_FILE: "poe2pw:state", CONFIG_FILE: "poe2pw:config"}
_redis_client = None


def _redis():
    global _redis_client
    if _redis_client is not None:
        return _redis_client or None
    if not REDIS_URL:
        _redis_client = False
        return None
    try:
        import redis
        client = redis.Redis.from_url(REDIS_URL, decode_responses=True, socket_timeout=5)
        client.ping()
        _redis_client = client
    except Exception:
        _redis_client = False
    return _redis_client or None


SITE = "https://www.pathofexile.com"
USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0 Safari/537.36"
)

DEFAULT_CONFIG = {
    "port": 8766,
    "host": "0.0.0.0",
    "toast": True,
    "ntfy_topic": "",
    "league": "Forbidden Rites",
    "default_interval": 15,
    "max_age_hours": 168,
    "max_listings": 10,
}

DEFAULT_STATE = {
    "watches": [],
    "alerts": [],
    "history": {},
    "rates": {},
    "rates_at": None,
    "rates_auto": True,
    "leagues": [],
    "leagues_at": None,
    "seeded": False,
}

# Category labels from /api/trade2/data/items, with Thai names.
CATEGORY_TH = {
    "currency": "สกุลเงิน",
    "weapon": "อาวุธ",
    "armour": "เกราะ",
    "accessory": "เครื่องประดับ",
    "jewel": "จิวเวล",
    "flask": "ฟลาสก์ / ชาร์ม",
    "gem": "เจมสกิล",
    "map": "แผนที่ / Waystone",
    "sanctum": "แซงตัม",
    "wombgift": "Wombgift",
}

# Mod (stat) groups from /api/trade2/data/stats, with Thai labels.
STAT_GROUP_TH = {
    "pseudo": "Pseudo (รวม)",
    "explicit": "Explicit",
    "implicit": "Implicit",
    "fractured": "Fractured",
    "crafted": "Crafted",
    "enchant": "Enchant",
    "rune": "Augment (รูน)",
    "desecrated": "Desecrated",
    "sanctum": "Sanctum",
    "skill": "Skill",
}

# Thai search words mapped to English words that appear in mod text.
TH_MOD_HINTS = {
    "ชีวิต": ["life"], "เลือด": ["life"], "พลังชีวิต": ["life"],
    "มานา": ["mana"], "พลังมานา": ["mana"],
    "เกราะพลังงาน": ["energy shield"], "โล่พลังงาน": ["energy shield"],
    "ต้านทาน": ["resistance"], "ต้าน": ["resistance"],
    "ไฟ": ["fire"], "น้ำแข็ง": ["cold"], "เย็น": ["cold"],
    "สายฟ้า": ["lightning"], "เคออส": ["chaos"], "ธาตุ": ["elemental"],
    "ความเร็ว": ["speed"], "เคลื่อนที่": ["movement speed"],
    "โจมตี": ["attack"], "เวท": ["spell"], "คริ": ["critical"],
    "โอกาสคริ": ["critical"], "ความเสียหาย": ["damage"],
    "เกราะ": ["armour", "armor"], "โล่": ["shield"], "หลบ": ["evasion"],
    "คุณสมบัติ": ["attribute"], "ทักษะ": ["skill"],
    "ไฟไหม้": ["ignite"], "แช่แข็ง": ["freeze"], "ช็อก": ["shock"],
    "พิษ": ["poison"], "เลือดออก": ["bleeding"], "เจาะเกราะ": ["armour break"],
    "ทั้งหมด": ["all"], "ว่าง": ["empty"], "จำนวน": ["number"],
}

CURRENCIES = [
    {"id": "exalted", "name": "Exalted Orb", "th": "เอ็กซอลเทด ออร์บ"},
    {"id": "divine", "name": "Divine Orb", "th": "ดิไวน์ ออร์บ"},
    {"id": "chaos", "name": "Chaos Orb", "th": "เคออส ออร์บ"},
    {"id": "mirror", "name": "Mirror of Kalandra", "th": "มิเรอร์ ออฟ คาแลนดรา"},
    {"id": "alch", "name": "Orb of Alchemy", "th": "ออร์บ ออฟ อัลเคมี"},
    {"id": "vaal", "name": "Vaal Orb", "th": "วาอัล ออร์บ"},
    {"id": "regal", "name": "Regal Orb", "th": "รีกัล ออร์บ"},
    {"id": "annul", "name": "Orb of Annulment", "th": "ออร์บ ออฟ แอนนัลเมนต์"},
    {"id": "gcp", "name": "Gemcutter's Prism", "th": "เจมคัตเตอร์ส ปริซึม"},
    {"id": "artificer", "name": "Artificer's Orb", "th": "อาร์ติฟิเซอร์ส ออร์บ"},
    {"id": "chance", "name": "Orb of Chance", "th": "ออร์บ ออฟ แชนซ์"},
    {"id": "transmute", "name": "Orb of Transmutation", "th": "ออร์บ ออฟ ทรานสมิวเทชัน"},
    {"id": "augment", "name": "Orb of Augmentation", "th": "ออร์บ ออฟ ออกเมนเทชัน"},
]

HEADERS = {
    "User-Agent": USER_AGENT,
    "Accept": "application/json",
    "Accept-Language": "en-US,en;q=0.9",
}

jlock = threading.RLock()
config = {**DEFAULT_CONFIG}
state = json.loads(json.dumps(DEFAULT_STATE))
items_db = {"fetched_at": None, "categories": [], "entries": []}
stats_db = {"fetched_at": None, "groups": [], "entries": []}

runtime = {
    "last_error": None,
    "last_call": None,
    "rate_wait_until": 0.0,
    "notify_test": None,
    "started": time.time(),
}


# ---------------------------------------------------------------- storage

def load_json(path, default):
    redis_store = _redis()
    if redis_store is not None and path in REDIS_KEYS:
        try:
            raw = redis_store.get(REDIS_KEYS[path])
            if raw:
                return json.loads(raw)
        except Exception:
            pass
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return json.loads(json.dumps(default))


def save_json(path, obj):
    redis_store = _redis()
    if redis_store is not None and path in REDIS_KEYS:
        try:
            redis_store.set(REDIS_KEYS[path], json.dumps(obj, ensure_ascii=False))
            return
        except Exception:
            pass
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=1)
    os.replace(tmp, path)


def read_public_url():
    """Public HTTPS link written by the tunnel supervisor, if it is running."""
    try:
        with open(PUBLIC_URL_FILE, encoding="utf-8-sig") as f:
            url = f.read().strip()
        return url or None
    except Exception:
        return None


def load():
    global config, state, items_db, stats_db
    config = {**DEFAULT_CONFIG, **load_json(CONFIG_FILE, {})}
    state = {**json.loads(json.dumps(DEFAULT_STATE)), **load_json(STATE_FILE, {})}
    items_db = load_json(ITEMS_FILE, items_db)
    stats_db = load_json(STATS_FILE, stats_db)
    for w in state["watches"]:
        w.setdefault("alerted", [])
        w.setdefault("filters", {})
        w.setdefault("mods", [])
        w.setdefault("history_cur", None)
    os.makedirs(ICON_DIR, exist_ok=True)


def now_utc():
    return datetime.now(timezone.utc)


def iso_now():
    return now_utc().isoformat(timespec="seconds")


def parse_iso(value):
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None


# ---------------------------------------------------------------- API layer

class RateLimiter:
    """Matches the trade API IP limits: 5/10s, 15/60s, 30/300s, 600/6h."""

    WINDOWS = ((10, 5), (60, 15), (300, 30), (21600, 600))

    def __init__(self):
        self.calls = deque(maxlen=2000)
        self.lock = threading.Lock()
        self.gap = 3.0

    def wait(self):
        while True:
            with self.lock:
                now = time.time()
                while self.calls and now - self.calls[0] > 21600:
                    self.calls.popleft()
                pause = 0.0
                if self.calls:
                    pause = max(pause, self.gap - (now - self.calls[-1]))
                for span, limit in self.WINDOWS:
                    inside = [t for t in self.calls if now - t <= span]
                    if len(inside) >= limit:
                        pause = max(pause, span - (now - inside[0]) + 0.4)
                if pause <= 0:
                    self.calls.append(now)
                    runtime["last_call"] = iso_now()
                    return
                runtime["rate_wait_until"] = now + pause
            time.sleep(min(pause, 5.0))


limiter = RateLimiter()


def api_request(url, payload=None, timeout=30):
    data = None
    headers = dict(HEADERS)
    if payload is not None:
        data = json.dumps(payload).encode("utf-8")
        headers["Content-Type"] = "application/json"
    headers["Referer"] = SITE + "/trade2/search/poe2/Standard"
    headers["Origin"] = SITE
    last_exc = None
    for attempt in range(4):
        limiter.wait()
        try:
            req = urllib.request.Request(url, data=data, headers=headers,
                                         method="POST" if data else "GET")
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return json.loads(resp.read().decode("utf-8", "replace"))
        except urllib.error.HTTPError as exc:
            last_exc = exc
            retry = 15.0
            try:
                retry = float(exc.headers.get("Retry-After") or 15)
            except (TypeError, ValueError):
                pass
            if exc.code == 429 and attempt < 3:
                runtime["last_error"] = f"ถูกจำกัดการเรียก API รอ {int(retry)} วินาที"
                runtime["rate_wait_until"] = time.time() + retry
                time.sleep(min(retry, 300))
                continue
            body = ""
            try:
                body = exc.read()[:300].decode("utf-8", "replace")
            except Exception:
                pass
            raise RuntimeError(f"trade API {exc.code}: {body}") from exc
        except Exception as exc:  # network
            last_exc = exc
            if attempt < 3:
                time.sleep(2 + attempt * 3)
                continue
            raise
    raise RuntimeError(str(last_exc))


def league_url(league):
    return SITE + "/api/trade2/search/poe2/" + urllib.parse.quote(league, safe="")


def refresh_leagues():
    try:
        data = api_request(SITE + "/api/trade2/data/leagues")
        leagues = [x["id"] for x in data.get("result", [])]
        if leagues:
            with jlock:
                state["leagues"] = leagues
                state["leagues_at"] = iso_now()
                save_json(STATE_FILE, state)
    except Exception as exc:
        runtime["last_error"] = f"โหลดรายชื่อลีกไม่สำเร็จ: {exc}"


def refresh_items(force=False):
    global items_db
    old_at = parse_iso(items_db.get("fetched_at"))
    fresh = old_at and (now_utc() - old_at).total_seconds() < 86400
    if fresh and not force and items_db.get("entries"):
        return
    data = api_request(SITE + "/api/trade2/data/items", timeout=60)
    entries = []
    cats = []
    seen = set()
    for cat in data.get("result", []):
        cats.append({"id": cat["id"], "label": cat.get("label") or cat["id"],
                     "th": CATEGORY_TH.get(cat["id"], cat.get("label") or cat["id"]),
                     "count": len(cat.get("entries", []))})
        for ent in cat.get("entries", []):
            typ = ent.get("type") or ent.get("text") or ""
            name = ent.get("name") or ""
            label = ent.get("text") or ((name + " " + typ).strip() if name else typ)
            key = (cat["id"], typ, name)
            if (not typ or key in seen or "[DNT]" in (label + typ + name)
                    or "not visible to players" in label.lower()):
                continue
            seen.add(key)
            entries.append({
                "cat": cat["id"], "type": typ, "name": name,
                "label": label, "unique": bool((ent.get("flags") or {}).get("unique")),
            })
    entries.sort(key=lambda e: e["label"].lower())
    items_db = {"fetched_at": iso_now(), "categories": cats, "entries": entries}
    save_json(ITEMS_FILE, items_db)


def refresh_stats(force=False):
    """Download the trade site's mod list so watches can filter by modifier."""
    global stats_db
    old_at = parse_iso(stats_db.get("fetched_at"))
    fresh = old_at and (now_utc() - old_at).total_seconds() < 86400
    if fresh and not force and stats_db.get("entries"):
        return
    data = api_request(SITE + "/api/trade2/data/stats", timeout=90)
    groups = []
    entries = []
    for grp in data.get("result") or []:
        gid = grp.get("id") or ""
        label = grp.get("label") or gid
        ents = grp.get("entries") or []
        groups.append({"id": gid, "label": label,
                       "th": STAT_GROUP_TH.get(gid, label), "count": len(ents)})
        for ent in ents:
            eid = ent.get("id") or ""
            text = ent.get("text") or ""
            if not eid or not text:
                continue
            entries.append({"id": eid, "text": text, "group": gid})
    if not entries:
        raise RuntimeError("รายการ mod ว่าง")
    stats_db = {"fetched_at": iso_now(), "groups": groups, "entries": entries}
    save_json(STATS_FILE, stats_db)


def search_stats(q, group="", limit=60):
    """Search cached mods; Thai words are translated to English keywords."""
    q = (q or "").strip().lower()
    tokens = []
    if q:
        tokens.append(q)
        for th, words in TH_MOD_HINTS.items():
            if th in q:
                tokens.extend(words)
    rows = []
    for ent in stats_db.get("entries") or []:
        if group and ent["group"] != group:
            continue
        text = ent["text"].lower()
        if tokens and not any(tok in text for tok in tokens):
            continue
        rows.append(ent)

    if q:
        def score(ent):
            text = ent["text"].lower()
            matched = sum(1 for tok in tokens if tok in text)
            numeric = 0 if text.startswith(("+#", "#%", "#", "+")) else 1
            negative = 1 if re.search(r"\b(less|reduced)\b", text) else 0
            pos = text.find(q) if q else 999
            if pos < 0:
                pos = 999
            return (-matched, numeric, negative, len(ent["text"]), pos, text)
        rows.sort(key=score)
    try:
        limit = max(1, min(200, int(limit)))
    except (TypeError, ValueError):
        limit = 60
    return rows[:limit]


def refresh_rates(force=False):
    """Read reference exchange rates from poe2db's economy panel.

    Rates are expressed in Exalted Orbs per unit, which is the app's base.
    """
    with jlock:
        old_at = parse_iso(state.get("rates_at"))
        if not force and state.get("rates_auto") is False:
            return
        if (not force and old_at and
                (now_utc() - old_at).total_seconds() < 6 * 3600):
            return
    url = "https://poe2db.tw/us/Divine_Orb"
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            page = resp.read().decode("utf-8", "replace")
    except Exception as exc:
        runtime["last_error"] = f"ดึงอัตราแลกเปลี่ยนไม่สำเร็จ: {exc}"
        return
    seg = page
    idx = seg.find("Economy")
    if idx >= 0:
        seg = seg[idx:idx + 6000]
    text = re.sub(r"<[^>]+>", " ", seg)
    text = re.sub(r"\s+", " ", text)
    pairs = re.findall(
        r"([\d][\d.,]*)\s+([A-Za-z][A-Za-z' \-]{1,28}?Orb)\s+1\s+Divine Orb", text)
    vals = {}
    for raw, name in pairs:
        try:
            val = float(raw.replace(",", ""))
        except ValueError:
            continue
        cid = next((c["id"] for c in CURRENCIES if c["name"].lower() == name.strip().lower()), None)
        if cid and val > 0:
            vals[cid] = val
    if "exalted" not in vals:
        return
    divine_in_ex = vals["exalted"]
    rates = {"exalted": 1.0, "divine": divine_in_ex}
    if vals.get("chaos"):
        rates["chaos"] = round(divine_in_ex / vals["chaos"], 4)
    with jlock:
        state["rates"] = rates
        state["rates_at"] = iso_now()
        state["rates_auto"] = True
        save_json(STATE_FILE, state)


def fetch_image(url):
    """Download an item icon once and serve it from disk."""
    if not url or not url.startswith("https://web.poecdn.com/"):
        return None, None
    name = hashlib.sha1(url.encode()).hexdigest() + ".png"
    path = os.path.join(ICON_DIR, name)
    if os.path.exists(path):
        try:
            with open(path, "rb") as f:
                return f.read(), "image/png"
        except OSError:
            return None, None
    try:
        req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
        with urllib.request.urlopen(req, timeout=20) as resp:
            data = resp.read()
        with open(path, "wb") as f:
            f.write(data)
        return data, "image/png"
    except Exception:
        return None, None


# ---------------------------------------------------------------- trade search

def mod_filters(mods):
    """Turn saved mods into trade2 stat filters (ids come from the stats API)."""
    out = []
    for mod in mods or []:
        if not isinstance(mod, dict):
            continue
        mid = str(mod.get("id") or "")
        if not re.match(r"^[a-z]+\.[A-Za-z0-9_]+$", mid):
            continue
        entry = {"id": mid, "disabled": False}
        value = {}
        for key in ("min", "max"):
            raw = mod.get(key)
            if raw in (None, ""):
                continue
            try:
                value[key] = float(raw)
            except (TypeError, ValueError):
                continue
        if value:
            entry["value"] = value
        out.append(entry)
        if len(out) >= 12:
            break
    return out


def build_query(watch):
    q = {"status": {"option": "online"}}
    if watch.get("name"):
        q["name"] = watch["name"]
    if watch.get("type"):
        q["type"] = watch["type"]
    filters = {}
    flt = watch.get("filters") or {}
    rarity = (flt.get("rarity") or "").strip()
    if rarity:
        filters.setdefault("type_filters", {"filters": {}})["filters"]["rarity"] = {"option": rarity}
    misc = {}
    for key in ("ilvl_min", "ilvl_max", "quality_min"):
        val = flt.get(key)
        if val not in (None, ""):
            try:
                num = int(val)
            except (TypeError, ValueError):
                continue
            misc["ilvl" if key.startswith("ilvl") else "quality"] = misc.get(
                "ilvl" if key.startswith("ilvl") else "quality", {})
            misc["ilvl" if key.startswith("ilvl") else "quality"]["min" if key != "ilvl_max" else "max"] = num
    corrupted = (flt.get("corrupted") or "").strip()
    if corrupted in ("true", "false"):
        misc["corrupted"] = {"option": corrupted}
    if misc:
        filters["misc_filters"] = {"filters": misc}
    if filters:
        q["filters"] = filters
    mods = mod_filters(watch.get("mods"))
    if mods:
        mode = watch.get("mod_mode") or "and"
        if mode == "count":
            try:
                need = max(1, min(len(mods), int(watch.get("mod_min") or 1)))
            except (TypeError, ValueError):
                need = 1
            q["stats"] = [{"type": "count", "value": {"min": need}, "filters": mods}]
        else:
            q["stats"] = [{"type": "and", "filters": mods}]
    return {"query": q, "sort": {"price": "asc"}}


def search_listings(watch):
    league = watch.get("league") or config.get("league")
    body = build_query(watch)
    res = api_request(league_url(league), body)
    ids = [x for x in (res.get("result") or []) if x]
    if not ids:
        return [], res.get("id")
    take = max(1, min(10, int(config.get("max_listings") or 10)))
    ids = ids[:take]
    fetch_url = (SITE + "/api/trade2/fetch/" + ",".join(ids) +
                 "?query=" + urllib.parse.quote(res.get("id") or ""))
    data = api_request(fetch_url)
    rows = []
    for row in data.get("result") or []:
        if not row:
            continue
        listing = row.get("listing") or {}
        item = row.get("item") or {}
        price = listing.get("price") or {}
        amount = price.get("amount")
        if amount is None:
            continue
        rows.append({
            "id": row.get("id") or "",
            "name": item.get("name") or "",
            "type_line": item.get("typeLine") or "",
            "icon": item.get("icon") or "",
            "price": float(amount),
            "currency": price.get("currency") or "",
            "account": (listing.get("account") or {}).get("name") or "",
            "character": (listing.get("account") or {}).get("lastCharacterName") or "",
            "whisper": listing.get("whisper") or "",
            "indexed": listing.get("indexed") or "",
            "item_id": item.get("id") or row.get("id") or "",
        })
    return rows, res.get("id")


def converted(amount, cur, target, rates):
    if not cur:
        return None
    if cur == target:
        return float(amount)
    try:
        a = float(rates.get(cur, 0))
        b = float(rates.get(target, 0))
    except (TypeError, ValueError):
        return None
    if a <= 0 or b <= 0:
        return None
    return float(amount) * a / b


def age_hours(indexed):
    dt = parse_iso(indexed)
    if not dt:
        return None
    return (now_utc() - dt).total_seconds() / 3600.0


def watch_label(watch):
    return watch.get("label") or watch.get("name") or watch.get("type") or "ไอเทม"


def check_watch(watch, notify=True):
    """Run one trade search for a watch and update history / alerts."""
    wid = watch["id"]
    target_cur = watch.get("currency") or "exalted"
    target = float(watch.get("target") or 0)
    with jlock:
        rates = dict(state.get("rates") or {})
    rows, search_id = search_listings(watch)
    league = watch.get("league") or config.get("league")
    search_url = (SITE + "/trade2/search/poe2/" + urllib.parse.quote(league, safe="") +
                  "/" + (search_id or ""))
    max_age = float(config.get("max_age_hours") or 72)
    fresh_rows = []
    for row in rows:
        hrs = age_hours(row["indexed"])
        if hrs is not None and hrs > max_age:
            continue
        row["value"] = converted(row["price"], row["currency"], target_cur, rates)
        fresh_rows.append(row)

    icon_hint = next((r["icon"] for r in fresh_rows if r.get("icon")), "")
    priced = [r for r in fresh_rows if r["value"] is not None]
    now = iso_now()
    point = None
    if priced:
        values = [r["value"] for r in priced]
        best = min(priced, key=lambda r: r["value"])
        point = {
            "t": now,
            "min": round(min(values), 4),
            "med": round(statistics.median(values), 4),
            "count": len(priced),
            "cur": target_cur,
            "url": search_url,
            "icon": best.get("icon") or "",
        }

    hits = [r for r in priced if target > 0 and r["value"] <= target + 1e-9]
    hits.sort(key=lambda r: r["value"])
    new_alerts = []
    with jlock:
        seen = set(watch.get("alerted") or [])
        grouped = set()
        for row in hits:
            key = row["id"] or row["item_id"]
            if not key or key in seen:
                continue
            group = (row["account"], round(row["value"], 3))
            if group in grouped:
                continue
            grouped.add(group)
            seen.add(key)
            alert = {
                "id": hashlib.sha1((wid + key + now).encode()).hexdigest()[:16],
                "watch_id": wid,
                "watch_label": watch_label(watch),
                "item_name": (row["name"] + " " + row["type_line"]).strip() or row["type_line"],
                "icon": row["icon"],
                "value": round(row["value"], 4),
                "price": row["price"],
                "currency": row["currency"],
                "target": target,
                "target_currency": target_cur,
                "account": row["account"],
                "character": row["character"],
                "whisper": row["whisper"],
                "search_url": search_url,
                "indexed": row["indexed"],
                "created": now,
                "read": False,
            }
            new_alerts.append(alert)
            state["alerts"].insert(0, alert)
            watch["alerted"] = list(seen)[-400:]
            if len(new_alerts) >= 3:
                break
        state["alerts"] = state["alerts"][:500]
        if point:
            hist = state["history"].setdefault(wid, [])
            hist.append(point)
            cutoff = now_utc().timestamp() - 30 * 86400
            hist[:] = [p for p in hist
                       if (parse_iso(p.get("t")) or now_utc()).timestamp() > cutoff][-2000:]
            if icon_hint and not watch.get("icon"):
                watch["icon"] = icon_hint
        watch["last_check"] = now
        watch["last_status"] = (
            f"พบ {len(fresh_rows)} รายการ" +
            (f" • ถูกกว่าเป้า {len(hits)}" if hits else "")
        )
        watch["last_error"] = None
        watch["cheapest"] = (point and {
            "value": point["min"],
            "currency": target_cur,
            "url": search_url,
        }) or None
        watch["check_count"] = int(watch.get("check_count") or 0) + 1
        save_json(STATE_FILE, state)

    runtime["last_error"] = None
    if new_alerts and notify:
        notify_alerts(watch, new_alerts, search_url)
    return {"ok": True, "found": len(fresh_rows), "hits": len(new_alerts),
            "history_point": point, "search_url": search_url}


# ---------------------------------------------------------------- notifications

def toast(title, body, url=""):
    if not config.get("toast", True) or os.name != "nt":
        return False
    cmd = ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass",
           "-File", TOAST_PS1, "-Title", title, "-Body", body, "-Url", url or ""]
    try:
        subprocess.run(cmd, timeout=40, capture_output=True,
                       creationflags=0x08000000)
        return True
    except (OSError, subprocess.SubprocessError):
        return False


def ntfy_push(title, message, url=""):
    topic = (config.get("ntfy_topic") or "").strip()
    if not topic:
        return None
    payload = json.dumps({
        "topic": topic,
        "title": title[:150],
        "message": message[:400],
        "click": url or "",
        "tags": ["moneybag"],
    }).encode("utf-8")
    req = urllib.request.Request("https://ntfy.sh/", data=payload,
                                 headers={"Content-Type": "application/json",
                                          "User-Agent": USER_AGENT}, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            return resp.status
    except Exception:
        return None


def notify_alerts(watch, alerts, url):
    first = alerts[0]
    body = (f"{first['item_name']} • {fmt_amount(first['value'])} {cur_th(first['target_currency'])}"
            f" (เป้า ≤ {fmt_amount(first['target'])})\nผู้ขาย {first['account'] or '-'}")
    title = f"พบของถูก! {watch_label(watch)}"
    toast(title, body, url)
    ntfy_push(title, body.replace("\n", " • "), url)


def fmt_amount(value):
    try:
        value = float(value)
    except (TypeError, ValueError):
        return "-"
    if value >= 100:
        return f"{value:,.0f}"
    if value >= 10:
        return f"{value:,.1f}".rstrip("0").rstrip(".")
    return f"{value:,.2f}".rstrip("0").rstrip(".")


def cur_th(cid):
    for c in CURRENCIES:
        if c["id"] == cid:
            return c["th"].split()[0]
    return cid


# ---------------------------------------------------------------- background

stop_event = threading.Event()


def poller():
    while not stop_event.is_set():
        try:
            due = []
            now = now_utc()
            with jlock:
                for w in state["watches"]:
                    if not w.get("enabled", True):
                        continue
                    last = parse_iso(w.get("last_check"))
                    interval = max(5, int(w.get("interval_min") or config.get("default_interval") or 15))
                    if last is None or (now - last).total_seconds() >= interval * 60:
                        due.append((last or datetime.min.replace(tzinfo=timezone.utc), w))
            due.sort(key=lambda x: x[0])
            if due:
                check_watch(due[0][1])
            else:
                refresh_rates()
        except Exception as exc:
            runtime["last_error"] = f"{type(exc).__name__}: {exc}"
        stop_event.wait(4)


def boot_refresh():
    try:
        refresh_leagues()
    except Exception:
        pass
    try:
        refresh_items()
    except Exception:
        pass
    try:
        refresh_stats()
    except Exception:
        pass
    try:
        refresh_rates()
    except Exception:
        pass


# ---------------------------------------------------------------- HTTP server

STATIC = {
    "/manifest.webmanifest": ("manifest.webmanifest", "application/manifest+json; charset=utf-8"),
    "/bg.jpg": ("bg.jpg", "image/jpeg"),
    "/bg-mobile.jpg": ("bg-mobile.jpg", "image/jpeg"),
    "/icons/icon-192.png": ("icons/icon-192.png", "image/png"),
    "/icons/icon-512.png": ("icons/icon-512.png", "image/png"),
    "/icons/maskable-512.png": ("icons/maskable-512.png", "image/png"),
    "/sw.js": ("sw.js", "application/javascript; charset=utf-8"),
    "/favicon.ico": ("icons/icon-192.png", "image/png"),
}


def public_watch(w):
    last = parse_iso(w.get("last_check"))
    interval = max(5, int(w.get("interval_min") or config.get("default_interval") or 15))
    next_at = None
    if last:
        next_at = (last.timestamp() + interval * 60)
    return {
        "id": w["id"], "label": watch_label(w),
        "category": w.get("category"), "type": w.get("type"), "name": w.get("name"),
        "target": w.get("target"), "currency": w.get("currency"),
        "league": w.get("league"), "interval_min": interval,
        "enabled": bool(w.get("enabled", True)),
        "filters": w.get("filters") or {},
        "mods": w.get("mods") or [],
        "mod_mode": w.get("mod_mode") or "and",
        "mod_min": w.get("mod_min") or 1,
        "icon": w.get("icon") or "",
        "last_check": w.get("last_check"),
        "last_status": w.get("last_status"),
        "last_error": w.get("last_error"),
        "cheapest": w.get("cheapest"),
        "check_count": w.get("check_count") or 0,
        "next_check": next_at,
        "created": w.get("created"),
    }


class Handler(BaseHTTPRequestHandler):
    server_version = "PoE2PriceWatch/1.0"

    def log_message(self, *args):
        pass

    def _json(self, obj, status=200):
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _read_body(self):
        try:
            length = int(self.headers.get("Content-Length") or 0)
            if length <= 0 or length > 2_000_000:
                return {}
            return json.loads(self.rfile.read(length).decode("utf-8"))
        except (ValueError, OSError):
            return {}

    def _file(self, path, ctype, cache="no-store"):
        try:
            with open(path, "rb") as f:
                body = f.read()
        except OSError:
            self._json({"error": "not found"}, 404)
            return
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", cache)
        self.end_headers()
        self.wfile.write(body)

    # -------------------------------------------------- GET
    def do_GET(self):
        path, _, query = self.path.partition("?")
        qs = urllib.parse.parse_qs(query)
        if path in ("/", "/index.html"):
            self._file(INDEX_FILE, "text/html; charset=utf-8")
            return
        if path in STATIC:
            rel, ctype = STATIC[path]
            self._file(os.path.join(BASE, rel), ctype, "public, max-age=86400")
            return
        if path == "/icon":
            url = (qs.get("u") or [""])[0]
            data, ctype = fetch_image(url)
            if not data:
                self._json({"error": "no icon"}, 404)
                return
            self.send_response(200)
            self.send_header("Content-Type", ctype or "image/png")
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "public, max-age=604800")
            self.end_headers()
            self.wfile.write(data)
            return
        if path == "/api/state":
            with jlock:
                self._json({
                    "watches": [public_watch(w) for w in state["watches"]],
                    "alerts": state["alerts"][:200],
                    "unread": sum(1 for a in state["alerts"] if not a.get("read")),
                    "history_index": {k: {"points": len(v), "last": (v[-1] if v else None)}
                                      for k, v in state["history"].items()},
                    "spark": {k: v[-24:] for k, v in state["history"].items()},
                    "settings": {
                        "league": config.get("league"),
                        "default_interval": config.get("default_interval"),
                        "max_age_hours": config.get("max_age_hours"),
                        "toast": config.get("toast"),
                        "ntfy_topic": config.get("ntfy_topic"),
                        "port": config.get("port"),
                    },
                    "rates": state.get("rates") or {},
                    "rates_at": state.get("rates_at"),
                    "rates_auto": state.get("rates_auto") is not False,
                    "currencies": CURRENCIES,
                    "leagues": state.get("leagues") or [config.get("league")],
                    "categories": items_db.get("categories") or [],
                    "items_at": items_db.get("fetched_at"),
                    "mod_groups": stats_db.get("groups") or [],
                    "mods_at": stats_db.get("fetched_at"),
                    "mod_count": len(stats_db.get("entries") or []),
                    "errors": runtime.get("last_error"),
                    "last_call": runtime.get("last_call"),
                    "rate_wait_until": runtime.get("rate_wait_until"),
                    "server_time": iso_now(),
                    "public_url": read_public_url(),
                })
            return
        if path == "/api/items":
            q = ((qs.get("q") or [""])[0] or "").strip().lower()
            cat = (qs.get("cat") or [""])[0]
            limit = 80
            rows = []
            for e in items_db.get("entries") or []:
                if cat and e["cat"] != cat:
                    continue
                if q and q not in e["label"].lower() and q not in e["type"].lower():
                    continue
                rows.append(e)
                if len(rows) >= limit:
                    break
            self._json({"items": rows, "total": len(items_db.get("entries") or []),
                        "categories": items_db.get("categories") or []})
            return
        if path == "/api/stats":
            if not stats_db.get("entries"):
                try:
                    refresh_stats()
                except Exception as exc:
                    runtime["last_error"] = f"โหลดรายการ mod ไม่สำเร็จ: {exc}"
            q = ((qs.get("q") or [""])[0] or "").strip()
            group = (qs.get("group") or [""])[0]
            limit = (qs.get("limit") or ["60"])[0]
            rows = search_stats(q, group, limit)
            self._json({"mods": rows, "total": len(stats_db.get("entries") or []),
                        "groups": stats_db.get("groups") or [],
                        "fetched_at": stats_db.get("fetched_at")})
            return
        if path == "/api/history":
            wid = (qs.get("watch") or [""])[0]
            hours = 168
            try:
                hours = max(1, min(720, int((qs.get("hours") or ["168"])[0])))
            except ValueError:
                pass
            with jlock:
                points = list((state["history"].get(wid) or []))
            cutoff = time.time() - hours * 3600
            points = [p for p in points
                      if (parse_iso(p.get("t")) or now_utc()).timestamp() >= cutoff]
            self._json({"points": points, "watch": wid})
            return
        if path == "/api/export":
            with jlock:
                payload = {"exported": iso_now(), "settings": config, "state": state}
            self._json(payload)
            return
        self._json({"error": "not found"}, 404)

    # -------------------------------------------------- POST
    def do_POST(self):
        path = self.path.split("?", 1)[0]
        body = self._read_body()

        if path == "/api/watches/save":
            self._save_watch(body)
            return
        if path == "/api/watches/delete":
            wid = str(body.get("id") or "")
            with jlock:
                state["watches"] = [w for w in state["watches"] if w["id"] != wid]
                state["history"].pop(wid, None)
                state["alerts"] = [a for a in state["alerts"] if a.get("watch_id") != wid]
                save_json(STATE_FILE, state)
            self._json({"ok": True})
            return
        if path == "/api/watches/toggle":
            wid = str(body.get("id") or "")
            with jlock:
                for w in state["watches"]:
                    if w["id"] == wid:
                        w["enabled"] = not bool(w.get("enabled", True))
                save_json(STATE_FILE, state)
            self._json({"ok": True})
            return
        if path == "/api/watches/check":
            wid = str(body.get("id") or "")
            with jlock:
                w = next((x for x in state["watches"] if x["id"] == wid), None)
            if not w:
                self._json({"error": "not found"}, 404)
                return
            if not w.get("enabled", True):
                self._json({"error": "รายการนี้ปิดอยู่"}, 400)
                return
            try:
                result = check_watch(w)
                runtime["last_error"] = None
                self._json(result)
            except Exception as exc:
                runtime["last_error"] = f"{type(exc).__name__}: {exc}"
                with jlock:
                    w["last_error"] = str(exc)
                    w["last_check"] = iso_now()
                    save_json(STATE_FILE, state)
                self._json({"error": str(exc)}, 502)
            return
        if path == "/api/alerts/read":
            with jlock:
                if body.get("all"):
                    for a in state["alerts"]:
                        a["read"] = True
                else:
                    ids = set(map(str, body.get("ids") or []))
                    for a in state["alerts"]:
                        if a["id"] in ids:
                            a["read"] = True
                save_json(STATE_FILE, state)
            self._json({"ok": True})
            return
        if path == "/api/alerts/clear":
            with jlock:
                state["alerts"] = []
                save_json(STATE_FILE, state)
            self._json({"ok": True})
            return
        if path == "/api/settings":
            with jlock:
                for key in ("league", "default_interval", "max_age_hours", "toast",
                            "ntfy_topic"):
                    if key not in body:
                        continue
                    val = body[key]
                    if key == "default_interval":
                        config[key] = max(5, min(1440, int(val)))
                    elif key == "max_age_hours":
                        config[key] = max(1, min(720, float(val)))
                    elif key == "toast":
                        config[key] = bool(val)
                    elif key == "league":
                        config[key] = str(val)
                    else:
                        config[key] = str(val).strip()
                if isinstance(body.get("rates"), dict):
                    clean = {}
                    for k, v in body["rates"].items():
                        try:
                            f = float(v)
                        except (TypeError, ValueError):
                            continue
                        if f > 0 and re.match(r"^[a-z\-]{2,24}$", str(k)):
                            clean[str(k)] = round(f, 6)
                    state["rates"] = clean
                if "rates_auto" in body:
                    state["rates_auto"] = bool(body["rates_auto"])
                save_json(CONFIG_FILE, config)
                save_json(STATE_FILE, state)
            self._json({"ok": True})
            return
        if path == "/api/rates/refresh":
            try:
                refresh_rates(force=True)
                with jlock:
                    self._json({"ok": True, "rates": state.get("rates") or {},
                                "at": state.get("rates_at")})
            except Exception as exc:
                self._json({"error": str(exc)}, 502)
            return
        if path == "/api/test-toast":
            ok = toast("ทดสอบ PoE2 Price Watch",
                       "ถ้าเห็นข้อความนี้ การแจ้งเตือนบนคอมพร้อมใช้งาน",
                       f"http://127.0.0.1:{config.get('port')}/")
            self._json({"ok": bool(ok)})
            return
        if path == "/api/test-ntfy":
            status = ntfy_push("ทดสอบ PoE2 Price Watch",
                               "ถ้าเห็นข้อความนี้ มือถือจะได้รับแจ้งเตือน",
                               f"http://127.0.0.1:{config.get('port')}/")
            self._json({"ok": status is not None, "status": status,
                        "topic": config.get("ntfy_topic") or ""})
            return
        if path == "/api/check-now":
            def run_all():
                with jlock:
                    watches = [w for w in state["watches"] if w.get("enabled", True)]
                for w in watches:
                    try:
                        check_watch(w)
                    except Exception:
                        pass
            threading.Thread(target=run_all, daemon=True).start()
            self._json({"ok": True, "queued": True})
            return
        if path == "/api/nav":
            self._json({"ok": True})
            return
        self._json({"error": "not found"}, 404)

    # -------------------------------------------------- watch save
    def _save_watch(self, body):
        hard = ["label", "category", "type", "name", "target", "currency",
                "league", "interval_min", "enabled", "filters"]
        try:
            target = float(body.get("target") or 0)
        except (TypeError, ValueError):
            target = 0
        if target <= 0:
            self._json({"error": "กรุณากรอกราคาเป้าหมายมากกว่า 0"}, 400)
            return
        if not (body.get("type") or body.get("name")):
            self._json({"error": "กรุณาเลือกไอเทม"}, 400)
            return
        wid = str(body.get("id") or "")
        interval = body.get("interval_min") or config.get("default_interval") or 15
        try:
            interval = max(5, min(1440, int(interval)))
        except (TypeError, ValueError):
            interval = 15
        flt = body.get("filters") if isinstance(body.get("filters"), dict) else {}
        with jlock:
            watch = next((w for w in state["watches"] if w["id"] == wid), None) if wid else None
            is_new = watch is None
            if is_new:
                watch = {
                    "id": hashlib.sha1((iso_now() + str(body.get("type")) + str(target)).encode()).hexdigest()[:10],
                    "created": iso_now(),
                    "alerted": [],
                    "checks": 0,
                }
                state["watches"].append(watch)
            old_league = watch.get("league")
            for key in hard:
                if key in body:
                    watch[key] = body[key]
            if old_league and watch.get("league") and old_league != watch.get("league"):
                state["history"].pop(wid, None)
                watch["alerted"] = []
                watch["last_check"] = None
                watch["cheapest"] = None
                watch["last_status"] = "เปลี่ยนลีก — เริ่มเก็บประวัติใหม่"
            watch["target"] = target
            watch["interval_min"] = interval
            watch["filters"] = {k: v for k, v in flt.items() if v not in (None, "")}
            mods = []
            for mod in (body.get("mods") or [])[:12]:
                if not isinstance(mod, dict):
                    continue
                mid = str(mod.get("id") or "")
                if not re.match(r"^[a-z]+\.[A-Za-z0-9_]+$", mid):
                    continue
                entry = {"id": mid, "text": str(mod.get("text") or "")[:200]}
                for key in ("min", "max"):
                    raw = mod.get(key)
                    if raw in (None, ""):
                        continue
                    try:
                        entry[key] = float(raw)
                    except (TypeError, ValueError):
                        continue
                mods.append(entry)
            mode = str(body.get("mod_mode") or "and")
            mode = mode if mode in ("and", "count") else "and"
            try:
                mod_min = max(1, min(len(mods) or 1, int(body.get("mod_min") or 1)))
            except (TypeError, ValueError):
                mod_min = 1
            if json.dumps(watch.get("mods") or [], sort_keys=True) != json.dumps(mods, sort_keys=True):
                watch["alerted"] = []
            watch["mods"] = mods
            watch["mod_mode"] = mode
            if mode == "count":
                watch["mod_min"] = mod_min
            else:
                watch.pop("mod_min", None)
            watch["enabled"] = bool(body.get("enabled", True))
            if not watch.get("label"):
                watch["label"] = watch.get("name") or watch.get("type")
            watch.pop("last_error", None)
            if is_new:
                watch["last_check"] = None
                watch["last_status"] = "รอตรวจครั้งแรก"
            save_json(STATE_FILE, state)
            result = public_watch(watch)

        # First check runs right away in the background.
        if is_new:
            def first_check(w=watch):
                try:
                    check_watch(w)
                except Exception as exc:
                    with jlock:
                        w["last_error"] = str(exc)
                        save_json(STATE_FILE, state)
            threading.Thread(target=first_check, daemon=True).start()
        self._json({"ok": True, "watch": result})


def lan_ip():
    import socket
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("8.8.8.8", 80))
        ip = s.getsockname()[0]
        s.close()
        return ip
    except OSError:
        return "127.0.0.1"


def say(message):
    """print() that never crashes on a console with a non-UTF-8 code page."""
    try:
        print(message, flush=True)
    except Exception:
        pass


def main():
    load()
    # Hosting platforms (Hugging Face Spaces, Render, Fly, ...) pass the port in
    # the PORT environment variable and expect the app to bind 0.0.0.0.
    port = int(os.environ.get("PORT") or config.get("port", 8766))
    host = str(os.environ.get("HOST") or config.get("host") or "0.0.0.0")
    try:
        server = ThreadingHTTPServer((host, port), Handler)
    except OSError:
        say(f"พอร์ต {port} ถูกใช้งานอยู่ - แอปอาจเปิดอยู่แล้ว")
        return

    threading.Thread(target=boot_refresh, daemon=True).start()
    threading.Thread(target=poller, daemon=True).start()

    say(f"PoE2 Price Watch: http://127.0.0.1:{port}/")
    if host in ("0.0.0.0", "::"):
        say(f"ในวง Wi-Fi เดียวกัน: http://{lan_ip()}:{port}/")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        stop_event.set()
        server.server_close()


if __name__ == "__main__":
    main()
