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
  4. Manifest records vs URL probes (rev. 5.2, F1 fix — owner feedback
     2026-12-04): one manifest record = one source artifact. A record may
     carry ONE alternate URL (alt_url, e.g. ncurses in sources-full.lock).
     The alternate URL is probed separately and reported separately, but it
     is NOT a separate artifact. Statuses are aggregated per record:
       OK            primary URL verified; a working primary with an
                     unavailable alternate is a WARNING, never a FAIL
       OK_FALLBACK   primary unavailable, alternate verified — the artifact
                     IS available (warning: degraded path; S2 re-checks it
                     in the download chain primary -> alt_url)
       FAIL          BOTH the primary and the alternate URL are unavailable
                     (a record without any available URL)
       SKIP          UNVERIFIED placeholder — nothing probed
     Two distinct fallback mechanisms are never conflated: (a) the
     method-level HEAD -> GET Range bytes=0-0 fallback INSIDE one URL probe;
     (b) the URL-level primary -> alternate fallback ACROSS the URLs of the
     same record. The verifier only probes — the S2 download chain
     (primary -> alt_url -> mirrors.kernel.org) downloads each artifact once.
  Exit codes: 0 — every ARTIFACT is OK or OK_FALLBACK (SKIP allowed);
              1 — at least one artifact FAIL; 2 — usage/IO error.
  The full URL and every HTTP code (or the connection error) are always
  printed for every probe. Per Project Initiation v2 §11: do not imitate
  results; if a URL cannot be verified, say so.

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

# Word boundary required: without it, `alt_url = "..."` also matched URL_RE
# and collect_entries() counted the ncurses alternate URL as a 61st artifact
# while the S0 documentation expected 60 (finding F1, 2026-12-04).
# (?<![\w-]) blocks alt_url / alt_url_provenance but matches plain `url = "..."`.
PRIMARY_URL_RE = re.compile(r'(?<![\w-])url\s*=\s*"([^"]+)"')
ALT_URL_RE = re.compile(r'(?<![\w-])alt_url\s*=\s*"([^"]+)"')
NAME_RE = re.compile(r'name\s*=\s*"([^"]+)"')
URL_RE = PRIMARY_URL_RE  # backwards-compatible alias (primary URLs only)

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
        # The error answer (403/404/any 4xx-5xx) carries a real HTTPResponse
        # over an open socket. The body is never read (no full download), but
        # the response object MUST be closed on every path — it is a
        # tempfile._TemporaryFileWrapper subclass, so an unclosed one makes
        # the GC emit "Implicitly cleaning up HTTPError ...". The finally
        # guarantees the close even if the return path is interrupted.
        try:
            return e.code, None
        finally:
            e.close()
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


def collect_records(text: str):
    """Group a manifest into records: one artifact = (name, primary URL,
    optional alternate URL).

    One manifest record may carry a second address (alt_url — e.g. ncurses
    in sources-full.lock). Both addresses belong to the SAME artifact; the
    alternate is never counted as a separate artifact (F1). Comment lines
    (# ...) are ignored so prose mentioning `url = "..."` can never be
    collected. `name` and URL fields may share a line — never stop name
    tracking.
    """
    records = []
    current = None
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        m = NAME_RE.search(line)
        if m:
            if current is not None:
                records.append(current)
            current = {"name": m.group(1), "url": None, "alt_url": None}
        if current is None:
            continue
        m = PRIMARY_URL_RE.search(line)
        if m:
            current["url"] = m.group(1)
        m = ALT_URL_RE.search(line)
        if m:
            current["alt_url"] = m.group(1)
    if current is not None:
        records.append(current)
    return records


def collect_entries(text: str):
    """(name, primary URL) pairs — pre-rev. 5.2 API, primary URLs only.

    The alternate URL is deliberately NOT returned here: it belongs to the
    record above and is never an artifact of its own (F1).
    """
    return [(r["name"], r["url"]) for r in collect_records(text)
            if r["url"] is not None]


def _probe(url: str):
    """One URL probe; UNVERIFIED placeholders are skipped, not contacted."""
    if "UNVERIFIED" in url:
        return "SKIP", "(UNVERIFIED placeholder)"
    return verify_url(url)


def main(lock_path: str, out=sys.stdout) -> int:
    if not os.path.exists(lock_path):
        print(f"FATAL: {lock_path} does not exist", file=sys.stderr)
        return 2

    with open(lock_path, "r", encoding="utf-8") as f:
        records = collect_records(f.read())

    n_primary = sum(1 for r in records if r["url"] is not None)
    n_alt = sum(1 for r in records if r["alt_url"] is not None)
    print(f"# sources-verify run at {datetime.now(timezone.utc).isoformat()}", file=out)
    print("# method: HEAD primary; fallback GET Range bytes=0-0: 206 -> GET_RANGE_OK,", file=out)
    print("#         200 (Range ignored) -> GET_OK_RANGE_IGNORED; no full downloads", file=out)
    print(f"# records: {len(records)} manifest artifacts = {n_primary} primary URLs "
          f"+ {n_alt} alternate URLs = {n_primary + n_alt} URL probes "
          f"(rev. 5.2: an alternate URL is NOT a separate artifact)", file=out)
    print(file=out)
    print(f"{'NAME':<30} {'STATUS':<20} URL", file=out)
    print(f"{'-'*30} {'-'*20} ---", file=out)

    probes = {"HEAD_OK": 0, "GET_RANGE_OK": 0, "GET_OK_RANGE_IGNORED": 0,
              "HTTP_ERROR": 0, "UNREACHABLE": 0, "SKIP": 0}
    artifacts = {"OK": 0, "OK_FALLBACK": 0, "FAIL": 0, "SKIP": 0}
    warnings = []
    for rec in records:
        name, prim, alt = rec["name"], rec["url"], rec["alt_url"]

        # primary URL probe (method-level fallback HEAD -> GET Range inside)
        p_status = None
        if prim is not None:
            p_status, p_detail = _probe(prim)
            probes[p_status] += 1
            print(f"{name:<30} {p_status:<20} {prim}  {p_detail}", file=out)

        # a placeholder record is skipped entirely: nothing probed, the
        # alternate (if any) is intentionally not contacted either
        if p_status == "SKIP":
            artifacts["SKIP"] += 1
            continue

        # alternate URL probe — SAME record, SAME artifact, separate URL
        a_status = None
        if alt is not None:
            a_status, a_detail = _probe(alt)
            probes[a_status] += 1
            print(f"{name:<27} [alt] {a_status:<20} {alt}  {a_detail}", file=out)

        # artifact aggregation (URL-level primary -> alternate fallback)
        p_ok = p_status in OK_STATUSES
        a_ok = a_status in OK_STATUSES
        if p_ok:
            artifacts["OK"] += 1
            if alt is not None and not a_ok:
                warnings.append(f"{name}: alternate URL {a_status} "
                                f"(primary OK — warning, not a FAIL)")
        elif a_ok:
            artifacts["OK_FALLBACK"] += 1
            warnings.append(f"{name}: primary {p_status} — artifact available "
                            f"via alternate URL (OK_FALLBACK; S2 re-checks)")
        else:
            artifacts["FAIL"] += 1

    print(file=out)
    print(f"Summary (URL probes): {probes['HEAD_OK']} HEAD_OK, {probes['GET_RANGE_OK']} GET_RANGE_OK, "
          f"{probes['GET_OK_RANGE_IGNORED']} GET_OK_RANGE_IGNORED, "
          f"{probes['UNREACHABLE']} UNREACHABLE, {probes['HTTP_ERROR']} HTTP_ERROR, "
          f"{probes['SKIP']} SKIPPED (placeholder)", file=out)
    print(f"Artifacts: records={len(records)} OK={artifacts['OK']} "
          f"OK_FALLBACK={artifacts['OK_FALLBACK']} FAIL={artifacts['FAIL']} "
          f"SKIP={artifacts['SKIP']} warnings={len(warnings)}", file=out)
    for w in warnings:
        print(f"  warning: {w}", file=out)
    bad = artifacts["FAIL"]
    print(f"Result: {'PASS' if bad == 0 else 'FAIL'} ({bad} not verified)", file=out)
    return 0 if bad == 0 else 1


if __name__ == "__main__":
    lock = sys.argv[1] if len(sys.argv) > 1 else "sources.lock"
    sys.exit(main(lock))
