import zipfile
from pathlib import PurePosixPath
from urllib.parse import urlsplit
from xml.etree import ElementTree

from PyPDF2 import PdfReader
from helpers.jobs.job_helper import TaskError


def parse_xml(data):
    if b'<!DOCTYPE' in data.upper() or b'<!ENTITY' in data.upper():
        raise TaskError('unsupported_presentation', permanent=True)
    return ElementTree.fromstring(data)


def validate_pptx(path, max_slides):
    try:
        with zipfile.ZipFile(path) as archive:
            infos = archive.infolist()
            if len(infos) > 5000 or sum(info.file_size for info in infos) > 512 * 1024 * 1024:
                raise TaskError('presentation_limit', permanent=True)
            names = set()
            xml_bytes = 0
            for info in infos:
                name = info.filename
                parts = PurePosixPath(name).parts
                if name in names or name.startswith('/') or '\\' in name or '..' in parts or info.flag_bits & 1:
                    raise TaskError('invalid_presentation', permanent=True)
                names.add(name)
                lower = name.lower()
                if 'vbaproject' in lower or '/embeddings/' in lower or '/activex/' in lower:
                    raise TaskError('unsupported_presentation', permanent=True)
                if info.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED) or info.file_size > max(info.compress_size, 1) * 1000:
                    raise TaskError('presentation_limit', permanent=True)
                if lower.endswith(('.xml', '.rels')):
                    xml_bytes += info.file_size
                    if info.file_size > 2 * 1024 * 1024 or xml_bytes > 64 * 1024 * 1024:
                        raise TaskError('presentation_limit', permanent=True)
                    root = parse_xml(archive.read(info))
                    if lower.endswith('.rels'):
                        for relation in root:
                            target = relation.get('Target', '')
                            if relation.get('TargetMode', '').lower() == 'external' or urlsplit(target).scheme or target.startswith('//'):
                                hyperlink = relation.get('Type') in (
                                    'http://schemas.openxmlformats.org/officeDocument/2006/relationships/hyperlink',
                                    'http://purl.oclc.org/ooxml/officeDocument/relationships/hyperlink',
                                )
                                if not hyperlink or urlsplit(target).scheme.lower() not in ('http', 'https', 'mailto'):
                                    raise TaskError('unsupported_presentation', permanent=True)
            if not {'[Content_Types].xml', '_rels/.rels', 'ppt/presentation.xml'}.issubset(names):
                raise TaskError('invalid_presentation', permanent=True)
            types = parse_xml(archive.read('[Content_Types].xml'))
            if not any(item.get('PartName') == '/ppt/presentation.xml' and item.get('ContentType') ==
                       'application/vnd.openxmlformats-officedocument.presentationml.presentation.main+xml' for item in types):
                raise TaskError('invalid_presentation', permanent=True)
            root = parse_xml(archive.read('ppt/presentation.xml'))
            count = sum(1 for item in root.iter() if item.tag.rsplit('}', 1)[-1] == 'sldId')
            if count == 0:
                raise TaskError('invalid_presentation', permanent=True)
            if count > max_slides:
                raise TaskError('presentation_limit', permanent=True)
            return count
    except TaskError:
        raise
    except (OSError, ValueError, KeyError, ElementTree.ParseError, zipfile.BadZipFile, RuntimeError):
        raise TaskError('invalid_presentation', permanent=True) from None


def validate_pdf(path, expected_pages, max_bytes):
    try:
        size = path.stat().st_size
        if not 0 < size <= max_bytes:
            raise TaskError('presentation_limit', permanent=True)
        with path.open('rb') as stream:
            if stream.read(5) != b'%PDF-':
                raise TaskError('invalid_pdf', permanent=True)
            stream.seek(0)
            reader = PdfReader(stream, strict=True)
            if reader.is_encrypted or len(reader.pages) != expected_pages:
                raise TaskError('invalid_pdf', permanent=True)
        return size
    except TaskError:
        raise
    except Exception:
        raise TaskError('invalid_pdf', permanent=True) from None
