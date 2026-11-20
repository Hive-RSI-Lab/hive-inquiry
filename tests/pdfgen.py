"""Write small text PDFs for the tests. Every word in them is made up here."""


def _esc(s):
    return s.replace('\\', '\\\\').replace('(', '\\(').replace(')', '\\)')


def make_pdf(path, pages):
    """pages: a list of pages, each a list of text lines (or one string)."""
    objs = []
    n = len(pages)
    kids = ' '.join('%d 0 R' % (3 + 2 * i) for i in range(n))
    objs.append(b'<< /Type /Catalog /Pages 2 0 R >>')
    objs.append(('<< /Type /Pages /Kids [%s] /Count %d >>' % (kids, n)).encode())
    font = 3 + 2 * n
    for i, lines in enumerate(pages):
        if isinstance(lines, str):
            lines = [lines]
        body = ['BT', '/F1 11 Tf', '14 TL', '60 740 Td']
        for ln in lines:
            body.append('(%s) Tj T*' % _esc(ln))
        body.append('ET')
        stream = '\n'.join(body).encode('latin-1')
        objs.append(('<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents %d 0 R '
                     '/Resources << /Font << /F1 %d 0 R >> >> >>' % (4 + 2 * i, font)).encode())
        objs.append(b'<< /Length %d >>\nstream\n' % len(stream) + stream + b'\nendstream')
    objs.append(b'<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>')
    out = bytearray(b'%PDF-1.4\n%\xe2\xe3\xcf\xd3\n')
    offs = []
    for k, o in enumerate(objs, 1):
        offs.append(len(out))
        out += b'%d 0 obj\n' % k + o + b'\nendobj\n'
    xref = len(out)
    out += b'xref\n0 %d\n0000000000 65535 f \n' % (len(objs) + 1)
    for o in offs:
        out += b'%010d 00000 n \n' % o
    out += b'trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n' % (len(objs) + 1, xref)
    with open(path, 'wb') as f:
        f.write(bytes(out))
