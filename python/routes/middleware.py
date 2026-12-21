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

    while True:

        if request.url.path.endswith("/score"):
            version = get_data_version()
        else:
            version = get_request_cache_version(request)

        slot = get_dataset_slot(version)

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

    # Log data/model/cache state for request
    log_request_data_state(
        request,
        version,
        slot,
    )

    # Request initially owns reader lease
    request.state.dataset_reader_released = False


    try:
        response = await call_next(request)
        return response

    finally:

        if not request.state.dataset_reader_released:
            await run_in_threadpool(
                release_dataset_reader,
                slot,
            )

