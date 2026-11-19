"""Run: python test_enolaapi.py  — checks the lookup deadline drops slow sites without losing fast hits."""
import json
import os
import time
import enola_core as core

def fake_check(site, username):
    time.sleep(site["delay"])
    return (site["name"], f"https://{site['name']}/{username}") if site["hit"] else None

core.check_site = fake_check
core.load_site_data = lambda: None  # no network: lambda_function calls it on import
core.LOOKUP_DEADLINE = 1
core.SITE_DATA = [
    {"name": "fast-hit", "delay": 0.1, "hit": True},
    {"name": "fast-miss", "delay": 0.1, "hit": False},
    {"name": "slow-hit", "delay": 3, "hit": True},
]

start = time.time()
hits = core.lookup("bob")
elapsed = time.time() - start
assert hits == [{"site": "fast-hit", "url": "https://fast-hit/bob"}], hits
assert elapsed < 2, f"deadline not honoured: {elapsed:.1f}s"
print(f"ok: {hits} in {elapsed:.1f}s")

# Lambda handler: same contract, only callers with the server's key, and usernames that could
# redirect checks to other hosts are refused.
os.environ["ENOLA_API_KEY"] = "test-key"
import lambda_function as lf
KEY = {"x-enola-key": "test-key"}
ok = lf.lambda_handler({"headers": KEY, "body": json.dumps({"username": "bob"})}, None)
assert ok["statusCode"] == 200 and json.loads(ok["body"])[0]["site"] == "fast-hit", ok
assert lf.lambda_handler({"body": json.dumps({"username": "bob"})}, None)["statusCode"] == 403
assert lf.lambda_handler({"headers": {"x-enola-key": "wrong"}, "body": json.dumps({"username": "bob"})}, None)["statusCode"] == 403
assert lf.lambda_handler({"headers": KEY, "body": json.dumps({"username": "evil.com/#"})}, None)["statusCode"] == 400
assert lf.lambda_handler({"headers": KEY, "body": "not json"}, None)["statusCode"] == 400
print("ok: lambda handler")
