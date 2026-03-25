"""
NVIDIA GTC 2026 AP Catalog - PDF Scraper

Strategy:
1. Load page to capture auth headers (rfauthtoken, rfapiprofileid, rfwidgetid)
2. Call sessions API with top-level `from` parameter (size is locked at 50)
3. Paginate: from=0, from=50, from=100, ... until all sessions are covered
4. Extract PDF URLs from the 'files' field, download them all
"""

import asyncio
import os
import re
import httpx
from pathlib import Path
from playwright.async_api import async_playwright, TimeoutError as PwTimeout

URL = "https://register.nvidia.com/flow/nvidia/gtc26/ap/page/catalogv?tab.catalogallsessionstab=16566177511100015Kus"
API_URL = "https://register.nvidia.com/events/api/sessions"
BASE_BODY = "tab.catalogallsessionstab=16566177511100015Kus&type=session&browserTimezone=Asia%2FSeoul&catalogDisplay=list"
DOWNLOAD_DIR = Path(__file__).parent / "downloaded_pdfs"
SESSION_FILE = Path(__file__).parent / "auth_session.json"
PAGE_SIZE = 50  # Locked by server

downloaded: dict[str, Path] = {}


def sanitize_filename(name: str) -> str:
    name = re.sub(r'[<>:"/\\|?*]', '_', name)
    return name[:200].strip()


async def main():
    DOWNLOAD_DIR.mkdir(exist_ok=True)

    captured_headers: dict = {}
    api_captured = asyncio.Event()

    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=False)

        if SESSION_FILE.exists():
            print(f"Restoring session from {SESSION_FILE.name}...")
            context = await browser.new_context(
                storage_state=str(SESSION_FILE),
                accept_downloads=True,
                viewport={"width": 1920, "height": 1080},
            )
        else:
            print("No saved session. You'll need to log in.")
            context = await browser.new_context(
                accept_downloads=True,
                viewport={"width": 1920, "height": 1080},
            )

        page = await context.new_page()

        # Intercept sessions API call to capture auth headers
        async def on_request(request):
            nonlocal captured_headers
            if "/events/api/sessions" in request.url and not api_captured.is_set():
                captured_headers = dict(request.headers)
                api_captured.set()

        page.on("request", on_request)

        print("Loading catalog page...")
        await page.goto(URL, wait_until="networkidle", timeout=60000)
        await page.wait_for_timeout(3000)

        # Handle cookie banner
        cookie_btn = page.locator(
            'button:has-text("Accept All"), button:has-text("Accept Cookies"), '
            'button:has-text("Accept all"), a:has-text("Accept All")'
        )
        try:
            if await cookie_btn.count() > 0 and await cookie_btn.first.is_visible():
                print("  Dismissing cookie banner...")
                await cookie_btn.first.click()
                await page.wait_for_timeout(3000)
                if URL not in page.url:
                    await page.goto(URL, wait_until="networkidle", timeout=60000)
                    await page.wait_for_timeout(3000)
        except Exception:
            pass

        # Handle login
        login_indicator = page.locator(
            'a:has-text("Sign In"), button:has-text("Sign In"), button:has-text("Log In")'
        )
        try:
            if await login_indicator.count() > 0 and await login_indicator.first.is_visible():
                print("\n*** Login required. Please log in via the browser. ***\n")
                try:
                    await login_indicator.first.wait_for(state="hidden", timeout=300000)
                except PwTimeout:
                    print("Login timed out.")
                    await browser.close()
                    return
                await page.wait_for_timeout(3000)
                await context.storage_state(path=str(SESSION_FILE))
                print(f"Session saved to {SESSION_FILE.name}")
                await page.goto(URL, wait_until="networkidle", timeout=60000)
                await page.wait_for_timeout(5000)
            else:
                await context.storage_state(path=str(SESSION_FILE))
                print("Session valid.")
        except Exception:
            pass

        # Wait for API capture
        if not api_captured.is_set():
            print("Waiting for sessions API...")
            try:
                await asyncio.wait_for(api_captured.wait(), timeout=30)
            except asyncio.TimeoutError:
                print("ERROR: Sessions API not captured.")
                await browser.close()
                return

        # Build request headers
        cookies = await context.cookies()
        cookie_str = "; ".join(f"{c['name']}={c['value']}" for c in cookies)
        headers = {
            "rfauthtoken": captured_headers["rfauthtoken"],
            "rfapiprofileid": captured_headers["rfapiprofileid"],
            "rfwidgetid": captured_headers["rfwidgetid"],
            "content-type": "application/x-www-form-urlencoded; charset=UTF-8",
            "referer": URL,
            "user-agent": captured_headers.get("user-agent", ""),
            "cookie": cookie_str,
        }

        # =================================================================
        # Paginate through ALL sessions
        # =================================================================
        print(f"\n--- Fetching all sessions via API (page size={PAGE_SIZE}) ---\n")

        all_pdfs: dict[str, dict] = {}  # url -> {filename, title, code}
        max_total = 0
        offset = 0

        async with httpx.AsyncClient(follow_redirects=True, timeout=60) as client:
            while True:
                body = f"{BASE_BODY}&from={offset}" if offset > 0 else BASE_BODY

                resp = await client.post(API_URL, content=body, headers=headers)
                data = resp.json()

                if data.get("responseCode") != "0":
                    print(f"  API error: {data.get('responseMessage')}")
                    break

                sections = data.get("sectionList", [])
                batch_items = 0
                batch_pdfs = 0

                for s in sections:
                    total = s.get("total", 0)
                    if total > max_total:
                        max_total = total

                    for item in s.get("items", []):
                        batch_items += 1
                        for f in item.get("files", []):
                            if f.get("url", "").lower().endswith(".pdf"):
                                batch_pdfs += 1
                                all_pdfs[f["url"]] = {
                                    "filename": f.get("filename", ""),
                                    "title": item.get("title", ""),
                                    "code": item.get("code", ""),
                                }

                print(f"  from={offset}: {batch_items} items, +{batch_pdfs} PDFs (total: {len(all_pdfs)})")

                if batch_items == 0:
                    break

                offset += PAGE_SIZE
                if offset >= max_total:
                    break

        print(f"\n{'=' * 60}")
        print(f"Total unique PDFs found: {len(all_pdfs)}")
        print(f"{'=' * 60}")

        # =================================================================
        # Download all PDFs
        # =================================================================
        if all_pdfs:
            print(f"\n--- Downloading {len(all_pdfs)} PDFs ---\n")

            async with httpx.AsyncClient(follow_redirects=True, timeout=120) as client:
                for i, (url, info) in enumerate(sorted(all_pdfs.items(), key=lambda x: x[1]["filename"]), 1):
                    safe_name = sanitize_filename(info["filename"])
                    if not safe_name.lower().endswith(".pdf"):
                        safe_name += ".pdf"

                    filepath = DOWNLOAD_DIR / safe_name
                    if filepath.exists():
                        downloaded[url] = filepath
                        print(f"  [{i}/{len(all_pdfs)}] SKIP (exists): {safe_name}")
                        continue

                    try:
                        resp = await client.get(url)
                        if resp.status_code == 200 and len(resp.content) > 1000:
                            filepath.write_bytes(resp.content)
                            downloaded[url] = filepath
                            print(f"  [{i}/{len(all_pdfs)}] {safe_name} ({len(resp.content) // 1024} KB)")
                        else:
                            print(f"  [{i}/{len(all_pdfs)}] FAIL {safe_name}: HTTP {resp.status_code}")
                    except Exception as e:
                        print(f"  [{i}/{len(all_pdfs)}] ERROR {safe_name}: {e}")

        print(f"\n{'=' * 60}")
        print(f"Downloaded {len(downloaded)} / {len(all_pdfs)} PDFs")
        print(f"Saved to: {DOWNLOAD_DIR.resolve()}")
        print(f"{'=' * 60}")

        await context.storage_state(path=str(SESSION_FILE))
        await browser.close()


if __name__ == "__main__":
    asyncio.run(main())
