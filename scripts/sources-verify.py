#!/usr/bin/env python3
"""scripts/sources-verify.py — verify every URL in a source manifest is usable.

Method (rev. 5.1-final, owner feedback 2026-12-03):
  1. HTTP HEAD is the PRIMARY method. A 2xx/3xx final answer -> HEAD_OK.
  2. If HEAD does NOT yield 2xx/3xx (HTTP error, blocked HEAD, or connection
     failure), retry with a GET carrying "Range: bytes=0-0". A 2xx/206 final
     answer -> GET_RANGE_OK. At most a couple of bytes are transferred — full
     sources are NEVER downloaded by this tool. This removes the false FAILs
     that HEAD-only checking produces on servers that block HEAD but accept
     GET (e.g. sourceware.org observed in the rev. 5/5.1 audits).
  3. Statuses:
       HEAD_OK               HEAD returned 2xx/3xx
       GET_RANGE_OK          HEAD failed, the range GET answered 206 (Range
                             honoured — correct Content-Range, 1 byte)
       GET_OK_RANGE_IGNORED  HEAD failed, the range GET answered 200 (the
                             server IGNORED the Range header and returned the
                             full entity). The object is still fetchable via
                             GET — verified — but this is NOT GET_RANGE_OK:
                             the two statuses are never conflated. The client
                             still does not read the body (no full download).
       HTTP_ERROR            the host answered 4xx/5xx on BOTH methods (removed
                             file, hard 403): the host is reachable, the object
                             is not — deliberately distinct from UNREACHABLE
       UNREACHABLE           connection-level failure on BOTH methods (DNS,
                             connect, timeout)
       SKIP                  UNVERIFIED placeholder — nothing probed
  Exit codes: 0 — every entry is HEAD_OK, GET_RANGE_OK or GET_OK_RANGE_IGNORED
              (SKIP allowed); 1 — at least one UNREACHABLE or HTTP_ERROR;
              2 — usage/IO error.
  The full URL and every HTTP code (or the connection error) are always
  printed. Per Project Initiation v2 §11: do not imitate results; if a URL
  cannot be verified, say so.

Usage:
    python3 scripts/sources-verify.py [path/to/sources.lock]
"""

from __future__ import annotations

import os
import re
import sys
import urllib.error
import urllib.request
from datetime import datetime, timezone

URL_RE = re.compile(r'url\s*=\s*"([^"]+)"')
NAME_RE = re.compile(r'name\s*=\s*"([^"]+)"')

HEAD_TIMEOUT = 15   # seconds
GET_TIMEOUT = 20    # seconds
UA = "sources-verify/1.1 (HEAD primary; range GET bytes=0-0 fallback; no full downloads)"

OK_STATUSES = ("HEAD_OK", "GET_RANGE_OK", "GET_OK_RANGE_IGNORED")


def _final_code(resp) -> int:
    """urlopen may return the redirected final response; unwrap its status."""
    code = getattr(resp, "status", None)
    if code is None:  # very old urllib: geturl()/getcode()
        code = resp.getcode()
    return int(code)


def _request(url: str, method: str, rng: bool, timeout: int):
    """Return (code, None) on an HTTP answer, (None, reason) on failure."""
    headers = {"User-Agent": UA}
    if rng:
        headers["Range"] = "bytes=0-0"
    req = urllib.request.Request(url, method=method, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return _final_code(resp), None
    except urllib.error.HTTPError as e:
        return e.code, None
    except (urllib.error.URLError, TimeoutError, ConnectionError, OSError) as e:
        reason = getattr(e, "reason", e)
        return None, f"{type(e).__name__}: {reason}"


def verify_url(url: str):
    """Probe one URL. Returns (status, detail). Never downloads a body."""
    code, err = _request(url, "HEAD", rng=False, timeout=HEAD_TIMEOUT)
    if code is not None and 200 <= code < 400:
        return "HEAD_OK", f"(HEAD {code})"
    head_desc = f"HEAD {code}" if code is not None else f"HEAD conn-fail ({err})"

    gcode, gerr = _request(url, "GET", rng=True, timeout=GET_TIMEOUT)
    if gcode is not None and 200 <= gcode < 300:
        if gcode == 206:
            # 206 = Range honoured: the server sends a correct Content-Range
            # and 1 byte. The strongest GET-level proof.
            return "GET_RANGE_OK", f"({head_desc} -> GET-range {gcode}, Range honoured)"
        # 200 = the server IGNORED the Range header and returned the full
        # entity. The object is fetchable — verified — but NOT via a partial
        # response: keep a separate status, never report it as GET_RANGE_OK.
        return "GET_OK_RANGE_IGNORED", f"({head_desc} -> GET {gcode}, Range ignored by server)"
    if code is None and gcode is None:
        return "UNREACHABLE", f"(HEAD conn-fail: {err}; GET-range conn-fail: {gerr})"
    if code is not None or gcode is not None:
        gd = f"GET-range {gcode}" if gcode is not None else f"GET-range conn-fail ({gerr})"
        return "HTTP_ERROR", f"({head_desc}, {gd})"
    return "UNREACHABLE", f"({head_desc}; GET-range conn-fail: {gerr})"


def collect_entries(text: str):
    """Pair (name, url) — both may share a line, so never stop name tracking."""
    entries = []
    last_name = "<unknown>"
    for line in text.splitlines():
        m = NAME_RE.search(line)
        if m:
            last_name = m.group(1)
        m = URL_RE.search(line)
        if m:
            entries.append((last_name, m.group(1)))
    return entries


def main(lock_path: str, out=sys.stdout) -> int:
    if not os.path.exists(lock_path):
        print(f"FATAL: {lock_path} does not exist", file=sys.stderr)
        return 2

    with open(lock_path, "r", encoding="utf-8") as f:
        entries = collect_entries(f.read())

    print(f"# sources-verify run at {datetime.now(timezone.utc).isoformat()}", file=out)
    print("# method: HEAD primary; fallback GET Range bytes=0-0: 206 -> GET_RANGE_OK,", file=out)
    print("#         200 (Range ignored) -> GET_OK_RANGE_IGNORED; no full downloads", file=out)
    print(f"# entries: {len(entries)}", file=out)
    print(file=out)
    print(f"{'NAME':<30} {'STATUS':<20} URL", file=out)
    print(f"{'-'*30} {'-'*20} ---", file=out)

    counts = {"HEAD_OK": 0, "GET_RANGE_OK": 0, "GET_OK_RANGE_IGNORED": 0,
              "HTTP_ERROR": 0, "UNREACHABLE": 0, "SKIP": 0}
    for name, url in entries:
        if "UNVERIFIED" in url:
            counts["SKIP"] += 1
            print(f"{name:<30} {'SKIP':<20} {url}  (UNVERIFIED placeholder)", file=out)
            continue
        status, detail = verify_url(url)
        counts[status] += 1
        print(f"{name:<30} {status:<20} {url}  {detail}", file=out)

    print(file=out)
    print(f"Summary: {counts['HEAD_OK']} HEAD_OK, {counts['GET_RANGE_OK']} GET_RANGE_OK, "
          f"{counts['GET_OK_RANGE_IGNORED']} GET_OK_RANGE_IGNORED, "
          f"{counts['UNREACHABLE']} UNREACHABLE, {counts['HTTP_ERROR']} HTTP_ERROR, "
          f"{counts['SKIP']} SKIPPED (placeholder)", file=out)
    bad = counts["UNREACHABLE"] + counts["HTTP_ERROR"]
    print(f"Result: {'PASS' if bad == 0 else 'FAIL'} ({bad} not verified)", file=out)
    return 0 if bad == 0 else 1


if __name__ == "__main__":
    lock = sys.argv[1] if len(sys.argv) > 1 else "sources.lock"
    sys.exit(main(lock))
