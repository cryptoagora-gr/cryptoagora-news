"""First step of a run: does cryptoagora.gr answer this machine?
The host drops every request from some GitHub addresses. Trying again from the same machine does not help, so the
run stops before any Gemini cost and starts a new one, which usually gets another address. At most MAX_TRIES runs.
Usage: python site_check.py podcast|publish    Writes ok=true or ok=false for the next steps."""
import json
import os
import subprocess
import sys
import time
from datetime import datetime
from zoneinfo import ZoneInfo

import requests

MAX_TRIES = 4
WP_URL = os.environ.get("WP_URL", "https://cryptoagora.gr")
UA = {"User-Agent": "cryptoagora-news/1.0"}


def log(msg):
    print(msg, flush=True)


def site_answers():
    user, pw = os.environ.get("WP_USER", ""), os.environ.get("WP_APP_PASSWORD", "")
    for wait in (15, 30, 0):
        try:
            r = requests.get(f"{WP_URL}/wp-json/wp/v2/posts", params={"per_page": 1, "_fields": "id"}, headers=UA,
                             auth=(user, pw) if user and pw else None, timeout=30)
            if r.status_code < 500:  # a wrong password or similar is for the main step to report
                return True
            log(f"[site] HTTP {r.status_code}")
        except requests.RequestException as e:
            log(f"[site] no answer: {type(e).__name__}")
        time.sleep(wait)
    return False


def nothing_to_do(job):
    """Today's episode is already out, so there is no reason to start more runs."""
    if job != "podcast" or any(os.environ.get(k) == "true" for k in ("FORCE", "VIDEO_TEST", "SHORT_ONLY", "REMOVE_EPISODES")):
        return False
    try:
        with open("state/podcast.json", encoding="utf-8") as f:
            days = [e.get("date") for e in json.load(f)["episodes"]]
    except (OSError, ValueError, KeyError):
        return False
    return datetime.now(ZoneInfo("Europe/Athens")).strftime("%Y-%m-%d") in days


def retry_command(job, attempt):
    cmd = ["gh", "workflow", "run", f"{job}.yml", "--ref", os.environ.get("GITHUB_REF_NAME") or "main",
           "-f", f"attempt={attempt + 1}"]
    names = {"podcast": ("force", "video_test", "short_only", "skip_social", "host"), "publish": ("telegram_test",)}[job]
    for n in names:  # the new run must do exactly what this one was asked to do
        v = os.environ.get(n.upper(), "").strip()
        if v and v != "false":
            cmd += ["-f", f"{n}={v}"]
    return cmd


def done(ok):
    with open(os.environ.get("GITHUB_OUTPUT", os.devnull), "a") as f:
        f.write(f"ok={'true' if ok else 'false'}\n")


def main(job):
    try:
        attempt = int(os.environ.get("ATTEMPT") or 1)
    except ValueError:
        attempt = 1
    if nothing_to_do(job) or site_answers():
        log(f"[site] ok, try {attempt}")
        return done(True)
    if attempt >= MAX_TRIES or os.environ.get("REMOVE_EPISODES") == "true":
        done(False)
        log(f"[site] {WP_URL} did not answer in {attempt} runs, giving up")
        sys.exit(1)
    time.sleep(60)
    subprocess.run(retry_command(job, attempt), check=True)
    log(f"[site] this machine is blocked, started run {attempt + 1} of {MAX_TRIES}")
    done(False)


if __name__ == "__main__":
    main(sys.argv[1])
