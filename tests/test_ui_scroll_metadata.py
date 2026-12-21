import json
import unittest
import test_ui_s1 as h
import test_ui_expansion_proof as proof
from workbench.ui_journal import Journal, rebuild


class ScrollMetadataTests(unittest.TestCase):
    setUp=h.S1Tests.setUp
    run_cli=h.S1Tests.run_cli
    receipts=h.S1Tests.receipts
    interrupt=proof.ExpansionProofTests.interrupt

    def graph(self):
        g=h.graph({'H':['A'],'A':[],'B':[]})
        g['pages']['A'].update(same_page_scroll=False,views=[{'controls':[]},{'controls':[h.edge('B')]}])
        return g

    def prefix(self, forged, failure=True):
        folder,_=self.interrupt(self.graph(),lambda k,d:k=='coverage' and d.get('reason')=='navigation_reached')
        rows=[json.loads(s) for s in (folder/'journal.jsonl').read_text().splitlines()]
        cut=next(i for i,r in enumerate(rows) if r['kind']=='coverage' and r['data'].get('reason')=='navigation_reached')
        self.assertEqual(cut+1,11)
        out=self.folder/'suffix';out.mkdir();j=Journal(out)
        for r in rows:
            if r['kind'] in {'error','business_finish','finish'}:continue
            j.append(r['kind'],**r['data'])
        if failure:j.append('coverage',status='failed',reason='prefix_failure')
        j.close()
        count=len((out/'journal.jsonl').read_text().splitlines())
        tail=[]
        if forged:tail.append(('coverage',{**rows[cut]['data'],'reason':'expansion_completed'}))
        tail.append(('finish',{'complete':True}))
        with (out/'journal.jsonl').open('a') as stream:
            for n,(kind,data) in enumerate(tail,count+1):
                stream.write(json.dumps(dict(event_seq=n,kind=kind,data=data))+'\n')
        report=rebuild(out/'journal.jsonl')
        self.assertEqual(report['exit_code'],2);self.assertEqual(report['failures'],int(failure))
        self.assertTrue(any(c.get('page')=='A' and c.get('reason')=='scroll_unconfirmed' for c in report['frontier']))
        if forged:self.assertIn({'reason':'journal_damaged'},report['errors'])
        self.assertFalse(any(r['op']=='scroll' for r in self.receipts(folder)))

    def test_navigation_prefix_retains_unconfirmed_scroll(self):self.prefix(False)
    def test_premature_completion_cannot_remove_unconfirmed_scroll(self):self.prefix(True)
    def test_original_prefix_forged_finish_never_becomes_zero(self):self.prefix(True,False)

    def test_depth_boundary_excludes_without_scroll(self):
        for depth in (2,4):
            g=self.graph()
            if depth==4:
                chain=h.graph({'H':['L'],'L':['M'],'M':['A'],'A':[],'B':[]})
                chain['pages']['A']=g['pages']['A'];g=chain
            folder,report=self.run_cli(g,['--max-depth',str(depth)])
            self.assertFalse(any(r['op']=='scroll' for r in self.receipts(folder)))
            self.assertTrue(any(c.get('page')=='A' and c.get('reason')=='excluded_by_depth' for c in report['excluded_by_depth']))

    def test_healthy_pages_keep_matching_metadata(self):
        folder,report=self.run_cli(h.graph({'H':['A'],'A':['B'],'B':[]}))
        rows=[json.loads(s) for s in (folder/'journal.jsonl').read_text().splitlines()]
        for event in (r['data'] for r in rows if r['kind']=='page'):
            page=next(p for p in report['pages'] if p['id']==event['id'])
            for field in ('identity_version','signature','inventory','pending_viewports','path','min_depth'):
                self.assertEqual(page.get(field),event[field],(event['id'],field))

    def test_page_metadata_conflict_keeps_valid_prefix(self):
        folder,_=self.run_cli(h.graph({'H':['A'],'A':[]}))
        rows=[json.loads(s) for s in (folder/'journal.jsonl').read_text().splitlines()]
        page=next(r['data'] for r in rows if r['kind']=='page' and r['data']['id']=='A')
        for field,value in [('identity_version','wrong'),('signature','0'*64),('inventory',[h.edge('X')]),('pending_viewports',[9]),('missing_inventory',None)]:
            out=self.folder/field;out.mkdir();j=Journal(out)
            for r in rows[:-1]:j.append(r['kind'],**r['data'])
            j.append('coverage',status='failed',reason='prefix_failure')
            changed={**page,field:value}
            if field=='missing_inventory':changed=dict(page);changed.pop('inventory')
            j.append('page',**changed);j.append('finish',complete=True);j.close()
            report=rebuild(out/'journal.jsonl')
            self.assertEqual(report['exit_code'],2);self.assertEqual(report['failures'],1)
            self.assertIn({'reason':'journal_damaged'},report['errors'])
            actual=next(p for p in report['pages'] if p['id']=='A')
            self.assertEqual(actual['signature'],page['signature'])

    def test_revisit_keeps_first_path_and_metadata_with_minimum_depth(self):
        g=h.graph({'H':['L','P'],'L':['P'],'P':[]})
        folder,report=self.run_cli(g)
        rows=[json.loads(s) for s in (folder/'journal.jsonl').read_text().splitlines()]
        first=next(r['data'] for r in rows if r['kind']=='page' and r['data']['id']=='P')
        page=next(p for p in report['pages'] if p['id']=='P')
        self.assertEqual(page['path'],['H','L','P']);self.assertEqual(page['min_depth'],2)
        for field in ('identity_version','signature','inventory','pending_viewports'):
            self.assertEqual(page[field],first[field])
