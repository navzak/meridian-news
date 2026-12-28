#!/usr/bin/env python3
"""Deterministic QA checks for every published Meridian edition.

Writes structured telemetry to stdout and optionally saves data/qa_report.json.
"""
from __future__ import annotations

import collections
import datetime as dt
import json
import pathlib
import re

ROOT = pathlib.Path(__file__).resolve().parent.parent
LATEST_PATH = ROOT / "data" / "latest.json"
QA_OUT = ROOT / "data" / "qa_report.json"
DEVANAGARI_RE = re.compile(r"[\u0900-\u097F]")
YEAR_RE = re.compile(r"\b(202[0-5])\b")
BAD_SRC_RE = re.compile(r"^(https?://|www\.)|\.(com|in|org|net|co)(/|$)", re.IGNORECASE)
NOISE_CHECK_RE = re.compile(r"\b(today'?s? gold rate|gold rate today|answer key|mba interview|cat 20\d\d|ctet 20\d\d|ugc net|mrs\.? india|pariksha pe charcha)\b", re.IGNORECASE)


def run_qa(save: bool = True) -> dict:
    d = json.loads(LATEST_PATH.read_text(encoding="utf-8"))
    arts = d.get("articles") or []
    top = [a for a in arts if a.get("tier") == "top"] or arts[:24]
    current_year = dt.datetime.now(dt.timezone(dt.timedelta(hours=5, minutes=30))).year

    issues: list[dict] = []
    short_deks = []
    unsynthesized = []
    year_flags = []
    bad_sources = []
    dup_urls = []
    missing_lens = []
    seen_alt_urls: dict[str, str] = {}

    for i, a in enumerate(top, 1):
        title = a.get("title") or ""
        dek = a.get("dek") or ""
        src = a.get("source") or ""
        if not a.get("aiSynthesized"):
            unsynthesized.append(f"#{i} {title[:55]}")
        wc = len(dek.split())
        if wc < 50:
            short_deks.append(f"#{i} ({wc}w) {title[:50]}")
        if BAD_SRC_RE.search(src):
            bad_sources.append(f"#{i} raw source '{src}'")

        # Year hallucination check (ignore years present in original title)
        syn_blob = " ".join([
            dek,
            str((a.get("details") or {}).get("whenWhere") or ""),
            str((a.get("details") or {}).get("howWhy") or ""),
        ])
        for y in set(YEAR_RE.findall(syn_blob)):
            if int(y) < current_year and y not in title:
                year_flags.append(f"#{i} mentions '{y}' ({title[:45]})")

        # Duplicate alternate URLs across two Top 24 cards
        for ang in ((a.get("perspectives") or {}).get("angles") or [])[1:]:
            u = ang.get("url") or ""
            if u and u in seen_alt_urls:
                dup_urls.append(f"#{i} shares {ang.get('source')} URL with {seen_alt_urls[u]}")
            elif u:
                seen_alt_urls[u] = f"#{i}"

        if a.get("topic") == "markets" and not (a.get("happening") and a.get("investmentLens")):
            missing_lens.append(f"#{i} {title[:50]}")

    devanagari_hits = [a.get("title", "")[:45] for a in arts if DEVANAGARI_RE.search(a.get("title") or "")]
    noise_hits = [
        a.get("title", "")[:50]
        for a in arts
        if NOISE_CHECK_RE.search((a.get("title") or "").replace("\u2019", "'"))
    ]

    topic_dist = dict(collections.Counter(a.get("topic", "?") for a in top))
    defence_count = sum(
        1 for a in top
        if re.search(r"\b(iaf|tejas|rafale|amca|drdo|defence|defense|fighter|hal)\b", (a.get("title") or "").lower())
    )
    research_count = sum(1 for a in top if "Research & White Papers" in (a.get("sourceTag") or ""))

    if unsynthesized:
        issues.append({"sev": "critical", "check": "synthesis_missing", "count": len(unsynthesized), "items": unsynthesized})
    if year_flags:
        issues.append({"sev": "critical", "check": "year_hallucination", "count": len(year_flags), "items": year_flags})
    if bad_sources:
        issues.append({"sev": "moderate", "check": "raw_source_url", "count": len(bad_sources), "items": bad_sources})
    if dup_urls:
        issues.append({"sev": "moderate", "check": "duplicate_alt_urls_top24", "count": len(dup_urls), "items": dup_urls[:8]})
    if missing_lens:
        issues.append({"sev": "moderate", "check": "markets_missing_investment_lens", "count": len(missing_lens), "items": missing_lens})
    if devanagari_hits:
        issues.append({"sev": "moderate", "check": "non_english_devanagari", "count": len(devanagari_hits), "items": devanagari_hits[:6]})
    if noise_hits:
        issues.append({"sev": "moderate", "check": "noise_leak", "count": len(noise_hits), "items": noise_hits[:6]})
    if short_deks:
        issues.append({"sev": "polish", "check": "dek_under_50_words", "count": len(short_deks), "items": short_deks[:10]})

    # Compute SLA delay vs boundary
    delay_min = None
    try:
        gen_dt = dt.datetime.fromisoformat(d["generated_at_ist"])
        bnd_dt = dt.datetime.fromisoformat(d["boundary_ist"])
        delay_min = round((gen_dt - bnd_dt).total_seconds() / 60.0, 1)
    except Exception:
        pass

    report = {
        "edition_id": d.get("edition_id"),
        "generated_label_ist": d.get("generated_label_ist"),
        "delay_from_build_window_min": delay_min,
        "total_stories": len(arts),
        "top_count": len(top),
        "ai_synthesized_count": d.get("ai_synthesized_count", 0),
        "synthesis_failed_count": d.get("synthesis_failed_count", 0),
        "synthesis_model": d.get("synthesis_model", ""),
        "topic_distribution_top": topic_dist,
        "defence_mil_aviation_top": defence_count,
        "research_white_papers_top": research_count,
        "multi_view_count": d.get("multi_view_count", 0),
        "noise_dropped": d.get("noise_dropped", 0),
        "issue_count": len(issues),
        "issues": issues,
    }
    if save:
        QA_OUT.parent.mkdir(parents=True, exist_ok=True)
        QA_OUT.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"[qa_edition] {d.get('edition_id')} | ai={report['ai_synthesized_count']}/{len(top)} | issues={len(issues)} | def={defence_count} | res={research_count} | topics={topic_dist}", flush=True)
    return report


if __name__ == "__main__":
    run_qa(save=True)
