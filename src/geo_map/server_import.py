"""Canonical server-side import. No client validation results are trusted."""
from __future__ import annotations

import io
import json
import subprocess
import shutil
from datetime import date, datetime
from hashlib import sha256
from pathlib import Path

from .observation_documents import (MAX_DOCUMENT_BYTES, MAX_ROWS, checked_zip,
    _field_set, read_field_report, read_laboratory_certificate)

WORKER = Path(__file__).with_name('import_worker.cjs')
FORMATS = {'csv','json','geojson','xlsx','docx','pdf'}
ALIASES = {'Collars':'borehole_collars','Lithology':'borehole_lithology','Assays':'borehole_assays',
           'Properties':'downhole_properties','Structures':'structural_observations','QAQC':'quality_control',
           'Trenches':'trenches','Intervals':'trench_intervals','Samples':'trench_samples'}
DATE_FIELDS={'survey_date','sample_date','logged_date','start_date','end_date'}


def read_workbook(data, fields, allowed_tables):
    from openpyxl import load_workbook
    from openpyxl.utils.datetime import from_excel
    # Enforce size before parsing and never process macros, links or formulas.
    with checked_zip(data) as z:
        for name in z.namelist():
            if name.endswith('.xml') and name.startswith('xl/'):
                text=z.read(name)
                if b'<!DOCTYPE' in text.upper() or b'<!ENTITY' in text.upper():
                    raise ValueError('XLSX: недопустимые объявления XML')
    try:
        book=load_workbook(io.BytesIO(data),read_only=True,data_only=False,keep_links=False)
    except Exception as error:raise ValueError('XLSX: не удалось открыть книгу') from error
    try:
        tables={};count=0
        for sheet in book.worksheets:
            table=sheet.title if sheet.title in fields else ALIASES.get(sheet.title)
            if table is None:
                if sheet.title in {'Instructions','RockCodes','Analytes','Codebook'}:continue
                raise ValueError('XLSX: неизвестный лист '+sheet.title)
            if sheet.max_column and sheet.max_column>256:raise ValueError('XLSX: слишком много столбцов')
            if sheet.max_row and sheet.max_row>MAX_ROWS+1:raise ValueError('XLSX: слишком много строк')
            header=None;rows=[]
            for row in sheet.iter_rows():
                if any(cell.data_type in {'f','e'} for cell in row if cell.value is not None):
                    raise ValueError('XLSX: формулы и ошибочные ячейки не допускаются')
                values=[cell.value for cell in row]
                while values and values[-1] is None:values.pop()
                if not values or all(v is None or v=='' for v in values):continue
                if header is None:
                    header=[str(v).strip() if v is not None else '' for v in values]
                    continue
                if len(values)>len(header):raise ValueError('XLSX: лишние столбцы в '+sheet.title)
                values+=['']*(len(header)-len(values))
                record={}
                for field,value in zip(header,values):
                    if field in DATE_FIELDS:
                        if isinstance(value,(datetime,date)):value=value.isoformat()[:10]
                        elif isinstance(value,(int,float)) and not isinstance(value,bool):
                            try:
                                converted=from_excel(value,book.epoch)
                                if not isinstance(converted,(date,datetime)):raise ValueError()
                                value=converted.isoformat()[:10]
                            except Exception as error:raise ValueError('XLSX: некорректная дата') from error
                    record[field]=str(value) if isinstance(value,(int,float)) and not isinstance(value,bool) else value
                rows.append(record);count+=1
                if count>MAX_ROWS:raise ValueError('XLSX: слишком много записей')
            if header is None or (not rows and table not in allowed_tables):continue
            _field_set(header,fields[table],sheet.title)
            if table in tables:raise ValueError('XLSX: повторяющийся лист '+table)
            tables[table]=rows
        return {'tables':tables,'textValues':True}
    finally:book.close()


def import_observation_file(bundle, filename, data, *, selected_table, allowed_tables,
                            rock_reference, source_kind=''):
    """Parse file bytes, validate all normalized rows atomically, return a new bundle."""
    if (not isinstance(filename,str) or not filename or len(filename)>255 or '/' in filename
            or '\\' in filename or any(ord(c)<32 for c in filename)):
        raise ValueError('Недопустимое имя файла')
    if not isinstance(data,bytes) or not 0<len(data)<=MAX_DOCUMENT_BYTES:
        raise ValueError('Файл пуст или превышает 32 МБ')
    ext=Path(filename).suffix.lower().lstrip('.')
    if ext not in FORMATS:raise ValueError('Неподдерживаемый формат файла')
    if selected_table not in bundle['table_fields'] or not set(allowed_tables)<=set(bundle['table_fields']):
        raise ValueError('Неизвестный раздел наблюдений')
    if source_kind not in ('','vertical_boreholes','inclined_boreholes'):
        raise ValueError('Неизвестный тип источника')
    request={'bundle':bundle,'filename':filename,'selectedTable':selected_table,
             'allowedTables':list(allowed_tables),'rockReference':rock_reference,
             'sourceKind':source_kind,'fileSha256':sha256(data).hexdigest(),'format':ext}
    if ext=='xlsx':request['payload']=read_workbook(data,bundle['table_fields'],allowed_tables)
    elif ext=='docx':request['payload']=read_field_report(data,bundle['table_fields'])
    elif ext=='pdf':request['payload']=read_laboratory_certificate(data,bundle['table_fields'])
    else:
        try:request['text']=data.decode('utf-8-sig')
        except UnicodeDecodeError as error:raise ValueError('Используйте кодировку UTF-8') from error
    if 'payload' in request and sum(map(len,request['payload']['tables'].values()))>MAX_ROWS:
        raise ValueError('Слишком много записей в файле')
    node=shutil.which('node')
    if not node:raise ValueError('Для серверного импорта требуется Node.js в PATH')
    try:
        response=subprocess.run([node,str(WORKER)],input=json.dumps(request,ensure_ascii=False,allow_nan=False),
                                text=True,capture_output=True,timeout=120,check=True)
        result=json.loads(response.stdout)
    except (subprocess.SubprocessError,json.JSONDecodeError) as error:
        raise ValueError('Сервер не смог выполнить проверку наблюдений') from error
    if not result.get('ok'):raise ValueError(result.get('error','Некорректный файл'))
    return result['bundle'],result['result']
