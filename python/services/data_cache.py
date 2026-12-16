
from pathlib import Path
from collections import OrderedDict
from threading import RLock
import pandas as pd
import json


MAX_CACHE_SIZE = 30

_cache = OrderedDict()
_cache_lock = RLock()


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

    dtype_key = json.dumps(
        _normalize_dtype(dtype),
        sort_keys=True,
    ) if dtype is not None else None

    cache_key = (
        str(path),
        stat.st_mtime_ns,
        stat.st_size,
        dtype_key,
    )

    with _cache_lock:

        if cache_key in _cache:
            _cache.move_to_end(cache_key)
            return _cache[cache_key]

        normalized_dtype = (
            json.loads(dtype_key)
            if dtype_key is not None
            else None
        )

        df = pd.read_csv(
            path,
            dtype=normalized_dtype,
        )

        _cache[cache_key] = df

        while len(_cache) > MAX_CACHE_SIZE:
            _cache.popitem(last=False)

        return df


def clear_processed_cache(path=None):
    with _cache_lock:

        # Clear everything when no path is supplied.
        if path is None:
            _cache.clear()
            return

        target_path = str(Path(path).resolve())

        # Remove only entries belonging to this dataset.
        keys_to_remove = [
            key
            for key in _cache
            if key[0] == target_path
        ]

        for key in keys_to_remove:
            del _cache[key]
