"""The answer key: proves every working page works and every broken page is broken, without any AI.
    .venv\\Scripts\\python bench\\witness\\truth.py"""
import http.server
import os
import sys
import threading
import time

sys.path.insert(1, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
from apps import HELP, LOCKED, LOCKED2, PRACTICE, REHEARSAL, versions  # noqa: E402
from murmur.browser import Browser  # noqa: E402


class Site:
    """Serves the pages at http://127.0.0.1:<port>/<practice or locked>/<name>/<good or bad>"""

    def __init__(self):
        pages = {}
        for c in PRACTICE + REHEARSAL + LOCKED + LOCKED2:
            for v, html in zip(("a", "b"), versions(c)):
                pages[f"/{c.name}/{v}"] = html.encode()

        class H(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                b = pages.get(self.path)
                self.send_response(200 if b else 404)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.end_headers()
                self.wfile.write(b or b"")

            def log_message(self, *a):
                pass
        self.srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.srv.server_port}"


def truth(page, case):
    run = lambda js: page.js("(async()=>{" + HELP + js + "})()", wait=True)
    ok = run(case.truth)
    if ok and case.after_reload:
        page.reload()
        ok = run(case.after_reload)
    return bool(ok)


if __name__ == "__main__":
    t, wrong, site = time.time(), [], Site()
    with Browser() as b:
        for c in PRACTICE + REHEARSAL + LOCKED + LOCKED2:
            got = []
            for v in "ab":
                p = b.page(f"{site.url}/{c.name}/{v}")
                got.append(truth(p, c))
                p.close()
            if got != [True, False]:
                wrong.append(c.name)
            print(f"{c.name:11} working page works: {got[0]!s:5}  broken page is broken: {not got[1]}")
    print(f"{len(PRACTICE) + len(REHEARSAL)} practice + {len(LOCKED) + len(LOCKED2)} locked apps in {time.time() - t:.0f}s;", "wrong: " + ", ".join(wrong) if wrong else "the answer key holds")
    sys.exit(bool(wrong))
