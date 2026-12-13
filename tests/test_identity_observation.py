import unittest
from dataclasses import replace
from unittest.mock import Mock

from workbench.identity_observation import ReadBinding, collect_identity
from workbench.reader_config import PACKAGE


class IdentityTests(unittest.TestCase):
    def setUp(self):
        self.b=ReadBinding('a'*64,'b'*64,'c'*64,17,0)
        self.f=dict(package=PACKAGE,activity='.LauncherAlias',launcher_label='Fixture label',
                    version_name='fixture',version_code=2**32+7)

    def test_identity_without_session_or_cleanup_claim(self):
        read=Mock(return_value=self.f)
        got=collect_identity(self.b,current_binding=lambda:self.b,fixed_reader=read)
        read.assert_called_once_with(self.b)
        self.assertEqual(got,self.f)
        self.assertIsNot(got,self.f)

    def test_wrong_source_or_competing_holder_no_read(self):
        for other in (None,replace(self.b,resource='f'*64),replace(self.b,recovery_generation='e'*64),
                      replace(self.b,transport=7),replace(self.b,user=10)):
            read=Mock()
            with self.assertRaisesRegex(ValueError,'binding_changed'):
                collect_identity(self.b,current_binding=lambda:other,fixed_reader=read)
            read.assert_not_called()

    def test_service_generation_changes_during_collection_no_result(self):
        context=Mock(side_effect=[self.b,replace(self.b,service_generation='d'*64)])
        with self.assertRaisesRegex(ValueError,'binding_changed'):
            collect_identity(self.b,current_binding=context,fixed_reader=lambda _:self.f)

    def test_other_package_partial_malformed_or_extra_output(self):
        for change in (dict(package='other.app'),dict(extra='discard'),dict(version_code=True),
                       dict(launcher_label=None),dict(activity='other/.Main')):
            with self.assertRaises(ValueError):
                collect_identity(self.b,current_binding=lambda:self.b,
                                 fixed_reader=lambda _:dict(self.f,**change))
