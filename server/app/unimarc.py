"""Lecture/écriture UNIMARC ISO 2709 et conversion avec le modèle interne."""

import re
import time

from .models import Book, Copy

FT = b'\x1e'
RT = b'\x1d'
SF = b'\x1f'

APP_TO_UNIMARC_LANG = {'ar': 'ara', 'fr': 'fre', 'en': 'eng'}
UNIMARC_TO_APP_LANG = {'ara': 'ar', 'fre': 'fr', 'eng': 'en', 'ger': 'other', 'spa': 'other', 'ita': 'other'}
ROLE_TO_UNIMARC = {'author': '070', 'translator': '730', 'editor': '340', 'illustrator': '440', 'compiler': '070', 'contributor': '070'}
UNIMARC_TO_ROLE = {'070': 'author', '730': 'translator', '340': 'editor', '440': 'illustrator'}


def _decode(raw: bytes) -> str:
    for enc in ('utf-8', 'cp1256', 'latin-1'):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode('utf-8', 'replace')


def parse_iso2709(data: bytes) -> list[dict]:
    records = []
    i = 0
    n = len(data)
    while i < n:
        while i < n and data[i:i + 1] in (b'\r', b'\n', b' ', b'\x00'):
            i += 1
        if i >= n or n - i < 24:
            break
        leader = data[i:i + 24].decode('ascii', 'replace')
        try:
            total = int(leader[0:5])
            base = int(leader[12:17])
        except ValueError:
            break
        if total <= 24 or base <= 24 or i + total > n:
            break
        rec = data[i:i + total]
        i += total
        directory = rec[24:base - 1]
        fields = []
        for d in range(0, len(directory) - 11, 12):
            entry = directory[d:d + 12]
            tag = entry[0:3].decode('ascii', 'replace')
            try:
                flen = int(entry[3:7])
                fpos = int(entry[7:12])
            except ValueError:
                continue
            raw = rec[base + fpos: base + fpos + flen]
            raw = raw.rstrip(FT)
            if tag < '010':
                fields.append({'tag': tag, 'data': _decode(raw)})
                continue
            ind1 = chr(raw[0]) if len(raw) > 0 else ' '
            ind2 = chr(raw[1]) if len(raw) > 1 else ' '
            subfields = []
            for part in raw[2:].split(SF):
                if len(part) < 2:
                    continue
                code = chr(part[0])
                if not code.isalnum():
                    continue
                subfields.append((code, _decode(part[1:])))
            fields.append({'tag': tag, 'ind1': ind1, 'ind2': ind2, 'subfields': subfields})
        records.append({'leader': leader, 'fields': fields})
    return records


def build_iso2709(records: list[dict]) -> bytes:
    out = bytearray()
    for record in records:
        chunks = []
        for field in record.get('fields') or []:
            tag = str(field['tag'])
            if tag < '010':
                content = str(field.get('data') or '')
            else:
                ind1 = field.get('ind1', ' ')[:1] or ' '
                ind2 = field.get('ind2', ' ')[:1] or ' '
                subs = ''.join('\x1f' + str(code)[:1] + str(value) for code, value in (field.get('subfields') or []) if value)
                content = ind1 + ind2 + subs
            raw = content.encode('utf-8') + FT
            chunks.append((tag, raw))
        directory = b''
        data = b''
        pos = 0
        for tag, raw in chunks:
            directory += f'{tag}{len(raw):04d}{pos:05d}'.encode('ascii')
            data += raw
            pos += len(raw)
        base = 24 + len(directory) + 1
        total = base + len(data) + 1
        leader = list('00000nam a2200000   4500')
        leader[0:5] = f'{total:05d}'
        leader[12:17] = f'{base:05d}'
        out += ''.join(leader).encode('ascii') + directory + FT + data + RT
    return bytes(out)


def _first(fields, tag, code=None):
    for f in fields:
        if f['tag'] != tag:
            continue
        if code is None:
            return f.get('data', '')
        for c, v in f.get('subfields') or []:
            if c == code:
                return v
    return ''


def _many(fields, tag, code):
    out = []
    for f in fields:
        if f['tag'] != tag:
            continue
        for c, v in f.get('subfields') or []:
            if c == code and v:
                out.append(v)
    return out


def record_to_book(record: dict) -> dict:
    fields = record.get('fields') or []
    title = _first(fields, '200', 'a').strip()
    authors = []
    for tag in ('700', '701', '702', '710', '711', '712'):
        for f in fields:
            if f['tag'] != tag:
                continue
            name = ''
            for c, v in f.get('subfields') or []:
                if c == 'a':
                    name = (name + ' ' + v).strip() if name else v
            if name:
                code = next((v for c, v in f.get('subfields') or [] if c == '4'), '')
                authors.append({'name': name, 'role': UNIMARC_TO_ROLE.get(code, 'author')})
    for name in _many(fields, '200', 'f') + _many(fields, '200', 'g'):
        for part in re.split(r'\s*[;,]\s*', name):
            part = part.strip()
            if part and not any(a['name'] == part for a in authors):
                authors.append({'name': part, 'role': 'author'})
    lang = _first(fields, '101', 'a')
    year = _first(fields, '210', 'd')
    year_match = re.search(r'\d{4}', year or '')
    copies = []
    for f in fields:
        if f['tag'] not in ('995', '915'):
            continue
        subs = dict(f.get('subfields') or [])
        inv = ''
        if f['tag'] == '995':
            inv = subs.get('j') or subs.get('f') or ''
        else:
            inv = subs.get('a') or subs.get('b') or ''
        loc = subs.get('a') or subs.get('e') or ''
        copies.append({
            'invNo': inv.strip(),
            'location': {'room': loc.strip(), 'shelf': '', 'level': ''},
            'acquiredAt': (subs.get('5') or '').strip(),
            'notes': (subs.get('u') or '').strip(),
        })
    seen = set()
    unique_copies = []
    for c in copies:
        key = c['invNo'].lower()
        if key and key in seen:
            continue
        if key:
            seen.add(key)
        unique_copies.append(c)
    return {
        'sourceId': _first(fields, '001').strip(),
        'title': title,
        'subtitle': _first(fields, '200', 'e').strip(),
        'isbn': _first(fields, '010', 'a').strip(),
        'publisher': _first(fields, '210', 'c').strip(),
        'year': year_match.group(0) if year_match else year.strip(),
        'edition': _first(fields, '205', 'a').strip(),
        'series': _first(fields, '225', 'a').strip(),
        'pages': _first(fields, '215', 'a').strip(),
        'language': UNIMARC_TO_APP_LANG.get(lang.lower(), ''),
        'ddc': _first(fields, '676', 'a').strip(),
        'subjects': _many(fields, '606', 'a'),
        'authors': authors,
        'copies': unique_copies,
    }


def _call_number(book: Book, copy: Copy) -> str:
    return ' '.join(x for x in [book.ddc or '', book.call_code or '', str(copy.copy_no or 1)] if x).strip()


def book_to_record(db, book: Book) -> dict:
    fields = []

    def control(tag, data):
        fields.append({'tag': tag, 'data': data})

    def datafield(tag, subfields, ind1=' ', ind2=' '):
        fields.append({'tag': tag, 'ind1': ind1, 'ind2': ind2, 'subfields': [(c, v) for c, v in subfields if v]})

    control('001', book.id)
    if book.isbn:
        datafield('010', [('a', book.isbn)])
    year = ''
    m = re.search(r'\d{4}', book.year or '')
    if m:
        year = m.group(0)
    entered = time.strftime('%Y%m%d')
    datafield('100', [('a', entered + 'd' + (year.ljust(4) if year else '    ') + '    ' + ' ' * 23)])
    if book.language:
        datafield('101', [('a', APP_TO_UNIMARC_LANG.get(book.language, 'und'))])
    authors = [a for a in book.authors if a.name]
    subs200 = [('a', book.title), ('e', book.subtitle)]
    if authors:
        subs200.append(('f', authors[0].name))
        others = [a.name for a in authors[1:]]
        if others:
            subs200.append(('g', ', '.join(others)))
    datafield('200', subs200, ind1='1')
    if book.edition:
        datafield('205', [('a', book.edition)])
    if book.publisher or year:
        datafield('210', [('c', book.publisher), ('d', year)])
    if book.pages:
        datafield('215', [('a', book.pages)])
    if book.series:
        datafield('225', [('a', book.series)])
    for subject in book.subjects or []:
        datafield('606', [('a', str(subject))])
    if book.ddc:
        datafield('676', [('a', book.ddc)])
    for i, author in enumerate(authors):
        datafield('700' if i == 0 else '701',
                  [('a', author.name), ('4', ROLE_TO_UNIMARC.get(author.role or 'author', '070'))],
                  ind1='1')
    copies = [c for c in book.copies if c.deleted_at is None]
    for copy in copies:
        datafield('995', [
            ('j', copy.inv_no),
            ('f', copy.inv_no),
            ('k', _call_number(book, copy)),
            ('a', copy.location_room),
            ('e', copy.location_room),
            ('5', copy.acquired_at),
            ('u', copy.notes),
        ])
    return {'leader': '', 'fields': fields}
