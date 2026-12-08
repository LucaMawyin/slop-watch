
import json
from pathlib import Path
from datetime import datetime, timezone
from threading import Lock

ROOT_DIR = Path(__file__).resolve().parent.parent
METADATA_PATH = ROOT_DIR / "data" / "update_metadata.json"

_metadata_lock = Lock()


def get_metadata():
    with _metadata_lock:
        if not METADATA_PATH.exists():
            return {
                "last_data_update": None,
                "last_model_update": None,
                "last_cache_warm": None,
                "data_version": None,
                "model_versions": None,
            }

        try:
            with open(METADATA_PATH, "r") as f:
                return json.load(f)

        except (json.JSONDecodeError, OSError):
            return {
                "last_data_update": None,
                "last_model_update": None,
                "last_cache_warm": None,
                "data_version": None,
                "model_versions": None,
            }


def update_metadata(**updates):
    with _metadata_lock:
        metadata = get_metadata_unlocked()

        metadata.update(updates)

        METADATA_PATH.parent.mkdir(
            parents=True,
            exist_ok=True,
        )

        temp_path = METADATA_PATH.with_suffix(".tmp")

        with open(temp_path, "w") as f:
            json.dump(metadata, f, indent=4)

        temp_path.replace(METADATA_PATH)

        return metadata


def get_metadata_unlocked():
    if not METADATA_PATH.exists():
        return {
            "last_data_update": None,
            "last_model_update": None,
            "last_cache_warm": None,
            "data_version": None,
            "model_versions": None,
        }

    try:
        with open(METADATA_PATH, "r") as f:
            return json.load(f)
    except (json.JSONDecodeError, OSError):
        return {
            "last_data_update": None,
            "last_model_update": None,
            "last_cache_warm": None,
            "data_version": None,
            "model_versions": None,
        }


def current_timestamp():
    return datetime.now(timezone.utc).isoformat()
