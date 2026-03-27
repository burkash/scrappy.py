# Elite Web Scraper — Apex Edition

**The local-first, LLM-native web scraper with time-series intelligence.**
No cloud dependencies. No per-extraction billing. No layout-fragile selectors.

---

## Architecture

```
Elite Web Scraper v3.0
├── Extraction Engine         curl_cffi (TLS) + Playwright (JS) + Ollama (LLM)
├── Intelligence Layer        JSON-LD · Microdata · DOM heuristics · Shadow DOM · OCR
├── Data Layer                DuckDB — append-only field_history for delta queries
├── Monitoring Engine         APScheduler — cron-scheduled jobs with change alerting
└── Interface                 PyQt6 desktop application
```

---

## Key Capabilities

| Feature | Description |
|---|---|
| **Natural Language Extraction** | Describe what to extract in plain English; a local LLM finds it regardless of DOM structure |
| **TLS Fingerprint Impersonation** | `curl_cffi` impersonates Chrome 120 JA3/TLS — bypasses Cloudflare Bot Management at the transport layer |
| **Time-Series Price Tracking** | Every value is stored in DuckDB with timestamps; `LAG()` window queries reveal when prices changed and by how much |
| **Change Alerting** | Set threshold + direction filters per field; alerts appear in the Monitor tab instantly |
| **Scheduled Monitoring** | APScheduler cron jobs run scrapes on any cadence (hourly, daily, custom) |
| **Local LLM Sovereignty** | Qwen2.5 / Phi-3 via Ollama — inference stays on your machine, zero API cost |
| **Stealth Tiering** | Standard → Stealth → Aggressive, with a legally-gated acknowledgment for the highest tier |
| **Extraction Replay** | All raw results are persisted; re-query the History tab at any time |
| **Multi-Site Monitoring** | Monitor groups of URLs with a single NL schema; change events are unified in one log |
| **Profile System** | Save and reload complete scraping configurations including LLM settings |

---

## Installation

### 1. Python dependencies

```bash
pip install -r requirements.txt
```

### 2. Playwright browser

```bash
playwright install chromium
```

### 3. Ollama (optional — required for AI Query mode)

```bash
# macOS
brew install ollama
ollama serve                   # starts daemon on localhost:11434
ollama pull qwen2.5:7b         # recommended extraction model (~4 GB)
```

Other capable models: `phi3:mini` (2 GB), `llama3:8b` (5 GB), `mistral:7b` (4 GB)

### 4. Tesseract (optional — required for OCR fallback)

```bash
brew install tesseract          # macOS
sudo apt install tesseract-ocr  # Ubuntu/Debian
```

---

## Usage

```bash
python main.py           # Desktop GUI
./start.sh               # Same, via launcher script
./start.sh --api         # Desktop GUI + REST API on :8000
```

### AI Query Mode (Recommended)

1. Enter the target URL
2. Leave mode on **Auto**
3. Enable **Use local AI** and type your query:
   ```
   product name, current price, original price, availability, rating
   ```
4. Select your Ollama model (click **Check** to verify Ollama is running)
5. Click **Start Scraping**

Results are tagged `[AI]` in the results table and stored in DuckDB for history tracking.

### Scheduled Monitoring

1. Run a scrape on any URL
2. Switch to the **Monitor** tab
3. Click **+ Add Job** — set URL, query, cron schedule, and alert field
4. Change events appear in the Monitor change log; price drops are highlighted in teal

### Price History

Switch to the **History** tab, select a URL and field, click **Load** to view the full time-series with percentage changes.

---

## Stealth Tiers

| Tier | Method | Use Case |
|---|---|---|
| **Standard** | curl_cffi Chrome 120 TLS + UA rotation + random delays | 90% of commodity sites |
| **Stealth** | Standard + Playwright + webdriver masking + tracker blocking | JS-heavy sites, soft bot detection |
| **Aggressive** | Stealth + viewport/timezone spoofing | Requires legal acknowledgment (see below) |

---

## Data Storage

All scraped data is stored in:
```
~/.elite_scraper/data.duckdb
```

Schema:
- `scrape_runs` — session metadata
- `scrape_results` — raw field/value/URL triples per run
- `field_history` — append-only change log (used for delta queries)
- `monitor_jobs` — persistent scheduled job configurations

---

## Legal Notices and Warnings

> **READ THIS BEFORE USE**

### Authorization Requirement
This software must only be used to scrape websites for which you have explicit authorization, including:
- Your own infrastructure and web properties
- Sites with explicit written permission from the operator
- Environments where scraping is expressly permitted by the site's Terms of Service
- Academic and research environments with appropriate institutional authorization

### Terms of Service
Web scraping may violate the Terms of Service of target websites. You are **solely responsible** for reviewing and complying with the Terms of Service of any website you target.

### Legal Jurisdiction
Depending on your jurisdiction and the nature of the target, web scraping may implicate:
- **USA**: Computer Fraud and Abuse Act (CFAA), Digital Millennium Copyright Act (DMCA)
- **EU**: General Data Protection Regulation (GDPR), Database Directive
- **UK**: Computer Misuse Act
- Other national and regional cyber-crime legislation

### Personal Data
Do not scrape personally identifiable information (PII) without a lawful basis under applicable data protection law. The **GDPR** and equivalent regulations impose strict obligations on the collection and processing of personal data.

### Aggressive Mode
The "Aggressive" stealth tier employs advanced anti-detection techniques that may be interpreted as unauthorized circumvention of access controls. Use of this tier requires explicit in-application acknowledgment of the associated legal risks.

### Proxy Usage
This tool does not provide proxy infrastructure. If you supply third-party proxies, ensure your use complies with the proxy provider's Terms of Service and applicable law.

**The authors and contributors of this software accept no liability for any damages, legal actions, or consequences arising from its use. Use entirely at your own risk and responsibility.**

---

## Configuration Reference

`ScrapeConfig` key fields:

| Field | Default | Description |
|---|---|---|
| `nl_query` | `""` | Natural-language extraction query (AI mode) |
| `use_llm` | `False` | Enable Ollama LLM extraction pass |
| `llm_model` | `"qwen2.5:7b"` | Ollama model tag |
| `use_browser` | `False` | Use Playwright Chromium |
| `page_limit` | `1` | Maximum pages to follow via pagination |
| `concurrency` | `3` | Simultaneous connections (requests mode) |
| `stealth` | `True` | Enable stealth features |
| `proxies` | `[]` | Proxy URLs for rotation |

---

## LLM Training Roadmap (Phase 2)

The current architecture captures `(html_snapshot, nl_query, extracted_json)` tuples in DuckDB. After accumulating ~500 extraction runs, these become **training pairs** for supervised fine-tuning:

1. Export correction pairs: user-corrected extractions vs. model output
2. LoRA fine-tuning on `qwen2.5:1.5b` (~2h on Apple M-series, ~45min on RTX 4090)
3. Replace the base model with the domain-adapted checkpoint
4. Repeat monthly — the model compounds accuracy with usage

This creates a compounding moat: the tool gets more accurate the more it is used, and the model stays local.
