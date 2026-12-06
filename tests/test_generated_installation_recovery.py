"""Production recovery identity for closed generated-package transformations."""
import copy
import hashlib
import json
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest.mock import patch

from cf_workflows import admission, dk_pr_fix, generated_installation, package, recovery, runtime_package


class GeneratedRecoveryIdentity(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(prefix='generated recovery ');self.addCleanup(self.temp.cleanup)
        self.base=Path(self.temp.name);self.source=runtime_package.stage(self.base/'source')
        self.root=self.base/'relocated readonly package';shutil.copytree(self.source,self.root)
        descriptor=package.parse_descriptor((self.source/'plugin.yaml').read_bytes())
        self.descriptor=descriptor
        for skill in descriptor['skills']:
            path=self.root/skill['path'];path.write_bytes(path.read_bytes()+b'\nGenerated invocation guidance.\n')
        description='Engine-backed workflow skills for cf-workflows.'
        def write(name,value):
            path=self.root/name;path.parent.mkdir(parents=True,exist_ok=True)
            path.write_text(json.dumps(value,indent=2)+'\n');path.chmod(0o644)
        write('plugin.json',{'$schema':'https://agent-plugins.org/schemas/1.0.0/plugin.schema.json',
            'name':'cf-workflows','version':descriptor['version'],'description':description})
        write('.codex-plugin/plugin.json',{'name':'cf-workflows','version':descriptor['version'],
            'description':description,'skills':'./skills/'})
        write('compatibility.json',{'schema_version':1,'engine_version':descriptor['engine-version'],
            'repository':'dk-code-factory/agent-workflow','release_workflow':'dk-code-factory/agent-workflow/.github/workflows/release.yml'})
        for name in ('scripts/agent-workflow','scripts/engine_bootstrap.py'):
            path=self.root/name;path.parent.mkdir(exist_ok=True);path.write_text('# Synthetic generated asset, never executed.\n')
            path.chmod(0o755 if name.endswith('agent-workflow') else 0o644)
        for skill in descriptor['skills']:
            write('dispatchers/'+skill['name']+'.json',package.dispatcher_manifest(self.source,skill,build_modes=True))
        actual=copy.deepcopy(descriptor);actual['hosts']=['codex']
        actual['resources']=sorted(str(p.relative_to(self.root)) for p in self.root.rglob('*') if p.is_file() and p.name!='plugin.yaml')
        (self.root/'plugin.yaml').write_text(self.serialize(actual))
        self.root.chmod(0o555);self.addCleanup(self.root.chmod,0o755)

    def serialize(self,d):
        text=(self.source/'plugin.yaml').read_text()
        text=text.replace('hosts: [codex, claude]','hosts: [codex]')
        text=text.split('\nresources:',1)[0]
        return text+'\nresources:\n'+''.join('  - '+name+'\n' for name in d['resources'])

    def pin(self):
        return {str(p.relative_to(self.root)):(hashlib.sha256(p.read_bytes()).hexdigest(),p.stat().st_mode,p.stat().st_ino,p.stat().st_mtime_ns)
            for p in self.root.rglob('*') if p.is_file()}

    def test_generated_identity_is_readonly_location_independent_and_binds_host_bytes(self):
        before=self.pin();value=recovery.installation(self.root)
        self.assertEqual(value['kind'],'generated_installation_v1')
        self.assertEqual(value['version'],self.descriptor['version'])
        self.assertEqual(value['engine_version'],self.descriptor['engine-version'])
        self.assertEqual(set(value['host_digests']),{s['name'] for s in self.descriptor['skills']})
        self.assertEqual(self.pin(),before)
        self.assertEqual(value['helpers'],recovery.installation(self.source)['helpers'])
        relocated=self.base/'another path';shutil.copytree(self.root,relocated)
        self.assertEqual(recovery.installation(relocated),value)
        script=self.root/'scripts/engine_bootstrap.py';script.write_bytes(script.read_bytes()+b'# changed\n')
        self.assertNotEqual(recovery.installation(self.root)['closure'],value['closure'])

    def test_actual_backup_and_restore_bind_to_the_generated_installation(self):
        home=self.base/'state home';(home/'cf-workflows').mkdir(parents=True,mode=0o700)
        before=self.pin();backup=self.base/'backup'
        manifest=recovery.backup(home,backup,install=self.root)
        recovery.verify(backup)
        restored=self.base/'restored home'
        result=recovery.restore(backup,restored,install=self.root)
        self.assertEqual(result['installation'],manifest['installation'])
        self.assertEqual(result['current'],manifest['installation'])
        self.assertEqual(manifest['installation'],recovery.installation(self.root))
        self.assertEqual(self.pin(),before)

    def test_generated_transformations_refuse_drift_extra_assets_and_missing_source_record(self):
        injuries={'workflow':'workflows/main.yml','entry':'skills/dk-issue/SKILL.md','host':'host/cf_workflows/admission.py',
            'dispatcher':'dispatchers/dk-issue.json','host_manifest':'.codex-plugin/plugin.json',
            'compatibility':'compatibility.json','source_record':generated_installation.RECORD,
            'closure':'closure.json','descriptor':'plugin.yaml'}
        for injury,name in injuries.items():
            path=self.root/name;raw=path.read_bytes()
            try:
                if injury=='entry':path.write_bytes(b'foreign\n'+raw)
                elif injury=='source_record':path.unlink()
                elif injury in ('dispatcher','host_manifest','compatibility'):path.write_text('{}')
                else:path.write_bytes(raw+b'foreign\n')
                with self.subTest(injury=injury),self.assertRaises((ValueError,OSError)):
                    recovery.installation(self.root)
            finally:path.write_bytes(raw)
        self.root.chmod(0o755)
        extra=self.root/'extra.py';extra.write_text('foreign\n')
        with self.assertRaisesRegex(ValueError,'shipped files'):recovery.installation(self.root)
        extra.unlink()
        empty=self.root/'unshipped directory';empty.mkdir()
        with self.assertRaisesRegex(ValueError,'directories differ'):recovery.installation(self.root)
        empty.rmdir()
        held=self.root/'workflows/main.yml';raw=held.read_bytes();held.unlink();held.symlink_to(self.source/'workflows/main.yml')
        try:
            with self.assertRaises(ValueError):recovery.installation(self.root)
        finally:held.unlink();held.write_bytes(raw)

    def test_boolean_values_cannot_replace_generated_schema_or_protocol_integers(self):
        for name,key in (('compatibility.json','schema_version'),
                         ('dispatchers/dk-issue.json','version'),
                         ('dispatchers/dk-issue.json','protocol_version')):
            path=self.root/name;raw=path.read_bytes();value=json.loads(raw);value[key]=True
            try:
                path.write_text(json.dumps(value))
                with self.subTest(path=name,key=key),self.assertRaises(ValueError):
                    recovery.installation(self.root)
            finally:path.write_bytes(raw)

    def test_generated_identity_rejects_a_change_during_the_final_recapture(self):
        original=generated_installation.derived_package._files;calls=[]
        def changed(root):
            calls.append(True)
            if len(calls)==2:
                path=self.root/'scripts/engine_bootstrap.py';path.write_bytes(path.read_bytes()+b'# changed\n')
            return original(root)
        with patch.object(generated_installation.derived_package,'_files',changed),self.assertRaisesRegex(ValueError,'changed during'):
            recovery.installation(self.root)
