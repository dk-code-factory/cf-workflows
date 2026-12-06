"""Pure guardian pin and failure controls; no guardian process executes."""
import copy
import hashlib
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import dk_pr_fix
from prfix import capture,core,ordinary_process as process
import test_ordinary_process_boundary as source_fixture


class OrdinaryGuardianPinSource(unittest.TestCase):
    def envelope(self):return source_fixture.OrdinaryProcessSource().envelope()

    def test_fixed_guardian_pin_refuses_arch_hash_mode_size_shape_and_symlink_injuries(self):
        with tempfile.TemporaryDirectory(prefix='ordinary-pin-pure-') as temp:
            path=Path(temp)/'guardian';raw=b'pure pin control';path.write_bytes(raw);path.chmod(0o555)
            row={'sha256':hashlib.sha256(raw).hexdigest(),'size':len(raw)}
            pin={'version':1,'kind':'cf-ordinary-guardian-pin-v1','protocol':'__agent_workflow_guardian_v1','guardians':{'amd64':row,'arm64':copy.deepcopy(row)}}
            for injury in ('none','hash','size','mode','version','extra','arch','symlink'):
                changed=copy.deepcopy(pin);path.chmod(0o555);target=path
                if injury=='hash':changed['guardians']['amd64']['sha256']='0'*64
                elif injury=='size':changed['guardians']['amd64']['size']+=1
                elif injury=='mode':path.chmod(0o755)
                elif injury=='version':changed['version']=True
                elif injury=='extra':changed['foreign']=True
                elif injury=='symlink':target=Path(temp)/'alias';target.symlink_to(path)
                with self.subTest(injury=injury),patch.object(core,'bounded_json',return_value=changed),patch.object(process,'_GUARDIAN',target),patch.object(process.platform,'system',return_value='Linux'),patch.object(process.platform,'machine',return_value='foreign' if injury=='arch' else 'x86_64'):
                    if injury=='none':self.assertEqual(process._guardian(),path)
                    else:
                        with self.assertRaises((ValueError,OSError)):process._guardian()

    def test_transport_failure_never_synthesizes_effect_free_or_completed_response(self):
        envelope=self.envelope()
        for error in (TimeoutError('original end'),capture.CommandFailed('fixed helper',125,b'partial')):
            with self.subTest(error=type(error).__name__),patch.object(capture,'_run_original_helper',side_effect=error),self.assertRaises(type(error)):
                process.invoke('invoke',envelope)
