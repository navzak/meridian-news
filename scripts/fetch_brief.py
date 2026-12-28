#!/usr/bin/env python3
"""Fetch & rank twice-daily Meridian editions (pre-built 06:15 & 20:40 IST for 06:45 AM & 9:00 PM reading).

- 13/13 preferred sources + 25 diverse geopolitical vantage-point alternate outlets.
- Editorial noise filter removes local crime/viral/lifestyle clutter.
- Story-geography classifier keeps global stories reported by Indian papers in International.
- Vantage-point matching prioritizes opposing/distinct regional perspectives per story arena.
- Token-similarity ongoing memory tracks unfolding storylines across editions automatically.
- Invokes optional Gemini editorial synthesis (scripts/synthesize_brief.py) when GEMINI_API_KEY is set.
- Strictly copyright-safe: never scrapes third-party publisher images; uses Meridian Studio artwork only.
- Zero third-party Python dependencies (stdlib only).
"""
from __future__ import annotations

import collections
import concurrent.futures
import datetime as dt
import email.utils
import hashlib
import json
import math
import pathlib
import re
import sys
import urllib.request
import xml.etree.ElementTree as ET
from html import unescape

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import synthesize_brief  # noqa: E402

CONFIG_PATH = ROOT / "feeds.config.json"
OUT_PATH = ROOT / "data" / "latest.json"
STATE_PATH = ROOT / "data" / "state.json"
THREADS_PATH = ROOT / "data" / "ongoing_threads.json"
IST = dt.timezone(dt.timedelta(hours=5, minutes=30))
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0 Safari/537.36"

SUBTOPIC_LABELS = {
    "india": "India & Defence",
    "international": "International",
    "economy": "Economy & Macro",
    "industrial": "Industrial · India & Global",
    "aviation": "Aviation & Travel",
    "markets": "Markets",
    "tech": "Tech & Auto",
    "culture": "Sci · Film · Sport",
}

SEGMENT_RULES = {
    "semiconductor": ("semiconductor", "semicon", "wafer", "fab", "foundry", "osat", "chip", "chips", "lithography"),
    "pharma": ("pharmaceutical", "pharma", "biotech", "drugmaker", "api", "vaccine", "clinical trial"),
    "datacentre": ("data centre", "data center", "hyperscale", "colocation", "server rack", "ai campus"),
    "steel": ("steel", "blast furnace", "iron ore", "aluminium", "aluminum", "smelter", "alloy"),
    "nuclear": ("nuclear", "smr", "reactor", "uranium", "thorium", "npcil", "bsmr"),
    "oilgas": ("oil & gas", "oil and gas", "refinery", "lng", "gas pipeline", "oil pipeline", "petroleum", "crude", "upstream"),
    "power": ("power plant", "power grid", "transmission", "turbine", "thermal power", "substation", "electricity", "solar power", "renewable"),
    "manufacturing": ("manufacturing", "industrial", "factory", "plant", "pli", "capex", "engineering"),
}

NOISE_PATTERNS = [
    r"\bmarries \d+ times\b",
    r"\bdupes? husband",
    r"\bmarriage fraud\b",
    r"\bhoroscope\b",
    r"\bzodiac\b",
    r"\bastrology\b",
    r"\brecipe[s]?\b",
    r"\bbig[g]? boss\b",
    r"\binstagram reel",
    r"\bviral video\b",
    r"\bmurdered?\b",
    r"\braped?\b",
    r"\bgang.?rape\b",
    r"\bstabbed\b",
    r"\bmolest",
    r"\bkidnap",
    r"\brobbery\b",
    r"\bchain.?snatch",
    r"\bsuicide\b",
    r"\bbody found\b",
    r"\bdrunk driv",
    r"\bwedding\b",
    r"\bbirthday wish",
    r"\blifestyle\b",
    r"\bskincare\b",
    r"\bfashion tip",
    r"\bwordle\b",
    r"\bcrossword\b",
    r"\bquiz\b",
    r"\bcheck lucky\b",
    r"\bpunished? .*wife\b",
    r"\bman arrested\b",
    r"\bwoman arrested\b",
    r"\baccused arrested\b",
    r"\btechie'?s? murder\b",
    r"\bdrug trafficker\b",
    r"\bsex racket\b",
    r"\brapper'?s? concert\b",
    r"\bcrowd crush at .*concert\b",
    r"\btoday'?s? gold rate\b",
    r"\bgold rate today\b",
    r"\bends life\b",
    r"\bshot dead\b(?!.*(bangladesh|border|soldier|terrorist|militant|police encounter))",
    r"\banswer key\b",
    r"\bpariksha pe charcha\b",
    r"\bmba interview\b",
    r"\bcat 20\d{2}\b",
    r"\bctet 20\d{2}\b",
    r"\bugc net\b",
    r"\bmrs\.? india\b",
    r"\bforced marriage\b",
    r"\brapido driver\b",
    r"\bextortion\b",
    r"\bselling baby\b",
    r"\blorry crash\b",
    r"\bblood pressure medicine\b",
    r"\bparrots? mimic\b",
    r"\bmost anticipated movies\b",
    r"\bbest works of fiction\b",
    r"\bbroker'?s call\b",
    r"\btaking stock of\b",
]
NOISE_RE = re.compile("|".join(NOISE_PATTERNS), re.IGNORECASE)

GLOBAL_GEO_TERMS = (
    "russia", "russian", "ukraine", "ukrainian", "kyiv", "moscow", "kremlin", "putin",
    "finland", "nato", "europe", "european", "germany", "france", "macron", "uk", "britain",
    "britons", "london", "china", "chinese", "beijing", "xi jinping", "taiwan", "taipei",
    "japan", "tokyo", "korea", "seoul", "pyongyang", "usa", "u.s.", "united states", "trump",
    "white house", "pentagon", "us congress", "u.s. congress", "fed", "wall street", "canada", "mexico", "brazil",
    "israel", "israeli", "gaza", "hamas", "hezbollah", "iran", "iranian", "tehran", "irgc",
    "hormuz", "yemen", "houthi", "syria", "lebanon", "iraq", "saudi", "uae", "qatar", "turkey",
    "nigeria", "cameroon", "ecuador", "serbia", "belgrade", "somalia", "sudan", "ethiopia", "cuba", "cuban", "havana", "congo", "kinshasa", "kuwait", "africa", "kenya", "egypt", "venezuela", "haiti", "peru", "colombia", "mexico", "brazil", "chile", "argentina", "sweden", "norway", "poland", "spain", "italy", "australia", "sydney", "singapore",
    "indonesia", "myanmar", "thailand", "philippines", "vietnam", "bangladesh", "hasina",
    "dhaka", "sri lanka", "nepal", "afghanistan", "taliban", "pakistan", "islamabad", "united nations",
    "united nations", "wto", "imf", "g7", "g20", "brics", "global", "world",
)

STOPWORDS = {
    "the", "and", "for", "that", "with", "from", "this", "will", "have", "has",
    "are", "was", "were", "been", "being", "about", "after", "over", "under",
    "into", "onto", "amid", "says", "said", "say", "new", "more", "most", "out",
    "not", "but", "who", "what", "when", "where", "why", "how", "can", "may",
    "could", "would", "should", "than", "then", "also", "just", "its", "his",
    "her", "their", "our", "your", "you", "they", "them", "she", "him", "all",
    "any", "one", "two", "three", "four", "five", "year", "years", "day", "days",
    "week", "month", "time", "first", "last", "next", "back", "like", "make",
    "makes", "made", "take", "takes", "get", "gets", "got", "set", "sets", "top",
    "big", "now", "here", "there", "some", "many", "much", "very", "such", "only",
    "even", "still", "down", "high", "low", "off", "per", "via", "news", "report",
    "reports", "reported", "latest", "live", "update", "updates", "watch", "video",
    "india", "indian", "world", "global", "today", "ahead", "against", "between",
    "during", "through", "before", "around", "million", "billion", "crore", "lakh",
    "percent", "market", "markets", "government", "govt", "state", "states", "police",
    "check", "full", "list", "know", "here", "read", "story", "explained",
}

VANTAGE_PRIORITY = {
    "ukraine_europe": ["ukraine", "russia_ind", "russia_state", "europe", "uk", "westasia_gulf", "us"],
    "china_eastasia": ["china_state", "taiwan", "hongkong", "japan", "korea", "seasia", "indopacific", "us"],
    "west_asia": ["westasia_gulf", "israel", "westasia_regional", "europe", "uk", "us", "india"],
    "india_policy": ["uk", "westasia_gulf", "europe", "hongkong", "india_biz", "india", "indopacific"],
    "global_general": ["uk", "europe", "westasia_gulf", "hongkong", "us", "indopacific", "seasia", "india_biz"],
}

RDF_NS = "{http://purl.org/rss/1.0/}"


def _has_kw(blob: str, kw: str) -> bool:
    term = kw.strip().lower()
    if not term:
        return False
    return bool(re.search(rf"(?<![a-z0-9]){re.escape(term)}(?![a-z0-9])", blob))


DEVANAGARI_RE = re.compile(r"[\u0900-\u097F]")
BEAT_NAMES = {"Parliament & Policy", "Defence & Mil-Aviation", "Industry & Capex", "Aerospace Wire", "Research & White Papers"}
PREFERRED_NAMES = {
    "The Hindu", "The Indian Express", "Business Standard", "Mint", "BusinessLine",
    "NDTV", "Malayala Manorama", "Frontline", "Bloomberg", "Financial Times",
    "WSJ", "CNN", "TIME",
}
SOURCE_ALIASES = {
    "livemint": "Mint",
    "mint": "Mint",
    "the economic times": "Economic Times",
    "economic times": "Economic Times",
    "the hindu businessline": "BusinessLine",
    "businessline": "BusinessLine",
    "the times of india": "Times of India",
    "times of india": "Times of India",
    "indian express": "The Indian Express",
    "the indian express": "The Indian Express",
    "business standard": "Business Standard",
    "hindustan times": "Hindustan Times",
    "the telegraph": "Telegraph India",
    "telegraph india": "Telegraph India",
    "bbc": "BBC News",
    "financial times": "Financial Times",
}


def _canon_source(raw_name: str, fallback: str) -> str:
    s = (raw_name or "").strip()
    if not s:
        return fallback
    low = s.lower()
    if low.startswith(("http://", "https://", "www.")) or re.search(r"\.[a-z]{2,4}(/|$)", low):
        return fallback
    return SOURCE_ALIASES.get(low, s)


def _is_noise(title: str, dek: str) -> bool:
    # Drop Devanagari/non-English releases in the English digest
    if DEVANAGARI_RE.search(title):
        return True
    blob = f"{title} {dek}".replace("\u2019", "'").replace("\u2018", "'")
    low = blob.lower()
    if re.search(r"\b(answer key|today's gold rate|gold rate today|mba interview|cat 20\d\d|ctet 20\d\d|ugc net|mrs\.? india|pariksha pe charcha)\b", low):
        return True
    if any(_has_kw(low, k) for k in ("parliament", "lok sabha", "rajya sabha", "supreme court", "cabinet", "bill", "military", "army", "iaf", "navy", "ceasefire", "missile", "sanction", "tariff", "rbi", "gdp")):
        return False
    return bool(NOISE_RE.search(blob))


def _detect_arena(title: str, dek: str, topic: str) -> str:
    blob = f"{title} {dek}".lower()
    if any(_has_kw(blob, k) for k in ("ukraine", "kyiv", "russia", "russian", "moscow", "putin", "finland", "nato", "belarus", "kremlin", "europe", "germany", "france")):
        return "ukraine_europe"
    if any(_has_kw(blob, k) for k in ("china", "beijing", "taiwan", "taipei", "south china sea", "xi jinping", "japan", "tokyo", "korea", "seoul", "pyongyang", "asean", "quad")):
        return "china_eastasia"
    if any(_has_kw(blob, k) for k in ("israel", "gaza", "hamas", "iran", "tehran", "hormuz", "irgc", "hezbollah", "yemen", "houthi", "lebanon", "syria", "saudi", "qatar", "uae", "west asia", "middle east")):
        return "west_asia"
    if topic in ("india", "industrial", "economy") and not any(_has_kw(blob, k) for k in ("trump", "fed", "ecb", "us", "wall street")):
        return "india_policy"
    return "global_general"


def detect_segments(title: str, dek: str) -> list[str]:
    blob = f"{title} {dek}".lower()
    hits = [seg for seg, kws in SEGMENT_RULES.items() if any(_has_kw(blob, k) for k in kws)]
    return hits[:3]


def pick_safe_visual(topic: str, title: str, dek: str) -> str:
    blob = f"{title} {dek}".lower()
    if topic == "india" and any(_has_kw(blob, k) for k in ("parliament", "lok sabha", "rajya sabha", "winter session", "cabinet", "supreme court", "bill")):
        return "./assets/editorial/macro.jpg"
    if topic == "markets":
        return "./assets/editorial/markets.jpg"
    if topic == "economy" and not any(_has_kw(blob, k) for k in ("nuclear", "power plant", "refinery", "lng")):
        return "./assets/editorial/macro.jpg"
    if any(_has_kw(blob, k) for k in ("nuclear", "smr", "reactor", "uranium", "power plant", "power grid", "transmission", "thermal power", "refinery", "lng", "gas pipeline", "oil pipeline")):
        return "./assets/editorial/industrial_energy.jpg"
    if any(_has_kw(blob, k) for k in ("steel", "blast furnace", "aluminium", "smelter", "data centre", "data center", "hyperscale", "foundry", "wafer", "osat", "semicon", "semiconductor")):
        return "./assets/editorial/industrial_steel_dc.jpg"
    if any(_has_kw(blob, k) for k in ("hormuz", "oil tanker", "naval", "strait", "maritime", "crude oil", "oil ship")):
        return "./assets/editorial/maritime.jpg"
    if any(_has_kw(blob, k) for k in ("tejas", "iaf", "fighter", "rafale", "air force", "amca", "military aviation", "missile", "airspace", "airstrike", "drone", "strikes on ukraine")):
        return "./assets/tejas.jpg"
    if any(_has_kw(blob, k) for k in ("airbus", "boeing", "embraer", "comac", "c919", "aircraft", "airline", "airport", "flight", "flights", "digiyatra", "spicejet", "indigo", "akasa")):
        return "./assets/aerospace.jpg"
    if any(_has_kw(blob, k) for k in ("railway", "railways", "rail line", "train", "metro rail", "metro line", "expressway", "vande bharat", "highway")):
        return "./assets/editorial/rail.jpg"
    if any(_has_kw(blob, k) for k in ("isro", "navic", "satellite", "rocket", "nasa", "moon mission", "spacecraft", "space mission")):
        return "./assets/editorial/space.jpg"
    if any(_has_kw(blob, k) for k in ("movie", "film", "cinema", "box office", "actor", "bollywood")):
        return "./assets/editorial/cinema.jpg"
    if any(_has_kw(blob, k) for k in ("ev", "electric vehicle", "tesla", "automotive", "car", "robot", "autonomous")):
        return "./assets/editorial/auto_robotics.jpg"
    if any(_has_kw(blob, k) for k in ("chip", "chips", "semiconductor", "nvidia", "broadcom", "amd", "ai", "openai", "anthropic", "gpu")):
        return "./assets/editorial/ai_chips.jpg"
    if any(_has_kw(blob, k) for k in ("nifty", "sensex", "s&p", "stock", "stocks", "equity", "equities", "wall street", "fpi", "investors", "rally")):
        return "./assets/editorial/markets.jpg"
    if any(_has_kw(blob, k) for k in ("fta", "trade", "tariff", "wto", "unctad", "g20", "export", "summit", "ceasefire", "truce", "nato", "diplomacy")):
        return "./assets/trade.jpg"
    if topic == "industrial":
        return "./assets/editorial/industrial_steel_dc.jpg"
    if topic == "markets":
        return "./assets/editorial/markets.jpg"
    if topic == "aviation":
        return "./assets/aerospace.jpg"
    if topic == "tech":
        return "./assets/editorial/ai_chips.jpg"
    if topic == "international":
        return "./assets/trade.jpg"
    if topic == "culture":
        return "./assets/editorial/cinema.jpg"
    return "./assets/editorial/macro.jpg"


def latest_edition_boundary(now_ist: dt.datetime) -> tuple[dt.datetime, str, str]:
    """Return (boundary_dt_ist, edition_name, edition_id) for 06:15 & 20:40 IST (ready before 6:45 AM & 9 PM)."""
    t_am = now_ist.replace(hour=5, minute=45, second=0, microsecond=0)
    t_pm = now_ist.replace(hour=19, minute=40, second=0, microsecond=0)
    if now_ist >= t_pm:
        return t_pm, "evening", f"{now_ist.strftime('%Y-%m-%d')}-pm"
    if now_ist >= t_am:
        return t_am, "morning", f"{now_ist.strftime('%Y-%m-%d')}-am"
    prev_pm = t_pm - dt.timedelta(days=1)
    return prev_pm, "evening", f"{prev_pm.strftime('%Y-%m-%d')}-pm"


def clean_html(raw: str) -> str:
    text = unescape(unescape(raw or ""))
    text = text.replace("\xa0", " ")
    text = re.sub(r"<[^>]+>", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def parse_pubdate(raw: str) -> dt.datetime | None:
    if not raw:
        return None
    try:
        parsed = email.utils.parsedate_to_datetime(raw)
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=dt.timezone.utc)
        return parsed.astimezone(IST)
    except Exception:
        pass
    try:
        iso = dt.datetime.fromisoformat(raw.replace("Z", "+00:00"))
        if iso.tzinfo is None:
            iso = iso.replace(tzinfo=dt.timezone.utc)
        return iso.astimezone(IST)
    except Exception:
        return None


def fetch_bytes(url: str, timeout: int = 8, max_bytes: int = 1_400_000) -> bytes | None:
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": UA,
            "Accept": "application/rss+xml, application/xml, text/xml, */*",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.read(max_bytes)
    except Exception:
        return None


def load_json(path: pathlib.Path, default):
    if not path.exists():
        return default
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return default


def classify(title: str, dek: str, region: str, topic_rules: dict[str, list[str]]) -> str:
    """Classify by STORY geography and content, never blindly by publisher country."""
    blob = f"{title} {dek}".lower()
    scores: dict[str, int] = {}
    for topic, keywords in topic_rules.items():
        s = sum(1 for kw in keywords if _has_kw(blob, kw))
        if s > 0:
            scores[topic] = s

    # Strip trailing "from india"/"in india" when judging whether a foreign leader story is really global
    india_blob = re.sub(r"\bfrom india\b", "", blob)
    mentions_global = any(_has_kw(blob, g) for g in GLOBAL_GEO_TERMS)
    mentions_india = any(_has_kw(india_blob, k) for k in ("india", "indian", "modi", "delhi", "mumbai", "bengaluru", "chennai", "kolkata", "kerala", "punjab", "gujarat", "odisha", "assam", "kashmir", "meghalaya", "telangana", "tamil nadu", "rbi", "sebi", "isro", "iaf", "hal", "parliament", "lok sabha", "rajya sabha", "supreme court", "nifty", "sensex", "rupee", "indian national congress", "tpcc"))
    # Avoid classifying "taking stock of..." as Markets or "gold outlook" as Economy
    if "taking stock" in blob and "markets" in scores:
        scores["markets"] = max(0, scores["markets"] - 2)
    if any(_has_kw(blob, k) for k in ("ipo", "share buyback", "buyback", "gold price", "gold may", "gold, silver")):
        scores["markets"] = scores.get("markets", 0) + 3
        if "industrial" in scores:
            scores["industrial"] = max(0, scores["industrial"] - 2)

    if scores:
        # Boost specific high-value beats slightly over generic 'india'
        for t_boost in ("industrial", "aviation", "economy", "markets", "tech"):
            if t_boost in scores:
                scores[t_boost] += 1
        if mentions_global and not mentions_india:
            scores["international"] = scores.get("international", 0) + 3
            if "india" in scores:
                scores["india"] = max(0, scores["india"] - 2)
        best = max(scores.items(), key=lambda kv: kv[1])[0]
        if best == "india" and mentions_global and not mentions_india:
            return "international"
        return best

    if mentions_global and not mentions_india:
        return "international"
    return "india" if (region == "India" and mentions_india) else ("international" if mentions_global else ("india" if region == "India" else "international"))


def _topic_tokens(title: str, dek: str = "") -> set[str]:
    text = f"{title} {dek}".lower()
    raw = re.findall(r"[a-z0-9]{3,}", text)
    out = set()
    for w in raw:
        if w in STOPWORDS or w.isdigit():
            continue
        if len(w) > 5 and w.endswith("s") and not w.endswith("ss"):
            w = w[:-1]
        out.add(w)
    return out


def parse_feed(xml_bytes: bytes, source_name: str, region: str, vantage: str = "", limit: int = 20) -> list[dict]:
    items: list[dict] = []
    try:
        root = ET.fromstring(xml_bytes)
    except ET.ParseError:
        return items

    nodes = root.findall(".//item") or root.findall(f".//{RDF_NS}item")
    for node in nodes[:limit]:
        title = clean_html(node.findtext("title") or node.findtext(f"{RDF_NS}title") or "")
        link = (node.findtext("link") or node.findtext(f"{RDF_NS}link") or "").strip()
        desc_raw = node.findtext("description") or node.findtext(f"{RDF_NS}description") or ""
        desc = clean_html(desc_raw)
        pub_raw = (node.findtext("pubDate") or node.findtext("{http://purl.org/dc/elements/1.1/}date") or "").strip()
        pub_dt = parse_pubdate(pub_raw)
        if not title or not link:
            continue

        eff_source = source_name
        # Clean Google News RSS suffix ("Headline - The Hindu") & keep real publisher name on beat feeds
        if "news.google.com" in link and " - " in title:
            head, tail = title.rsplit(" - ", 1)
            if 2 <= len(tail.strip()) <= 40:
                title = head.strip()
                if source_name in BEAT_NAMES:
                    eff_source = _canon_source(tail.strip(), source_name)
                else:
                    eff_source = _canon_source(source_name, source_name)
        elif " - " in title and title.endswith(source_name):
            title = title[: -(len(source_name) + 3)].strip()
        else:
            eff_source = _canon_source(eff_source, source_name)
        if "news.google.com" in link and (len(desc) < 15 or desc.lower().startswith(title[:20].lower())):
            desc = ""

        # Suppress redundant descriptions that merely echo the title
        norm_title = re.sub(r"[^a-z0-9]+", "", title.lower())
        norm_desc = re.sub(r"[^a-z0-9]+", "", desc.lower())
        if not desc or norm_desc == norm_title or (norm_desc.startswith(norm_title) and len(norm_desc) - len(norm_title) < 14):
            real_dek = ""
        else:
            real_dek = desc

        uid = hashlib.sha1(link.encode("utf-8")).hexdigest()[:12]
        items.append(
            {
                "id": f"live-{uid}",
                "source": eff_source,
                "beat_feed": source_name,
                "region": region,
                "vantage": vantage,
                "title": title,
                "dek": real_dek,
                "url": link,
                "published": pub_dt.isoformat() if pub_dt else pub_raw,
                "_dt": pub_dt,
            }
        )
    return items


def _fetch_feed_batch(sources_cfg: list[dict], max_items_per_feed: int = 25, timeout: int = 8) -> tuple[list[dict], list[str]]:
    tasks = []
    for src in sources_cfg:
        for feed_url in src["feeds"]:
            tasks.append((src["name"], src["region"], src.get("vantage", ""), feed_url))

    def _run_one(t):
        name, region, vantage, url = t
        raw = fetch_bytes(url, timeout=timeout)
        if not raw:
            return (name, [])
        return (name, parse_feed(raw, name, region, vantage=vantage, limit=max_items_per_feed))

    all_items: list[dict] = []
    active: list[str] = []
    seen_active: set[str] = set()
    with concurrent.futures.ThreadPoolExecutor(max_workers=14) as ex:
        for name, items in ex.map(_run_one, tasks):
            if items:
                all_items.extend(items)
                if name not in seen_active:
                    seen_active.add(name)
                    active.append(name)
    return all_items, active


def _build_alt_matches(
    primary_title: str,
    primary_dek: str,
    primary_source: str,
    arena: str,
    alt_pool: list[dict],
    idf: dict[str, float],
    max_alts: int = 4,
) -> list[dict]:
    p_toks = _topic_tokens(primary_title, primary_dek[:180])
    if len(p_toks) < 3:
        return []
    p_title_toks = _topic_tokens(primary_title)
    p_norm = re.sub(r"[^a-z0-9]+", "", primary_title.lower())[:56]
    desired_vantages = VANTAGE_PRIORITY.get(arena, VANTAGE_PRIORITY["global_general"])

    scored = []
    for alt in alt_pool:
        if alt["source"] == primary_source or alt["_norm"] == p_norm:
            continue
        shared_title = p_title_toks & alt["_title_tokens"]
        shared = p_toks & alt["_tokens"]
        if len(shared_title) < 2 and len(shared) < 4:
            continue
        if len(shared) < 3:
            continue
        idf_sum = sum(idf.get(w, 1.0) for w in shared)
        title_idf = sum(idf.get(w, 1.0) for w in shared_title)
        union_len = len(p_toks | alt["_tokens"])
        jaccard = len(shared) / union_len if union_len else 0.0
        # Country/entity compatibility guard: never fuse two DIFFERENT named countries!
        key_countries = ("japan", "india", "china", "russia", "ukraine", "finland", "bangladesh", "cuba", "israel", "iran", "yemen", "sudan", "ethiopia", "korea", "taiwan", "pakistan", "somalia", "hong kong", "telangana", "kerala", "delhi", "mumbai", "seoul")
        p_low = f"{primary_title} {primary_dek[:120]}".lower()
        a_low = f"{alt['title']} {alt['dek'][:120]}".lower()
        p_c = {c for c in key_countries if _has_kw(p_low, c)}
        a_c = {c for c in key_countries if _has_kw(a_low, c)}
        if p_c and a_c and not (p_c & a_c):
            continue
        if len(shared_title) < 3 and jaccard < 0.20:
            continue
        if not (
            (title_idf >= 9.5 and len(shared_title) >= 2 and jaccard >= 0.19)
            or (idf_sum >= 13.5 and jaccard >= 0.20)
            or (len(shared_title) >= 3 and jaccard >= 0.22)
        ):
            continue

        # Strong boost for outlets matching the story's geopolitical vantage-point list
        v = alt.get("vantage", "")
        v_bonus = 0.0
        if v in desired_vantages:
            v_bonus = max(0.5, 4.0 - desired_vantages.index(v) * 0.45)
        scored.append((title_idf + idf_sum * 0.45 + v_bonus, alt))

    scored.sort(key=lambda x: x[0], reverse=True)
    picked: list[dict] = []
    used_sources: set[str] = set()
    used_vantages: set[str] = set()

    # Pass 1: maximize DISTINCT geopolitical vantage points first
    for _, alt in scored:
        if alt["source"] in used_sources:
            continue
        vk = alt.get("vantage") or alt["region"].split("·")[0].strip()
        if vk in used_vantages:
            continue
        picked.append(alt)
        used_sources.add(alt["source"])
        used_vantages.add(vk)
        if len(picked) >= max_alts:
            break

    # Pass 2: fill remaining slots with distinct outlets
    if len(picked) < max_alts:
        for _, alt in scored:
            if alt["source"] in used_sources:
                continue
            picked.append(alt)
            used_sources.add(alt["source"])
            if len(picked) >= max_alts:
                break

    return picked


def _storyline_key(title: str, dek: str = "") -> str:
    """Canonical storyline key so two differently worded pieces on the same event never hog Top Brief."""
    blob = f"{title} {dek}".lower()
    rules = [
        ("cuba-us", ("cuba", "cuban")),
        ("trump-chip-bill", ("chip", "export control", "chips act"), ("trump", "china", "bill")),
        ("hasina-bangladesh", ("hasina", "bangladesh")),
        ("finland-russia-airspace", ("finland", "finnish"), ("russia", "russian", "missile", "airspace")),
        ("kyiv-ukraine-strikes", ("kyiv", "ukraine"), ("missile", "drone", "attack", "strike")),
        ("israel-hezbollah", ("israel", "israeli"), ("hezbollah", "lebanon")),
        ("saudi-yemen-houthi", ("yemen", "houthi")),
        ("sudan-ethiopia", ("sudan", "ethiopia")),
        ("hormuz-iran-tanker", ("hormuz", "irgc"), ("tanker", "ship", "mine", "strait")),
        ("smfg-yes-bank", ("smfg", "smbc"), ("yes bank",)),
        ("bank-cyber-india", ("cyber security", "cyber risk", "cybersecurity", "cyber incident"), ("bank", "banks", "rbi", "axis")),
        ("us-somalia-remittance", ("somalia", "remittance")),
        ("japan-minister-takaichi", ("takaichi", "japan"), ("minister", "quit", "resign")),
        ("meghalaya-coal-mine", ("meghalaya",), ("coal mine", "mine", "blast")),
        ("bandipora-avalanche", ("bandipora", "gurez"), ("avalanche",)),
    ]
    for rule in rules:
        key = rule[0]
        if all(any(_has_kw(blob, kw) for kw in group) for group in rule[1:]):
            return key
    return ""

def _match_ongoing_thread(title: str, dek: str, prior_threads: dict[str, list[dict]], idf: dict[str, float], current_edition_id: str) -> str | None:
    """Match unfolding storylines automatically against prior editions via token similarity."""
    t_toks = _topic_tokens(title)
    if len(t_toks) < 3:
        return None
    best_tid = None
    best_score = 0.0
    for tid, entries in prior_threads.items():
        if not entries:
            continue
        older = [e for e in entries if e.get("edition_id") and e.get("edition_id") != current_edition_id]
        if not older:
            continue
        latest_txt = older[0].get("text", "")
        e_toks = _topic_tokens(latest_txt)
        shared = t_toks & e_toks
        if len(shared) < 3:
            continue
        s_idf = sum(idf.get(w, 1.0) for w in shared)
        union_n = len(t_toks | e_toks)
        jacc = len(shared) / union_n if union_n else 0.0
        if s_idf >= 11.5 and jacc >= 0.28 and s_idf > best_score:
            best_score = s_idf
            best_tid = tid
    return best_tid


def _importance_score(story: dict, now_ist: dt.datetime, pub_dt: dt.datetime | None) -> float:
    score = 0.0
    # Cross-source coverage & geopolitical diversity
    angles = (story.get("perspectives") or {}).get("angles") or []
    if len(angles) >= 2:
        score += 4.5 + min(len(angles) - 1, 4) * 3.2
    # Ongoing storyline continuity
    if story.get("status") == "ongoing":
        score += 6.0
    # User's core subject priority (boost Parliament, Defence/Mil-Aviation, Industrial & Aerospace)
    topic_weights = {
        "international": 3.0,
        "industrial": 5.0,
        "aviation": 4.6,
        "economy": 4.5,
        "markets": 4.0,
        "tech": 3.5,
        "india": 3.2,
        "culture": 1.8,
    }
    score += topic_weights.get(story.get("topic", ""), 1.5)
    blob_l = (story.get("title", "") + " " + story.get("dek", "")).lower()
    if any(_has_kw(blob_l, k) for k in ("parliament", "lok sabha", "rajya sabha", "debate", "winter session", "cabinet", "supreme court", "bill", "tejas", "iaf", "rafale", "drdo", "amca", "rbi", "mpc", "gdp", "cpi", "boeing", "airbus", "embraer", "comac", "indigo", "air india")):
        score += 4.5
    if any(_has_kw(blob_l, k) for k in ("chilli", "hot sauce", "mann ki baat", "concert", "boat capsizes", "crowd crush")):
        score -= 4.0
    # Industrial focus segment bonus
    score += len(story.get("segments") or []) * 2.2
    # Rich description & preferred-source quality
    if story.get("isBeatFeed"):
        score += 3.0  # Do not penalize Google News beat feeds for empty RSS descriptions
    elif len(story.get("dek") or "") >= 80:
        score += 2.2
    elif len(story.get("dek") or "") >= 35:
        score += 1.0
    if story.get("source") in ("Financial Times", "Bloomberg", "WSJ", "Mint", "BusinessLine", "Business Standard", "The Hindu", "The Indian Express"):
        score += 1.5
    # Freshness decay
    if pub_dt is not None:
        age_h = max(0.0, (now_ist - pub_dt).total_seconds() / 3600.0)
        score += max(0.0, 3.0 - age_h * 0.22)
    return round(score, 2)


def run_fetch(lookback_hours: int = 18) -> dict:
    cfg = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
    now_ist = dt.datetime.now(IST)
    boundary, edition, edition_id = latest_edition_boundary(now_ist)

    threads_raw = load_json(THREADS_PATH, {})
    prior_threads: dict[str, list[dict]] = {
        k: v for k, v in threads_raw.items() if isinstance(v, list) and v
    }
    updated_threads: dict[str, list[dict]] = {k: list(v) for k, v in prior_threads.items()}
    cutoff = now_ist - dt.timedelta(hours=lookback_hours)

    # Fetch 13 preferred sources + 25 geopolitical vantage-point outlets in parallel
    primary_raw, active_sources = _fetch_feed_batch(cfg["sources"], max_items_per_feed=20, timeout=8)
    alt_cfg = cfg.get("alternate_sources", [])
    alt_raw, active_alt_sources = _fetch_feed_batch(alt_cfg, max_items_per_feed=45, timeout=8) if alt_cfg else ([], [])

    # Build deduplicated alternate pool
    alt_cutoff = now_ist - dt.timedelta(hours=max(lookback_hours, 24))
    alt_pool: list[dict] = []
    seen_alt_norm: set[str] = set()
    df_counts: collections.Counter[str] = collections.Counter()
    for a in alt_raw:
        adt = a.pop("_dt")
        if adt is not None and adt < alt_cutoff:
            continue
        anorm = re.sub(r"[^a-z0-9]+", "", a["title"].lower())[:56]
        if anorm in seen_alt_norm:
            continue
        seen_alt_norm.add(anorm)
        a["source"] = _canon_source(a.get("source", ""), "Wire")
        a["_norm"] = anorm
        a["_title_tokens"] = _topic_tokens(a["title"])
        a["_tokens"] = _topic_tokens(a["title"], a["dek"][:180])
        df_counts.update(a["_tokens"])
        alt_pool.append(a)

    # Deduplicate + noise-filter primary preferred stories
    seen_titles: set[str] = set()
    primary_items: list[dict] = []
    noise_dropped = 0
    for item in primary_raw:
        pub_dt = item.pop("_dt")
        if pub_dt is not None and pub_dt < cutoff:
            continue
        if _is_noise(item["title"], item["dek"]):
            noise_dropped += 1
            continue
        norm = re.sub(r"[^a-z0-9]+", "", item["title"].lower())[:60]
        if norm in seen_titles:
            continue
        seen_titles.add(norm)
        item["_dt"] = pub_dt
        df_counts.update(_topic_tokens(item["title"], item["dek"][:180]))
        primary_items.append(item)

    total_docs = max(1, len(alt_pool) + len(primary_items))
    idf = {tok: math.log((total_docs + 1) / (df + 1)) + 1.0 for tok, df in df_counts.items()}

    fresh: list[dict] = []
    multi_view_count = 0
    for item in primary_items:
        pub_dt = item.pop("_dt")
        beat = item.get("beat_feed", "")
        topic = classify(item["title"], item["dek"], item["region"], cfg["topics"])
        if beat == "Parliament & Policy":
            topic = "india"
        elif beat == "Defence & Mil-Aviation":
            topic = "india"
        elif beat == "Industry & Capex":
            topic = "industrial"
        elif beat == "Aerospace Wire":
            topic = "aviation"
        elif beat == "Research & White Papers":
            topic = "economy"
        arena = _detect_arena(item["title"], item["dek"], topic)
        pub_label = pub_dt.strftime("%d %b, %H:%M IST") if pub_dt else now_ist.strftime("%d %b IST")
        img_path = pick_safe_visual(topic, item["title"], item["dek"])
        segments = detect_segments(item["title"], item["dek"])

        # Dynamic cross-edition ongoing storyline matching
        tid = _match_ongoing_thread(item["title"], item["dek"], prior_threads, idf, edition_id)
        prior_entries = prior_threads.get(tid, []) if tid else []
        prior_other_ed = [e for e in prior_entries if e.get("edition_id") and e.get("edition_id") != edition_id]
        status = "ongoing" if (tid and prior_other_ed) else "new"

        details_obj = {}
        if pub_label:
            details_obj["whenWhere"] = pub_label
        if item["dek"]:
            details_obj["paragraphs"] = [item["dek"]]

        alt_matches = _build_alt_matches(
            item["title"], item["dek"], item["source"], arena, alt_pool, idf, max_alts=4
        )
        perspectives_obj = None
        if alt_matches:
            multi_view_count += 1
            angles = [{
                "source": item["source"],
                "region": item["region"],
                "stance": "Primary report",
                "title": item["title"],
                "summary": item["dek"],
                "url": item["url"],
            }]
            for alt in alt_matches:
                angles.append({
                    "source": alt["source"],
                    "region": alt["region"],
                    "stance": alt["region"],
                    "title": alt["title"],
                    "summary": alt["dek"],
                    "url": alt["url"],
                })
            perspectives_obj = {
                "note": f"Diverse coverage from {len(alt_matches)} other outlet{'s' if len(alt_matches) != 1 else ''}",
                "angles": angles,
                "analysis": "",
            }

        enriched = {
            "id": item["id"],
            "edition": edition,
            "status": status,
            "isLive": True,
            "arena": arena,
            "updatedSince": f"{'Ongoing' if status == 'ongoing' else 'New'} · {pub_label}",
            "topic": topic,
            "segments": segments,
            "subtopic": SUBTOPIC_LABELS.get(topic, topic.title()),
            "source": item["source"],
            "sourceTag": f"{item['source']} · {beat}" if beat in BEAT_NAMES and item["source"] != beat else item["source"],
            "isBeatFeed": beat in BEAT_NAMES,
            "image": img_path,
            "imageCredit": "Illustration: Meridian Studio (Original)",
            "title": item["title"],
            "dek": item["dek"],
            "details": details_obj if details_obj else None,
            "perspectives": perspectives_obj,
            "impact": None,
            "bullets": [item["dek"]] if item["dek"] else [],
            "whyItMatters": "",
            "url": item["url"],
            "tags": [SUBTOPIC_LABELS.get(topic, topic), item["source"]],
            "published": item["published"],
        }
        enriched["relevanceScore"] = _importance_score(enriched, now_ist, pub_dt)

        # Record ongoing storyline timeline for subsequent editions
        new_tid = tid or f"t-{hashlib.sha1(item['title'].lower().encode('utf-8')).hexdigest()[:10]}"
        entry = {"date": pub_label, "edition_id": edition_id, "text": f"{item['title']} ({item['source']})"}
        if tid and prior_entries:
            # Show timeline only when previous entry isn't the exact same headline
            prev_distinct = [p for p in prior_entries if p.get("edition_id") != edition_id and p.get("text") != entry["text"] and p.get("text", "")[:28].lower() != entry["text"][:28].lower()][:5]
            if prev_distinct:
                enriched["timeline"] = [{**entry, "latest": True}, *[{**p, "latest": False} for p in prev_distinct]]
        if enriched["relevanceScore"] >= 6.0 or tid:
            existing_list = updated_threads.get(new_tid, [])
            if not any(t.get("text") == entry["text"] for t in existing_list):
                updated_threads[new_tid] = [entry, *existing_list[:6]]

        fresh.append(enriched)

    # Sort by importance first, then cluster near-duplicate coverage of the SAME event
    # into a single rich story carrying merged preferred + alternate perspectives!
    fresh.sort(key=lambda x: (x.get("relevanceScore", 0.0), x.get("published", "")), reverse=True)
    clustered: list[dict] = []
    cluster_tokens: list[set[str]] = []
    for art in fresh:
        toks = _topic_tokens(art["title"])
        skey = _storyline_key(art["title"], art.get("dek", ""))
        art["storylineKey"] = skey
        merged_into = None
        for idx_c, c_toks in enumerate(cluster_tokens):
            if skey and clustered[idx_c].get("storylineKey") == skey:
                merged_into = clustered[idx_c]
                break
            shared = toks & c_toks
            if len(shared) < 2:
                continue
            s_idf = sum(idf.get(w, 1.0) for w in shared)
            jacc = len(shared) / max(1, len(toks | c_toks))
            if (s_idf >= 10.0 and jacc >= 0.15) or (len(shared) >= 3 and jacc >= 0.22):
                merged_into = clustered[idx_c]
                break
        if merged_into is None:
            clustered.append(art)
            cluster_tokens.append(toks)
            continue
        # Merge distinct source perspective into primary clustered story
        if art["source"] != merged_into["source"]:
            if not merged_into.get("perspectives"):
                merged_into["perspectives"] = {
                    "note": "Diverse coverage across outlets",
                    "angles": [{
                        "source": merged_into["source"],
                        "region": "",
                        "stance": "Primary report",
                        "title": merged_into["title"],
                        "summary": merged_into["dek"],
                        "url": merged_into["url"],
                    }],
                    "analysis": "",
                }
            existing_srcs = {ang["source"] for ang in merged_into["perspectives"]["angles"]}
            if art["source"] not in existing_srcs and len(merged_into["perspectives"]["angles"]) < 6:
                merged_into["perspectives"]["angles"].append({
                    "source": art["source"],
                    "region": "Preferred" if art["source"] in PREFERRED_NAMES else (art.get("sourceTag", "").split(" · ")[-1] if " · " in art.get("sourceTag", "") else "India"),
                    "stance": "Also reported by",
                    "title": art["title"],
                    "summary": art["dek"],
                    "url": art["url"],
                })
                multi_view_count += 0
            # Merge any alternate vantage angles we didn't have yet (up to 6 total)
            for ang in ((art.get("perspectives") or {}).get("angles") or [])[1:]:
                if ang["source"] not in existing_srcs and len(merged_into["perspectives"]["angles"]) < 6:
                    merged_into["perspectives"]["angles"].append(ang)
                    existing_srcs.add(ang["source"])
            alt_n = len(merged_into["perspectives"]["angles"]) - 1
            merged_into["perspectives"]["note"] = f"Diverse coverage from {alt_n} other outlet{'s' if alt_n != 1 else ''}"
        # Keep the richer dek if primary didn't have one
        if not merged_into.get("dek") and art.get("dek"):
            merged_into["dek"] = art["dek"]
            merged_into["bullets"] = [art["dek"]]
            if not merged_into.get("details"):
                merged_into["details"] = {"paragraphs": [art["dek"]]}
            elif not merged_into["details"].get("paragraphs"):
                merged_into["details"]["paragraphs"] = [art["dek"]]
        merged_into["relevanceScore"] = round(merged_into.get("relevanceScore", 0.0) + 1.2, 2)

    fresh = clustered
    fresh.sort(key=lambda x: (x.get("relevanceScore", 0.0), x.get("published", "")), reverse=True)
    multi_view_count = sum(1 for a in fresh if a.get("perspectives") and len(a["perspectives"].get("angles") or []) >= 2)

    # Balanced Editorial Slate: guarantee every pillar gets represented in Top 24
    # while capping any single topic/storyline so breaking news never swamps the brief.
    TOP_COUNT = 24
    TOPIC_QUOTAS = {
        "india": 4,          # Parliament, policy, defence & military aviation
        "international": 5,  # Geo-strategy, diplomacy & global conflicts (strictly capped!)
        "economy": 3,        # RBI, CPI, GDP, central banks & trade reports
        "industrial": 3,     # Semiconductor, pharma, data centre, steel, nuclear, oil & gas, power
        "aviation": 3,       # Boeing, Airbus, Embraer, COMAC, airlines & Indian rail
        "markets": 3,        # India & global equities, rates & commodities
        "tech": 2,           # AI, automotive & new tech
        "culture": 1,        # Sci, film & sport
    }
    TOPIC_HARD_CAPS = {"international": 5, "india": 6}
    selected: list[dict] = []
    selected_ids: set[str] = set()
    used_skeys: set[str] = set()
    topic_counts: collections.Counter[str] = collections.Counter()

    # Pass 0: guarantee 1 Defence/Mil-Aviation story + 1 Research/White Paper when available
    for must_check in (
        lambda a: a.get("topic") == "india" and any(_has_kw(a["title"].lower(), k) for k in ("iaf", "tejas", "rafale", "amca", "drdo", "fighter", "defence ministry", "defense ministry", "hal")),
        lambda a: "Research & White Papers" in (a.get("sourceTag") or ""),
    ):
        for art in fresh:
            if art["id"] in selected_ids:
                continue
            if must_check(art):
                sk = art.get("storylineKey") or ""
                if sk and sk in used_skeys:
                    continue
                selected.append(art)
                selected_ids.add(art["id"])
                if sk:
                    used_skeys.add(sk)
                topic_counts[art["topic"]] += 1
                break

    # Pass 1: fill each topic quota with its highest-ranked distinct storylines
    for topic_name, quota in TOPIC_QUOTAS.items():
        for art in fresh:
            if topic_counts[topic_name] >= quota or len(selected) >= TOP_COUNT:
                break
            if art["topic"] != topic_name or art["id"] in selected_ids:
                continue
            sk = art.get("storylineKey") or ""
            if sk and sk in used_skeys:
                continue
            selected.append(art)
            selected_ids.add(art["id"])
            if sk:
                used_skeys.add(sk)
            topic_counts[topic_name] += 1

    # Pass 2: fill any remaining slots up to TOP_COUNT respecting hard caps & distinct storylines
    for art in fresh:
        if len(selected) >= TOP_COUNT:
            break
        if art["id"] in selected_ids:
            continue
        tname = art["topic"]
        if tname in TOPIC_HARD_CAPS and topic_counts[tname] >= TOPIC_HARD_CAPS[tname]:
            continue
        sk = art.get("storylineKey") or ""
        if sk and sk in used_skeys:
            continue
        selected.append(art)
        selected_ids.add(art["id"])
        if sk:
            used_skeys.add(sk)
        topic_counts[tname] += 1

    # Keep Top 24 ordered by importance score, followed by remaining wire items
    selected.sort(key=lambda x: (x.get("relevanceScore", 0.0), x.get("published", "")), reverse=True)
    wire_rest = [a for a in fresh if a["id"] not in selected_ids]
    for art in selected:
        art["tier"] = "top"
    for art in wire_rest:
        art["tier"] = "wire"
    fresh = selected + wire_rest

    # Trim ongoing thread memory to 180 most recent tracked threads
    if len(updated_threads) > 180:
        keep_keys = list(updated_threads.keys())[-180:]
        updated_threads = {k: updated_threads[k] for k in keep_keys}

    # Optional Gemini AI synthesis on Top Brief stories (runs automatically when GEMINI_API_KEY is set)
    syn_res = synthesize_brief.synthesize_stories(fresh, max_stories=TOP_COUNT)
    if isinstance(syn_res, dict):
        ai_synthesized = int(syn_res.get("synthesized") or 0)
        ai_failed = int(syn_res.get("failed") or 0)
        ai_model = str(syn_res.get("model") or "")
    else:
        ai_synthesized = int(syn_res or 0)
        ai_failed = 0
        ai_model = ""
    try:
        import fetch_markets  # noqa: E402
        fetch_markets.fetch_markets()
    except Exception as m_exc:
        print(f"[fetch_brief] markets skipped: {m_exc}", flush=True)

    beat_names = BEAT_NAMES
    preferred_only = [s for s in active_sources if s not in beat_names]
    beat_only = [s for s in active_sources if s in beat_names]
    payload = {
        "generated_at_ist": now_ist.isoformat(),
        "generated_label_ist": now_ist.strftime("%d %b %Y, %H:%M IST"),
        "edition_id": edition_id,
        "edition": edition,
        "boundary_ist": boundary.isoformat(),
        "schedule_ist": "06:45 AM & 09:00 PM IST",
        "story_count": len(fresh),
        "top_count": min(TOP_COUNT, len(fresh)),
        "noise_dropped": noise_dropped,
        "live_sources": preferred_only,
        "beat_feeds": beat_only,
        "alternate_sources": active_alt_sources,
        "multi_view_count": multi_view_count,
        "ai_synthesized_count": ai_synthesized,
        "synthesis_failed_count": ai_failed,
        "synthesis_model": ai_model,
        "new_count": sum(1 for a in fresh if a["status"] == "new"),
        "ongoing_count": sum(1 for a in fresh if a["status"] == "ongoing"),
        "articles": fresh,
    }

    OUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    OUT_PATH.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
    THREADS_PATH.write_text(json.dumps(updated_threads, indent=2, ensure_ascii=False), encoding="utf-8")
    STATE_PATH.write_text(
        json.dumps({"last_digest_at_ist": now_ist.isoformat(), "last_edition_id": edition_id}, indent=2),
        encoding="utf-8",
    )
    print(
        f"[fetch_brief] wrote {len(fresh)} ranked items (dropped {noise_dropped} noise) "
        f"from {len(preferred_only)}/13 preferred + {len(beat_only)} beat + {len(active_alt_sources)} alt sources "
        f"| {multi_view_count} multi-view | {ai_synthesized} AI-synthesized ({edition_id})",
        flush=True,
    )
    return payload


if __name__ == "__main__":
    run_fetch()
