#!/usr/bin/env python3
"""Hardened Gemini API editorial synthesis for Meridian's Top 24 stories.

- Reads GEMINI_API_KEY from environment (never hardcoded).
- Passes full ISO published date (with YEAR) so Gemini never hallucinates 2023.
- Instructs Gemini to drop unrelated 'other_sources' instead of rationalizing them.
- Requests happening / why_happening / investment_lens for 'markets' stories.
- Uses 4-story batches with retry + automatic per-story fallback to hit 24/24.
- Tracks exact model used and failed count; caches by story + source signature.
- Zero third-party Python dependencies (stdlib only).
"""
from __future__ import annotations

import hashlib
import json
import os
import pathlib
import time
import urllib.error
import urllib.request

ROOT = pathlib.Path(__file__).resolve().parent.parent
CACHE_PATH = ROOT / "data" / "synthesis_cache.json"
PREFERRED_MODEL = os.environ.get("GEMINI_MODEL", "").strip()
MODELS_URL = "https://generativelanguage.googleapis.com/v1beta/models"


def _resolve_models(api_key: str) -> list[str]:
    if PREFERRED_MODEL:
        return [PREFERRED_MODEL, "gemini-3.5-flash-lite", "gemini-flash-latest"]
    try:
        req = urllib.request.Request(MODELS_URL, headers={"x-goog-api-key": api_key})
        with urllib.request.urlopen(req, timeout=15) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        available = [
            m["name"].split("/", 1)[-1]
            for m in (data.get("models") or [])
            if "generateContent" in (m.get("supportedGenerationMethods") or [])
            and "gemini" in m.get("name", "").lower()
        ]
        skip = ("tts", "image", "audio", "live", "embedding", "imagen", "veo", "aqa", "learnlm")
        flash = [m for m in available if "flash" in m and not any(s in m for s in skip)]
        ordered = []
        for pref in (
            "gemini-3.5-flash-lite",
            "gemini-3.5-flash",
            "gemini-flash-latest",
            "gemini-3.1-flash-lite",
            "gemini-flash-lite-latest",
            "gemini-3-flash-preview",
        ):
            if pref in flash and pref not in ordered:
                ordered.append(pref)
        for m in sorted(flash, reverse=True):
            if m not in ordered and "2.5-flash" not in m:
                ordered.append(m)
        if ordered:
            return ordered
        if available:
            return available[:3]
    except Exception as exc:
        print(f"[synthesize_brief] ListModels failed: {exc}", flush=True)
    return ["gemini-3.5-flash-lite", "gemini-3.5-flash", "gemini-flash-latest"]


def _load_cache() -> dict:
    if not CACHE_PATH.exists():
        return {}
    try:
        return json.loads(CACHE_PATH.read_text(encoding="utf-8"))
    except Exception:
        return {}


def _save_cache(cache: dict) -> None:
    CACHE_PATH.parent.mkdir(parents=True, exist_ok=True)
    if len(cache) > 300:
        keys = list(cache.keys())[-300:]
        cache = {k: cache[k] for k in keys}
    CACHE_PATH.write_text(json.dumps(cache, indent=2, ensure_ascii=False), encoding="utf-8")


def _signature(story: dict) -> str:
    angles = (story.get("perspectives") or {}).get("angles") or []
    blob = json.dumps(
        {
            "v": 2,
            "t": story.get("title", ""),
            "d": story.get("dek", ""),
            "p": (story.get("published") or "")[:10],
            "a": [(x.get("source"), x.get("title")) for x in angles],
        },
        sort_keys=True,
        ensure_ascii=False,
    )
    return hashlib.sha1(blob.encode("utf-8")).hexdigest()[:16]


def _call_gemini(api_key: str, model_name: str, batch: list[dict], timeout: int = 45) -> list[dict]:
    compact_inputs = []
    for s in batch:
        angles = (s.get("perspectives") or {}).get("angles") or []
        pub_iso = str(s.get("published") or "")[:10]
        compact_inputs.append(
            {
                "id": s["id"],
                "topic": s.get("topic", ""),
                "primary_source": s.get("source", ""),
                "headline": s.get("title", ""),
                "snippet": s.get("dek", ""),
                "published_date_iso": pub_iso,
                "published_label": s.get("updatedSince", ""),
                "other_sources": [
                    {
                        "source": a.get("source", ""),
                        "vantage": a.get("region", "") or a.get("stance", ""),
                        "headline": a.get("title", ""),
                        "snippet": a.get("summary", ""),
                    }
                    for a in angles[1:]
                ],
            }
        )

    prompt = (
        "You are an executive news editor writing crisp, factually strict, analytical briefs "
        "for an informed reader in India interested in geopolitics, defence/military aviation, "
        "Indian Parliament & policy, global economy, heavy industry (semiconductor, pharma, "
        "data centres, steel, nuclear, oil & gas, power), aviation/aerospace, markets, and tech.\n\n"
        "STRICT FACTUAL & EDITORIAL RULES:\n"
        "1. DATE ACCURACY: Use the EXACT year from 'published_date_iso' (never invent 2023/2024 or any other year!).\n"
        "2. GROUNDING: Rely ONLY on facts explicitly present in the input headline, snippet, and VERIFIED matching "
        "other_sources. NEVER blend statistics, tail numbers, countries, or companies across unrelated stories!\n"
        "3. DROP UNRELATED SOURCES: Review every item in 'other_sources'. If an item is NOT clearly about the exact "
        "same event/country/entity as the primary headline, list its exact 'source' name in 'dropped_sources' and DO NOT "
        "cite or rationalize it anywhere in your text.\n"
        "4. NO META-COMMENTARY: Write strictly about the news. Never mention RSS, feeds, apps, Meridian, or 'check the source'.\n"
        "5. ONLY CITE PRESENT REGIONS: In 'perspectives_analysis', only mention countries/outlets actually present in "
        "the retained 'other_sources' (not dropped ones). Explain HOW and WHY framing differs by strategic/economic vantage.\n"
        "6. ESSENCE: Write a crisp 55–80 word 'essence' covering core facts without echoing the headline verbatim.\n"
        "7. MARKETS STORIES (topic == 'markets'): Populate 'happening', 'why_happening', and 'investment_lens' "
        "(objective, non-advisory lens on sector/investor exposure). For non-market topics, leave those three as empty strings.\n"
        "8. Return ONLY a JSON array matching exact input 'id's, with keys:\n"
        "   id, essence, who_what, when_where, how_why, details_extra (0-2 short factual paragraphs), "
        "dropped_sources (array of source name strings), perspectives_analysis, why_it_matters, "
        "impact_points (0-3 {area, detail}), watch_next, happening, why_happening, investment_lens.\n\n"
        "INPUT STORIES:\n"
        + json.dumps(compact_inputs, ensure_ascii=False)
    )

    body = json.dumps(
        {
            "contents": [{"role": "user", "parts": [{"text": prompt}]}],
            "generationConfig": {
                "temperature": 0.2,
                "responseMimeType": "application/json",
            },
        }
    ).encode("utf-8")

    api_url = f"https://generativelanguage.googleapis.com/v1beta/models/{model_name}:generateContent"
    req = urllib.request.Request(
        api_url,
        data=body,
        headers={"Content-Type": "application/json", "x-goog-api-key": api_key},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        data = json.loads(resp.read().decode("utf-8"))

    candidates = data.get("candidates") or []
    if not candidates:
        return []
    text = (candidates[0].get("content", {}).get("parts") or [{}])[0].get("text", "")
    parsed = json.loads(text)
    return parsed if isinstance(parsed, list) else []


def _apply_synthesis(story: dict, syn: dict, model_used: str) -> None:
    # Prune any unrelated alternate sources flagged by the model
    dropped = {str(x).strip().lower() for x in (syn.get("dropped_sources") or []) if str(x).strip()}
    if dropped and story.get("perspectives") and isinstance(story["perspectives"].get("angles"), list):
        kept = [story["perspectives"]["angles"][0]] + [
            ang for ang in story["perspectives"]["angles"][1:]
            if str(ang.get("source") or "").strip().lower() not in dropped
        ]
        if len(kept) >= 2:
            story["perspectives"]["angles"] = kept
            n = len(kept) - 1
            story["perspectives"]["note"] = f"Diverse coverage from {n} other outlet{'s' if n != 1 else ''}"
        else:
            story["perspectives"] = None

    essence = (syn.get("essence") or "").strip()
    if essence:
        story["dek"] = essence
        story["bullets"] = [essence]

    who_what = (syn.get("who_what") or "").strip()
    when_where = (syn.get("when_where") or "").strip()
    how_why = (syn.get("how_why") or "").strip()
    extra = [str(p).strip() for p in (syn.get("details_extra") or []) if str(p).strip()]
    existing_when = (story.get("details") or {}).get("whenWhere", "")

    details_obj = {}
    if who_what:
        details_obj["whoWhat"] = who_what
    if when_where or existing_when:
        details_obj["whenWhere"] = when_where or existing_when
    if how_why:
        details_obj["howWhy"] = how_why
    paras = []
    if essence:
        paras.append(essence)
    for pg in extra:
        if pg not in paras:
            paras.append(pg)
    if paras:
        details_obj["paragraphs"] = paras
    if details_obj:
        story["details"] = details_obj

    p_analysis = (syn.get("perspectives_analysis") or "").strip()
    if story.get("perspectives") and len(story["perspectives"].get("angles") or []) >= 2:
        story["perspectives"]["analysis"] = p_analysis

    why = (syn.get("why_it_matters") or "").strip()
    pts = [
        {"area": str(pt.get("area", "")).strip(), "detail": str(pt.get("detail", "")).strip()}
        for pt in (syn.get("impact_points") or [])
        if isinstance(pt, dict) and str(pt.get("detail", "")).strip()
    ]
    watch = (syn.get("watch_next") or "").strip()
    if why or pts or watch:
        story["impact"] = {
            "whyItMatters": why,
            "points": pts[:3],
            "watchNext": watch,
        }
        story["whyItMatters"] = why

    happening = (syn.get("happening") or "").strip()
    why_hap = (syn.get("why_happening") or "").strip()
    inv_lens = (syn.get("investment_lens") or "").strip()
    if story.get("topic") == "markets" and (happening or why_hap or inv_lens):
        if happening:
            story["happening"] = happening
        if why_hap:
            story["whyHappening"] = why_hap
        if inv_lens:
            story["investmentLens"] = inv_lens

    story["aiSynthesized"] = True
    story["synthesisModel"] = model_used


def _attempt_batch(api_key: str, models: list[str], batch: list[dict], timeout: int = 45) -> tuple[list[dict], str]:
    last_err = ""
    for attempt, m_name in enumerate(models[:3]):
        try:
            res = _call_gemini(api_key, m_name, batch, timeout=timeout)
            if res:
                return res, m_name
        except urllib.error.HTTPError as exc:
            body = exc.read().decode("utf-8", errors="ignore")[:180]
            last_err = f"HTTP {exc.code} ({m_name}): {body}"
            if exc.code in (429, 500, 502, 503, 504):
                time.sleep(2.0 * (attempt + 1))
                continue
            break
        except Exception as exc:
            last_err = f"{m_name}: {exc}"
            time.sleep(1.5)
    print(f"[synthesize_brief] batch fallback triggered: {last_err}", flush=True)
    return [], ""


def synthesize_stories(articles: list[dict], max_stories: int = 24) -> dict:
    """Enrich top-ranked stories via Gemini API with batch + per-story fallback."""
    api_key = (os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY") or "").strip()
    if not api_key:
        return {"synthesized": 0, "failed": 0, "model": ""}

    cache = _load_cache()
    targets = articles[:max_stories]
    to_call: list[dict] = []
    applied = 0
    failed = 0
    models_used: set[str] = set()

    for s in targets:
        sig = _signature(s)
        cached = cache.get(sig)
        if cached:
            _apply_synthesis(s, cached, cached.get("_model", "cache"))
            applied += 1
        else:
            s["_syn_sig"] = sig
            to_call.append(s)

    models = _resolve_models(api_key)
    print(f"[synthesize_brief] model order: {models[:3]} | uncached: {len(to_call)}", flush=True)

    for i in range(0, len(to_call), 4):
        batch = to_call[i : i + 4]
        results, m_used = _attempt_batch(api_key, models, batch, timeout=45)
        by_id = {str(r.get("id")): r for r in results if isinstance(r, dict)}

        for s in batch:
            sig = s.pop("_syn_sig", "")
            syn = by_id.get(str(s["id"]))
            used = m_used
            if not syn:
                # Per-story fallback so one bad batch never wipes out lead stories (#1–#4)!
                single_res, single_m = _attempt_batch(api_key, models, [s], timeout=35)
                if single_res and isinstance(single_res[0], dict):
                    syn = single_res[0]
                    used = single_m
            if syn:
                syn["_model"] = used
                _apply_synthesis(s, syn, used)
                if sig:
                    cache[sig] = syn
                applied += 1
                if used:
                    models_used.add(used)
            else:
                failed += 1

    _save_cache(cache)
    model_label = ", ".join(sorted(models_used)) if models_used else models[0]
    print(f"[synthesize_brief] synthesized {applied}/{len(targets)} (failed={failed}) [{model_label}]", flush=True)
    return {"synthesized": applied, "failed": failed, "model": model_label}
