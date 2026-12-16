
from fastapi import Request

from services.cache import get_model_versions
from services.update_metadata import get_metadata


def log_request_data_state(request: Request, version: int, slot: str):

    try:
        metadata = get_metadata() or {}

        model_versions = get_model_versions(version) or {}

        last_data_update = metadata.get("last_data_update", "Unknown")
        last_model_update = metadata.get("last_model_update", "Unknown")
        last_cache_warm = metadata.get("last_cache_warm", "Unknown")

        print(
            f"[REQUEST STATE] {request.method} {request.url.path}\n"
            f"  Cache Version:  {version}\n"
            f"  Dataset Slot:   {slot}\n"
            f"  Data Updated:   {last_data_update}\n"
            f"  Models Updated: {last_model_update}\n"
            f"  Cache Warmed:   {last_cache_warm}\n"
            f"\n{'-' * 65}\n",
            flush=True,
        )

    except Exception as exc:
        # Metadata logging must never interfere with API requests.
        print(
            f"[REQUEST STATE] Failed to retrieve metadata: {exc}\n"
            f"\n{'-' * 65}\n",
            flush=True,
        )

