import hashlib
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from datetime import datetime,timezone
import test_staff_portal_integration as fixtures

main=fixtures.main
URL='/admin/pos/app-update/manifest'
DOWNLOAD='/admin/pos/app-update/apk/10'
HEADERS={'Accept':'application/json'}


class PosAppUpdatesTest(unittest.TestCase):
    def setUp(self):
        self.fixture=fixtures.StaffPortalIntegrationTest()
        self.fixture.setUp()
        self.client=self.fixture.client
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name)
        self.config=patch.dict(os.environ, {'POS_RELEASE_DIRECTORY':str(self.root),'POS_RELEASE_CERT_SHA256':'a'*64})
        self.config.start()
        self.addCleanup(self.config.stop)
        self.apk=b'not a real APK: fixture only'
        self.item=dict(package='com.clpaints.pos',version_code=10,version_name='0.3.7',
                       size=len(self.apk),sha256=hashlib.sha256(self.apk).hexdigest(),certificate_sha256='a'*64)
        (self.root/'pos-release.apk').write_bytes(self.apk)
        self.save()
    def save(self):
        (self.root/'release.json').write_text(json.dumps(self.item))
    def tearDown(self):
        self.fixture.tearDown()
    def test_private_routes_authorized_and_no_session_extension(self):
        self.assertEqual(self.client.get(URL,headers=HEADERS).status_code,401)
        self.fixture.grants('bookings')
        self.assertEqual(self.client.get(URL,headers=HEADERS).status_code,403)
        self.fixture.grants('pos')
        with self.client.session_transaction() as state:
            before=state['pos_last_activity']
        response=self.client.get(URL,headers=HEADERS)
        self.assertEqual(response.json,self.item)
        self.assertIn('no-store',response.headers['Cache-Control'])
        apk=self.client.get(DOWNLOAD,headers=HEADERS)
        self.assertEqual(apk.data,self.apk)
        self.assertIn('no-store',apk.headers['Cache-Control'])
        self.assertEqual(self.client.get(DOWNLOAD.replace('/10','/11'),headers=HEADERS).status_code,404)
        with self.client.session_transaction() as state:
            self.assertEqual(state['pos_last_activity'],before)
    def test_invalid_metadata_and_missing_release_never_advertised(self):
        self.fixture.grants('pos')
        for key,value in [('package','com.clpaints.pos.preview'),('sha256','x'),('sha256','b'*64),('size',1),('version_code',True),('certificate_sha256','x'),('certificate_sha256','b'*64),('url','https://evil.test')]:
            old=self.item.copy();self.item[key]=value;self.save()
            self.assertEqual(self.client.get(URL,headers=HEADERS).json,{'available':False})
            self.assertEqual(self.client.get(DOWNLOAD,headers=HEADERS).status_code,404)
            self.item=old
        self.save()
        (self.root/'pos-release.apk').unlink()
        self.assertEqual(self.client.get(URL,headers=HEADERS).json,{'available':False})
    def test_unconfigured_and_owner_no_session_extension(self):
        admin=main.app.test_client()
        before=datetime.now(timezone.utc).timestamp()-10
        with admin.session_transaction() as state:state.update(admin_authenticated=True,admin_last_activity=before)
        with patch.dict(os.environ,{'POS_RELEASE_DIRECTORY':''}):
            self.assertEqual(admin.get(URL,headers=HEADERS).json,{'available':False})
        with admin.session_transaction() as state:self.assertEqual(state['admin_last_activity'],before)
