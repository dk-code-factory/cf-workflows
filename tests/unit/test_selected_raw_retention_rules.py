"""Lossless raw-retention policy on acquired file metadata and byte streams."""
import base64
from pathlib import PurePosixPath
import stat
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from tests import test_installed_selected_controls_engine_runtime as cold

UNIT = 1 << 20
JOURNAL = b'{"phase":"response","SCRIPTED_NONAUTHORITY":true}\n'


class Node:
    def __init__(self, tree, path): self.tree,self.path=tree,PurePosixPath(path)
    def __truediv__(self, name): return self.tree.path(self.path/name)
    def __lt__(self, other): return str(self.path)<str(other.path)
    def __eq__(self, other): return type(other) is Node and self.tree is other.tree and self.path==other.path
    @property
    def name(self): return self.path.name
    def resolve(self, *, strict=False):
        if strict and self.path not in self.tree.nodes: raise FileNotFoundError(str(self.path))
        return self
    def is_relative_to(self, other): return self.path.is_relative_to(other.path)
    def relative_to(self, other): return self.path.relative_to(other.path)
    def is_dir(self): return stat.S_ISDIR(self.tree.nodes[self.path]['mode'])
    def lstat(self):
        value=self.tree.nodes[self.path]
        return SimpleNamespace(st_dev=1,st_ino=value['inode'],st_mode=value['mode'],st_uid=1000,st_gid=1000,
            st_nlink=value['links'],st_size=len(value['raw']),st_mtime_ns=1,st_ctime_ns=1)
    def rglob(self, pattern):
        if pattern!='*':raise AssertionError('unexpected recursive glob')
        return [self.tree.path(path) for path in self.tree.nodes if path!=self.path and path.is_relative_to(self.path)]
    def glob(self, pattern):
        suffix={'command-*.stdout':'.stdout','command-*.stderr':'.stderr'}[pattern]
        return [self.tree.path(path) for path in self.tree.nodes if path.parent==self.path and
                path.name.startswith('command-') and path.name.endswith(suffix)]


class Stream:
    def __init__(self, tree, descriptor):self.tree,self.descriptor=tree,descriptor
    def __enter__(self):return self
    def __exit__(self,*args):return False
    def fileno(self):return self.descriptor
    def read(self, maximum):return self.tree.descriptors[self.descriptor].tree.nodes[
        self.tree.descriptors[self.descriptor].path]['raw'][:maximum]


class AcquiredTree:
    def __init__(self):
        self.nodes,self.descriptors={},{}
        self.base=self.path('/unit/retained')
        self.add(self.base, directory=True)
        self.add(self.base/'selected-cold-operations.jsonl',JOURNAL)
    def path(self, value):return value if type(value) is Node else Node(self,value)
    def add(self,path,raw=b'',mode=0o600,*,directory=False,links=1):
        path=self.path(path)
        self.nodes[path.path]={'raw':raw,'mode':(stat.S_IFDIR if directory else stat.S_IFREG)|mode,
                               'links':links,'inode':len(self.nodes)+1}
        return path
    def open(self,path,flags):
        if flags!=3:raise AssertionError('wrong no-follow read flags')
        descriptor=len(self.descriptors)+10
        self.descriptors[descriptor]=self.path(path)
        return descriptor
    def os_port(self):
        return SimpleNamespace(O_RDONLY=1,O_NOFOLLOW=2,open=self.open,
            fdopen=lambda fd,mode:Stream(self,fd),fstat=lambda fd:self.descriptors[fd].lstat(),
            getuid=lambda:1000,getgid=lambda:1000)
    def capture(self,roots):
        # Only the filesystem/FD read observations are supplied. All collector
        # ownership, byte limits, content identity and deduplication execute.
        with patch.object(cold,'Path',self.path),patch.object(cold,'os',self.os_port()):
            return cold.retain_controls(self.base,roots)


def values(mode):
    tree=AcquiredTree()
    roots={name:tree.base/name for name in ('installed','derived','workspace','retained')}
    roots['derived']=roots['retained']/'derived'
    for root in roots.values():tree.add(root,directory=True,mode=0o700)
    expected={}
    def original(path,raw,permissions=0o600,links=1):
        tree.add(path,raw,permissions,links=links)
        expected[path.relative_to(tree.base).as_posix()]=(raw,permissions)
    if mode=='duplicates':
        raw=b'captured-original\x00'*((9*UNIT//4)//18)+b'x'*((9*UNIT//4)%18)
        for name in roots:original(roots[name]/'original',raw,0o640 if name=='workspace' else 0o600)
        tree.add(tree.base/'command-0.stdout',b'complete finite original output\n')
        tree.add(tree.base/'command-0.stderr',b'')
    elif mode=='unique-overflow':
        original(roots['installed']/'original',b'x'*(8*UNIT));original(roots['workspace']/'different',b'y')
    elif mode=='logical-overflow':
        for name in ('installed','derived','workspace'):original(roots[name]/'original',b'x'*(8*UNIT))
    elif mode=='entry-overflow':
        for number in range(4097):original(roots['installed']/str(number),b'')
    elif mode=='exact-unique-bound':
        original(roots['installed']/'original',b'x'*(8*UNIT));original(roots['workspace']/'empty',b'')
    elif mode=='exact-logical-bound':
        original(roots['installed']/'original',b'x'*(8*UNIT));original(roots['workspace']/'same',b'x'*(8*UNIT),0o640)
    else:
        original(roots['installed']/'original',b'original hardlinked bytes',links=2)
        original(roots['workspace']/'hardlink',b'original hardlinked bytes',links=2)
    return tree,roots,expected


class RawRetentionRules(unittest.TestCase):
    def setUp(self):
        for target in ('subprocess.run','subprocess.Popen','sqlite3.connect',
                       'pathlib.Path.read_bytes','pathlib.Path.read_text','pathlib.Path.mkdir'):
            guard=patch(target,side_effect=AssertionError('raw retention rule attempted I/O: '+target))
            guard.start();self.addCleanup(guard.stop)

    def test_lossless_content_dedup_preserves_all_roots_and_explicit_bounds(self):
        for mode in ('duplicates','exact-unique-bound','exact-logical-bound'):
            with self.subTest(mode=mode):
                tree,roots,expected=values(mode);saved=tree.capture(roots)
                entries=saved['retained_source_bytes'];expanded,unique,seen=0,0,{}
                for relative,row in entries.items():
                    if row['kind']!='file':continue
                    self.assertEqual(set(row),{'kind','mode','sha256','bytes','same_as' if 'same_as' in row else 'base64'})
                    if 'same_as' in row:
                        first=row['same_as'];self.assertIn(first,seen)
                        self.assertIn('base64',entries[first]);raw=seen[first]
                    else:
                        raw=base64.b64decode(row['base64'],validate=True);seen[relative]=raw;unique+=len(raw)
                    expanded+=len(raw)
                    self.assertEqual((len(raw),cold.digest(raw)),(row['bytes'],row['sha256']))
                    if relative in expected:self.assertEqual((raw,row['mode']),expected.pop(relative))
                self.assertFalse(expected)
                self.assertEqual(saved['retained_source_total_bytes'],expanded)
                self.assertEqual(saved['retained_source_unique_bytes'],unique)
                self.assertLessEqual(unique,8*UNIT);self.assertLessEqual(expanded,16*UNIT)
                self.assertEqual(set(saved['retained_source_roots']),set(roots)|
                    ({'raw-command-0.stdout','raw-command-0.stderr'} if mode=='duplicates' else set()))
                self.assertEqual(base64.b64decode(saved['operation_journal']['base64']),JOURNAL)
                if mode=='duplicates':
                    self.assertGreater(expanded,8*UNIT);self.assertLess(unique,3*UNIT)
                    self.assertEqual(entries['workspace/original']['mode'],0o640)
                elif mode=='exact-unique-bound':self.assertEqual(unique,8*UNIT)
                else:self.assertEqual(expanded,16*UNIT)

    def test_unique_logical_entry_and_inode_limits_refuse_acquired_records(self):
        for mode,reason in [('unique-overflow','unique byte bound'),('logical-overflow','logical byte bound'),
                            ('entry-overflow','file bound'),('hardlink','regular files')]:
            tree,roots,_=values(mode)
            with self.subTest(mode=mode),self.assertRaisesRegex(ValueError,reason):tree.capture(roots)
