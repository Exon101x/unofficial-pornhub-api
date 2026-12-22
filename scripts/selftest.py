#!/usr/bin/env python3
"""Smoke-test a running pornhubdl server. Stdlib only.

Usage:
    python3 scripts/selftest.py [base_url] [video_page_url]

Defaults to http://127.0.0.1:8000. Checks /health, the browser UI,
and that an invalid resolve URL is rejected with a structured 400.
If a video page URL is given, also resolves it and checks the
response shape (this calls the live upstream via the server).
Set API_KEY in the environment if the server requires one.

Exit code 0 = all checks passed, 1 = a check failed, 2 = bad usage.
"""
from __future__ import annotations

import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request

TIMEOUT = 30


def fetch(base: str, path: str) -> tuple[int, bytes, dict]:
    headers = {}
    if key := os.environ.get("API_KEY"):
        headers["X-API-Key"] = key
    req = urllib.request.Request(base.rstrip("/") + path, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT) as resp:
            return resp.status, resp.read(), dict(resp.headers)
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read(), dict(exc.headers)


def check(name: str, ok: bool, detail: str = "") -> bool:
    print(f"{'PASS' if ok else 'FAIL'}  {name}" + (f"  ({detail})" if detail else ""))
    return ok


def main(argv: list[str]) -> int:
    if len(argv) > 3 or (len(argv) > 1 and argv[1] in ("-h", "--help")):
        print(__doc__)
        return 0 if len(argv) > 1 else 2
    base = argv[1] if len(argv) > 1 else "http://127.0.0.1:8000"
    video_url = argv[2] if len(argv) > 2 else None
    results = []

    try:
        status, body, _ = fetch(base, "/health")
    except OSError as exc:
        print(f"FAIL  server unreachable at {base}: {exc}")
        return 1
    try:
        health = json.loads(body)
    except ValueError:
        health = {}
    results.append(check(
        "GET /health", status == 200 and health.get("status") == "ok",
        f"status={status} version={health.get('version')}",
    ))

    status, body, headers = fetch(base, "/")
    results.append(check(
        "GET / (browser UI)", status == 200 and b"<html" in body.lower(),
        f"status={status}",
    ))

    bad = urllib.parse.quote("https://example.com/view_video.php?viewkey=abc")
    status, body, _ = fetch(base, f"/api/resolve?url={bad}")
    try:
        code = json.loads(body).get("error", {}).get("code")
    except ValueError:
        code = None
    results.append(check(
        "GET /api/resolve rejects non-PornHub URL",
        status == 400 and code == "invalid_url",
        f"status={status} code={code}",
    ))

    if video_url:
        quoted = urllib.parse.quote(video_url, safe="")
        status, body, _ = fetch(base, f"/api/resolve?url={quoted}")
        try:
            info = json.loads(body)
        except ValueError:
            info = {}
        formats = info.get("formats") or []
        results.append(check(
            "GET /api/resolve (live video)",
            status == 200 and bool(info.get("title")) and len(formats) > 0,
            f"status={status} formats={len(formats)}",
        ))

    passed = sum(results)
    print(f"\n{passed}/{len(results)} checks passed")
    return 0 if passed == len(results) else 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
