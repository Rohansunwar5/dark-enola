from fastapi.middleware.cors import CORSMiddleware
from fastapi import FastAPI, HTTPException
from fastapi.responses import StreamingResponse
from pydantic import BaseModel
from typing import Optional, Tuple, Iterator, List, Dict
import requests
import json
import logging
from concurrent.futures import ThreadPoolExecutor, as_completed

# Logging setup
logging.basicConfig(level=logging.INFO)

# Global cache for site data
SITE_DATA = None

def load_site_data():
    """Fetch and cache site data at startup."""
    global SITE_DATA
    url = "https://raw.githubusercontent.com/WebBreacher/WhatsMyName/main/wmn-data.json"
    try:
        response = requests.get(url)
        response.raise_for_status()
        SITE_DATA = response.json()["sites"]
        logging.info("Successfully loaded site data.")
    except requests.RequestException as e:
        logging.error(f"Failed to fetch site data: {e}")
        SITE_DATA = None  # Ensure it's not used in a broken state

app = FastAPI()

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],  # Change this to specific origins if needed
    allow_credentials=True,
    allow_methods=["*"],  # Allow all methods (POST, GET, etc.)
    allow_headers=["*"],  # Allow all headers
)

@app.on_event("startup")
def startup_event():
    """Runs once when the app starts."""
    load_site_data()

def check_site(site, username, headers) -> Optional[Tuple[str, str]]:
    """Checks if the username exists on a given site."""
    site_name = site.get("name", "Unknown")

    uri_template = site.get("uri_check")
    if not uri_template or "{account}" not in uri_template:
        logging.warning(f"Skipping site '{site_name}' due to invalid or unsupported uri_check format: {uri_template}")
        return None

    try:
        uri_check = uri_template.format(account=username)
        res = requests.get(uri_check, headers=headers, timeout=10)

        estring_pos = site.get("e_string", "") in res.text
        estring_neg = site.get("m_string", "") in res.text
        expected_code = site.get("e_code", 200)

        if res.status_code == expected_code and estring_pos and not estring_neg:
            return site_name, uri_check
    except (requests.RequestException, KeyError, ValueError) as e:
        logging.warning(f"Error checking site '{site_name}': {e}")

    return None


def search_user_stream(username: str) -> Iterator[str]:
    """Performs username lookup and streams results as a JSON array."""
    if SITE_DATA is None:
        yield json.dumps([])  # Return an empty array if site data isn't loaded
        return

    headers = {
        "Accept": "text/html, application/xhtml+xml, application/xml;q=0.9,*/*;q=0.8",
        "Accept-Language": "en-US,en;q=0.8",
        "Accept-Encoding": "gzip, deflate",
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0;Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/104.0.0.0 Safari/537.36",
    }

    results: List[Dict[str, str]] = []
    yield "["  # Start JSON array

    first = True
    with ThreadPoolExecutor(max_workers=679) as executor:
        futures = {executor.submit(check_site, site, username, headers): site for site in SITE_DATA}

        for future in as_completed(futures):
            result = future.result()
            if result:
                site_name, uri_check = result
                new_entry = {"site": site_name, "url": uri_check}

                if not first:
                    yield ","
                yield json.dumps(new_entry)
                first = False  # Ensure commas separate objects properly

    yield "]"  # End JSON array

class UsernameRequest(BaseModel):
    username: str

@app.post("/search_username/")
def search_username(data: UsernameRequest):
    return StreamingResponse(search_user_stream(data.username), media_type="application/json")
