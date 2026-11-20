"""The doj-epstein adapter end to end against a fake listing site on 127.0.0.1."""
import os
import re
import sqlite3
import unittest

from helpers import FakeSite, Scratch, pdf_bytes, run


class DojFlow(Scratch):

    def setUp(self):
        super().setUp()
        files = {
            'EFTA90000001.pdf': pdf_bytes(self.tmp, [
                ['Harbour board minutes, 3 March 1999.', 'Present: Orla Venn (chair), Tobias Krell.'],
                ['The ferry Marigold left the north quay at noon.'],
                ['Signed by the clerk of the board.']]),
            'EFTA90000004.pdf': pdf_bytes(self.tmp, [
                ['Invoice 4471 for rope and paint.'], ['Paid in full by the harbour board.']]),
            'EFTA90000020.pdf': pdf_bytes(self.tmp, [['A second set: the lighthouse log for May.']]),
        }
        self.site = FakeSite({1: [['EFTA90000001.pdf', 'EFTA90000004.pdf'], ['EFTA90000009.pdf']],
                              2: [['EFTA90000020.pdf']]}, files, missing={'EFTA90000009.pdf'})
        self.addCleanup(self.site.close)
        self.case = os.path.join(self.tmp, 'case')
        run(['init', self.case, '--source', 'doj-epstein'])
        conf = os.path.join(self.case, 'case.json')
        import json
        with open(conf) as f:
            c = json.load(f)
        self.assertEqual(c['cookies'], {'justice.gov': 'justiceGovAgeVerified=true'})
        c['source'].update(base=self.site.base, sets=[1, 2])
        c['cookies'] = {'127.0.0.1': 'justiceGovAgeVerified=true'}
        with open(conf, 'w') as f:
            json.dump(c, f)
        run(['walk', '--pause', '0'], self.case)
        run(['fetch', '--pause', '0'], self.case)

    def q(self, *args, **kw):
        return run(list(args), self.case, **kw)

    def test_requests_are_polite_and_marked(self):
        self.assertTrue(self.site.seen)
        for path, h in self.site.seen:
            self.assertIn('Chrome/', h.get('User-Agent', ''), path)
            self.assertIn('justiceGovAgeVerified=true', h.get('Cookie', ''), path)
        # page 0, 1 and the empty page 2 of set 1; page 0 and the empty page 1 of set 2
        lists = sorted(p for p, _ in self.site.seen if 'data-set' in p)
        self.assertIn('/epstein/doj-disclosures/data-set-1-files?page=2', lists)
        self.assertNotIn('/epstein/doj-disclosures/data-set-1-files?page=3', lists)

    def test_catalogue(self):
        out = self.q('stats').stdout
        self.assertRegex(out, r'1\s+ok\s+2\s+5')
        self.assertRegex(out, r'1\s+http_404\s+1')
        self.assertRegex(out, r'2\s+ok\s+1\s+1')
        pdf = os.path.join(self.case, 'data', 'pdf', 'ds01', '90000', 'EFTA90000001.pdf')
        self.assertTrue(os.path.isfile(pdf))

    def test_search_cites_bates(self):
        out = self.q('search', 'Marigold').stdout
        self.assertIn('EFTA90000001 p.2/3  [Bates EFTA90000002, set 1]  %s/epstein/files/DataSet%%201/EFTA90000001.pdf'
                      % self.site.base, out)
        self.assertIn('>>Marigold<<', out)
        self.assertIn('-- 1 hits shown', self.q('search', 'harbour', '--ds', '1', '-n', '1').stdout)
        docs = self.q('search', 'harbour', '--docs').stdout
        self.assertIn('EFTA90000001  set 1  1 of 3 pages match (first p.1)', docs)
        self.assertIn('-- 2 documents shown', docs)

    def test_count(self):
        out = self.q('count', 'harbour OR lighthouse').stdout
        self.assertIn('set 1   pages        2  documents        2', out)
        self.assertIn('set 2   pages        1  documents        1', out)
        self.assertIn('all     pages        3  documents        3', out)

    def test_show_doc_bates(self):
        out = self.q('show', 'EFTA90000001', '--page', '2').stdout
        self.assertIn('=== EFTA90000001 page 2  [Bates EFTA90000002] ===', out)
        self.assertIn('ferry Marigold', out)
        self.assertNotIn('Orla Venn', out)
        self.assertIn('ferry Marigold', self.q('show', '90000001', '--pages', '1-2').stdout)
        doc = self.q('doc', 'EFTA90000004').stdout
        self.assertIn('bates      EFTA90000004 .. EFTA90000005', doc)
        self.assertIn('0 of 2 pages have no usable text layer', doc)
        self.assertIn('EFTA90000002 = EFTA90000001 page 2 of 3 (set 1)', self.q('bates', 'EFTA90000002').stdout)
        self.assertIn('EFTA90000006 is not covered: the nearest earlier document EFTA90000004 (set 1) ends at '
                      'EFTA90000005', self.q('bates', '90000006').stdout)
        miss = self.q('show', 'EFTA90000077', check=False)
        self.assertNotEqual(miss.returncode, 0)
        self.assertIn('not in the catalogue', miss.stderr)

    def test_grep(self):
        out = self.q('grep', r'\b\d{4}\b', '--within', 'invoice OR minutes').stdout
        self.assertIn('EFTA90000001 p.1 [Bates EFTA90000001, set 1]', out)
        self.assertIn('>>1999<<', out)
        self.assertIn('>>4471<<', out)
        self.assertIn('-- 2 matches', out)
        self.assertIn('-- 0 matches', self.q('grep', 'MARIGOLD', '--within', 'marigold', '--match-case').stdout)

    def test_gaps(self):
        out = self.q('gaps', '--gaps').stdout
        self.assertIn('| 1 | 90000001 | 90000009 | 3 | 2 | 0 | 0 | 5 | 1 | 3 | 0 | 0 | 0 |', out)
        self.assertIn('| 90000006 | 90000008 | 3 | EFTA90000004.pdf | 1 | EFTA90000009.pdf | 1 |', out)

    def test_png_and_flags(self):
        png = self.q('png', 'EFTA90000001', '1', '--dpi', '30', '--out', self.tmp).stdout.strip()
        self.assertTrue(png.endswith('.png') and os.path.isfile(png))
        import json
        conf = os.path.join(self.case, 'case.json')
        with open(conf) as f:
            c = json.load(f)
        c.setdefault('paths', {})['png'] = 'renders'
        with open(conf, 'w') as f:
            json.dump(c, f)
        png = self.q('png', 'EFTA90000001', '1', '--dpi', '30').stdout.strip()
        self.assertEqual(png, os.path.join(self.case, 'renders', 'EFTA90000001_p0001_30dpi.png'))
        self.assertTrue(os.path.isfile(png))
        bad = self.q('flag', 'EFTA90000001', '2', '--word', 'two words', check=False)
        self.assertNotEqual(bad.returncode, 0)
        for page in ('two', '0', '-1'):
            bad = self.q('flag', 'EFTA90000001', page, '--word', 'private', check=False)
            self.assertIn('page must be a page number or "all"', bad.stderr)
        self.assertIn('flagged EFTA90000001 page 2 (private)',
                      self.q('flag', 'EFTA90000001', '2', '--word', 'private').stdout)
        self.assertIn('already flagged', self.q('flag', '90000001', '2', '--word', 'private').stdout)
        r = self.q('png', 'EFTA90000001', '2', '--out', self.tmp, check=False)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn('REFUSED', r.stderr)
        self.assertFalse([f for f in os.listdir(self.tmp) if 'p0002' in f])
        self.assertIn('flagged    2', self.q('doc', 'EFTA90000001').stdout)
        self.q('flag', 'EFTA90000004', 'all', '--word', 'explicit')
        r = self.q('png', 'EFTA90000004', '1', '--out', self.tmp, check=False)
        self.assertIn('REFUSED', r.stderr)
        r = self.q('fact', 'add', '--topic', 'harbour', '--claim', 'The second page shows the ferry leaving.',
                   '--doc', 'EFTA90000001', '--page', '2', '--method', 'image', '--conf', '0.7',
                   '--quote', 'ferry', check=False)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn('REFUSED', r.stderr)

    def test_reads_never_write(self):
        db = os.path.join(self.case, 'db', 'corpus.sqlite')
        before = os.stat(db).st_mtime_ns, os.path.getsize(db)
        for args in (['stats'], ['search', 'ferry'], ['count', 'ferry'], ['show', '90000001'], ['doc', '90000001'],
                     ['bates', '90000002'], ['grep', 'ferry', '--within', 'ferry'], ['gaps']):
            self.q(*args)
        self.assertEqual(before, (os.stat(db).st_mtime_ns, os.path.getsize(db)))
        self.assertFalse(os.path.exists(os.path.join(self.case, 'db', 'facts.sqlite')))
        bad = self.q('search', 'ferry AND', check=False)
        self.assertIn('query error', bad.stderr)

    def test_rewalk_is_idempotent(self):
        run(['walk', '--pause', '0', '--sets', '1'], self.case)
        c = sqlite3.connect(os.path.join(self.case, 'db', 'corpus.sqlite'))
        self.assertEqual(c.execute('SELECT count(*) FROM docs').fetchone()[0], 4)
        self.assertIn('nothing left to fetch', run(['fetch', '--pause', '0'], self.case).stdout)


class NoCatalogue(Scratch):

    def test_read_commands_make_nothing(self):
        case = self.case_json(os.path.join(self.tmp, 'empty'), {'source': {'adapter': 'folder'}})
        for args in (['search', 'x'], ['stats'], ['fact', 'list'], ['fact', 'stats'], ['fact', 'who', 'list'],
                     ['fact', 'q', 'list']):
            r = run(args, case, check=False)
            self.assertNotEqual(r.returncode, 0, args)
            self.assertRegex(r.stderr, r'no (catalogue|facts store) yet')
        self.assertFalse(os.path.exists(os.path.join(case, 'db')))

    def test_case_lookup(self):
        r = run(['stats'], check=False, cwd=self.tmp)
        self.assertIn('no case', r.stderr)
        case = self.case_json(os.path.join(self.tmp, 'c2'), {'source': {'adapter': 'folder'}})
        sub = os.path.join(case, 'notes', 'deep')
        os.makedirs(sub)
        r = run(['stats'], check=False, cwd=sub)
        self.assertIn('no catalogue yet at db/corpus.sqlite', r.stderr)
        r = run(['init', case, '--source', 'folder'], check=False)
        self.assertIn('already exists', r.stderr)


if __name__ == '__main__':
    unittest.main()
