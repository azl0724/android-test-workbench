import json
import signal
import unittest
from unittest.mock import patch
import test_ui_s1 as h
from workbench.cli import parser
from workbench.ui_run import execute_ui
from workbench.ui_journal import Journal, rebuild


class ExpansionProofTests(unittest.TestCase):
    setUp=h.S1Tests.setUp
    run_cli=h.S1Tests.run_cli
    receipts=h.S1Tests.receipts

    def interrupt(self, graph, predicate):
        fixture=self.folder/'fixture.json'; fixture.write_text(json.dumps(graph))
        args=parser().parse_args(['run','--strategy','dfs-v1','--package','com.example.fixture',
            '--ui-fixture',str(fixture),'--output',str(self.folder/'out')])
        append=Journal.append; fired=[]
        def write(j,kind,**data):
            append(j,kind,**data)
            if not fired and predicate(kind,data): fired.append(True);signal.raise_signal(signal.SIGINT)
        with patch.object(Journal,'append',write): code,folder=execute_ui(args)
        self.assertEqual(fired,[True]);self.assertEqual(code,2)
        report=json.loads((folder/'ui-run.json').read_text());self.assertEqual(report,rebuild(folder/'journal.jsonl'))
        return folder,report

    def shallow(self):
        g=h.graph({'H':['L','P'],'L':['P'],'P':['Y'],'Y':['Z'],'Z':[]})
        g['pages']['H']['views'][0]['controls']=[h.edge('L',id='0_l'),h.edge('P',id='1_p')]
        return g

    def test_deep_click_cannot_clear_shallow_work(self):
        folder,report=self.interrupt(self.shallow(),lambda k,d:k=='coverage' and d.get('reason')=='inventory'
                                     and d.get('control')=='y' and d.get('path')==['H','P'])
        rows=[json.loads(s) for s in (folder/'journal.jsonl').read_text().splitlines()]
        deep=next(r['data'] for r in rows if r['kind']=='coverage' and r['data'].get('reason')=='navigation_reached'
                  and r['data'].get('path')==['H','L','P'])
        out=self.folder/'forged';out.mkdir();j=Journal(out)
        for r in rows[:-1]:j.append(r['kind'],**r['data'])
        j.append('coverage',status='failed',reason='prior_failure')
        # Preserve a genuine checkpoint, then append only an altered suffix.
        j.close();cp=(out/'checkpoint.json').read_bytes()
        rows=[json.loads(s) for s in (out/'journal.jsonl').read_text().splitlines()]
        with (out/'journal.jsonl').open('a') as stream:
            stream.write(json.dumps(dict(event_seq=len(rows)+1,kind='coverage',data={**deep,'path':['H','P'],'depth':2}))+'\n')
            stream.write(json.dumps(dict(event_seq=len(rows)+2,kind='finish',data={'complete':True}))+'\n')
        self.assertEqual(cp,(out/'checkpoint.json').read_bytes())
        result=rebuild(out/'journal.jsonl')
        self.assertEqual(result['failures'],1);self.assertEqual(result['exit_code'],2)
        self.assertIn({'reason':'journal_damaged'},result['errors'])
        self.assertTrue(any(r.get('control')=='y' and r.get('path')==['H','P'] for r in result['frontier']))

    def test_shallow_positive_reexecutes_y_and_reaches_z(self):
        folder,report=self.run_cli(self.shallow())
        self.assertEqual(sum(r['op']=='tap' and r.get('edge')=='y' for r in self.receipts(folder)),2)
        self.assertEqual(sum(r['op']=='tap' and r.get('edge')=='z' for r in self.receipts(folder)),1)
        self.assertIn('Z',[p['id'] for p in report['pages']])

    def test_navigation_before_child_inventory_retains_route_work(self):
        folder, report = self.interrupt(h.graph({'H':['A'], 'A':[]}),
            lambda k,d:k=='coverage' and d.get('reason')=='navigation_reached')
        self.assertTrue(any(r.get('reason')=='expansion_pending' and r.get('target')=='A'
                            for r in report['path_work']))
        self.assertEqual(sum(r['op']=='tap' for r in self.receipts(folder)),1)

    def test_prior_block_does_not_invalidate_healthy_expansion(self):
        graph = self.scrolling()
        graph['pages']['H']['views'][0]['controls'].insert(0,h.edge('Y',id='0_write',kind='write'))
        folder, report = self.run_cli(graph, expected=2)
        self.assertEqual(sum(r['op']=='tap' and r.get('edge')=='y' for r in self.receipts(folder)),1)
        self.assertFalse(any(r.get('control')=='y' for r in report['frontier']))

    def scrolling(self):
        g=h.graph({'H':['P','P'],'P':[],'Y':[]})
        g['pages']['H']['views'][0]['controls']=[h.edge('P',id='first'),h.edge('P',id='second')]
        g['pages']['P'].update(same_page_scroll=True,views=[{'controls':[]},{'controls':[h.edge('Y')]}])
        return g

    def test_same_depth_revisit_does_not_reopen_completed_y(self):
        seen=[]
        def stop(k,d):
            if k=='coverage' and d.get('reason')=='viewport_observed' and d.get('page')=='P':seen.append(1)
            return len(seen)==2
        folder,report=self.interrupt(self.scrolling(),stop)
        self.assertEqual(sum(r['op']=='tap' and r.get('edge')=='y' for r in self.receipts(folder)),1)
        self.assertFalse(any(r.get('control')=='y' for r in report['frontier']))

    def test_duplicate_valid_observation_is_idempotent(self):
        folder,report=self.run_cli(self.scrolling())
        rows=[json.loads(s) for s in (folder/'journal.jsonl').read_text().splitlines()]
        duplicate=next(r for r in rows if r['kind']=='coverage' and r['data'].get('reason')=='viewport_observed')
        out=self.folder/'duplicate';out.mkdir();j=Journal(out)
        for r in rows[:-1]:j.append(r['kind'],**r['data'])
        j.append(duplicate['kind'],**duplicate['data']);j.append('finish',complete=True);j.close()
        result=rebuild(out/'journal.jsonl')
        self.assertEqual(result['exit_code'],0);self.assertEqual(result['frontier'],[])

    def test_depth_four_inventory_is_excluded_not_pending(self):
        g=h.graph({'H':['A'],'A':['B'],'B':['P'],'P':[],'Y':[]})
        g['pages']['P'].update(same_page_scroll=True,views=[{'controls':[]},{'controls':[h.edge('Y')]}])
        folder,report=self.interrupt(g,lambda k,d:k=='coverage' and d.get('reason')=='viewport_observed')
        self.assertFalse(any(r.get('control')=='y' for r in report['frontier']))
        self.assertTrue(any(r.get('control')=='y' for r in report['excluded_by_depth']))
        self.assertFalse(any(r['op']=='tap' and r.get('edge')=='y' for r in self.receipts(folder)))
