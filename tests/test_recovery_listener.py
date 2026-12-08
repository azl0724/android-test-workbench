import os
import subprocess
import time
import unittest
from unittest.mock import patch

from workbench.recovery_listener import _listener, automation_listener_snapshot


class ListenerTests(unittest.TestCase):
    def test_late_positive_and_negative_results_are_timeout(self):
        row=f'p123\nu{os.getuid()}\nf7\nn127.0.0.1:5037\n'.encode()
        for rc,out in ((0,row),(1,b'')):
            with patch('workbench.recovery_listener.time.monotonic',side_effect=[10,11]), \
                    patch('workbench.recovery_listener.subprocess.run',
                          return_value=subprocess.CompletedProcess([],rc,out,b'')):
                self.assertEqual(_listener(11),('timeout',None))

    def test_each_descriptor_requires_its_own_address(self):
        header=f'p123\nu{os.getuid()}\n'.encode()
        valid=b'f7\nn127.0.0.1:5037\n'
        for rows in (b'f6\n'+valid,valid+b'f8\n',b'f6\n'+header+valid):
            with patch('workbench.recovery_listener.subprocess.run',
                    return_value=subprocess.CompletedProcess([],0,header+rows,b'')):
                self.assertEqual(_listener(time.monotonic()+1),('incomplete',None))

    def test_empty_process_group_and_truncated_tail(self):
        group=f'p123\nu{os.getuid()}\n'.encode()
        good=group+b'f7\nn127.0.0.1:5037\n'
        for raw in (group+good,good+group,good+b'p456\n',good[:-1],good+b'?'):
            with patch('workbench.recovery_listener.subprocess.run',
                       return_value=subprocess.CompletedProcess([],0,raw,b'')):
                self.assertEqual(_listener(time.monotonic()+1),('incomplete',None))

    def test_default_automation_endpoint_is_passive_and_scoped(self):
        row=f'p123\nu{os.getuid()}\nf7\nn127.0.0.1:4723\n'.encode()
        for result,want in [
            ((0,row,b''),'loopback_visible'),
            ((1,b'',b''),'not_visible'),
            ((0,row.replace(b'127.0.0.1',b'*'),b''),'visible_unattributed'),
            ((1,b'',b'permission denied'),'incomplete')
        ]:
            with self.subTest(want=want), patch('workbench.recovery_listener.sys.platform','darwin'), \
                    patch('workbench.recovery_listener.subprocess.run',return_value=
                          subprocess.CompletedProcess([], *result)) as called:
                self.assertEqual(automation_listener_snapshot(),want)
                args=called.call_args.args[0]
                self.assertEqual(args[0],'/usr/sbin/lsof')
                self.assertIn('-i4TCP:4723',args)
                self.assertIn('-sTCP:LISTEN',args)

    def test_lsof_visibility_not_equivalent_to_forward_or_device_ownership(self):
        row=f'p123\nu{os.getuid()}\nf7\nn127.0.0.1:5037\n'.encode()
        for rc,out,err,want in [(0,row,b'','loopback_visible'),
                                (0,row.replace(b'127.0.0.1',b'*'),b'','visible_unattributed'),
                                (0,row*2,b'','incomplete'),(1,b'',b'','not_visible'),
                                (1,b'',b'denied','incomplete'),(2,b'',b'','unreadable')]:
            with self.subTest(result=want),patch('workbench.recovery_listener.subprocess.run',
                    return_value=subprocess.CompletedProcess([],rc,out,err)):
                status,identity=_listener(time.monotonic()+1)
                self.assertEqual(status,want)
                self.assertEqual(identity is not None,want=='loopback_visible')
