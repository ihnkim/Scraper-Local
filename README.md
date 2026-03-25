# NVIDIA GTC 2026 Session PDF Scraper

Downloads all presentation PDF files from the [NVIDIA GTC 2026 Asia Pacific Session Catalog](https://register.nvidia.com/flow/nvidia/gtc26/ap/page/catalogv?tab.catalogallsessionstab=16566177511100015Kus).

## How It Works

The GTC catalog runs on the **RainFocus** event platform, a JavaScript single-page application that renders session data dynamically. PDFs are not available as static links in the HTML — they are served through an internal API.

### Architecture

```
┌─────────────────────┐
│   Playwright opens   │──► Loads catalog page in Chromium
│   Chromium browser   │──► Handles cookie consent & login
└─────────┬───────────┘
          │
          │  Intercepts the browser's API request to capture
          │  3 required auth headers:
          │    • rfauthtoken
          │    • rfapiprofileid
          │    • rfwidgetid
          │
┌─────────▼───────────┐
│  Sessions API calls  │──► POST /events/api/sessions
│  via httpx (Python)  │──► Paginates with &from=0, &from=50, ...
└─────────┬───────────┘    (server page size is locked at 50)
          │
          │  Each session object has a `files` array.
          │  Entries with fileTypeAbbreviation == "FinalPresPDF"
          │  contain the direct PDF download URL on
          │  static.rainfocus.com
          │
┌─────────▼───────────┐
│  Download all PDFs   │──► Direct HTTP GET to each PDF URL
│  to downloaded_pdfs/ │──► Skips already-downloaded files
└─────────────────────┘
```

### Why Direct API Calls?

The catalog uses **virtual scrolling** — only items visible in the browser viewport exist in the DOM at any given time. This makes traditional browser automation (scrolling + clicking) unreliable:

- Clicking download buttons opens new tabs, which disrupts the scroll state
- The virtual scroll recycles DOM elements, so buttons disappear as you scroll past them
- Only ~50 items are in the DOM at any time, despite 900+ total sessions

By calling the API directly with captured auth headers, we reliably fetch **all** sessions and their PDF URLs in ~14 small API calls.

### API Details

| Detail | Value |
|---|---|
| Endpoint | `POST https://register.nvidia.com/events/api/sessions` |
| Auth | 3 custom headers captured from browser session |
| Pagination | Top-level `&from=N` parameter (N = 0, 50, 100, ...) |
| Page size | 50 (locked by server, cannot be overridden) |
| Response | JSON with `sectionList[].items[].files[]` containing PDF URLs |
| PDF host | `https://static.rainfocus.com/nvidia/gtc26/sess/...` |

## Prerequisites

- **Python 3.10+**
- **pip packages**: `playwright`, `httpx`
- **Chromium** (installed via Playwright)
- **NVIDIA GTC account** (free registration required to access the catalog)

## Setup

1. **Clone the repository**

   ```bash
   git clone <repo-url>
   cd Scraper-Local
   ```

2. **Install Python dependencies**

   ```bash
   pip install playwright httpx
   ```

3. **Install Chromium for Playwright**

   ```bash
   playwright install chromium
   ```

## Usage

```bash
python3 scrape_gtc_pdfs.py
```

### First Run

1. A Chromium browser window will open and navigate to the GTC catalog page.
2. If a **cookie consent banner** appears, it will be dismissed automatically.
3. If **login is required**, the script will pause and prompt you:
   ```
   *** Login required. Please log in via the browser. ***
   *** Waiting for you to complete login... ***
   ```
   Log in manually in the browser window. The script detects when login completes.
4. Your session is saved to `auth_session.json` so you won't need to log in again.
5. The script captures auth headers from the browser's API request, then paginates through the sessions API to find all PDF URLs.
6. All PDFs are downloaded to the `downloaded_pdfs/` folder.

### Subsequent Runs

The saved session in `auth_session.json` is reused automatically — no login needed (until the session expires).

Already-downloaded PDFs are skipped, so you can re-run safely to pick up new uploads.

### Example Output

```
Restoring session from auth_session.json...
Loading catalog page...
Session valid.

--- Fetching all sessions via API (page size=50) ---

  from=0: 100 items, +51 PDFs (total: 51)
  from=50: 100 items, +48 PDFs (total: 99)
  from=100: 100 items, +35 PDFs (total: 134)
  ...

============================================================
Total unique PDFs found: 203
============================================================

--- Downloading 203 PDFs ---

  [1/203] S62001.pdf (4521 KB)
  [2/203] S62045.pdf (8903 KB)
  ...

============================================================
Downloaded 203 / 203 PDFs
Saved to: /path/to/Scraper-Local/downloaded_pdfs
============================================================
```

## File Structure

```
Scraper-Local/
├── scrape_gtc_pdfs.py    # Main scraper script
├── .gitignore
├── README.md
├── auth_session.json     # Browser session (auto-generated, gitignored)
└── downloaded_pdfs/      # PDF output folder (auto-created, gitignored)
```

## Troubleshooting

| Issue | Solution |
|---|---|
| `Login timed out` | Complete the login within 5 minutes in the browser window |
| `Sessions API not captured` | The page may not have loaded fully. Check your internet connection and try again |
| `API error` | Your session may have expired. Delete `auth_session.json` and re-run to log in again |
| `HTTP 403 on PDF download` | The PDF may be restricted. The script continues with the next file |
| `0 PDFs found` | Verify the catalog URL is correct and that sessions have uploaded presentations |
