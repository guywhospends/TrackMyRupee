from __future__ import annotations

import urllib.parse
import requests


def search_indian_equities(query: str, limit: int = 15) -> list[dict]:
    q = (query or "").strip()
    if not q:
        return []

    url = (
        "https://query1.finance.yahoo.com/v1/finance/search"
        f"?q={urllib.parse.quote(q)}&quotesCount={limit}&newsCount=0"
    )
    results: list[dict] = []
    try:
        resp = requests.get(
            url,
            headers={"User-Agent": "TrackMyRupee-EquitySearch/1.0"},
            timeout=6,
        )
        if resp.status_code == 200:
            quotes = (resp.json() or {}).get("quotes") or []
            for item in quotes:
                symbol = (item.get("symbol") or "").upper()
                if symbol.endswith(".NS"):
                    exchange, clean_symbol = "NSE", symbol[:-3]
                elif symbol.endswith(".BO"):
                    exchange, clean_symbol = "BSE", symbol[:-3]
                else:
                    continue
                name = (
                    item.get("shortname")
                    or item.get("longname")
                    or clean_symbol
                )
                results.append({
                    "symbol": clean_symbol,
                    "exchange": exchange,
                    "name": name,
                    "label": f"{clean_symbol} ({exchange}) — {name}",
                })
    except Exception:
        pass
    return results[:limit]
