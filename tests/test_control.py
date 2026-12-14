import asyncio
import io
import os
import pathlib
import tempfile
import unittest
import zipfile
import sys
from unittest.mock import patch

from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
from app import create_app, Settings


class DashboardTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.base = pathlib.Path(self.temp.name)
        self.project = self.base / 'project'
        self.project.mkdir()
        (self.project / 'main.py').write_text('print("hello")\n')
        self.cfg = Settings(self.base / 'private', {'bot': str(self.project)},
                            {'Music Bot': 'music-bot.service'}, {},
                            'http://testserver', False, 'unique-password-for-test')
        self.app = create_app(self.cfg)
        self.client = TestClient(self.app)
        self.csrf = ''

    def tearDown(self):
        self.client.close()
        self.app.state.db.close()
        self.temp.cleanup()

    def login(self, password='unique-password-for-test'):
        r = self.client.post('/api/login', json={'username': 'Sarkar', 'password': password}, headers={'Origin': self.cfg.origin})
        self.assertEqual(r.status_code, 200, r.text)
        self.csrf = r.json()['csrf']
        return r

    def post(self, path, payload):
        return self.client.post(path, json=payload, headers={'Origin': self.cfg.origin, 'X-CSRF-Token': self.csrf})

    def test_auth_and_security_headers(self):
        self.assertEqual(self.client.get('/api/files?root=bot').status_code, 401)
        r = self.login()
        self.assertIn('HttpOnly', r.headers['set-cookie'])
        self.assertIn('SameSite=strict', r.headers['set-cookie'])
        self.assertNotIn('unique-password-for-test', (self.cfg.state/'control.sqlite3').read_bytes().decode(errors='ignore'))
        self.assertEqual(self.client.get('/api/me').json()['username'], 'Sarkar')
        self.assertEqual(self.client.post('/api/file', json={'root': 'bot', 'path': 'bad', 'text': 'x'}).status_code, 403)
        self.assertEqual(self.client.get('/', headers={'Host': 'evil.example'}).status_code, 400)
        self.assertEqual(self.client.get('/').headers['x-frame-options'], 'DENY')

    def test_password_change_revokes_sessions(self):
        self.login()
        r = self.post('/api/account', {'username': 'Dev', 'current_password': 'unique-password-for-test', 'password': 'new-long-password-for-test'})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(self.client.get('/api/me').status_code, 401)

    def test_rate_limit(self):
        for _ in range(8):
            r = self.client.post('/api/login', json={'username': 'Sarkar', 'password': 'bad'}, headers={'Origin': self.cfg.origin})
            self.assertEqual(r.status_code, 401)
        self.assertEqual(self.client.post('/api/login', json={}, headers={'Origin': self.cfg.origin}).status_code, 429)

    def test_edit_revision_rename_trash_restore(self):
        self.login()
        r = self.client.get('/api/file?root=bot&path=main.py')
        rev = r.json()['revision']
        save = {'root': 'bot', 'path': 'main.py', 'text': 'print("updated")\n', 'revision': rev}
        self.assertEqual(self.post('/api/file', save).status_code, 200)
        self.assertEqual(self.post('/api/file', save).status_code, 409)
        self.assertEqual(self.post('/api/rename', {'root': 'bot', 'path': 'main.py', 'destination': 'app.py'}).status_code, 200)
        self.assertEqual(self.post('/api/trash', {'root': 'bot', 'path': 'app.py'}).status_code, 200)
        item = self.client.get('/api/trash').json()['items'][0]
        self.assertFalse((self.project/'app.py').exists())
        self.assertEqual(self.post('/api/restore', {'id': item['id']}).status_code, 200)
        self.assertEqual((self.project/'app.py').read_text(), 'print("updated")\n')
        self.assertEqual(self.post('/api/trash', {'root': 'bot', 'path': ''}).status_code, 403)

    def test_path_escape_symlink_and_private_state(self):
        self.login()
        (self.project/'outside').symlink_to(self.base, target_is_directory=True)
        for path in ['../private/control.sqlite3', '/etc/passwd', 'outside/private/control.sqlite3']:
            r = self.client.get('/api/file', params={'root': 'bot', 'path': path})
            self.assertEqual(r.status_code, 403, r.text)
        self.assertEqual(self.post('/api/file', {'root':'bot', 'path':'../bad.py', 'text':'x'}).status_code, 403)

    def test_upload_size_and_existing_file(self):
        self.login()
        h = {'Origin':self.cfg.origin, 'X-CSRF-Token':self.csrf}
        self.assertEqual(self.client.post('/api/upload?root=bot&path=new.txt', content=b'hello', headers=h).status_code, 200)
        self.assertEqual(self.client.post('/api/upload?root=bot&path=new.txt', content=b'again', headers=h).status_code, 409)
        self.assertEqual(self.client.post('/api/upload?root=bot&path=large.txt', content=b'x'*10_000_001, headers=h).status_code, 413)
        self.assertFalse((self.project/'large.txt').exists())

    def test_source_backup_exclusions(self):
        self.login()
        for name in ['.env', '.env.backup', 'cookies.txt', 'secret.key', 'logs/bot.log', 'tdlib/session.bin', 'state/control.sqlite', '.ssh/id_rsa']:
            p=self.project/name
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text('PRIVATE_SENTINEL')
        r = self.client.get('/api/backup?root=bot')
        self.assertEqual(r.status_code, 200)
        with zipfile.ZipFile(io.BytesIO(r.content)) as z:
            self.assertEqual(z.namelist(), ['main.py'])
            self.assertNotIn(b'PRIVATE_SENTINEL', z.read('main.py'))

    def test_service_argv_and_dashboard_protection(self):
        self.login()
        calls = []
        async def fake_exec(*argv, **kwargs):
            calls.append(argv)
            class Proc:
                returncode=0
                async def communicate(self): return b'active\n',None
            return Proc()
        with patch('app.asyncio.create_subprocess_exec', fake_exec):
            r=self.post('/api/service', {'name':'all', 'action':'restart'})
            self.assertEqual(r.status_code,200)
            self.assertEqual(calls,[('systemctl','restart','music-bot.service')])
            self.assertEqual(self.post('/api/service', {'name':'all','action':'restart; whoami'}).status_code,400)
            self.cfg.services['Dashboard']='sarkar-control.service'
            self.assertEqual(self.post('/api/service', {'name':'all','action':'stop'}).status_code,400)

    def test_websocket_auth_origin_and_csrf(self):
        with self.assertRaises(WebSocketDisconnect):
            with self.client.websocket_connect('/ws/terminal', headers={'Origin':self.cfg.origin}): pass
        self.login()
        with self.assertRaises(WebSocketDisconnect):
            with self.client.websocket_connect('/ws/terminal', headers={'Origin':'https://evil.example'}): pass
        with self.client.websocket_connect('/ws/terminal',headers={'Origin':self.cfg.origin}) as ws:
            ws.send_json({'csrf':'wrong'})
            with self.assertRaises(WebSocketDisconnect):ws.receive_bytes()

    def test_real_terminal_and_disconnect(self):
        self.login()
        with self.client.websocket_connect('/ws/terminal',headers={'Origin':self.cfg.origin}) as ws:
            ws.send_json({'csrf':self.csrf})
            ws.send_json({'resize':[70,24]})
            ws.send_json({'input': "printf 'TERMINAL_%s\\n' 'WORKS'\n"})
            output=b''
            for _ in range(25):
                output+=ws.receive_bytes()
                if b'TERMINAL_WORKS' in output:break
            self.assertIn(b'TERMINAL_WORKS',output)
            self.assertNotIn(b'no job control',output)

    def test_live_metrics(self):
        self.login()
        r = self.client.get('/api/metrics')
        self.assertEqual(r.status_code,200,r.text)
        self.assertGreater(r.json()['memory']['total'],0)
        self.assertEqual(r.json()['scope'],'EC2 host OS')

    def test_temporary_default_requires_password_change(self):
        with self.app.state.db:
            self.app.state.db.execute('UPDATE owner SET change_required=1 WHERE id=1')
        self.login()
        self.assertEqual(self.client.get('/api/metrics').status_code,403)
        self.assertEqual(self.client.get('/api/me').json()['change_required'],True)
        self.assertEqual(self.post('/api/account',{'username':'Sarkar','current_password':'unique-password-for-test','password':'new-private-password'}).status_code,200)

    def test_log_redaction(self):
        self.login()
        p=self.base/'server.log';p.write_text('API_KEY=private-token\nMONGO_URI=mongodb://u:p@host/db\nhello')
        self.cfg.logs['server']=str(p)
        r=self.client.get('/api/logs?name=server')
        self.assertEqual(r.status_code,200)
        self.assertNotIn('private-token',r.text)
        self.assertNotIn('mongodb://',r.text)
        self.assertIn('hello',r.text)

    def test_logout_closes_terminal(self):
        self.login()
        with self.client.websocket_connect('/ws/terminal', headers={'Origin':self.cfg.origin}) as ws:
            ws.send_json({'csrf':self.csrf})
            self.assertEqual(self.post('/api/logout',{}).status_code,200)
            closed=False
            for _ in range(12):
                try:ws.receive_bytes()
                except WebSocketDisconnect:
                    closed=True
                    break
            self.assertTrue(closed)


if __name__ == '__main__': unittest.main()
