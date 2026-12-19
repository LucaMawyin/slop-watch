from fastapi.responses import JSONResponse

from services.version import (
    get_data_version,
)
from services.cache import (
    get_model_versions
)

def version():
    active_version = get_data_version()
    model_versions = get_model_versions(active_version)

    print(
        f"VERSION REQUEST: Active version = {active_version}"
        f"\n\n{'-' * 65}\n",
        flush=True,
    )

    return JSONResponse(
        content={
            "version": str(active_version),
            "model_versions": model_versions,
        },
        headers={
            "Cache-Control": "no-store",
            "Cloudflare-CDN-Cache-Control": "no-store",
        }
    )
