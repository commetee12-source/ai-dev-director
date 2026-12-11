"""Bounded, explicitly referenced document input for the proposal Builder."""
import re
import zipfile
from pathlib import Path
from xml.etree import ElementTree


_XLSX = '{http://schemas.openxmlformats.org/spreadsheetml/2006/main}'
_XLSX_REL_ID = '{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id'


def _column(ref):
    """'C7' -> 2."""
    n = 0
    for ch in ref:
        if not ch.isalpha():
            break
        n = n * 26 + ord(ch.upper()) - 64
    return n - 1


def _xlsx_text(path, budget):
    """Sheets as tab-separated rows ('## <sheet>' headings), at most `budget` characters: a large sheet keeps its
    first rows and says how much was left out (a real reference, a collection ledger, was refused outright)."""
    with zipfile.ZipFile(path) as archive:
        def load(name):
            info = archive.getinfo(name)
            if info.file_size > 50_000_000:
                raise ValueError('Spreadsheet XML exceeds limit')
            return ElementTree.fromstring(archive.read(info))
        shared = ([''.join(si.itertext()) for si in load('xl/sharedStrings.xml').iter(_XLSX + 'si')]
                  if 'xl/sharedStrings.xml' in archive.namelist() else [])
        targets = {r.get('Id'): r.get('Target', '') for r in load('xl/_rels/workbook.xml.rels')}
        sheets = list(load('xl/workbook.xml').iter(_XLSX + 'sheet'))
        lines, size = [], 0
        for number, sheet in enumerate(sheets):
            target = targets.get(sheet.get(_XLSX_REL_ID), '')
            rows = []
            for row in load(target.lstrip('/') if target.startswith('/') else 'xl/' + target).iter(_XLSX + 'row'):
                cells = {}
                for c in row.iter(_XLSX + 'c'):
                    v, kind = c.find(_XLSX + 'v'), c.get('t')
                    if kind == 'inlineStr':
                        value = ''.join(c.find(_XLSX + 'is').itertext()) if c.find(_XLSX + 'is') is not None else ''
                    elif v is None or v.text is None:
                        continue
                    elif kind == 's':
                        value = shared[int(v.text)]
                    elif kind == 'b':
                        value = 'TRUE' if v.text == '1' else 'FALSE'
                    else:
                        value = v.text
                    cells[_column(c.get('r', 'A'))] = value.replace('\t', ' ').replace('\n', ' ')
                if cells:
                    rows.append(cells)
            width = max((max(r) for r in rows), default=-1) + 1
            heading = f'## {sheet.get("name")}'
            for index, cells in enumerate([None] + rows):
                line = heading if cells is None else '\t'.join(cells.get(i, '') for i in range(width))
                if size + len(line) + 1 > budget - 200:
                    rest = len(rows) - index + (index == 0)
                    later = len(sheets) - number - 1
                    lines.append(f'… (이하 생략: {sheet.get("name")} 시트 {rest}행' + (f', 다른 시트 {later}개' if later else '')
                                 + ' — 전체가 필요하면 코드에서 파일을 직접 읽으세요)')
                    return '\n'.join(lines)
                lines.append(line)
                size += len(line) + 1
        return '\n'.join(lines)


def referenced_documents(order):
    text = '\n'.join([order.goal, order.context or '', *order.acceptance_criteria])
    paths = list(getattr(order, 'reference_paths', []))
    # A drive letter that starts a token (not the 'p' of 'http://', not a URL scheme '://') begins a document path.
    # A path never contains = * ? ' ( ): a sentence such as "E:\proj = a game ... see notes.md" is prose, not one path.
    paths += re.findall(r'(?<![A-Za-z0-9])[A-Za-z]:[/\\](?![/\\])[^\r\n"<>|`=*?\x27()]*?\.(?:docx|md|txt|xlsx)(?=[\s"\x27`)\],;:]|$)', text, re.I)
    documents = {}
    for value in dict.fromkeys(paths):
        path = Path(value)
        try:
            if not path.is_absolute() or path.is_symlink():
                raise ValueError('Reference must be an absolute regular file')
            if path.stat().st_size > 10_000_000:
                raise ValueError('Reference exceeds 10 MB')
            if path.suffix.lower() == '.docx':
                with zipfile.ZipFile(path) as archive:
                    info = archive.getinfo('word/document.xml')
                    if info.file_size > 5_000_000:
                        raise ValueError('Document XML exceeds limit')
                    root = ElementTree.fromstring(archive.read(info))
                ns = {'w': 'http://schemas.openxmlformats.org/wordprocessingml/2006/main'}
                content = '\n'.join(''.join(p.itertext()) for p in root.findall('.//w:p', ns))
            elif path.suffix.lower() == '.xlsx':
                content = _xlsx_text(path, min(100_000, 200_000 - sum(len(v) for v in documents.values())))
            elif path.suffix.lower() in {'.txt', '.md'}:
                content = path.read_text(encoding='utf-8')
            else:
                raise ValueError('Unsupported reference format')
            if len(content) > 100_000 or sum(len(v) for v in documents.values()) + len(content) > 200_000:
                raise ValueError('Reference text exceeds context budget')
            documents[str(path)] = content
        except (OSError, ValueError, KeyError, IndexError, zipfile.BadZipFile, ElementTree.ParseError) as exc:
            raise ValueError(f'REFERENCE_INPUT_UNAVAILABLE: {value}: {exc}') from exc
    return documents
