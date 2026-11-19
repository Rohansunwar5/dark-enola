"""AWS Lambda entry point behind an API Gateway HTTP API: POST {"username": "..."} -> [{"site", "url"}],
the same contract as the VPS /search_username/ endpoint. One lookup per invocation; Lambda scales out.
Only the darkmap server calls it (route /enola/search_username), proving itself with the x-enola-key header."""
import base64
import functools
import hmac
import json
import logging
import os
import random
import re
import socket
import time
from concurrent.futures import ThreadPoolExecutor
import enola_core as core

logging.getLogger().setLevel(logging.INFO)  # Lambda defaults to WARNING; keep the "slow sites skipped" line

# Measured: a lookup resolves ~670 hosts within a second; AWS's resolver throttles that burst and
# ~257 checks per lookup failed with EAI_AGAIN ("Temporary failure in name resolution"), all from
# the end of the site list. Retry throttled lookups with jitter, and cache answers so warm runs skip DNS.
# ponytail: cache ignores DNS TTLs for the environment's lifetime (hours at most); add a TTL if a site moves.
_getaddrinfo = socket.getaddrinfo

@functools.lru_cache(maxsize=4096)  # exceptions aren't cached, so failures are retried next lookup
def _resolve(*args):
    for attempt in range(5):
        try:
            return _getaddrinfo(*args)
        except socket.gaierror as e:
            if e.errno != socket.EAI_AGAIN or attempt == 4:
                raise
            time.sleep(random.uniform(0.1, 0.5) * (attempt + 1))

socket.getaddrinfo = lambda *args, **kwargs: _getaddrinfo(*args, **kwargs) if kwargs else _resolve(*args)

# ThreadPoolExecutor only roughly tracks idle threads, so each 669-check burst spawns ~185 new ones
# until max_workers (measured: 402 -> 587 -> 769 -> 968 -> 1162 over 5 lookups). Lambda allows 1024
# threads per environment, so the VPS-sized pool (1600) died with "can't start new thread" after
# ~5 warm lookups. One lookup per environment needs ~670.
core.POOL = ThreadPoolExecutor(max_workers=800)
core.load_site_data()  # once per execution environment, reused while it stays warm

def respond(status, body):
    return {"statusCode": status, "headers": {"Content-Type": "application/json"}, "body": json.dumps(body)}

API_KEY = os.environ.get("ENOLA_API_KEY", "")  # same value as ENOLA_API_KEY in the server's .env

def lambda_handler(event, context):
    # The API Gateway URL is public; without the key, callers could skip the server's login and rate limits.
    # Fails closed: an unset key rejects everything.
    if not API_KEY or not hmac.compare_digest((event.get("headers") or {}).get("x-enola-key", ""), API_KEY):
        return respond(403, {"detail": "Forbidden"})
    body = event.get("body") or ""
    if event.get("isBase64Encoded"):
        body = base64.b64decode(body).decode()
    try:
        username = json.loads(body)["username"].strip()
    except (ValueError, KeyError, TypeError, AttributeError):
        return respond(400, {"detail": 'Body must be JSON: {"username": "..."}'})
    if not re.fullmatch(core.USERNAME_PATTERN, username):
        return respond(400, {"detail": "Invalid username"})
    if core.SITE_DATA is None:
        core.load_site_data()  # cold-start fetch failed; retry instead of failing every request
    if core.SITE_DATA is None:
        return respond(503, {"detail": "Site list not loaded"})
    return respond(200, core.lookup(username))
