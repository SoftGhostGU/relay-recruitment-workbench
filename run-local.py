"""Use a private localhost TCP PostgreSQL fixture when Docker is not installed."""
import os,sys,socket,tempfile,subprocess
from pathlib import Path
import pgserver
with tempfile.TemporaryDirectory(prefix='relay-db-') as d:
    pg=Path(pgserver.__file__).parent/'pginstall'/'bin'
    with socket.socket() as s:s.bind(('127.0.0.1',0)); port=s.getsockname()[1]
    data=str(Path(d)/'data')
    subprocess.run([pg/'initdb','-D',data,'-U','relay','--auth=trust','--no-locale','--encoding=UTF8'],check=True,stdout=subprocess.DEVNULL)
    subprocess.run([pg/'pg_ctl','-D',data,'-l',str(Path(d)/'pg.log'),'-o',f"-h 127.0.0.1 -p {port} -k '' -c max_connections=90",'-w','start'],check=True)
    env={**os.environ,'DATABASE_URL':f'postgresql://relay@127.0.0.1:{port}/postgres','EMPLOYEE_JWT_SECRET':'local-synthetic-test-only-secret-1806','ENABLE_SYNTHETIC_VAULT':'1'}
    try:
        if '--serve' in sys.argv: cmd=[sys.executable,'-m','uvicorn','app:app','--host','127.0.0.1','--port','8080']
        else:
            subprocess.run([pg/'postgres','--version'],check=True)
            cmd=[sys.executable,'-m','pytest','-q','-s','test_workbench.py']
        rc=subprocess.run(cmd,env=env).returncode
    finally:
        subprocess.run([pg/'pg_ctl','-D',data,'-m','fast','-w','stop'])
    raise SystemExit(rc)
