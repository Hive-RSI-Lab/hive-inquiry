#!/usr/bin/env python3
"""inquiry: gather a document corpus, search it with citations, and keep sourced facts.

A case is a directory with case.json (make one with `inquiry init DIR --source ...`).
Every command that reads opens the stores read-only.

Corpus
  inquiry init DIR --source doj-epstein|urls|folder [--list F] [--dir D]
  inquiry walk  [--sets 9,10] [--par 2] [--pause 1]   list what the source holds (DOJ listing pages)
  inquiry fetch [--sets ...] [--par 2] [--batch 100] [--pause 2] [--limit N] [--follow] [--no-keep-pdf]
  inquiry stats                               what is catalogued and downloaded
  inquiry search 'QUERY' [--ds 9,10] [-n 20] [--offset N] [--docs] [--json] [--wide] [--by-doc]
  inquiry count  'QUERY' [--ds ...]           pages and documents matching
  inquiry show   DOC [--page N | --pages A-B] [--max N]
  inquiry doc    DOC                          catalogue record of one document
  inquiry bates  NUMBER                       which document and page carry a Bates number
  inquiry png    DOC PAGE [--dpi 150] [--out DIR]   render one page (refused on a flagged page)
  inquiry grep   'REGEX' --within 'FTS QUERY' [-n 50] [--context 90] [--match-case]
  inquiry gaps   [--gaps] [--tsv FILE]        coverage of a numbered corpus
  inquiry flag   DOC PAGE|all --word WORD     mark a page whose image is not to be touched
Facts (see `inquiry fact -h`)
  inquiry fact add|check|back|status|list|show|export|stats|q|who ...
Outside sources
  inquiry webget URL --topic T [--name N]     save a copy to cite with `fact add --web --local`

QUERY is SQLite FTS5: words are ANDed; "exact phrase"; a OR b; a NOT b; NEAR(a b, 10);
prefix*. Case-insensitive, no stemming.
"""
import argparse
import os
import sqlite3
import sys

sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))

from inqlib import case as casemod  # noqa: E402
from inqlib import corpus, crawl, facts, gaps, webget  # noqa: E402


def build():
    ap = argparse.ArgumentParser(prog='inquiry', description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--case', dest='case_dir', metavar='DIR', help='the case directory (else $INQUIRY_CASE, '
                    'else the nearest directory above holding case.json)')
    sub = ap.add_subparsers(dest='cmd', required=True)

    s = sub.add_parser('init', help='make a new case')
    s.add_argument('dir'); s.add_argument('--source', required=True, choices=sorted(crawl.ADAPTERS))
    s.add_argument('--list', help='urls: the file of URLs (one per line, "URL [set]")')
    s.add_argument('--dir', dest='folder', help='folder: the folder of PDFs to catalogue')
    s.add_argument('--name')
    s.set_defaults(fn=None)

    s = sub.add_parser('walk', help='list what the source holds')
    s.add_argument('--sets'); s.add_argument('--par', type=int, default=2)
    s.add_argument('--pause', type=float, default=1.0, help='seconds between listing batches (default 1)')
    s.set_defaults(fn=lambda c, a: crawl.walk(c, a.sets, max(1, a.par), a.pause), write=True)

    s = sub.add_parser('fetch', help='download and extract what is listed')
    s.add_argument('--sets'); s.add_argument('--par', type=int, default=2)
    s.add_argument('--batch', type=int, default=100)
    s.add_argument('--pause', type=float, default=2.0, help='seconds between download batches (default 2)')
    s.add_argument('--limit', type=int, default=0)
    s.add_argument('--follow', action='store_true', help='keep waiting for new listings instead of exiting')
    s.add_argument('--no-keep-pdf', action='store_true', help='delete each PDF once its text is stored')
    s.set_defaults(fn=lambda c, a: crawl.fetch(c, a.sets, max(1, a.par), max(1, a.batch), not a.no_keep_pdf,
                                               a.limit, a.pause, a.follow), write=True)

    sub.add_parser('stats').set_defaults(fn=corpus.cmd_stats)
    s = sub.add_parser('search')
    s.add_argument('query'); s.add_argument('--ds'); s.add_argument('-n', type=int, default=20)
    s.add_argument('--offset', type=int, default=0); s.add_argument('--docs', action='store_true')
    s.add_argument('--json', action='store_true'); s.add_argument('--wide', action='store_true')
    s.add_argument('--by-doc', action='store_true', help='order by document and page, not by relevance')
    s.set_defaults(fn=corpus.cmd_search)
    s = sub.add_parser('count'); s.add_argument('query'); s.add_argument('--ds'); s.set_defaults(fn=corpus.cmd_count)
    s = sub.add_parser('show'); s.add_argument('name'); s.add_argument('--page', type=int)
    s.add_argument('--pages'); s.add_argument('--max', type=int, default=20000); s.set_defaults(fn=corpus.cmd_show)
    s = sub.add_parser('doc'); s.add_argument('name'); s.set_defaults(fn=corpus.cmd_doc)
    s = sub.add_parser('bates'); s.add_argument('name'); s.set_defaults(fn=corpus.cmd_bates)
    s = sub.add_parser('png'); s.add_argument('name'); s.add_argument('page', type=int)
    s.add_argument('--dpi', type=int, default=150); s.add_argument('--out'); s.set_defaults(fn=corpus.cmd_png)
    s = sub.add_parser('grep'); s.add_argument('regex'); s.add_argument('--within', required=True)
    s.add_argument('--ds'); s.add_argument('-n', type=int, default=50)
    s.add_argument('--context', type=int, default=90)
    s.add_argument('--case', '--match-case', dest='match_case', action='store_true', help='match case')
    s.set_defaults(fn=corpus.cmd_grep)
    s = sub.add_parser('gaps'); s.add_argument('--gaps', action='store_true'); s.add_argument('--tsv')
    s.set_defaults(fn=gaps.cmd_gaps)
    s = sub.add_parser('flag', help='mark a page whose image must not be rendered or read')
    s.add_argument('name'); s.add_argument('page'); s.add_argument('--word', required=True)
    s.set_defaults(fn=corpus.cmd_flag)

    s = sub.add_parser('webget', help='save a copy of an outside source')
    s.add_argument('url'); s.add_argument('--topic', required=True); s.add_argument('--name')
    s.set_defaults(fn=webget.cmd_webget)

    f = sub.add_parser('fact', help='sourced facts, questions, people', description=facts.__doc__,
                       formatter_class=argparse.RawDescriptionHelpFormatter)
    facts.add_parsers(f.add_subparsers(dest='fcmd', required=True))
    return ap


def main(argv=None):
    ap = build()
    a = ap.parse_args(argv)
    if a.cmd == 'init':
        crawl.init(a.dir, a.source, a.list, a.folder, a.name)
        return
    case = casemod.load(a.case_dir)
    try:
        a.fn(case, a)
    except sqlite3.OperationalError as e:
        sys.exit('query error: %s' % e)
    except BrokenPipeError:
        try:
            sys.stdout = open(os.devnull, 'w')
        except OSError:
            pass
        os._exit(0)


if __name__ == '__main__':
    main()
