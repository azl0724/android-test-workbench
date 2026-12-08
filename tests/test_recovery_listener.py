import os
import subprocess
import time
import unittest
from unittest.mock import patch

from workbench.recovery_listener import _listener


class ListenerTests(unittest.TestCase):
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
