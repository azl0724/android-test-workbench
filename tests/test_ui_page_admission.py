import copy
import json
import subprocess
import sys
import unittest
import test_ui_s1 as h
from workbench.ui_journal import Journal, rebuild


class PageAdmissionTests(unittest.TestCase):
    setUp=h.S1Tests.setUp
    run_cli=h.S1Tests.run_cli
    receipts=h.S1Tests.receipts

    def suffix(self, prefix, tail):
        folder=self.folder/('suffix-'+str(len(list(self.folder.glob('suffix-*')))))
        folder.mkdir();j=Journal(folder)
        for row in prefix:j.append(row['kind'],**row['data'])
        j.close();checkpoint=(folder/'checkpoint.json').read_bytes()
        with (folder/'journal.jsonl').open('a') as stream:
            for n,(kind,data) in enumerate(tail,len(prefix)+1):
                stream.write(json.dumps(dict(event_seq=n,kind=kind,data=data))+'\n')
        expected=rebuild(folder/'journal.jsonl')
        command=[sys.executable,'-m','workbench','rebuild-ui','--journal',str(folder/'journal.jsonl'),
                 '--output',str(folder/'rebuilt')]
        result=subprocess.run(command,capture_output=True,text=True,timeout=10)
        self.assertEqual(result.returncode,expected['exit_code'],result.stderr)
        self.assertEqual(json.loads((folder/'rebuilt/ui-run.json').read_text()),expected)
        self.assertEqual(checkpoint,(folder/'checkpoint.json').read_bytes())
        return expected

    def test_actual_denied_home_cannot_become_page_via_sparse_suffix(self):
        graph=h.graph({'H':[]});graph['pages']['H']['foreign']=True
        folder,original=self.run_cli(graph,expected=2)
        self.assertEqual(original['pages'],[])
        rows=[json.loads(s) for s in (folder/'journal.jsonl').read_text().splitlines()]
        # Retain real worker dispatch and cleanup; omit the original error to
        # exercise the independent page-admission gate, not error precedence.
        prefix=[r for r in rows if r['kind'] not in {'error','business_finish','finish'}]
        result=self.suffix(prefix,[('page',dict(id='H',min_depth=1)),('finish',dict(complete=True))])
        self.assertEqual(result['exit_code'],2);self.assertEqual(result['pages'],[])
        self.assertIn({'reason':'journal_damaged'},result['errors'])
        self.assertFalse(any(r['op']=='tap' for r in self.receipts(folder)))

    def legacy(self):
        observation=dict(allowed=True,page='H',viewport=0,controls=[],views=2,same_page_scroll=True)
        page=dict(id='H',min_depth=1,viewport=0,dispatch_id='1',path=['H'],inventory=[],
                  identity_version='legacy',signature='original',pending_viewports=[1])
        rows=[dict(kind='start',data=dict(package='fixture.app',limits={'max_depth':4})),
              dict(kind='intent',data=dict(dispatch_id='1',operation='restart',category='observation',source=None,action={})),
              dict(kind='terminal',data=dict(dispatch_id='1',status='completed',observation=observation,
                   receipt=dict(operation='restart',executed=True,source_page='H',source_viewport=0,
                                source_path=['H'],destination_path=['H']))),dict(kind='page',data=page),
              dict(kind='coverage',data=dict(status='failed',reason='prefix_failure'))]
        return rows,page

    def test_legacy_same_dispatch_conflicts_preserve_all_prefix_facts(self):
        rows,page=self.legacy();baseline=self.suffix(rows,[('finish',dict(complete=False))])
        for field,value in [('signature','changed'),('identity_version','changed'),('inventory',[h.edge('X')]),
                            ('pending_viewports',[]),('path',['X','H']),('viewport',1),('min_depth',0)]:
            with self.subTest(field=field):
                result=self.suffix(rows,[('page',{**page,field:value}),('finish',dict(complete=True))])
                self.assertEqual(result['exit_code'],2)
                self.assertIn({'reason':'journal_damaged'},result['errors'])
                for name in ('pages','coverage','frontier','observed_viewports','path_work','failures'):
                    self.assertEqual(result[name],baseline[name],name)

    def test_missing_field_never_creates_or_enriches_coverage(self):
        rows,page=self.legacy()
        for field in page:
            changed=dict(page);changed.pop(field)
            result=self.suffix(rows,[('page',changed),('finish',dict(complete=True))])
            self.assertEqual(result['exit_code'],2)
            self.assertEqual(result['pages'][0]['signature'],'original')
            self.assertEqual(result['failures'],1)

    def test_exact_duplicate_is_idempotent_including_inventory(self):
        rows,page=self.legacy()
        a=self.suffix(rows,[('finish',dict(complete=False))])
        b=self.suffix(rows,[('page',copy.deepcopy(page)),('finish',dict(complete=False))])
        self.assertEqual(a,b)

    def test_matching_atomic_placeholder_enrichment_and_shallow_visit(self):
        folder,result=self.run_cli(h.graph({'H':['L','P'],'L':['P'],'P':[]}))
        page=next(p for p in result['pages'] if p['id']=='P')
        self.assertEqual(page['min_depth'],2);self.assertEqual(page['path'],['H','L','P'])
        self.assertIn('signature',page);self.assertEqual(result['errors'],[])
        rows=[json.loads(s) for s in (folder/'journal.jsonl').read_text().splitlines()]
        first=next(r['data'] for r in rows if r['kind']=='page' and r['data']['id']=='P')
        duplicate=self.suffix(rows[:-1],[('page',first),('finish',dict(complete=True))])
        self.assertEqual(duplicate,result)
