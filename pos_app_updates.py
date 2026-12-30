"""Owner-staged or private GitHub POS releases; no external client URLs."""
import hashlib
import json
import os
import re
import tempfile
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import Request, HTTPRedirectHandler, build_opener

from flask import jsonify, send_file

PACKAGE = 'com.clpaints.pos'
MAX_APK = 200 * 1024 * 1024
SHA = re.compile(r'[a-f0-9]{64}')
GITHUB_REPO = 'Pec634/cl-paints-pos-releases'
API_ROOT = 'https://api.github.com/repos/' + GITHUB_REPO
ASSET_HOSTS = frozenset(('release-assets.githubusercontent.com', 'objects.githubusercontent.com'))


def pinned_certificate():
    return os.environ.get('POS_RELEASE_CERT_SHA256', '').strip().lower().replace(':', '')


def valid_manifest(item, pinned):
    return (isinstance(item, dict)
            and set(item) == {'package', 'version_code', 'version_name', 'size', 'sha256', 'certificate_sha256'}
            and SHA.fullmatch(pinned)
            and item['package'] == PACKAGE and type(item['version_code']) is int
            and 0 < item['version_code'] <= 2100000000
            and isinstance(item['version_name'], str)
            and re.fullmatch(r'[0-9]+(?:\.[0-9]+){1,3}', item['version_name'])
            and type(item['size']) is int and 0 < item['size'] <= MAX_APK
            and all(isinstance(item[k], str) and SHA.fullmatch(item[k]) for k in ('sha256', 'certificate_sha256'))
            and item['certificate_sha256'] == pinned)


def current_release():
    path = os.environ.get('POS_RELEASE_DIRECTORY', '')
    pinned = pinned_certificate()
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
        if not valid_manifest(item, pinned) or artifact.stat().st_size != item['size']:
            return None
        with artifact.open('rb') as file:
            if hashlib.file_digest(file, 'sha256').hexdigest() != item['sha256']:
                return None
        return item, artifact
    except (OSError, ValueError, TypeError, AttributeError, KeyError):
        return None


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _github_open(url, token=None, accept='application/vnd.github+json'):
    # Credentials go only to this fixed GitHub API origin, never to a CDN.
    headers = {'Accept': accept, 'User-Agent': 'CL-Paints-POS-Update'}
    if token:
        if not url.startswith(API_ROOT + '/') and url != API_ROOT:
            raise ValueError('Untrusted GitHub API URL')
        headers['Authorization'] = 'Bearer ' + token
        headers['X-GitHub-Api-Version'] = '2022-11-28'
    return build_opener(NoRedirect()).open(Request(url, headers=headers), timeout=20)


def _api_json(path, token):
    with _github_open(API_ROOT + path, token) as response:
        raw = response.read(131073)
    if len(raw) > 131072:
        raise ValueError('Oversized GitHub response')
    return json.loads(raw)


def _asset_open(asset_id, token):
    if type(asset_id) is not int or asset_id <= 0:
        raise ValueError('Invalid GitHub asset id')
    url = f'{API_ROOT}/releases/assets/{asset_id}'
    try:
        return _github_open(url, token, 'application/octet-stream')
    except HTTPError as err:
        location = err.headers.get('Location', '')
        code = err.code
        err.close()
        if code not in (302, 303, 307, 308):
            raise
        target = urlsplit(location)
        if (target.scheme != 'https' or target.hostname not in ASSET_HOSTS or
                target.username or target.password or target.port not in (None, 443)):
            raise ValueError('Untrusted GitHub asset redirect')
        return _github_open(location, accept='application/octet-stream')


def github_release(token):
    pinned = pinned_certificate()
    if not token or not SHA.fullmatch(pinned):
        return None
    try:
        repo = _api_json('', token)
        if repo.get('private') is not True or repo.get('full_name', '').casefold() != GITHUB_REPO.casefold():
            return None
        release = _api_json('/releases/latest', token)
        if release.get('draft') is not False or release.get('prerelease') is not False:
            return None
        assets = release.get('assets', [])
        manifests = [a for a in assets if a.get('name') == 'release.json']
        packages = [a for a in assets if a.get('name') == 'pos-release.apk']
        if len(manifests) != 1 or len(packages) != 1:
            return None
        manifest, package = manifests[0], packages[0]
        if (manifest.get('state') != 'uploaded' or package.get('state') != 'uploaded'
                or type(manifest.get('size')) is not int or not 0 < manifest['size'] <= 4096
                or type(package.get('id')) is not int or package['id'] <= 0):
            return None
        with _asset_open(manifest['id'], token) as response:
            raw = response.read(4097)
        if len(raw) != manifest['size'] or len(raw) > 4096:
            return None
        if manifest.get('digest') != 'sha256:' + hashlib.sha256(raw).hexdigest():
            return None
        item = json.loads(raw)
        if (not valid_manifest(item, pinned) or
                release.get('tag_name') != f"pos-{item['version_code']}-{item['version_name']}" or
                type(package.get('size')) is not int or package['size'] != item['size'] or
                package.get('digest') != 'sha256:' + item['sha256']):
            return None
        return item, package['id']
    except (OSError, URLError, ValueError, TypeError, AttributeError, KeyError):
        return None


def github_apk(item, asset_id, token):
    # Spool to temporary disk and verify every byte before advertising a download.
    # No permanent APK storage or credentials on the Android device.
    try:
        file = tempfile.TemporaryFile(mode='w+b')
    except OSError:
        return None
    try:
        digest = hashlib.sha256()
        size = 0
        with _asset_open(asset_id, token) as response:
            while True:
                chunk = response.read(1024 * 1024)
                if not chunk:
                    break
                size += len(chunk)
                if size > item['size'] or size > MAX_APK:
                    raise ValueError('Oversized APK')
                digest.update(chunk)
                file.write(chunk)
        if size != item['size'] or digest.hexdigest() != item['sha256']:
            raise ValueError('APK digest mismatch')
        file.seek(0)
        return file
    except (OSError, URLError, ValueError):
        file.close()
        return None


def register(app, admin_required):
    @app.get('/admin/pos/app-update/manifest')
    @admin_required
    def pos_app_update_manifest():
        token = os.environ.get('POS_RELEASE_GITHUB_TOKEN', '').strip()
        release = github_release(token) if token else current_release()
        response = jsonify(release[0] if release else {'available': False})
        response.headers['Cache-Control'] = 'private, no-store'
        return response

    @app.get('/admin/pos/app-update/apk/<int:version>')
    @admin_required
    def pos_app_update_download(version):
        token = os.environ.get('POS_RELEASE_GITHUB_TOKEN', '').strip()
        release = github_release(token) if token else current_release()
        file = None
        if release and release[0]['version_code'] == version:
            file = github_apk(release[0], release[1], token) if token else release[1]
        if file is None:
            response = jsonify(error='No matching verified release is available.')
            response.status_code = 404
        else:
            response = send_file(file, mimetype='application/vnd.android.package-archive',
                                 as_attachment=True, download_name='CL-Paints-POS.apk', conditional=False)
            if token:
                response.headers['Content-Length'] = str(release[0]['size'])
                response.call_on_close(file.close)
        response.headers['Cache-Control'] = 'private, no-store'
        response.headers['X-Content-Type-Options'] = 'nosniff'
        return response
