"""The corpus: a catalogue of documents and their text, page by page, with full-text search.

Every read command opens the catalogue read-only, so searching can never change it.
"""
import json
import os
import re
import sqlite3
import subprocess
import sys

from . import safety

SCHEMA = """
PRAGMA journal_mode=WAL;
CREATE TABLE IF NOT EXISTS listing_pages(
  ds INTEGER, page INTEGER, n_files INTEGER, http INTEGER, fetched_at TEXT,
  PRIMARY KEY(ds, page));
CREATE TABLE IF NOT EXISTS docs(
  id INTEGER PRIMARY KEY,
  ds INTEGER NOT NULL, name TEXT NOT NULL, url TEXT NOT NULL, ext TEXT,
  list_page INTEGER,
  status TEXT NOT NULL DEFAULT 'new',
  http INTEGER, bytes INTEGER, sha256 TEXT, pages INTEGER, chars INTEGER,
  fetched_at TEXT, path TEXT, note TEXT, tries INTEGER DEFAULT 0,
  UNIQUE(ds, name));
CREATE INDEX IF NOT EXISTS docs_status ON docs(status, ds);
CREATE INDEX IF NOT EXISTS docs_name ON docs(name);
CREATE TABLE IF NOT EXISTS pages(
  id INTEGER PRIMARY KEY, doc_id INTEGER NOT NULL, page INTEGER NOT NULL, text TEXT);
CREATE INDEX IF NOT EXISTS pages_doc ON pages(doc_id, page);
CREATE VIRTUAL TABLE IF NOT EXISTS pages_fts USING fts5(
  text, content='pages', content_rowid='id', tokenize="unicode61 remove_diacritics 2");
"""


def rw(case):
    """Open the catalogue for writing (crawl and fetch only); creates it if missing."""
    p = case.path('corpus')
    os.makedirs(os.path.dirname(p), exist_ok=True)
    c = sqlite3.connect(p, timeout=120)
    c.executescript(SCHEMA)
    if 'tries' not in [r[1] for r in c.execute('PRAGMA table_info(docs)')]:
        try:
            c.execute('ALTER TABLE docs ADD COLUMN tries INTEGER DEFAULT 0')
            c.commit()
        except sqlite3.OperationalError:
            pass                        # another process added it first
    c.execute('PRAGMA synchronous=NORMAL')
    c.execute('PRAGMA busy_timeout=120000')
    return c


def ro(case):
    p = case.path('corpus')
    if not os.path.isfile(p):
        sys.exit('no catalogue yet at %s (run `inquiry walk` and `inquiry fetch` first)' % case.rel(p))
    c = sqlite3.connect('file:%s?mode=ro' % p, uri=True, timeout=120)
    c.execute('PRAGMA busy_timeout=120000')
    c.execute('PRAGMA query_only=1')
    return c


def short(name):
    return name[:-4] if name.lower().endswith('.pdf') else name


def ds_clause(args):
    if not getattr(args, 'ds', None):
        return '', []
    sets = [int(x) if x.strip().isdigit() else x.strip() for x in args.ds.split(',') if x.strip()]
    return ' AND d.ds IN (%s)' % ','.join('?' * len(sets)), sets


def where(case, name, page, ds, url):
    """The citation tail every hit carries: Bates (numbered cases), set, URL."""
    b = case.bates(name, page)
    return ('[Bates %s, set %s]' % (b, ds)) if b else ('[set %s]' % ds)


def find_doc(c, name):
    return c.execute('SELECT id, ds, name, url, status, pages, bytes, sha256, chars, path, note, fetched_at '
                     "FROM docs WHERE name IN (?, ?) ORDER BY status='ok' DESC LIMIT 1",
                     (name + '.pdf', name)).fetchone()


# ------------------------------------------------------------------ commands

def cmd_stats(case, args):
    c = ro(case)
    print('%-4s %-9s %9s %9s %8s' % ('set', 'status', 'files', 'pages', 'GB'))
    tot = {}
    for ds, st, n, pg, by in c.execute(
            'SELECT ds, status, count(*), coalesce(sum(pages),0), coalesce(sum(bytes),0) '
            'FROM docs GROUP BY ds, status ORDER BY ds, status'):
        print('%-4s %-9s %9d %9d %8.2f' % (ds, st, n, pg, by / 1e9))
        t = tot.setdefault(st, [0, 0, 0])
        t[0] += n; t[1] += pg; t[2] += by
    print('-' * 44)
    for st, (n, pg, by) in sorted(tot.items()):
        print('%-4s %-9s %9d %9d %8.2f' % ('all', st, n, pg, by / 1e9))
    lp = c.execute('SELECT count(*), coalesce(sum(n_files),0) FROM listing_pages').fetchone()
    print('listing pages walked: %d (files listed %d)' % lp)


def cmd_search(case, args):
    c = ro(case)
    dsq, dsv = ds_clause(args)
    width = 48 if args.wide else 18
    if args.docs:
        sql = ('SELECT d.name, d.ds, d.url, d.pages, count(*) AS hits, min(p.page) '
               'FROM pages_fts f JOIN pages p ON p.id=f.rowid JOIN docs d ON d.id=p.doc_id '
               'WHERE pages_fts MATCH ?' + dsq +
               ' GROUP BY d.id ORDER BY hits DESC, d.name LIMIT ? OFFSET ?')
        rows = c.execute(sql, [args.query] + dsv + [args.n, args.offset]).fetchall()
        if args.json:
            print(json.dumps([dict(doc=short(r[0]), ds=r[1], url=r[2], pages=r[3], hit_pages=r[4],
                                   first_hit_page=r[5]) for r in rows], indent=1))
            return
        for name, ds, url, pages, hits, first in rows:
            print('%s  set %s  %d of %d pages match (first p.%d)  %s' %
                  (name.rsplit('.', 1)[0], ds, hits, pages or 0, first, url))
        print('-- %d documents shown' % len(rows))
        return
    order = 'd.name, p.page' if args.by_doc else 'bm25(pages_fts)'
    sql = ("SELECT d.name, d.ds, d.url, p.page, d.pages, "
           "snippet(pages_fts, 0, '>>', '<<', ' ... ', %d) "
           "FROM pages_fts f JOIN pages p ON p.id=f.rowid JOIN docs d ON d.id=p.doc_id "
           "WHERE pages_fts MATCH ?" % width + dsq +
           " ORDER BY " + order + " LIMIT ? OFFSET ?")
    rows = c.execute(sql, [args.query] + dsv + [args.n, args.offset]).fetchall()
    if args.json:
        print(json.dumps([dict(doc=r[0].rsplit('.', 1)[0], ds=r[1], url=r[2], page=r[3],
                               doc_pages=r[4], bates=case.bates(r[0], r[3]), snippet=r[5])
                          for r in rows], indent=1))
        return
    for name, ds, url, page, pages, snip in rows:
        snip = re.sub(r'\s+', ' ', snip).strip()
        print('%s p.%d/%s  %s  %s' % (name.rsplit('.', 1)[0], page, pages, where(case, name, page, ds, url), url))
        print('    ' + snip)
    print('-- %d hits shown (offset %d)' % (len(rows), args.offset))


def cmd_count(case, args):
    c = ro(case)
    dsq, dsv = ds_clause(args)
    sql = ('SELECT d.ds, count(*), count(DISTINCT d.id) '
           'FROM pages_fts f JOIN pages p ON p.id=f.rowid JOIN docs d ON d.id=p.doc_id '
           'WHERE pages_fts MATCH ?' + dsq + ' GROUP BY d.ds ORDER BY d.ds')
    tp = td = 0
    for ds, np_, nd in c.execute(sql, [args.query] + dsv):
        print('set %-3s pages %8d  documents %8d' % (ds, np_, nd))
        tp += np_; td += nd
    print('all     pages %8d  documents %8d' % (tp, td))


def cmd_doc(case, args):
    c = ro(case)
    name = case.norm_name(args.name)
    r = find_doc(c, name)
    if not r:
        sys.exit('%s is not in the catalogue%s' % (name, (' (try: %s bates %s)' % (case.reader, name)) if case.has_bates else ''))
    keys = ['id', 'set', 'name', 'url', 'status', 'pages', 'bytes', 'sha256', 'chars', 'path', 'note', 'fetched_at']
    for k, v in zip(keys, r):
        print('%-10s %s' % (k, v))
    if r[5]:
        if case.has_bates:
            print('%-10s %s .. %s' % ('bates', name, case.bates(name, r[5])))
        empty = c.execute("SELECT count(*) FROM pages WHERE doc_id=? AND length(trim(coalesce(text,'')))<20",
                          (r[0],)).fetchone()[0]
        print('%-10s %d of %d pages have no usable text layer' % ('textless', empty, r[5]))
    fl = safety.flagged_pages(case, name)
    if fl:
        print('%-10s %s (see %s; these pages are not rendered)' %
              ('flagged', ', '.join(sorted(str(p) for p in fl)), case.paths['flags']))


def cmd_show(case, args):
    c = ro(case)
    name = case.norm_name(args.name)
    r = find_doc(c, name)
    if not r:
        sys.exit('%s is not in the catalogue%s' % (name, (' (try: %s bates %s)' % (case.reader, name)) if case.has_bates else ''))
    lo, hi = 1, r[5] or 0
    if args.page:
        lo = hi = args.page
    elif args.pages:
        a, _, b = args.pages.partition('-')
        lo, hi = int(a), int(b or a)
    print('# %s  set %s  %s pages  %s' % (name, r[1], r[5], r[3]))
    out = 0
    for page, text in c.execute('SELECT page, text FROM pages WHERE doc_id=? AND page BETWEEN ? AND ? ORDER BY page',
                                (r[0], lo, hi)):
        text = text or ''
        b = case.bates(name, page)
        print('\n=== %s page %d%s ===' % (name, page, ('  [Bates %s]' % b) if b else ''))
        if not text.strip():
            print('(no text layer on this page: read the image with `png %s %d`)' % (name, page))
        if args.max and out + len(text) > args.max:
            print(text[:max(0, args.max - out)])
            print('\n... (cut at %d characters; use --page/--pages or --max 0)' % args.max)
            return
        print(text.rstrip())
        out += len(text)


def cmd_bates(case, args):
    if not case.has_bates:
        sys.exit('this case has no Bates numbering (set "ids": {"prefix", "digits", "bates": true} in case.json)')
    c = ro(case)
    name = case.norm_name(args.name)
    num = case.number(name)
    r = c.execute("SELECT name, ds, pages, url, status FROM docs WHERE name <= ? AND name LIKE ? "
                  "ORDER BY name DESC LIMIT 1", (name + '.pdf', case.prefix + '%')).fetchone()
    if not r:
        sys.exit('nothing at or before %s in the catalogue' % name)
    start = int(re.sub(r'\D', '', r[0].split('.')[0]))
    page = num - start + 1
    if r[2] is None:
        print('%s falls at or after %s (set %s, status %s, page count unknown yet): %s' %
              (name, r[0], r[1], r[4], r[3]))
    elif page <= r[2]:
        print('%s = %s page %d of %d (set %s)  %s' % (name, r[0].split('.')[0], page, r[2], r[1], r[3]))
    else:
        print('%s is not covered: the nearest earlier document %s (set %s) ends at %s' %
              (name, r[0].split('.')[0], r[1], case.bates(r[0], r[2])))


def cmd_png(case, args):
    c = ro(case)
    name = case.norm_name(args.name)
    if safety.is_flagged(case, name, args.page):
        sys.exit('REFUSED: %s page %d is in %s (flagged as an image not to be described, copied or processed). '
                 'Nothing is rendered.' % (name, args.page, case.paths['flags']))
    r = find_doc(c, name)
    pdf = case.abs(r[9]) if r and r[9] else None
    if not pdf or not os.path.exists(pdf):
        sys.exit('%s: no local PDF' % name)
    if r[5] and not (1 <= args.page <= r[5]):
        sys.exit('%s has %d pages; page %d is outside it' % (name, r[5], args.page))
    outdir = args.out or (case.path('png') if case.paths.get('png')
                          else os.path.join(os.environ.get('TMPDIR', '/var/tmp'), 'inquiry-png'))
    os.makedirs(outdir, exist_ok=True)
    base = os.path.join(outdir, '%s_p%04d_%ddpi' % (re.sub(r'[^A-Za-z0-9._-]', '_', name), args.page, args.dpi))
    cmd = ['pdftoppm', '-r', str(args.dpi), '-f', str(args.page), '-l', str(args.page), '-png', '-singlefile',
           pdf, base]
    p = subprocess.run(cmd, capture_output=True, timeout=180, preexec_fn=safety.limit_memory)
    if p.returncode != 0 or not os.path.exists(base + '.png'):
        sys.exit('render failed: %s' % p.stderr.decode('utf-8', 'replace')[:300])
    print(base + '.png')


def cmd_grep(case, args):
    c = ro(case)
    dsq, dsv = ds_clause(args)
    rx = re.compile(args.regex, re.I if not args.match_case else 0)
    sql = ('SELECT d.name, d.ds, p.page, p.text, d.url FROM pages_fts f JOIN pages p ON p.id=f.rowid '
           'JOIN docs d ON d.id=p.doc_id WHERE pages_fts MATCH ?' + dsq + ' ORDER BY d.name, p.page')
    shown = 0
    for name, ds, page, text, url in c.execute(sql, [args.within] + dsv):
        for m in rx.finditer(text or ''):
            a, b = max(0, m.start() - args.context), min(len(text), m.end() + args.context)
            ctx = re.sub(r'\s+', ' ', text[a:m.start()] + '>>' + m.group(0) + '<<' + text[m.end():b])
            print('%s p.%d %s  %s' % (name.rsplit('.', 1)[0], page, where(case, name, page, ds, url), ctx))
            shown += 1
            if shown >= args.n:
                print('-- stopped at %d matches' % shown)
                return
    print('-- %d matches' % shown)


def cmd_flag(case, args):
    c = ro(case) if os.path.isfile(case.path('corpus')) else None
    name = case.norm_name(args.name)
    args.page = str(args.page).strip().lower()
    if args.page != 'all' and not (args.page.isdigit() and int(args.page) >= 1):
        sys.exit('page must be a page number or "all", not %r' % args.page)
    if c is not None:
        r = find_doc(c, name)
        if not r:
            sys.exit('%s is not in the catalogue' % name)
        if args.page != 'all' and r[5] and not (1 <= int(args.page) <= r[5]):
            sys.exit('%s has %d pages; page %s is outside it' % (name, r[5], args.page))
    print(safety.add_flag(case, name, args.page, args.word))
