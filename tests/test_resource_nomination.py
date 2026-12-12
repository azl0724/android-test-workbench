import io
import json
import os
from contextlib import contextmanager,redirect_stderr
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock,patch

from workbench.cli import main
from workbench.device_lease import DeviceLease,LeaseBlocked
from workbench.reader_config import SCOPE
from workbench import resource_nomination as rn


class NominationTests(unittest.TestCase):
    def test_cli_scopes_before_single_selection_and_retains_quarantine(self):
        for mode in ('healthy','deny','console','invalid_transport','changed_peer','old_extension'):
            with self.subTest(mode=mode),tempfile.TemporaryDirectory() as tmp,patch.dict(os.environ,HOME=tmp):
                serial='fixture';lease=DeviceLease(serial)
                with lease:pass
                state=next(lease.directory.glob('*.state'));before=state.read_bytes()
                cfg=Path(tmp)/'cfg';cfg.write_text(json.dumps(dict(SCOPE,serial=serial,sdk=tmp)));cfg.chmod(0o600)
                events=[];console=[2]
                @contextmanager
                def selected(target,stable,stage,end):
                    self.assertEqual(events,['confirm']);self.assertEqual(target,serial)
                    stable()
                    with self.assertRaisesRegex(LeaseBlocked,'device_busy'):
                        with DeviceLease(serial):pass
                    events.append('selected')
                    def guard():
                        if mode=='changed_peer':raise ValueError('guest_selection_peer_changed')
                    yield object(),dict(reply='OKAY',transport_id=True if mode=='invalid_transport' else 42),guard,None
                def perform(op):
                    events.append('confirm')
                    if mode=='deny':raise ValueError('attended_not_authorized')
                    if mode=='console':console[0]+=1
                    op._consume()
                    with self.assertRaisesRegex(ValueError,'resource_nomination_consumed'):op._consume()
                native=Mock(console_session=lambda:console[0],perform_resource=None if mode=='old_extension' else perform)
                stderr=io.StringIO()
                with patch('workbench._mac_attended',native,create=True),patch.object(rn,'retained_selection',selected),redirect_stderr(stderr):
                    self.assertEqual(main(['inspect-quarantine','--guest-read-config',str(cfg),'--attended-resource-nomination']),2)
                self.assertEqual(events.count('selected'),int(mode in ('healthy','invalid_transport','changed_peer')))
                self.assertEqual('resource_nomination_observed_not_session_authority' in stderr.getvalue(),mode=='healthy')
                self.assertEqual(state.read_bytes(),before)
