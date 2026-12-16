import os
from fastapi import Request, HTTPException
from fastapi.responses import JSONResponse
from lock import lock
import traceback

from services.version import (
    get_data_version,
    generate_data_version,
    set_data_version
)
from services.cache import (
    get_dataset_slot,
    set_dataset_slot,
    get_model_versions,
    set_model_versions,
    warm_cache
)
from services.dataset import (
    begin_dataset_write,
    end_dataset_write
)
from services.update_data import (
    update_all_data,
    update_all_models,
)
from services.update_metadata import (
    update_metadata,
    current_timestamp
)
from services.model import (
    discard_model_candidates,
    promote_all_models
)

def update_data_route(request: Request):

    provided_secret = request.headers.get("X-Update-Secret")
    expected_secret = os.environ.get("UPDATE_KEY")

    if not expected_secret or provided_secret != expected_secret:
        raise HTTPException(status_code=401, detail="Unauthorized")

    try:
        with lock:
            print("[UPDATE DATA] Starting", flush=True)

            # Get the currently active dataset slot
            active_version = get_data_version()
            source_slot = get_dataset_slot(active_version)

            # Select the other physical slot
            target_slot = (
                "candidate"
                if source_slot == "primary"
                else "primary"
            )

            # Wait until no requests are still reading the target slot
            print(
                f"[UPDATE DATA] Waiting to reserve {target_slot} for writing",
                flush=True,
            )

            begin_dataset_write(target_slot)

            try:
                print(
                    f"[UPDATE DATA] Building {target_slot} from {source_slot}",
                    flush=True,
                )

                changes = update_all_data(
                    source_slot=source_slot,
                    target_slot=target_slot,
                )

                print("[UPDATE DATA] Finished", flush=True)

                candidate_version = generate_data_version()

                set_dataset_slot(
                    candidate_version,
                    target_slot,
                )

            finally:
                end_dataset_write(target_slot)

            # Preserve the existing model generations
            model_versions = get_model_versions(active_version)

            if not model_versions:
                raise RuntimeError(
                    f"No model versions registered for active version "
                    f"{active_version}"
                )

            set_model_versions(
                candidate_version,
                model_versions,
            )

            print(
                f"[UPDATE DATA] Candidate version {candidate_version}",
                flush=True,
            )

            # Warm the candidate while keeping the old version active
            print("[UPDATE DATA] Starting candidate cache warm", flush=True)

            warm_success = warm_cache(candidate_version)

            if not warm_success:
                return JSONResponse(
                    status_code=500,
                    content={
                        "success": False,
                        "message": (
                            "Data updated, but cache warming failed. "
                            "Previous version remains active."
                        ),
                        "candidate_version": candidate_version,
                        "active_version": get_data_version(),
                    },
                )

            # Activate the newly warmed version
            set_data_version(candidate_version)

            update_metadata(
                last_data_update=current_timestamp(),
                data_version=str(candidate_version),
            )

            print(
                f"[UPDATE DATA] Activated version {candidate_version}",
                flush=True,
            )

            return {
                "success": True,
                "message": "Data updated, cache warmed, and new version activated.",
                "version": candidate_version,
            }

    except Exception as e:
        traceback.print_exc()

        return JSONResponse(
            status_code=500,
            content={
                "success": False,
                "error": str(e),
            }
        )

def update_model_route(request: Request):

    provided_secret = request.headers.get("X-Update-Secret")
    expected_secret = os.environ.get("UPDATE_KEY")

    if not expected_secret or provided_secret != expected_secret:
        raise HTTPException(status_code=401, detail="Unauthorized")

    model_versions = None

    try:
        with lock:
            print("UPDATE MODEL: Starting", flush=True)

            # Identify currently active dataset
            active_version = get_data_version()
            active_slot = get_dataset_slot(active_version)

            # Train candidate models using active dataset
            model_versions = update_all_models(slot=active_slot)

            if not model_versions:
                raise RuntimeError("No candidate models were generated")

            # Create a new cache generation
            candidate_version = generate_data_version()

            set_dataset_slot(
                candidate_version,
                active_slot,
            )

            # Associate this cache generation with its model generations
            set_model_versions(
                candidate_version,
                model_versions,
            )

            print(
                f"UPDATE MODEL: Candidate version {candidate_version}",
                flush=True,
            )

            # Warm using candidate models
            print("UPDATE MODEL: Starting candidate cache warm", flush=True)

            warm_success = warm_cache(candidate_version)

            if not warm_success:
                discard_model_candidates(model_versions)

                return JSONResponse(
                    status_code=500,
                    content={
                        "success": False,
                        "message": (
                            "Model cache warming failed. "
                            "Candidate models discarded; previous version remains active."
                        ),
                        "candidate_version": candidate_version,
                        "active_version": get_data_version(),
                    },
                )

            promote_all_models(model_versions)

            # Activate the newly warmed version
            set_data_version(candidate_version)

            update_metadata(
                last_model_update=current_timestamp(),
                model_versions=model_versions,
            )

            print(
                f"UPDATE MODEL: Activated version {candidate_version}",
                flush=True,
            )

            return {
                "success": True,
                "message": "Models updated, cache warmed, and new version activated.",
                "version": candidate_version,
                "model_versions": model_versions,
            }

    except Exception as e:
        print(f"Model update failed: {e}", flush=True)

        return JSONResponse(
            status_code=500,
            content={
                "success": False,
                "error": str(e),
                "active_version": get_data_version(),
            },
        )
    
