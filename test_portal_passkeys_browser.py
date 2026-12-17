"""Real browser WebAuthn ceremonies using an isolated virtual authenticator."""
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import tempfile
import threading
import time
import unittest
from urllib.request import urlopen
from unittest.mock import patch
from werkzeug.serving import make_server, WSGIRequestHandler
import test_portal_passkeys as fixtures

main = fixtures.main

EDGE = Path(os.environ.get('PROGRAMFILES(X86)', 'C:/Program Files (x86)'))/'Microsoft/Edge/Application/msedge.exe'


class QuietRequests(WSGIRequestHandler):
    def log(self, *args, **kwargs):
        pass


@unittest.skipUnless(EDGE.is_file() and importlib.util.find_spec('websocket'), 'Edge and test-only websocket-client are required')
class PasskeyBrowserTest(unittest.TestCase):
    def test_app_uses_browser_handoff_without_calling_webview_credentials(self):
        from test_native_form_browser import NativeFormBrowserTest
        markup=b'''<!doctype html><html><head></head><body><div data-passkey-controls>
        <button hidden data-passkey-action data-operation="signin" data-role="owner" data-passkey-screen="admin_owner_login" data-browser-start="/auth/app/begin" data-csrf="test">Sign in with a passkey</button><p data-passkey-status></p></div>
        <script src="/static/portal-passkeys.js" defer></script></body></html>'''
        NativeFormBrowserTest.browser(self,markup, '''
            document.querySelector('[data-passkey-action]').click();
            await new Promise(resolve=>setTimeout(resolve,0));
            assert(location.hash==='#secure-browser','App did not request secure browser sign-in');
            assert(window.handoff.role==='owner','Wrong role sent to browser sign-in');
            assert(window.handoff.screen==='admin_owner_login','App handoff must carry the original screen');
            assert(window.handoffCalls===1,'App must initiate one browser sign-in');
        ''',setup="Object.defineProperty(navigator,'userAgent',{get:()=> 'CLPaintsAndroid/0.3 CLPaintsBrowserAuth/1'});Object.defineProperty(navigator,'credentials',{value:undefined});window.PublicKeyCredential=undefined;window.handoffCalls=0;window.fetch=async(url,options)=>{window.handoffCalls++;window.handoff=JSON.parse(options.body);if(url!=='/auth/app/begin')throw Error('Wrong endpoint');return {ok:true,json:async()=>({next:'#secure-browser'})};};")

    def test_credential_manager_failure_has_safe_actionable_details(self):
        from test_native_form_browser import NativeFormBrowserTest
        markup=b'''<!doctype html><html><head></head><body><div data-passkey-controls>
        <button hidden data-passkey-action data-operation="enrol" data-start="/start" data-finish="/finish" data-csrf="test">Add a passkey</button><p data-passkey-status role="status"></p></div>
        <script src="/static/portal-passkeys.js" defer></script></body></html>'''
        NativeFormBrowserTest.browser(self,markup, '''
            document.querySelector('[data-passkey-action]').click();
            await new Promise(resolve=>setTimeout(resolve,0));
            assert(document.querySelector('[data-passkey-status]').textContent.includes('Android Credential Manager could not finish'),'Manager error needs useful guidance');
            const details=document.querySelector('[data-passkey-error-details]').textContent;
            assert(details.includes('NotReadableError')&&details.includes('saving passkey on device'),'Error must identify the failing stage');
            assert(!details.includes('c2VjcmV0'),'Error details must not contain the challenge');
            assert(!document.querySelector('[data-passkey-action]').disabled,'User must be able to retry');
        ''',setup="window.PublicKeyCredential=function(){};Object.defineProperty(navigator,'credentials',{configurable:true,value:{create:async()=>{throw new DOMException('Unknown error communicating with credential manager','NotReadableError');}}});window.fetch=async()=>({ok:true,json:async()=>({options:{challenge:'c2VjcmV0',user:{id:'dXNlcg'}}})});")

    def test_all_roles_create_and_sign_in_with_browser_credentials(self):
        import websocket
        fixture=fixtures.PortalPasskeysTest();fixture.setUp()
        server=make_server('127.0.0.1',0,main.app,threaded=True,ssl_context='adhoc',request_handler=QuietRequests)
        origin=f'https://localhost:{server.server_port}'
        thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
        process=None;connection=None
        try:
            with patch.dict(os.environ,PASSKEY_ORIGIN=origin), tempfile.TemporaryDirectory(prefix='clpaints-passkey-browser-') as directory:
                # Only this isolated localhost test browser trusts the disposable TLS certificate.
                process=subprocess.Popen([str(EDGE),'--headless','--disable-gpu','--no-first-run','--no-default-browser-check',
                    '--ignore-certificate-errors','--remote-debugging-port=0','--remote-allow-origins=http://localhost',
                    '--user-data-dir='+directory,'about:blank'],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,
                    creationflags=subprocess.CREATE_NO_WINDOW)
                port_file=Path(directory)/'DevToolsActivePort'
                deadline=time.monotonic()+15
                while not port_file.exists() and time.monotonic()<deadline: time.sleep(.05)
                self.assertTrue(port_file.exists(),'Test browser did not start')
                port=port_file.read_text().splitlines()[0]
                with urlopen(f'http://localhost:{port}/json/list',timeout=5) as response:
                    page=next(page for page in json.load(response) if page['type']=='page')
                connection=websocket.create_connection(page['webSocketDebuggerUrl'],timeout=12,origin='http://localhost')
                sequence=0
                def command(method,params=None):
                    nonlocal sequence
                    sequence+=1;identifier=sequence
                    connection.send(json.dumps(dict(id=identifier,method=method,params=params or {})))
                    while True:
                        result=json.loads(connection.recv())
                        if result.get('id')==identifier:
                            self.assertNotIn('error',result,str(result));return result.get('result',{})
                def evaluate(expression):
                    return command('Runtime.evaluate',dict(expression=expression,returnByValue=True)).get('result',{}).get('value')
                def wait_for(expression):
                    deadline=time.monotonic()+15
                    while time.monotonic()<deadline:
                        if evaluate(expression): return
                        time.sleep(.05)
                    self.fail('Browser passkey flow timed out: '+str(evaluate("document.querySelector('[data-passkey-status]')?.textContent || document.body.innerText.slice(0,500)")))
                command('Network.enable');command('WebAuthn.enable',dict(enableUI=False))
                authenticator=command('WebAuthn.addVirtualAuthenticator',dict(options=dict(protocol='ctap2',transport='internal',
                    hasResidentKey=True,hasUserVerification=True,isUserVerified=True,automaticPresenceSimulation=True)))['authenticatorId']
                for role,path in (('client','/client/'),('staff','/admin/staff'),('owner','/admin/dashboard')):
                    with self.subTest(role=role):
                        with fixture.client.session_transaction(base_url=origin) as state:
                            from datetime import datetime
                            timestamp=datetime.utcnow().timestamp();state.clear()
                            if role=='client': state.update(client_id=fixture.account.id,client_signed_in=datetime.now().timestamp())
                            if role=='staff': state.update(pos_staff_id=fixture.staff.id,pos_signed_in_at=timestamp,pos_last_activity=timestamp)
                            if role=='owner': state.update(admin_authenticated=True,admin_signed_in_at=timestamp,admin_last_activity=timestamp)
                        cookie=fixture.client.get_cookie(main.app.config['SESSION_COOKIE_NAME'],domain='localhost')
                        command('Network.clearBrowserCookies')
                        command('Network.setCookie',dict(name=main.app.config['SESSION_COOKIE_NAME'],value=cookie.value,url=origin,secure=True,httpOnly=True))
                        if role=='owner':
                            command('Page.navigate',dict(url=origin+'/admin/dashboard'))
                            wait_for("!!document.querySelector('.admin-biometric-setup a')")
                            evaluate("document.querySelector('.admin-biometric-setup a').click()")
                        else:
                            command('Page.navigate',dict(url=origin+'/account/passkeys/'+role))
                        wait_for("document.querySelector('[data-passkey-action][data-operation=enrol]')?.hidden === false")
                        evaluate("document.querySelector('[name=passkey_name]').value='Browser test';document.querySelector('[data-passkey-action]').click()")
                        wait_for('location.pathname === '+json.dumps(path)+" && document.readyState === 'complete'")
                        self.assertEqual(main.PortalPasskey.query.filter_by(role=role).count(),1)
                        with fixture.client.session_transaction(base_url=origin) as state:
                            state.clear();state['passkey_csrf']='browser-handoff-test'
                        begin=fixture.client.post('/auth/app/begin',base_url=origin,json={'role':'client' if role=='client' else 'work'},
                            headers={'Origin':origin,'X-Passkey-CSRF':'browser-handoff-test'})
                        self.assertEqual(begin.status_code,200)
                        app_cookie=fixture.client.get_cookie(main.app.config['SESSION_COOKIE_NAME'],domain='localhost').value
                        command('Network.clearBrowserCookies')
                        command('Page.navigate',dict(url=origin+begin.get_json()['next']))
                        # The app already prompted the user to start. This secure tab must not need a second click.
                        wait_for("location.pathname === '/auth/app/redirect' && !!document.querySelector('[data-passkey-app-return]')")
                        callback=evaluate("document.querySelector('[data-passkey-app-return]').dataset.passkeyAppReturn")
                        self.assertTrue(callback.startswith('intent://passkey?'))
                        self.assertIn('package=com.clpaints.client.preview;end',callback)
                        callback=callback.split('#Intent;',1)[0]
                        # Simulate Android opening the callback in the original
                        # WebView cookie store, distinct from the browser's store.
                        command('Network.clearBrowserCookies')
                        command('Network.setCookie',dict(name=main.app.config['SESSION_COOKIE_NAME'],value=app_cookie,url=origin,secure=True,httpOnly=True))
                        command('Page.navigate',dict(url=origin+'/auth/app/complete?'+callback.split('?',1)[1]))
                        wait_for('location.pathname === '+json.dumps(path)+" && document.readyState === 'complete'")
                        self.assertGreater(main.PortalPasskey.query.filter_by(role=role).one().sign_count,0)
                        command('WebAuthn.clearCredentials',dict(authenticatorId=authenticator))
                connection.close();connection=None
                process.terminate();process.wait(timeout=10);process=None
        finally:
            if connection: connection.close()
            if process: process.terminate();process.wait(timeout=10)
            server.shutdown();thread.join(timeout=5);server.server_close()
            fixture.tearDown()


if __name__=='__main__': unittest.main()
