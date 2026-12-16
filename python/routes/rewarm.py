import os
import traceback
from fastapi import Request, HTTPException


from lock import lock
from services.version import(
    get_data_version,
    generate_data_version,
    set_data_version
)
from services.cache import (
    get_model_versions,
    get_dataset_slot,
    set_dataset_slot,
    set_model_versions,
    warm_cache,
)
from services.dataset import (
    validate_dataset_slot,
)


def rewarm_cache_route(request: Request):

    supplied_secret = request.headers.get("X-Update-Secret")
    expected_secret = os.getenv("UPDATE_KEY")

    if not expected_secret or supplied_secret != expected_secret:
        raise HTTPException(
            status_code=401,
            detail="Unauthorized",
        )

    with lock:

        try:
            # ---------------------------------
            # GET CURRENT ACTIVE DATA AND MODELS
            # ---------------------------------

            active_version = get_data_version()
            active_slot = get_dataset_slot(active_version)

            model_versions = get_model_versions(active_version)

            if not model_versions:
                raise RuntimeError(
                    "No model versions registered for active version"
                )

            print(
                f"REWARM: Using active dataset slot {active_slot}",
                flush=True,
            )

            print(
                f"REWARM: Using existing models {model_versions}",
                flush=True,
            )

            # ---------------------------------
            # VALIDATE EXISTING DATA
            # ---------------------------------

            validate_dataset_slot(active_slot)

            # ---------------------------------
            # CREATE NEW CACHE VERSION
            # ---------------------------------

            candidate_version = generate_data_version()

            set_dataset_slot(
                candidate_version,
                active_slot,
            )

            set_model_versions(
                candidate_version,
                model_versions,
            )

            print(
                f"REWARM: Starting cache warm for {candidate_version}",
                flush=True,
            )

            # ---------------------------------
            # WARM CACHE
            # ---------------------------------

            warmed = warm_cache(candidate_version)

            if not warmed:
                raise HTTPException(
                    status_code=500,
                    detail={
                        "success": False,
                        "message": (
                            "Cache warming failed. "
                            "Previous version remains active."
                        ),
                        "candidate_version": str(candidate_version),
                        "active_version": str(active_version),
                    },
                )

            # ---------------------------------
            # ACTIVATE NEW CACHE VERSION
            # ---------------------------------

            set_data_version(candidate_version)

            print(
                f"REWARM SUCCESSFUL: {candidate_version}",
                flush=True,
            )

            return {
                "success": True,
                "message": "Cache successfully rewarmed without updating data or models.",
                "previous_version": str(active_version),
                "active_version": str(candidate_version),
                "dataset_slot": active_slot,
                "model_versions": model_versions,
            }

        except HTTPException:
            raise

        except Exception as e:

            traceback.print_exc()

            raise HTTPException(
                status_code=500,
                detail=str(e),
            )

