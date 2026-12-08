"""Pure guardian pin and failure controls; no guardian process executes."""
import copy
import hashlib
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch

import dk_pr_fix
from prfix import core,ordinary_process as process
import test_guardian_pin_rules as rules


class OrdinaryGuardianPinSource(unittest.TestCase):
    def envelope(self):
        value=rules.envelope()
        value['caller_deadline']['end_ns']=time.monotonic_ns()+4_000_000_000
        return value

    def test_fixed_guardian_pin_refuses_arch_hash_mode_size_shape_and_symlink_injuries(self):
        with tempfile.TemporaryDirectory(prefix='ordinary-pin-pure-') as temp:
            path=Path(temp)/'guardian';raw=b'pure pin control';path.write_bytes(raw);path.chmod(0o555)
            row={'sha256':hashlib.sha256(raw).hexdigest(),'size':len(raw)}
            pin={'version':1,'kind':'cf-ordinary-guardian-pin-v1','protocol':'__agent_workflow_guardian_v1','guardians':{'amd64':row,'arm64':copy.deepcopy(row)}}
            # Schema/platform permutations execute directly in guardian pin units.
            for injury in ('none','hash','size','mode','nonexecutable','symlink'):
                changed=copy.deepcopy(pin);path.chmod(0o555);target=path
                if injury=='hash':changed['guardians']['amd64']['sha256']='0'*64
                elif injury=='size':changed['guardians']['amd64']['size']+=1
                elif injury=='mode':path.chmod(0o755)
                elif injury=='nonexecutable':path.chmod(0o444)
                elif injury=='symlink':target=Path(temp)/'alias';target.symlink_to(path)
                with self.subTest(injury=injury),patch.object(core,'bounded_json',return_value=changed),patch.object(process,'_GUARDIAN',target),patch.object(process.platform,'system',return_value='Linux'),patch.object(process.platform,'machine',return_value='x86_64'):
                    if injury=='none':self.assertEqual(process._guardian(),path)
                    else:
                        with self.assertRaises((ValueError,OSError)):process._guardian()
