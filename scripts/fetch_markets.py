#!/usr/bin/env python3
"""Fetch live daily market benchmarks for Meridian's Market Strip (stdlib only).

Writes data/markets.json so the UI displays current Nifty 50, Sensex, S&P 500,
USD/INR, Brent Crude, and Gold values instead of stale hardcoded numbers.
"""
from __future__ import annotations

import datetime as dt
import json
import pathlib
import urllib.request

ROOT = pathlib.Path(__file__).resolve().parent.parent
OUT_PATH = ROOT / "data" / "markets.json"
IST = dt.timezone(dt.timedelta(hours=5, minutes=30))
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0 Safari/537.36"

SYMBOLS = [
    ("^NSEI", "Nifty 50", "", 0, "NSE India benchmark"),
    ("^BSESN", "Sensex", "", 0, "BSE 30-share index"),
    ("^GSPC", "S&P 500", "", 0, "US large-cap benchmark"),
    ("INR=X", "USD / INR", "₹", 2, "Spot exchange rate"),
    ("BZ=F", "Brent Crude", "$", 2, "ICE front-month barrel"),
    ("GC=F", "Gold", "$", 0, "COMEX spot/futures oz"),
]


def _fetch_symbol(sym: str) -> tuple[float, float, str] | None:
    url = f"https://query1.finance.yahoo.com/v8/finance/chart/{sym}?range=5d&interval=1d"
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=8) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        res = (data.get("chart") or {}).get("result") or []
        if not res:
            return None
        meta = res[0].get("meta") or {}
        price = float(meta.get("regularMarketPrice") or 0)
        prev = float(meta.get("chartPreviousClose") or meta.get("previousClose") or 0)
        if not price:
            return None
        # Compute 1-day delta from last two valid daily closes when available
        closes = ((res[0].get("indicators") or {}).get("quote") or [{}])[0].get("close") or []
        valid = [float(c) for c in closes if c is not None]
        if len(valid) >= 2:
            prev = valid[-2]
            price = valid[-1]
        pct = ((price - prev) / prev * 100.0) if prev else 0.0
        ts = meta.get("regularMarketTime")
        asof = dt.datetime.fromtimestamp(ts, tz=IST).strftime("%d %b") if ts else dt.datetime.now(IST).strftime("%d %b")
        return (price, pct, asof)
    except Exception as exc:
        print(f"[fetch_markets] {sym} failed: {exc}", flush=True)
        return None


def fetch_markets() -> dict:
    now_ist = dt.datetime.now(IST)
    items = []
    for sym, label, prefix, decimals, note in SYMBOLS:
        got = _fetch_symbol(sym)
        if not got:
            continue
        price, pct, asof = got
        fmt_val = f"{prefix}{price:,.{decimals}f}"
        sign = "+" if pct >= 0 else ""
        items.append(
            {
                "symbol": sym,
                "label": label,
                "value": fmt_val,
                "delta": f"{sign}{pct:.2f}%",
                "dir": "up" if pct >= 0 else "down",
                "note": f"{note} · {asof}",
            }
        )

    payload = {
        "updated_at_ist": now_ist.isoformat(),
        "updated_label_ist": now_ist.strftime("%d %b %Y, %H:%M IST"),
        "items": items,
    }
    if items:
        OUT_PATH.parent.mkdir(parents=True, exist_ok=True)
        OUT_PATH.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
        print(f"[fetch_markets] wrote {len(items)} live benchmarks", flush=True)
    return payload


if __name__ == "__main__":
    fetch_markets()
