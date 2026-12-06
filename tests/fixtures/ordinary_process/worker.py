"""Declared mechanism worker only; never an authenticated workflow substitute."""
import json,os,sqlite3,subprocess,sys,time
from pathlib import Path
packet=json.loads(sys.stdin.buffer.read((1<<20)+1));mode=packet['mode'];record=Path(packet['record'])
if mode in ('nested','nested-exit','parent-loss'):
    child_code='import os,time;from pathlib import Path;os.setsid();Path('+repr(packet['descendant_record'])+').write_text(str(os.getpid()));time.sleep(10)'
    child=subprocess.Popen([sys.executable,'-I','-B','-c',child_code])
    end=time.monotonic()+1
    while not Path(packet['descendant_record']).exists():
        if time.monotonic()>end:raise RuntimeError('owned detached child did not start')
        time.sleep(.005)
    record.write_text(json.dumps({'worker':os.getpid(),'guardian':os.getppid(),'descendant':child.pid}))
    if mode=='nested-exit':print(json.dumps({'ok':True}),flush=True)
    else:time.sleep(10)
elif mode in ('wal','commit'):
    # The fresh worker has no inherited database connection/descriptor.
    inherited=[]
    for fd in Path('/proc/self/fd').iterdir():
        try:target=os.readlink(fd)
        except FileNotFoundError:continue
        if packet['database'] in target:inherited.append(target)
    db=sqlite3.connect(packet['database'],isolation_level=None,timeout=0)
    try:
        db.execute('PRAGMA busy_timeout=0')
        if mode=='commit':db.execute('INSERT INTO original VALUES(2)')
        record.write_text(json.dumps({'worker':os.getpid(),'guardian':os.getppid(),'inherited_database_descriptors':inherited}))
        if mode=='commit':time.sleep(10)
        else:db.execute('SELECT value FROM original').fetchall()
    finally:db.close()
elif mode=='nonzero':
    os.write(1,b'exact\x00stdout');sys.exit(7)
elif mode=='overflow':
    os.write(1,b'x'*((1<<20)+1))
else:
    raise ValueError('unsupported declared mechanism mode')
