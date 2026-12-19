import copy
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from workbench.task_compare import compare


def event(id,op,target,category='user_action'):
    return dict(id=id,operation=op,target=target,category=category,value_digest='synthetic' if op=='input' else '',status='completed')

def trace(events,version='old'):
    return dict(schema='android-task-trace/1',task='save-and-view',package='com.example.fixture',
        start='home',data='fresh-synthetic-record',completion='stored-result-visible',version=version,
        evidence_kind='offline_fixture',completed=True,action_observation_complete=True,events=events)

def pair():
    old=trace([event('a','tap','open'),event('b','input','title'),event('c','tap','next'),
               event('d','tap','save'),event('e','tap','view-result')])
    new=copy.deepcopy(old);new['version']='new'
    new['events'][2:2]=[event('x','confirm','confirm-title'),event('y','dismiss_popup','notice'),event('z','input','title')]
    new['events'].extend([event('w','wait','render','wait'),event('r','retry','lookup','retry'),
                          event('o','observe','result','observation')])
    return old,new


class TaskCompareTests(unittest.TestCase):
    def test_five_to_eight_and_added_positions(self):
        result=compare(*pair())
        self.assertEqual(result['baseline']['user_actions'],5)
        self.assertEqual(result['current']['user_actions'],8)
        self.assertEqual(result['user_action_delta'],3)
        self.assertEqual(result['changes'][0]['current_positions'],[3,4,5])
        self.assertEqual(result['current']['repeated_interactions'][0]['positions'],[2,5])
        self.assertEqual(result['current']['categories']['retry'],1)

    def test_incomplete_replay_not_fabricated_complete_comparison(self):
        old,new=pair();new['completed']=False
        result=compare(old,new)
        self.assertEqual(result['exit_code'],2);self.assertEqual(result['changes'],[])
        self.assertNotIn('user_action_delta',result)

    def test_comparability_keys_and_evidence_separate(self):
        for key in ['task','package','start','data','completion','evidence_kind']:
            old,new=pair();new[key]='real_device' if key=='evidence_kind' else 'different'
            with self.subTest(key=key):self.assertEqual(compare(old,new)['exit_code'],2)

    def test_unknown_action_not_counted_as_success(self):
        old,new=pair();new['events'][0]['status']='execution_unknown'
        result=compare(old,new);self.assertEqual(result['exit_code'],2)
        self.assertEqual(result['current']['user_actions'],7)

    def test_duplicate_dispatch_rejected(self):
        old,new=pair();new['events'].append(new['events'][0])
        with self.assertRaises(ValueError):compare(old,new)

    def test_removed_and_replaced_steps_keep_both_positions(self):
        old=trace([event('a','tap','open'),event('b','tap','save'),event('c','tap','view')])
        new=trace([event('a','tap','open'),event('d','tap','finish')],'new')
        result=compare(old,new)
        self.assertEqual(result['changes'][0]['kind'],'replace')
        self.assertEqual(result['changes'][0]['baseline_positions'],[2,3])
        self.assertEqual(result['changes'][0]['current_positions'],[2])

    def test_repeated_popup_is_positioned_separately_from_wait(self):
        old,new=pair();new['events'] += [event('p','dismiss_popup','notice'),event('wait2','wait','notice','wait')]
        result=compare(old,new)
        popup=next(r for r in result['current']['repeated_interactions'] if r['operation']=='dismiss_popup')
        self.assertEqual(popup['positions'],[4,9]);self.assertEqual(result['current']['user_actions'],9)

    def test_actual_cli_and_input_preservation(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp).resolve();old,new=pair();paths=[]
            for name,data in [('old',old),('new',new)]:
                path=root/(name+'.json');path.write_text(json.dumps(data));paths.append(path)
            original=[p.read_bytes() for p in paths]
            command=[sys.executable,'-m','workbench','compare-task','--baseline',str(paths[0]),
                     '--current',str(paths[1]),'--output',str(root/'out')]
            result=subprocess.run(command,capture_output=True,text=True)
            self.assertEqual(result.returncode,0,result.stderr)
            data=json.loads((root/'out/task-comparison.json').read_text())
            self.assertEqual(data['user_action_delta'],3)
            html=(root/'out/task-comparison.html').read_text()
            self.assertIn('5 → 8',html)
            self.assertIn('[3, 4, 5]',html)
            self.assertEqual([p.read_bytes() for p in paths],original)
            self.assertEqual(subprocess.run(command,capture_output=True).returncode,2)
