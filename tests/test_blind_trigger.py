import unittest
import tempfile
from pathlib import Path
from unittest.mock import patch
from scripts import b01_once as runner


class TestTrigger(unittest.TestCase):
    def test_unready_and_lost_post_cannot_duplicate_device_work(self):
        target=dict(port=9001,commit='f'*40,device='test',package='org.sample')
        info=dict(commit=target['commit'],manifest=runner.manifest(),device='test',active=None,ids=[])
        with tempfile.TemporaryDirectory() as tmp, patch.object(runner,'request') as request, \
             patch.object(runner,'available') as ready:
            root=Path(tmp)
            path=root/'receipt.json'
            state={'stage':'waiting','target':target}
            ready.side_effect=TimeoutError()
            request.return_value=info
            self.assertRaises(TimeoutError,runner.advance,path,state,root)
            self.assertEqual(state['stage'],'waiting')
            ready.side_effect=None
            request.side_effect=[info,info,TimeoutError(),info]
            self.assertRaises(TimeoutError,runner.advance,path,state,root)
            self.assertEqual(runner.read(path)['stage'],'sending')
            runner.advance(path,state,root)
            self.assertEqual(state['stage'],'uncertain')
            self.assertEqual(sum('body' in c.kwargs for c in request.call_args_list),1)
