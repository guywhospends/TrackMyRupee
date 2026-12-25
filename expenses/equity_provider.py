from __future__ import annotations

import json
import logging
import re
import time
import urllib.parse
import urllib.request
from datetime import date, datetime, timezone as dt_timezone
from decimal import Decimal, InvalidOperation

from django.db.models import F
from django.utils import timezone

from .models import EquityPriceCache, Holding, Valuation

logger = logging.getLogger(__name__)

SYMBOL_RE = re.compile(r'^[A-Z0-9&.-]{1,20}$')
EXCHANGE_SUFFIX = {'NSE': '.NS', 'BSE': '.BO'}


def normalize_equity_symbol(symbol: str, exchange: str = 'NSE') -> tuple[str, str] | None:
    ex = (exchange or 'NSE').strip().upper()
    suffix = EXCHANGE_SUFFIX.get(ex)
    if not suffix:
        return None
    raw = (symbol or '').strip().upper()
    if raw.endswith('.NS'):
        ex, raw = 'NSE', raw[:-3]
    elif raw.endswith('.BO'):
        ex, raw = 'BSE', raw[:-3]
    if not SYMBOL_RE.match(raw):
        return None
    return ex, f"{raw}{EXCHANGE_SUFFIX[ex]}"


class YahooEquityProvider:
    name = 'YAHOO'

    def fetch_latest(self, symbol: str, exchange: str = 'NSE') -> tuple[Decimal, date, str | None, str | None] | None:
        normalized = normalize_equity_symbol(symbol, exchange)
        if not normalized:
            logger.warning("Refusing invalid equity symbol=%r exchange=%r", symbol, exchange)
            return None
        ex, yahoo_ticker = normalized
        encoded = urllib.parse.quote(yahoo_ticker, safe='')
        url = f"https://query1.finance.yahoo.com/v8/finance/chart/{encoded}?interval=1d&range=5d"

        payload = None
        try:
            import requests
            resp = requests.get(url, headers={'User-Agent': 'TrackMyRupee-EquityFetcher/1.0'}, timeout=8)
            if resp.status_code == 200:
                payload = resp.json()
        except Exception:
            try:
                req = urllib.request.Request(url, headers={'User-Agent': 'TrackMyRupee-EquityFetcher/1.0'})
                with urllib.request.urlopen(req, timeout=8) as r:
                    if r.status == 200:
                        payload = json.loads(r.read().decode('utf-8'))
            except Exception as exc:
                logger.warning("Yahoo fetch failed for %s (%s): %s", yahoo_ticker, ex, exc)
                return None

        try:
            result = (payload or {}).get('chart', {}).get('result') or []
            if not result:
                return None
            meta = result[0].get('meta') or {}
            price_val = meta.get('regularMarketPrice')
            if price_val is None:
                closes = ((result[0].get('indicators') or {}).get('quote') or [{}])[0].get('close') or []
                closes = [c for c in closes if c is not None]
                if not closes:
                    return None
                price_val = closes[-1]
            price = Decimal(str(price_val))
            ts = meta.get('regularMarketTime')
            as_of = datetime.fromtimestamp(int(ts), tz=dt_timezone.utc).date() if ts else timezone.localdate()
            company_name = meta.get('shortName') or meta.get('longName') or yahoo_ticker
            return (price, as_of, company_name, None)
        except (KeyError, TypeError, ValueError, InvalidOperation) as exc:
            logger.warning("Yahoo parsing failed for %s: %s", yahoo_ticker, exc)
            return None


class EquityFetchService:
    def __init__(self, provider: YahooEquityProvider | None = None):
        self.provider = provider or YahooEquityProvider()

    def fetch_equity(self, symbol: str, exchange: str = 'NSE', force: bool = False) -> tuple[EquityPriceCache | None, bool]:
        normalized = normalize_equity_symbol(symbol, exchange)
        if not normalized:
            return (None, False)
        ex, _ = normalized
        clean_symbol = (symbol or '').strip().upper().removesuffix('.NS').removesuffix('.BO')
        now = timezone.now()

        cache, _ = EquityPriceCache.objects.get_or_create(symbol=clean_symbol, exchange=ex)
        if not force and cache.consecutive_failure_count >= 3 and cache.last_fetch_attempt_at:
            if (now - cache.last_fetch_attempt_at).days < 3:
                return (cache, False)

        result = None
        for attempt in range(3):
            result = self.provider.fetch_latest(clean_symbol, ex)
            if result:
                break
            if attempt < 2:
                time.sleep(0.2 * (2 ** attempt))

        if result:
            price, as_of, company_name, isin = result
            cache.latest_price = price
            cache.price_as_of_date = as_of
            if company_name:
                cache.company_name = company_name[:255]
            if isin:
                cache.isin = isin[:50]
            cache.last_fetch_attempt_at = now
            cache.last_fetch_error = None
            cache.consecutive_failure_count = 0
            cache.save()

            active_holdings = Holding.objects.filter(
                instrument_type='STOCK',
                equity_symbol=clean_symbol,
                exchange=ex,
                is_active=True,
            )
            for h in active_holdings:
                units = h.units if h.units is not None else Decimal('0')
                val_amount = (units * price).quantize(Decimal('0.01'))
                Valuation.objects.update_or_create(
                    holding=h,
                    as_of_date=as_of,
                    source='AUTOMATED_EQUITY',
                    defaults={'value': val_amount, 'unit_nav': price},
                )
            return (cache, True)

        cache.last_fetch_attempt_at = now
        cache.last_fetch_error = f"Yahoo fetch failed at {now.isoformat()}"
        cache.consecutive_failure_count = F('consecutive_failure_count') + 1
        cache.save()
        cache.refresh_from_db()
        return (cache, False)

    def sync_active_holdings_equities(self, force: bool = False) -> dict:
        pairs = list(
            Holding.objects.filter(is_active=True, instrument_type='STOCK')
            .exclude(equity_symbol__isnull=True)
            .exclude(equity_symbol='')
            .values_list('equity_symbol', 'exchange')
            .distinct()
        )
        results = {'total_stocks': len(pairs), 'successful': 0, 'failed': 0, 'skipped': 0}
        for sym, ex in pairs:
            cache, ok = self.fetch_equity(sym, ex or 'NSE', force=force)
            if ok:
                results['successful'] += 1
            elif cache and cache.consecutive_failure_count >= 3 and not force:
                results['skipped'] += 1
            else:
                results['failed'] += 1
            time.sleep(0.1)
        return results