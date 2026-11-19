"""WhatsMyName username lookup, shared by the VPS service (enolaapi.py) and AWS Lambda (lambda_function.py)."""
import logging
from concurrent.futures import ThreadPoolExecutor, as_completed, TimeoutError as FuturesTimeout
from typing import Optional, Tuple
import requests

# Measured: the slowest real hit took 10.6s; whatever is still pending after that is a site timing
# out or failing. Counted from the last submit, so every site gets at least this long.
LOOKUP_DEADLINE = 12
# Usernames are pasted into site URLs (some as subdomains), so anything else could point checks at
# arbitrary hosts.
USERNAME_PATTERN = r"^[A-Za-z0-9._-]{1,64}$"
# Reused across requests: creating ~670 threads per lookup cost ~9s on its own, because each
# Thread.start() waits for the GIL that the already-running checks are fighting over.
# ~800 per concurrent lookup (~670 GET sites + stragglers): the VPS runs 2 per worker. Threads are
# created lazily, so Lambda (1 lookup per environment) only ever creates ~670.
POOL = ThreadPoolExecutor(max_workers=1600)

HEADERS = {
    "Accept": "text/html, application/xhtml+xml, application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.8",
    "Accept-Encoding": "gzip, deflate",
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0;Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/104.0.0.0 Safari/537.36",
}

# Global cache for site data
SITE_DATA = None

def load_site_data():
    """Fetch and cache site data."""
    global SITE_DATA
    url = "https://raw.githubusercontent.com/WebBreacher/WhatsMyName/main/wmn-data.json"
    try:
        response = requests.get(url, timeout=30)
        response.raise_for_status()
        # POST-based sites carry the account in post_body, not uri_check; this checker only does GETs.
        SITE_DATA = [s for s in response.json()["sites"] if "{account}" in (s.get("uri_check") or "")]
        logging.info(f"Successfully loaded {len(SITE_DATA)} sites.")
    except (requests.RequestException, KeyError, ValueError) as e:
        logging.error(f"Failed to fetch site data: {e}")

def check_site(site, username) -> Optional[Tuple[str, str]]:
    """Checks if the username exists on a given site."""
    site_name = site.get("name", "Unknown")
    try:
        uri_check = site["uri_check"].format(account=username)
        res = requests.get(uri_check, headers=HEADERS, timeout=10)

        estring_pos = site.get("e_string", "") in res.text
        estring_neg = site.get("m_string", "") in res.text
        expected_code = site.get("e_code", 200)

        if res.status_code == expected_code and estring_pos and not estring_neg:
            return site_name, uri_check
    except Exception as e:  # one broken site must never fail the whole lookup
        logging.warning(f"Error checking site '{site_name}': {e}")

    return None

def lookup(username: str) -> list:
    """Checks all sites in parallel; returns the hits found within LOOKUP_DEADLINE."""
    futures = [POOL.submit(check_site, site, username) for site in SITE_DATA]
    hits = []
    try:
        for future in as_completed(futures, timeout=LOOKUP_DEADLINE):
            if result := future.result():
                hits.append({"site": result[0], "url": result[1]})
    except FuturesTimeout:
        pending = sum(not f.done() for f in futures)
        logging.info(f"'{username}': {len(hits)} hits, {pending} slow sites skipped at {LOOKUP_DEADLINE}s deadline")
    return hits
