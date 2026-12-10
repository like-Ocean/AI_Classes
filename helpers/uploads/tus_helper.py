import base64
import binascii
import hashlib
import re
from email.utils import format_datetime
from pathlib import Path
from fastapi import HTTPException


def nonnegative_integer(value, name):
    if value is None or not re.fullmatch(r'[0-9]{1,20}', value):
        raise HTTPException(400, f'{name} must be a non-negative integer')
    return int(value)


def parse_metadata(value, config):
    if not value or len(value) > 8192:
        raise HTTPException(400, 'Upload-Metadata must include filename and sha256')
    metadata, decoded = {}, {}
    try:
        for item in value.split(','):
            fields = item.strip().split(' ')
            if len(fields) > 2 or not re.fullmatch(r'[A-Za-z0-9_.-]{1,64}', fields[0]) or fields[0] in metadata:
                raise ValueError('Invalid metadata')
            key, encoded = fields[0], fields[1] if len(fields) == 2 else ''
            data = base64.b64decode(encoded, validate=True)
            metadata[key] = base64.b64encode(data).decode('ascii')
            if key in ('filename', 'filetype', 'sha256'):
                decoded[key] = data.decode('utf-8')
        filename, sha256 = decoded['filename'], decoded['sha256'].lower()
        if (not filename.strip() or len(filename) > 255 or '/' in filename or '\\' in filename or
            any(ord(char) < 32 or ord(char) == 127 for char in filename)):
            raise ValueError('Invalid filename')
        if not re.fullmatch(r'[a-f0-9]{64}', sha256):
            raise ValueError('Invalid SHA-256')
        mime_type = decoded.get('filetype', 'application/octet-stream')
        if len(mime_type) > 100 or not re.fullmatch(r'[A-Za-z0-9!#$&^_.+-]+/[A-Za-z0-9!#$&^_.+-]+', mime_type):
            raise ValueError('Invalid MIME type')
    except (ValueError, KeyError, UnicodeError, binascii.Error):
        raise HTTPException(400, 'Invalid upload metadata; filename, MIME type and SHA-256 must be valid') from None
    if Path(filename).suffix.lower() not in config.ALLOWED_EXTENSIONS:
        raise HTTPException(400, 'File extension is not allowed')
    return filename, mime_type, sha256, metadata


def parse_checksum(value):
    if value is None:
        return None
    try:
        algorithm, encoded = value.split(' ')
        if algorithm not in ('sha1', 'sha256'):
            raise ValueError('Unsupported checksum')
        digest = base64.b64decode(encoded, validate=True)
        if len(digest) != hashlib.new(algorithm).digest_size:
            raise ValueError('Invalid checksum length')
        return algorithm, digest
    except (ValueError, binascii.Error):
        raise HTTPException(400, 'Upload-Checksum must use sha1 or sha256 with a Base64 digest') from None


def upload_headers(session):
    headers = {'Upload-Offset': str(session.uploaded_bytes), 'Upload-Length': str(session.total_bytes),
               'Upload-Metadata': ','.join(f'{key} {value}'.rstrip() for key, value in session.upload_metadata.items())}
    if session.status != 'completed':
        headers['Upload-Expires'] = format_datetime(session.expires_at, usegmt=True)
    return headers


def tus_openapi(*, creation=False, patch=False):
    parameters = [{'name': 'Tus-Resumable', 'in': 'header', 'required': True,
                   'schema': {'type': 'string', 'enum': ['1.0.0'], 'default': '1.0.0'}}]
    if creation:
        parameters += [
            {'name': 'Upload-Length', 'in': 'header', 'required': True, 'schema': {'type': 'integer', 'minimum': 0}},
            {'name': 'Upload-Metadata', 'in': 'header', 'required': True, 'schema': {'type': 'string'},
             'description': 'Comma-separated Base64 values: filename and sha256 (64 hex characters) are required; filetype is optional.'},
        ]
    if patch:
        parameters += [
            {'name': 'Upload-Offset', 'in': 'header', 'required': True, 'schema': {'type': 'integer', 'minimum': 0}},
            {'name': 'Upload-Checksum', 'in': 'header', 'required': False, 'schema': {'type': 'string'},
             'description': 'Optional sha1 or sha256 followed by a space and the Base64 digest of this chunk.'},
        ]
    result = {'parameters': parameters}
    if patch:
        result['requestBody'] = {'required': True, 'content': {
            'application/offset+octet-stream': {'schema': {'type': 'string', 'format': 'binary'}}}}
    return result
