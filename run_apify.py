"""Run the H Mart Apify actor and save its results to hmart_dataset.json.

Needs env APIFY_TOKEN. APIFY_ACTOR_ID defaults to the CraveBox actor.
Exits non-zero if the run fails or too few targets came back ok, so a broken scrape never reaches prices_us.json.
"""
import json
import os
import sys
import time

import requests

API = "https://api.apify.com/v2"
ACTOR_ID = os.environ.get("APIFY_ACTOR_ID") or "GuWOcR7Fa5IxytseT"
TIMEOUT_SECS = 10800     # actor run limit (3 h); the full 109-target run needs about 1-2 h
MEMORY_MB = 2048   # Chromium crashes at 256 MB (run 2026-12-22: 15 of 109 targets in 1h45m)
MIN_OK_SHARE = 0.3
OUT = "hmart_dataset.json"


def main():
    token = os.environ.get("APIFY_TOKEN")
    if not token:
        print("APIFY_TOKEN is not set")
        return 1
    headers = {"Authorization": f"Bearer {token}"}
    with open("apify_input.json") as f:
        run_input = json.load(f)

    r = requests.post(f"{API}/acts/{ACTOR_ID}/runs", headers=headers, json=run_input,
                      params={"timeout": TIMEOUT_SECS, "memory": MEMORY_MB}, timeout=60)
    r.raise_for_status()
    run = r.json()["data"]
    print(f"Started run {run['id']}")

    deadline = time.time() + TIMEOUT_SECS + 600
    while run["status"] in ("READY", "RUNNING"):
        if time.time() > deadline:
            print("Gave up waiting for the run")
            return 1
        time.sleep(60)
        r = requests.get(f"{API}/actor-runs/{run['id']}", headers=headers, timeout=60)
        r.raise_for_status()
        run = r.json()["data"]
        print(f"  status: {run['status']}")

    # A run that hit its time limit still saved the results it finished, so TIMED-OUT is usable.
    if run["status"] not in ("SUCCEEDED", "TIMED-OUT"):
        print(f"Run ended with status {run['status']}")
        return 1

    r = requests.get(f"{API}/datasets/{run['defaultDatasetId']}/items", headers=headers,
                     params={"format": "json", "clean": "true"}, timeout=120)
    r.raise_for_status()
    items = r.json()
    ok = sum(1 for i in items if i.get("status") == "ok")
    print(f"{len(items)} results, {ok} ok")
    if not items or ok < MIN_OK_SHARE * len(run_input["targets"]):
        print("Too few good results; not merging")
        return 1
    with open(OUT, "w") as f:
        json.dump(items, f)
    return 0


if __name__ == "__main__":
    sys.exit(main())
