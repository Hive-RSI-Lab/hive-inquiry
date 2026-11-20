"""Find and read a case: the directory one inquiry lives in.

A case is a directory holding `case.json`. Every command works on one case, found in this order:
  1. --case DIR on the command line
  2. the INQUIRY_CASE environment variable
  3. the nearest parent of the current directory that holds case.json

case.json (every key optional except "source"):
  {
    "name": "my-inquiry",
    "source": {"adapter": "doj-epstein" | "urls" | "folder", ...adapter settings...},
    "ids": {"prefix": "EFTA", "digits": 8, "bates": true},
    "paths": {"corpus": "db/corpus.sqlite", "facts": "db/facts.sqlite", "data": "data",
              "record": "record", "flags": "notes/flagged-images.tsv", "png": "renders"},
    "cookies": {"justice.gov": "justiceGovAgeVerified=true"}
  }
Paths are relative to the case directory unless absolute (~ is expanded). "png" is where
`png` writes its renders; without it they go to $TMPDIR/inquiry-png.
"""
import json
import os
import re
import sys

CASE_FILE = 'case.json'

DEFAULT_PATHS = {
    'corpus': 'db/corpus.sqlite',
    'facts': 'db/facts.sqlite',
    'data': 'data',
    'record': 'record',
    'flags': 'notes/flagged-images.tsv',
}


class Case:
    def __init__(self, root, conf):
        self.root = os.path.abspath(root)
        self.conf = conf
        self.name = conf.get('name') or os.path.basename(self.root)
        self.source = conf.get('source') or {}
        paths = dict(DEFAULT_PATHS)
        paths.update(conf.get('paths') or {})
        self.paths = paths
        ids = conf.get('ids') or {}
        self.prefix = ids.get('prefix') or ''
        self.digits = int(ids.get('digits') or 0)
        self.has_bates = bool(ids.get('bates')) and bool(self.prefix) and self.digits > 0
        self.cookies = conf.get('cookies') or {}
        # the command people type to read the corpus, named in hints (a case may wrap inquiry as its own tool)
        self.reader = conf.get('reader') or 'inquiry'

    def path(self, key):
        p = self.paths[key]
        p = os.path.expanduser(p)
        return p if os.path.isabs(p) else os.path.join(self.root, p)

    def rel(self, p):
        """A path as stored in the catalogue and printed: relative to the case when inside it."""
        p = os.path.abspath(p)
        r = os.path.relpath(p, self.root)
        return p if r.startswith('..') else r

    def abs(self, p):
        return p if os.path.isabs(p) else os.path.join(self.root, p)

    # ---- document names

    def norm_name(self, s):
        """Turn what a user typed into the catalogue's document name (without .pdf)."""
        s = s.strip()
        if s.lower().endswith('.pdf'):
            s = s[:-4]
        if self.prefix and self.digits:
            m = re.fullmatch(r'(?:%s)?0*(\d{1,%d})' % (re.escape(self.prefix), self.digits), s, re.I)
            if not m:
                sys.exit('not a %s number: %r' % (self.prefix, s))
            return '%s%0*d' % (self.prefix, self.digits, int(m.group(1)))
        if not s:
            sys.exit('empty document name')
        return s

    def number(self, name):
        """The numeric part of a numbered document name, or None."""
        if not (self.prefix and self.digits):
            return None
        m = re.fullmatch(r'%s(\d{%d})(?:\.pdf)?' % (re.escape(self.prefix), self.digits), name, re.I)
        return int(m.group(1)) if m else None

    def bates(self, name, page):
        """Bates number of a page: document number + page - 1 (only for numbered cases)."""
        if not self.has_bates:
            return ''
        n = self.number(name)
        if n is None:
            return ''
        return '%s%0*d' % (self.prefix, self.digits, n + page - 1)

    def cookie_for(self, host):
        host = (host or '').lower().split(':')[0]
        for suffix, cookie in self.cookies.items():
            s = suffix.lower().lstrip('.')
            if host == s or host.endswith('.' + s):
                return cookie
        return None


def find_root(start=None):
    d = os.path.abspath(start or os.getcwd())
    while True:
        if os.path.isfile(os.path.join(d, CASE_FILE)):
            return d
        up = os.path.dirname(d)
        if up == d:
            return None
        d = up


def load(case_arg=None):
    root = case_arg or os.environ.get('INQUIRY_CASE') or find_root()
    if not root:
        sys.exit('no case: pass --case DIR, set INQUIRY_CASE, or run inside a directory holding case.json '
                 '(make one with `inquiry init DIR`)')
    root = os.path.abspath(os.path.expanduser(root))
    f = os.path.join(root, CASE_FILE)
    if not os.path.isfile(f):
        sys.exit('%s holds no case.json (make one with `inquiry init %s`)' % (root, root))
    try:
        with open(f, encoding='utf-8') as fh:
            conf = json.load(fh)
    except ValueError as e:
        sys.exit('%s: not valid JSON: %s' % (f, e))
    if not isinstance(conf, dict):
        sys.exit('%s: must hold a JSON object' % f)
    return Case(root, conf)
