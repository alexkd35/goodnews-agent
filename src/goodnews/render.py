"""Slides aus dem Post-JSON bauen und mit Playwright als 1080×1350-JPEGs rendern.

Stile (config.yaml → style):
  zeitung  – Zeitungs-Look: Serifenschrift, Linien, eine Meldung pro Slide
  poster   – Plakat-Look: Vollflächige Farben pro Kategorie, eine Meldung pro Slide
  classic  – ursprüngliches Design, bis zu 3 Meldungen pro Slide
"""
from __future__ import annotations

import base64
import logging
from datetime import date
from importlib import resources
from pathlib import Path

from jinja2 import Environment, PackageLoader, select_autoescape
from playwright.sync_api import sync_playwright

log = logging.getLogger(__name__)

STYLES = {"zeitung", "poster", "classic"}
CATEGORY_TITLES = {
    "Gesundheit": "Gesünder leben",
    "Wissenschaft": "Große Funde",
    "Umwelt": "Natur im Aufwind",
    "Energie": "Saubere Energie",
    "Gesellschaft": "Gemeinsam besser",
    "Technik": "Kluge Technik",
}
# Poster-Farben: Hintergrund, Schrift (Kontrast geprüft)
POSTER_COLORS = {
    "Gesundheit": ("#D93A26", "#FFFFFF"),
    "Wissenschaft": ("#2443C8", "#FFFFFF"),
    "Umwelt": ("#1C6B43", "#FFFFFF"),
    "Energie": ("#F2C11C", "#111111"),
    "Gesellschaft": ("#F2A0BE", "#111111"),
    "Technik": ("#111111", "#FFFFFF"),
}
MONTHS = ["Januar", "Februar", "März", "April", "Mai", "Juni", "Juli",
          "August", "September", "Oktober", "November", "Dezember"]
WEEKDAYS = ["Montag", "Dienstag", "Mittwoch", "Donnerstag", "Freitag", "Samstag", "Sonntag"]
MAX_SLIDES = 10  # Instagram-Limit für Karussells

FONTS = [  # (Familie, Datei, Gewicht, Stil)
    ("Newsreader", "newsreader-latin-400-normal.woff2", 400, "normal"),
    ("Newsreader", "newsreader-latin-400-italic.woff2", 400, "italic"),
    ("Newsreader", "newsreader-latin-600-normal.woff2", 600, "normal"),
    ("Newsreader", "newsreader-latin-700-normal.woff2", 700, "normal"),
    ("IBM Plex Mono", "ibm-plex-mono-latin-400-normal.woff2", 400, "normal"),
    ("IBM Plex Mono", "ibm-plex-mono-latin-600-normal.woff2", 600, "normal"),
    ("Archivo", "archivo-latin-400-normal.woff2", 400, "normal"),
    ("Archivo", "archivo-latin-600-normal.woff2", 600, "normal"),
    ("Archivo", "archivo-latin-800-normal.woff2", 800, "normal"),
    ("Archivo Black", "archivo-black-latin-400-normal.woff2", 400, "normal"),
]


def _font_css() -> str:
    """Schriften direkt einbetten: kein Netzwerk nötig, überall identisches Ergebnis."""
    base = resources.files("goodnews").joinpath("fonts")
    rules = []
    for family, file, weight, style in FONTS:
        data = base64.b64encode(base.joinpath(file).read_bytes()).decode()
        rules.append(f"@font-face{{font-family:'{family}';src:url(data:font/woff2;base64,{data}) format('woff2');"
                     f"font-weight:{weight};font-style:{style};font-display:block}}")
    return "\n".join(rules)


def build_slides(post: dict, style: str) -> list[dict]:
    items = post["items"][: MAX_SLIDES - 2]
    sources = ", ".join(dict.fromkeys(it["source_name"] for it in items))

    if style == "classic":
        groups: dict[str, list[dict]] = {}
        for it in items:
            groups.setdefault(it["category"], []).append(it)
        body = []
        for number, (cat, its) in enumerate(groups.items(), start=1):
            for i in range(0, len(its), 3):
                body.append({"kind": "category", "number": number, "category": cat,
                             "title": CATEGORY_TITLES.get(cat, cat), "items": its[i:i + 3]})
        body = body[: MAX_SLIDES - 2]
        cover = {"kind": "cover", "kicker": "Was diese Woche gut lief" if len(items) > 3 else "Was heute gut lief",
                 "title": post["cover_title"], "subtitle": post["cover_subtitle"]}
    else:
        body = []
        for n, it in enumerate(items, start=1):
            bg, fg = POSTER_COLORS.get(it["category"], ("#111111", "#FFFFFF"))
            body.append({"kind": "item", "number": n, "item": it, "bg": bg, "fg": fg,
                         "title": CATEGORY_TITLES.get(it["category"], it["category"])})
        cover = {"kind": "cover"}

    slides = [cover, *body, {"kind": "outro", "sources": sources}]
    for page, s in enumerate(slides, start=1):
        s["page"] = page
    return slides


def render(post: dict, cfg: dict, out_dir: Path, today: date | None = None) -> list[Path]:
    today = today or date.today()
    style = cfg.get("style", "zeitung")
    if style not in STYLES:
        raise ValueError(f"Unbekannter style '{style}', erlaubt: {', '.join(sorted(STYLES))}")
    out_dir.mkdir(parents=True, exist_ok=True)

    env = Environment(loader=PackageLoader("goodnews", "templates"), autoescape=select_autoescape(["html", "j2"]))
    tpl = env.get_template(f"{style}.html.j2")
    slides = build_slides(post, style)
    items = post["items"][: MAX_SLIDES - 2]
    cats = list(dict.fromkeys(it["category"] for it in items))
    ctx = {
        "font_css": _font_css() if style != "classic" else "",
        "accent": cfg.get("accent", "#FFC23D"),
        "handle": cfg.get("handle", ""),
        "total": len(slides),
        "items": items,
        "categories": [{"name": c, "bg": POSTER_COLORS.get(c, ("#fff", "#111"))[0],
                        "fg": POSTER_COLORS.get(c, ("#fff", "#111"))[1]} for c in cats],
        "issue": today.timetuple().tm_yday,
        "date_label": f"{today.day}. {MONTHS[today.month - 1]} {today.year}",
        "date_long": f"{WEEKDAYS[today.weekday()]}, {today.day}. {MONTHS[today.month - 1]} {today.year}",
        "date_short": today.strftime("%d.%m.%Y"),
    }

    paths: list[Path] = []
    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        page = browser.new_page(viewport={"width": 1080, "height": 1350}, device_scale_factor=1)
        for s in slides:
            page.set_content(tpl.render(slide=s, **ctx), wait_until="networkidle")
            page.evaluate("document.fonts.ready")
            # Auto-Fit: Schrift schrittweise verkleinern, bis nichts überläuft
            fit = 1.0
            overflow = "(() => { const s = document.querySelector('.slide'); return s.scrollHeight > 1351 || s.scrollWidth > 1081; })()"
            while fit > 0.6 and page.evaluate(overflow):
                fit = round(fit - 0.05, 2)
                page.evaluate(f"document.documentElement.style.setProperty('--fit', '{fit}')")
            if fit < 1.0:
                log.info("Slide %d auf %.0f %% skaliert", s["page"], fit * 100)
            path = out_dir / f"slide_{s['page']:02d}.jpg"
            page.screenshot(path=str(path), type="jpeg", quality=92)
            paths.append(path)
        browser.close()
    log.info("%d Slides (%s) gerendert → %s", len(paths), style, out_dir)
    return paths


def build_caption(post: dict, cfg: dict) -> str:
    lines = [post.get("caption_intro", "").strip(), ""]
    lines += [f"{it['emoji']} {it['headline']}" for it in post["items"]]
    lines += ["", post.get("caption_question", "").strip(), "",
              "Quellen: " + ", ".join(dict.fromkeys(it["source_name"] for it in post["items"]))]
    tags = " ".join("#" + t.lstrip("#") for t in cfg.get("hashtags", [])[:30])
    caption = "\n".join(lines).strip() + "\n\n" + tags
    return caption[:2200]  # Instagram-Limit
