from fastapi.middleware.cors import CORSMiddleware
from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, Field
import logging
import threading
import enola_core as core

# Logging setup
logging.basicConfig(level=logging.INFO)

# Measured: 2 lookups at once in one process cost ~1s extra; 3 starved the GIL and dropped hits.
# Host-wide lookups at once = uvicorn --workers x this; each opens ~670 connections and burns
# ~8 CPU-seconds. Past what the host's network/CPU sustain, sites time out and hits drop silently:
# watch the "N slow sites skipped" log line (healthy: < ~10) when tuning --workers.
# core.POOL is sized for 2 (800 threads per lookup); raise both together.
LOOKUPS_PER_WORKER = 2
LOOKUP_SLOTS = threading.Semaphore(LOOKUPS_PER_WORKER)
# Give up queueing before nginx (60s default) or the client (90s) does, so a slot is never spent on
# a request nobody is waiting for anymore -- that pile-up is what made requests go missing.
QUEUE_WAIT = 40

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
    core.load_site_data()

class UsernameRequest(BaseModel):
    username: str = Field(pattern=core.USERNAME_PATTERN)

@app.post("/search_username/")
def search_username(data: UsernameRequest):
    if core.SITE_DATA is None:
        core.load_site_data()  # boot-time fetch failed; retry instead of serving empty results until restart
    if core.SITE_DATA is None:
        raise HTTPException(status_code=503, detail="Site list not loaded")
    if not LOOKUP_SLOTS.acquire(timeout=QUEUE_WAIT):
        raise HTTPException(status_code=503, detail="Enola busy, retry shortly")
    try:
        return core.lookup(data.username)
    finally:
        LOOKUP_SLOTS.release()
