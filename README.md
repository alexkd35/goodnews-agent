# Good-News-Agent 🌍

Sammelt täglich positive Nachrichten aus seriösen Quellen, lässt sie von einem LLM (Gemini kostenlos oder Claude) auswählen und gegen den Originalartikel prüfen, rendert ein Instagram-Karussell (1080×1350) und postet es, **nachdem du per Telegram auf „Posten“ getippt hast**.

```
RSS-Feeds ─▶ LLM: auswählen & texten ─▶ LLM: Fakten gegen Volltext prüfen
   ─▶ HTML-Template ─▶ Playwright-Screenshots ─▶ Telegram-Vorschau ─▶ ✅
   ─▶ Bilder öffentlich hosten ─▶ Instagram Graph API (Karussell)
```

Läuft kostenlos in GitHub Actions. Mit Gemini (kostenloses Kontingent) entstehen keine Kosten, mit Claude ein paar Cent pro Tag.

---

## 1. Lokal ausprobieren (2 Minuten, ohne Keys)

```bash
python -m venv .venv && source .venv/bin/activate     # Windows: .venv\Scripts\activate
pip install -e .
python -m playwright install chromium
goodnews demo                    # Design aus config.yaml (Standard: zeitung)
goodnews demo --style poster     # anderes Design ansehen
```

→ Die Slides liegen in `out/demo/<stil>/`, die Caption steht in `caption.txt`.

**Designs** (`style` in `config.yaml`):
- `zeitung`: Zeitungs-Look mit Serifenschrift, Linien und Initialen, eine Meldung pro Slide
- `poster`: vollflächige Farbe pro Kategorie, große Kernzahl, eine Meldung pro Slide
- `classic`: das erste Design mit bis zu 3 Meldungen pro Slide

Die Schriften (Newsreader, IBM Plex Mono, Archivo, alle unter der SIL Open Font License) sind eingebettet. Die Bilder sehen dadurch auf jedem Rechner gleich aus.

## 2. Mit echten News, ohne zu posten

**Kostenlos mit Gemini (Standard in `config.yaml`):**
1. Auf aistudio.google.com mit einem Google-Konto anmelden und unter *Get API key* einen Key erstellen. Eine Kreditkarte ist nicht nötig.
2. `.env.example` nach `.env` kopieren und `GEMINI_API_KEY=…` eintragen.
3. Falls das Standardmodell nicht gefunden wird, in AI Studio den aktuellen Flash-Modellnamen nachsehen und in `config.yaml` unter `llm.model` eintragen.

Im kostenlosen Kontingent darf Google die Anfragen zur Verbesserung seiner Produkte verwenden. Bei öffentlichen Nachrichten ist das unkritisch.

**Mit Claude:** In `config.yaml` `llm.provider: anthropic` setzen und `ANTHROPIC_API_KEY` in die `.env` eintragen.

**Lokal mit Ollama:** Ollama installieren, `ollama pull llama3.1:8b` ausführen, dann `llm.provider: ollama` setzen. Das kostet nichts und läuft offline, kleine Modelle halten sich aber schlechter an die Regeln.

```bash
goodnews run --dry-run
```

Am Ende siehst du Caption und Prüfbericht: ✅ gegen den Volltext geprüft, ⚠️ nur gegen die Summary.

## 3. Telegram-Freigabe einrichten

1. In Telegram **@BotFather** öffnen, `/newbot` → du bekommst `TELEGRAM_BOT_TOKEN`.
2. Deinem neuen Bot einmal „hallo“ schreiben.
3. `https://api.telegram.org/bot<TOKEN>/getUpdates` im Browser öffnen → `chat.id` = `TELEGRAM_CHAT_ID`.

Für den Bot darf kein Webhook gesetzt sein, da der Agent per Polling auf deinen Klick wartet.

## 4. Instagram Graph API einrichten

Voraussetzung: ein **Business- oder Creator-Account** auf Instagram. Meta benennt die Menüs öfter um, das Prinzip bleibt gleich:

**Variante A – Facebook-Login (Standard in `config.yaml`)**
1. Den Instagram-Account mit einer Facebook-Seite verknüpfen.
2. Auf developers.facebook.com eine App anlegen (Typ *Business*) und das Produkt *Instagram* hinzufügen.
3. Im *Graph API Explorer* ein User-Token mit diesen Berechtigungen erzeugen: `instagram_basic`, `instagram_content_publish`, `pages_show_list`, `pages_read_engagement`.
4. Für den Dauerbetrieb einen **System-User-Token** im Business Manager anlegen. Er läuft nicht ab, anders als das 60-Tage-Token.
5. Die `IG_USER_ID` findest du so: `GET /me/accounts` liefert die Page-ID, dann `GET /{page-id}?fields=instagram_business_account`.

**Variante B – Instagram-Login (ohne Facebook-Seite)**
- In `config.yaml` `graph_base: https://graph.instagram.com` setzen.
- Die Berechtigungen heißen `instagram_business_basic` und `instagram_business_content_publish`.
- Das Token läuft nach 60 Tagen ab. Erneuern kannst du es mit `GET https://graph.instagram.com/refresh_access_token?grant_type=ig_refresh_token&access_token=…`.

## 5. Bild-Hosting

Instagram holt die Bilder per öffentlicher URL ab.

- **`github`** (Standard): Die Bilder landen im Branch `media` deines Repos und werden über `raw.githubusercontent.com` ausgeliefert. Dafür muss das **Repo öffentlich** sein.
- **`s3`**: Für ein privates Repo eignet sich z. B. Cloudflare R2 mit kostenlosem Kontingent und öffentlicher Bucket-URL. Setze `hosting.backend: s3` und trage die `S3_*`-Variablen ein.

## 6. Automatisch jeden Tag (GitHub Actions)

1. Das Projekt in ein GitHub-Repo pushen.
2. Unter *Settings → Secrets and variables → Actions* folgende Secrets anlegen: `GEMINI_API_KEY` oder `ANTHROPIC_API_KEY`, `IG_USER_ID`, `IG_ACCESS_TOKEN`, `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID` (und ggf. die `S3_*`-Secrets).
3. Unter *Actions → Good News täglich → Run workflow* einmal mit `dry_run` testen.

Danach läuft der Agent täglich um 06:40 Uhr Wiener Zeit. Die Zeit stellst du in `.github/workflows/daily.yml` ein, in UTC. Er wartet bis zu 3 Stunden auf deine Freigabe, ohne Antwort wird nichts gepostet. Die gerenderten Slides findest du außerdem als Artefakt im jeweiligen Run.

## Anpassen

| Was | Wo |
|---|---|
| Quellen, Handle, Akzentfarbe, Hashtags, ausgeschlossene Themen | `config.yaml` |
| Design wählen | `config.yaml` → `style` |
| Design ändern | `src/goodnews/templates/<stil>.html.j2` |
| LLM-Anbieter und Modell | `config.yaml` → `llm` |
| Redaktionsregeln fürs LLM | `src/goodnews/curate.py` → `_system_prompt` |
| Faktenprüfung | `src/goodnews/verify.py` |
| Kategorie-Überschriften | `src/goodnews/render.py` → `CATEGORY_TITLES` |

## Sicherheitsnetze

- URLs kommen **nie** vom Modell, sondern immer aus dem Feed. Erfundene Quellen sind damit ausgeschlossen.
- Ein zweiter LLM-Durchgang prüft jede Meldung gegen den Artikeltext und korrigiert oder verwirft sie.
- Unter `min_items` geprüften Meldungen wird nicht gepostet.
- `data/seen.json` verhindert Wiederholungen. Die tägliche Aktualisierung hält außerdem das Repo aktiv, sonst pausiert GitHub geplante Workflows nach 60 Tagen ohne Aktivität.
- Ein Feed, der ausfällt, wird übersprungen. Fehler meldet der Agent per Telegram.
- `--no-approval` postet ohne Freigabe. Das ist möglich, aber für einen News-Account nicht empfohlen.

## Struktur

```
config.yaml                     Einstellungen & Feeds
src/goodnews/
  feeds.py                      RSS abrufen, filtern, deduplizieren
  llm.py                        Anbieter-Wechsel: Gemini, Claude, Ollama, OpenAI-kompatibel
  curate.py                     Auswahl + Texte (strukturierte Ausgabe)
  verify.py                     Faktencheck gegen Volltext
  render.py                     Slides bauen, Auto-Fit, JPEG-Export, Caption
  templates/                    Designs: zeitung, poster, classic
  fonts/                        eingebettete Schriften + Lizenzen
  telegram.py                   Vorschau + Freigabe-Buttons
  hosting.py                    GitHub-Branch oder S3/R2
  instagram.py                  Karussell veröffentlichen
  main.py                       CLI: demo | run [--dry-run]
.github/workflows/daily.yml     Täglicher Lauf
data/seen.json                  Bereits verwendete Artikel
```
