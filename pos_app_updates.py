"""Owner-staged private POS release files. No externally supplied URL or filename."""
import hashlib
import json
import os
import re
from pathlib import Path
from flask import jsonify, send_file

PACKAGE = 'com.clpaints.pos'
MAX_APK = 200 * 1024 * 1024
SHA = re.compile(r'[a-f0-9]{64}')


def current_release():
    path = os.environ.get('POS_RELEASE_DIRECTORY', '')
    pinned = os.environ.get('POS_RELEASE_CERT_SHA256', '').strip().lower().replace(':', '')
    if not path or not Path(path).is_absolute() or not SHA.fullmatch(pinned):
        return None
    root = Path(path)
    try:
        manifest = root / 'release.json'
        artifact = root / 'pos-release.apk'
        if manifest.is_symlink() or artifact.is_symlink() or not artifact.is_file() or not manifest.is_file():
            return None
        if manifest.stat().st_size > 4096:
            return None
        item = json.loads(manifest.read_text('utf-8'))
        if set(item) != {'package', 'version_code', 'version_name', 'size', 'sha256', 'certificate_sha256'}:
            return None
        if (item['package'] != PACKAGE or type(item['version_code']) is not int
                or not 0 < item['version_code'] <= 2100000000
                or not isinstance(item['version_name'], str)
                or not re.fullmatch(r'[0-9]+(?:\.[0-9]+){1,3}', item['version_name'])
                or type(item['size']) is not int or not 0 < item['size'] <= MAX_APK
                or artifact.stat().st_size != item['size']
                or not all(isinstance(item[k], str) and SHA.fullmatch(item[k]) for k in ('sha256','certificate_sha256'))):
            return None
        if item['certificate_sha256'] != pinned:
            return None
        with artifact.open('rb') as file:
            if hashlib.file_digest(file, 'sha256').hexdigest() != item['sha256']:
                return None
        return item, artifact
    except (OSError, ValueError, TypeError, AttributeError, KeyError):
        return None


def register(app, admin_required):
    @app.get('/admin/pos/app-update/manifest')
    @admin_required
    def pos_app_update_manifest():
        release = current_release()
        response = jsonify(release[0] if release else {'available': False})
        response.headers['Cache-Control'] = 'private, no-store'
        return response

    @app.get('/admin/pos/app-update/apk/<int:version>')
    @admin_required
    def pos_app_update_download(version):
        release = current_release()
        if not release or release[0]['version_code'] != version:
            response = jsonify(error='No matching release is available.')
            response.status_code = 404
        else:
            response = send_file(release[1], mimetype='application/vnd.android.package-archive',
                                 as_attachment=True, download_name='CL-Paints-POS.apk', conditional=False)
        response.headers['Cache-Control'] = 'private, no-store'
        response.headers['X-Content-Type-Options'] = 'nosniff'
        return response
