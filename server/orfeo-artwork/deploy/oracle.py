"""Start one resource-limited worker only when the PC isn't taking the queue."""
import json
import pathlib
import sqlite3
import subprocess
import sys
import time

root = pathlib.Path('/srv/orfeo')
here = pathlib.Path('/opt/orfeo-render')
db = sqlite3.connect(f'file:{root}/data/artwork/queue.db?mode=ro', uri=True)
now = int(time.time() * 1000)
waiting, busy = db.execute("""
    SELECT count(*) FILTER (WHERE state='queued'),
           count(*) FILTER (WHERE (state='claimed' AND lease_until>?)
            OR (state='done' AND worker NOT LIKE 'oracle-%' AND updated_at>?))
    FROM render_tasks
""", (now, now - 120000)).fetchone()
db.close()
if (busy or not waiting) and not {'--check', '--test-one'}.intersection(sys.argv):
    sys.exit(0)

info = json.loads(subprocess.check_output(['docker','inspect','orfeo-artwork']))[0]
env = dict(s.split('=', 1) for s in info['Config']['Env'])
url = env['ORFEO_ARTWORK_PUBLIC_URL']
assert url.startswith('https://') and url.endswith('/artwork/v1')
# Retain Docker's syscall policy with Chromium's three namespace operations
# for its own sandbox. Browser pages run offline. No host privileges.
spec = pathlib.Path('/run/containerd/io.containerd.runtime.v2.task/moby') / info['Id'] / 'config.json'
sec = json.loads(spec.read_text())['linux']['seccomp']
sec['syscalls'] = [r for r in sec['syscalls'] if r['names'] != ['clone']]
sec['syscalls'].append(dict(names=['clone','unshare','setns'], action='SCMP_ACT_ALLOW'))
profile = here / 'renderer-seccomp.json'
profile.write_text(json.dumps(sec))
args = ['docker','run','--rm','--pull=never','--init','-i','--name=orfeo-render-arm',
        '--cpus=0.65','--cpu-shares=128','--memory=2304m','--memory-swap=2304m',
        '--pids-limit=192','--shm-size=256m','--cap-drop=ALL','--security-opt=no-new-privileges',
        f'--security-opt=seccomp={profile}', '--entrypoint=node',
        '-v',f'{here}/oracle.mjs:/engine/native/oracle.mjs:ro',
        '-v',f'{here}/chrome.mjs:/engine/native/chrome.mjs:ro',
        # The same scene page the factory serves, not the older copy inside the image.
        '-v',f'{root}/app/server/orfeo-artwork/render/scene.html:/engine/render/scene.html:ro','orfeo-render:arm']
if '--check' in sys.argv:
    args += ['--input-type=module','-e',"""
      import {readFileSync} from 'node:fs';
      const res=await fetch(process.argv[1]+'/render/worker.py',
        {redirect:'error',headers:{Authorization:'Bearer '+readFileSync(0,'utf8').trim()}});
      console.log('worker endpoint',res.status);
      if (!res.ok) process.exitCode=1;
    """,url]
else:
    args += ['oracle.mjs',url]
subprocess.run(args,input=(root/'config/artwork/render-token').read_bytes(),check=True)
