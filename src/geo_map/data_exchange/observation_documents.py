"""Round-trip visible reports and certificates for the observation schemas.

Documents contain real observation tables, not embedded JSON or hidden attachments.
Only our explicitly versioned layouts are imported; arbitrary reports need review.
"""
from __future__ import annotations

import csv
import io
import json
import re
from collections import defaultdict
from pathlib import Path
from hashlib import sha256
from zipfile import ZIP_DEFLATED, ZipFile, BadZipFile
from xml.etree import ElementTree as ET
from xml.sax.saxutils import escape

MAX_DOCUMENT_BYTES = 32 * 1024 * 1024
MAX_EXPANDED_BYTES = 96 * 1024 * 1024
MAX_ROWS = 100_000
DOCX_MARKER = 'GEO-FIELD-REPORT 1'
PDF_MARKER = 'GEO-LAB-CERTIFICATE 1'
FIELD_TABLES = ('borehole_collars', 'borehole_lithology', 'structural_observations',
                'fault_intersections', 'trenches', 'trench_intervals', 'terrain_observations', 'outcrop_observations', 'surface_contacts')
LAB_TABLES = ('borehole_assays', 'trench_samples', 'surface_geochemistry', 'quality_control')
W = 'http://schemas.openxmlformats.org/wordprocessingml/2006/main'
NS = {'w': W}


def checked_zip(data: bytes) -> ZipFile:
    if len(data) > MAX_DOCUMENT_BYTES:
        raise ValueError('Файл превышает допустимый размер')
    try:
        z = ZipFile(io.BytesIO(data))
        members = z.infolist()
        if (len(members) > 5000 or len({m.filename for m in members}) != len(members)
                or sum(m.file_size for m in members) > MAX_EXPANDED_BYTES
                or any(m.flag_bits & 1 for m in members)):
            z.close()
            raise ValueError('Неподдерживаемый или слишком большой ZIP-контейнер')
        return z
    except BadZipFile as error:
        raise ValueError('Некорректный контейнер Office') from error


def _xml(data):
    if b'<!DOCTYPE' in data.upper() or b'<!ENTITY' in data.upper():
        raise ValueError('Объявления XML не поддерживаются')
    try:
        return ET.fromstring(data)
    except ET.ParseError as error:
        raise ValueError('Некорректный XML документа') from error


def _text(value):
    return '' if value is None else str(value)


def _paragraph(text, *, bold=False, size=18):
    return (f'<w:p><w:r><w:rPr><w:sz w:val="{size}"/>'
            + ('<w:b/>' if bold else '') + '</w:rPr>'
            + f'<w:t xml:space="preserve">{escape(text)}</w:t></w:r></w:p>')


def write_field_report(path, sections, fields, *, title='Полевой отчёт геолога'):
    """Build a standards-compliant DOCX using visible headings and real Word tables."""
    path = Path(path); path.parent.mkdir(parents=True, exist_ok=True)
    body = [_paragraph(title, bold=True, size=32), _paragraph(DOCX_MARKER, size=16),
            _paragraph('Синтетические наблюдения. Коды полей соответствуют шаблонам экспедиции.', size=20)]
    for name, rows in sections.items():
        if name not in FIELD_TABLES:
            raise ValueError('Недопустимый раздел отчёта: '+name)
        body += [_paragraph('TABLE: '+name, bold=True, size=24)]
        header = fields[name]
        width = max(450, 21800//len(header))
        table = ['<w:tbl><w:tblPr><w:tblW w:w="21800" w:type="dxa"/>'
                 '<w:tblBorders><w:top w:val="single" w:sz="4" w:color="B8C3CB"/>'
                 '<w:left w:val="single" w:sz="4" w:color="B8C3CB"/>'
                 '<w:bottom w:val="single" w:sz="4" w:color="B8C3CB"/>'
                 '<w:right w:val="single" w:sz="4" w:color="B8C3CB"/>'
                 '<w:insideH w:val="single" w:sz="4" w:color="B8C3CB"/>'
                 '<w:insideV w:val="single" w:sz="4" w:color="B8C3CB"/></w:tblBorders>'
                 '<w:tblLayout w:type="fixed"/></w:tblPr><w:tblGrid>'+f'<w:gridCol w:w="{width}"/>'*len(header)+'</w:tblGrid>']
        for index, cells in enumerate([header, *([_text(row[f]) for f in header] for row in rows)]):
            table.append('<w:tr>'+('<w:trPr><w:tblHeader/></w:trPr>' if index==0 else ''))
            for cell in cells:
                table.append(f'<w:tc><w:tcPr><w:tcW w:w="{width}" w:type="dxa"/>'
                             +('<w:shd w:fill="DCE7ED"/>' if index==0 else '')+'</w:tcPr>'
                             +_paragraph(cell,bold=index==0,size=15)+'</w:tc>')
            table.append('</w:tr>')
        body += [''.join(table)+'</w:tbl>',_paragraph('')]
    body.append('<w:sectPr><w:pgSz w:w="23811" w:h="16838" w:orient="landscape"/>'
                '<w:pgMar w:top="700" w:right="700" w:bottom="700" w:left="700" w:header="300" w:footer="300" w:gutter="0"/></w:sectPr>')
    document = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'+f'<w:document xmlns:w="{W}"><w:body>{"".join(body)}</w:body></w:document>'
    with ZipFile(path,'w',ZIP_DEFLATED) as z:
        z.writestr('[Content_Types].xml','<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/><Default Extension="xml" ContentType="application/xml"/><Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/></Types>')
        z.writestr('_rels/.rels','<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/></Relationships>')
        z.writestr('word/document.xml',document)


def _field_set(actual, expected, context):
    if len(actual)!=len(expected) or len(set(actual))!=len(actual) or set(actual)!=set(expected):
        raise ValueError(context+': поля не соответствуют шаблону')


def read_field_report(data, fields):
    with checked_zip(data) as z:
        try: root=_xml(z.read('word/document.xml'))
        except KeyError as error: raise ValueError('DOCX: отсутствует основной документ') from error
    body=root.find('w:body',NS)
    if body is None:
        raise ValueError('DOCX: неполный документ')
    def text(node):
        return ''.join(n.text or '' for n in node.iter('{'+W+'}t'))
    marker=False; active=None; tables={}
    for node in body:
        if node.tag=='{'+W+'}p':
            value=text(node).strip()
            if value==DOCX_MARKER:marker=True
            if value.startswith('TABLE: '):
                if active is not None:raise ValueError('DOCX: после заголовка отсутствует таблица')
                active=value[7:].strip()
                if active not in FIELD_TABLES or active in tables:raise ValueError('DOCX: неизвестный или повторяющийся раздел '+active)
        elif node.tag=='{'+W+'}tbl':
            if active is None:raise ValueError('DOCX: таблица без заголовка TABLE')
            rows=[[text(c) for c in row.findall('w:tc',NS)] for row in node.findall('w:tr',NS)]
            if not rows:raise ValueError('DOCX: пустая таблица '+active)
            header=[v.strip() for v in rows[0]];_field_set(header,fields[active],active)
            values=[]
            for index,row in enumerate(rows[1:],2):
                if len(row)!=len(header):raise ValueError(f'DOCX: {active}, строка {index}: неверное число столбцов')
                if any(v.strip() for v in row):values.append(dict(zip(header,row)))
            tables[active]=values;active=None
    if not marker or active is not None or not tables or sum(map(len,tables.values()))>MAX_ROWS:
        raise ValueError('DOCX: не соответствует версии шаблона полевого отчёта или слишком много записей')
    return {'tables':tables,'textValues':True}


def _certificate_font():
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont
    import os
    name='GeoCertificate'
    if name not in pdfmetrics.getRegisteredFontNames():
        paths=[os.environ.get('GEO_PDF_FONT',''),
               '/System/Library/Fonts/Menlo.ttc',
               '/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf',
               '/System/Library/Fonts/Supplemental/Arial Unicode.ttf',
               '/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf',
               'C:/Windows/Fonts/arial.ttf']
        font=next((Path(p) for p in paths if p and Path(p).is_file()),None)
        if font is None:
            raise ValueError('Для PDF нужен шрифт Unicode. Укажите GEO_PDF_FONT (путь к TTF).')
        pdfmetrics.registerFont(TTFont(name,str(font)))
    return name


def _line(values):
    # Visible pipe-separated fields, CSV quoting for separators and quotes.
    # Escaped line breaks/backslashes are reversible, and do not add hidden data.
    escaped=[_text(v).replace('\\','\\\\').replace('\r','\\r').replace('\n','\\n') for v in values]
    out=io.StringIO();csv.writer(out,delimiter='|',lineterminator='').writerow(escaped)
    return out.getvalue()


def _decode_line(line):
    try:values=next(csv.reader([line],delimiter='|',strict=True))
    except (csv.Error,StopIteration) as error:raise ValueError('PDF: неверное экранирование строки') from error
    def unescape(value):
        return re.sub(r'\\([\\rn])',lambda m:{'\\':'\\','r':'\r','n':'\n'}[m.group(1)],value)
    return [unescape(v) for v in values]


def _cell_token(value):
    return (_text(value).replace('\\','\\\\').replace('|','\\p')
            .replace('\r','\\r').replace('\n','\\n'))


def _read_aligned_line(line):
    def unescape(value):
        return re.sub(r'\\([\\prn])',lambda m:{'\\':'\\','p':'|','r':'\r','n':'\n'}[m.group(1)],value)
    return [unescape(v.strip()) for v in line.split('|')]


def write_laboratory_certificate(path, sections, fields, *, title='Лабораторное заключение'):
    from reportlab.pdfgen.canvas import Canvas
    from reportlab.pdfbase import pdfmetrics
    path=Path(path);path.parent.mkdir(parents=True,exist_ok=True)
    font=_certificate_font();size=8
    records=[];space=pdfmetrics.stringWidth(' ',font,size)
    glyphs=pdfmetrics.getFont(font).face.charWidths
    for name,rows in sections.items():
        if name not in LAB_TABLES:raise ValueError('Недопустимый раздел PDF: '+name)
        header=fields[name]
        values=[['FIELDS',*header], *[ ['ROW',*[_cell_token(r[f]) for f in header]] for r in rows]]
        if any(ord(ch) not in glyphs for row in values for value in row for ch in value):
            raise ValueError('PDF: выбранный шрифт не содержит все символы наблюдений; укажите GEO_PDF_FONT')
        widths=[max(pdfmetrics.stringWidth(row[i],font,size) for row in values) for i in range(len(values[0]))]
        def line(row):
            return ' | '.join(v+' '*max(0,round((w-pdfmetrics.stringWidth(v,font,size))/space)) for v,w in zip(row[:-1],widths[:-1]))+' | '+row[-1]
        lines=[line(row) for row in values]
        records.append((name,lines[0],lines[1:]))
    height=842; width=842
    page_widths=[max(842,48+max(pdfmetrics.stringWidth(line,font,size) for line in [header,*rows]))
                 for _,header,rows in records]
    if any(w>3600 for w in page_widths):raise ValueError('PDF: строка слишком длинна для шаблона')
    canvas=Canvas(str(path),pagesize=(width,height),pageCompression=1)
    canvas.setTitle(title)
    page=0
    def start(name,header):
        nonlocal page
        page+=1
        canvas.setFillColorRGB(.1,.19,.24);canvas.setFont(font,17);canvas.drawString(24,height-28,title)
        canvas.setFont(font,10);canvas.drawString(24,height-46,PDF_MARKER+'   |   '+str(page))
        canvas.setFont(font,size);canvas.drawString(24,height-65,'TABLE|'+name)
        canvas.setFillColorRGB(.84,.90,.93);canvas.rect(20,height-84,width-40,15,fill=1,stroke=0)
        canvas.setFillColorRGB(.1,.19,.24);canvas.drawString(24,height-79,header)
        return height-96
    for (name,header,rows),width in zip(records,page_widths):
        canvas.setPageSize((width,height))
        y=start(name,header)
        for index,line in enumerate(rows):
            if y<30:canvas.showPage();y=start(name,header)
            if index%2==0:
                canvas.setFillColorRGB(.95,.97,.98);canvas.rect(20,y-3,width-40,11,fill=1,stroke=0)
            canvas.setFillColorRGB(0,0,0);canvas.drawString(24,y,line);y-=11
        canvas.showPage()
    canvas.save()


def read_laboratory_certificate(data, fields):
    from pypdf import PdfReader
    if not data.startswith(b'%PDF-') or len(data)>MAX_DOCUMENT_BYTES:
        raise ValueError('PDF: неверный формат или слишком большой файл')
    try:
        reader=PdfReader(io.BytesIO(data),strict=True)
        if reader.is_encrypted or len(reader.pages)>2000:raise ValueError('PDF: зашифрованный или слишком большой документ')
        tables={};count=0
        for page in reader.pages:
            text=page.extract_text() or ''
            lines=text.splitlines()
            if not any(l.startswith(PDF_MARKER) for l in lines):
                raise ValueError('PDF: ожидается текстовый сертификат по шаблону, сканы не поддерживаются')
            active=None;header=None
            for line in lines:
                if line.startswith('TABLE|'):
                    active=line.split('|',1)[1].strip()
                    if active not in LAB_TABLES:raise ValueError('PDF: неизвестный раздел '+active)
                    tables.setdefault(active,[]);header=None
                elif line.partition('|')[0].strip()=='FIELDS':
                    if active is None:raise ValueError('PDF: заголовок без таблицы')
                    decoder=_decode_line if line.startswith('FIELDS|') else _read_aligned_line
                    header=[v.strip() for v in decoder(line)[1:]]
                    _field_set(header,fields[active],active)
                elif line.partition('|')[0].strip()=='ROW':
                    if active is None or header is None:raise ValueError('PDF: запись без заголовка')
                    decoder=_decode_line if line.startswith('ROW|') else _read_aligned_line
                    values=decoder(line)[1:]
                    if len(values)!=len(header):raise ValueError('PDF: неверное число полей в '+active)
                    tables[active].append(dict(zip(header,values)));count+=1
                    if count>MAX_ROWS:raise ValueError('PDF: слишком много записей')
                elif active is not None and line.strip():
                    raise ValueError('PDF: посторонняя строка внутри таблицы')
            if active is None or header is None:raise ValueError('PDF: отсутствует таблица на странице')
        if not tables:raise ValueError('PDF: отсутствуют таблицы')
        return {'tables':tables,'textValues':True}
    except ValueError:raise
    except Exception as error:raise ValueError('PDF: не удалось прочитать текст сертификата') from error


def _safe_component(value):
    # Generated output names, never paths supplied by the user.
    value=str(value);slug=re.sub(r'[^A-Za-z0-9_-]','_',value)[:64]
    return slug if slug==value else slug+'-'+sha256(value.encode()).hexdigest()[:10]


def export_observation_documents(bundle, directory):
    """Write actual reports and certificates, separated by measured object."""
    directory=Path(directory);directory.mkdir(parents=True,exist_ok=True)
    tables,fields=bundle['tables'],bundle['table_fields'];manifest=[]
    def write(kind,identifier,sections):
        sections={name:rows for name,rows in sections.items() if rows}
        if not sections:return
        word=kind=='field_reports';ext='docx' if word else 'pdf'
        path=directory/kind/(_safe_component(identifier)+'.'+ext)
        writer=write_field_report if word else write_laboratory_certificate
        writer(path,sections,fields,title=('Полевой отчёт · ' if word else 'Лабораторное заключение · ')+identifier)
        manifest.append({'file':str(path.relative_to(directory)),'format':ext,
                         'object_id':identifier,'tables':{n:len(r) for n,r in sections.items()}})
    for hole in tables.get('borehole_collars',[]):
        hid=hole['hole_id'];section={n:[r for r in tables.get(n,[]) if r.get('hole_id')==hid]
                    for n in ('borehole_collars','borehole_lithology','structural_observations','fault_intersections')}
        write('field_reports',hid,section)
        write('lab_certificates',hid,{n:[r for r in tables.get(n,[]) if r.get('hole_id')==hid]
                                     for n in ('borehole_assays','quality_control')})
    for trench in tables.get('trenches',[]):
        tid=trench['trench_id'];write('field_reports',tid,{n:[r for r in tables.get(n,[]) if r.get('trench_id')==tid]
                                            for n in ('trenches','trench_intervals')})
        write('lab_certificates',tid,{n:[r for r in tables.get(n,[]) if r.get('trench_id')==tid]
                                     for n in ('trench_samples','quality_control')})
    write('field_reports','surface',{n:tables.get(n,[]) for n in ('terrain_observations','outcrop_observations','surface_contacts') if n in tables})
    write('lab_certificates','surface',{'surface_geochemistry':tables.get('surface_geochemistry',[]),
                                        'quality_control':[r for r in tables.get('quality_control',[]) if r.get('sample_source')=='surface']})
    write('lab_certificates','laboratory_controls',{'quality_control':[
        r for r in tables.get('quality_control',[]) if not r.get('hole_id') and not r.get('trench_id') and r.get('sample_source')!='surface']})
    (directory/'index.json').write_text(json.dumps({'data_kind':'observation_documents','campaign_id':bundle['campaign']['campaign_id'],
                                                       'documents':manifest},ensure_ascii=False,indent=2),encoding='utf-8')
    return manifest
