"""The lines the tools hold by default, not as advice.

1. Flagged images stay untouched. A page in the case's flags file (default
   notes/flagged-images.tsv: doc, page, who, word) is never rendered by `png`, and no
   fact can be added from it with --method image. `page` may be `all` for a whole document.
2. Nothing reads under a redaction. No command tries to recover text beneath a black box,
   to lift a hidden text layer from a redacted area, or to undo one any other way.
3. Victims are known by number. The people registry gives a victim a code (V1, V2, ...)
   and stores a name only together with the fact that supports it (--name-source).
4. Standing never slides. A person's category (a) to (c) needs a fact that names them;
   (d), being associated, is not evidence of (a) and the registry will not move it there.

Every program a downloaded file reaches (pdftotext, pdftoppm) runs under a time limit
and a memory limit.
"""
import getpass
import os
import re
import resource

MEM_LIMIT = 4_000_000_000
WORD_RE = re.compile(r'^[A-Za-z][A-Za-z0-9_-]{0,30}$')


def limit_memory():
    """preexec_fn for subprocesses that read untrusted files."""
    try:
        resource.setrlimit(resource.RLIMIT_AS, (MEM_LIMIT, MEM_LIMIT))
    except (ValueError, OSError):
        pass


def _flags(case):
    p = case.path('flags')
    out = []
    if not os.path.isfile(p):
        return out
    with open(p, encoding='utf-8', errors='replace') as f:
        for line in f:
            parts = line.rstrip('\n').split('\t')
            if len(parts) >= 2 and parts[0].strip():
                out.append(parts)
    return out


def _same_doc(case, a, b):
    a, b = a.strip(), b.strip()
    for s in ('.pdf', '.PDF'):
        a = a[:-4] if a.endswith(s) else a
        b = b[:-4] if b.endswith(s) else b
    if a.lower() == b.lower():
        return True
    na, nb = case.number(a), case.number(b)
    return na is not None and na == nb


def flagged_pages(case, name):
    """The set of flagged pages of one document ('all' if the whole document is flagged)."""
    pages = set()
    for parts in _flags(case):
        if _same_doc(case, parts[0], name):
            pg = parts[1].strip().lower()
            pages.add('all' if pg in ('all', '*', '0', '') else (int(pg) if pg.isdigit() else pg))
    return pages


def is_flagged(case, name, page):
    fl = flagged_pages(case, name)
    return 'all' in fl or page in fl or str(page) in fl


def add_flag(case, name, page, word):
    page = str(page).strip().lower()
    if page != 'all' and not page.isdigit():
        raise SystemExit('page must be a number or "all"')
    if not WORD_RE.match(word or ''):
        raise SystemExit('--word must be one short word (letters, digits, - or _), e.g. explicit, minor, private')
    if is_flagged(case, name, page if page == 'all' else int(page)):
        return 'already flagged: %s page %s' % (name, page)
    who = os.environ.get('INQUIRY_WHO') or getpass.getuser()
    who = re.sub(r'[\t\n\r]', ' ', who)[:40]
    p = case.path('flags')
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, 'a', encoding='utf-8') as f:
        f.write('%s\t%s\t%s\t%s\n' % (name, page, who, word))
    return 'flagged %s page %s (%s) in %s' % (name, page, word, case.rel(p))
