"""
news_scraper.py
Récupération d'informations : calendrier économique (scraping) + posts X via Grok.

Sources :
  - ForexFactory : calendrier économique (BeautifulSoup)
  - Grok xAI     : recherche live de posts X/Twitter (remplace Tweepy)
  - NewsAPI       : titres financiers (API key optionnelle)

Avantages de Grok pour X :
  - Accès natif aux posts X sans bearer token Twitter
  - Pas de limite d'API Twitter (Basic = $100/mois)
  - Retourne du texte structuré directement exploitable
  - Même clé GROK_API_KEY que ai_sentiment.py
"""

import os
import time
import logging
import hashlib
import threading
from datetime import datetime, timedelta, timezone
from dataclasses import dataclass, field
from typing import List, Optional, Dict

logger = logging.getLogger(__name__)

# ──────────────────────────────────────────────────────────────
# Dépendances optionnelles
# ──────────────────────────────────────────────────────────────
try:
    import requests
    from bs4 import BeautifulSoup
    _HAS_BS4 = True
except ImportError:
    _HAS_BS4 = False
    logger.warning("[Scraper] requests/beautifulsoup4 non installés — scraping désactivé")

try:
    import newsapi as _newsapi_pkg
    from newsapi import NewsApiClient
    _HAS_NEWSAPI = True
except ImportError:
    _HAS_NEWSAPI = False

# SDK openai utilisé pour Grok (API compatible)
try:
    import openai as _openai_sdk
    _HAS_OPENAI_SDK = True
except ImportError:
    _HAS_OPENAI_SDK = False

_GROK_BASE_URL   = "https://api.x.ai/v1"
_GROK_MODEL_FAST = "grok-3-mini"


# ──────────────────────────────────────────────────────────────
# Structure de données
# ──────────────────────────────────────────────────────────────

@dataclass
class NewsItem:
    headline:  str
    source:    str                  # "forexfactory" | "grok_x" | "newsapi" | "manual"
    timestamp: datetime             # heure de publication (UTC)
    impact:    str = "low"          # "high" | "medium" | "low"
    currency:  str = ""             # devise concernée (ex: "USD", "EUR")
    actual:    Optional[str] = None
    forecast:  Optional[str] = None
    previous:  Optional[str] = None
    url:       str = ""
    uid:       str = field(init=False)

    def __post_init__(self):
        raw = f"{self.source}:{self.headline}:{self.timestamp.isoformat()}"
        self.uid = hashlib.md5(raw.encode()).hexdigest()[:12]


# ──────────────────────────────────────────────────────────────
# Cache en mémoire (évite les requêtes répétées)
# ──────────────────────────────────────────────────────────────

class _Cache:
    def __init__(self, ttl_seconds: int = 900):
        self._store: Dict[str, tuple] = {}
        self._lock  = threading.Lock()
        self._ttl   = ttl_seconds

    def get(self, key: str) -> Optional[List[NewsItem]]:
        with self._lock:
            entry = self._store.get(key)
            if entry and (time.time() - entry[0]) < self._ttl:
                return entry[1]
        return None

    def set(self, key: str, data: List[NewsItem]):
        with self._lock:
            self._store[key] = (time.time(), data)


_cache = _Cache(ttl_seconds=900)


# ──────────────────────────────────────────────────────────────
# Mappings paire → devises / tags
# ──────────────────────────────────────────────────────────────

PAIR_TO_CURRENCIES: Dict[str, List[str]] = {
    # Matières premières
    "XAUUSD": ["USD", "XAU", "GOLD"],
    "XAGUSD": ["USD", "XAG", "SILVER"],
    # Forex majeures
    "EURUSD": ["EUR", "USD"],
    "GBPUSD": ["GBP", "USD"],
    "USDJPY": ["USD", "JPY"],
    "USDCHF": ["USD", "CHF"],
    "AUDUSD": ["AUD", "USD"],
    "NZDUSD": ["NZD", "USD"],
    "USDCAD": ["USD", "CAD"],
    # Forex croisées
    "EURJPY": ["EUR", "JPY"],
    "EURGBP": ["EUR", "GBP"],
    "GBPJPY": ["GBP", "JPY"],
    "EURCAD": ["EUR", "CAD"],
    "AUDCAD": ["AUD", "CAD"],
    # Crypto
    "BTCUSD": ["USD", "BTC", "CRYPTO"],
    "ETHUSD": ["USD", "ETH", "CRYPTO"],
    # Énergie
    "USOIL":  ["USD", "OIL", "WTI"],
    "UKOIL":  ["USD", "OIL", "BRENT"],
    # Indices
    "US30":   ["USD", "DOW"],
    "US500":  ["USD", "SP500"],
    "NAS100": ["USD", "NASDAQ"],
}

# Tags à rechercher sur X via Grok par paire
_PAIR_X_TAGS: Dict[str, List[str]] = {
    # Matières premières
    "XAUUSD": ["XAUUSD", "Gold", "GoldPrice", "XAU", "Fed"],
    "XAGUSD": ["XAGUSD", "Silver", "XAG"],
    # Forex majeures
    "EURUSD": ["EURUSD", "EUR", "ECB", "Fed"],
    "GBPUSD": ["GBPUSD", "GBP", "BOE"],
    "USDJPY": ["USDJPY", "JPY", "BOJ"],
    "USDCHF": ["USDCHF", "CHF", "SNB"],
    "AUDUSD": ["AUDUSD", "AUD", "RBA"],
    "NZDUSD": ["NZDUSD", "NZD", "RBNZ"],
    "USDCAD": ["USDCAD", "CAD", "BOC", "Oil"],
    # Forex croisées
    "EURJPY": ["EURJPY", "EUR", "JPY"],
    "EURGBP": ["EURGBP", "EUR", "GBP"],
    "GBPJPY": ["GBPJPY", "GBP", "JPY"],
    "EURCAD": ["EURCAD", "EUR", "CAD"],
    "AUDCAD": ["AUDCAD", "AUD", "CAD"],
    # Crypto
    "BTCUSD": ["Bitcoin", "BTC", "crypto"],
    "ETHUSD": ["Ethereum", "ETH", "crypto"],
    # Énergie
    "USOIL":  ["WTI", "CrudeOil", "OPEC", "OilPrice"],
    "UKOIL":  ["Brent", "CrudeOil", "OPEC", "OilPrice"],
    # Indices
    "US30":   ["DowJones", "US30", "DJIA"],
    "US500":  ["SP500", "S&P500", "SPX"],
    "NAS100": ["Nasdaq", "NAS100", "QQQ", "tech"],
}


# ──────────────────────────────────────────────────────────────
# Source 1 : ForexFactory (scraping HTML)
# ──────────────────────────────────────────────────────────────

_FF_URL  = "https://www.forexfactory.com/calendar"
# JSON mirror — ForexFactory data relayed by faireconomy.media (no bot-blocking)
_FF_JSON_URLS = [
    "https://nfs.faireconomy.media/ff_calendar_thisweek.json",
    "https://cdn-nfs.faireconomy.media/ff_calendar_thisweek.json",
]
_FF_HDRS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/122.0.0.0 Safari/537.36"
    ),
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.9",
    "Accept-Encoding": "gzip, deflate, br",
    "Cache-Control": "no-cache",
    "Pragma": "no-cache",
    "sec-fetch-dest": "document",
    "sec-fetch-mode": "navigate",
    "sec-fetch-site": "none",
}
_IMPACT_MAP = {"red": "high", "orange": "medium", "yellow": "low", "gray": "low"}
_FF_IMPACT_JSON = {"High": "high", "Medium": "medium", "Low": "low", "Non-Economic": "low"}


def _fetch_ff_json(hours_ahead: int) -> List[NewsItem]:
    """Tente de récupérer le calendrier ForexFactory via le miroir JSON faireconomy.media."""
    if not _HAS_BS4:  # requests est dans le même bloc
        return []

    now    = datetime.now(tz=timezone.utc)
    cutoff = now + timedelta(hours=hours_ahead)
    items: List[NewsItem] = []

    for url in _FF_JSON_URLS:
        try:
            resp = requests.get(url, timeout=10, headers={"User-Agent": _FF_HDRS["User-Agent"]})
            resp.raise_for_status()
            data = resp.json()
            for ev in data:
                try:
                    ts = datetime.fromisoformat(ev["date"].replace("Z", "+00:00"))
                    ts = ts.replace(tzinfo=timezone.utc) if ts.tzinfo is None else ts
                    ts = ts.astimezone(timezone.utc).replace(tzinfo=None)
                    ts = ts.replace(tzinfo=timezone.utc)
                except Exception:
                    ts = now

                if ts > cutoff:
                    continue

                impact   = _FF_IMPACT_JSON.get(ev.get("impact", "Low"), "low")
                currency = ev.get("country", "")
                headline = ev.get("title", ev.get("name", ""))
                if not headline:
                    continue

                items.append(NewsItem(
                    headline=headline,
                    source="forexfactory",
                    timestamp=ts,
                    impact=impact,
                    currency=currency,
                    forecast=ev.get("forecast"),
                    previous=ev.get("previous"),
                    actual=ev.get("actual"),
                ))

            logger.info(f"[Scraper] FF JSON ({url.split('/')[2]}) : {len(items)} evenements")
            return items

        except Exception as exc:
            logger.debug(f"[Scraper] FF JSON mirror echec ({url}): {exc}")

    return []


def _scrape_forexfactory_html(hours_ahead: int) -> List[NewsItem]:
    """Scraping HTML direct ForexFactory (fallback — peut etre bloque)."""
    items: List[NewsItem] = []
    now    = datetime.now(tz=timezone.utc)
    cutoff = now + timedelta(hours=hours_ahead)

    try:
        session = requests.Session()
        session.headers.update(_FF_HDRS)
        resp = session.get(_FF_URL, timeout=20)
        resp.raise_for_status()
        soup = BeautifulSoup(resp.text, "html.parser")

        rows         = soup.select("tr.calendar_row, tr.calendar__row")
        current_date = now.date()

        for row in rows:
            date_td = row.select_one("td.calendar__date, td.date")
            if date_td and date_td.get_text(strip=True):
                try:
                    parsed = datetime.strptime(
                        f"{now.year} {date_td.get_text(strip=True)}", "%Y %a%b %d"
                    ).date()
                    current_date = parsed
                except ValueError:
                    pass
                continue

            time_td  = row.select_one("td.calendar__time, td.time")
            event_td = row.select_one("td.calendar__event, td.event")
            curr_td  = row.select_one("td.calendar__currency, td.currency")
            imp_td   = row.select_one("td.calendar__impact, td.impact")

            if not event_td:
                continue

            headline = event_td.get_text(strip=True)
            currency = curr_td.get_text(strip=True) if curr_td else ""

            impact = "low"
            if imp_td:
                span = imp_td.find("span")
                if span:
                    cls = " ".join(span.get("class", []))
                    for k, v in _IMPACT_MAP.items():
                        if k in cls:
                            impact = v
                            break

            time_str = time_td.get_text(strip=True) if time_td else ""
            try:
                t  = datetime.strptime(time_str, "%I:%M%p").time()
                ts = datetime.combine(current_date, t).replace(tzinfo=timezone.utc)
            except ValueError:
                ts = datetime.combine(current_date, datetime.min.time()).replace(tzinfo=timezone.utc)

            if ts > cutoff:
                continue

            def _td(cls):
                td = row.select_one(f"td.calendar__{cls}, td.{cls}")
                return td.get_text(strip=True) if td else None

            items.append(NewsItem(
                headline=headline, source="forexfactory",
                timestamp=ts, impact=impact, currency=currency,
                actual=_td("actual"), forecast=_td("forecast"), previous=_td("previous"),
            ))

        logger.info(f"[Scraper] ForexFactory HTML : {len(items)} evenements")

    except Exception as exc:
        logger.warning(f"[Scraper] ForexFactory HTML echec : {exc}")

    return items


def _scrape_forexfactory(hours_ahead: int = 24) -> List[NewsItem]:
    if not _HAS_BS4:
        return []

    cached = _cache.get("ff")
    if cached is not None:
        return cached

    # 1. Essai via miroir JSON (fiable, pas de blocage)
    items = _fetch_ff_json(hours_ahead)

    # 2. Fallback scraping HTML si le JSON échoue
    if not items:
        items = _scrape_forexfactory_html(hours_ahead)

    _cache.set("ff", items)
    return items


# ──────────────────────────────────────────────────────────────
# Source 2 : NewsAPI
# ──────────────────────────────────────────────────────────────

def _fetch_newsapi(query: str, api_key: str, page_size: int = 20) -> List[NewsItem]:
    if not _HAS_NEWSAPI or not api_key:
        return []

    cache_key = f"newsapi:{query}"
    cached    = _cache.get(cache_key)
    if cached is not None:
        return cached

    items: List[NewsItem] = []
    try:
        client = NewsApiClient(api_key=api_key)
        resp   = client.get_everything(q=query, language="en",
                                       sort_by="publishedAt", page_size=page_size)
        for art in resp.get("articles", []):
            ts_raw   = art.get("publishedAt", "")
            try:
                ts = datetime.fromisoformat(ts_raw.replace("Z", "+00:00"))
            except ValueError:
                ts = datetime.now(tz=timezone.utc)

            headline = art.get("title") or art.get("description") or ""
            if not headline:
                continue
            items.append(NewsItem(
                headline=headline, source="newsapi",
                timestamp=ts, impact="medium", url=art.get("url", ""),
            ))

        _cache.set(cache_key, items)
        logger.info(f"[Scraper] NewsAPI '{query}': {len(items)} articles")

    except Exception as exc:
        logger.warning(f"[Scraper] NewsAPI échoué : {exc}")

    return items


# ──────────────────────────────────────────────────────────────
# Source 3 : Posts X via Grok (remplace Tweepy)
# ──────────────────────────────────────────────────────────────

_GROK_X_PROMPT = """Search X (Twitter) for the most recent and relevant posts about {query}.
Return a JSON array of up to {max_posts} posts with this structure:
[
  {{"text": "<post content>", "sentiment": "<bullish|bearish|neutral>", "engagement": "<high|medium|low>"}},
  ...
]
Focus on posts from traders, financial analysts, and news accounts.
Only output valid JSON, no other text."""


def _fetch_x_via_grok(
    pair:      str,
    api_key:   str,
    model:     str = _GROK_MODEL_FAST,
    max_posts: int = 15,
) -> List[NewsItem]:
    """
    Récupère les posts X récents sur une paire via Grok live search.

    Grok (xAI) a accès natif aux posts X en temps réel — remplace Tweepy.
    Nécessite GROK_API_KEY (https://console.x.ai).
    """
    if not _HAS_OPENAI_SDK or not api_key:
        return []

    cache_key = f"grok_x:{pair}"
    cached    = _cache.get(cache_key)
    if cached is not None:
        return cached

    tags  = _PAIR_X_TAGS.get(pair.upper(), [pair])
    query = " OR ".join(f"#{t}" if not t.startswith("$") else t for t in tags[:4])

    import json as _json

    items: List[NewsItem] = []
    try:
        client = _openai_sdk.OpenAI(api_key=api_key, base_url=_GROK_BASE_URL)
        resp   = client.chat.completions.create(
            model=model,
            messages=[{
                "role": "user",
                "content": _GROK_X_PROMPT.format(query=query, max_posts=max_posts),
            }],
            temperature=0.1,
            max_tokens=800,
            response_format={"type": "json_object"},
        )
        raw  = resp.choices[0].message.content or "[]"

        # Grok retourne parfois {"posts": [...]} ou directement [...]
        parsed = _json.loads(raw)
        posts  = parsed if isinstance(parsed, list) else parsed.get("posts", [])

        now = datetime.now(tz=timezone.utc)
        for p in posts:
            text = p.get("text", "").strip()
            if not text:
                continue
            engagement = p.get("engagement", "low")
            impact     = "high" if engagement == "high" else ("medium" if engagement == "medium" else "low")
            items.append(NewsItem(
                headline=text,
                source="grok_x",
                timestamp=now,
                impact=impact,
                currency=pair,
            ))

        _cache.set(cache_key, items)
        logger.info(f"[Scraper] Grok X '{pair}' ({query}): {len(items)} posts")

    except Exception as exc:
        logger.warning(f"[Scraper] Grok X échoué pour {pair}: {exc}")

    return items


# ──────────────────────────────────────────────────────────────
# Interface publique
# ──────────────────────────────────────────────────────────────

class NewsScraper:
    """
    Agrège les nouvelles de plusieurs sources pour un instrument donné.

    Variables d'environnement :
      GROK_API_KEY   — clé xAI (X posts + sentiment LLM)
      GROK_MODEL     — modèle Grok (défaut : grok-3-mini)
      NEWS_API_KEY   — NewsAPI (optionnel)
    """

    def __init__(self):
        self.grok_api_key = os.getenv("GROK_API_KEY", "")
        self.grok_model   = os.getenv("GROK_MODEL", _GROK_MODEL_FAST)
        self.news_api_key = os.getenv("NEWS_API_KEY", "")

    def fetch(self, pair: str, hours_ahead: int = 6) -> List[NewsItem]:
        """
        Récupère et fusionne les nouvelles pour une paire.
        Retourne une liste triée par timestamp décroissant.
        """
        currencies = PAIR_TO_CURRENCIES.get(pair.upper(), ["USD"])
        items: List[NewsItem] = []

        # ── ForexFactory (calendrier éco) ──
        ff_items = _scrape_forexfactory(hours_ahead=hours_ahead)
        for item in ff_items:
            if not item.currency or any(c.upper() in item.currency.upper() for c in currencies):
                items.append(item)

        # ── NewsAPI ──
        if self.news_api_key:
            query = " OR ".join(currencies[:3])
            items.extend(_fetch_newsapi(query, self.news_api_key))

        # ── Posts X via Grok (remplace Tweepy) ──
        if self.grok_api_key:
            items.extend(_fetch_x_via_grok(pair, self.grok_api_key, self.grok_model))

        # Tri et déduplication
        seen: set = set()
        unique: List[NewsItem] = []
        for it in sorted(items, key=lambda x: x.timestamp, reverse=True):
            if it.uid not in seen:
                seen.add(it.uid)
                unique.append(it)

        logger.info(f"[Scraper] {pair} → {len(unique)} items uniques")
        return unique

    def headlines_for_sentiment(self, pair: str, max_items: int = 30) -> List[str]:
        return [it.headline for it in self.fetch(pair)[:max_items]]

    def high_impact_events(self, pair: str) -> List[NewsItem]:
        return [it for it in self.fetch(pair) if it.impact == "high"]
