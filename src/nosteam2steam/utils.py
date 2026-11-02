"""General-purpose utilities, cryptographic hashing, and execution wrappers."""

from concurrent.futures import ThreadPoolExecutor
from functools import wraps
import hashlib
import logging
import os
from pathlib import Path

from nosteam2steam.atomic import atomic_write
from nosteam2steam import ui

logger = logging.getLogger(__name__)



def compute_hash(path, max_workers=None, size_threshold=100 * 1024 * 1024):
    """Calculates BLAKE2b/SHA digest hash for a file or directory tree."""
    path = Path(path)
    try:
        if path.is_file():
            return _hash_file(path, size_threshold)
        elif path.is_dir():
            return _hash_dir(path, max_workers, size_threshold)
    except Exception as e:
        logger.error(f"Error calculating hash: {path} - {str(e)}")
        return None


def _hash_file(file_path, size_threshold, sample_size=1 * 1024 * 1024):
    hasher = hashlib.blake2b(digest_size=32)
    try:
        stat = file_path.stat()
        file_size = stat.st_size

        with open(file_path, "rb") as f:
            if file_size <= size_threshold:
                for block in iter(lambda: f.read(128 * 1024), b""):
                    hasher.update(block)
            else:
                hasher.update(f.read(sample_size))
                num_blocks = 4
                step = max((file_size - sample_size) // num_blocks, sample_size)
                for i in range(1, num_blocks + 1):
                    f.seek(i * step)
                    hasher.update(f.read(sample_size))
                hasher.update(str(file_size).encode())

        return hasher.hexdigest()
    except Exception as e:
        logger.error(f"Error processing {file_path}: {str(e)}")
        return None


def _hash_dir(dir_path, max_workers=None, size_threshold=150 * 1024 * 1024):
    hasher = hashlib.blake2b(digest_size=32)
    files = []

    for root, _subdirs, filenames in os.walk(dir_path):
        for fname in filenames:
            full_path = Path(root) / fname
            try:
                stat = full_path.stat()
                files.append((full_path, stat.st_size))
            except Exception:
                continue

    files.sort(key=lambda x: str(x[0]))

    def process_file(file_item):
        file_path, file_size = file_item
        file_hasher = hashlib.blake2b(digest_size=32)
        try:
            with open(file_path, "rb") as f:
                if file_size <= size_threshold:
                    for block in iter(lambda: f.read(128 * 1024), b""):
                        file_hasher.update(block)
                else:
                    sample_size = 1 * 1024 * 1024
                    file_hasher.update(f.read(sample_size))
                    f.seek(file_size // 3)
                    file_hasher.update(f.read(sample_size))
                    f.seek(2 * file_size // 3)
                    file_hasher.update(f.read(sample_size))
                    try:
                        f.seek(-sample_size, 2)
                        file_hasher.update(f.read())
                    except OSError:
                        pass
                    file_hasher.update(str(file_size).encode())

            return file_hasher.digest()
        except Exception:
            return b"\x00" * 32

    with ThreadPoolExecutor(max_workers=max_workers or os.cpu_count()) as executor:
        for file_hash in executor.map(process_file, files):
            hasher.update(file_hash)

    return hasher.hexdigest()


def with_progress(title, message):
    """Decorator to display pulsating progress window during function execution with multi-backend support."""

    def decorator(func):
        @wraps(func)
        def wrapper(*args, **kwargs):
            text_val = str(message(*args, **kwargs)) if callable(message) else str(message)
            with ui.progress_dialog(title=str(title), text=text_val, pulsate=True):
                return func(*args, **kwargs)

        return wrapper

    return decorator


__all__ = [
    "atomic_write",
    "compute_hash",
    "with_progress",
]
