"""fact: the inquiry's shared store of sourced facts, open questions and the people registry.

A fact is ONE statement that ONE source makes, with where it is and how it was read.
`conf` is reading confidence: how sure we are that the source says what the quote says.
It is not how likely the statement is to be true; judge that in your report, from the
kind of source (--kind) and from what else backs it.

  fact add --topic T --claim "..." --doc DOC --page 3 --quote "words on the page"
           [--method text|image|ocr|face] [--conf 0.8] [--kind interview-report] [--date 2005-03-14]
           [--place "North Quay"] [--ent "Name One; P12"] [--note "..."]
  fact add --topic T --claim "..." --web URL --local record/T/file.txt --quote "..." [--kind news]
  fact add --topic T --claim "..." --method derived --from 12,15 --conf 0.7
  fact check ID ok|bad --how image|second-read|other-source [--fact N] [--by WHO] [--note "..."]
                                     other-source needs --fact: a fact from another document or page
                                     sharing an --ent; it never lifts a fact past 0.75 by itself
  fact back ID --by FACT_ID          a document fact backs a face-match lead
  fact status ID open|confirmed|disputed|retracted --why "..."
                                     a lead or a disputed fact does not reopen this way, nor
                                     through retracted
  fact list [--topic T] [--ent NAME] [--doc DOC] [--status S] [--method M] [--min-conf X]
            [--dated] [--agent A] [-n 50] [--json]
  fact show ID
  fact export [--topic T] [--min-conf X]      markdown, one line per fact with its citation
  fact stats
  fact q add --topic T "question"   |  fact q list [--topic T] [--all]
  fact q set ID open|partly|answered|cannot --answer "..." [--facts 1,2,3]

The people registry (one number per person; look before you add):
  fact who find WORDS                      search labels, names, contexts and notes
  fact who add --kind victim --label "Witness-1" --context "the report that uses the label"
               [--fact N] [--note "..."]                                      -> V12
               the label is the record's own (never a guessed name); with --fact, the label
               must be in fact N's quote, saved copy or page, as whole words
  fact who name V12 --name "Full Name" --name-source FACT_ID
  fact who add --kind person --name "Full Name" [--role "pilot"] [--note]     -> P34
  fact who alias ID --label "Jane Doe 3" --context "the filing" --fact N    (--fact needed when ID
                                     is, or is tied through `same` to, a V#; it must show the label)
  fact who same ID1 ID2 --conf 0.8 --why "..." [--fact N]    two entries are one person (a claim;
                                     --fact naming the V# and showing the other side's names
                                     when it ties a victim's group to another)
  fact who standing ID a|b|c|d|e --fact N [--note "..."]     what the record supports about them
  fact who unstand ROW --why "..."                            withdraw one standing row
  fact who show ID   |   fact who list [--kind victim|person|unknown]
  Kinds: victim (V#: the record treats the person as a victim or possible victim), person (P#:
  anyone else the record names), unknown (U#: an unnamed person). A victim entry starts with no
  name. `who name` adds one only with --name-source: a fact naming the V# in its --ent, read
  from a document or outside source at conf 0.75 or more, with the name as whole words in its
  quote, saved copy or page, showing the person speaks publicly under that name.
  Put the number in a fact's --ent ("V12; P34") so everything about one person is one query.

Standing, the five categories (a person may hold several; rows are only ever added):
  (a) accused by a victim or witness under oath or to the FBI
  (b) alleged in a civil filing
  (c) charged or convicted
  (d) associated: travel, photo, email, address book, payment, visit
  (e) rumour or claim with no document behind it
  (a) to (c) need --fact: a fact that is not retracted, disputed or a lead, whose --ent names
  the person, read from a document or an outside source (not face, not derived), conf 0.75 or
  more; a web fact whose quote was found exactly in a saved copy, an image fact with an agreeing second
  reading. (d) needs a fact naming the person. (e) needs --note saying where the claim comes from.
  Association is never evidence of an accusation: (d) does not become (a) without its own fact.

Methods and what the tool enforces:
  text     the document's text layer. The quote must be on the cited page (case, spacing and
           quote marks ignored). Exact: conf 0.90. Near (>=90% alike, e.g. an OCR slip you
           corrected): conf 0.75. Otherwise refused. Names, dates and numbers a finding rests
           on get `fact check ID ok --how image` after you looked at `inquiry png`: conf 0.99.
  image    someone read the page image (no usable text layer). --conf required, at most
           0.80. A second, independent reading that agrees (`fact check ID ok --how
           second-read --by WHO`) raises it to 0.95. Refused on a flagged page.
  ocr      an OCR engine read it. --conf = the engine's confidence, at most 0.90.
  face     a face match from some outside tool (this module ships none). --conf = the match
           score. Stored as a lead; usable only when `fact back` ties a document fact to it.
           Refused on a flagged page.
  web      an outside source. Save a copy (`inquiry webget`) and pass --local so the quote is
           checked against it (conf 0.85). Without --local: conf 0.60, marked unverified.
  derived  your inference from other facts (--from). conf at most the weakest parent.
"""
import datetime
import difflib
import html
import json
import os
import re
import sqlite3
import subprocess
import sys

from . import corpus, safety

SCHEMA = """
CREATE TABLE IF NOT EXISTS facts(
  id INTEGER PRIMARY KEY,
  ts TEXT NOT NULL, agent TEXT, topic TEXT NOT NULL,
  claim TEXT NOT NULL,
  doc TEXT, page INTEGER, bates TEXT, ds INTEGER,
  url TEXT, local TEXT,
  quote TEXT, quote_check TEXT,
  method TEXT NOT NULL, conf REAL NOT NULL, kind TEXT,
  date TEXT, place TEXT, entities TEXT, parents TEXT,
  status TEXT NOT NULL DEFAULT 'open', note TEXT);
CREATE INDEX IF NOT EXISTS facts_topic ON facts(topic);
CREATE INDEX IF NOT EXISTS facts_doc ON facts(doc, page);
CREATE TABLE IF NOT EXISTS checks(
  id INTEGER PRIMARY KEY, fact_id INTEGER NOT NULL, ts TEXT NOT NULL, agent TEXT,
  by TEXT, how TEXT NOT NULL, result TEXT NOT NULL, note TEXT, conf_before REAL, conf_after REAL);
CREATE TABLE IF NOT EXISTS people(
  n INTEGER PRIMARY KEY, kind TEXT NOT NULL, code TEXT UNIQUE, ts TEXT NOT NULL, agent TEXT,
  name TEXT, name_source INTEGER, role TEXT, note TEXT);
CREATE TABLE IF NOT EXISTS labels(
  id INTEGER PRIMARY KEY, person TEXT NOT NULL, label TEXT NOT NULL, context TEXT, fact INTEGER,
  ts TEXT NOT NULL, agent TEXT, UNIQUE(person, label, context));
CREATE TABLE IF NOT EXISTS same(
  id INTEGER PRIMARY KEY, a TEXT NOT NULL, b TEXT NOT NULL, conf REAL NOT NULL, why TEXT NOT NULL,
  fact INTEGER, ts TEXT NOT NULL, agent TEXT);
CREATE TABLE IF NOT EXISTS questions(
  id INTEGER PRIMARY KEY, ts TEXT NOT NULL, agent TEXT, topic TEXT NOT NULL,
  question TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'open', answer TEXT, facts TEXT,
  updated TEXT);
CREATE TABLE IF NOT EXISTS standing(
  id INTEGER PRIMARY KEY, person TEXT NOT NULL, cat TEXT NOT NULL, fact INTEGER, note TEXT,
  ts TEXT NOT NULL, agent TEXT, withdrawn TEXT);
"""

METHODS = ('text', 'image', 'ocr', 'face', 'web', 'derived')
KINDS = {'victim': 'V', 'person': 'P', 'unknown': 'U'}
CATS = {
    'a': 'accused by a victim or witness under oath or to the FBI',
    'b': 'alleged in a civil filing',
    'c': 'charged or convicted',
    'd': 'associated (travel, photo, email, address book, payment, visit)',
    'e': 'rumour or claim with no document behind it',
}
STRONG_MIN_CONF = 0.75


def now():
    return datetime.datetime.now(datetime.timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')


def me():
    return os.environ.get('INQUIRY_WHO') or os.environ.get('USER') or '?'


def fdb(case):
    """The facts store for writing; creates it (and any table it lacks) if needed."""
    p = case.path('facts')
    os.makedirs(os.path.dirname(p), exist_ok=True)
    c = sqlite3.connect(p, timeout=120)
    c.execute('PRAGMA busy_timeout=120000')
    c.execute('PRAGMA journal_mode=WAL')
    c.executescript(SCHEMA)
    return c


def fro_missing(case):
    sys.exit('no facts store yet at %s (the first `fact add` or `fact who add` makes it)' % case.rel(case.path('facts')))


def fro(case):
    """The facts store read-only, for every command that only reads."""
    p = case.path('facts')
    if not os.path.isfile(p):
        fro_missing(case)
    c = sqlite3.connect('file:%s?mode=ro' % p, uri=True, timeout=120)
    c.execute('PRAGMA busy_timeout=120000')
    c.execute('PRAGMA query_only=1')
    return c


def has_table(f, name):
    return bool(f.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)).fetchone())


_TR = str.maketrans({'\u2018': "'", '\u2019': "'", '\u201c': '"', '\u201d': '"', '\u2013': '-',
                     '\u2014': '-', '\u00a0': ' ', '\u2022': ' ', '`': "'"})


def norm(s):
    return re.sub(r'\s+', ' ', (s or '').translate(_TR).lower()).strip()


def match_quote(quote, text):
    """Return (kind, ratio, closest passage). kind: exact | exact-nospace | near | none."""
    q, t = norm(quote), norm(text)
    if not q:
        return 'none', 0.0, ''
    if q in t:
        return 'exact', 1.0, ''
    qs, ts = q.replace(' ', ''), t.replace(' ', '')
    if len(qs) >= 8 and qs in ts:
        return 'exact-nospace', 1.0, ''
    best, best_at, n = 0.0, 0, len(q)
    step = max(1, n // 6)
    for i in range(0, max(1, len(t) - n + 1) + step, step):
        w = t[i:i + n + n // 8]
        if not w:
            break
        r = difflib.SequenceMatcher(None, q, w, autojunk=False).ratio()
        if r > best:
            best, best_at = r, i
    return ('near' if best >= 0.90 else 'none'), best, t[best_at:best_at + n + n // 8]


def local_text(case, path):
    p = case.abs(os.path.expanduser(path))
    if not os.path.isfile(p):
        sys.exit('--local: no such file: %s' % p)
    if p.lower().endswith('.pdf'):
        r = subprocess.run(['pdftotext', '-layout', p, '-'], capture_output=True, timeout=300,
                           preexec_fn=safety.limit_memory)
        return r.stdout.decode('utf-8', 'replace')
    with open(p, 'rb') as fh:
        raw = fh.read().decode('utf-8', 'replace')
    if re.search(r'<(html|body|div|p)\b', raw[:20000], re.I):
        raw = re.sub(r'(?is)<(script|style)\b.*?</\1>', ' ', raw)
        raw = re.sub(r'(?s)<[^>]+>', ' ', raw)
        raw = html.unescape(raw)
    return raw


def check_date(s):
    if s and not re.fullmatch(r'\d{4}(-\d{2}(-\d{2})?)?', s):
        sys.exit('--date is YYYY, YYYY-MM or YYYY-MM-DD (the date the fact is about)')
    return s


def ents_of(s):
    try:
        v = json.loads(s or '[]')
        return [str(x).strip() for x in v] if isinstance(v, list) else []
    except ValueError:
        return [x.strip() for x in (s or '').split(';') if x.strip()]


# ------------------------------------------------------------------ facts

def cmd_add(case, a):
    method = a.method or ('web' if a.web else 'derived' if a.parents else 'text')
    if method not in METHODS:
        sys.exit('method is one of: ' + ', '.join(METHODS))
    claim = ' '.join(a.claim.split())
    if len(claim) < 15:
        sys.exit('claim too short: write one full sentence a reader can check')
    check_date(a.date)
    doc = page = bts = ds = url = None
    qc = None
    conf = a.conf
    status = 'open'
    if method in ('text', 'image', 'ocr', 'face'):
        if not a.doc or not a.page:
            sys.exit('%s facts need --doc DOC and --page N (page within that document)' % method)
        doc = case.norm_name(a.doc)
        if method in ('image', 'ocr', 'face') and safety.is_flagged(case, doc, a.page):
            sys.exit('REFUSED: %s page %d is flagged (%s): an image there is not described, copied or '
                     'processed, so no %s fact is taken from it.' % (doc, a.page, case.paths['flags'], method))
        c = corpus.ro(case)
        r = c.execute("SELECT id, ds, url, pages FROM docs WHERE name IN (?,?) AND status='ok'",
                      (doc + '.pdf', doc)).fetchone()
        if not r:
            sys.exit('%s is not a downloaded document.%s' %
                     (doc, (' `%s bates %s` shows which document holds that page.' % (case.reader, doc)) if case.has_bates else ''))
        if not (1 <= a.page <= (r[3] or 0)):
            sys.exit('%s has %s pages; --page %d is outside it' % (doc, r[3], a.page))
        page, ds, url = a.page, r[1], r[2]
        bts = case.bates(doc, page) or None
        rows = c.execute('SELECT page, text FROM pages WHERE doc_id=? AND page IN (?,?) ORDER BY page',
                         (r[0], page, page + 1)).fetchall()
        ptext = next((t for p, t in rows if p == page), '') or ''
        both = ' '.join((t or '') for p, t in rows)
        if method == 'text':
            if not a.quote or len(re.sub(r'\s', '', a.quote)) < 8:
                sys.exit('text facts need --quote with the words on the page (8+ characters)')
            kind, ratio, near = match_quote(a.quote, ptext)
            if kind == 'none':
                k2, r2, n2 = match_quote(a.quote, both)
                if k2 != 'none':
                    kind, ratio, near = k2 + '+nextpage', r2, n2
            if kind == 'none':
                sys.exit('REFUSED: the quote is not on %s page %d (best likeness %.0f%%).\n'
                         'Closest passage there:\n  %s\n'
                         'Quote the page as its text layer has it (`%s show %s --page %d`). If the text layer is '
                         'wrong or missing and you read the image, use --method image --conf.'
                         % (doc, page, ratio * 100, near[:400], case.reader, doc, page))
            qc = kind if kind.startswith('exact') else '%s:%.2f' % (kind, ratio)
            cap = 0.90 if kind.startswith('exact') else 0.75
            conf = cap if conf is None else min(conf, cap)
        elif method == 'image':
            if conf is None:
                sys.exit('image facts need --conf (how sure the reading is, at most 0.80 before a second reading)')
            if not a.quote:
                sys.exit('image facts need --quote: what you read on the page, as written there')
            conf = min(conf, 0.80)
            qc = 'read-from-image'
        elif method == 'ocr':
            if conf is None or not a.quote:
                sys.exit('ocr facts need --quote and --conf (the engine\'s confidence)')
            conf = min(conf, 0.90)
            qc = 'ocr'
        else:
            if conf is None:
                sys.exit('face facts need --conf (the match score, 0..1)')
            status = 'lead'
            qc = 'face-match'
    elif method == 'web':
        if not a.web or not re.match(r'https?://', a.web):
            sys.exit('web facts need --web https://...')
        url = a.web
        if not a.quote:
            sys.exit('web facts need --quote: the passage on the page that says it')
        if a.local:
            kind, ratio, near = match_quote(a.quote, local_text(case, a.local))
            if kind == 'none':
                sys.exit('REFUSED: the quote is not in %s (best likeness %.0f%%). Closest passage:\n  %s'
                         % (a.local, ratio * 100, near[:400]))
            qc = kind if kind.startswith('exact') else '%s:%.2f' % (kind, ratio)
            cap = 0.85 if kind.startswith('exact') else 0.70
        else:
            qc, cap = 'unverified', 0.60
        conf = cap if conf is None else min(conf, cap)
    else:
        if not a.parents:
            sys.exit('derived facts need --from ID,ID (the facts they rest on)')
        if conf is None:
            sys.exit('derived facts need --conf')
    f = fdb(case)
    parents = None
    if a.parents:
        ids = [int(x) for x in re.split(r'[,\s]+', a.parents.strip()) if x]
        got = dict(f.execute('SELECT id, conf FROM facts WHERE id IN (%s)' % ','.join('?' * len(ids)), ids).fetchall())
        missing = [i for i in ids if i not in got]
        if missing:
            sys.exit('--from: no such fact(s): %s' % missing)
        if method == 'derived':
            conf = min(conf, min(got.values()))
        parents = ','.join(map(str, ids))
    ents = None
    if a.ent:
        ents = json.dumps([e.strip() for e in a.ent.split(';') if e.strip()], ensure_ascii=False)
    if doc and a.quote:
        dup = f.execute("SELECT id FROM facts WHERE doc=? AND page=? AND quote=? AND topic=? AND status!='retracted'",
                        (doc, page, a.quote, a.topic)).fetchone()
        if dup:
            sys.exit('already stored as fact %d (same document, page, quote and topic)' % dup[0])
    local = case.rel(case.abs(os.path.expanduser(a.local))) if a.local else None
    cur = f.execute(
        'INSERT INTO facts(ts,agent,topic,claim,doc,page,bates,ds,url,local,quote,quote_check,method,conf,kind,'
        'date,place,entities,parents,status,note) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
        (now(), me(), a.topic, claim, doc, page, bts, ds, url, local, a.quote, qc, method, round(conf, 3), a.kind,
         a.date, a.place, ents, parents, status, a.note))
    f.commit()
    print('fact %d stored: method %s, quote check %s, conf %.2f%s' %
          (cur.lastrowid, method, qc, conf, ' (a lead until `fact back`)' if status == 'lead' else ''))


def get(f, fid):
    f.row_factory = sqlite3.Row
    r = f.execute('SELECT * FROM facts WHERE id=?', (fid,)).fetchone()
    if not r:
        sys.exit('no fact %s' % fid)
    return r


def strong_fact(f, fid, what, names=None):
    """Fact fid if it can carry weight on its own: not retracted, disputed or a lead, read from a
    document or an outside source (not face, not derived), conf STRONG_MIN_CONF or more and, with
    names, naming that registry code in its --ent. Exits with the reason otherwise."""
    f.row_factory = sqlite3.Row
    r = f.execute('SELECT * FROM facts WHERE id=?', (fid,)).fetchone()
    f.row_factory = None
    if not r:
        sys.exit('%s: no such fact %s' % (what, fid))
    if r['status'] not in ('open', 'confirmed', 'backed'):
        sys.exit('REFUSED: %s F%d is %s.' % (what, fid, r['status']))
    if r['method'] in ('face', 'derived'):
        sys.exit('REFUSED: %s needs a fact read from a document or an outside source; F%d is a %s fact.'
                 % (what, fid, r['method']))
    if r['conf'] < STRONG_MIN_CONF:
        sys.exit('REFUSED: %s needs conf %.2f or more; F%d has %.2f.' % (what, STRONG_MIN_CONF, fid, r['conf']))
    if names and names not in [e.upper() for e in ents_of(r['entities'])]:
        sys.exit('REFUSED: %s F%d does not name %s in its --ent.' % (what, fid, names))
    return r


def source_texts(case, r):
    """The texts fact r was read from: its quote, its saved copy, and its page (and the next) in the corpus."""
    out = [r['quote'] or '']
    if r['local']:
        try:
            out.append(local_text(case, r['local']))
        except SystemExit:
            pass
    if r['doc'] and r['page'] and os.path.isfile(case.path('corpus')):
        c = corpus.ro(case)
        d = c.execute("SELECT id FROM docs WHERE name IN (?,?) AND status='ok'", (r['doc'] + '.pdf', r['doc'])).fetchone()
        if d:
            out += [t or '' for (t,) in c.execute('SELECT text FROM pages WHERE doc_id=? AND page IN (?,?)',
                                                   (d[0], r['page'], r['page'] + 1))]
    return out


def name_in(name, texts):
    """True when name is in one of texts as whole words (after norm): "Ann" is not found in "Annual".
    A name needs two letters or more and a capital letter, so "the" or "s" never passes as one."""
    if sum(ch.isalpha() for ch in name) < 2 or not any(ch.isupper() for ch in name):
        sys.exit('REFUSED: "%s" is not a name or label as a record writes one (two letters or more, with a '
                 'capital).' % name)
    rx = re.compile(r'(?<!\w)' + re.escape(norm(name)) + r'(?!\w)')
    return any(rx.search(norm(t)) for t in texts)


def victim_fact(case, f, fid, vcodes, names, what):
    """The victim test: fact fid is strong, names one of the V#s in vcodes in its --ent, and its
    source (quote, saved copy or page) has every name in names as whole words."""
    r = strong_fact(f, fid, what)
    ents = {e.upper() for e in ents_of(r['entities'])}
    if not ents & set(vcodes):
        sys.exit('REFUSED: %s F%d does not name %s in its --ent.' % (what, fid, ' or '.join(sorted(vcodes))))
    texts = source_texts(case, r) if names else []
    for n in names:
        if not name_in(n, texts):
            sys.exit('REFUSED: %s F%d does not show "%s": that name or label is not in its quote, its saved copy '
                     'or its page. A victim takes a name only from a source that uses it.' % (what, fid, n))
    return r


def same_group(f, code):
    """Every registry code tied to code through `who same`, code included."""
    links = f.execute('SELECT a, b FROM same').fetchall()
    seen, todo = {code}, [code]
    while todo:
        c = todo.pop()
        for x, y in links:
            for p, q in ((x, y), (y, x)):
                if p == c and q not in seen:
                    seen.add(q)
                    todo.append(q)
    return seen


def group_names(f, group):
    """The names and labels a group of entries carries, other than the record labels on victim entries."""
    out = set()
    for code in group:
        n = f.execute('SELECT name FROM people WHERE code=?', (code,)).fetchone()
        if n and n[0]:
            out.add(n[0])
        if not code.startswith('V'):
            out |= {l for (l,) in f.execute('SELECT label FROM labels WHERE person=?', (code,))}
    return out


def cmd_check(case, a):
    f = fdb(case)
    r = get(f, a.id)
    before = after = r['conf']
    status = r['status']
    by = a.by or me()
    how = a.how
    if a.how in ('image', 'second-read') and r['doc'] and safety.is_flagged(case, r['doc'], r['page']):
        sys.exit('REFUSED: %s page %s is flagged; its image is not looked at, so no %s check.'
                 % (r['doc'], r['page'], a.how))
    if a.how == 'other-source':
        if not a.fact:
            sys.exit('--how other-source needs --fact N: the stored fact from the other source')
        if a.fact == a.id:
            sys.exit('REFUSED: a fact is not its own other source')
        o = strong_fact(f, a.fact, '--fact')
        if (o['doc'] or o['url']) == (r['doc'] or r['url']):
            sys.exit('REFUSED: F%d comes from the same source as F%d (%s); another source is another document '
                     'or page on the web' % (a.fact, a.id, r['doc'] or r['url']))
        mine = {e.upper() for e in ents_of(r['entities'])}
        if mine and not mine & {e.upper() for e in ents_of(o['entities'])}:
            sys.exit('REFUSED: F%d names none of F%d\'s --ent (%s); the other source has to be about the same '
                     'person or thing' % (a.fact, a.id, ';'.join(sorted(mine))))
        if not mine and o['topic'] != r['topic']:
            sys.exit('REFUSED: F%d names no --ent, and F%d is in another topic (%s, not %s); the other source has '
                     'to be about the same thing' % (a.id, a.fact, o['topic'], r['topic']))
        how = 'other-source-fact-%d' % a.fact
        if f.execute('SELECT 1 FROM checks WHERE fact_id=? AND how=?', (a.id, how)).fetchone():
            sys.exit('F%d was already checked against F%d' % (a.id, a.fact))
    elif a.fact:
        sys.exit('--fact goes with --how other-source')
    if a.result == 'ok':
        if a.how == 'image' and r['method'] in ('text', 'ocr'):
            after = max(before, 0.99)
            if status == 'disputed':
                status = 'open'
        elif a.how == 'second-read' and r['method'] == 'image':
            if by == r['agent'] and not a.by:
                sys.exit('a second reading is by someone other than the first reader: pass --by WHO (e.g. a helper that '
                         'was shown only the image, not your reading)')
            if by == r['agent']:
                sys.exit('a second reading is by someone other than the first reader (%s read it first)' % r['agent'])
            after = max(before, 0.95)
            if status == 'disputed':
                status = 'open'
        elif a.how == 'other-source' and status != 'disputed':
            after = max(before, min(0.97, before + 0.05))
            if before < STRONG_MIN_CONF:
                # another source supports a reading but does not make it one: only a better look at the
                # source itself (an image check, a saved copy, a second reading) carries a fact over the gate
                after = max(before, min(after, round(STRONG_MIN_CONF - 0.01, 2)))
    else:
        after = min(before, 0.2)
        status = 'disputed'
    f.execute('INSERT INTO checks(fact_id,ts,agent,by,how,result,note,conf_before,conf_after) VALUES(?,?,?,?,?,?,?,?,?)',
              (a.id, now(), me(), by, how, a.result, a.note, before, after))
    f.execute('UPDATE facts SET conf=?, status=? WHERE id=?', (after, status, a.id))
    f.commit()
    print('fact %d: %s by %s (%s); conf %.2f -> %.2f; status %s' % (a.id, a.result, by, how, before, after, status))


def cmd_back(case, a):
    f = fdb(case)
    r = get(f, a.id)
    b = get(f, a.by)
    if b['method'] in ('face', 'derived'):
        sys.exit('a lead is backed by a document or outside-source fact, not by another %s fact' % b['method'])
    if b['status'] in ('retracted', 'disputed'):
        sys.exit('fact %d is %s; it backs nothing' % (a.by, b['status']))
    f.execute("UPDATE facts SET status='backed', parents=? WHERE id=?",
              (','.join(x for x in [r['parents'], str(a.by)] if x), a.id))
    f.execute('INSERT INTO checks(fact_id,ts,agent,by,how,result,note,conf_before,conf_after) VALUES(?,?,?,?,?,?,?,?,?)',
              (a.id, now(), me(), me(), 'backed-by-fact-%d' % a.by, 'ok', None, r['conf'], r['conf']))
    f.commit()
    print('fact %d is now backed by fact %d' % (a.id, a.by))


def cmd_status(case, a):
    f = fdb(case)
    r = get(f, a.id)
    if a.status in ('open', 'confirmed') and r['status'] != a.status:
        was = r['status']
        if was == 'retracted':
            # found wrong, and not looked at again with an agreeing result since
            bad = f.execute("SELECT 1 FROM checks b WHERE b.fact_id=? AND b.result='bad' AND NOT EXISTS ("
                            "SELECT 1 FROM checks g WHERE g.fact_id=b.fact_id AND g.id>b.id AND g.result='ok' "
                            "AND g.how IN ('image','second-read'))", (a.id,)).fetchone()
            backed = f.execute("SELECT 1 FROM checks WHERE fact_id=? AND how LIKE 'backed-by-fact-%'",
                               (a.id,)).fetchone()
            # a store from before `status disputed` left a check row: the note trail says so instead
            noted = 'disputed by ' in (r['note'] or '') and not f.execute(
                "SELECT 1 FROM checks WHERE fact_id=? AND result='ok' AND how IN ('image','second-read')",
                (a.id,)).fetchone()
            was = 'disputed' if bad or noted else 'lead' if r['method'] == 'face' and not backed else was
        if was == 'lead':
            sys.exit('REFUSED: F%d is a lead; only `fact back %d --by FACT` lifts a lead.' % (a.id, a.id))
        if was == 'disputed':
            sys.exit('REFUSED: F%d was found wrong once; it reopens only with a new agreeing check of the source '
                     '(`fact check %d ok --how image`, or --how second-read for an image fact).' % (a.id, a.id))
    if a.status == 'disputed' and r['status'] != 'disputed':
        # kept as a check, so it counts like a `bad` one: it reopens only with a new agreeing look
        f.execute('INSERT INTO checks(fact_id,ts,agent,by,how,result,note,conf_before,conf_after) '
                  'VALUES(?,?,?,?,?,?,?,?,?)', (a.id, now(), me(), me(), 'status', 'bad', a.why, r['conf'], r['conf']))
    f.execute('UPDATE facts SET status=?, note=? WHERE id=?',
              (a.status, ((r['note'] + ' | ') if r['note'] else '') + '%s by %s: %s' % (a.status, me(), a.why), a.id))
    f.commit()
    print('fact %d: %s' % (a.id, a.status))


def cite(r):
    if r['doc']:
        if r['bates']:
            return '%s p.%s (Bates %s, set %s) %s' % (r['doc'], r['page'], r['bates'], r['ds'], r['url'])
        return '%s p.%s (set %s) %s' % (r['doc'], r['page'], r['ds'], r['url'])
    if r['url']:
        return r['url'] + ((' [copy: %s]' % r['local']) if r['local'] else '')
    return 'from facts ' + (r['parents'] or '?')


def select(case, a):
    f = fro(case)
    f.row_factory = sqlite3.Row
    w, p = ['1=1'], []
    if getattr(a, 'topic', None):
        w.append('topic=?'); p.append(a.topic)
    if getattr(a, 'ent', None):
        if re.fullmatch(r'[VPUvpu]\d+', a.ent.strip()):
            w.append('entities LIKE ?'); p.append('%"' + a.ent.strip().upper() + '"%')
        else:
            w.append('(entities LIKE ? OR claim LIKE ?)'); p += ['%' + a.ent + '%'] * 2
    if getattr(a, 'doc', None):
        w.append('doc=?'); p.append(case.norm_name(a.doc))
    if getattr(a, 'status', None):
        w.append('status=?'); p.append(a.status)
    else:
        w.append("status!='retracted'")
    if getattr(a, 'method', None):
        w.append('method=?'); p.append(a.method)
    if getattr(a, 'min_conf', None) is not None:
        w.append('conf>=?'); p.append(a.min_conf)
    if getattr(a, 'dated', False):
        w.append('date IS NOT NULL')
    if getattr(a, 'agent', None):
        w.append('agent=?'); p.append(a.agent)
    order = 'date, id' if getattr(a, 'dated', False) else 'id'
    q = 'SELECT * FROM facts WHERE %s ORDER BY %s' % (' AND '.join(w), order)
    if getattr(a, 'n', None):
        q += ' LIMIT %d' % a.n
    return f.execute(q, p).fetchall()


def cmd_list(case, a):
    rows = select(case, a)
    if a.json:
        print(json.dumps([dict(r) for r in rows], ensure_ascii=False, indent=1))
        return
    for r in rows:
        print('F%-5d %-12s %-7s %.2f %-9s %s%s' % (r['id'], r['topic'][:12], r['method'], r['conf'], r['status'],
                                                  (r['date'] + ' ') if r['date'] else '', r['claim'][:200]))
        print('       %s' % cite(r))
    print('%d fact(s)' % len(rows))


def cmd_show(case, a):
    f = fro(case)
    r = get(f, a.id)
    for k in r.keys():
        if r[k] is not None:
            print('%-12s %s' % (k, r[k]))
    for c in f.execute('SELECT ts, by, how, result, note, conf_before, conf_after FROM checks WHERE fact_id=? ORDER BY id',
                       (a.id,)):
        print('check        %s %s %s by %s: %.2f -> %.2f %s' % (c[0], c[2], c[3], c[1], c[5], c[6], c[4] or ''))


def cmd_export(case, a):
    a.n = None
    rows = select(case, a)
    topic = None
    for r in sorted(rows, key=lambda r: (r['topic'], r['date'] or '9999', r['id'])):
        if r['topic'] != topic:
            topic = r['topic']
            print('\n## %s\n' % topic)
        q = (' "%s"' % ' '.join(r['quote'].split())[:300]) if r['quote'] else ''
        print('- **F%d** %s%s%s [%s, %s, conf %.2f, %s] %s' %
              (r['id'], (r['date'] + ': ') if r['date'] else '', r['claim'], q, r['method'], r['kind'] or 'source',
               r['conf'], r['status'], cite(r)))


def cmd_stats(case, a):
    f = fro(case)
    print('facts by topic, method, status:')
    for r in f.execute('SELECT topic, method, status, count(*), round(avg(conf),2) FROM facts GROUP BY 1,2,3 ORDER BY 1,2,3'):
        print('  %-14s %-8s %-10s %5d  mean conf %s' % r)
    print('questions:')
    for r in f.execute('SELECT topic, status, count(*) FROM questions GROUP BY 1,2 ORDER BY 1,2'):
        print('  %-14s %-10s %5d' % r)


def cmd_q(case, a):
    if a.qcmd == 'list':
        f = fro(case)
        w, p = [], []
        if a.topic:
            w.append('topic=?'); p.append(a.topic)
        if not a.all:
            w.append("status IN ('open','partly')")
        q = 'SELECT id, topic, status, question, answer, facts FROM questions' + ((' WHERE ' + ' AND '.join(w)) if w else '')
        for r in f.execute(q + ' ORDER BY topic, id', p):
            print('Q%-4d %-12s %-8s %s' % (r[0], r[1], r[2], r[3]))
            if r[4]:
                print('      -> %s%s' % (r[4], (' [facts %s]' % r[5]) if r[5] else ''))
        return
    f = fdb(case)
    if a.qcmd == 'add':
        cur = f.execute('INSERT INTO questions(ts,agent,topic,question,updated) VALUES(?,?,?,?,?)',
                        (now(), me(), a.topic, ' '.join(a.question.split()), now()))
        f.commit()
        print('question %d stored' % cur.lastrowid)
    else:
        if not f.execute('SELECT 1 FROM questions WHERE id=?', (a.id,)).fetchone():
            sys.exit('no question %d' % a.id)
        f.execute('UPDATE questions SET status=?, answer=coalesce(?,answer), facts=coalesce(?,facts), updated=? WHERE id=?',
                  (a.status, a.answer, a.facts, now(), a.id))
        f.commit()
        print('question %d: %s' % (a.id, a.status))


# ----------------------------------------------------------------- people

def pcode(f, code):
    code = code.strip().upper()
    if not f.execute('SELECT 1 FROM people WHERE code=?', (code,)).fetchone():
        sys.exit('no such person: %s (see `fact who list`)' % code)
    return code


def standing_rows(f, code):
    """Live standing rows of one person: (row id, cat, fact, note, holds, why-not)."""
    if not has_table(f, 'standing'):
        return []
    out = []
    for sid, cat, fid, note in f.execute('SELECT id, cat, fact, note FROM standing WHERE person=? AND withdrawn IS NULL '
                                         'ORDER BY id', (code,)).fetchall():
        holds, why = True, ''
        if fid is not None:
            r = f.execute('SELECT status, conf, method, entities FROM facts WHERE id=?', (fid,)).fetchone()
            if not r:
                holds, why = False, 'fact F%s is gone' % fid
            elif r[0] in ('retracted', 'disputed'):
                holds, why = False, 'fact F%s is now %s' % (fid, r[0])
            elif cat in 'abc' and r[1] < STRONG_MIN_CONF:
                holds, why = False, 'fact F%s is now conf %.2f' % (fid, r[1])
        out.append((sid, cat, fid, note, holds, why))
    return out


def check_standing_fact(f, code, cat, fid):
    r = f.execute('SELECT status, conf, method, entities, quote_check FROM facts WHERE id=?', (fid,)).fetchone()
    if not r:
        sys.exit('--fact: no such fact %s' % fid)
    status, conf, method, ents, qc = r
    if code not in [e.upper() for e in ents_of(ents)]:
        sys.exit('REFUSED: fact F%d does not name %s in its --ent. A standing rests on a fact about that person.'
                 % (fid, code))
    if status in ('retracted', 'disputed'):
        sys.exit('REFUSED: fact F%d is %s.' % (fid, status))
    if cat in 'abc':
        if method in ('face', 'derived'):
            sys.exit('REFUSED: (%s) needs a fact read from a document or an outside source, not a %s fact. '
                     'Association or inference is not an accusation.' % (cat, method))
        if status == 'lead':
            sys.exit('REFUSED: fact F%d is a lead, not yet backed.' % fid)
        if conf < STRONG_MIN_CONF:
            sys.exit('REFUSED: (%s) needs a fact with conf %.2f or more; F%d has %.2f. Check it first '
                     '(`fact check %d ok --how image`).' % (cat, STRONG_MIN_CONF, fid, conf, fid))
        if method == 'web' and (not (qc or '').startswith('exact') or conf < 0.85):
            sys.exit('REFUSED: (%s) needs a web fact whose quote was found word for word in a saved copy (conf '
                     '0.85); F%d is %s at %.2f. Save the page with `inquiry webget` and add it again with --local.'
                     % (cat, fid, qc or 'unchecked', conf))
        if method == 'image' and not f.execute("SELECT 1 FROM checks WHERE fact_id=? AND how='second-read' AND "
                                               "result='ok'", (fid,)).fetchone():
            sys.exit('REFUSED: (%s) needs an image reading that a second reader agreed with; F%d has none yet '
                     '(`fact check %d ok --how second-read --by WHO`).' % (cat, fid, fid))


def cmd_who(case, a):
    if a.wcmd in ('show', 'find', 'list'):
        f = fro(case)
    else:
        f = fdb(case)
    if a.wcmd == 'add':
        if a.kind == 'victim':
            if not a.label or not a.context:
                sys.exit('a victim entry needs --label (the record\'s own label for the person) and --context (the case '
                         'or document that uses it)')
            if a.fact:
                r = strong_fact(f, a.fact, '--fact')
                if not name_in(a.label, source_texts(case, r)):
                    sys.exit('REFUSED: --fact F%d does not show "%s": the label is not in its quote, its saved copy '
                             'or its page.' % (a.fact, a.label))
            if a.name or a.name_source:
                sys.exit('REFUSED: a victim entry is registered by number, with no name. A name comes later, only '
                         'with a fact that names the new V# in its --ent and shows the person speaks publicly under '
                         'that name: `fact who name V# --name "..." --name-source FACT`.')
        elif a.fact:
            sys.exit('--fact on add goes with --kind victim: the fact whose source uses the label')
        elif a.kind == 'person' and not a.name:
            sys.exit('a person entry needs --name (as the record writes it)')
        if a.name_source and not f.execute('SELECT 1 FROM facts WHERE id=?', (a.name_source,)).fetchone():
            sys.exit('--name-source F%d: no such fact (`fact list`)' % a.name_source)
        if a.label:
            d = f.execute("SELECT person FROM labels WHERE lower(label)=lower(?) AND lower(coalesce(context,''))="
                          "lower(coalesce(?,''))", (a.label, a.context)).fetchone()
            if d:
                sys.exit('that label in that context is already %s (`fact who show %s`)' % (d[0], d[0]))
        if a.name and a.kind == 'person':
            d = f.execute('SELECT code FROM people WHERE lower(name)=lower(?)', (a.name,)).fetchone()
            if d:
                sys.exit('%s is already %s (`fact who show %s`)' % (a.name, d[0], d[0]))
        f.execute('BEGIN IMMEDIATE')
        k = KINDS[a.kind]
        n = (f.execute('SELECT count(*) FROM people WHERE kind=?', (a.kind,)).fetchone()[0]) + 1
        code = '%s%d' % (k, n)
        f.execute('INSERT INTO people(kind,code,ts,agent,name,name_source,role,note) VALUES(?,?,?,?,?,?,?,?)',
                  (a.kind, code, now(), me(), a.name, a.name_source, a.role, a.note))
        if a.label:
            f.execute('INSERT INTO labels(person,label,context,fact,ts,agent) VALUES(?,?,?,?,?,?)',
                      (code, a.label, a.context, a.fact, now(), me()))
        f.commit()
        print('%s registered' % code)
    elif a.wcmd == 'name':
        code = pcode(f, a.id)
        kind, old = f.execute('SELECT kind, name FROM people WHERE code=?', (code,)).fetchone()
        if kind != 'victim':
            sys.exit('`fact who name` is for victim entries; a %s entry takes its name at `fact who add`' % kind)
        if old:
            sys.exit('%s already has a name' % code)
        victim_fact(case, f, a.name_source, {code}, [a.name], '--name-source')
        f.execute('UPDATE people SET name=?, name_source=? WHERE code=?', (a.name, a.name_source, code))
        f.commit()
        print('%s: name recorded from F%d' % (code, a.name_source))
    elif a.wcmd == 'alias':
        code = pcode(f, a.id)
        vs = {c for c in same_group(f, code) if c.startswith('V')}
        if vs:
            tied = '' if code in vs else ' (%s is tied to %s through `who same`)' % (code, ', '.join(sorted(vs)))
            if not a.fact:
                sys.exit('REFUSED: a label for a victim entry%s needs --fact N, a fact that names %s in its --ent and '
                         'shows the label in use' % (tied, ' and '.join(sorted(vs))))
            victim_fact(case, f, a.fact, {code} if code in vs else vs, [a.label], '--fact')
        f.execute('INSERT OR IGNORE INTO labels(person,label,context,fact,ts,agent) VALUES(?,?,?,?,?,?)',
                  (code, a.label, a.context, a.fact, now(), me()))
        f.commit()
        print('%s: label added' % code)
    elif a.wcmd == 'same':
        x, y = pcode(f, a.id), pcode(f, a.id2)
        if x == y:
            sys.exit('that is one entry')
        gx, gy = same_group(f, x), same_group(f, y)
        if gx != gy:
            # each side's names and labels become names for the victims on the other side
            vs, new = set(), set()
            for g, other in ((gx, gy), (gy, gx)):
                v = {c for c in g if c.startswith('V')}
                gain = group_names(f, other) - group_names(f, g)
                if v and gain:
                    vs |= v
                    new |= gain
            if new:
                if not a.fact:
                    sys.exit('REFUSED: tying %s to %s would give victim entry %s the name or label %s; that needs '
                             '--fact N, a fact that names %s in its --ent and shows that name'
                             % (x, y, ' / '.join(sorted(vs)), ', '.join('"%s"' % n for n in sorted(new)),
                                ' or '.join(sorted(vs))))
                victim_fact(case, f, a.fact, vs, sorted(new), '--fact')
        f.execute('INSERT INTO same(a,b,conf,why,fact,ts,agent) VALUES(?,?,?,?,?,?,?)',
                  (x, y, a.conf, a.why, a.fact, now(), me()))
        f.commit()
        print('%s = %s recorded as a claim, conf %.2f' % (x, y, a.conf))
    elif a.wcmd == 'standing':
        code = pcode(f, a.id)
        cat = a.cat
        if cat == 'e':
            if not a.note:
                sys.exit('(e) needs --note: where the claim comes from and why no document backs it')
            if a.fact:
                check_standing_fact(f, code, 'e', a.fact)
        else:
            if not a.fact:
                sys.exit('REFUSED: (%s) needs --fact N, a stored fact that names %s.%s' %
                         (cat, code, ' Being associated is not evidence of an accusation.' if cat in 'abc' else ''))
            check_standing_fact(f, code, cat, a.fact)
        dup = f.execute('SELECT id FROM standing WHERE person=? AND cat=? AND coalesce(fact,0)=? AND withdrawn IS NULL',
                        (code, cat, a.fact or 0)).fetchone()
        if dup:
            sys.exit('already recorded as standing row %d' % dup[0])
        cur = f.execute('INSERT INTO standing(person,cat,fact,note,ts,agent) VALUES(?,?,?,?,?,?)',
                        (code, cat, a.fact, a.note, now(), me()))
        f.commit()
        print('%s: (%s) %s%s  [standing row %d]' % (code, cat, CATS[cat], (' [F%d]' % a.fact) if a.fact else '',
                                                    cur.lastrowid))
    elif a.wcmd == 'unstand':
        r = f.execute('SELECT person, cat, withdrawn FROM standing WHERE id=?', (a.row,)).fetchone()
        if not r:
            sys.exit('no standing row %d' % a.row)
        if r[2]:
            sys.exit('standing row %d was already withdrawn' % a.row)
        f.execute('UPDATE standing SET withdrawn=? WHERE id=?', ('%s by %s: %s' % (now(), me(), a.why), a.row))
        f.commit()
        print('%s: standing row %d (%s) withdrawn' % (r[0], a.row, r[1]))
    elif a.wcmd == 'show':
        code = pcode(f, a.id)
        r = f.execute('SELECT kind, name, name_source, role, note, agent, ts FROM people WHERE code=?', (code,)).fetchone()
        print('%s  %s  %s%s%s' % (code, r[0], r[1] or '(no name)', (' [name source F%s]' % r[2]) if r[2] else '',
                                  (' | ' + r[3]) if r[3] else ''))
        if r[4]:
            print('  note: %s' % r[4])
        for l in f.execute('SELECT label, context, fact FROM labels WHERE person=? ORDER BY id', (code,)):
            print('  label: %s | %s%s' % (l[0], l[1] or '', (' [F%s]' % l[2]) if l[2] else ''))
        for l in f.execute('SELECT a, b, conf, why, fact FROM same WHERE a=? OR b=? ORDER BY id', (code, code)):
            print('  same person as %s (conf %.2f): %s%s' % (l[1] if l[0] == code else l[0], l[2], l[3],
                                                           (' [F%s]' % l[4]) if l[4] else ''))
        for sid, cat, fid, note, holds, why in standing_rows(f, code):
            print('  standing (%s) %s%s%s  [row %d]%s' % (cat, CATS[cat], (' [F%d]' % fid) if fid else '',
                                                         (': ' + note) if note else '', sid,
                                                         '' if holds else '  DOES NOT HOLD: ' + why))
        n = f.execute("SELECT count(*) FROM facts WHERE status!='retracted' AND (entities LIKE ? OR entities LIKE ?)",
                      ('%"' + code + '"%', '%' + code + ';%')).fetchone()[0]
        print('  facts naming %s: %d  (fact list --ent %s)' % (code, n, code))
    elif a.wcmd == 'find':
        w = '%' + ' '.join(a.words) + '%'
        seen = set()
        for r in f.execute('SELECT p.code, p.kind, p.name, p.role, l.label, l.context FROM people p LEFT JOIN labels l '
                           'ON l.person=p.code WHERE p.name LIKE ? OR p.note LIKE ? OR p.role LIKE ? OR l.label LIKE ? '
                           'OR l.context LIKE ? ORDER BY p.n', (w,) * 5):
            key = (r[0], r[4], r[5])
            if key in seen:
                continue
            seen.add(key)
            print('%-5s %-8s %-28s %s%s' % (r[0], r[1], r[2] or '(no name)', (r[4] + ' | ' + (r[5] or '')) if r[4] else '',
                                           (' | ' + r[3]) if r[3] else ''))
        if not seen:
            print('nothing found')
    else:
        w, p = '', []
        if a.kind:
            w, p = ' WHERE kind=?', [a.kind]
        st = has_table(f, 'standing')
        for r in f.execute("SELECT code, kind, name, role, (SELECT group_concat(label || ' (' || coalesce(context,'') "
                           "|| ')', '; ') FROM labels WHERE person=code) FROM people" + w + ' ORDER BY kind, n', p):
            cats = ''
            if st:
                held = sorted({c for _, c, _, _, holds, _ in standing_rows(f, r[0]) if holds})
                cats = ('  [%s]' % ','.join(held)) if held else ''
            print('%-5s %-8s %-28s %s%s%s' % (r[0], r[1], r[2] or '(no name)', r[4] or '', (' | ' + r[3]) if r[3] else '',
                                             cats))


def add_parsers(sub):
    s = sub.add_parser('add')
    s.add_argument('--topic', required=True); s.add_argument('--claim', required=True)
    s.add_argument('--doc'); s.add_argument('--page', type=int); s.add_argument('--quote')
    s.add_argument('--web'); s.add_argument('--local')
    s.add_argument('--method', choices=METHODS); s.add_argument('--conf', type=float)
    s.add_argument('--kind'); s.add_argument('--date'); s.add_argument('--place'); s.add_argument('--ent')
    s.add_argument('--note'); s.add_argument('--from', dest='parents')
    s.set_defaults(fn=cmd_add)
    s = sub.add_parser('check'); s.add_argument('id', type=int); s.add_argument('result', choices=('ok', 'bad'))
    s.add_argument('--how', required=True, choices=('image', 'second-read', 'other-source'))
    s.add_argument('--fact', type=int); s.add_argument('--by'); s.add_argument('--note'); s.set_defaults(fn=cmd_check)
    s = sub.add_parser('back'); s.add_argument('id', type=int); s.add_argument('--by', type=int, required=True)
    s.set_defaults(fn=cmd_back)
    s = sub.add_parser('status'); s.add_argument('id', type=int)
    s.add_argument('status', choices=('open', 'confirmed', 'disputed', 'retracted')); s.add_argument('--why', required=True)
    s.set_defaults(fn=cmd_status)
    for name, fn in (('list', cmd_list), ('export', cmd_export)):
        s = sub.add_parser(name)
        s.add_argument('--topic'); s.add_argument('--ent'); s.add_argument('--doc'); s.add_argument('--status')
        s.add_argument('--method'); s.add_argument('--min-conf', type=float, dest='min_conf')
        s.add_argument('--dated', action='store_true'); s.add_argument('--agent')
        if name == 'list':
            s.add_argument('-n', type=int, default=None); s.add_argument('--json', action='store_true')
        s.set_defaults(fn=fn)
    s = sub.add_parser('show'); s.add_argument('id', type=int); s.set_defaults(fn=cmd_show)
    sub.add_parser('stats').set_defaults(fn=cmd_stats)
    q = sub.add_parser('q'); qs = q.add_subparsers(dest='qcmd', required=True)
    s = qs.add_parser('add'); s.add_argument('--topic', required=True); s.add_argument('question')
    s = qs.add_parser('list'); s.add_argument('--topic'); s.add_argument('--all', action='store_true')
    s = qs.add_parser('set'); s.add_argument('id', type=int)
    s.add_argument('status', choices=('open', 'partly', 'answered', 'cannot'))
    s.add_argument('--answer'); s.add_argument('--facts')
    q.set_defaults(fn=cmd_q)
    w = sub.add_parser('who'); ws = w.add_subparsers(dest='wcmd', required=True)
    s = ws.add_parser('add'); s.add_argument('--kind', required=True, choices=sorted(KINDS))
    s.add_argument('--label'); s.add_argument('--context'); s.add_argument('--name')
    s.add_argument('--name-source', type=int, dest='name_source'); s.add_argument('--role'); s.add_argument('--note')
    s.add_argument('--fact', type=int)
    s = ws.add_parser('name'); s.add_argument('id'); s.add_argument('--name', required=True)
    s.add_argument('--name-source', type=int, dest='name_source', required=True)
    s = ws.add_parser('alias'); s.add_argument('id'); s.add_argument('--label', required=True)
    s.add_argument('--context'); s.add_argument('--fact', type=int)
    s = ws.add_parser('same'); s.add_argument('id'); s.add_argument('id2')
    s.add_argument('--conf', type=float, required=True); s.add_argument('--why', required=True)
    s.add_argument('--fact', type=int)
    s = ws.add_parser('standing'); s.add_argument('id'); s.add_argument('cat', choices=sorted(CATS))
    s.add_argument('--fact', type=int); s.add_argument('--note')
    s = ws.add_parser('unstand'); s.add_argument('row', type=int); s.add_argument('--why', required=True)
    s = ws.add_parser('show'); s.add_argument('id')
    s = ws.add_parser('find'); s.add_argument('words', nargs='+')
    s = ws.add_parser('list'); s.add_argument('--kind', choices=sorted(KINDS))
    w.set_defaults(fn=cmd_who)
