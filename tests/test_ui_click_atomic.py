"""Actual fixture pipes, durable interruption, and expansion provenance."""
import json
import subprocess
import sys
import unittest
import test_ui_s1 as h
import test_ui_expansion_proof as expansion
from workbench.ui_journal import Journal, rebuild


class ClickAtomicTests(unittest.TestCase):
    setUp = h.S1Tests.setUp
    run_cli = h.S1Tests.run_cli
    receipts = h.S1Tests.receipts
    interrupt = expansion.ExpansionProofTests.interrupt

    def check_cut(self, reason):
        folder, report = self.interrupt(h.graph({'H':['A'], 'A':['B'], 'B':[]}),
            lambda k,d:k=='coverage' and d.get('reason')==reason and d.get('page')=='H')
        self.assertEqual([r.get('edge') for r in self.receipts(folder) if r['op']=='tap'], ['a'])
        self.assertIn('A', [p['id'] for p in report['pages']])
        self.assertTrue(any(r.get('control')=='b' for r in report['frontier']))
        self.assertTrue(any(r.get('target')=='A' for r in report['path_work']))
        result = subprocess.run([sys.executable,'-m','workbench','rebuild-ui',
            '--journal',str(folder/'journal.jsonl'),'--output',str(self.folder/'rebuilt')],
            capture_output=True, text=True)
        self.assertEqual(result.returncode,2, result.stdout+result.stderr)

    def test_sigint_after_completed_click_retains_child(self): self.check_cut('click_completed')
    def test_sigint_after_navigation_retains_child(self): self.check_cut('navigation_reached')

    def test_premature_parent_completion_cannot_skip_child(self):
        folder,_=self.interrupt(h.graph({'H':['A'],'A':['B'],'B':['C'],'C':[]}),
            lambda k,d:k=='coverage' and d.get('reason')=='navigation_reached' and d.get('page')=='A')
        rows=[json.loads(s) for s in (folder/'journal.jsonl').read_text().splitlines()]
        out=self.folder/'suffix';out.mkdir();j=Journal(out)
        for row in rows:
            if row['kind'] in {'error','finish','business_finish'}: continue
            j.append(row['kind'],**row['data'])
        j.append('coverage',status='failed',reason='prior_failure')
        parent=next(r['data'] for r in rows if r['kind']=='coverage' and
            r['data'].get('reason')=='navigation_reached' and r['data'].get('page')=='H')
        j.close()  # Genuine lagging checkpoint, untrusted suffix follows.
        count=len((out/'journal.jsonl').read_text().splitlines())
        with (out/'journal.jsonl').open('a') as stream:
            for n,(kind,data) in enumerate([('coverage',{**parent,'reason':'expansion_completed'}),
                                            ('finish',{'complete':True})],count+1):
                stream.write(json.dumps(dict(event_seq=n,kind=kind,data=data))+'\n')
        report=rebuild(out/'journal.jsonl')
        self.assertIn({'reason':'journal_damaged'},report['errors'])
        self.assertEqual(report['exit_code'],2);self.assertEqual(report['failures'],1)
        self.assertTrue(any(r.get('target')=='B' for r in report['path_work']))

    def test_failed_shallow_revisit_does_not_replace_completed_receipt(self):
        g=h.graph({'H':['L','P','R'],'L':['P'],'R':['P'],'P':['Y'],'Y':['Z'],'Z':[]})
        g['pages']['H']['views'][0]['controls']=[h.edge('L',id='0_l'),h.edge('P',id='1_p'),h.edge('R',id='2_r')]
        # At depth four Z is excluded; on the shallow visit Z is reached,
        # where its read-only policy blocks the write control.
        g['pages']['Z']['views'][0]['controls']=[h.edge('Z',id='write',kind='write')]
        folder,report=self.run_cli(g,expected=2)
        self.assertNotIn({'reason':'journal_damaged'},report['errors'])
        rows=report['coverage']
        complete=next(r for r in rows if r.get('reason')=='expansion_completed' and
                      r.get('control')=='y' and r.get('path')==['H','L','P'])
        reused=next(r for r in rows if r.get('reason')=='known_expansion' and
                    r.get('control')=='y' and r.get('path')==['H','R','P'])
        self.assertEqual(complete['dispatch_id'],reused['dispatch_id'])
        self.assertEqual(sum(r['op']=='tap' and r.get('edge')=='y' for r in self.receipts(folder)),2)
        self.assertFalse(any(r['op']=='tap' and r.get('edge')=='write' for r in self.receipts(folder)))
        self.assertTrue(any(r.get('control')=='write' for r in report['frontier']))

    def test_completed_chain_is_healthy(self):
        folder,report=self.run_cli(h.graph({'H':['A'],'A':['B'],'B':['C'],'C':[]}))
        self.assertEqual(report['path_work'],[])
        self.assertEqual(sum(r['op']=='tap' for r in self.receipts(folder)),3)

    def test_click_archives_child_viewport_work(self):
        g=h.graph({'H':['A'],'A':[],'B':[]})
        g['pages']['A'].update(same_page_scroll=True,views=[{'controls':[]},{'controls':[h.edge('B')]}])
        folder,report=self.interrupt(g,lambda k,d:k=='coverage' and d.get('reason')=='click_completed')
        self.assertTrue(any(r.get('page')=='A' and r.get('viewport')==1 for r in report['frontier']))
        self.assertFalse(any(r['op']=='scroll' for r in self.receipts(folder)))

    def test_duplicate_click_after_completed_scroll_is_idempotent(self):
        g=h.graph({'H':['A'],'A':[],'B':[]})
        g['pages']['A'].update(same_page_scroll=True,views=[{'controls':[]},{'controls':[h.edge('B')]}])
        folder,report=self.run_cli(g)
        rows=[json.loads(s) for s in (folder/'journal.jsonl').read_text().splitlines()]
        out=self.folder/'duplicate';out.mkdir();j=Journal(out)
        for r in rows[:-1]:j.append(r['kind'],**r['data'])
        for r in rows:
            if r['kind']=='coverage' and r['data'].get('reason') in {'click_completed','navigation_reached'}:
                j.append(r['kind'],**r['data'])
        j.append('finish',complete=True);j.close()
        self.assertEqual(rebuild(out/'journal.jsonl')['exit_code'],0)

    def test_legacy_terminal_and_malformed_child_preserve_prefix(self):
        folder,_=self.interrupt(h.graph({'H':['A'],'A':['B'],'B':[]}),
            lambda k,d:k=='coverage' and d.get('reason')=='click_completed')
        rows=[json.loads(s) for s in (folder/'journal.jsonl').read_text().splitlines()]
        for mode in ('legacy','malformed'):
            out=self.folder/mode;out.mkdir();j=Journal(out)
            for row in rows:
                data=json.loads(json.dumps(row['data']))
                if row['kind']=='terminal' and data.get('receipt',{}).get('operation')=='tap':
                    j.append('coverage',status='failed',reason='prior_failure')
                    if mode=='legacy':
                        data['observation'].pop('views',None)
                        data['observation'].pop('same_page_scroll',None)
                    else: data['observation']['controls']=[{'id':'broken'}]
                j.append(row['kind'],**data)
            j.close();report=rebuild(out/'journal.jsonl')
            self.assertEqual(report['exit_code'],2);self.assertEqual(report['failures'],1)
            self.assertIn('H',[p['id'] for p in report['pages']])
            self.assertTrue(report['path_work'])
            if mode=='malformed':self.assertIn({'reason':'journal_damaged'},report['errors'])
