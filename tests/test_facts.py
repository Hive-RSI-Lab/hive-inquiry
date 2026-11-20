"""Facts: methods and their confidence caps, checks, flags, questions and the people registry."""
import json
import os
import re
import sqlite3

from helpers import FakeSite, Scratch, make_pdf, run

P1 = ('On 3 March 1999 the harbour board met at the north quay and voted to sell the ferry Marigold '
      'to the Calder Shipping Company for nine thousand pounds.')
P2 = 'The chair, Orla Venn, signed the sale. Tobias Krell, the clerk, kept the minutes.'


class Facts(Scratch):

    def setUp(self):
        super().setUp()
        self.case = os.path.join(self.tmp, 'c')
        run(['init', self.case, '--source', 'folder'])
        inc = os.path.join(self.case, 'incoming')
        os.makedirs(inc)
        make_pdf(os.path.join(inc, 'DOC0001.pdf'), [[P1[:70], P1[70:]], [P2], ['']])
        make_pdf(os.path.join(inc, 'DOC0005.pdf'), [['Witness statement taken by the inspector.',
                                                      'Mira Sol said Tobias Krell took the ledger.']])
        conf = os.path.join(self.case, 'case.json')
        with open(conf) as f:
            c = json.load(f)
        c['ids'] = {'prefix': 'DOC', 'digits': 4, 'bates': True}
        with open(conf, 'w') as f:
            json.dump(c, f)
        run(['walk'], self.case)
        run(['fetch'], self.case)
        self.n = 0

    def f(self, *args, who='tester', check=True):
        return run(['fact'] + list(args), self.case, who=who, check=check)

    def add(self, *args, who='tester'):
        self.n += 1
        claim = 'Test claim number %d about the harbour board.' % self.n
        out = self.f('add', '--topic', 'harbour', '--claim', claim, *args, who=who).stdout
        m = re.match(r'fact (\d+) stored: method (\S+), quote check (\S+), conf ([\d.]+)', out)
        self.assertTrue(m, out)
        return int(m.group(1)), float(m.group(4)), m.group(3)

    def refused(self, *args, contains='', who='tester'):
        r = self.f(*args, who=who, check=False)
        self.assertNotEqual(r.returncode, 0, r.stdout)
        if contains:
            self.assertIn(contains, r.stderr)
        return r.stderr

    def conf(self, fid):
        c = sqlite3.connect(os.path.join(self.case, 'db', 'facts.sqlite'))
        return c.execute('SELECT conf, status FROM facts WHERE id=?', (fid,)).fetchone()

    def test_text_method(self):
        fid, conf, qc = self.add('--doc', 'DOC0001', '--page', '1', '--quote', 'voted to sell the ferry Marigold')
        self.assertEqual(conf, 0.90)
        self.assertTrue(qc.startswith('exact'), qc)   # the page breaks a line inside 'sell'
        # spread over two lines of the page, typographic quotes and spacing ignored
        _, conf, _ = self.add('--doc', '1', '--page', '1', '--quote', 'the  Calder Shipping\nCompany')
        self.assertEqual(conf, 0.90)
        _, conf, qc = self.add('--doc', '1', '--page', '1', '--quote', 'for nine thousnd pounds')
        self.assertEqual(conf, 0.75)
        self.assertTrue(qc.startswith('near:'))
        self.refused('add', '--topic', 'harbour', '--claim', 'The board sold a lighthouse to the town.',
                     '--doc', '1', '--page', '1', '--quote', 'sold the lighthouse to the town council',
                     contains='REFUSED: the quote is not on DOC0001 page 1')
        r = self.refused('add', '--topic', 'harbour', '--claim', 'The board sold a lighthouse to the town.',
                         '--doc', '1', '--page', '1', '--quote', 'sold the lighthouse to the town council',
                         contains='`inquiry show DOC0001 --page 1`')
        self.refused('add', '--topic', 'harbour', '--claim', 'A claim on a page that is not there.',
                     '--doc', '1', '--page', '9', '--quote', 'anything at all', contains='has 3 pages')
        self.refused('add', '--topic', 'harbour', '--claim', 'A claim on a document that is not there.',
                     '--doc', '77', '--page', '1', '--quote', 'anything at all', contains='not a downloaded')
        self.refused('add', '--topic', 'harbour', '--claim', 'short', '--doc', '1', '--page', '1',
                     '--quote', 'voted to sell', contains='too short')
        self.refused('add', '--topic', 'harbour', '--claim', 'Again the board voted to sell the ferry.',
                     '--doc', '1', '--page', '1', '--quote', 'voted to sell the ferry Marigold',
                     contains='already stored as fact %d' % fid)
        self.refused('add', '--topic', 'harbour', '--claim', 'A claim with a bad date on it.', '--doc', '1',
                     '--page', '1', '--quote', 'the north quay', '--date', '3/3/1999', contains='--date is')
        # image check after looking at the page raises a text fact to 0.99
        self.f('check', str(fid), 'ok', '--how', 'image')
        self.assertEqual(self.conf(fid), (0.99, 'open'))
        out = self.f('show', str(fid)).stdout
        self.assertIn('bates        DOC0001', out)
        self.assertIn('check', out)

    def test_image_method_and_second_read(self):
        self.refused('add', '--topic', 'harbour', '--claim', 'The blank third page bears a stamp.',
                     '--doc', '1', '--page', '3', '--method', 'image', '--quote', 'STAMP', contains='need --conf')
        fid, conf, qc = self.add('--doc', '1', '--page', '3', '--method', 'image', '--conf', '0.95',
                                 '--quote', 'RECEIVED 4 MARCH', who='reader1')
        self.assertEqual((conf, qc), (0.80, 'read-from-image'))
        self.refused('check', str(fid), 'ok', '--how', 'second-read', who='reader1', contains='someone other')
        self.refused('check', str(fid), 'ok', '--how', 'second-read', '--by', 'reader1', who='reader1',
                     contains='reader1 read it first')
        self.f('check', str(fid), 'ok', '--how', 'second-read', '--by', 'reader2', who='reader1')
        self.assertEqual(self.conf(fid)[0], 0.95)

    def test_other_source_bad_ocr_derived(self):
        a, _, _ = self.add('--doc', '1', '--page', '2', '--quote', 'Orla Venn, signed the sale')
        same, _, _ = self.add('--doc', '1', '--page', '1', '--quote', 'voted to sell the ferry Marigold')
        o1, _, _ = self.add('--doc', '5', '--page', '1', '--quote', 'Witness statement taken by the inspector')
        o2, _, _ = self.add('--doc', '5', '--page', '1', '--quote', 'Mira Sol said Tobias Krell')
        o3, _, _ = self.add('--doc', '5', '--page', '1', '--quote', 'took the ledger')
        face, _, _ = self.add('--doc', '5', '--page', '1', '--method', 'face', '--conf', '0.9')
        weak, _, _ = self.add('--doc', '5', '--page', '1', '--method', 'image', '--conf', '0.6', '--quote', 'ledger')
        self.refused('check', str(a), 'ok', '--how', 'other-source', contains='needs --fact N')
        self.refused('check', str(a), 'ok', '--how', 'other-source', '--fact', str(a), contains='not its own')
        self.refused('check', str(a), 'ok', '--how', 'other-source', '--fact', str(same), contains='same source')
        self.refused('check', str(a), 'ok', '--how', 'other-source', '--fact', str(face), contains='is lead')
        self.refused('check', str(a), 'ok', '--how', 'other-source', '--fact', str(weak), contains='conf 0.75')
        self.refused('check', str(a), 'ok', '--how', 'other-source', '--fact', '99', contains='no such fact')
        self.refused('check', str(a), 'ok', '--how', 'image', '--fact', str(o1), contains='--fact goes with')
        self.f('check', str(a), 'ok', '--how', 'other-source', '--fact', str(o1))
        self.assertAlmostEqual(self.conf(a)[0], 0.95)
        self.refused('check', str(a), 'ok', '--how', 'other-source', '--fact', str(o1), contains='already checked')
        self.f('check', str(a), 'ok', '--how', 'other-source', '--fact', str(o2))
        self.assertAlmostEqual(self.conf(a)[0], 0.97)
        self.f('check', str(a), 'ok', '--how', 'other-source', '--fact', str(o3))
        self.assertAlmostEqual(self.conf(a)[0], 0.97)
        self.assertIn('other-source-fact-%d' % o1, self.f('show', str(a)).stdout)
        b, conf, _ = self.add('--doc', '5', '--page', '1', '--method', 'ocr', '--conf', '0.99',
                              '--quote', 'Mira Sol said')
        self.assertEqual(conf, 0.90)
        c, conf, _ = self.add('--from', '%d,%d' % (a, b), '--conf', '0.99')
        self.assertEqual(conf, 0.90)
        self.refused('add', '--topic', 'harbour', '--claim', 'A derived claim from a missing fact.',
                     '--from', '99', '--conf', '0.5', contains='no such fact')
        self.f('check', str(b), 'bad', '--how', 'image', '--note', 'the scan says Mina Sol')
        self.assertEqual(self.conf(b), (0.2, 'disputed'))
        # a disputed fact is not reopened by a status call or by more sources, only by a new look at the page
        self.refused('status', str(b), 'open', '--why', 'I think it was fine', contains='found wrong once')
        self.refused('status', str(b), 'confirmed', '--why', 'sure', contains='found wrong once')
        self.f('check', str(b), 'ok', '--how', 'other-source', '--fact', str(a))
        self.assertEqual(self.conf(b), (0.2, 'disputed'))
        self.f('status', str(b), 'retracted', '--why', 'misread')
        self.refused('status', str(b), 'open', '--why', 'back again', contains='found wrong once')
        self.f('check', str(b), 'ok', '--how', 'image', '--note', 'a better scan does say Mira')
        self.assertEqual(self.conf(b), (0.99, 'retracted'))      # a retraction stays until someone lifts it
        self.f('status', str(b), 'open', '--why', 'the better scan agrees')
        self.assertEqual(self.conf(b), (0.99, 'open'))
        self.f('status', str(c), 'retracted', '--why', 'rests on a misreading')
        self.assertNotIn('F%-5d' % c, self.f('list').stdout)
        self.assertIn('F%-5d' % c, self.f('list', '--status', 'retracted').stdout)

    def test_face_is_a_lead(self):
        lead, conf, _ = self.add('--doc', '1', '--page', '3', '--method', 'face', '--conf', '0.83')
        self.assertEqual(self.conf(lead), (0.83, 'lead'))
        other, _, _ = self.add('--doc', '1', '--page', '3', '--method', 'face', '--conf', '0.6')
        self.refused('back', str(lead), '--by', str(other), contains='not by another face fact')
        doc, _, _ = self.add('--doc', '1', '--page', '2', '--quote', 'Tobias Krell, the clerk')
        self.refused('status', str(lead), 'open', '--why', 'looks right', contains='is a lead')
        self.f('status', str(lead), 'retracted', '--why', 'not sure')
        self.refused('status', str(lead), 'confirmed', '--why', 'looks right', contains='is a lead')
        self.f('back', str(lead), '--by', str(doc))
        self.assertEqual(self.conf(lead)[1], 'backed')

    def test_flagged_pages(self):
        run(['flag', 'DOC0001', '3', '--word', 'private'], self.case)
        for m in ('image', 'face'):
            self.refused('add', '--topic', 'harbour', '--claim', 'Something seen on the flagged page.',
                         '--doc', '1', '--page', '3', '--method', m, '--conf', '0.5', '--quote', 'X',
                         contains='REFUSED: DOC0001 page 3 is flagged')
        run(['flag', 'DOC0005', 'all', '--word', 'minor'], self.case)
        fid, _, _ = self.add('--doc', '5', '--page', '1', '--quote', 'Witness statement taken')
        self.refused('check', str(fid), 'ok', '--how', 'image', contains='is flagged')
        self.refused('check', str(fid), 'bad', '--how', 'image', contains='is flagged')
        self.refused('add', '--topic', 'harbour', '--claim', 'An OCR reading of the flagged page.', '--doc', '5',
                     '--page', '1', '--method', 'ocr', '--conf', '0.8', '--quote', 'Witness statement',
                     contains='is flagged')
        # an image fact stored before its page was flagged takes no second reading after
        img, _, _ = self.add('--doc', '1', '--page', '2', '--method', 'image', '--conf', '0.9',
                             '--quote', 'Orla Venn', who='reader1')
        run(['flag', 'DOC0001', '2', '--word', 'private'], self.case)
        self.refused('check', str(img), 'ok', '--how', 'second-read', '--by', 'reader2', who='reader1',
                     contains='is flagged')
        self.assertFalse(os.path.exists(os.path.join(self.case, 'record', 'png')))

    def test_web_facts(self):
        page = ('<html><body><h1>Harbour news</h1><p>The ferry Marigold was sold in March 1999 to a '
                'shipping company from Calder.</p><script>var x="hidden words";</script></body></html>')
        site = FakeSite({}, {'/page/news': page})
        self.addCleanup(site.close)
        out = run(['webget', site.base + '/page/news', '--topic', 'harbour', '--name', 'news'], self.case).stdout
        self.assertIn('saved record/harbour/news.html', out)
        self.assertIn('almost no text', out)
        txt = os.path.join(self.case, 'record', 'harbour', 'news.txt')
        with open(txt) as fh:
            self.assertNotIn('hidden words', fh.read())
        with open(os.path.join(self.case, 'record', 'harbour', 'INDEX.tsv')) as fh:
            self.assertEqual(len(fh.readlines()), 1)
        url = site.base + '/page/news'
        _, conf, _ = self.add('--web', url, '--local', 'record/harbour/news.txt', '--quote',
                              'The ferry Marigold was sold in March 1999', '--kind', 'news')
        self.assertEqual(conf, 0.85)
        _, conf, _ = self.add('--web', url, '--local', txt, '--quote', 'sold in Marhc 1999 to a shipping company')
        self.assertEqual(conf, 0.70)
        _, conf, qc = self.add('--web', url, '--quote', 'anything the page might say')
        self.assertEqual((conf, qc), (0.60, 'unverified'))
        self.refused('add', '--topic', 'harbour', '--claim', 'A web claim the copy does not hold.', '--web', url,
                     '--local', txt, '--quote', 'the lighthouse burned down in 1871', contains='REFUSED')
        self.refused('add', '--topic', 'harbour', '--claim', 'A web claim with no address at all.',
                     '--web', 'ftp://x', '--quote', 'abc', contains='https')
        self.assertIn('Mozilla/5.0', site.seen[0][1]['User-Agent'])
        r = run(['webget', 'file:///etc/passwd', '--topic', 'harbour'], self.case, check=False)
        self.assertNotEqual(r.returncode, 0)

    def test_webget_redirects_and_copies(self):
        page = '<html><body><p>%s</p></body></html>' % ('The lighthouse log for May. ' * 30)
        site = FakeSite({}, {'/page/log': page}, redirects={
            '/go/log': 'http://localhost:{port}/page/log', '/go/loop': '/go/loop', '/go/file': 'file:///etc/hostname'})
        self.addCleanup(site.close)
        conf = os.path.join(self.case, 'case.json')
        with open(conf) as fh:
            c = json.load(fh)
        c['cookies'] = {'127.0.0.1': 'gate=passed'}
        with open(conf, 'w') as fh:
            json.dump(c, fh)
        out = run(['webget', site.base + '/go/log', '--topic', 'harbour', '--name', 'log'], self.case).stdout
        self.assertIn('saved record/harbour/log.html', out)
        first, second = site.seen
        self.assertEqual(first[0], '/go/log')
        self.assertIn('gate=passed', first[1].get('Cookie', ''))
        self.assertEqual(second[0], '/page/log')
        self.assertTrue(second[1]['Host'].startswith('localhost'), second[1])
        self.assertNotIn('Cookie', second[1])         # the cookie stays with the host it was set for
        # a second fetch never overwrites the first copy
        out = run(['webget', site.base + '/go/log', '--topic', 'harbour', '--name', 'log'], self.case).stdout
        self.assertIn('saved record/harbour/log-2.html', out)
        rec = os.path.join(self.case, 'record', 'harbour')
        self.assertEqual(sorted(x for x in os.listdir(rec)), ['INDEX.tsv', 'log-2.html', 'log-2.txt', 'log.html', 'log.txt'])
        with open(os.path.join(rec, 'INDEX.tsv')) as fh:
            rows = [line.rstrip('\n').split('\t') for line in fh]
        self.assertEqual([len(x) for x in rows], [7, 7])
        self.assertEqual(rows[0][1], site.base + '/go/log')
        self.assertEqual(rows[0][6], 'http://localhost:%d/page/log' % site.port)
        r = run(['webget', site.base + '/go/loop', '--topic', 'harbour'], self.case, check=False)
        self.assertIn('more than 10 hops', r.stderr)
        r = run(['webget', site.base + '/go/file', '--topic', 'harbour'], self.case, check=False)
        self.assertIn('fetch stopped', r.stderr)
        self.assertFalse([x for x in os.listdir(rec) if x.endswith('.part')])

    def test_people_and_standing(self):
        self.refused('who', 'list', contains='no facts store yet')
        self.refused('who', 'add', '--kind', 'victim', '--label', 'Witness-1', '--context', 'the inquest',
                     '--name', 'Someone Real', contains='registered by number, with no name')
        self.refused('who', 'add', '--kind', 'victim', '--label', 'Witness-1', contains='--context')
        self.assertIn('V1 registered', self.f('who', 'add', '--kind', 'victim', '--label', 'Witness-1',
                                              '--context', 'the inquest').stdout)
        self.refused('who', 'add', '--kind', 'victim', '--label', 'witness-1', '--context', 'The Inquest',
                     contains='already V1')
        self.assertIn('P1 registered', self.f('who', 'add', '--kind', 'person', '--name', 'Tobias Krell',
                                              '--role', 'clerk').stdout)
        self.refused('who', 'add', '--kind', 'person', '--name', 'tobias krell', contains='already P1')
        self.assertIn('P2 registered', self.f('who', 'add', '--kind', 'person', '--name', 'Orla Venn').stdout)
        self.assertIn('U1 registered', self.f('who', 'add', '--kind', 'unknown', '--note', 'man on the quay').stdout)
        self.refused('who', 'add', '--kind', 'person', '--name', 'Edda Rook', '--name-source', '999',
                     contains='no such fact')

        accuse, _, _ = self.add('--doc', '5', '--page', '1', '--quote', 'Mira Sol said Tobias Krell took the ledger',
                                '--ent', 'P1; V1', '--kind', 'witness-statement')
        self.assertIn('P3 registered', self.f('who', 'add', '--kind', 'person', '--name', 'Edda Rook',
                                              '--name-source', str(accuse)).stdout)
        self.assertIn('[name source F%d]' % accuse, self.f('who', 'show', 'P3').stdout)
        weak, _, _ = self.add('--doc', '5', '--page', '1', '--method', 'image', '--conf', '0.6',
                              '--quote', 'took the ledger', '--ent', 'P1')
        assoc, _, _ = self.add('--doc', '1', '--page', '2', '--quote', 'Orla Venn, signed the sale', '--ent', 'P2')
        lead, _, _ = self.add('--doc', '1', '--page', '3', '--method', 'face', '--conf', '0.9', '--ent', 'P2')
        derived, _, _ = self.add('--from', str(assoc), '--conf', '0.9', '--ent', 'P2')
        accuse_v1, _, _ = self.add('--doc', '5', '--page', '1', '--quote', 'Witness statement taken',
                                   '--ent', 'V1')
        seen, _, _ = self.add('--doc', '1', '--page', '3', '--method', 'image', '--conf', '0.95',
                              '--quote', 'KRELL PAID', '--ent', 'P1', who='reader1')
        self.refused('who', 'standing', 'P1', 'b', '--fact', str(seen), contains='second reader')
        self.f('check', str(seen), 'ok', '--how', 'second-read', '--by', 'reader2', who='reader1')
        self.f('who', 'standing', 'P1', 'b', '--fact', str(seen))
        rec = os.path.join(self.case, 'record', 'harbour')
        os.makedirs(rec, exist_ok=True)
        with open(os.path.join(rec, 'paper.txt'), 'w') as fh:
            fh.write('The Gazette: Tobias Krell was paid by the board for the ledger.')
        web, conf, _ = self.add('--web', 'https://gazette.invalid/krell', '--local', 'record/harbour/paper.txt',
                                '--quote', 'Tobias Krell was paid by the bord for the ledgr', '--ent', 'P1')
        self.assertEqual(conf, 0.70)
        self.refused('check', str(web), 'ok', '--how', 'other-source', '--fact', str(assoc), contains='names none')
        self.f('check', str(web), 'ok', '--how', 'other-source', '--fact', str(accuse))
        self.assertAlmostEqual(self.conf(web)[0], 0.74)    # other sources alone never carry it over 0.75
        self.refused('who', 'standing', 'P1', 'c', '--fact', str(web), contains='conf 0.75 or more')

        self.refused('who', 'standing', 'P2', 'a', contains='needs --fact')
        self.refused('who', 'standing', 'P2', 'a', '--fact', str(accuse), contains='does not name P2')
        self.refused('who', 'standing', 'P1', 'a', '--fact', str(weak), contains='conf 0.75 or more')
        self.refused('who', 'standing', 'P2', 'c', '--fact', str(lead), contains='not a face fact')
        self.refused('who', 'standing', 'P2', 'b', '--fact', str(derived), contains='not a derived fact')
        self.refused('who', 'standing', 'P2', 'e', contains='needs --note')
        out = self.f('who', 'standing', 'P1', 'a', '--fact', str(accuse)).stdout
        row_a = int(re.search(r'standing row (\d+)', out).group(1))
        self.refused('who', 'standing', 'P1', 'a', '--fact', str(accuse), contains='already recorded')
        self.f('who', 'standing', 'P1', 'd', '--fact', str(weak))          # (d) takes any fact naming them
        self.f('who', 'standing', 'P2', 'd', '--fact', str(assoc))
        out = self.f('who', 'standing', 'P2', 'e', '--note', 'a pub rumour, no paper behind it').stdout
        row_e = int(re.search(r'standing row (\d+)', out).group(1))
        lst = self.f('who', 'list').stdout
        self.assertRegex(lst, r'P1 .*Tobias Krell.*\| clerk  \[a,b,d\]')
        self.assertRegex(lst, r'P2 .*Orla Venn.*\[d,e\]')
        self.assertRegex(lst, r'V1 .*\(no name\) +Witness-1 \(the inquest\)')
        self.f('who', 'unstand', str(row_e), '--why', 'the rumour was about someone else')
        self.refused('who', 'unstand', str(row_e), '--why', 'again', contains='already withdrawn')
        self.assertRegex(self.f('who', 'list').stdout, r'P2 .*Orla Venn *\[d\]')
        # a dispute makes the row stop holding; the row stays in the record
        self.f('check', str(accuse), 'bad', '--how', 'image')
        show = self.f('who', 'show', 'P1').stdout
        self.assertIn('[row %d]  DOES NOT HOLD: fact F%d is now disputed' % (row_a, accuse), show)
        self.assertRegex(self.f('who', 'list').stdout, r'P1 .*\[b,d\]')
        self.assertIn('facts naming P1: 4', show)
        self.assertIn('P2', self.f('who', 'find', 'Venn').stdout)
        self.assertIn('nothing found', self.f('who', 'find', 'Zebedee').stdout)
        # a victim is registered by number; a name comes later, only from a strong fact naming that number
        self.f('who', 'add', '--kind', 'victim', '--label', 'Witness-2', '--context', 'the inquest')
        self.refused('who', 'name', 'V2', '--name', 'Mira Sol', '--name-source', str(assoc), contains='does not name V2')
        own, _, _ = self.add('--doc', '5', '--page', '1', '--quote', 'Mira Sol said', '--ent', 'V2')
        guess, _, _ = self.add('--from', str(own), '--conf', '0.9', '--ent', 'V2')
        self.refused('who', 'name', 'V2', '--name', 'Mira Sol', '--name-source', str(guess), contains='derived')
        self.refused('who', 'name', 'P1', '--name', 'T. Krell', '--name-source', str(own), contains='for victim entries')
        self.f('who', 'name', 'V2', '--name', 'Mira Sol', '--name-source', str(own))
        self.assertIn('[name source F%d]' % own, self.f('who', 'show', 'V2').stdout)
        self.refused('who', 'name', 'V2', '--name', 'Someone Else', '--name-source', str(own), contains='already has')
        # a victim's other labels and same-person links need a fact naming that number too
        self.refused('who', 'alias', 'V1', '--label', 'Ms A', '--context', 'the press report', contains='needs --fact')
        self.refused('who', 'alias', 'V1', '--label', 'Ms A', '--context', 'the press report', '--fact', str(own),
                     contains='does not name V1')
        self.refused('who', 'alias', 'V1', '--label', 'Ms A', '--context', 'the press report',
                     '--fact', str(accuse_v1), contains='does not show "Ms A"')
        with open(os.path.join(rec, 'press.txt'), 'w') as fh:
            fh.write('The Courier: the witness the papers call Ms A gave her account to the inquest.')
        press, _, _ = self.add('--web', 'https://courier.invalid/ms-a', '--local', 'record/harbour/press.txt',
                               '--quote', 'the witness the papers call Ms A', '--ent', 'V1')
        self.f('who', 'alias', 'V1', '--label', 'Ms A', '--context', 'the press report', '--fact', str(press))
        self.refused('who', 'same', 'V1', 'V1', '--conf', '0.4', '--why', 'x', contains='one entry')
        self.refused('who', 'same', 'V1', 'P2', '--conf', '0.4', '--why', 'same coat', contains='needs --fact')
        self.refused('who', 'same', 'V1', 'V2', '--conf', '0.4', '--why', 'same coat', contains='needs --fact')
        self.f('who', 'same', 'V1', 'U1', '--conf', '0.4', '--why', 'same description of the coat')
        show = self.f('who', 'show', 'V1').stdout
        self.assertIn('label: Ms A | the press report', show)
        self.assertIn('same person as U1 (conf 0.40)', show)
        listed = self.f('list', '--ent', 'P1').stdout
        self.assertEqual(re.findall(r'^F(\d+) ', listed, re.M), [str(x) for x in (accuse, weak, seen, web)])

    def test_review_holes(self):
        """The paths an outside review found round the gates, each now closed."""
        site_ent = 'P1'
        self.f('who', 'add', '--kind', 'person', '--name', 'Tobias Krell')
        web, conf, qc = self.add('--web', 'https://gazette.invalid/krell', '--quote', 'Krell was charged',
                                 '--ent', site_ent)
        self.assertEqual((conf, qc), (0.60, 'unverified'))
        # other-source: facts about something else do not count, and they never lift it past 0.75
        filler = [self.add('--doc', '5', '--page', '1', '--quote', 'Witness statement taken')[0],
                  self.add('--doc', '1', '--page', '1', '--quote', 'voted to sell the ferry Marigold')[0]]
        for x in filler:
            self.refused('check', str(web), 'ok', '--how', 'other-source', '--fact', str(x), contains='names none')
        about = [self.add('--doc', '5', '--page', '1', '--quote', 'Mira Sol said Tobias Krell', '--ent', 'P1')[0],
                 self.add('--doc', '1', '--page', '2', '--quote', 'Tobias Krell, the clerk', '--ent', 'P1')[0],
                 self.add('--doc', '5', '--page', '1', '--quote', 'took the ledger', '--ent', 'P1; P9')[0],
                 self.add('--doc', '1', '--page', '1', '--quote', 'the harbour board met', '--ent', 'p1')[0]]
        for x, want in zip(about, (0.65, 0.70, 0.74, 0.74)):
            self.f('check', str(web), 'ok', '--how', 'other-source', '--fact', str(x))
            self.assertAlmostEqual(self.conf(web)[0], want)
        self.refused('who', 'standing', 'P1', 'c', '--fact', str(web), contains='conf 0.75 or more')
        # a fact with no --ent takes other sources from its own topic only
        plain, _, _ = self.add('--doc', '1', '--page', '2', '--quote', 'Orla Venn, signed the sale')
        elsewhere = self.f('add', '--topic', 'lighthouse', '--claim', 'A claim from another topic.', '--doc', '5',
                           '--page', '1', '--quote', 'Witness statement taken by the inspector').stdout
        elsewhere = re.match(r'fact (\d+)', elsewhere).group(1)
        self.refused('check', str(plain), 'ok', '--how', 'other-source', '--fact', elsewhere, contains='another topic')
        # the web rule for standing reads the quote check, not the confidence (a store edited by hand)
        db = sqlite3.connect(os.path.join(self.case, 'db', 'facts.sqlite'))
        db.execute('UPDATE facts SET conf=0.9 WHERE id=?', (web,))
        db.commit()
        self.refused('who', 'standing', 'P1', 'c', '--fact', str(web), contains='word for word')

        # who name: the name has to be in the fact's source
        self.f('who', 'add', '--kind', 'victim', '--label', 'Witness-1', '--context', 'the inquest')
        nameless, _, _ = self.add('--doc', '5', '--page', '1', '--quote', 'statement taken by the inspector', '--ent', 'V1')
        self.refused('who', 'name', 'V1', '--name', 'Jane Q Example', '--name-source', str(nameless),
                     contains='does not show "Jane Q Example"')
        self.assertNotIn('Jane Q Example', self.f('who', 'list').stdout)
        # a name on the fact's page counts even when the quote is another line of that page
        # a name is matched as whole words: "inspector" does not show "Ins", and "the" is no name
        self.refused('who', 'name', 'V1', '--name', 'Ins', '--name-source', str(nameless), contains='does not show "Ins"')
        self.refused('who', 'name', 'V1', '--name', 'Sol said Tob', '--name-source', str(nameless),
                     contains='does not show')
        self.refused('who', 'name', 'V1', '--name', 'the', '--name-source', str(nameless), contains='not a name')
        self.refused('who', 'alias', 'V1', '--label', 'Wit', '--context', 'x', '--fact', str(nameless),
                     contains='does not show "Wit"')
        self.f('who', 'name', 'V1', '--name', 'Mira Sol', '--name-source', str(nameless))
        # the label a victim entry is added under is checked when a fact is given for it
        self.refused('who', 'add', '--kind', 'victim', '--label', 'Mary R Example', '--context', 'my guess',
                     '--fact', str(nameless), contains='does not show "Mary R Example"')
        self.refused('who', 'add', '--kind', 'person', '--name', 'Ada Stone', '--fact', str(nameless),
                     contains='goes with --kind victim')
        out = self.f('who', 'add', '--kind', 'victim', '--label', 'Witness', '--context', 'the statement',
                     '--fact', str(nameless)).stdout
        vw = out.split()[0]
        self.assertIn('[F%d]' % nameless, self.f('who', 'show', vw).stdout)

        # two hops through an unknown entry
        self.f('who', 'add', '--kind', 'victim', '--label', 'Witness-2', '--context', 'the inquest')
        self.f('who', 'add', '--kind', 'unknown', '--note', 'woman on the quay')            # U1
        self.f('who', 'add', '--kind', 'person', '--name', 'Orla Venn')                     # P2
        self.f('who', 'same', 'V2', 'U1', '--conf', '0.5', '--why', 'the same coat')       # gives no name: allowed
        self.refused('who', 'alias', 'U1', '--label', 'Mary R Example', '--context', 'my guess',
                     contains='tied to V2 through')
        self.refused('who', 'same', 'U1', 'P2', '--conf', '0.5', '--why', 'a guess', contains='needs --fact')
        self.refused('who', 'same', 'P2', 'U1', '--conf', '0.5', '--why', 'a guess', contains='"Orla Venn"')
        # the other order: join the named side first, then the victim
        self.f('who', 'add', '--kind', 'victim', '--label', 'Witness-3', '--context', 'the inquest')  # V3
        self.f('who', 'add', '--kind', 'unknown', '--note', 'a man at the inn')                        # U2
        self.f('who', 'same', 'U2', 'P1', '--conf', '0.5', '--why', 'no victim in it')
        self.refused('who', 'same', 'V3', 'U2', '--conf', '0.5', '--why', 'x', contains='"Tobias Krell"')
        v1krell, _, _ = self.add('--doc', '5', '--page', '1', '--quote', 'Krell took the ledger', '--ent', 'V1')
        self.refused('who', 'same', 'V3', 'U2', '--conf', '0.5', '--why', 'x', '--fact', str(v1krell),
                     contains='does not name V3')
        v3krell, _, _ = self.add('--doc', '5', '--page', '1', '--quote', 'Tobias Krell took the ledger',
                                 '--ent', 'V3')
        self.f('who', 'same', 'V3', 'U2', '--conf', '0.5', '--why', 'the statement', '--fact', str(v3krell))
        # joining two victim entries passes a sourced name across, so that needs a fact too
        self.refused('who', 'same', 'V2', 'V1', '--conf', '0.5', '--why', 'x', contains='"Mira Sol"')
        self.f('who', 'add', '--kind', 'victim', '--label', 'Witness-4', '--context', 'the inquest')  # V4
        self.f('who', 'same', 'V4', 'V2', '--conf', '0.5', '--why', 'neither has a name')
        self.assertNotIn('Mary R Example', self.f('who', 'show', 'U1').stdout)

        # a disputed fact stays disputed through retracted
        d, _, _ = self.add('--doc', '1', '--page', '2', '--quote', 'the clerk, kept the minutes')
        self.f('status', str(d), 'disputed', '--why', 'the clerk was someone else')
        self.f('status', str(d), 'retracted', '--why', 'drop it')
        self.refused('status', str(d), 'open', '--why', 'back', contains='found wrong once')
        # and in a store from before the check row was kept, the note trail says so
        e, _, _ = self.add('--doc', '1', '--page', '2', '--quote', 'Orla Venn, signed')
        self.f('status', str(e), 'disputed', '--why', 'old store')
        self.f('status', str(e), 'retracted', '--why', 'old store')
        db.execute("DELETE FROM checks WHERE fact_id=? AND how='status'", (e,))
        db.commit()
        self.refused('status', str(e), 'open', '--why', 'back', contains='found wrong once')
        self.f('check', str(e), 'ok', '--how', 'image', '--note', 'looked again')
        self.f('status', str(e), 'open', '--why', 'the page agrees')
        self.assertEqual(self.conf(e)[1], 'open')
        db.close()

    def test_cookie_not_sent_over_a_downgrade(self):
        import sys
        sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
        from inqlib import webget

        class C:
            def cookie_for(self, host):
                return 'gate=passed' if host == 'example.invalid' else None
        c = C()
        self.assertEqual(webget.hop_cookie(c, 'https://example.invalid/a', 'https://example.invalid/b'), 'gate=passed')
        self.assertIsNone(webget.hop_cookie(c, 'https://example.invalid/a', 'http://example.invalid/b'))
        self.assertEqual(webget.hop_cookie(c, 'http://example.invalid/a', 'http://example.invalid/b'), 'gate=passed')
        self.assertIsNone(webget.hop_cookie(c, 'https://example.invalid/a', 'https://other.invalid/b'))

    def test_questions_export_stats(self):
        self.refused('q', 'list', contains='no facts store yet')
        self.refused('stats', contains='no facts store yet')
        self.assertFalse(os.path.exists(os.path.join(self.case, 'db', 'facts.sqlite')))
        self.assertIn('question 1 stored', self.f('q', 'add', '--topic', 'harbour', 'Who bought the ferry?').stdout)
        fid, _, _ = self.add('--doc', '1', '--page', '1', '--quote', 'to the Calder Shipping Company',
                             '--date', '1999-03-03', '--ent', 'P9')
        self.f('q', 'set', '1', 'answered', '--answer', 'Calder Shipping', '--facts', str(fid))
        self.assertEqual(self.f('q', 'list').stdout, '')
        self.assertIn('-> Calder Shipping [facts %d]' % fid, self.f('q', 'list', '--all').stdout)
        self.refused('q', 'set', '7', 'open', contains='no question 7')
        exp = self.f('export').stdout
        self.assertIn('## harbour', exp)
        self.assertIn('**F%d** 1999-03-03: ' % fid, exp)
        self.assertIn('DOC0001 p.1 (Bates DOC0001, set local) file:DOC0001.pdf', exp)
        st = self.f('stats').stdout
        self.assertRegex(st, r'harbour +text +open +1  mean conf 0.9')
        self.assertRegex(st, r'harbour +answered +1')
        js = json.loads(self.f('list', '--json').stdout)
        self.assertEqual(js[0]['entities'], '["P9"]')
        self.assertIn('1999-03-03', self.f('list', '--dated').stdout)
        db = os.path.join(self.case, 'db', 'facts.sqlite')
        before = os.stat(db).st_mtime_ns
        for args in (['list'], ['show', str(fid)], ['export'], ['stats'], ['q', 'list'], ['who', 'list']):
            self.f(*args)
        self.assertEqual(before, os.stat(db).st_mtime_ns)
