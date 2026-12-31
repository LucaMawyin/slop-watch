
from pathlib import Path
from collections import OrderedDict
from threading import RLock
import pandas as pd
import json


MAX_CACHE_SIZE = 30

_cache = OrderedDict()
_cache_lock = RLock()

# Prevent duplicate CSV loads for the same dataset/dtype
_load_locks = {}
_load_locks_lock = RLock()


def _normalize_dtype(dtype):
    if dtype is None:
        return None

    def normalize(value):
        if value is str:
            return "str"
        if value is int:
            return "int64"
        if value is float:
            return "float64"
        if value is bool:
            return "bool"

        return str(value)

    if isinstance(dtype, dict):
        return {
            str(column): normalize(value)
            for column, value in dtype.items()
        }

    return normalize(dtype)


def get_processed_data(path, dtype=None):
    path = Path(path).resolve()
    stat = path.stat()

    dtype_key = (
        json.dumps(_normalize_dtype(dtype), sort_keys=True)
        if dtype is not None
        else None
    )

    cache_key = (
        str(path),
        stat.st_mtime_ns,
        stat.st_size,
        dtype_key,
    )

    # Fast cache lookup
    with _cache_lock:
        cached = _cache.get(cache_key)

        if cached is not None:
            _cache.move_to_end(cache_key)
            return cached

    # Get a per-cache-key loading lock
    with _load_locks_lock:
        load_lock = _load_locks.get(cache_key)

        if load_lock is None:
            load_lock = RLock()
            _load_locks[cache_key] = load_lock

    # Only one thread loads a particular dataset version
    with load_lock:

        # Another thread may have populated the cache while we waited
        with _cache_lock:
            cached = _cache.get(cache_key)

            if cached is not None:
                _cache.move_to_end(cache_key)
                return cached

        normalized_dtype = (
            json.loads(dtype_key)
            if dtype_key is not None
            else None
        )

        # Expensive disk operation happens outside the main cache lock
        df = pd.read_csv(
            path,
            dtype=normalized_dtype,
        )

        with _cache_lock:
            _cache[cache_key] = df
            _cache.move_to_end(cache_key)

            while len(_cache) > MAX_CACHE_SIZE:
                _cache.popitem(last=False)

        return df


def clear_processed_cache(path=None):
    with _cache_lock:

        if path is None:
            _cache.clear()
            return

        target_path = str(Path(path).resolve())

        keys_to_remove = [
            key
            for key in _cache
            if key[0] == target_path
        ]

        for key in keys_to_remove:
            del _cache[key]
