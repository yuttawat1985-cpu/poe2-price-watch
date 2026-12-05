#!/usr/bin/env python3
"""Headless price poller for PoE2 Price Watch (runs in GitHub Actions).

Reads every user's watches from Firestore, checks the official trade2 API,
stores prices/history/alerts back to Firestore and pushes ntfy notifications.

Required environment variables:
  FIREBASE_PROJECT_ID   e.g. poe2-price-watch
  FIREBASE_API_KEY      Firebase web API key (public value)
  POLLER_EMAIL          the poller account's email
  POLLER_PASSWORD       the poller account's password
"""

import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

BASE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, BASE)

import app as core  # noqa: E402  (reuse query building / trade API helpers)

PROJECT = os.environ["FIREBASE_PROJECT_ID"].strip()
API_KEY = os.environ["FIREBASE_API_KEY"].strip()
EMAIL = os.environ["POLLER_EMAIL"].strip()
PASSWORD = os.environ["POLLER_PASSWORD"]

FS = ("https://firestore.googleapis.com/v1/projects/" + PROJECT +
      "/databases/(default)/documents")

core.save_json = lambda *a, **k: None  # never write local state files in CI


# ------------------------------------------------------------------ Firestore
def http_json(url, payload=None, token=None, method=None, timeout=45):
    data = None
    headers = {"Content-Type": "application/json"}
    if payload is not None:
        data = json.dumps(payload).encode("utf-8")
    if token:
        headers["Authorization"] = "Bearer " + token
    req = urllib.request.Request(url, data=data, headers=headers,
                                 method=method or ("POST" if data else "GET"))
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        body = resp.read().decode("utf-8", "replace")
    return json.loads(body) if body else {}


def sign_in():
    url = ("https://identitytoolkit.googleapis.com/v1/accounts:signInWithPassword"
           "?key=" + urllib.parse.quote(API_KEY))
    res = http_json(url, {"email": EMAIL, "password": PASSWORD,
                          "returnSecureToken": True})
    return res["idToken"], res["localId"]


def doc_id(doc):
    return doc["name"].rsplit("/", 1)[-1]


def payload_of(doc):
    fields = doc.get("fields") or {}
    raw = (fields.get("data") or {}).get("stringValue")
    if not raw:
        return None
    try:
        return json.loads(raw)
    except ValueError:
        return None


def list_docs(token, coll):
    out, page = [], None
    while True:
        url = FS + "/" + coll + "?pageSize=300"
        if page:
            url += "&pageToken=" + urllib.parse.quote(page)
        data = http_json(url, token=token)
        out.extend(data.get("documents") or [])
        page = data.get("nextPageToken")
        if not page:
            return out


def put_doc(token, coll, key, payload, uid):
    body = {"fields": {
        "uid": {"stringValue": uid},
        "data": {"stringValue": json.dumps(payload, ensure_ascii=False)},
    }}
    http_json(FS + "/" + coll + "/" + urllib.parse.quote(key), body,
              token=token, method="PATCH")


def add_doc(token, coll, payload, uid):
    body = {"fields": {
        "uid": {"stringValue": uid},
        "data": {"stringValue": json.dumps(payload, ensure_ascii=False)},
    }}
    http_json(FS + "/" + coll, body, token=token, method="POST")


def get_meta(token, key):
    try:
        doc = http_json(FS + "/meta/" + key, token=token)
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            return {}
        raise
    return payload_of(doc) or {}


def put_meta(token, key, payload):
    put_doc(token, "meta", key, payload, "meta")


# ------------------------------------------------------------------ ntfy
def ntfy(topic, title, message, url):
    topic = (topic or "").strip()
    if not topic:
        return
    payload = json.dumps({"topic": topic, "title": title[:150],
                          "message": message[:400], "click": url or "",
                          "tags": ["moneybag"]}).encode("utf-8")
    req = urllib.request.Request(
        "https://ntfy.sh/", data=payload,
        headers={"Content-Type": "application/json",
                 "User-Agent": core.USER_AGENT}, method="POST")
    try:
        urllib.request.urlopen(req, timeout=20).close()
    except Exception as exc:  # noqa: BLE001
        print("ntfy failed:", exc)


# ------------------------------------------------------------------ main
def main():
    token, poller_uid = sign_in()
    print("poller uid:", poller_uid)

    meta_rates = get_meta(token, "rates")
    core.config.update({"league": "Standard", "max_listings": 10,
                        "max_age_hours": 72})
    core.state = {"history": {}, "alerts": [], "rates": meta_rates.get("rates") or {},
                  "rates_at": meta_rates.get("at"), "rates_auto": True}

    # refresh leagues + exchange rates once per run
    try:
        leagues = [x["id"] for x in core.api_request(
            core.SITE + "/api/trade2/data/leagues").get("result", [])]
        if leagues:
            put_meta(token, "leagues", {"leagues": leagues, "at": core.iso_now()})
    except Exception as exc:  # noqa: BLE001
        print("leagues failed:", exc)

    try:
        core.refresh_rates()
        if core.state.get("rates"):
            put_meta(token, "rates", {"rates": core.state["rates"],
                                      "at": core.state.get("rates_at")})
    except Exception as exc:  # noqa: BLE001
        print("rates failed:", exc)

    rates = core.state.get("rates") or {}
    users = {}
    for doc in list_docs(token, "users"):
        users[doc_id(doc)] = payload_of(doc) or {}

    now = time.time()
    checked = 0
    for doc in list_docs(token, "watches"):
        watch = payload_of(doc)
        if not watch:
            continue
        uid = ((doc.get("fields") or {}).get("uid") or {}).get("stringValue")
        if not uid:
            continue
        if not watch.get("enabled", True):
            continue
        try:
            due = float(watch.get("next_check") or 0)
        except (TypeError, ValueError):
            due = 0
        if due > now:
            continue

        wid = watch.get("id") or doc_id(doc)
        watch["id"] = wid
        interval = max(5, int(watch.get("interval_min") or 10))
        core.state["alerts"] = []
        core.state["history"] = {wid: list(watch.get("history") or [])}
        core.state["rates"] = rates

        try:
            result = core.check_watch(watch, notify=False)
            print(f"ok {wid}: found={result.get('found')} hits={result.get('hits')}")
        except Exception as exc:  # noqa: BLE001
            watch["last_error"] = str(exc)[:300]
            watch["last_check"] = core.iso_now()
            watch["next_check"] = time.time() + interval * 60
            put_doc(token, "watches", wid, watch, uid)
            print(f"fail {wid}: {exc}")
            continue

        hist = core.state["history"].get(wid) or []
        cutoff = time.time() - 30 * 86400
        watch["history"] = [p for p in hist
                            if (core.parse_iso(p.get("t")) or core.now_utc()).timestamp() > cutoff][-2000:]
        watch["next_check"] = time.time() + interval * 60
        put_doc(token, "watches", wid, watch, uid)

        new_alerts = core.state.get("alerts") or []
        for alert in new_alerts:
            add_doc(token, "alerts", alert, uid)

        if new_alerts:
            profile = users.get(uid) or {}
            first = new_alerts[0]
            body = (f"{first['item_name']} • {core.fmt_amount(first['value'])} "
                    f"{core.cur_th(first['target_currency'])}"
                    f" (เป้า ≤ {core.fmt_amount(first['target'])})\n"
                    f"ผู้ขาย {first['account'] or '-'}")
            ntfy(profile.get("ntfy_topic"),
                 "พบของถูก! " + core.watch_label(watch),
                 body.replace("\n", " • "),
                 first.get("search_url"))
        checked += 1

    put_meta(token, "status", {"last_call": core.iso_now(), "checked": checked})
    print("done, checked", checked)


if __name__ == "__main__":
    main()
