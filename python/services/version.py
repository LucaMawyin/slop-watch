import time
from fastapi import Request
import os

from services.cache import (
    get_active_version,
    set_active_version,
)

def get_data_version():
    return get_active_version()


def generate_data_version():
    return time.time_ns()


def set_data_version(version: int):
    set_active_version(version)


def get_request_cache_version(request: Request):

    provided_secret = request.headers.get("X-Cache-Warm-Key")
    expected_secret = os.environ.get("CACHE_WARM_KEY")

    candidate_version = request.query_params.get("version")

    authorized = (
        expected_secret
        and provided_secret == expected_secret
    )

    if authorized and candidate_version:
        try:
            version = int(candidate_version)

            print(
                f"[CACHE VERSION] Candidate {version}\n",
                f"\n{'-' * 65}\n",
                flush=True,
            )

            return version

        except ValueError:
            pass

    version = get_data_version()

    print(
        f"[CACHE VERSION] Active {version}\n",
        f"\n{'-' * 65}\n",
        flush=True,
    )

    return version
