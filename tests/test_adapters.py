"""The urls and folder adapters, and init for each adapter."""
import json
import os
import sqlite3

from helpers import FakeSite, Scratch, make_pdf, pdf_bytes, run


def docs(case):
    c = sqlite3.connect(os.path.join(case, 'db', 'corpus.sqlite'))
    return {r[0]: r[1:] for r in c.execute('SELECT name, ds, status, pages FROM docs')}


class UrlList(Scratch):

    def test_url_list(self):
        site = FakeSite({}, {'memo-a.pdf': pdf_bytes(self.tmp, [['A memo about the quay lease.']]),
                             'memo-b.pdf': pdf_bytes(self.tmp, [['Second memo.'], ['Its annex on the lease.']])})
        self.addCleanup(site.close)
        case = os.path.join(self.tmp, 'u')
        run(['init', case, '--source', 'urls'])
        with open(os.path.join(case, 'urls.txt'), 'w') as f:
            f.write('# links gathered by hand\n')
            f.write('%s/files/memo-a.pdf council\n' % site.base)
            f.write('%s/files/memo-b.pdf\n' % site.base)
            f.write('%s/files/x.pdf;rm -rf ~\n' % site.base)
            f.write('%s/files/gone.pdf\n' % site.base)
        out = run(['walk'], case).stdout
        self.assertIn('3 new documents catalogued, 1 refused (unsafe URL)', out)
        run(['fetch', '--pause', '0'], case)
        d = docs(case)
        self.assertEqual(d['memo-a.pdf'], ('council', 'ok', 1))
        self.assertEqual(d['memo-b.pdf'], ('urls', 'ok', 2))
        self.assertEqual(d['gone.pdf'][1], 'http_404')
        self.assertEqual([v[1] for k, v in d.items() if k.startswith('x.pdf')], ['badurl'])
        for _, h in site.seen:
            self.assertNotIn('Cookie', h)       # no cookie is sent to a host case.json does not name
        out = run(['search', 'lease'], case).stdout
        self.assertIn('memo-a p.1/1  [set council]', out)
        self.assertIn('memo-b p.2/2  [set urls]', out)
        self.assertIn('memo-b p.2', run(['search', 'annex', '--ds', 'urls'], case).stdout)
        self.assertIn('-- 0 hits', run(['search', 'annex', '--ds', 'council'], case).stdout)
        self.assertIn('Its annex', run(['show', 'memo-b', '--page', '2'], case).stdout)


class LocalFolder(Scratch):

    def test_folder_numbered(self):
        case = os.path.join(self.tmp, 'f')
        run(['init', case, '--source', 'folder'])
        inc = os.path.join(case, 'incoming', 'box1')
        os.makedirs(inc)
        make_pdf(os.path.join(inc, 'DOC0010.pdf'), [['Letter one.'], ['Letter two, about the mill.']])
        make_pdf(os.path.join(inc, 'DOC0020.pdf'), [['A note on the mill race.']])
        with open(os.path.join(inc, 'DOC0030.pdf'), 'w') as f:
            f.write('this is not a pdf at all')
        with open(os.path.join(inc, 'DOC0040.pdf'), 'w') as f:
            f.write('<html><body>a page that mentions %PDF-1.4 in its text</body></html>')
        with open(os.path.join(inc, 'readme.txt'), 'w') as f:
            f.write('ignored')
        conf = os.path.join(case, 'case.json')
        with open(conf) as f:
            c = json.load(f)
        c['ids'] = {'prefix': 'DOC', 'digits': 4, 'bates': True}
        with open(conf, 'w') as f:
            json.dump(c, f)
        run(['walk'], case)
        run(['fetch'], case)
        d = docs(case)
        self.assertEqual(d['DOC0010.pdf'], ('local', 'ok', 2))
        self.assertEqual(d['DOC0030.pdf'][1], 'failed')
        self.assertEqual(d['DOC0040.pdf'][1], 'failed')   # %PDF- must start the file
        note = sqlite3.connect(os.path.join(case, 'db', 'corpus.sqlite')).execute(
            "SELECT note FROM docs WHERE name='DOC0040.pdf'").fetchone()[0]
        self.assertTrue(note.startswith('not a pdf'), note)
        self.assertTrue(os.path.isfile(os.path.join(inc, 'DOC0010.pdf')))   # nothing is deleted
        self.assertTrue(os.path.isfile(os.path.join(inc, 'DOC0030.pdf')))
        self.assertFalse(os.path.exists(os.path.join(case, 'data', 'pdf')))  # nothing is copied
        out = run(['search', 'mill'], case).stdout
        self.assertIn('-- 2 hits shown', out)
        self.assertIn('DOC0010 p.2/2  [Bates DOC0011, set local]', out)
        self.assertIn('DOC0011 = DOC0010 page 2 of 2', run(['bates', 'DOC11'], case).stdout)
        self.assertIn('Letter two', run(['show', '10', '--page', '2'], case).stdout)
        # a second file with the same name elsewhere keeps its folder path as its name
        os.makedirs(os.path.join(case, 'incoming', 'box2'))
        make_pdf(os.path.join(case, 'incoming', 'box2', 'DOC0010.pdf'), [['A copy.']])
        run(['walk'], case)
        self.assertIn('box2/DOC0010.pdf', docs(case))
        self.assertEqual(len(docs(case)), 5)

    def test_folder_plain_names(self):
        case = os.path.join(self.tmp, 'g')
        src = os.path.join(self.tmp, 'pdfs')
        os.makedirs(src)
        make_pdf(os.path.join(src, 'minutes.pdf'), [['Minutes of the parish meeting.']])
        run(['init', case, '--source', 'folder', '--dir', src])
        run(['walk'], case)
        run(['fetch'], case)
        self.assertIn('parish meeting', run(['show', 'minutes'], case).stdout)
        self.assertIn('minutes p.1/1  [set local]', run(['search', 'parish'], case).stdout)
        r = run(['bates', 'minutes'], case, check=False)
        self.assertNotEqual(r.returncode, 0)

    def test_init_refuses_existing(self):
        for src in ('doj-epstein', 'urls', 'folder'):
            case = os.path.join(self.tmp, src)
            run(['init', case, '--source', src])
            for d in ('db', 'data', 'record', 'notes'):
                self.assertTrue(os.path.isdir(os.path.join(case, d)))
            r = run(['init', case, '--source', src], check=False)
            self.assertNotEqual(r.returncode, 0)
            self.assertIn('already exists', r.stderr)
        r = run(['init', os.path.join(self.tmp, 'z'), '--source', 'ftp'], check=False)
        self.assertNotEqual(r.returncode, 0)
