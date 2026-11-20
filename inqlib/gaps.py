"""gaps: coverage of a numbered (Bates) corpus, per set.

Reads the catalogue read-only. Every listed file (any status) holds a run of numbers
starting at its document number. A PDF with a known page count covers num .. num+pages-1.
A file with no page count (skipped media, not yet fetched) is taken to cover up to the
next listed number (its span cannot be measured). A GAP is a run of numbers that no listed
file can cover: after a measured PDF, before the next listed number. OVERLAP: a PDF whose
pages run past the next number.

  inquiry gaps              per-set table (markdown)
  inquiry gaps --gaps       also list each gap (start, end, length, preceding doc)
  inquiry gaps --tsv FILE   write every gap to FILE
"""
import collections
import datetime
import re
import sys

from . import corpus


def cmd_gaps(case, a):
    if not case.has_bates:
        sys.exit('gaps needs a numbered case ("ids": {"prefix", "digits", "bates": true} in case.json)')
    c = corpus.ro(case)
    w = case.digits
    rx = re.compile(r'%s(\d{%d})' % (re.escape(case.prefix), w))
    rows = []
    for ds, name, ext, status, pages, chars in c.execute('select ds,name,ext,status,pages,chars from docs'):
        m = rx.match(name)
        if not m:
            continue
        rows.append((int(m.group(1)), ds, name, ext, status, pages, chars))
    rows.sort(key=lambda r: (r[0], isinstance(r[1], str), r[1] if isinstance(r[1], int) else 0, str(r[1]), r[2]))
    nums = collections.Counter(r[0] for r in rows)
    dup = {n for n, k in nums.items() if k > 1}
    per = collections.defaultdict(collections.Counter)
    gaps, overlaps = [], []
    lo, hi = {}, {}
    for i, (n, ds, name, ext, status, pages, chars) in enumerate(rows):
        s = per[ds]
        s['files'] += 1
        s[status] += 1
        lo[ds] = min(lo.get(ds, n), n)
        end = n + pages - 1 if (status == 'ok' and pages) else None
        if status == 'ok':
            s['pages'] += pages or 0
            if not pages:
                s['zero_pages'] += 1
            elif (chars or 0) < 20 * pages:
                s['little_text'] += 1
            if chars == 0:
                s['no_text'] += 1
        hi[ds] = max(hi.get(ds, n), end if end else n)
        if i + 1 < len(rows):
            nxt = rows[i + 1]
            if end is not None:
                if nxt[0] > end + 1:
                    g = (end + 1, nxt[0] - 1, nxt[0] - end - 1, name, ds, nxt[2], nxt[1])
                    gaps.append(g)
                    if nxt[1] == ds:
                        s['gaps'] += 1
                        s['gap_bates'] += g[2]
                elif nxt[0] <= end and nxt[0] != n:
                    overlaps.append((name, ds, end, nxt[2], nxt[1]))
                    s['overlaps'] += 1
    stamp = datetime.datetime.now().strftime('%Y-%m-%d %H:%M')
    print('Bates coverage, corpus as of %s (files listed so far; sets not yet listed are absent)\n' % stamp)
    print('| set | first | last (Bates) | files | ok | skipped | not fetched | pages | gaps inside | Bates in gaps '
          '| overlaps | PDFs 0 pages | ok, <20 chars/page |')
    print('|---|---|---|---|---|---|---|---|---|---|---|---|---|')
    for ds in sorted(per, key=lambda x: (isinstance(x, str), x)):
        s = per[ds]
        print('| %s | %0*d | %0*d | %d | %d | %d | %d | %d | %d | %d | %d | %d | %d |' %
              (ds, w, lo[ds], w, hi[ds], s['files'], s['ok'], s['skipped'], s['new'], s['pages'], s['gaps'],
               s['gap_bates'], s['overlaps'], s['zero_pages'], s['little_text']))
    btw = [g for g in gaps if g[4] != g[6]]
    print('\nBetween sets (a run no listed file covers, from the end of one set to the start of the next):\n')
    print('| after set | before set | from | to | Bates numbers |')
    print('|---|---|---|---|---|')
    for g in btw:
        print('| %s | %s | %0*d | %0*d | %d |' % (g[4], g[6], w, g[0], w, g[1], g[2]))
    print('\nduplicate numbers listed in two sets: %d; overlaps: %d' % (len(dup), len(overlaps)))
    for o in overlaps[:20]:
        print('  overlap', o)
    if a.gaps:
        print('\n| from | to | length | after doc | set | next doc | set |')
        print('|---|---|---|---|---|---|---|')
        for g in gaps:
            print('| %0*d | %0*d | %d | %s | %s | %s | %s |' % (w, g[0], w, g[1], g[2], g[3], g[4], g[5], g[6]))
    if a.tsv:
        with open(a.tsv, 'w', encoding='utf-8') as f:
            f.write('from\tto\tlength\tafter_doc\tafter_set\tnext_doc\tnext_set\n')
            for g in gaps:
                f.write('\t'.join(map(str, g)) + '\n')
