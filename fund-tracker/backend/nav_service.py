"""Eastmoney public fund search & official NAV proxy service."""

from __future__ import annotations

import json
import time
import urllib.parse
import urllib.request
from typing import Any

_HEADERS_SEARCH = {
    "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36",
    "Referer": "https://fund.eastmoney.com/",
}
_HEADERS_F10 = {
    "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36",
    "Referer": "https://fundf10.eastmoney.com/",
}

_SEARCH_CACHE: dict[str, tuple[float, list[dict[str, Any]]]] = {}
_NAV_CACHE: dict[str, tuple[float, dict[str, Any]]] = {}


def _http_get_json(url: str, headers: dict[str, str], timeout: int = 8) -> dict[str, Any]:
    req = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8", errors="ignore"))


def search_funds(query: str, limit: int = 12) -> list[dict[str, Any]]:
    q = (query or "").strip()
    if not q:
        return []
    now = time.time()
    cached = _SEARCH_CACHE.get(q)
    if cached and now - cached[0] < 300:
        return cached[1][:limit]

    url = "https://fundsuggest.eastmoney.com/FundSearch/api/FundSearchAPI.ashx?m=1&key=" + urllib.parse.quote(q)
    data = _http_get_json(url, _HEADERS_SEARCH)
    items: list[dict[str, Any]] = []
    for raw in data.get("Datas") or []:
        code = str(raw.get("CODE") or "").strip()
        name = str(raw.get("NAME") or "").strip()
        if not code or not name:
            continue
        base = raw.get("FundBaseInfo") if isinstance(raw.get("FundBaseInfo"), dict) else {}
        dwjz = base.get("DWJZ")
        fsrq = base.get("FSRQ")
        ftype = base.get("FTYPE") or raw.get("CATEGORYDESC") or ""
        try:
            nav_float = round(float(dwjz), 4) if dwjz not in (None, "", "--") else None
        except (ValueError, TypeError):
            nav_float = None
        items.append({
            "code": code,
            "name": name,
            "fund_type": ftype,
            "latest_nav": nav_float,
            "latest_nav_date": fsrq or "",
        })
    _SEARCH_CACHE[q] = (now, items)
    return items[:limit]


def fetch_latest_nav(code: str, force: bool = False) -> dict[str, Any]:
    c = (code or "").strip()
    if not c:
        raise ValueError("基金代码不能为空")
    now = time.time()
    cached = _NAV_CACHE.get(c)
    if not force and cached and now - cached[0] < 120:
        return cached[1]

    url = f"https://api.fund.eastmoney.com/f10/lsjz?fundCode={urllib.parse.quote(c)}&pageIndex=1&pageSize=10"
    data = _http_get_json(url, _HEADERS_F10)
    rows = (data.get("Data") or {}).get("LSJZList") or []
    if not rows:
        raise RuntimeError(f"未查到基金 {c} 的净值数据，请核对 6 位基金代码")

    top = rows[0]
    nav = round(float(top["DWJZ"]), 4)
    nav_date = str(top.get("FSRQ") or "")
    pct_raw = top.get("JZZZL")
    try:
        change_pct = round(float(pct_raw), 2) if pct_raw not in (None, "", "--") else None
    except (ValueError, TypeError):
        change_pct = None

    recent = []
    for r in rows[:10]:
        try:
            recent.append({
                "date": r.get("FSRQ"),
                "nav": round(float(r["DWJZ"]), 4),
                "change_pct": round(float(r["JZZZL"]), 2) if r.get("JZZZL") not in (None, "", "--") else None,
            })
        except (ValueError, TypeError):
            continue

    result = {
        "code": c,
        "latest_nav": nav,
        "latest_nav_date": nav_date,
        "latest_nav_change_pct": change_pct,
        "recent": recent,
    }
    _NAV_CACHE[c] = (now, result)
    return result


def fetch_nav_by_date(code: str, date_str: str) -> dict[str, Any] | None:
    c = (code or "").strip()
    d = (date_str or "").strip()[:10]
    if not c or len(d) != 10:
        return None
    url = (
        f"https://api.fund.eastmoney.com/f10/lsjz?fundCode={urllib.parse.quote(c)}"
        f"&pageIndex=1&pageSize=10&startDate={urllib.parse.quote(d)}&endDate={urllib.parse.quote(d)}"
    )
    data = _http_get_json(url, _HEADERS_F10)
    rows = (data.get("Data") or {}).get("LSJZList") or []
    if not rows:
        return None
    r = rows[0]
    return {
        "code": c,
        "date": r.get("FSRQ"),
        "nav": round(float(r["DWJZ"]), 4),
        "change_pct": round(float(r["JZZZL"]), 2) if r.get("JZZZL") not in (None, "", "--") else None,
    }
