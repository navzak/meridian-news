# Meridian — Personal India & World Briefing (iPhone 14 Pro PWA)

A twice-daily (**6:30 AM & 8:30 PM IST**) editorial briefing + macro dashboard designed specifically for iPhone 14 Pro.

## Included Files
- `index.html` — Installable mobile-first web app (Warm Paper, Crisp Light, and OLED Midnight themes).
- `manifest.webmanifest` & `sw.js` — iPhone Home Screen PWA configuration and offline cache.
- `icons/` — Generated Meridian compass icons (`180×180` Apple Touch Icon, `192×192`, `512×512`).
- `assets/` — Optimized editorial visuals (`tejas.jpg`, `aerospace.jpg`, `trade.jpg`).
- `feeds.config.json` — RSS feed registry for all 13 preferred sources (*The Hindu, The Indian Express, Business Standard, Mint, BusinessLine, NDTV, Malayala Manorama, Frontline, Bloomberg, Financial Times, WSJ, CNN, TIME*) + topic classifiers.
- `scripts/fetch_brief.py` — Zero-dependency Python fetcher outputting `data/latest.json`.
- `.github/workflows/refresh-brief.yml` — Automated cron schedule for `06:30 IST` (`01:00 UTC`) and `20:30 IST` (`15:00 UTC`).

## Installing on iPhone 14 Pro
1. Host this folder on HTTPS (e.g., Google Cloud / Firebase Hosting, GitHub Pages, or Cloudflare Pages).
2. Open the live URL in **Safari** on your iPhone 14 Pro.
3. Tap **Share** → **Add to Home Screen** → **Add**.
4. Meridian launches full-screen from your Home Screen with its custom icon, Dynamic Island safe area, and offline reading shelf.

## Running the RSS Fetcher Locally
```bash
python3 scripts/fetch_brief.py
```
Note: Some paywalled feeds (WSJ, FT, Bloomberg) return headline + deck excerpts via RSS while full articles open directly in your subscribed browser session.
