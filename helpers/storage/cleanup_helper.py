import heapq
import os
from pathlib import Path
import stat


def validate_storage_roots(config):
    roots = [Path(path).resolve() for path in
             (config.UPLOAD_DIR, config.UPLOAD_STAGING_DIR, config.PROCESSED_DIR)]
    current = Path.cwd().resolve()
    for root in roots:
        if current.is_relative_to(root) or root == Path(root.anchor):
            raise ValueError('Storage root contains the application directory')
        if any(root != other and (root.is_relative_to(other) or other.is_relative_to(root)) for other in roots):
            raise ValueError('Storage roots must not overlap')
    if len(set(roots)) != len(roots):
        raise ValueError('Storage roots must be distinct')


def old_files(root, directories, protected, cutoff, limit):
    root = Path(root).resolve()

    def candidates():
        for name in directories:
            directory = root / name
            if directory.is_symlink() or not directory.is_dir():
                continue
            with os.scandir(directory) as entries:
                for entry in entries:
                    path = Path(entry.path)
                    if entry.name in ('.storage.lock', 'lock') or path in protected:
                        continue
                    try:
                        info = entry.stat(follow_symlinks=False)
                        if stat.S_ISREG(info.st_mode) and info.st_mtime < cutoff:
                            yield info.st_mtime, str(path)
                    except FileNotFoundError:
                        continue

    return [Path(path) for _, path in heapq.nsmallest(limit, candidates())]


def remove_old_files(paths, cutoff):
    removed, size = 0, 0
    for path in paths:
        try:
            info = path.lstat()
            if stat.S_ISREG(info.st_mode) and info.st_mtime < cutoff:
                path.unlink()
                removed += 1
                size += info.st_size
        except FileNotFoundError:
            pass
    return removed, size


def staging_directories(root, cutoff, limit):
    root = Path(root).resolve()
    if not root.is_dir():
        return []
    def candidates():
        with os.scandir(root) as entries:
            for entry in entries:
                if not entry.is_dir(follow_symlinks=False):
                    continue
                with os.scandir(entry.path) as children:
                    for child in children:
                        if child.name == 'lock':
                            continue
                        try:
                            info = child.stat(follow_symlinks=False)
                            if stat.S_ISREG(info.st_mode) and info.st_mtime < cutoff:
                                yield Path(entry.path)
                                break
                        except FileNotFoundError:
                            continue
    return heapq.nsmallest(limit, candidates())
