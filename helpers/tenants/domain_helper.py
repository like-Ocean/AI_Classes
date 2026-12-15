import re
from ipaddress import ip_address

LABEL = re.compile(r'[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?')


def hostname(value):
    if not value or not value.isascii() or value != value.strip():
        raise ValueError('Invalid hostname')
    value = value.lower().removesuffix('.')
    try:
        return str(ip_address(value))
    except ValueError:
        if len(value) > 253 or not all(LABEL.fullmatch(label) for label in value.split('.')):
            raise ValueError('Invalid hostname') from None
        return value


def host_header(value):
    if value.startswith('['):
        match = re.fullmatch(r'\[([0-9a-fA-F:]+)\](?::([0-9]+))?', value)
    else:
        match = re.fullmatch(r'([^:]+)(?::([0-9]+))?', value)
    if not match or (match[2] and not 0 < int(match[2]) <= 65535):
        raise ValueError('Invalid Host')
    return hostname(match[1])
