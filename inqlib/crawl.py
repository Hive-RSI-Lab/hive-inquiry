"""Build the catalogue: walk a source for its documents, then fetch them and store their text.

Source adapters (case.json "source"):
  doj-epstein  the DOJ Epstein Library listing pages (data-set-N-files?page=P)
               settings: "sets": [12, 8, ...], "base": "https://www.justice.gov"
  urls         a plain list of PDF links, one per line, optionally followed by a set label
               settings: "list": "urls.txt"
  folder       PDFs you already have on disk; nothing is downloaded and nothing is deleted
               settings: "dir": "incoming", "set": "local"

What goes over the network (doj-epstein and urls only): plain HTTPS GETs made by curl,
presenting a desktop browser user agent, with the cookie case.json names for that host
(for justice.gov the age-confirmation cookie `justiceGovAgeVerified=true`, the one the
site sets when you answer its "are you 18 or older" question). By default 2 requests
run at once and every batch is followed by a pause.

Downloaded files are untrusted data: they land only under the case's data directory, must
start with the %PDF magic, and are read by pdftotext under a time and memory limit.
Nothing here opens, renders or follows anything inside a document.
"""
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
import time
import urllib.parse
from concurrent.futures import ThreadPoolExecutor

from . import corpus, safety

UA = ('Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) '
      'Chrome/130.0 Safari/537.36')
DOJ_BASE = 'https://www.justice.gov'
DOJ_COOKIE = 'justiceGovAgeVerified=true'
DOJ_SETS = [12, 8, 11, 10, 9, 3, 4, 5, 6, 7, 2, 1]          # text-heavy first
SAFE_NAME = re.compile(r'^[A-Za-z0-9][A-Za-z0-9._-]{0,120}$')
URL_CHARS = re.compile(r'^https?://[A-Za-z0-9.-]+(:\d+)?/[A-Za-z0-9%._/~+=&?-]*$')
MAX_PAGE_CHARS = 400_000
MAX_TRIES = 5


def now():
    return time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())


def log(*a):
    print(now(), *a, flush=True)


def set_label(x):
    x = str(x).strip()
    return int(x) if x.isdigit() else x


def curl_batch(items, par, browser_headers, max_time, cookie=None):
    """items: list of (url, outpath). Returns {url: json-dict from curl -w}."""
    with tempfile.NamedTemporaryFile('w', suffix='.curlcfg', delete=False, dir=os.environ.get('TMPDIR')) as f:
        cfg = f.name
        for url, out in items:
            if '"' in url or '"' in out or '\n' in url or '\n' in out:
                continue
            f.write('url = "%s"\noutput = "%s"\n' % (url, out))
    cmd = ['curl', '-q', '-s', '-S', '-g', '--proto', '=https,http', '--parallel', '--parallel-max', str(par),
           '--connect-timeout', '25', '--max-time', str(max_time),
           '--retry', '2', '--retry-delay', '3',
           '-A', UA, '-w', '%{json}\n', '-K', cfg]
    if cookie:
        cmd[1:1] = ['-b', cookie]
    if browser_headers:
        cmd[1:1] = ['--compressed',
                    '-H', 'Accept: text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8',
                    '-H', 'Accept-Language: en-US,en;q=0.9']
    res = {}
    try:
        p = subprocess.run(cmd, capture_output=True, timeout=max_time * 4 + 600)
        for line in p.stdout.decode('utf-8', 'replace').splitlines():
            line = line.strip()
            if not line.startswith('{'):
                continue
            try:
                j = json.loads(line)
            except ValueError:
                continue
            res[j.get('url')] = j
    except subprocess.TimeoutExpired:
        log('curl batch timed out')
    finally:
        try:
            os.unlink(cfg)
        except OSError:
            pass
    return res


def extract(path):
    """Return (sha256, bytes, pages:list[str] or None, note)."""
    h = hashlib.sha256()
    n = 0
    with open(path, 'rb') as f:
        head = f.read(1024)
        h.update(head)
        n += len(head)
        while True:
            b = f.read(1 << 20)
            if not b:
                break
            h.update(b)
            n += len(b)
    if not head.lstrip(b'\x00\t\n\r \xef\xbb\xbf').startswith(b'%PDF-'):
        return h.hexdigest(), n, None, 'not a pdf: ' + repr(head[:40])
    try:
        p = subprocess.run(['pdftotext', '-q', '-enc', 'UTF-8', path, '-'],
                           capture_output=True, timeout=300, preexec_fn=safety.limit_memory)
        txt = p.stdout.decode('utf-8', 'replace')
        note = None if p.returncode == 0 else 'pdftotext rc %d' % p.returncode
    except subprocess.TimeoutExpired:
        return h.hexdigest(), n, [], 'pdftotext timeout'
    pages = txt.split('\f')
    if pages and not pages[-1].strip():
        pages = pages[:-1]
    pages = [pg[:MAX_PAGE_CHARS] for pg in pages]
    return h.hexdigest(), n, pages, note


def doc_path(case, ds, name):
    num = case.number(name)
    shard = ('%0*d' % (case.digits, num))[:max(1, case.digits - 3)] if num is not None else 'misc'
    sd = ('ds%02d' % ds) if isinstance(ds, int) else 'ds-' + re.sub(r'[^A-Za-z0-9._-]', '_', str(ds))
    return os.path.join(case.path('data'), 'pdf', sd, shard, name)


def add_doc(c, ds, name, url, page, safe_url):
    if not safe_url:
        name = urllib.parse.unquote(url.rsplit('/', 1)[-1])[:120]
        c.execute('INSERT OR IGNORE INTO docs(ds,name,url,ext,list_page,status,note) VALUES(?,?,?,?,?,?,?)',
                  (ds, name, url, '', page, 'badurl', 'url failed the safety pattern'))
        return 0
    name = urllib.parse.unquote(url.split('?', 1)[0].rsplit('/', 1)[-1])
    ext = name.rsplit('.', 1)[-1].lower() if '.' in name else ''
    status = 'new' if (ext == 'pdf' and SAFE_NAME.match(name)) else ('badname' if ext == 'pdf' else 'skipped')
    cur = c.execute('INSERT OR IGNORE INTO docs(ds,name,url,ext,list_page,status) VALUES(?,?,?,?,?,?)',
                    (ds, name, url, ext, page, status))
    return cur.rowcount


# ------------------------------------------------------------ doj-epstein

class Doj:
    def __init__(self, case):
        self.case = case
        self.base = (case.source.get('base') or DOJ_BASE).rstrip('/')
        b = re.escape(self.base)
        self.list_url = self.base + '/epstein/doj-disclosures/data-set-{n}-files'
        self.safe_url = re.compile(r'^' + b + r'/epstein/files/[A-Za-z0-9%._/-]+$')
        self.link_re = re.compile(r'href="(' + b + r'/epstein/files/[^"]+)"')
        self.pager_re = re.compile(r'href="\?page=(\d+)')
        self.cookie = case.cookie_for(urllib.parse.urlsplit(self.base).hostname)

    def default_sets(self):
        return self.case.source.get('sets') or DOJ_SETS

    def parse_listing(self, html):
        links = []
        for u in self.link_re.findall(html):
            u = u.replace('&amp;', '&')
            if u not in links:
                links.append(u)
        pg = [int(x) for x in self.pager_re.findall(html)]
        return links, (max(pg) if pg else None)

    def walk(self, c, sets, par, pause, give_up_wait=20):
        tmp = tempfile.mkdtemp(prefix='inquiry-list-', dir=os.environ.get('TMPDIR'))
        try:
            for ds in sets:
                self.walk_set(c, ds, par, pause, tmp, give_up_wait)
        finally:
            for f in os.listdir(tmp):
                try:
                    os.unlink(os.path.join(tmp, f))
                except OSError:
                    pass
            os.rmdir(tmp)

    def walk_set(self, c, ds, par, pause, tmp, give_up_wait):
        base = self.list_url.format(n=ds)
        out = os.path.join(tmp, 'p0.html')
        last = None
        for attempt in range(5):
            r = curl_batch([(base, out)], 1, True, 90, self.cookie)
            j = r.get(base, {})
            if j.get('http_code') == 200 and os.path.exists(out):
                with open(out, encoding='utf-8', errors='replace') as f:
                    links, last = self.parse_listing(f.read())
                if links:
                    break
            log('set', ds, 'page 0 failed', j.get('http_code'), 'retry', attempt)
            time.sleep(give_up_wait * (attempt + 1))
        else:
            log('set', ds, 'giving up on this set for now')
            return
        last = last or 0
        done = {p for (p,) in c.execute('SELECT page FROM listing_pages WHERE ds=? AND http=200 AND n_files>0', (ds,))}
        todo = [p for p in range(0, last + 1) if p not in done]
        log('set', ds, 'last page', last, 'todo', len(todo))
        bad_streak = 0
        extra = last + 1            # keep walking past the pager's last page until one is empty
        walking_extra = True
        while todo or walking_extra:
            if not todo and walking_extra:
                todo = [extra]
                extra += 1
            chunk, todo = todo[:par * 6], todo[par * 6:]
            items = [(base + ('?page=%d' % p if p else ''), os.path.join(tmp, 'p%d.html' % p)) for p in chunk]
            r = curl_batch(items, par, True, 90, self.cookie)
            fails = []
            for p, (url, outp) in zip(chunk, items):
                code = r.get(url, {}).get('http_code', 0)
                links = []
                if code == 200 and os.path.exists(outp):
                    with open(outp, encoding='utf-8', errors='replace') as f:
                        links, _ = self.parse_listing(f.read())
                try:
                    os.unlink(outp)
                except OSError:
                    pass
                if code == 200 and links:
                    for u in links:
                        add_doc(c, ds, None, u, p, bool(self.safe_url.match(u)))
                    c.execute('INSERT OR REPLACE INTO listing_pages VALUES(?,?,?,?,?)', (ds, p, len(links), code, now()))
                elif code == 200 and p > last:
                    walking_extra = False      # an empty page past the end: the set is complete
                    c.execute('INSERT OR REPLACE INTO listing_pages VALUES(?,?,?,?,?)', (ds, p, 0, code, now()))
                else:
                    fails.append(p)
                    c.execute('INSERT OR REPLACE INTO listing_pages VALUES(?,?,?,?,?)', (ds, p, 0, code, now()))
            c.commit()
            if fails:
                bad_streak += 1
                wait = min(900, 30 * bad_streak)
                log('set', ds, 'failed pages', fails[:8], '... sleeping', wait)
                if bad_streak > 40:
                    log('set', ds, 'too many failures, moving on')
                    break
                time.sleep(wait)
                todo = [p for p in fails if p <= last] + todo
                if any(p > last for p in fails):
                    extra = min(p for p in fails if p > last)
            else:
                bad_streak = 0
            if chunk and chunk[0] % 300 < par * 6:
                tot = c.execute('SELECT count(*) FROM docs WHERE ds=?', (ds,)).fetchone()[0]
                log('set', ds, 'at page', chunk[0], 'catalogued', tot)
            time.sleep(pause)
        tot = c.execute('SELECT count(*) FROM docs WHERE ds=?', (ds,)).fetchone()[0]
        log('set', ds, 'listing done, files', tot)


# ------------------------------------------------------------------- urls

class Urls:
    def __init__(self, case):
        self.case = case
        self.list = case.abs(os.path.expanduser(case.source.get('list') or 'urls.txt'))

    def default_sets(self):
        return None

    def walk(self, c, sets, par, pause, give_up_wait=20):
        if not os.path.isfile(self.list):
            sys.exit('no URL list at %s' % self.case.rel(self.list))
        n = bad = 0
        with open(self.list, encoding='utf-8', errors='replace') as f:
            for i, line in enumerate(f, 1):
                line = line.strip()
                if not line or line.startswith('#'):
                    continue
                parts = line.split(None, 1)
                url = parts[0]
                ds = set_label(parts[1]) if len(parts) > 1 else 'urls'
                if sets and ds not in sets:
                    continue
                ok = bool(URL_CHARS.match(url))
                bad += not ok
                n += add_doc(c, ds, None, url, i, ok)
        c.commit()
        log('url list read: %d new documents catalogued%s' % (n, (', %d refused (unsafe URL)' % bad) if bad else ''))


# ----------------------------------------------------------------- folder

class Folder:
    def __init__(self, case):
        self.case = case
        self.dir = case.abs(os.path.expanduser(case.source.get('dir') or 'incoming'))
        self.label = set_label(case.source.get('set') or 'local')

    def default_sets(self):
        return None

    def walk(self, c, sets, par, pause, give_up_wait=20):
        if not os.path.isdir(self.dir):
            sys.exit('no folder at %s' % self.case.rel(self.dir))
        n = 0
        for d, dirs, files in os.walk(self.dir):
            dirs.sort()
            for fn in sorted(files):
                if not fn.lower().endswith('.pdf'):
                    continue
                full = os.path.join(d, fn)
                if os.path.islink(full):
                    continue
                rel = os.path.relpath(full, self.dir).replace(os.sep, '/')
                if '\n' in rel or '\t' in rel:
                    continue
                # the file name is the document's name; the path inside the folder only when two collide
                name = fn
                other = c.execute('SELECT path FROM docs WHERE name=?', (name,)).fetchone()
                if other and other[0] != self.case.rel(full):
                    name = rel
                cur = c.execute('INSERT OR IGNORE INTO docs(ds,name,url,ext,list_page,status,path) '
                                'VALUES(?,?,?,?,?,?,?)',
                                (self.label, name, 'file:' + urllib.parse.quote(rel), 'pdf', 0, 'new',
                                 self.case.rel(full)))
                n += cur.rowcount
        c.commit()
        log('folder read: %d new documents catalogued' % n)


ADAPTERS = {'doj-epstein': Doj, 'urls': Urls, 'folder': Folder}


def adapter(case):
    name = case.source.get('adapter')
    if name not in ADAPTERS:
        sys.exit('case.json "source.adapter" must be one of: %s' % ', '.join(ADAPTERS))
    return ADAPTERS[name](case)


def parse_sets(s, default):
    if s:
        return [set_label(x) for x in s.split(',') if x.strip()]
    return default


# ------------------------------------------------------------------ fetch

def store(c, case, did, path, extracted, keep_pdf, local):
    sha, nbytes, pages, note = extracted
    chars = 0
    for (pid, txt) in c.execute('SELECT id, text FROM pages WHERE doc_id=?', (did,)).fetchall():
        c.execute("INSERT INTO pages_fts(pages_fts, rowid, text) VALUES('delete', ?, ?)", (pid, txt))
    c.execute('DELETE FROM pages WHERE doc_id=?', (did,))
    for i, txt in enumerate(pages, 1):
        cur = c.execute('INSERT INTO pages(doc_id, page, text) VALUES(?,?,?)', (did, i, txt))
        c.execute('INSERT INTO pages_fts(rowid, text) VALUES(?,?)', (cur.lastrowid, txt))
        chars += len(txt.strip())
    rel = case.rel(path)
    if not keep_pdf and not local:
        try:
            os.unlink(path)
        except OSError:
            pass
        rel = None
    return ('ok', 200 if not local else None, nbytes, sha, len(pages), chars, now(), rel, note, did)


def fetch(case, sets, par, batch, keep_pdf, limit, pause, follow):
    c = corpus.rw(case)
    ad = adapter(case)
    sets = parse_sets(sets, ad.default_sets())
    if sets:
        order = 'CASE ds ' + ' '.join('WHEN ? THEN %d' % i for i in range(len(sets))) + ' ELSE 99 END'
        sel = ('SELECT id, ds, name, url, path FROM docs WHERE status=\'new\' AND ds IN (%s) ORDER BY %s, id LIMIT ?'
               % (','.join('?' * len(sets)), order))
        selargs = lambda: (*sets, *sets, batch)
    else:
        sel = 'SELECT id, ds, name, url, path FROM docs WHERE status=\'new\' ORDER BY id LIMIT ?'
        selargs = lambda: (batch,)
    pool = ThreadPoolExecutor(max_workers=max(1, min(8, par * 2)))
    bad_streak = idle = total = 0
    t0 = time.time()
    while True:
        rows = c.execute(sel, selargs()).fetchall()
        if not rows:
            if not follow:
                log('nothing left to fetch (fetched %d this run)' % total)
                return total
            idle += 1
            if idle > 30:          # 30 minutes with nothing new: the walk is done too
                log('nothing left to fetch; exiting')
                return total
            time.sleep(60)
            continue
        idle = 0
        local, remote = [], {}
        for did, ds, name, url, path in rows:
            if url.startswith('file:'):
                local.append((did, case.abs(path)))
                continue
            dest = doc_path(case, set_label(ds) if isinstance(ds, str) else ds, name)
            os.makedirs(os.path.dirname(dest), exist_ok=True)
            remote.setdefault(urllib.parse.urlsplit(url).hostname, {})[url] = (did, dest, dest + '.part')
        ok, updates, fails = [], [], []
        hard_fail = 0
        for host, meta in remote.items():
            r = curl_batch([(u, m[2]) for u, m in meta.items()], par, False, 600, case.cookie_for(host))
            for url, (did, path, part) in meta.items():
                j = r.get(url, {})
                code = j.get('http_code', 0)
                if code == 200 and os.path.exists(part):
                    os.replace(part, path)
                    ok.append((did, path, False))
                else:
                    try:
                        os.unlink(part)
                    except OSError:
                        pass
                    if code in (404, 410):
                        updates.append(('http_%d' % code, code, None, None, None, None, now(), None, None, did))
                    else:
                        hard_fail += 1      # stays 'new' and is retried, up to MAX_TRIES
                        fails.append((code, ('curl %s %s' % (j.get('exitcode'), j.get('errormsg')))[:200], did))
        for did, path in local:
            if os.path.isfile(path):
                ok.append((did, path, True))
            else:
                updates.append(('missing', None, None, None, None, None, now(), case.rel(path), 'file is gone', did))
        results = list(pool.map(lambda x: (x, extract(x[1])), ok))
        for (did, path, is_local), ex in results:
            if ex[2] is None:
                if not is_local:
                    try:
                        os.unlink(path)
                    except OSError:
                        pass
                hard_fail += 1
                fails.append((200 if not is_local else None, ex[3], did))
                continue
            updates.append(store(c, case, did, path, ex, keep_pdf, is_local))
        c.executemany('UPDATE docs SET status=?, http=?, bytes=?, sha256=?, pages=?, chars=?, fetched_at=?, path=?, '
                      'note=? WHERE id=?', updates)
        c.executemany('UPDATE docs SET http=?, note=?, tries=coalesce(tries,0)+1 WHERE id=?', fails)
        c.execute("UPDATE docs SET status='failed' WHERE status='new' AND coalesce(tries,0)>=?", (MAX_TRIES,))
        c.commit()
        total += sum(1 for u in updates if u[0] == 'ok')
        rate = total / max(1.0, time.time() - t0)
        if remote and hard_fail > max(5, len(rows) // 5):
            bad_streak += 1
            wait = min(1800, 60 * bad_streak)
            log('batch had', hard_fail, 'failures of', len(rows), '- sleeping', wait)
            time.sleep(wait)
        else:
            bad_streak = 0
        if total % (batch * 10) < batch:
            left = c.execute('SELECT count(*) FROM docs WHERE status=\'new\'').fetchone()[0]
            log('fetched', total, 'this run, %.1f files/s,' % rate, 'left', left)
        if limit and total >= limit:
            log('limit reached')
            return total
        if remote:
            time.sleep(pause)


def walk(case, sets, par, pause):
    c = corpus.rw(case)
    ad = adapter(case)
    ad.walk(c, parse_sets(sets, ad.default_sets()), par, pause)
    c.commit()


# ------------------------------------------------------------------- init

def init(root, adapter_name, list_file=None, folder=None, name=None):
    root = os.path.abspath(os.path.expanduser(root))
    f = os.path.join(root, 'case.json')
    if os.path.exists(f):
        sys.exit('%s already exists; edit it by hand' % f)
    if adapter_name not in ADAPTERS:
        sys.exit('--source must be one of: %s' % ', '.join(ADAPTERS))
    conf = {'name': name or os.path.basename(root), 'source': {'adapter': adapter_name}}
    if adapter_name == 'doj-epstein':
        conf['source']['sets'] = DOJ_SETS
        conf['ids'] = {'prefix': 'EFTA', 'digits': 8, 'bates': True}
        conf['cookies'] = {'justice.gov': DOJ_COOKIE}
    elif adapter_name == 'urls':
        conf['source']['list'] = list_file or 'urls.txt'
    else:
        conf['source']['dir'] = folder or 'incoming'
        conf['source']['set'] = 'local'
    for d in ('db', 'data', 'record', 'notes'):
        os.makedirs(os.path.join(root, d), exist_ok=True)
    with open(f, 'w', encoding='utf-8') as fh:
        json.dump(conf, fh, indent=2)
        fh.write('\n')
    print('made %s' % f)
    print(json.dumps(conf, indent=2))
