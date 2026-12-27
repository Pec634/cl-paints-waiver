"""Build manifest from verified APK metadata and owner-pinned signing cert."""
import hashlib
import json
import os
import re
import sys
from pathlib import Path


def manifest(apk, verification, package_details, expected):
    fingerprints = re.findall(r'^Signer #\d+ certificate SHA-256 digest: ([0-9a-fA-F]{64})$', verification, re.M)
    match = re.search(r"^package: name='([^']+)' versionCode='(\d+)' versionName='([^']+)'", package_details, re.M)
    expected = expected.strip().lower().replace(':', '')
    if len(fingerprints) != 1 or fingerprints[0].lower() != expected or not match:
        raise ValueError('Release signing verification did not match the owner-pinned certificate')
    pkg, code, name = match.groups()
    if pkg != 'com.clpaints.pos' or not 0 < int(code) <= 2100000000 or not re.fullmatch(r'[0-9]+(?:\.[0-9]+){1,3}', name):
        raise ValueError('Invalid production POS package')
    size = apk.stat().st_size
    if not 0 < size <= 200 * 1024 * 1024:
        raise ValueError('Invalid APK size')
    with apk.open('rb') as file:
        sha = hashlib.file_digest(file, 'sha256').hexdigest()
    return dict(package=pkg, version_code=int(code), version_name=name, size=size, sha256=sha, certificate_sha256=expected)


if __name__ == '__main__':
    apk, verified, details, output = map(Path, sys.argv[1:])
    result = manifest(apk, verified.read_text(), details.read_text(), os.environ['EXPECTED_CERT'])
    output.write_text(json.dumps(result, indent=2)+'\n')
