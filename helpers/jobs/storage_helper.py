import shutil


def storage_status(path):
    try:
        usage = shutil.disk_usage(path)
        return {'free_bytes': usage.free, 'total_bytes': usage.total}
    except OSError:
        return {'free_bytes': None, 'total_bytes': None}
