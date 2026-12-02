"""Roundtrip of the six original file formats through the authoritative validator."""
import csv
import io
import json
import tempfile
import unittest
from copy import deepcopy
from pathlib import Path

from test_observations import campaign_config, small_map
from geo_map.observations.observations import generate_observations, generate_preliminary_observations
from geo_map.web.viewer import _manual_observation_bundle
from geo_map.data_exchange.server_import import import_observation_file
from geo_map.data_exchange.observation_documents import (export_observation_documents,write_field_report,
    write_laboratory_certificate,read_field_report,read_laboratory_certificate)


class ServerImportTests(unittest.TestCase):
    def setUp(self):
        self.truth=small_map();self.config=campaign_config()
        self.config['terrain_survey']={'enabled':True,'point_count':2}
        self.config['quality_control']={'enabled':True,'duplicate_every':2,'blank_every':2,'standard_every':2,
            'duplicate_tolerance_percent':20,'blank_detection_limit_multiple':2,'standard_tolerance_percent':10,
            'standard_detection_limit_multiple':5}
        self.bundle=generate_observations(self.truth,self.config,seed=17)
        self.empty=_manual_observation_bundle(self.truth,self.config)
        self.fields=self.bundle['table_fields']
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup);self.root=Path(self.temp.name)

    def import_file(self,bundle,name,data,table,allowed=None):
        return import_observation_file(bundle,name,data,selected_table=table,
             allowed_tables=allowed or list(self.fields),rock_reference=self.truth['rocks'])

    def test_docx_pdf_generated_documents_roundtrip(self):
        manifest=export_observation_documents(self.bundle,self.root)
        self.assertTrue(manifest)
        state=self.empty
        for kind in ('docx','pdf'):
            for doc in manifest:
                if doc['format']!=kind:continue
                p=self.root/doc['file']
                original=deepcopy(state)
                state,result=self.import_file(state,p.name,p.read_bytes(),next(iter(doc['tables'])))
                self.assertEqual(result['added'],sum(doc['tables'].values()))
                self.assertEqual(original['campaign'],state['campaign'])
                self.assertEqual(state['import_log'][-1]['format'],kind)
                self.assertEqual(len(state['import_log'][-1]['sha256']),64)
                again,result=self.import_file(state,p.name,p.read_bytes(),next(iter(doc['tables'])))
                self.assertEqual(result['duplicates'],sum(doc['tables'].values()))
                self.assertEqual(again,state)
        for doc in manifest:
            for table in doc['tables']:
                self.assertCountEqual(state['tables'][table], self.bundle['tables'][table])

    def test_csv_json_geojson_xlsx(self):
        table='terrain_observations';row=self.bundle['tables'][table][0]
        buf=io.StringIO();w=csv.DictWriter(buf,fieldnames=self.fields[table]);w.writeheader();w.writerow(row)
        state,r=self.import_file(self.empty,'terrain.csv',buf.getvalue().encode(),table)
        self.assertEqual(r['added'],1)
        for name,data in [('terrain.json',json.dumps([row]).encode()),
                          ('terrain.geojson',json.dumps({**self.bundle['geojson'][table],
                           'features':[self.bundle['geojson'][table]['features'][0]]}).encode())]:
            updated,r=self.import_file(state,name,data,table)
            self.assertEqual(r['duplicates'],1);self.assertEqual(updated,state)
        from openpyxl import Workbook
        wb=Workbook();ws=wb.active;ws.title=table
        ws.append(self.fields[table]);ws.append([row[x] for x in self.fields[table]])
        f=io.BytesIO();wb.save(f)
        updated,r=self.import_file(state,'terrain.xlsx',f.getvalue(),table)
        self.assertEqual(r['duplicates'],1);self.assertEqual(updated,state)
        ws.cell(2,1,'=1+1');f=io.BytesIO();wb.save(f)
        with self.assertRaisesRegex(ValueError,'формулы'):
            self.import_file(state,'formula.xlsx',f.getvalue(),table)

    def test_wrong_campaign_duplicates_and_atomicity(self):
        table='terrain_observations';row=self.bundle['tables'][table][0]
        before=deepcopy(self.empty)
        bad={**self.bundle['tables'][table][1],'campaign_id':'WRONG'}
        with self.assertRaises(ValueError):
            self.import_file(self.empty,'bad.json',json.dumps([row,bad]).encode(),table)
        self.assertEqual(self.empty,before)
        state,_=self.import_file(self.empty,'good.json',json.dumps([row]).encode(),table)
        with self.assertRaisesRegex(ValueError,'Конфликт дубликата'):
            self.import_file(state,'duplicate.json',json.dumps([{**row,'surface_elevation_m':9}]).encode(),table)
        self.assertEqual(state['tables'][table],[row])

    def test_pdf_rejects_wrong_unit_and_missing_parent_without_mutation(self):
        row=deepcopy(self.bundle['tables']['borehole_assays'][0]);file=self.root/'lab.pdf'
        row['unit']='fake'
        write_laboratory_certificate(file,{'borehole_assays':[row]},self.fields)
        with self.assertRaises(ValueError):self.import_file(self.bundle,file.name,file.read_bytes(),'borehole_assays')
        row=deepcopy(self.bundle['tables']['borehole_assays'][0])
        write_laboratory_certificate(file,{'borehole_assays':[row]},self.fields)
        with self.assertRaisesRegex(ValueError,'Неизвестная скважина'):
            self.import_file(self.empty,file.name,file.read_bytes(),'borehole_assays')
        self.assertEqual(self.empty['tables']['borehole_assays'],[])
        with self.assertRaises(ValueError):self.import_file(self.empty,'wrong.pdf',b'plain document','borehole_assays')

    def test_document_headers_and_scope_checked(self):
        row=self.bundle['tables']['borehole_collars'][0];path=self.root/'well.docx'
        fields=deepcopy(self.fields);fields['borehole_collars']=fields['borehole_collars'][:-1]
        write_field_report(path,{'borehole_collars':[row]},fields)
        with self.assertRaisesRegex(ValueError,'шаблону'):
            self.import_file(self.empty,path.name,path.read_bytes(),'borehole_collars')
        write_field_report(path,{'borehole_collars':[row]},self.fields)
        with self.assertRaises(ValueError):
            self.import_file(self.empty,path.name,path.read_bytes(),'terrain_observations',['terrain_observations'])



class ServerWorkspaceImportTests(unittest.TestCase):
    def test_server_persists_and_rejects_without_recalculating(self):
        from unittest.mock import patch
        from urllib.parse import urlencode
        from geo_map.web.workspace_server import serve_workspace
        from geo_map.observations.observations import (save_observations,save_preliminary_observations,PRELIMINARY_TABLES)
        truth=small_map();config=campaign_config();config['terrain_survey']={'enabled':True,'point_count':2}
        test=self;calls=[]
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);out=root/'map';out.mkdir()
            def collect():
                calls.append('preliminary')
                bundle=generate_preliminary_observations(truth,config,seed=17)
                save_preliminary_observations(bundle,out/'observations')
                return bundle
            def expedition(tables):
                calls.append('expedition')
                bundle=generate_observations(truth,config,seed=17,preliminary_tables=tables)
                save_observations(bundle,out/'observations')
                export_observation_documents(bundle,out/'observations/documents')
                return bundle
            def recognize(bundle):
                calls.append('recognition')
                test.assertFalse(bundle.get('recognition_stale',False))
                return {'reconstructed_map':{'hole_count':len(bundle['tables']['borehole_collars'])}}
            def viewer(_data,path,**kwargs):
                path.write_text(json.dumps(kwargs,ensure_ascii=False));return path

            class FakeServer:
                def __init__(self,_address,handler):
                    self.handler=handler;self.server_port=9999
                def __enter__(self):return self
                def __exit__(self,*args):pass
                def request(self,method,path,body=b''):
                    h=object.__new__(self.handler);h.path=path
                    h.headers={'Content-Length':str(len(body))}
                    h.rfile=io.BytesIO(body);result=[]
                    h.wfile=io.BytesIO()
                    h.send_bytes=lambda *args:result.append(args)
                    h.send_error=lambda code:result.append((code,))
                    h.send_response=lambda status:result.append((status,))
                    h.send_header=lambda *args:None
                    h.end_headers=lambda:None
                    getattr(h,'do_'+method)()
                    if method=='GET' and path=='/':return result[0][0],h.wfile.getvalue()
                    return result[0]
                def serve_forever(self):
                    initial=json.loads(self.request('GET','/')[1]);endpoint=initial['import_endpoint']
                    pre=generate_preliminary_observations(truth,config,seed=17)
                    row={**pre['tables']['terrain_observations'][0],'observation_id':'MANUAL'}
                    doc=root/'pre.docx';write_field_report(doc,{'terrain_observations':[row]},pre['table_fields'])
                    def url(scope,table,name):
                        return endpoint+'?'+urlencode({'scope':scope,'filename':name,'table':table,'allowed':table})
                    status,body,_=self.request('POST',url('preliminary','terrain_observations',doc.name),doc.read_bytes())
                    test.assertEqual(status,200);test.assertEqual(json.loads(body)['result']['added'],1)
                    stored=out/'observations/observations.json'
                    state=json.loads(stored.read_text())
                    test.assertEqual(state['tables']['terrain_observations'],[row])
                    test.assertEqual(calls,[])
                    bad={**row,'campaign_id':'OTHER'}
                    test.assertEqual(self.request('POST',url('preliminary','terrain_observations','wrong.json'),json.dumps([bad]).encode())[0],400)
                    test.assertEqual(json.loads(stored.read_text()),state)
                    # A client cannot bypass the canonical import by posting extra rows.
                    forged={name:list(state['tables'][name]) for name in PRELIMINARY_TABLES}
                    forged['terrain_observations'].append({**row,'observation_id':'FORGED'})
                    test.assertEqual(self.request('POST',initial['expedition_endpoint'],json.dumps(forged).encode())[0],400)
                    test.assertEqual(calls,[])
                    test.assertEqual(self.request('POST',initial['expedition_endpoint'])[0],200)
                    test.assertEqual(calls,['expedition'])
                    test.assertFalse((out/'recognition.json').exists())
                    completed=json.loads(stored.read_text());test.assertEqual(len(completed['import_log']),1)
                    recognition_url=initial['recognition_endpoint']
                    test.assertEqual(self.request('POST',recognition_url)[0],200)
                    test.assertEqual(calls,['expedition','recognition'])
                    test.assertEqual(json.loads((out/'reconstructed_map.json').read_text())['hole_count'],
                                     len(completed['tables']['borehole_collars']))
                    hole={**completed['tables']['borehole_collars'][0],'hole_id':'MANUAL-WELL'}
                    doc=root/'well.docx';write_field_report(doc,{'borehole_collars':[hole]},completed['table_fields'])
                    result=self.request('POST',url('field','borehole_collars',doc.name),doc.read_bytes())
                    test.assertEqual(result[0],200)
                    new=json.loads(stored.read_text());test.assertTrue(new['recognition_stale'])
                    test.assertIn(hole,new['tables']['borehole_collars'])
                    test.assertEqual(calls,['expedition','recognition'])
                    test.assertTrue((out/'observations/documents/index.json').exists())
                    page=json.loads(self.request('GET','/')[1]);test.assertIsNone(page.get('recognition'))
                    test.assertEqual(page['observations'],new)
                    test.assertEqual(self.request('POST',recognition_url)[0],200)
                    test.assertEqual(calls,['expedition','recognition','recognition'])
                    updated=json.loads(stored.read_text());test.assertFalse(updated.get('recognition_stale',False))
                    test.assertEqual(json.loads((out/'reconstructed_map.json').read_text())['hole_count'],
                                     len(updated['tables']['borehole_collars']))
                    page=json.loads(self.request('GET','/')[1]);test.assertIsNotNone(page['recognition'])
            with (patch('geo_map.web.workspace_server.ThreadingHTTPServer',FakeServer),
                  patch('geo_map.web.workspace_server.build_viewer',side_effect=viewer)):
                serve_workspace(truth,config,17,collect,expedition,recognize,open_browser=False,output_directory=out)


if __name__=='__main__':unittest.main()
