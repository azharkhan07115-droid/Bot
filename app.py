"""Authenticated single-owner console for the owner's own Ubuntu EC2 server."""
from __future__ import annotations
import asyncio, contextlib, fcntl, hashlib, hmac, io, json, os, pathlib, pty, re
import secrets, shutil, signal, sqlite3, struct, subprocess, sys, termios, threading, time, zipfile
from collections import defaultdict, deque
from dataclasses import dataclass
import psutil
from fastapi import FastAPI, Request, HTTPException, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
BASE=pathlib.Path(__file__).resolve().parent

@dataclass
class Settings:
    state:pathlib.Path
    roots:dict
    services:dict
    logs:dict
    origin:str
    secure_cookie:bool=True
    password:str=''
    username:str='Sarkar'
    terminal:bool=True
    shell:str='/bin/bash'
    @classmethod
    def environment(cls):
        def mapping(k,v):return json.loads(os.getenv(k,json.dumps(v)))
        return cls(pathlib.Path(os.getenv('CONTROL_STATE',str(BASE/'state'))),mapping('CONTROL_ROOTS',{'music-bot':'/opt/sarkarx-music','youtube-api':'/opt/music-api'}),mapping('CONTROL_SERVICES',{'Music Bot':'music-bot.service','YouTube API':'music-api.service'}),mapping('CONTROL_LOGS',{}),os.getenv('CONTROL_ORIGIN','http://127.0.0.1:8790').rstrip('/'),os.getenv('CONTROL_SECURE_COOKIE','true')=='true',os.getenv('CONTROL_INITIAL_PASSWORD',''),terminal=os.getenv('CONTROL_TERMINAL','true')=='true')

def password_hash(value,salt=None):
    salt=salt or secrets.token_hex(16)
    return salt+':'+hashlib.scrypt(value.encode(),salt=bytes.fromhex(salt),n=16384,r=8,p=1).hex()
def password_matches(value,saved):
    try:return hmac.compare_digest(password_hash(value,saved.split(':')[0]),saved)
    except (ValueError,TypeError):return False

def create_app(cfg):
    cfg.state=cfg.state.resolve();cfg.state.mkdir(parents=True,exist_ok=True,mode=0o700);os.chmod(cfg.state,0o700)
    dbpath=cfg.state/'control.sqlite3';db=sqlite3.connect(dbpath,check_same_thread=False);os.chmod(dbpath,0o600)
    db.execute('PRAGMA journal_mode=WAL');lock=threading.RLock()
    db.executescript('''CREATE TABLE IF NOT EXISTS owner(id INTEGER PRIMARY KEY CHECK(id=1),name TEXT,password TEXT,change_required INT);
    CREATE TABLE IF NOT EXISTS sessions(token TEXT PRIMARY KEY,csrf TEXT,expires REAL);
    CREATE TABLE IF NOT EXISTS audit(id INTEGER PRIMARY KEY,at REAL,action TEXT,detail TEXT);
    CREATE TABLE IF NOT EXISTS trash(id TEXT PRIMARY KEY,root TEXT,path TEXT,at REAL);
    CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY,value TEXT);''')
    if not db.execute('SELECT 1 FROM owner').fetchone():
        initial=cfg.password or secrets.token_urlsafe(24)
        db.execute('INSERT INTO owner VALUES(1,?,?,?)',(cfg.username,password_hash(initial),int(not cfg.password or initial=='Sarkar69')))
        if not cfg.password:
            fd=os.open(cfg.state/'initial-password.txt',os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)
            with os.fdopen(fd,'w') as f:f.write(initial)
    for k,v in [('roots',cfg.roots),('services',cfg.services),('logs',cfg.logs),('origin',cfg.origin)]:db.execute('INSERT OR REPLACE INTO settings VALUES(?,?)',(k,json.dumps(v)))
    db.commit();app=FastAPI(docs_url=None,redoc_url=None,openapi_url=None);app.state.db=db;app.state.cfg=cfg
    attempts=defaultdict(deque);service_lock=asyncio.Lock();terminal_count=[0]
    roots={k:pathlib.Path(v).resolve() for k,v in cfg.roots.items()};trashdir=cfg.state/'trash';trashdir.mkdir(exist_ok=True,mode=0o700)
    def audit(action,detail=''):
        with lock:db.execute('INSERT INTO audit(at,action,detail) VALUES(?,?,?)',(time.time(),action,detail[:500]));db.commit()
    def session(raw):
        if not raw:return None
        with lock:return db.execute('SELECT csrf,expires FROM sessions WHERE token=? AND expires>?',(hashlib.sha256(raw.encode()).hexdigest(),time.time())).fetchone()
    def change_required():
        with lock:return bool(db.execute('SELECT change_required FROM owner WHERE id=1').fetchone()[0])
    def auth(request,mutate=False):
        sess=session(request.cookies.get('control_session'))
        if not sess:raise HTTPException(401,'Please sign in')
        if mutate and (request.headers.get('origin')!=cfg.origin or not hmac.compare_digest(request.headers.get('x-csrf-token',''),sess[0])):raise HTTPException(403,'Invalid origin or session token')
        if change_required() and request.url.path not in ('/api/me','/api/account','/api/logout'):raise HTTPException(403,'Change the initial password in Settings first')
        return sess
    def path_for(key,path='',exist=True):
        if key not in roots:raise HTTPException(404,'Unknown project')
        root=roots[key];rel=pathlib.Path(path);p=root/rel
        if rel.is_absolute() or '..' in rel.parts or p.resolve()!=p or not p.is_relative_to(root) or p.is_relative_to(cfg.state):raise HTTPException(403,'Path outside project or protected symlink')
        if exist and not p.exists():raise HTTPException(404,'File not found')
        return p
    def redact(text):
        text=re.sub(r'\b[0-9]{6,14}:[A-Za-z0-9_-]{25,100}','[redacted]',text)
        text=re.sub(r'(?im)((?:api_?key|api_?hash|password|secret|token|cookie|authorization)\s*[=:]\s*)[^\s,]+',r'\1[redacted]',text)
        return re.sub(r'mongodb(?:\+srv)?://[^\s]+','[database URI redacted]',text)

    @app.middleware('http')
    async def headers(request,call_next):
        if request.headers.get('host')!=cfg.origin.split('://',1)[-1]:return JSONResponse({'detail':'Unexpected host'},400)
        length=request.headers.get('content-length','0')
        if length.isdigit() and int(length)>12_000_000:return JSONResponse({'detail':'Request too large'},413)
        r=await call_next(request)
        r.headers.update({'X-Content-Type-Options':'nosniff','X-Frame-Options':'DENY','Referrer-Policy':'no-referrer','Cache-Control':'no-store','Content-Security-Policy':"default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'"})
        return r
    @app.get('/healthz')
    def health():return {'ok':True}
    @app.get('/')
    def index():return FileResponse(BASE/'static/index.html')
    @app.post('/api/login')
    async def login(request:Request):
        if request.headers.get('origin')!=cfg.origin:raise HTTPException(403,'Unexpected origin')
        key=request.client.host;now=time.monotonic()
        while attempts[key] and attempts[key][0]<now-300:attempts[key].popleft()
        if len(attempts[key])>=8:raise HTTPException(429,'Too many attempts. Wait five minutes')
        data=await request.json()
        with lock:owner=db.execute('SELECT name,password FROM owner WHERE id=1').fetchone()
        if data.get('username')!=owner[0] or not password_matches(str(data.get('password',''))[:1024],owner[1]):
            attempts[key].append(now);raise HTTPException(401,'Invalid username or password')
        token,csrf=secrets.token_urlsafe(32),secrets.token_urlsafe(32)
        with lock:
            db.execute('DELETE FROM sessions WHERE expires<?',(time.time(),));db.execute('INSERT INTO sessions VALUES(?,?,?)',(hashlib.sha256(token.encode()).hexdigest(),csrf,time.time()+3600));db.commit()
        r=JSONResponse({'csrf':csrf,'change_required':change_required()});r.set_cookie('control_session',token,secure=cfg.secure_cookie,httponly=True,samesite='strict',max_age=3600,path='/');audit('sign_in');return r
    @app.get('/api/me')
    def me(request:Request):
        sess=auth(request)
        with lock:name=db.execute('SELECT name FROM owner WHERE id=1').fetchone()[0]
        return {'username':name,'csrf':sess[0],'change_required':change_required(),'roots':list(roots),'services':cfg.services,'logs':list(cfg.logs),'terminal':cfg.terminal,'uid':os.geteuid(),'origin':cfg.origin}
    @app.post('/api/logout')
    def logout(request:Request):
        auth(request,True)
        with lock:db.execute('DELETE FROM sessions WHERE token=?',(hashlib.sha256(request.cookies.get('control_session','').encode()).hexdigest(),));db.commit()
        r=JSONResponse({'ok':True});r.delete_cookie('control_session');return r
    @app.post('/api/account')
    async def account(request:Request):
        auth(request,True);data=await request.json();name=str(data.get('username',''));password=str(data.get('password',''))
        with lock:saved=db.execute('SELECT password FROM owner WHERE id=1').fetchone()[0]
        if not password_matches(str(data.get('current_password','')),saved):raise HTTPException(403,'Current password is incorrect')
        if not re.fullmatch(r'[A-Za-z][A-Za-z0-9_-]{2,31}',name) or not 12<=len(password)<=1024:raise HTTPException(400,'Use a 3–32 character username and password of at least 12 characters')
        with lock:db.execute('UPDATE owner SET name=?,password=?,change_required=0 WHERE id=1',(name,password_hash(password)));db.execute('DELETE FROM sessions');db.commit()
        audit('account_changed');return {'ok':True,'sign_in_again':True}
    @app.get('/api/metrics')
    def metrics(request:Request):
        auth(request);memory=psutil.virtual_memory();disk=shutil.disk_usage(next((p for p in roots.values() if p.exists()),pathlib.Path('/')));processes=[]
        for p in psutil.process_iter(['pid','name','memory_info']):
            with contextlib.suppress(psutil.Error):processes.append({'pid':p.pid,'name':p.info['name'],'rss':p.info['memory_info'].rss})
        return {'cpu':psutil.cpu_percent(interval=.15),'memory':{'used':memory.used,'total':memory.total,'percent':memory.percent},'disk':{'used':disk.used,'total':disk.total,'free':disk.free},'uptime':time.time()-psutil.boot_time(),'processes':sorted(processes,key=lambda p:p['rss'],reverse=True)[:12],'scope':'EC2 host OS','uid':os.geteuid()}
    @app.get('/api/files')
    def files(request:Request,root:str,path:str=''):
        auth(request);p=path_for(root,path)
        if not p.is_dir():raise HTTPException(400,'Not a directory')
        result=[]
        for f in sorted(p.iterdir(),key=lambda p:(not p.is_dir(),p.name.lower())):
            if len(result)>=3000:break
            with contextlib.suppress(OSError):
                st=f.lstat();result.append({'name':f.name,'folder':f.is_dir(),'symlink':f.is_symlink(),'size':st.st_size,'modified':st.st_mtime,'permissions':oct(st.st_mode&0o777)})
        return {'entries':result}
    @app.get('/api/file')
    def get_file(request:Request,root:str,path:str,download:bool=False):
        auth(request);p=path_for(root,path)
        if not p.is_file():raise HTTPException(400,'Not a file')
        if download:return FileResponse(p,filename=p.name,media_type='application/octet-stream')
        if p.stat().st_size>1_000_000:raise HTTPException(413,'Editor limit is 1 MB')
        try:
            data=p.read_bytes();return {'text':data.decode(),'revision':hashlib.sha256(data).hexdigest()}
        except UnicodeError:raise HTTPException(400,'Binary file. Use Download')
    @app.post('/api/file')
    async def save_file(request:Request):
        auth(request,True);d=await request.json();p=path_for(d['root'],d['path'],False);content=str(d['text']).encode()
        if p==roots[d['root']]:raise HTTPException(403,'Project root protected')
        if len(content)>1_000_000:raise HTTPException(413,'Editor limit is 1 MB')
        if p.exists():
            if hashlib.sha256(p.read_bytes()).hexdigest()!=d.get('revision'):raise HTTPException(409,'File changed. Reload before saving')
            shutil.copy2(p,trashdir/('revision-'+secrets.token_hex(16)))
        if not p.parent.is_dir():raise HTTPException(400,'Missing parent folder')
        mode=p.stat().st_mode&0o777 if p.exists() else 0o600;temp=p.parent/('.sarkar-'+secrets.token_hex(16));fd=os.open(temp,os.O_WRONLY|os.O_CREAT|os.O_EXCL,mode)
        with os.fdopen(fd,'wb') as f:f.write(content)
        os.replace(temp,p);audit('file_saved',d['path']);return {'ok':True,'revision':hashlib.sha256(content).hexdigest()}
    @app.post('/api/folder')
    async def folder(request:Request):
        auth(request,True);d=await request.json();p=path_for(d['root'],d['path'],False)
        if p.exists():raise HTTPException(409,'Already exists')
        p.mkdir(mode=0o700);audit('folder_created',d['path']);return {'ok':True}
    @app.post('/api/rename')
    async def rename(request:Request):
        auth(request,True);d=await request.json();p=path_for(d['root'],d['path']);dest=path_for(d['root'],d['destination'],False)
        if p==roots[d['root']] or dest.exists():raise HTTPException(409,'Existing destination or protected root')
        p.rename(dest);audit('renamed',d['path']);return {'ok':True}
    @app.post('/api/upload')
    async def upload(request:Request,root:str,path:str):
        auth(request,True);p=path_for(root,path,False)
        if p.exists():raise HTTPException(409,'File exists')
        data=bytearray()
        async for block in request.stream():
            data.extend(block)
            if len(data)>10_000_000:raise HTTPException(413,'Upload limit is 10 MB')
        with p.open('xb') as f:f.write(data)
        os.chmod(p,0o600);audit('uploaded',path);return {'ok':True}
    @app.post('/api/trash')
    async def trash(request:Request):
        auth(request,True);d=await request.json();p=path_for(d['root'],d['path'])
        if p==roots[d['root']]:raise HTTPException(403,'Project root protected')
        ident=secrets.token_hex(16);shutil.move(str(p),str(trashdir/ident))
        with lock:db.execute('INSERT INTO trash VALUES(?,?,?,?)',(ident,d['root'],d['path'],time.time()));db.commit()
        audit('trashed',d['path']);return {'ok':True}
    @app.get('/api/trash')
    def trash_list(request:Request):
        auth(request)
        with lock:return {'items':[dict(zip(('id','root','path','at'),r)) for r in db.execute('SELECT * FROM trash ORDER BY at DESC')]}
    @app.post('/api/restore')
    async def restore(request:Request):
        auth(request,True);ident=(await request.json()).get('id')
        with lock:item=db.execute('SELECT root,path FROM trash WHERE id=?',(ident,)).fetchone()
        if not item:raise HTTPException(404,'Trash item not found')
        p=path_for(item[0],item[1],False)
        if p.exists():raise HTTPException(409,'Restore destination exists')
        shutil.move(str(trashdir/ident),str(p))
        with lock:db.execute('DELETE FROM trash WHERE id=?',(ident,));db.commit()
        audit('restored',item[1]);return {'ok':True}
    @app.get('/api/backup')
    def backup(request:Request,root:str):
        auth(request);p=path_for(root);buf=io.BytesIO();size=0
        skip={'.git','.ssh','.aws','.venv','venv','node_modules','__pycache__','data','tdlib','sessions','assist','cookie-backups','cache','logs','downloads','build','runtime','state'}
        with zipfile.ZipFile(buf,'w',zipfile.ZIP_DEFLATED) as z:
            for directory,dirs,files in os.walk(p,followlinks=False):
                dirs[:]=[d for d in dirs if d not in skip and not (pathlib.Path(directory)/d).is_symlink()]
                for name in files:
                    f=pathlib.Path(directory)/name
                    if name.startswith('.env') or 'cookie' in name.lower() or f.suffix in ('.key','.pem','.sqlite','.db','.log','.session') or f.is_symlink() or not f.is_file():continue
                    size+=f.stat().st_size
                    if size>100_000_000:raise HTTPException(413,'Backup exceeds 100 MB. Select a smaller root')
                    z.write(f,str(f.relative_to(p)))
        audit('backup',root);name=re.sub('[^a-zA-Z0-9_-]','',root)
        return Response(buf.getvalue(),media_type='application/zip',headers={'Content-Disposition':'attachment; filename="'+name+'-source.zip"'})
    async def run(argv):
        proc=await asyncio.create_subprocess_exec(*argv,stdout=asyncio.subprocess.PIPE,stderr=asyncio.subprocess.STDOUT)
        try:
            out,_=await asyncio.wait_for(proc.communicate(),20);return proc.returncode,redact(out.decode(errors='replace')[-15000:])
        except asyncio.TimeoutError:proc.kill();await proc.wait();return 124,'Action timed out. Check status'
    def unit(name):
        u=cfg.services.get(name,'')
        if not re.fullmatch(r'[A-Za-z0-9_.@-]+\.service',u) or u=='sarkar-control.service':raise HTTPException(400,'Unmanaged service')
        return u
    @app.get('/api/services')
    async def services(request:Request):
        auth(request);items=[]
        for name in cfg.services:
            try:code,out=await run(['systemctl','is-active',unit(name)])
            except FileNotFoundError:code,out=127,'systemctl unavailable'
            items.append({'name':name,'unit':cfg.services[name],'status':out.strip()})
        return {'items':items}
    @app.post('/api/service')
    async def service(request:Request):
        auth(request,True);d=await request.json();action,name=d.get('action'),d.get('name')
        if action not in ('start','stop','restart'):raise HTTPException(400,'Unknown action')
        names=list(cfg.services) if name=='all' else [name];units=[unit(n) for n in names]
        if not units:raise HTTPException(400,'No configured services')
        async with service_lock:
            try:code,out=await run(['systemctl',action,*units])
            except FileNotFoundError:code,out=127,'systemctl unavailable'
        audit('service_'+action,', '.join(names));return {'ok':code==0,'output':out or ('Completed' if code==0 else 'Service action failed')}
    @app.get('/api/logs')
    async def logs(request:Request,name:str):
        auth(request)
        if name in cfg.services:
            try:code,out=await run(['journalctl','--no-pager','-n','120','-o','short-iso','-u',unit(name)])
            except FileNotFoundError:out='journalctl unavailable'
            return {'text':out}
        if name not in cfg.logs:raise HTTPException(404,'Unknown log')
        p=pathlib.Path(cfg.logs[name])
        if not p.is_file() or p.is_symlink():raise HTTPException(404,'Log unavailable')
        with p.open('rb') as f:f.seek(max(0,p.stat().st_size-50000));return {'text':redact(f.read().decode(errors='replace'))}
    @app.websocket('/ws/terminal')
    async def terminal(ws:WebSocket):
        sess=session(ws.cookies.get('control_session'))
        if not cfg.terminal or not sess or change_required() or ws.headers.get('origin')!=cfg.origin:await ws.close(code=1008);return
        if terminal_count[0]>=2:await ws.close(code=1013);return
        await ws.accept()
        try:
            hello=await asyncio.wait_for(ws.receive_json(),10)
            if not hmac.compare_digest(str(hello.get('csrf','')),sess[0]):await ws.close(code=1008);return
        except (TimeoutError,ValueError,WebSocketDisconnect):return
        master,slave=pty.openpty();fcntl.ioctl(slave,termios.TIOCSWINSZ,struct.pack('HHHH',28,100,0,0))
        env={k:os.environ[k] for k in ('PATH','HOME','USER','LANG','LC_ALL') if k in os.environ};env.update(TERM='xterm-256color',COLORTERM='truecolor')
        cwd=next((p for p in roots.values() if p.is_dir()),pathlib.Path.home())
        try:proc=subprocess.Popen([sys.executable,str(BASE/'pty_exec.py'),cfg.shell],stdin=slave,stdout=slave,stderr=slave,cwd=cwd,env=env,start_new_session=True,close_fds=True)
        except Exception:os.close(master);os.close(slave);await ws.close(code=1011);return
        os.close(slave);os.set_blocking(master,False);terminal_count[0]+=1;audit('terminal_opened','uid='+str(os.geteuid()))
        async def output():
            try:
                while proc.poll() is None:
                    if time.time()>=sess[1] or not session(ws.cookies.get('control_session')):break
                    try:
                        b=os.read(master,32768)
                        if b:await ws.send_bytes(b)
                    except BlockingIOError:pass
                    except OSError:break
                    await asyncio.sleep(.025)
            finally:
                with contextlib.suppress(Exception):await ws.close()
        task=asyncio.create_task(output())
        try:
            while True:
                message=await ws.receive_json()
                if not session(ws.cookies.get('control_session')):break
                if 'input' in message:
                    data=str(message['input']).encode()
                    if len(data)>8192:break
                    with contextlib.suppress(BlockingIOError):os.write(master,data)
                if 'resize' in message:
                    cols,rows=message['resize'];fcntl.ioctl(master,termios.TIOCSWINSZ,struct.pack('HHHH',max(4,min(200,int(rows))),max(20,min(300,int(cols))),0,0))
        except (WebSocketDisconnect,OSError,ValueError,TypeError,RuntimeError):pass
        finally:
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):await task
            with contextlib.suppress(ProcessLookupError):os.killpg(proc.pid,signal.SIGHUP)
            with contextlib.suppress(subprocess.TimeoutExpired):await asyncio.to_thread(proc.wait,2)
            if proc.poll() is None:
                with contextlib.suppress(ProcessLookupError):os.killpg(proc.pid,signal.SIGKILL)
                await asyncio.to_thread(proc.wait)
            os.close(master);terminal_count[0]-=1;audit('terminal_closed')
    app.mount('/static',StaticFiles(directory=BASE/'static'),name='static')
    return app

if __name__=='__main__':
    import uvicorn
    uvicorn.run(create_app(Settings.environment()),host='127.0.0.1',port=8790,access_log=False)
