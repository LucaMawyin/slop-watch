from fastapi import Request
from starlette.concurrency import run_in_threadpool

from services.cache import (
    is_authorized_cache_warm,
    get_dataset_slot
)
from services.version import (
    get_data_version,
    get_request_cache_version
)
from services.dataset import (
    acquire_dataset_reader,
    release_dataset_reader,
)
from services.log import log_request_data_state

async def dataset_reader_middleware(request: Request, call_next):

    is_cache_warm = is_authorized_cache_warm(request)

    is_games_endpoint = (
        request.url.path.endswith("/api/games")
        and request.method == "GET"
        and not is_cache_warm
    )

    while True:

        if request.url.path.endswith("/score"):
            version = get_data_version()
        else:
            version = get_request_cache_version(request)

        slot = get_dataset_slot(version)

        # Skip the reader lock for normal games requests.
        # The games route will acquire it later if cache misses
        # require reading the processed CSV.
        if is_games_endpoint:
            break

        await run_in_threadpool(
            acquire_dataset_reader,
            slot,
        )

        if is_cache_warm or get_data_version() == version:
            break

        await run_in_threadpool(
            release_dataset_reader,
            slot,
        )

    request.state.cache_version = version
    request.state.dataset_slot = slot

    # Games requests do not own a reader lease at this point.
    request.state.dataset_reader_released = is_games_endpoint

    log_request_data_state(
        request,
        version,
        slot,
    )

    try:
        return await call_next(request)

    finally:

        if not request.state.dataset_reader_released:
            await run_in_threadpool(
                release_dataset_reader,
                slot,
            )

            request.state.dataset_reader_released = True

