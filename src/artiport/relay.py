"""Hands saved answers to the operator's delivery command, on the machine the agents run on."""

import json
import subprocess
import sys
import time

import httpx

WAIT_SECONDS = 25
OUTAGE_SECONDS = 5
DELIVERY_SECONDS = 120


def deliver(command, item):
    try:
        result = subprocess.run(
            [*command, item["reply_to"]],
            input=json.dumps(item),
            capture_output=True,
            text=True,
            timeout=DELIVERY_SECONDS,
        )
    except (OSError, subprocess.TimeoutExpired) as error:
        return str(error)[-500:]
    if result.returncode == 0:
        return None
    return result.stderr.strip()[-500:] or f"The delivery command exited {result.returncode}"


def run(client, command):
    delivered = set()
    while True:
        try:
            response = client.get("/api/answers/pending", params={"wait": WAIT_SECONDS})
            response.raise_for_status()
            for item in response.json()["items"]:
                key = (item["id"], item["number"])
                # An outage after a delivery must not send the same words twice.
                error = None if key in delivered else deliver(command, item)
                if error is None:
                    delivered.add(key)
                print(json.dumps({"artifact": key[0], "number": key[1], "error": error}))
                sys.stdout.flush()
                client.post(
                    f"/api/artifacts/{key[0]}/answers/{key[1]}/delivery", json={"error": error}
                ).raise_for_status()
        except httpx.HTTPError as error:
            if isinstance(error, httpx.HTTPStatusError) and error.response.status_code < 500:
                raise
            print(json.dumps({"outage": str(error)}), file=sys.stderr, flush=True)
            time.sleep(OUTAGE_SECONDS)
