import os
import asyncio
from fastapi import Request, HTTPException
from starlette.concurrency import run_in_threadpool
import pandas as pd

from lock import lock

from config.sports import (
    SPORT_CONFIG,
    encode_game_status,
)
from services.live import (
    get_live_score
)
from services.dataset import (
    get_dataset_paths,
    end_dataset_write,
    upgrade_dataset_reader,
    validate_dataset_slot,
)
from services.live_persistence import (
    persist_completed_games_batch,
    normalize_game_id,
)
from services.games import (
    is_final_game_status,
)
from services.model import (
    get_current_model_versions,
)
from services.version import (
    set_data_version,
    generate_data_version,
)
from services.cache import (
    set_model_versions,
    set_dataset_slot,
    warm_cache
)


from routes.games import (
    LIVE_SCORE_SEMAPHORE
)

async def recover_completed_games(request: Request):

    # ---------------------------------
    # AUTHENTICATION
    # ---------------------------------

    supplied_secret = request.headers.get("X-Update-Secret")
    expected_secret = os.getenv("UPDATE_KEY")

    if not expected_secret or supplied_secret != expected_secret:
        raise HTTPException(
            status_code=401,
            detail="Unauthorized",
        )

    slot = request.state.dataset_slot

    # ---------------------------------
    # SCAN LIVE GAMES
    # ---------------------------------

    candidates = []
    scan_errors = []

    for league in SPORT_CONFIG:

        try:
            raw_path, _ = get_dataset_paths(league, slot)

            raw = pd.read_csv(
                raw_path,
                dtype={"game_id": str},
            )

            if not {"game_id", "date", "status"}.issubset(raw.columns):
                continue

            raw["normalized_game_id"] = (
                raw["game_id"].apply(normalize_game_id)
            )

            raw["numeric_status"] = pd.to_numeric(
                raw["status"],
                errors="coerce",
            )

            live = raw[
                (raw["numeric_status"] == encode_game_status("LIVE"))
                & (raw["normalized_game_id"] != "")
            ].copy()

            # One provider lookup per game.
            live = live.drop_duplicates(
                subset=["normalized_game_id"],
                keep="last",
            )

            for _, game in live.iterrows():

                if pd.isna(game["date"]):
                    continue

                candidates.append({
                    "league": league,
                    "game_id": game["normalized_game_id"],
                    "date": game["date"],
                })

        except Exception as exc:
            scan_errors.append({
                "league": league,
                "error": str(exc),
            })

    # ---------------------------------
    # CHECK PROVIDER STATUS
    # ---------------------------------

    async def check_game(candidate):

        league = candidate["league"]
        game_id = candidate["game_id"]
        game_date = candidate["date"]

        try:
            async with LIVE_SCORE_SEMAPHORE:

                score = await run_in_threadpool(
                    get_live_score,
                    league,
                    game_id,
                    game_date,
                )

            status = score.get("status")

            if not is_final_game_status(status):
                return {
                    "result": "not_final",
                    "league": league,
                    "game_id": game_id,
                }

            home_score = score.get("home_score")
            away_score = score.get("away_score")

            if home_score is None or away_score is None:
                return {
                    "result": "missing_scores",
                    "league": league,
                    "game_id": game_id,
                }

            return {
                "result": "completed",
                "league": league,
                "game_id": game_id,
                "home_score": home_score,
                "away_score": away_score,
                "game_phase": score.get("game_phase"),
                "phase_detail": score.get("phase_detail"),
                "phase_remaining": score.get("phase_remaining"),
            }
        
        except Exception as exc:
            return {
                "result": "error",
                "league": league,
                "game_id": game_id,
                "error": str(exc),
            }

    checked = await asyncio.gather(
        *(check_game(candidate) for candidate in candidates)
    )

    recovered_by_league = {}

    provider_failures = []
    not_final = []
    missing_scores = []

    for result in checked:

        if result["result"] == "completed":

            league = result["league"]

            recovered_by_league.setdefault(
                league,
                [],
            ).append(result)

        elif result["result"] == "error":
            provider_failures.append(result)

        elif result["result"] == "missing_scores":
            missing_scores.append(result)

        else:
            not_final.append(result)

    # ---------------------------------
    # NOTHING TO RECOVER
    # ---------------------------------

    if not recovered_by_league:

        return {
            "success": True,
            "slot": slot,
            "leagues_scanned": len(SPORT_CONFIG),
            "live_games_found": len(candidates),
            "games_checked": len(checked),
            "games_recovered": 0,
            "datasets_rebuilt": 0,
            "not_final": len(not_final),
            "missing_scores": len(missing_scores),
            "provider_failures": provider_failures,
            "scan_errors": scan_errors,
        }

    # ---------------------------------
    # UPGRADE READER TO WRITER
    # ---------------------------------

    try:
        await run_in_threadpool(
            upgrade_dataset_reader,
            slot,
        )

        # The reader lease was successfully released
        # and this request now owns the writer lock
        request.state.dataset_reader_released = True

    except TimeoutError as exc:
        raise HTTPException(
            status_code=503,
            detail=f"Could not acquire dataset writer lock: {exc}",
        )

    writer_acquired = True

    persistence_failures = []
    recovered_count = 0
    rebuilt_leagues = []

    try:

        # ---------------------------------
        # PERSIST EACH AFFECTED LEAGUE ONCE
        # ---------------------------------

        for league, games in recovered_by_league.items():

            try:
                # Re-read under the writer lock.
                # Another request may have updated these games
                # while provider checks were running.

                raw_path, _ = get_dataset_paths(league, slot)

                current_raw = pd.read_csv(
                    raw_path,
                    dtype={"game_id": str},
                )

                current_raw["normalized_game_id"] = (
                    current_raw["game_id"].apply(normalize_game_id)
                )

                current_raw["numeric_status"] = pd.to_numeric(
                    current_raw["status"],
                    errors="coerce",
                )

                current_live_ids = set(
                    current_raw.loc[
                        current_raw["numeric_status"]
                        == encode_game_status("LIVE"),
                        "normalized_game_id",
                    ]
                )

                # Only persist games still marked LIVE.
                games_to_persist = [
                    {
                        "game_id": game["game_id"],
                        "home_score": game["home_score"],
                        "away_score": game["away_score"],
                        "game_phase": game["game_phase"],
                        "phase_detail": game["phase_detail"],
                    }
                    for game in games
                    if game["game_id"] in current_live_ids
                ]

                if not games_to_persist:
                    continue

                persist_completed_games_batch(
                    league=league,
                    games=games_to_persist,
                    slot=slot,
                )

                recovered_count += len(games_to_persist)
                rebuilt_leagues.append(league)

            except Exception as exc:

                persistence_failures.append({
                    "league": league,
                    "error": str(exc),
                })

    finally:

        if writer_acquired:
            await run_in_threadpool(
                end_dataset_write,
                slot,
            )

    # ---------------------------------
    # REPORT
    # ---------------------------------

    return {
        "success": (
            len(persistence_failures) == 0
            and len(scan_errors) == 0
        ),
        "slot": slot,
        "leagues_scanned": len(SPORT_CONFIG),
        "live_games_found": len(candidates),
        "games_checked": len(checked),
        "games_recovered": recovered_count,
        "datasets_rebuilt": len(rebuilt_leagues),
        "rebuilt_leagues": rebuilt_leagues,
        "not_final": len(not_final),
        "missing_scores": len(missing_scores),
        "provider_failures": provider_failures,
        "persistence_failures": persistence_failures,
        "scan_errors": scan_errors,
    }


async def recover_application(request: Request, slot: str):

    supplied_secret = request.headers.get("X-Update-Secret")
    expected_secret = os.getenv("UPDATE_KEY")

    if not expected_secret or supplied_secret != expected_secret:
        raise HTTPException(
            status_code=401,
            detail="Unauthorized",
        )

    with lock:

        print(
            f"STARTING COLD-START RECOVERY: slot={slot}",
            flush=True,
        )

        try:

            # ---------------------------------
            # VALIDATE DATASETS
            # ---------------------------------

            validate_dataset_slot(slot)

            # ---------------------------------
            # RECOVER EXISTING MODELS
            # ---------------------------------

            model_versions = get_current_model_versions()

            print(
                f"RECOVERED MODEL VERSIONS: {model_versions}",
                flush=True,
            )

            # ---------------------------------
            # CREATE NEW CACHE VERSION
            # ---------------------------------

            candidate_version = generate_data_version()

            # Register dataset and model mappings BEFORE warming.
            set_dataset_slot(candidate_version, slot)

            set_model_versions(
                candidate_version,
                model_versions,
            )

            # ---------------------------------
            # WARM CACHE
            # ---------------------------------

            print(
                f"WARMING CACHE: {candidate_version}",
                flush=True,
            )

            warmed = await run_in_threadpool(
                warm_cache,
                candidate_version,
            )

            if not warmed:

                print(
                    "RECOVERY FAILED: Cache warming unsuccessful. "
                    "Existing active version remains unchanged.",
                    flush=True,
                )

                raise HTTPException(
                    status_code=500,
                    detail={
                        "success": False,
                        "message": "Cache warming failed. "
                                   "Existing active version remains unchanged.",
                        "candidate_version": str(candidate_version),
                    },
                )

            # ---------------------------------
            # ACTIVATE RECOVERED VERSION
            # ---------------------------------

            set_data_version(candidate_version)

            print(
                f"RECOVERY SUCCESSFUL: {candidate_version}",
                flush=True,
            )

            return {
                "success": True,
                "message": "Application successfully recovered.",
                "active_version": str(candidate_version),
                "dataset_slot": slot,
                "model_versions": model_versions,
            }

        except HTTPException:
            raise

        except Exception as e:

            print(
                f"RECOVERY ERROR: {e}",
                flush=True,
            )

            raise HTTPException(
                status_code=500,
                detail=str(e),
            )


