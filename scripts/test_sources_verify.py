#!/usr/bin/env python3
"""scripts/test_sources_verify.py — self-tests for scripts/sources-verify.py.

Covers the rev. 5.1-final contract (owner feedback 2026-12-03, round 2):
  * HEAD primary — a HEAD-answering server gives HEAD_OK;
  * GET Range bytes=0-0 fallback — a server that BLOCKS HEAD (403) but honours
    the Range gives GET_RANGE_OK (206 + correct Content-Range);
  * a server that IGNORES Range and answers 200 gives GET_OK_RANGE_IGNORED —
    a distinct status, never conflated with GET_RANGE_OK;
  * HTTP_ERROR — 4xx on BOTH methods (reachable host, missing/forbidden
    object), both codes preserved in the output;
  * UNREACHABLE — connection-level failure on both methods;
  * redirects are followed (HEAD 301 -> final 200 -> HEAD_OK);
  * the client CLOSES every response (keep-alive server finishes cleanly);
  * the client NEVER READS the body on the fallback — not even when the server
    sends the full entity after ignoring Range (no full downloads, ever);
  * the range GET really sends "Range: bytes=0-0";
  * exit codes: 0 all verified (incl. GET_OK_RANGE_IGNORED), 1 any not
    verified, 2 usage/IO error.

All servers are local throwaway instances on 127.0.0.1; nothing external is
contacted. Run: python3 scripts/test_sources_verify.py
"""

from __future__ import annotations

import http.client
import io
import os
import socket
import subprocess
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


def load_module():
    """Import sources-verify.py (dash in filename) as a module."""
    import importlib.util
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "sources-verify.py")
    spec = importlib.util.spec_from_file_location("sources_verify", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


SV = load_module()

LOG = []          # (method, range_header, path) per received request
BODY = b"0123456789abcdef"  # 16 B stand-in "tarball"
STATUSES = ("HEAD_OK", "GET_RANGE_OK", "GET_OK_RANGE_IGNORED",
            "HTTP_ERROR", "UNREACHABLE", "SKIP")


class _Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.0"

    def _log(self):
        LOG.append((self.command, self.headers.get("Range"), self.path))

    def do_HEAD(self):
        self._log()
        self._answer(head=True)

    def do_GET(self):
        self._log()
        self._answer(head=False)

    def _not_found(self):
        self.send_response(404)
        self.send_header("Content-Length", "0")
        self.end_headers()

    def _forbidden(self):
        self.send_response(403)
        self.send_header("Content-Length", "0")
        self.end_headers()

    def _serve_object(self, head: bool):
        """Range-honouring object: 206 + Content-Range for bytes=0-0, else 200."""
        rng = self.headers.get("Range")
        if rng == "bytes=0-0" and not head:
            self.send_response(206)
            self.send_header("Content-Range", "bytes 0-0/16")
            self.send_header("Content-Length", "1")
            self.end_headers()
            self.wfile.write(BODY[:1])
        else:
            self.send_response(200)
            self.send_header("Content-Length", str(len(BODY)))
            self.end_headers()
            if not head:
                self.wfile.write(BODY)

    def _answer(self, head: bool):
        mode = self.server.mode  # normal | block-head | ignore-range | gone | forbidden | redirect
        if self.path == "/real.tar.xz" and mode == "redirect":
            self._serve_object(head)  # redirect target: answer normally
            return
        if mode == "redirect":
            self.send_response(301)
            self.send_header("Location", "/real.tar.xz")
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        if mode == "gone":
            self._not_found()
            return
        if mode == "forbidden":
            self._forbidden()
            return
        if head and mode in ("block-head", "ignore-range"):
            self._forbidden()
            return
        if not head and mode == "ignore-range":
            # pretend the Range header does not exist: full entity, 200
            self.send_response(200)
            self.send_header("Content-Length", str(len(BODY)))
            self.end_headers()
            self.wfile.write(BODY)  # server SENDS the full body; client must not READ it
            return
        self._serve_object(head)

    def log_message(self, *a):  # silence
        pass


class _KeepAliveHandler(_Handler):
    """HTTP/1.1 keep-alive variant: finish() runs only after the connection
    closes, so the event proves the client closed the response cleanly."""
    protocol_version = "HTTP/1.1"

    def finish(self):
        super().finish()
        ev = getattr(self.server, "closed_event", None)
        if ev is not None:
            ev.set()


def start_server(mode, handler=_Handler):
    srv = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    srv.mode = mode
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    srv.serve_thread = t  # kept so tearDownClass can join the background thread
    t.start()
    return srv


def closed_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


def write_lock(urls):
    fd, path = tempfile.mkstemp(suffix=".lock")
    with os.fdopen(fd, "w") as f:
        f.write("# test manifest\n")
        for i, url in enumerate(urls):
            f.write(f'[[sources]]\nname = "pkg{i}"; url = "{url}"; md5 = "x"\n')
    return path


def write_lock_records(records):
    """records: list of (name, primary_url, alt_url_or_None).

    The alt_url is written the way sources-full.lock writes it: its own
    field line after the record line, followed by an alt_url_provenance
    line (long prose that must never be collected as a URL)."""
    fd, path = tempfile.mkstemp(suffix=".lock")
    with os.fdopen(fd, "w") as f:
        f.write("# test manifest (records with optional alternate URLs)\n")
        for name, url, alt in records:
            f.write(f'[[sources]]\nname = "{name}"; url = "{url}"; md5 = "x"\n')
            if alt is not None:
                f.write(f'alt_url = "{alt}";\n')
                f.write('alt_url_provenance = "test: primary url kept as the download '
                        'target; chain primary -> alt_url at S2"\n')
    return path


class SourcesVerifyTests(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.normal = start_server("normal")
        cls.blocker = start_server("block-head")
        cls.ignorer = start_server("ignore-range")
        cls.gone = start_server("gone")
        cls.forbidden = start_server("forbidden")
        cls.redirector = start_server("redirect")
        cls.keepalive = start_server("normal", _KeepAliveHandler)
        cls.keepalive.closed_event = threading.Event()
        cls.dead_port = closed_port()
        cls.base = {}
        for name, srv in (("n", cls.normal), ("b", cls.blocker), ("i", cls.ignorer),
                          ("g", cls.gone), ("f", cls.forbidden),
                          ("r", cls.redirector), ("k", cls.keepalive)):
            cls.base[name] = f"http://127.0.0.1:{srv.server_address[1]}"

    @classmethod
    def tearDownClass(cls):
        for s in (cls.normal, cls.blocker, cls.ignorer, cls.gone,
                  cls.forbidden, cls.redirector, cls.keepalive):
            s.shutdown()                    # stop the serve_forever loop
            s.server_close()                # close the listening socket — without
                                            # this, the socket object is collected
                                            # un-closed at exit ("unclosed socket")
            s.serve_thread.join(timeout=5)  # background thread finished

    def run_main(self, urls):
        lock = write_lock(urls)
        out = io.StringIO()
        code = SV.main(lock, out=out)
        os.unlink(lock)
        rows = {}
        for line in out.getvalue().splitlines():
            parts = line.split()
            if len(parts) >= 3 and parts[0].startswith("pkg") and parts[1] in STATUSES:
                rows[parts[0]] = (parts[1], " ".join(parts[2:]))
        return code, rows, out.getvalue()

    def run_records(self, records):
        """records: list of (name, primary_url, alt_url_or_None).

        Returns (code, rows, text); rows keyed by (name, "primary"|"alt")."""
        lock = write_lock_records(records)
        out = io.StringIO()
        code = SV.main(lock, out=out)
        os.unlink(lock)
        text = out.getvalue()
        rows = {}
        for line in text.splitlines():
            parts = line.split()
            if len(parts) >= 3 and parts[1] in STATUSES:
                rows[(parts[0], "primary")] = (parts[1], " ".join(parts[2:]))
            elif len(parts) >= 4 and parts[1] == "[alt]" and parts[2] in STATUSES:
                rows[(parts[0], "alt")] = (parts[2], " ".join(parts[3:]))
        return code, rows, text

    # -- HEAD primary -------------------------------------------------------

    def test_head_primary(self):
        LOG.clear()
        code, rows, _ = self.run_main([f"{self.base['n']}/pkg.tar.xz"])
        self.assertEqual(rows["pkg0"][0], "HEAD_OK")
        self.assertIn("HEAD 200", rows["pkg0"][1])
        self.assertEqual(code, 0)
        self.assertEqual(LOG, [("HEAD", None, "/pkg.tar.xz")])

    # -- Range honoured: 206 + correct Content-Range -> GET_RANGE_OK --------

    def test_head_blocked_but_get_range_ok(self):
        LOG.clear()
        code, rows, _ = self.run_main([f"{self.base['b']}/pkg.tar.xz"])
        self.assertEqual(rows["pkg0"][0], "GET_RANGE_OK")
        self.assertIn("HEAD 403", rows["pkg0"][1])
        self.assertIn("GET-range 206", rows["pkg0"][1])
        self.assertIn("Range honoured", rows["pkg0"][1])
        self.assertEqual(code, 0)
        # the client sent exactly the bytes=0-0 range on the GET
        self.assertIn(("GET", "bytes=0-0", "/pkg.tar.xz"), LOG)

    # -- Range ignored: 200 -> GET_OK_RANGE_IGNORED, never GET_RANGE_OK -----

    def test_range_ignored_200_gives_distinct_status(self):
        LOG.clear()
        code, rows, _ = self.run_main([f"{self.base['i']}/pkg.tar.xz"])
        self.assertEqual(rows["pkg0"][0], "GET_OK_RANGE_IGNORED")
        self.assertNotEqual(rows["pkg0"][0], "GET_RANGE_OK")  # never conflated
        self.assertIn("HEAD 403", rows["pkg0"][1])
        self.assertIn("GET 200", rows["pkg0"][1])
        self.assertIn("Range ignored", rows["pkg0"][1])
        self.assertNotIn("206", rows["pkg0"][1])
        self.assertEqual(code, 0)  # still a VERIFIED status for the exit code
        self.assertIn(("GET", "bytes=0-0", "/pkg.tar.xz"), LOG)

    def test_summary_keeps_ignored_status_separate(self):
        _, _, text = self.run_main([f"{self.base['i']}/a.tar.xz"])
        self.assertIn("1 GET_OK_RANGE_IGNORED", text)
        self.assertIn("0 GET_RANGE_OK", text)

    # -- HTTP_ERROR: codes preserved, distinct from UNREACHABLE --------------

    def test_http_error_both_methods_preserves_codes(self):
        code, rows, _ = self.run_main([f"{self.base['g']}/removed.tar.xz",
                                       f"{self.base['f']}/secret.tar.xz"])
        self.assertEqual(rows["pkg0"][0], "HTTP_ERROR")
        self.assertIn("HEAD 404", rows["pkg0"][1])
        self.assertIn("GET-range 404", rows["pkg0"][1])
        self.assertEqual(rows["pkg1"][0], "HTTP_ERROR")
        self.assertIn("HEAD 403", rows["pkg1"][1])
        self.assertIn("GET-range 403", rows["pkg1"][1])
        self.assertEqual(code, 1)

    def test_unreachable_both_methods(self):
        code, rows, _ = self.run_main([f"http://127.0.0.1:{self.dead_port}/x.tar.gz"])
        self.assertEqual(rows["pkg0"][0], "UNREACHABLE")
        self.assertEqual(code, 1)

    # -- redirects -----------------------------------------------------------

    def test_redirect_followed_to_head_ok(self):
        LOG.clear()
        code, rows, _ = self.run_main([f"{self.base['r']}/old/pkg.tar.xz"])
        self.assertEqual(rows["pkg0"][0], "HEAD_OK")
        self.assertIn("HEAD 200", rows["pkg0"][1])  # final code after redirect
        self.assertEqual(code, 0)
        paths = [p for _, _, p in LOG]
        self.assertEqual(paths, ["/old/pkg.tar.xz", "/real.tar.xz"])  # 301 then target

    # -- mixed manifest: all five statuses, exit code, summary ---------------

    def test_mixed_manifest_exit_code_and_summary(self):
        code, _, text = self.run_main([
            f"{self.base['n']}/ok.tar.xz",
            f"{self.base['b']}/blocked.tar.xz",
            f"{self.base['i']}/ignored.tar.xz",
            f"{self.base['g']}/gone.tar.xz",
            f"http://127.0.0.1:{self.dead_port}/dead.tar.xz",
        ])
        self.assertEqual(code, 1)
        self.assertIn("1 HEAD_OK, 1 GET_RANGE_OK, 1 GET_OK_RANGE_IGNORED, "
                      "1 UNREACHABLE, 1 HTTP_ERROR", text)
        self.assertIn("Result: FAIL (2 not verified)", text)

    def test_all_verified_manifest_exits_zero(self):
        code, _, text = self.run_main([
            f"{self.base['n']}/ok.tar.xz",
            f"{self.base['b']}/blocked.tar.xz",
            f"{self.base['i']}/ignored.tar.xz",
        ])
        self.assertEqual(code, 0)
        self.assertIn("Result: PASS (0 not verified)", text)

    def test_full_urls_and_codes_always_printed(self):
        _, _, text = self.run_main([f"{self.base['b']}/some/pkg-1.2.tar.gz"])
        self.assertIn(f"{self.base['b']}/some/pkg-1.2.tar.gz", text)
        self.assertIn("HEAD 403", text)

    # -- fallback mechanics ---------------------------------------------------

    def test_range_get_transfers_one_byte(self):
        LOG.clear()
        # explicit fallback probe: monkeypatch HEAD to fail
        orig = SV._request
        SV._request = lambda url, method, rng, timeout: (599, None) if method == "HEAD" \
            else orig(url, method, rng, timeout)
        try:
            status, detail = SV.verify_url(f"{self.base['n']}/range.tar.xz")
        finally:
            SV._request = orig
        self.assertEqual(status, "GET_RANGE_OK")
        self.assertIn("GET-range 206", detail)
        self.assertIn(("GET", "bytes=0-0", "/range.tar.xz"), LOG)

    def test_client_never_reads_body_on_fallback(self):
        """Even when the server SENDS a full entity (Range ignored -> 200, or a
        normal 200), the client must not READ the body: no full downloads."""
        calls = []
        orig_read = http.client.HTTPResponse.read
        orig_readinto = http.client.HTTPResponse.readinto

        def counting_read(self, *a, **k):
            calls.append("read")
            return orig_read(self, *a, **k)

        def counting_readinto(self, *a, **k):
            calls.append("readinto")
            return orig_readinto(self, *a, **k)

        http.client.HTTPResponse.read = counting_read
        http.client.HTTPResponse.readinto = counting_readinto
        try:
            status_206, _ = SV.verify_url(f"{self.base['b']}/big.tar.xz")
            status_200, _ = SV.verify_url(f"{self.base['i']}/big.tar.xz")
        finally:
            http.client.HTTPResponse.read = orig_read
            http.client.HTTPResponse.readinto = orig_readinto
        self.assertEqual(status_206, "GET_RANGE_OK")
        self.assertEqual(status_200, "GET_OK_RANGE_IGNORED")
        self.assertEqual(calls, [])  # zero body reads across both fallbacks

    def test_no_full_download_guarantee(self):
        """The client only ever sends HEAD and one Range GET — never a plain
        full GET."""
        LOG.clear()
        self.run_main([f"{self.base['b']}/big.tar.xz"])
        self.assertEqual([(m, r) for m, r, _ in LOG], [("HEAD", None), ("GET", "bytes=0-0")])

    def test_response_closed_on_keepalive_server(self):
        """On an HTTP/1.1 keep-alive server the handler's finish() runs only
        after the connection closes: the client must close the response
        cleanly (no dangling connection, no hang)."""
        self.keepalive.closed_event.clear()
        LOG.clear()
        status, detail = SV.verify_url(f"{self.base['k']}/ka.tar.xz")
        self.assertEqual(status, "HEAD_OK")
        self.assertTrue(self.keepalive.closed_event.wait(timeout=5),
                        "server handler never finished — response not closed")

    # -- CLI -------------------------------------------------------------------

    def test_cli_exit_codes(self):
        script = os.path.join(os.path.dirname(os.path.abspath(__file__)), "sources-verify.py")
        lock = write_lock([f"{self.base['n']}/ok.tar.xz"])
        r = subprocess.run([sys.executable, script, lock], capture_output=True, text=True)
        os.unlink(lock)
        self.assertEqual(r.returncode, 0)
        self.assertIn("HEAD_OK", r.stdout)
        lock = write_lock([f"http://127.0.0.1:{self.dead_port}/dead.tar.xz"])
        r = subprocess.run([sys.executable, script, lock], capture_output=True, text=True)
        os.unlink(lock)
        self.assertEqual(r.returncode, 1)
        self.assertIn("UNREACHABLE", r.stdout)
        r = subprocess.run([sys.executable, script, "/nonexistent.lock"], capture_output=True, text=True)
        self.assertEqual(r.returncode, 2)
        self.assertIn("FATAL", r.stderr)

    # -- alternate URL aggregation (F1, rev. 5.2) ----------------------------
    # One manifest record = one artifact. An alt_url is probed separately and
    # reported separately, but it is NEVER a separate artifact and it can
    # never turn a working primary into a FAIL. URL-level fallback
    # (primary -> alternate) is never conflated with the method-level
    # HEAD -> GET Range fallback inside one probe.

    def test_primary_ok_alt_ok(self):
        LOG.clear()
        code, rows, text = self.run_records([
            ("pkg0", f"{self.base['n']}/main.tar.xz", f"{self.base['k']}/alt.tar.xz"),
        ])
        self.assertEqual(rows[("pkg0", "primary")][0], "HEAD_OK")
        self.assertEqual(rows[("pkg0", "alt")][0], "HEAD_OK")
        self.assertEqual(code, 0)
        self.assertIn("Artifacts: records=1 OK=1 OK_FALLBACK=0 FAIL=0 SKIP=0 warnings=0", text)
        self.assertIn("Result: PASS (0 not verified)", text)
        # both URLs really probed: two URL probes, ONE artifact
        self.assertEqual([p for _, _, p in LOG], ["/main.tar.xz", "/alt.tar.xz"])

    def test_primary_ok_alt_down_is_warning_not_fail(self):
        code, rows, text = self.run_records([
            ("pkg0", f"{self.base['n']}/main.tar.xz",
             f"http://127.0.0.1:{self.dead_port}/alt.tar.xz"),
        ])
        self.assertEqual(rows[("pkg0", "primary")][0], "HEAD_OK")
        self.assertEqual(rows[("pkg0", "alt")][0], "UNREACHABLE")
        self.assertEqual(code, 0)  # the artifact IS available via the primary
        self.assertIn("Artifacts: records=1 OK=1 OK_FALLBACK=0 FAIL=0 SKIP=0 warnings=1", text)
        self.assertIn("warning: pkg0: alternate URL UNREACHABLE "
                      "(primary OK — warning, not a FAIL)", text)
        self.assertIn("Result: PASS (0 not verified)", text)

    def test_primary_down_alt_ok_is_fallback_not_fail(self):
        code, rows, text = self.run_records([
            ("pkg0", f"http://127.0.0.1:{self.dead_port}/main.tar.xz",
             f"{self.base['n']}/alt.tar.xz"),
        ])
        self.assertEqual(rows[("pkg0", "primary")][0], "UNREACHABLE")
        self.assertEqual(rows[("pkg0", "alt")][0], "HEAD_OK")
        self.assertEqual(code, 0)  # NOT a FAIL: the artifact is available
        self.assertIn("Artifacts: records=1 OK=0 OK_FALLBACK=1 FAIL=0 SKIP=0 warnings=1", text)
        self.assertIn("Result: PASS (0 not verified)", text)

    def test_both_urls_down_is_artifact_fail(self):
        dead2 = closed_port()
        code, rows, text = self.run_records([
            ("pkg0", f"http://127.0.0.1:{self.dead_port}/main.tar.xz",
             f"http://127.0.0.1:{dead2}/alt.tar.xz"),
        ])
        self.assertEqual(rows[("pkg0", "primary")][0], "UNREACHABLE")
        self.assertEqual(rows[("pkg0", "alt")][0], "UNREACHABLE")
        self.assertEqual(code, 1)
        self.assertIn("Artifacts: records=1 OK=0 OK_FALLBACK=0 FAIL=1 SKIP=0 warnings=0", text)
        self.assertIn("Result: FAIL (1 not verified)", text)

    def test_record_without_alt_unchanged(self):
        code, rows, text = self.run_records([("pkg0", f"{self.base['n']}/main.tar.xz", None)])
        self.assertEqual(rows[("pkg0", "primary")][0], "HEAD_OK")
        self.assertNotIn("[alt]", text)
        self.assertEqual(code, 0)
        self.assertIn("# records: 1 manifest artifacts = 1 primary URLs "
                      "+ 0 alternate URLs = 1 URL probes", text)
        self.assertIn("Artifacts: records=1 OK=1 OK_FALLBACK=0 FAIL=0 SKIP=0 warnings=0", text)

    def test_summary_counts_records_not_probes(self):
        code, _, text = self.run_records([
            ("pkg0", f"{self.base['n']}/a.tar.xz", None),
            ("pkg1", f"{self.base['n']}/b.tar.xz", f"{self.base['k']}/b-alt.tar.xz"),
            ("pkg2", f"{self.base['n']}/c.tar.xz", None),
        ])
        self.assertEqual(code, 0)
        # 3 records / 4 probes: the alternate is NOT a fourth artifact
        self.assertIn("# records: 3 manifest artifacts = 3 primary URLs "
                      "+ 1 alternate URLs = 4 URL probes", text)
        self.assertIn("Summary (URL probes): 4 HEAD_OK", text)
        self.assertIn("Artifacts: records=3 OK=3 OK_FALLBACK=0 FAIL=0 SKIP=0 warnings=0", text)

    def test_exit_code_aggregates_artifacts(self):
        dead2 = closed_port()
        code, _, text = self.run_records([
            ("pkg0", f"{self.base['n']}/a.tar.xz", None),                                              # OK
            ("pkg1", f"{self.base['n']}/b.tar.xz", f"{self.base['k']}/b-alt.tar.xz"),                  # OK, alt OK
            ("pkg2", f"http://127.0.0.1:{self.dead_port}/c.tar.xz",
             f"{self.base['n']}/c-alt.tar.xz"),                                                        # OK_FALLBACK
            ("pkg3", f"http://127.0.0.1:{dead2}/d.tar.xz",
             f"http://127.0.0.1:{dead2}/d-alt.tar.xz"),                                                # FAIL
        ])
        self.assertEqual(code, 1)  # exactly one artifact FAIL (pkg3)
        self.assertIn("Artifacts: records=4 OK=2 OK_FALLBACK=1 FAIL=1 SKIP=0 warnings=1", text)
        self.assertIn("Result: FAIL (1 not verified)", text)

    def test_collect_records_binds_alt_and_ignores_comments(self):
        text = (
            '# header prose citing url = "decoy.example/c.tar" — must not be collected\n'
            '[[sources]]\n'
            'name = "ncurses"; version = "6.6"; url = "http://primary/x.tar.gz"; md5 = "m"\n'
            'alt_url = "http://alt/x.tar.gz";\n'
            'alt_url_provenance = "rev. 5.1-final: primary url kept as the download target"\n'
            '# status comment citing alt_url = "decoy2" — must not be collected\n'
        )
        recs = SV.collect_records(text)
        self.assertEqual(len(recs), 1)
        self.assertEqual(recs[0]["name"], "ncurses")
        self.assertEqual(recs[0]["url"], "http://primary/x.tar.gz")
        self.assertEqual(recs[0]["alt_url"], "http://alt/x.tar.gz")
        # pre-rev. 5.2 API: primary URLs only — alt/provenance/comments excluded
        self.assertEqual(SV.collect_entries(text), [("ncurses", "http://primary/x.tar.gz")])

    def test_collect_entries_primary_only_not_alt(self):
        text = ('name = "a"; url = "http://p/a";\n'
                'alt_url = "http://s/a";\n'
                'name = "b"; url = "http://p/b";\n')
        self.assertEqual(SV.collect_entries(text),
                         [("a", "http://p/a"), ("b", "http://p/b")])
        self.assertEqual([r["alt_url"] for r in SV.collect_records(text)],
                         ["http://s/a", None])

    def test_skip_placeholder_record_does_not_probe_alt(self):
        LOG.clear()
        code, rows, text = self.run_records([
            ("pkg0", "UNVERIFIED", f"{self.base['n']}/alt.tar.xz"),
        ])
        self.assertEqual(rows[("pkg0", "primary")][0], "SKIP")
        self.assertNotIn(("pkg0", "alt"), rows)      # alternate intentionally not probed
        self.assertEqual(LOG, [])                     # nothing contacted at all
        self.assertEqual(code, 0)                     # SKIP is allowed
        self.assertIn("Artifacts: records=1 OK=0 OK_FALLBACK=0 FAIL=0 SKIP=1 warnings=0", text)


if __name__ == "__main__":
    unittest.main(verbosity=2)
