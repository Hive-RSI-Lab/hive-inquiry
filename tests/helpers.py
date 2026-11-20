"""Shared bits for the tests: run the command, make a case, serve a fake site on 127.0.0.1.

Every document the tests use is generated here; none comes from a real case.
"""
import http.server
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
INQUIRY = os.path.join(ROOT, 'inquiry.py')
sys.path.insert(0, HERE)
from pdfgen import make_pdf  # noqa: E402


def run(args, case=None, who='tester', check=True, cwd=None):
    env = dict(os.environ)
    env['INQUIRY_WHO'] = who
    env.pop('INQUIRY_CASE', None)
    cmd = [sys.executable, '-I', INQUIRY] + (['--case', case] if case else []) + list(args)
    p = subprocess.run(cmd, capture_output=True, text=True, env=env, cwd=cwd or HERE, timeout=300)
    if check and p.returncode != 0:
        raise AssertionError('%s failed (%d):\n%s\n%s' % (' '.join(args), p.returncode, p.stdout, p.stderr))
    return p


class Scratch(unittest.TestCase):
    """A test with its own scratch directory, removed afterwards."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix='inquiry-test-')
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def case_json(self, root, conf):
        os.makedirs(root, exist_ok=True)
        with open(os.path.join(root, 'case.json'), 'w') as f:
            json.dump(conf, f)
        return root


# ------------------------------------------------------------- fake site

class FakeSite:
    """A tiny listing site in the shape of the DOJ library, on 127.0.0.1 with a free port.

    sets: {set_number: [[doc names on page 0], [on page 1], ...]}; files: {name: pdf bytes}.
    Every request's path and headers are kept in .seen for the tests to inspect.
    """

    def __init__(self, sets, files, missing=(), redirects=None):
        self.sets, self.files, self.missing = sets, files, set(missing)
        self.redirects = redirects or {}   # {path: location}; '{port}' in a location is the site's port
        self.seen = []
        site = self

        class H(http.server.BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_GET(self):
                site.seen.append((self.path, dict(self.headers)))
                path, _, q = self.path.partition('?')
                if path in site.redirects:
                    self.send_response(302)
                    self.send_header('Location', site.redirects[path].replace('{port}', str(site.port)))
                    self.send_header('Content-Length', '0')
                    self.end_headers()
                    return
                page = int(q.split('=', 1)[1]) if q.startswith('page=') else 0
                for n, pages in site.sets.items():
                    if path == '/epstein/doj-disclosures/data-set-%d-files' % n:
                        names = pages[page] if page < len(pages) else []
                        links = ''.join('<li><a href="%s/epstein/files/DataSet%%20%d/%s">%s</a></li>'
                                        % (site.base, n, x, x) for x in names)
                        pager = ''.join('<a href="?page=%d">%d</a>' % (i, i + 1) for i in range(len(pages)))
                        return self.send(200, '<html><body><ul>%s</ul>%s</body></html>' % (links, pager),
                                         'text/html')
                name = path.rsplit('/', 1)[-1]
                if name in site.files and name not in site.missing:
                    return self.send(200, site.files[name], 'application/pdf')
                if path.startswith('/page/'):
                    return self.send(200, site.files.get(path, '<html><body>nothing</body></html>'), 'text/html')
                self.send(404, 'not found', 'text/plain')

            def send(self, code, body, ctype):
                b = body if isinstance(body, bytes) else body.encode()
                self.send_response(code)
                self.send_header('Content-Type', ctype)
                self.send_header('Content-Length', str(len(b)))
                self.end_headers()
                self.wfile.write(b)

        self.httpd = http.server.ThreadingHTTPServer(('127.0.0.1', 0), H)
        self.port = self.httpd.server_address[1]
        self.base = 'http://127.0.0.1:%d' % self.port
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()

    def close(self):
        self.httpd.shutdown()
        self.httpd.server_close()


def pdf_bytes(tmp, pages):
    p = os.path.join(tmp, 'gen-%d.pdf' % len(os.listdir(tmp)))
    make_pdf(p, pages)
    with open(p, 'rb') as f:
        b = f.read()
    os.unlink(p)
    return b
