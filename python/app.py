from dotenv import load_dotenv
from pathlib import Path
import os
import asyncio
from fastapi import FastAPI, Request, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from fastapi.encoders import jsonable_encoder
from fastapi import APIRouter
from starlette.concurrency import run_in_threadpool
import pandas as pd
from lock import lock
import re
import numpy as np
import time
import requests
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo
from concurrent.futures import ThreadPoolExecutor, as_completed, Future
import threading
from threading import Thread
import traceback
import queue
import itertools


from config.sports import (
    SPORT_CONFIG,
    SPORT_LEAGUES,
    GAME_FEATURES,
    PREDICTION_FEATURES,
    encode_game_status,
    encode_game_phase,
)
from services.update_data import update_all_data, update_all_models
from services.teams import get_teams
from services.predict import predict
from services.live import get_live_score
from services.json import json_safe
from services.cache import (
    make_cache_key,
    get_cached,
    get_cached_many,
    set_cached,
    get_active_version,
    set_active_version,
    get_dataset_slot,
    set_dataset_slot,
    set_model_versions,
    get_model_versions,
    get_model_version,
)
from services.model import (
    promote_all_models,
    discard_model_candidates,
    get_current_model_versions,
)
from services.dataset import (
    get_dataset_paths,
    acquire_dataset_reader,
    release_dataset_reader,
    begin_dataset_write,
    end_dataset_write,
    upgrade_dataset_reader,
)
from services.live_persistence import (
    persist_completed_games_batch,
    normalize_game_id,
)
from services.update_metadata import (
    get_metadata,
    update_metadata,
    current_timestamp,
)
from services.data_cache import get_processed_data

LIVE_SCORE_CACHE_SECONDS = 30
TEAM_REFRESH_START_DELAY = 1.5
LIVE_SCORE_SEMAPHORE = asyncio.Semaphore(4)
PREDICTION_SEMAPHORE = asyncio.Semaphore(4)
TEAM_REFRESH_SEMAPHORE = asyncio.Semaphore(3)

PREDICTION_WORKERS = 3
WARM_CACHE_WORKERS = 1
APP_WORKERS = 1

# ---------------------------------
# PRIORITY PREDICTION SCHEDULER
# ---------------------------------

PREDICTION_QUEUE = queue.PriorityQueue()
PREDICTION_SEQUENCE = itertools.count()

# ---------------------------------
# TEAM REFRESH CANCELLATION
# ---------------------------------

TEAM_REFRESH_GENERATION = 0
TEAM_REFRESH_GENERATION_LOCK = threading.Lock()


def get_team_refresh_generation():
    with TEAM_REFRESH_GENERATION_LOCK:
        return TEAM_REFRESH_GENERATION


def cancel_team_refresh_generation():
    global TEAM_REFRESH_GENERATION

    with TEAM_REFRESH_GENERATION_LOCK:
        TEAM_REFRESH_GENERATION += 1
        return TEAM_REFRESH_GENERATION


def is_team_refresh_cancelled(generation):
    with TEAM_REFRESH_GENERATION_LOCK:
        return generation != TEAM_REFRESH_GENERATION


def prediction_worker():
    while True:
        priority, sequence, future, kwargs = (
            PREDICTION_QUEUE.get()
        )

        try:
            if future.set_running_or_notify_cancel():

                print(
                    f"[PREDICTION QUEUE] STARTING | "
                    f"Priority: {priority} | "
                    f"Sequence: {sequence} | "
                    f"League: {kwargs.get('league')}",
                    flush=True,
                )

                try:
                    cancel_check = kwargs.get("cancel_check")

                    if cancel_check and cancel_check():
                        raise InterruptedError("Team refresh cancelled")

                    start_time = time.perf_counter()

                    print(
                        f"[PREDICTION QUEUE] EXECUTING | "
                        f"Priority: {priority} | "
                        f"Sequence: {sequence}",
                        flush=True,
                    )

                    result = predict(**kwargs)

                    elapsed = time.perf_counter() - start_time

                    print(
                        f"[PREDICTION QUEUE] FINISHED | "
                        f"Priority: {priority} | "
                        f"Sequence: {sequence} | "
                        f"Time: {elapsed:.2f}s",
                        flush=True,
                    )

                    future.set_result(result)
                except Exception as exc:
                    future.set_exception(exc)

        finally:
            PREDICTION_QUEUE.task_done()


for _ in range(PREDICTION_WORKERS):
    Thread(
        target=prediction_worker,
        daemon=True,
    ).start()


def submit_prediction(priority, **kwargs):

    future = Future()

    PREDICTION_QUEUE.put((
        priority,
        next(PREDICTION_SEQUENCE),
        future,
        kwargs,
    ))

    return future


async def run_prediction(priority, **kwargs):

    print(
        f"[PREDICTION SUBMITTED] Priority: {priority} | "
        f"League: {kwargs.get('league')}",
        flush=True,
    )

    cancel_check = kwargs.get("cancel_check")

    future = submit_prediction(
        priority,
        **kwargs,
    )

    wrapped_future = asyncio.wrap_future(future)

    # Consume a possible exception if the request stops waiting
    # while an already-running worker finishes.
    def consume_exception(done_future):
        if not done_future.cancelled():
            done_future.exception()

    wrapped_future.add_done_callback(consume_exception)

    while True:

        if cancel_check and cancel_check():

            # If the job hasn't started, this removes its ability
            # to execute when a worker eventually reaches it.
            future.cancel()

            raise InterruptedError("Team refresh cancelled")

        try:
            return await asyncio.wait_for(
                asyncio.shield(wrapped_future),
                timeout=0.1,
            )

        except asyncio.TimeoutError:
            continue


def run_prediction_sync(priority, **kwargs):

    future = submit_prediction(
        priority,
        **kwargs,
    )

    return future.result()


# ---------------------------------
# PREDICTION PRIORITY GATE
# ---------------------------------

PREDICTION_GATE = asyncio.Condition()

GAMES_WAITING = 0
GAMES_RUNNING = False
ACTIVE_TEAM_PREDICTIONS = 0


async def acquire_games_priority():
    global GAMES_WAITING, GAMES_RUNNING

    async with PREDICTION_GATE:
        GAMES_WAITING += 1

        print(
            f"[PRIORITY] GAMES WAITING: {GAMES_WAITING} | "
            f"Teams active: {ACTIVE_TEAM_PREDICTIONS}",
            flush=True,
        )

        try:
            await PREDICTION_GATE.wait_for(
                lambda: (
                    not GAMES_RUNNING
                    and ACTIVE_TEAM_PREDICTIONS == 0
                )
            )

            GAMES_RUNNING = True

            print(
                "[PRIORITY] GAMES ACQUIRED GATE",
                flush=True,
            )

        finally:
            GAMES_WAITING -= 1

async def release_games_priority():

    global GAMES_RUNNING

    async with PREDICTION_GATE:
        GAMES_RUNNING = False
        PREDICTION_GATE.notify_all()


async def acquire_team_prediction(generation):
    global ACTIVE_TEAM_PREDICTIONS

    while not is_team_refresh_cancelled(generation):

        async with PREDICTION_GATE:
            try:
                await asyncio.wait_for(
                    PREDICTION_GATE.wait_for(
                        lambda: (
                            GAMES_WAITING == 0
                            and not GAMES_RUNNING
                        )
                    ),
                    timeout=0.1,
                )

            except asyncio.TimeoutError:
                continue

            if is_team_refresh_cancelled(generation):
                raise InterruptedError("Team refresh cancelled")

            ACTIVE_TEAM_PREDICTIONS += 1

            print(
                f"[PRIORITY] TEAM ACQUIRED GATE | "
                f"Active teams: {ACTIVE_TEAM_PREDICTIONS}",
                flush=True,
            )

            return

    raise InterruptedError("Team refresh cancelled")


async def release_team_prediction():

    global ACTIVE_TEAM_PREDICTIONS

    async with PREDICTION_GATE:
        ACTIVE_TEAM_PREDICTIONS -= 1
        PREDICTION_GATE.notify_all()


# Prevent overlapping requests from predicting same league
# using same dataset/model generation simultaneously
LEAGUE_PREDICTION_LOCKS = {}
LEAGUE_PREDICTION_LOCKS_GUARD = asyncio.Lock()


async def get_league_prediction_lock(key):
    async with LEAGUE_PREDICTION_LOCKS_GUARD:
        if key not in LEAGUE_PREDICTION_LOCKS:
            LEAGUE_PREDICTION_LOCKS[key] = asyncio.Lock()

        return LEAGUE_PREDICTION_LOCKS[key]

# ---------------------------------
# COMPLETED GAME BATCHING
# ---------------------------------

COMPLETED_GAME_BATCH_DELAY = 0.35

completed_game_batches = {}
completed_game_batch_lock = asyncio.Lock()


async def flush_completed_game_batch(key, batch):
    await asyncio.sleep(COMPLETED_GAME_BATCH_DELAY)

    async with completed_game_batch_lock:
        if completed_game_batches.get(key) is not batch:
            return

        completed_game_batches.pop(key, None)

    slot, league = key

    try:
        # Acquire writer lock once for entire batch
        await run_in_threadpool(begin_dataset_write, slot)

        try:
            results = await run_in_threadpool(
                persist_completed_games_batch,
                league=league,
                games=list(batch["games"].values()),
                slot=slot,
            )
        finally:
            await run_in_threadpool(end_dataset_write, slot)

        # Validate entire result before resolving any requests
        missing = set(batch["games"]) - set(results)

        if missing:
            raise RuntimeError(
                f"Batch returned no results for games: {sorted(missing)}"
            )

        # Return each games own result to its waiting request
        for game_id, waiters in batch["waiters"].items():
            for future in waiters:
                if not future.done():
                    future.set_result(results[game_id])

        print(
            f"[BATCH PERSIST] {league.upper()} | "
            f"{len(batch['games'])} games persisted in one rebuild",
            flush=True,
        )

    except Exception as exc:
        print(
            f"[BATCH PERSIST ERROR] {league.upper()}: {exc}",
            flush=True,
        )

        for waiters in batch["waiters"].values():
            for future in waiters:
                if not future.done():
                    future.set_exception(exc)


async def enqueue_completed_game(league, slot, game):
    game_id = normalize_game_id(game["game_id"])
    key = (slot, league)

    future = asyncio.get_running_loop().create_future()

    async with completed_game_batch_lock:
        batch = completed_game_batches.get(key)

        if batch is None:
            batch = {
                "games": {},
                "waiters": {},
            }

            completed_game_batches[key] = batch

            batch["task"] = asyncio.create_task(
                flush_completed_game_batch(key, batch)
            )

        # Only persist each game once in this batch
        if game_id not in batch["games"]:
            batch["games"][game_id] = {
                **game,
                "game_id": game_id,
            }

        # Multiple requests for same game receive same result
        batch["waiters"].setdefault(game_id, []).append(future)

    return await future

ROOT_DIR = Path(__file__).resolve().parent.parent

load_dotenv(ROOT_DIR / ".env.local")

app = FastAPI()
router = APIRouter(prefix="/slop-watch")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"], 
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)

def validate_dataset_slot(slot: str):

    if slot not in ("primary", "candidate"):
        raise ValueError("Slot must be primary or candidate")

    for league in SPORT_CONFIG:

        raw_path, processed_path = get_dataset_paths(
            league,
            slot,
        )

        for path in (raw_path, processed_path):

            if not path.exists():
                raise FileNotFoundError(
                    f"Missing {league.upper()} dataset: {path}"
                )

            if path.stat().st_size == 0:
                raise RuntimeError(
                    f"Empty {league.upper()} dataset: {path}"
                )

        processed_columns = pd.read_csv(
            processed_path,
            nrows=0,
        ).columns

        if "season_type" not in processed_columns:
            raise RuntimeError(
                f"{league.upper()} processed dataset is missing "
                f"'season_type': {processed_path}"
            )

    print(
        f"DATASET VALIDATION PASSED: {slot}",
        flush=True,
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
                f"[CACHE VERSION] Candidate {version}",
                flush=True,
            )

            return version

        except ValueError:
            pass

    version = get_data_version()

    print(
        f"[CACHE VERSION] Active {version}",
        flush=True,
    )

    return version

def is_authorized_cache_warm(request: Request):
    expected_secret = os.environ.get("CACHE_WARM_KEY")
    provided_secret = request.headers.get("X-Cache-Warm-Key")
    candidate_version = request.query_params.get("version")

    if not expected_secret or provided_secret != expected_secret:
        return False

    try:
        int(candidate_version)
        return True
    except (TypeError, ValueError):
        return False

def validate_games_against_processed(all_games, slot="primary"):

    print(
        f"[VALIDATION] STARTING | Slot: {slot} | "
        f"Games received: {len(all_games)}",
        flush=True,
    )

    errors = []
    total_checked = 0
    total_missing = 0
    total_date_mismatches = 0
    total_team_mismatches = 0

    for league in SPORT_CONFIG:

        all_league_games = [
            game for game in all_games
            if game.get("league") == league
        ]

        league_games = [
            game for game in all_league_games
            if game.get("actual_slop") is not None
        ]

        skipped = len(all_league_games) - len(league_games)

        print(
            f"[VALIDATION] {league.upper()} | "
            f"Total games: {len(all_league_games)} | "
            f"Completed: {len(league_games)} | "
            f"Skipped (not completed): {skipped}",
            flush=True,
        )

        if not league_games:
            continue

        try:
            _, processed_path = get_dataset_paths(league, slot)

            print(
                f"[VALIDATION] {league.upper()} | "
                f"Loading: {processed_path}",
                flush=True,
            )

            processed = get_processed_data(
                processed_path,
                dtype={"game_id": str},
            ).copy()

            processed["game_id"] = (
                processed["game_id"]
                .str.replace(r"\.0$", "", regex=True)
            )

            processed["date"] = pd.to_datetime(
                processed["date"],
                utc=True,
                errors="coerce",
            )

            processed = processed.drop_duplicates(
                subset=["game_id"],
                keep="last",
            )

            processed_lookup = processed.set_index("game_id")

            missing = 0
            date_mismatches = 0
            team_mismatches = 0
            checked = 0

            for game in league_games:

                game_id = str(game.get("game_id"))
                game_id = re.sub(r"\.0$", "", game_id)

                if game_id not in processed_lookup.index:

                    missing += 1
                    errors.append(
                        f"{league.upper()} | Game {game_id} "
                        f"missing from processed CSV"
                    )

                    continue

                csv_game = processed_lookup.loc[game_id]

                checked += 1
                total_checked += 1

                # Compare dates
                prediction_date = pd.to_datetime(
                    game.get("date"),
                    utc=True,
                    errors="coerce",
                )

                csv_date = csv_game["date"]

                if (
                    pd.isna(prediction_date)
                    or pd.isna(csv_date)
                    or prediction_date != csv_date
                ):
                    date_mismatches += 1

                    delta = (
                        prediction_date - csv_date
                        if pd.notna(prediction_date) and pd.notna(csv_date)
                        else None
                    )

                    errors.append(
                        f"{league.upper()} | Game {game_id} "
                        f"DATE MISMATCH | "
                        f"Prediction: {prediction_date.isoformat() if pd.notna(prediction_date) else 'NaT'} | "
                        f"CSV: {csv_date.isoformat() if pd.notna(csv_date) else 'NaT'} | "
                        f"Difference: {delta}"
                    )

                # Compare team names
                for side in ("home", "away"):

                    predicted_team = game.get(f"{side}_name")
                    csv_team = csv_game.get(f"{side}_name")

                    predicted_normalized = (
                        str(predicted_team).strip().casefold()
                        if predicted_team is not None else None
                    )

                    csv_normalized = (
                        str(csv_team).strip().casefold()
                        if csv_team is not None else None
                    )

                    if predicted_normalized != csv_normalized:

                        team_mismatches += 1

                        errors.append(
                            f"{league.upper()} | Game {game_id} "
                            f"{side.upper()} TEAM MISMATCH | "
                            f"Prediction: {predicted_team} | "
                            f"CSV: {csv_team}"
                        )

            total_missing += missing
            total_date_mismatches += date_mismatches
            total_team_mismatches += team_mismatches

            print(
                f"[VALIDATION] {league.upper()} COMPLETE | "
                f"Received: {len(league_games)} | "
                f"Matched IDs: {checked} | "
                f"Missing: {missing} | "
                f"Date mismatches: {date_mismatches} | "
                f"Team mismatches: {team_mismatches}",
                flush=True,
            )

        except Exception as e:

            errors.append(
                f"{league.upper()} | Validation exception: {repr(e)}"
            )

            print(
                f"[VALIDATION] ERROR loading {league.upper()}: {repr(e)}",
                flush=True,
            )

    print(
        f"[VALIDATION] SUMMARY | "
        f"Checked: {total_checked} | "
        f"Missing: {total_missing} | "
        f"Date mismatches: {total_date_mismatches} | "
        f"Team mismatches: {total_team_mismatches} | "
        f"Errors: {len(errors)}",
        flush=True,
    )

    if errors:

        print(
            f"[VALIDATION] FAILED: {len(errors)} discrepancies",
            flush=True,
        )

        for error in errors:
            print(
                f"[VALIDATION ERROR] {error}",
                flush=True,
            )

        return False

    print(
        "[VALIDATION] PASSED: All predicted games match processed CSV",
        flush=True,
    )

    return True

def is_final_game_status(status):

    if status is None:
        return False

    final_status = encode_game_status("FINAL")

    numeric_status = pd.to_numeric(
        status,
        errors="coerce",
    )

    if pd.notna(numeric_status):
        return int(numeric_status) == final_status

    normalized = str(status).strip().upper()

    return (
        normalized in {
            "FINAL",
            "FULL_TIME",
            "FULL TIME",
            "FULL-TIME",
            "FINISHED",
            "COMPLETED",
            "STATUS_FINAL",
            "STATUS_FINAL_PEN",
            "STATUS_FULL_TIME",
            "STATUS_AFTER_EXTRA_TIME",
            "STATUS_AFTER_PENALTIES",
        }
        or normalized.startswith("STATUS_FINAL")
    )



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



@app.middleware("http")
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


@router.post("/api/recover/completed-games")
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



def cached_response(content):

    def sanitize_json(value):
        if isinstance(value, dict):
            return {
                key: sanitize_json(item)
                for key, item in value.items()
            }

        if isinstance(value, (list, tuple)):
            return [
                sanitize_json(item)
                for item in value
            ]

        if isinstance(value, (float, np.floating)):
            return float(value) if np.isfinite(value) else None

        if isinstance(value, np.integer):
            return int(value)

        if pd.isna(value):
            return None

        return value

    safe_content = sanitize_json(content)

    return JSONResponse(
        content=jsonable_encoder(safe_content),
        headers={
            "Cache-Control": "no-store",
            "Cloudflare-CDN-Cache-Control": "no-store",
        },
    )


def cache_result(
    request: Request,
    key: str,
    content,
    ttl: int = 86400,
):
    saved = set_cached(key, content, ttl)

    expected_secret = os.environ.get("CACHE_WARM_KEY")
    provided_secret = request.headers.get("X-Cache-Warm-Key")

    is_cache_warm = (
        expected_secret
        and provided_secret == expected_secret
        and request.query_params.get("version") is not None
    )

    if is_cache_warm and not saved:
        raise HTTPException(
            status_code=503,
            detail=f"Failed to write cache key: {key}",
        )

    return saved


def warm_cache(version: int):
    base_url = os.environ.get("NEXT_PUBLIC_API_URL")
    secret = os.environ.get("CACHE_WARM_KEY")

    if not base_url or not secret:
        print("Cache warming configuration is missing.", flush=True)
        return False

    headers = {
        "X-Cache-Warm-Key": secret,
    }

    failure_reasons = []

    success = True

    warm_start = time.perf_counter()

    def log(message):
        elapsed = time.perf_counter() - warm_start
        print(f"[WARM +{elapsed:.2f}s] {message}", flush=True)

    today = datetime.now(ZoneInfo("America/Toronto")).date()
    start = (today - timedelta(days=60)).isoformat()
    end = (today + timedelta(days=60)).isoformat()

    # Only get first week of game previews either way
    preview_start = (today - timedelta(days=30)).isoformat()
    preview_end = (today + timedelta(days=30)).isoformat()

    # ---------------------------------
    # WARM ALL GAMES
    # ---------------------------------

    all_games = []
    all_games_success = False

    try:
        log(f"START all-games request: {start} to {end}")

        response = requests.get(
            f"{base_url}/api/games",
            params={
                "start": start,
                "end": end,
                "version": version,
            },
            headers=headers,
            timeout=(15, 300),
        )

        log(f"All-games HTTP response: {response.status_code}")

        response.raise_for_status()

        all_games = response.json()
        all_games_success = True

        log(f"SUCCESS all-games request: {len(all_games)} games")

    except Exception as e:
        log(f"FAILED all-games request: {repr(e)}")

    # ---------------------------------
    # FALLBACK: WARM GAMES PER LEAGUE
    # ---------------------------------

    if not all_games_success:

        log("All-games request failed. Falling back to individual leagues.")

        fallback_success = True

        for league in SPORT_CONFIG:
            try:
                log(f"START {league} games fallback request")

                response = requests.get(
                    f"{base_url}/api/games",
                    params={
                        "league": league,
                        "start": start,
                        "end": end,
                        "version": version,
                    },
                    headers=headers,
                    timeout=(15, 300),
                )

                log(f"{league} games HTTP response: {response.status_code}")

                response.raise_for_status()

                league_games = response.json()
                all_games.extend(league_games)

                log(f"SUCCESS {league} games: {len(league_games)} games")

            except Exception as e:
                fallback_success = False

                log(f"FAILED {league} games fallback: {repr(e)}")

        if not fallback_success:
            success = False
            failure_reasons.append("One or more league game requests failed")

    # Remove duplicates
    unique_games = {}

    for game in all_games:
        key = (
            game.get("league"),
            str(game.get("game_id")),
        )
        unique_games[key] = game

    all_games = list(unique_games.values())

    # ---------------------------------
    # VALIDATE AGAINST PROCESSED CSV
    # ---------------------------------

    log(
        f"Starting processed CSV validation "
        f"for {len(all_games)} unique games"
    )

    candidate_slot = get_dataset_slot(version)

    log(
        f"Validating against dataset slot: {candidate_slot}"
    )

    validation_passed = validate_games_against_processed(
        all_games,
        slot=candidate_slot,
    )

    if not validation_passed:
        success = False
        failure_reasons.append("Processed CSV validation failed")

    else:

        log(
            "VALIDATION PASSED. All games match processed CSV."
        )

    # ---------------------------------
    # WARM TEAM LISTS AND COLLECT ALL TEAMS
    # ---------------------------------

    teams_to_warm = set()
    teams_cached = 0

    for league in SPORT_CONFIG:
        try:
            log(f"START {league} teams request")

            response = requests.get(
                f"{base_url}/api/teams",
                params={
                    "league": league,
                    "version": version,
                },
                headers=headers,
                timeout=(15, 300),
            )

            log(f"{league} teams HTTP response: {response.status_code}")

            response.raise_for_status()

            teams = response.json()

            log(f"SUCCESS {league} teams list: {len(teams)} teams")

            for team in teams:
                team_name = team.get("name")
                team_id = team.get("id")

                if not team_name:
                    continue

                team_cache_key = make_cache_key(
                    "team",
                    version,
                    {
                        "league": league,
                        "team_slug": slugify(team_name),
                        "team_id": str(team_id) if team_id is not None else None,
                    },
                )

                if get_cached(team_cache_key) is None:
                    teams_to_warm.add((
                        league,
                        str(team_name),
                        str(team_id) if team_id is not None else None,
                    ))
                else:
                    teams_cached += 1

        except Exception as e:
            success = False
            failure_reasons.append(
                f"{league} team-list warming failed: {repr(e)}"
            )
            log(f"FAILED {league} teams list: {repr(e)}")

    # ---------------------------------
    # COLLECT UNIQUE TEAMS AND GAMES
    # ---------------------------------

    log(
        f"Starting game collection from {len(all_games)} unique games"
    )

    games_to_warm = set()
    games_cached = 0

    for game in all_games:

        league = game.get("league")
        game_id = game.get("game_id")
        game_date = game.get("date")

        if not league:
            continue

        # Collect game details within preview date range
        if game_id is not None and game_date:

            try:
                game_timestamp = pd.Timestamp(game_date)

                if game_timestamp.tzinfo is None:
                    game_timestamp = game_timestamp.tz_localize("UTC")

                # Match the frontend's getLocalDate() timezone
                game_date_str = game_timestamp.tz_convert(
                    ZoneInfo("America/Toronto")
                ).strftime("%Y-%m-%d")

                if preview_start <= game_date_str <= preview_end:

                    game_cache_key = make_cache_key(
                        "game",
                        version,
                        {
                            "game_id": str(game_id),
                            "league": league,
                            "date": game_date_str,
                        },
                    )

                    if get_cached(game_cache_key) is None:
                        games_to_warm.add((
                            str(game_id),
                            league,
                            game_date_str,
                        ))
                    else:
                        games_cached += 1

            except Exception as e:
                log(
                    f"Invalid game date for {league} / {game_id}: {e}"
                )

    log(
        f"Collection complete: "
        f"{teams_cached} team hits, "
        f"{len(teams_to_warm)} team misses, "
        f"{games_cached} game hits, "
        f"{len(games_to_warm)} game misses"
    )

    # ---------------------------------
    # WARM TEAM PAGES
    # ---------------------------------

    def warm_team(team_data):

        league, team_name, team_id = team_data
        slug = slugify(team_name)

        print(
            f"[WARM REQUEST START] TEAM {league} / {team_name}",
            flush=True,
        )

        params = {"version": version}

        if team_id:
            params["id"] = team_id

        response = requests.get(
            f"{base_url}/api/team/{league}/{slug}",
            params=params,
            headers=headers,
            timeout=(5, 60),
        )

        response.raise_for_status()

        return f"{league} / {team_name}"

    # ---------------------------------
    # WARM GAME PAGES
    # ---------------------------------

    def warm_game(game_data):

        game_id, league, game_date = game_data

        print(
            f"[WARM REQUEST START] GAME {league} / {game_id}",
            flush=True,
        )

        response = requests.get(
            f"{base_url}/api/game/{game_id}",
            params={
                "league": league,
                "date": game_date,
                "version": version,
            },
            headers=headers,
            timeout=(5, 60),
        )

        response.raise_for_status()

        return f"{league} / Game {game_id}"

    # ---------------------------------
    # EXECUTE FULL WARMING
    # ---------------------------------

    total_tasks = len(teams_to_warm) + len(games_to_warm)
    log(f"Submitting {total_tasks} detail requests to {WARM_CACHE_WORKERS} workers")

    print(
        f"[WARM] Starting detail cache warming: "
        f"{len(teams_to_warm)} teams, "
        f"{len(games_to_warm)} games, "
        f"{total_tasks} total requests",
        flush=True,
    )

    def run_warm_task(task_number, task_type, task_data, warm_function):
        max_attempts = 5
        last_error = None

        for attempt in range(1, max_attempts + 1):
            task_start = time.perf_counter()

            try:
                result = warm_function(task_data)
                elapsed = time.perf_counter() - task_start

                print(
                    f"[WARM {task_number}/{total_tasks}] SUCCESS "
                    f"{task_type}: {result} "
                    f"(attempt {attempt}/{max_attempts}, {elapsed:.2f}s)",
                    flush=True,
                )

                return task_type, task_data, result, elapsed, None

            except Exception as e:
                last_error = repr(e)
                elapsed = time.perf_counter() - task_start

                print(
                    f"[WARM {task_number}/{total_tasks}] FAILED "
                    f"{task_type}: {task_data} "
                    f"(attempt {attempt}/{max_attempts}, {elapsed:.2f}s) "
                    f"- {last_error}",
                    flush=True,
                )

                if attempt < max_attempts:
                    delay = min(attempt * 5, 30)

                    print(
                        f"[WARM {task_number}/{total_tasks}] "
                        f"Retrying in {delay}s...",
                        flush=True,
                    )

                    time.sleep(delay)

        return task_type, task_data, None, (
            time.perf_counter() - task_start
        ), last_error

    with ThreadPoolExecutor(max_workers=WARM_CACHE_WORKERS) as executor:

        tasks = {}

        task_number = 0

        for team_data in teams_to_warm:
            task_number += 1

            future = executor.submit(
                run_warm_task,
                task_number,
                "team",
                team_data,
                warm_team,
            )

            tasks[future] = "team"

        for game_data in games_to_warm:
            task_number += 1

            future = executor.submit(
                run_warm_task,
                task_number,
                "game",
                game_data,
                warm_game,
            )

            tasks[future] = "game"

        completed_teams = 0
        completed_games = 0
        completed = 0

        for future in as_completed(tasks):

            task_type = tasks[future]
            completed += 1

            try:
                result_type, task_data, result, elapsed, error = future.result()

                if error:
                    success = False
                    failure_reasons.append(
                        f"{result_type} warming failed: {task_data} - {error}"
                    )

                elif result_type == "team":
                    completed_teams += 1

                else:
                    completed_games += 1

                print(
                    f"[WARM] PROGRESS {completed}/{total_tasks} "
                    f"| Teams: {completed_teams}/{len(teams_to_warm)} "
                    f"| Games: {completed_games}/{len(games_to_warm)} "
                    f"| Elapsed: {time.perf_counter() - warm_start:.1f}s",
                    flush=True,
                )

            except Exception as e:
                success = False

                print(
                    f"[WARM] UNEXPECTED ERROR {task_type}: {e}",
                    flush=True,
                )

    print(
        f"[WARM] Detail cache warming finished: "
        f"{completed_teams}/{len(teams_to_warm)} teams, "
        f"{completed_games}/{len(games_to_warm)} games "
        f"in {time.perf_counter() - warm_start:.2f}s",
        flush=True,
    )

    if failure_reasons:
        print("[WARM] FAILED SUMMARY:", flush=True)

        for reason in failure_reasons:
            print(f"[WARM] FAILURE: {reason}", flush=True)

    else:
        print("[WARM] ALL CACHE WARMING STEPS PASSED", flush=True)

    if success:
        update_metadata(
            last_cache_warm=current_timestamp(),
            data_version=str(version),
        )

    return success


@router.get("/api/version")
def version():
    active_version = get_data_version()
    model_versions = get_model_versions(active_version)

    print(
        f"VERSION REQUEST: Active version = {active_version}",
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

@router.post("/api/recover")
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


@router.post("/api/rewarm")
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


@router.post("/api/update/data")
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
    
@router.post("/api/update/model")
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
    
    
def apply_cached_live_score(game: dict, cached_score: dict | None):
    if cached_score is None:
        return game

    for field in (
        "home_score",
        "away_score",
        "status",
        "game_phase",
        "phase_detail",
        "phase_remaining",
        "actual_slop",
        "actual_watchability",
        "watchability_percentile",
        "slop_percentile",
    ):
        value = cached_score.get(field)

        if value is not None:
            game[field] = value

    return game


def apply_live_score(game: dict, league: str, game_date: str):
    timestamp = pd.Timestamp(game_date)

    if timestamp.tzinfo is None:
        timestamp = timestamp.tz_localize("UTC")

    cache_date = timestamp.tz_convert(
        ZoneInfo("America/Toronto")
    ).strftime("%Y-%m-%d")

    score_cache_key = make_cache_key(
        "live-score",
        1,
        {
            "league": league,
            "game_id": str(game["game_id"]),
            "date": cache_date,
        },
    )

    return apply_cached_live_score(
        game,
        get_cached(score_cache_key),
    )


async def process_league_games(
    current_league,
    dates,
    cache_lookup,
    request,
    version,
    local_tz,
    timezone,
):
    cached_by_date = {}
    missing_dates = []

    slot = request.state.dataset_slot

    # Identify initial cache hits and misses
    for current_date in dates:
        cached_date = cache_lookup[(current_league, current_date)]

        if cached_date is not None:
            cached_by_date[current_date] = cached_date
        else:
            missing_dates.append(current_date)

    if missing_dates:
        model_version = await run_in_threadpool(
            get_model_version,
            version,
            current_league,
        )

        # Same league, dataset, model, version and timezone
        # means requests must share same prediction lock
        lock_key = (
            str(version),
            slot,
            str(model_version),
            current_league,
            timezone,
        )

        prediction_lock = await get_league_prediction_lock(
            lock_key
        )

        async with prediction_lock:

            # Another request may have populated Redis while
            # this request was waiting for the lock
            missing_cache_keys = [
                make_cache_key(
                    "games",
                    version,
                    {
                        "league": current_league,
                        "date": current_date,
                        "timezone": timezone,
                    },
                )
                for current_date in missing_dates
            ]

            refreshed_results = await run_in_threadpool(
                get_cached_many,
                missing_cache_keys,
            )

            still_missing = []

            for current_date, cached_result in zip(
                missing_dates,
                refreshed_results,
            ):
                if cached_result is not None:
                    cached_by_date[current_date] = cached_result
                else:
                    still_missing.append(current_date)

            print(
                f"{current_league}: "
                f"{len(cached_by_date)} cached dates, "
                f"{len(still_missing)} missing dates "
                f"(after lock check)"
                f"\n\n{'-' * 65}\n",
                flush=True,
            )

            print(
                f"[GAMES PREDICTION CHECK] "
                f"League: {current_league} | "
                f"Requested dates: {len(dates)} | "
                f"Initially missing: {len(missing_dates)} | "
                f"Still missing: {len(still_missing)}",
                flush=True,
            )

            print(
                f"[GAMES PREDICTION DATES] "
                f"League: {current_league} | "
                f"Dates: {still_missing}",
                flush=True,
            )

            # Group remaining consecutive missing dates
            missing_groups = []

            for current_date in still_missing:
                if not missing_groups:
                    missing_groups.append([current_date])
                    continue

                previous_date = pd.Timestamp(
                    missing_groups[-1][-1]
                )

                current_timestamp = pd.Timestamp(current_date)

                if (
                    current_timestamp - previous_date
                ).days == 1:
                    missing_groups[-1].append(current_date)
                else:
                    missing_groups.append([current_date])


            # Only block team predictions if games actually need predictions
            if missing_groups:
                await acquire_games_priority()

                try:
                    # Predict only dates that are still missing
                    for date_group in missing_groups:

                        group_start = pd.Timestamp(date_group[0])
                        group_end = pd.Timestamp(date_group[-1])

                        prediction_start = (
                            group_start - pd.Timedelta(days=1)
                        )

                        days_ahead = (
                            (group_end - prediction_start).days + 2
                        )

                        _, processed_path = get_dataset_paths(
                            current_league,
                            slot,
                        )

                        predictions = await run_prediction(
                            priority=0,
                            start_date=prediction_start,
                            days_ahead=days_ahead,
                            league=current_league,
                            model_version=model_version,
                            processed_path=processed_path,
                        )

                        if predictions.empty:
                            predictions = pd.DataFrame(
                                columns=PREDICTION_FEATURES
                            )
                        else:
                            predictions["game_id"] = (
                                predictions["game_id"].astype(str)
                            )

                            predictions["date"] = pd.to_datetime(
                                predictions["date"],
                                utc=True,
                                errors="coerce",
                            )

                        for column in PREDICTION_FEATURES:
                            if column not in predictions.columns:
                                predictions[column] = None

                        predictions["status"] = (
                            predictions["status"].fillna(
                                encode_game_status("UNKNOWN")
                            )
                        )

                        predictions["game_phase"] = (
                            predictions["game_phase"].fillna(
                                encode_game_phase("UNKNOWN")
                            )
                        )

                        local_dates = None

                        if not predictions.empty:
                            local_dates = (
                                predictions["date"]
                                .dt.tz_convert(local_tz)
                                .dt.strftime("%Y-%m-%d")
                            )

                        # Cache each date separately
                        for current_date in date_group:

                            if predictions.empty:
                                date_games = pd.DataFrame(
                                    columns=PREDICTION_FEATURES
                                )
                            else:
                                date_games = predictions[
                                    local_dates == current_date
                                ].copy()

                            date_games = date_games[
                                PREDICTION_FEATURES
                            ].copy()

                            date_games["league"] = current_league

                            date_games = date_games.astype(
                                object
                            ).where(
                                pd.notna(date_games),
                                None,
                            )

                            date_result = date_games.to_dict(
                                orient="records"
                            )

                            date_cache_key = make_cache_key(
                                "games",
                                version,
                                {
                                    "league": current_league,
                                    "date": current_date,
                                    "timezone": timezone,
                                },
                            )

                            cache_result(
                                request,
                                date_cache_key,
                                date_result,
                            )

                            cached_by_date[current_date] = date_result

                finally:
                    await release_games_priority()


    # Return games in requested date order
    league_games = []

    for current_date in dates:
        league_games.extend(
            cached_by_date.get(current_date, [])
        )

    return league_games


@router.get("/api/games")
async def games(request: Request):

    start_time = time.perf_counter()

    league = request.query_params.get("league")
    sport = request.query_params.get("sport")
    start_date = request.query_params.get("start")
    end_date = request.query_params.get("end")
    team = request.query_params.get("team")
    game_id = request.query_params.get("id")

    timezone = request.query_params.get(
        "timezone",
        "America/Toronto",
    )

    try:
        local_tz = ZoneInfo(timezone)
    except Exception:
        return JSONResponse(
            status_code=400,
            content={"error": f"Invalid timezone: {timezone}"},
        )

    version = request.state.cache_version

    # ---------------------------------
    # GETTING SPORT OR LEAGUE
    # ---------------------------------

    if sport:
        leagues = SPORT_LEAGUES.get(sport.lower())

        if leagues is None:
            return JSONResponse(
                status_code=400,
                content={"error": f"Unknown sport: {sport}"}
            )

    elif league:

        if league not in SPORT_CONFIG:
            return JSONResponse(
                status_code=400,
                content={"error": f"Unknown league: {league}"}
            )

        leagues = [league]

    else:
        leagues = list(SPORT_CONFIG.keys())

    # ---------------------------------
    # GET DATE RANGE
    # ---------------------------------

    try:
        if start_date:
            first_date = pd.Timestamp(start_date).normalize()
        else:
            first_date = pd.Timestamp.now(tz="UTC").normalize()

        if end_date:
            last_date = pd.Timestamp(end_date).normalize()
        else:
            last_date = first_date + pd.Timedelta(days=6)

        if last_date < first_date:
            return JSONResponse(
                status_code=400,
                content={"error": "End date must be on or after start date"}
            )

    except Exception:
        return JSONResponse(
            status_code=400,
            content={"error": "Invalid date range"}
        )

    # Pad dates by 1 day on each side
    cache_start = first_date - pd.Timedelta(days=1)
    cache_end = last_date + pd.Timedelta(days=1)

    dates = [
        date.strftime("%Y-%m-%d")
        for date in pd.date_range(
            cache_start,
            cache_end,
            freq="D",
        )
    ]

    all_games = []

    # ---------------------------------
    # FETCH ALL CACHE HITS CONCURRENTLY
    # ---------------------------------

    cache_tasks = [
        (current_league, date)
        for current_league in leagues
        for date in dates
    ]

    cache_keys = [
        make_cache_key(
            "games",
            version,
            {
                "league": current_league,
                "date": date,
                "timezone": timezone,
            },
        )
        for current_league, date in cache_tasks
    ]

    cache_results = await run_in_threadpool(
        get_cached_many,
        cache_keys,
    )

    print(
        f"[GAMES TIMING] Initial cache lookup: "
        f"{time.perf_counter() - start_time:.4f}s | "
        f"Keys: {len(cache_keys)}",
        flush=True,
    )

    cache_lookup = {
        key: result
        for key, result in zip(cache_tasks, cache_results)
    }

    # ---------------------------------
    # PROCESS ALL LEAGUES CONCURRENTLY
    # ---------------------------------

    league_results = await asyncio.gather(
        *[
            process_league_games(
                current_league=current_league,
                dates=dates,
                cache_lookup=cache_lookup,
                request=request,
                version=version,
                local_tz=local_tz,
                timezone=timezone,
            )
            for current_league in leagues
        ],
        return_exceptions=True,
    )

    print(
        f"[GAMES TIMING] League processing: "
        f"{time.perf_counter() - start_time:.4f}s",
        flush=True,
    )


    all_games = []
    failed_leagues = []

    for current_league, league_result in zip(leagues, league_results):

        if isinstance(league_result, asyncio.CancelledError):
            raise league_result

        if isinstance(league_result, Exception):
            failed_leagues.append(current_league)

            print(
                f"[GAMES ERROR] {current_league.upper()} failed: "
                f"{type(league_result).__name__}: {league_result}",
                flush=True,
            )

            continue

        all_games.extend(league_result)

    if failed_leagues:
        print(
            f"[GAMES WARNING] Failed leagues: {', '.join(failed_leagues)}",
            flush=True,
        )

    # If every league failed report a provider/service failure
    # Empty list should mean processing succeeded but no games were found
    if failed_leagues and len(failed_leagues) == len(leagues):
        return JSONResponse(
            status_code=503,
            content={
                "error": "Unable to retrieve games from any requested league.",
                "failed_leagues": failed_leagues,
            },
        )


    # ---------------------------------
    # APPLY REQUEST FILTERS
    # ---------------------------------

    if all_games:
        games_df = pd.DataFrame(all_games)

        if game_id:
            games_df = games_df[
                games_df["game_id"].astype(str) == str(game_id)
            ]

        if team:
            games_df = games_df[
                (games_df["home_name"] == team) |
                (games_df["away_name"] == team)
            ]

        games_df = games_df.astype(object).where(
            pd.notna(games_df),
            None,
        )

        result = games_df.to_dict(
            orient="records"
        )

    else:
        result = []

    print(
        f"[GAMES TIMING] Filtering and DataFrame: "
        f"{time.perf_counter() - start_time:.4f}s | "
        f"Games: {len(result)}",
        flush=True,
    )

    # ---------------------------------
    # APPLY LATEST LIVE SCORES (BATCHED)
    # ---------------------------------

    score_games = [
        game for game in result
        if game.get("date") and game.get("league")
    ]

    score_keys = []

    for game in score_games:
        timestamp = pd.Timestamp(game["date"])

        if timestamp.tzinfo is None:
            timestamp = timestamp.tz_localize("UTC")

        cache_date = timestamp.tz_convert(
            ZoneInfo("America/Toronto")
        ).strftime("%Y-%m-%d")

        score_keys.append(
            make_cache_key(
                "live-score",
                1,
                {
                    "league": game["league"],
                    "game_id": str(game["game_id"]),
                    "date": cache_date,
                },
            )
        )

    score_results = await run_in_threadpool(
        get_cached_many,
        score_keys,
    )

    print(
        f"[GAMES TIMING] Live-score lookup: "
        f"{time.perf_counter() - start_time:.4f}s | "
        f"Keys: {len(score_keys)}",
        flush=True,
    )

    for game, cached_score in zip(score_games, score_results):
        apply_cached_live_score(game, cached_score)

    # ---------------------------------
    # CACHE COMPLETE REQUEST
    # ---------------------------------

    elapsed = time.perf_counter() - start_time


    return cached_response(result)


def build_team_result(
    league,
    team_slug,
    team_id,
    team_name,
    version,
    processed_path,
    games,
):
    start_time = time.perf_counter()

    processed = get_processed_data(processed_path)

    processed = processed.copy()

    processed["game_id"] = processed["game_id"].astype(str).str.replace(
        r"\.0$",
        "",
        regex=True
    )

    processed = processed.drop_duplicates(
        subset=["game_id"],
        keep="last",
    ).copy()

    processed["home_last_game_id"] = (
        processed["home_last_game_id"]
        .astype(str)
        .str.replace(r"\.0$", "", regex=True)
    )

    processed["away_last_game_id"] = (
        processed["away_last_game_id"]
        .astype(str)
        .str.replace(r"\.0$", "", regex=True)
    )

    processed["date"] = pd.to_datetime(
        processed["date"],
        utc=True
    )

    # ---------------------------------
    # RESOLVE TEAM FULL NAME
    # ---------------------------------

    team_full_name = team_name

    if team_id:
        team_games = processed[
            (processed["home_id"].astype(str) == str(team_id)) |
            (processed["away_id"].astype(str) == str(team_id))
        ].copy()

    else:
        # Match against short names and full names
        home_matches = (
            processed["home_name"].fillna("").map(slugify) == team_slug
        ) | (
            processed["home_full_name"].fillna("").map(slugify) == team_slug
        )

        away_matches = (
            processed["away_name"].fillna("").map(slugify) == team_slug
        ) | (
            processed["away_full_name"].fillna("").map(slugify) == team_slug
        )

        matches = processed[home_matches | away_matches]

        if not matches.empty:
            first_match = matches.iloc[0]

            if home_matches.loc[first_match.name]:
                team_full_name = first_match["home_full_name"]
            else:
                team_full_name = first_match["away_full_name"]

        # Filter using the resolved full name
        team_games = processed[
            (processed["home_full_name"] == team_full_name) |
            (processed["away_full_name"] == team_full_name)
        ].copy()

    # Only completed games
    team_games = team_games[
        team_games["actual_slop"].notna()
    ].copy()

    team_games = team_games.drop_duplicates(
        subset=["game_id"],
        keep="last",
    )

    season = None
    team_badness = None
    wins = 0
    losses = 0
    point_diff = 0

    if team_games.empty:
        print(f"No completed games found for team ID {team_id}")
    else:
        latest_game = (
            team_games
            .sort_values("date", ascending=False)
            .iloc[0]
        )

        season = latest_game["season"]

        # Determine whether team was home or away
        if team_id:
            is_home = (
                str(latest_game["home_id"]) == str(team_id)
            )
        else:
            is_home = (
                latest_game["home_full_name"] == team_full_name
            )

        # Get team's badness
        if is_home:
            team_badness = latest_game["home_badness"]
            team_score = latest_game["home_score"]
            opponent_score = latest_game["away_score"]
            team_full_name = latest_game["home_full_name"]
        else:
            team_badness = latest_game["away_badness"]
            team_score = latest_game["away_score"]
            opponent_score = latest_game["home_score"]
            team_full_name = latest_game["away_full_name"]

        # ---------------------------------
        # CALCULATE CURRENT SEASON RECORD
        # ---------------------------------

        # Only count completed regular season games
        season_games = team_games[
            team_games["season"] == season
        ].copy()

        if "season_type" in season_games.columns:
            season_games = season_games[
                season_games["season_type"] == 2
            ].copy()
        elif "is_postseason" in season_games.columns:
            season_games = season_games[
                season_games["is_postseason"] == 0
            ].copy()

        # Determine which side the team played on
        if team_id:
            home_mask = (
                season_games["home_id"].astype(str) == str(team_id)
            )
            away_mask = (
                season_games["away_id"].astype(str) == str(team_id)
            )
        else:
            home_mask = (
                season_games["home_full_name"] == team_full_name
            )
            away_mask = (
                season_games["away_full_name"] == team_full_name
            )

        # Get the team's score and opponent's score for every game
        season_games["team_score"] = np.where(
            home_mask,
            season_games["home_score"],
            season_games["away_score"],
        )

        season_games["opponent_score"] = np.where(
            home_mask,
            season_games["away_score"],
            season_games["home_score"],
        )

        # Ensure scores are numeric
        season_games["team_score"] = pd.to_numeric(
            season_games["team_score"],
            errors="coerce",
        )

        season_games["opponent_score"] = pd.to_numeric(
            season_games["opponent_score"],
            errors="coerce",
        )

        # Exclude games with missing scores
        season_games = season_games.dropna(
            subset=["team_score", "opponent_score"]
        )

        # Calculate record
        wins = int(
            (season_games["team_score"] > season_games["opponent_score"]).sum()
        )

        losses = int(
            (season_games["team_score"] < season_games["opponent_score"]).sum()
        )

        point_diff = int(
            (
                season_games["team_score"] -
                season_games["opponent_score"]
            ).sum()
        )

        print(
            f"TEAM RECORD DEBUG {league} / {team_full_name}: "
            f"Season={season}, Games={len(season_games)}, "
            f"Record={wins}-{losses}, Point Diff={point_diff}",
            flush=True,
        )

    # ---------------------------------
    # RECENT & UPCOMING GAMES
    # ---------------------------------

    now = pd.Timestamp.now(tz="UTC")

    # ---------------------------------
    # PREVIOUS GAMES FROM CSV
    # ---------------------------------

    previous_games = []

    if not team_games.empty:

        recent_games = (
            team_games
            .sort_values("date", ascending=False)
            .head(15)
        )

        for _, current_game in recent_games.iterrows():

            previous_games.append({
                "game_id": int(float(current_game["game_id"])),
                "date": pd.to_datetime(
                    current_game["date"],
                    utc=True
                ).isoformat(),
                "home_name": current_game["home_name"],
                "away_name": current_game["away_name"],
                "home_full_name": current_game["home_full_name"],
                "away_full_name": current_game["away_full_name"],
                "venue_full_name": current_game["venue_full_name"],
                "status": (
                    current_game.get("status")
                    if pd.notna(current_game.get("status"))
                    else None
                ),
                "game_phase": (
                    current_game.get("game_phase")
                    if pd.notna(current_game.get("game_phase"))
                    else None
                ),
                "phase_detail": (
                    current_game.get("phase_detail")
                    if pd.notna(current_game.get("phase_detail"))
                    else None
                ),
                "home_score": (
                    int(current_game["home_score"])
                    if pd.notna(current_game["home_score"])
                    else None
                ),
                "away_score": (
                    int(current_game["away_score"])
                    if pd.notna(current_game["away_score"])
                    else None
                ),
                "season_type": (
                    int(current_game["season_type"])
                    if "season_type" in current_game.index
                    and pd.notna(current_game["season_type"])
                    else None
                ),
                "is_postseason": (
                    int(current_game["is_postseason"])
                    if pd.notna(current_game["is_postseason"])
                    else 0
                ),
                "slop_percentile": (
                    float(current_game["slop_percentile"])
                    if pd.notna(current_game["slop_percentile"])
                    else None
                ),
                "watchability_percentile": (
                    float(current_game["watchability_percentile"])
                    if pd.notna(current_game["watchability_percentile"])
                    else None
                ),
            })

    # ---------------------------------
    # LIVE & UPCOMING GAMES
    # ---------------------------------

    games = games.copy()

    upcoming_games = []

    if not games.empty:

        games["date"] = pd.to_datetime(
            games["date"],
            utc=True
        )

        # Filter to this team
        if team_id:
            games = games[
                (games["home_id"].astype(str) == str(team_id)) |
                (games["away_id"].astype(str) == str(team_id))
            ].copy()
        else:
            games = games[
                (games["home_full_name"] == team_full_name) |
                (games["away_full_name"] == team_full_name)
            ].copy()

        # Live + upcoming games
        games = games[
            (games["date"] > now) |
            (
                (games["date"] <= now) &
                (games["actual_slop"].isna())
            )
        ].copy()

        games = games.sort_values(
            "date",
            ascending=True
        )

        games["date"] = games["date"].dt.strftime(
            "%Y-%m-%dT%H:%M:%SZ"
        )

        games = games.astype(object).where(
            pd.notna(games),
            None
        )

        upcoming_games = [
            {
                key: json_safe(value)
                for key, value in game.items()
            }
            for game in games.to_dict(orient="records")
        ]

    else:
        upcoming_games = []

    elapsed = time.perf_counter() - start_time

    # ---------------------------------
    # RETURN
    # ---------------------------------

    result = {
        "team": {
            "name": team_name,
            "full_name": team_full_name,
        },
        "team_badness": (
            float(team_badness)
            if pd.notna(team_badness)
            else None
        ),
        "record": {
            "wins": int(wins),
            "losses": int(losses),
        },
        "league": league,
        "season": str(season) if season is not None else None,
        "win_pct": (
            wins / (wins + losses)
            if wins + losses > 0
            else 0
        ),
        "point_diff": int(point_diff),
        "games_played": wins + losses,
        "recent_games": previous_games,
        "upcoming_games": upcoming_games,
    }

    return result


async def acquire_team_refresh_slot(generation):
    while not is_team_refresh_cancelled(generation):
        try:
            await asyncio.wait_for(
                TEAM_REFRESH_SEMAPHORE.acquire(),
                timeout=0.1,
            )
            return True

        except asyncio.TimeoutError:
            continue

    return False


async def wait_for_team_refresh_delay(generation):
    deadline = time.monotonic() + TEAM_REFRESH_START_DELAY

    while time.monotonic() < deadline:
        if is_team_refresh_cancelled(generation):
            return False

        await asyncio.sleep(0.1)

    return not is_team_refresh_cancelled(generation)


@router.get("/api/team/{league}/{team_slug}")
async def team(league: str, team_slug: str, request: Request):

    start_time = time.perf_counter()

    team_refresh_generation = get_team_refresh_generation()

    team_id = request.query_params.get("id")
    team_name = unslugify(team_slug)

    # ---------------------------------
    # CHECKING IF CACHED
    # ---------------------------------

    version = request.state.cache_version

    cache_key = make_cache_key(
        "team",
        version,
        {
            "league": league,
            "team_slug": team_slug,
            "team_id": str(team_id) if team_id else None,
        },
    )

    refresh = (
        request.query_params.get("refresh", "false").lower() == "true"
    )

    cached = await run_in_threadpool(
        get_cached,
        cache_key,
    )

    # Normal request: return cached data
    # Refresh request: check processed CSV
    if cached is not None and not refresh:
        print(
            f"TEAM CACHE HIT: {league} / {team_slug}",
            flush=True,
        )
        return cached_response(cached)

    if refresh:
        print(
            f"TEAM REFRESH: Rebuilding {league} / {team_slug}",
            flush=True,
        )
    else:
        print(
            f"TEAM CACHE MISS: {league} / {team_slug}",
            flush=True,
        )

    if league not in SPORT_CONFIG:
        return JSONResponse(
            status_code=400,
            content={"error": f"Unknown league: {league}"}
        )

    _, processed_path = get_dataset_paths(
        league,
        request.state.dataset_slot,
    )


    try:
        # Give new league page time to load cached team data
        if not await wait_for_team_refresh_delay(
            team_refresh_generation
        ):
            raise InterruptedError("Team refresh cancelled")

        # Wait for a refresh slot, but remain cancellable while waiting.
        if not await acquire_team_refresh_slot(team_refresh_generation):
            raise InterruptedError("Team refresh cancelled")

        try:
            if is_team_refresh_cancelled(team_refresh_generation):
                raise InterruptedError("Team refresh cancelled")

            await acquire_team_prediction(team_refresh_generation)

            try:
                # Check again after acquiring priority gate
                if is_team_refresh_cancelled(team_refresh_generation):
                    raise InterruptedError("Team refresh cancelled")

                prediction_start = pd.Timestamp.now(tz="UTC")

                model_version = await run_in_threadpool(
                    get_model_version,
                    version,
                    league,
                )

                games = await run_prediction(
                    priority=1,
                    league=league,
                    start_date=prediction_start,
                    days_ahead=14,
                    model_version=model_version,
                    processed_path=processed_path,
                    cancel_check=lambda: is_team_refresh_cancelled(
                        team_refresh_generation
                    ),
                )

                if is_team_refresh_cancelled(team_refresh_generation):
                    raise InterruptedError("Team refresh cancelled")

                result = await run_in_threadpool(
                    build_team_result,
                    league,
                    team_slug,
                    team_id,
                    team_name,
                    version,
                    processed_path,
                    games,
                )

                if is_team_refresh_cancelled(team_refresh_generation):
                    raise InterruptedError("Team refresh cancelled")

            finally:
                await release_team_prediction()

        finally:
            TEAM_REFRESH_SEMAPHORE.release()

    except InterruptedError:
        print(
            f"TEAM REFRESH CANCELLED: {league} / {team_slug}",
            flush=True,
        )

        if cached is not None:
            return cached_response(cached)

        return JSONResponse(
            status_code=409,
            content={"detail": "Team refresh cancelled"},
        )

        # Preserve any existing cached result
        if cached is not None:
            return cached_response(cached)

        return JSONResponse(
            status_code=409,
            content={"detail": "Team refresh cancelled"},
        )


    # ---------------------------------
    # COMPARE AGAINST EXISTING CACHE
    # ---------------------------------

    if refresh and cached is not None:

        if result == cached:

            print(
                f"TEAM REFRESH: No changes detected for "
                f"{league} / {team_slug}",
                flush=True,
            )

            # Keep existing cached response
            return cached_response(cached)

        print(
            f"TEAM REFRESH: Changes detected for "
            f"{league} / {team_slug}. Updating cache.",
            flush=True,
        )

    # Do not cache results from an obsolete refresh
    if is_team_refresh_cancelled(team_refresh_generation):
        print(
            f"TEAM REFRESH CANCELLED BEFORE CACHE: "
            f"{league} / {team_slug}",
            flush=True,
        )

        if cached is not None:
            return cached_response(cached)

        return JSONResponse(
            status_code=409,
            content={"detail": "Team refresh cancelled"},
        )

    # Cache on miss or replace stale data
    await run_in_threadpool(
        cache_result,
        request,
        cache_key,
        result,
    )

    return cached_response(result)


@router.get("/api/game/{game_id}")
async def game(game_id: str, request: Request):

    start_time = time.perf_counter()

    league = request.query_params.get("league")
    game_date = request.query_params.get("date")

    if not league:
        return JSONResponse(
            status_code=400,
            content={"error": f"Missing league"}
        )

    if not game_date:
        return JSONResponse(
            status_code=400,
            content={"error": f"Missing date"}
        )

    if league not in SPORT_CONFIG:
        return JSONResponse(
            status_code=400,
            content={"error": f"Unknown league: {league}"}
        )

    _, processed_path = get_dataset_paths(
        league,
        request.state.dataset_slot,
    )

    # ---------------------------------
    # GET GAME DATE
    # ---------------------------------

    try:
        parsed_date = pd.Timestamp(game_date)

        if parsed_date.tzinfo is not None:
            parsed_date = parsed_date.tz_convert(
                ZoneInfo("America/Toronto")
            )

        date_key = parsed_date.strftime("%Y-%m-%d")

        # Keep a normalized timestamp for the rest of the endpoint
        game_date = parsed_date.normalize()

    except Exception:
        return JSONResponse(
            status_code=400,
            content={"error": "Invalid date"}
        )

    # ---------------------------------
    # CHECKING IF CACHED
    # ---------------------------------

    version = request.state.cache_version

    cache_key = make_cache_key(
        "game",
        version,
        {
            "game_id": game_id,
            "league": league,
            "date": date_key,
        },
    )

    cached = await run_in_threadpool(
        get_cached,
        cache_key,
    )

    if cached is not None:
        print(
            f"GAME CACHE HIT: {league} / {game_id}",
            flush=True,
        )

        apply_live_score(
            cached,
            league,
            cached.get("date", game_date),
        )

        return cached_response(cached)

    print(
        f"GAME CACHE MISS: {league} / {game_id}",
        flush=True,
    )

    # ---------------------------------
    # GET GAME PREDICTION
    # ---------------------------------

    prediction_start = game_date - pd.Timedelta(days=1)
    prediction_end = game_date + pd.Timedelta(days=1)

    days_ahead = (
        (prediction_end - prediction_start).days + 2
    )

    model_version = await run_in_threadpool(
        get_model_version,
        version,
        league,
    )

    await acquire_games_priority()

    try:
        games = await run_prediction(
            priority=0,
            league=league,
            start_date=prediction_start,
            days_ahead=days_ahead,
            model_version=model_version,
            processed_path=processed_path,
        )

    finally:
        await release_games_priority()

    if games.empty:
        return JSONResponse(
            status_code=400,
            content={"error": f"Game not found"}
        )

    games["game_id"] = (
        games["game_id"]
        .astype(str)
    )

    game = games[
        games["game_id"] == str(game_id)
    ].copy()

    if game.empty:
        return JSONResponse(
            status_code=400,
            content={"error": f"Game not found"}
        )

    game = game.iloc[0]

    # ---------------------------------
    # GET LAST 5 HOME TEAM GAMES
    # ---------------------------------

    processed = await run_in_threadpool(
        get_processed_data,
        processed_path,
    )

    processed = processed.copy()

    processed["date"] = pd.to_datetime(
        processed["date"],
        utc=True
    )

    current_game_date = pd.Timestamp(
        game["date"]
    ).tz_convert("UTC")

    home_recent_games = (
        processed[
            (
                (processed["home_full_name"] == game["home_full_name"]) |
                (processed["away_full_name"] == game["home_full_name"])
            )
            &
            (processed["date"] < current_game_date)
            &
            processed["home_score"].notna()
            &
            processed["away_score"].notna()
        ]
        .sort_values("date", ascending=False)
        .head(5)
    )

    home_recent_games = [
        {
            "game_id": int(float(row["game_id"])),
            "date": row["date"].isoformat(),
            "home_name": row["home_name"],
            "away_name": row["away_name"],
            "home_full_name": row["home_full_name"],
            "away_full_name": row["away_full_name"],
            "home_score": int(row["home_score"]),
            "away_score": int(row["away_score"]),
            "is_postseason": int(row["is_postseason"]),
            "status": (
                row.get("status")
                if pd.notna(row.get("status"))
                else None
            ),
            "game_phase": (
                row.get("game_phase")
                if pd.notna(row.get("game_phase"))
                else None
            ),
            "phase_detail": (
                row.get("phase_detail")
                if pd.notna(row.get("phase_detail"))
                else None
            ),
            "season_type": (
                int(row["season_type"])
                if pd.notna(row["season_type"])
                else None
            ),
            "slop_percentile": (
                float(row["slop_percentile"])
                if pd.notna(row["slop_percentile"])
                else None
            ),
            "watchability_percentile": (
                float(row["watchability_percentile"])
                if pd.notna(row["watchability_percentile"])
                else None
            ),
        }
        for _, row in home_recent_games.iterrows()
    ]

    # ---------------------------------
    # GET LAST 5 AWAY TEAM GAMES
    # ---------------------------------

    away_recent_games = (
        processed[
            (
                (processed["home_full_name"] == game["away_full_name"]) |
                (processed["away_full_name"] == game["away_full_name"])
            )
            &
            (processed["date"] < current_game_date)
            &
            processed["home_score"].notna()
            &
            processed["away_score"].notna()
        ]
        .sort_values("date", ascending=False)
        .head(5)
    )

    away_recent_games = [
        {
            "game_id": int(float(row["game_id"])),
            "date": row["date"].isoformat(),
            "home_name": row["home_name"],
            "away_name": row["away_name"],
            "home_full_name": row["home_full_name"],
            "away_full_name": row["away_full_name"],
            "home_score": int(row["home_score"]),
            "away_score": int(row["away_score"]),
            "is_postseason": int(row["is_postseason"]),
            "status": (
                row.get("status")
                if pd.notna(row.get("status"))
                else None
            ),
            "game_phase": (
                row.get("game_phase")
                if pd.notna(row.get("game_phase"))
                else None
            ),
            "phase_detail": (
                row.get("phase_detail")
                if pd.notna(row.get("phase_detail"))
                else None
            ),
            "season_type": (
                int(row["season_type"])
                if pd.notna(row["season_type"])
                else None
            ),
            "slop_percentile": (
                float(row["slop_percentile"])
                if pd.notna(row["slop_percentile"])
                else None
            ),
            "watchability_percentile": (
                float(row["watchability_percentile"])
                if pd.notna(row["watchability_percentile"])
                else None
            ),
        }
        for _, row in away_recent_games.iterrows()
    ]

    # ---------------------------------
    # RETURN GAME
    # ---------------------------------

    result = {}

    for column in GAME_FEATURES:

        if column not in game.index:
            continue

        value = game[column]

        if pd.isna(value):
            value = None

        elif isinstance(value, np.integer):
            value = int(value)

        elif isinstance(value, np.floating):
            value = float(value)

        result[column] = value

    result["league"] = league

    result["home_recent_games"] = home_recent_games
    result["away_recent_games"] = away_recent_games

    elapsed = time.perf_counter() - start_time
    print(f"Game {game_id} took {elapsed:.3f}s")

    # Cache the original prediction response
    cache_result(request, cache_key, result)

    # Overlay the latest independently cached score
    apply_live_score(
        result,
        league,
        result["date"],
    )

    return cached_response(result)

@router.get("/api/game/{game_id}/score")
async def game_score(game_id: str, request: Request):

    league = request.query_params.get("league")
    game_date = request.query_params.get("date")

    if not league:
        return JSONResponse(
            status_code=400,
            content={"error": "Missing league"}
        )

    if not game_date:
        return JSONResponse(
            status_code=400,
            content={"error": "Missing date"}
        )

    if league not in SPORT_CONFIG:
        return JSONResponse(
            status_code=400,
            content={"error": f"Unknown league: {league}"}
        )

    try:
        parsed_date = pd.Timestamp(game_date)

        if parsed_date.tzinfo is None:
            cache_date = parsed_date.strftime("%Y-%m-%d")
        else:
            cache_date = parsed_date.tz_convert(
                ZoneInfo("America/Toronto")
            ).strftime("%Y-%m-%d")

    except Exception:
        return JSONResponse(
            status_code=400,
            content={"error": "Invalid date"}
        )

    score_cache_key = make_cache_key(
        "live-score",
        1,  # Stable version; independent of prediction versions
        {
            "league": league,
            "game_id": str(game_id),
            "date": cache_date,
        },
    )

    version = request.state.cache_version

    score_start = time.perf_counter()

    # ---------------------------------
    # CHECK REDIS BEFORE READING CSV
    # ---------------------------------

    cached_score = get_cached(score_cache_key)

    if league == "pwhl":
        print(
            f"PWHL REDIS DEBUG {game_id}: {cached_score}",
            flush=True,
        )

    if cached_score is not None:

        fetched_at = cached_score.get("fetched_at")

        is_completed = cached_score.get("actual_slop") is not None

        is_fresh = (
            fetched_at is not None
            and time.time() - float(fetched_at) < LIVE_SCORE_CACHE_SECONDS
        )

        if is_completed or is_fresh:

            print(
                f"SCORE {game_id}: returning Redis cache "
                f"(completed={is_completed}, fresh={is_fresh})\n"
                f"\n{'-' * 65}\n",
                flush=True,
            )

            return cached_response({
                "game_id": int(game_id),
                "home_score": cached_score.get("home_score"),
                "away_score": cached_score.get("away_score"),
                "actual_slop": cached_score.get("actual_slop"),
                "actual_watchability": cached_score.get("actual_watchability"),
                "watchability_percentile": cached_score.get("watchability_percentile"),
                "slop_percentile": cached_score.get("slop_percentile"),
                "status": cached_score.get("status"),
                "game_phase": cached_score.get("game_phase"),
                "phase_detail": cached_score.get("phase_detail"),
                "phase_remaining": cached_score.get("phase_remaining"),
            })

    print(f"SCORE {game_id}: starting CSV read", flush=True)

    # ---------------------------------
    # CHECK PROCESSED CSV FOR COMPLETED GAME
    # ---------------------------------

    _, processed_path = get_dataset_paths(
        league,
        request.state.dataset_slot,
    )

    processed = await run_in_threadpool(
        get_processed_data,
        processed_path,
    )

    processed = processed.copy()

    if "game_phase" not in processed.columns:
        processed["game_phase"] = -1

    if "phase_detail" not in processed.columns:
        processed["phase_detail"] = None

    print(
        f"SCORE {game_id}: CSV read took "
        f"{time.perf_counter() - score_start:.3f}s",
        flush=True,
    )

    processed["game_id"] = (
        processed["game_id"]
        .astype(str)
        .str.replace(r"\.0$", "", regex=True)
    )

    completed_game = processed[
        processed["game_id"] == str(game_id)
    ]

    if not completed_game.empty:

        completed_game = completed_game.iloc[-1]

        if pd.notna(completed_game["actual_slop"]):

            home_score = (
                int(completed_game["home_score"])
                if pd.notna(completed_game["home_score"])
                else None
            )

            away_score = (
                int(completed_game["away_score"])
                if pd.notna(completed_game["away_score"])
                else None
            )

            actual_slop = float(completed_game["actual_slop"])

            actual_watchability = (
                float(completed_game["actual_watchability"])
                if pd.notna(completed_game["actual_watchability"])
                else None
            )

            watchability_percentile = (
                float(completed_game["watchability_percentile"])
                if pd.notna(completed_game["watchability_percentile"])
                else None
            )

            slop_percentile = (
                float(completed_game["slop_percentile"])
                if pd.notna(completed_game["slop_percentile"])
                else None
            )

            status = (
                cached_score.get("status")
                if cached_score is not None else None
            )

            game_phase = (
                int(completed_game["game_phase"])
                if pd.notna(completed_game["game_phase"])
                else (
                    cached_score.get("game_phase")
                    if cached_score is not None else None
                )
            )

            phase_detail = (
                completed_game["phase_detail"]
                if pd.notna(completed_game["phase_detail"])
                else (
                    cached_score.get("phase_detail")
                    if cached_score is not None else None
                )
            )

            phase_remaining = (
                cached_score.get("phase_remaining")
                if cached_score is not None else None
            )

            print(
                f"Completed game found in processed CSV: "
                f"{league} / Game {game_id} "
                f"({home_score}-{away_score})",
                flush=True,
            )

            # ---------------------------------
            # UPDATE PER-DATE REDIS CACHE
            # ---------------------------------

            date_cache_key = make_cache_key(
                "games",
                version,
                {
                    "league": league,
                    "date": cache_date,
                    "timezone": "America/Toronto",
                }
            )

            cached_games = get_cached(date_cache_key)

            if cached_games is not None:

                for cached_game in cached_games:

                    if str(cached_game.get("game_id")) == str(game_id):

                        cached_game["home_score"] = home_score
                        cached_game["away_score"] = away_score
                        cached_game["actual_slop"] = actual_slop
                        cached_game["actual_watchability"] = actual_watchability
                        cached_game["watchability_percentile"] = watchability_percentile
                        cached_game["slop_percentile"] = slop_percentile
                        cached_game["status"] = status
                        cached_game["game_phase"] = game_phase
                        cached_game["phase_detail"] = phase_detail
                        cached_game["phase_remaining"] = phase_remaining

                        set_cached(
                            date_cache_key,
                            cached_games,
                        )

                        print(
                            f"Updated completed game in date cache: "
                            f"{league} / Game {game_id}",
                            flush=True,
                        )

                        break

            # ---------------------------------
            # UPDATE INDIVIDUAL GAME CACHE
            # ---------------------------------

            game_cache_key = make_cache_key(
                "game",
                version,
                {
                    "game_id": game_id,
                    "league": league,
                    "date": cache_date,
                },
            )

            cached_game = get_cached(game_cache_key)

            if cached_game is not None:

                cached_game["home_score"] = home_score
                cached_game["away_score"] = away_score
                cached_game["actual_slop"] = actual_slop
                cached_game["actual_watchability"] = actual_watchability
                cached_game["watchability_percentile"] = watchability_percentile
                cached_game["slop_percentile"] = slop_percentile
                cached_game["status"] = status
                cached_game["game_phase"] = game_phase
                cached_game["phase_detail"] = phase_detail
                cached_game["phase_remaining"] = phase_remaining

                set_cached(
                    game_cache_key,
                    cached_game,
                )

                print(
                    f"Updated completed game detail cache: "
                    f"{league} / Game {game_id}",
                    flush=True,
                )

            set_cached(
                score_cache_key,
                {
                    "game_id": int(game_id),
                    "home_score": home_score,
                    "away_score": away_score,
                    "status": status,
                    "game_phase": game_phase,
                    "phase_detail": phase_detail,
                    "phase_remaining": phase_remaining,
                    "actual_slop": actual_slop,
                    "actual_watchability": actual_watchability,
                    "watchability_percentile": watchability_percentile,
                    "slop_percentile": slop_percentile,
                },
                ttl=86400,
            )

            return cached_response({
                "game_id": int(game_id),
                "home_score": home_score,
                "away_score": away_score,
                "status": status,
                "game_phase": game_phase,
                "phase_detail": phase_detail,
                "phase_remaining": phase_remaining,
                "actual_slop": actual_slop,
                "actual_watchability": actual_watchability,
                "watchability_percentile": watchability_percentile,
                "slop_percentile": slop_percentile,
            })

    # ---------------------------------
    # GET EXISTING REDIS SCORE
    # ---------------------------------

    cached_home_score = (
        cached_score.get("home_score")
        if cached_score is not None else None
    )
    cached_away_score = (
        cached_score.get("away_score")
        if cached_score is not None else None
    )
    cached_status = (
        cached_score.get("status")
        if cached_score is not None else None
    )
    cached_game_phase = (
        cached_score.get("game_phase")
        if cached_score is not None else None
    )

    cached_phase_detail = (
        cached_score.get("phase_detail")
        if cached_score is not None else None
    )

    cached_phase_remaining = (
        cached_score.get("phase_remaining")
        if cached_score is not None else None
    )

    game_data = None

    # ---------------------------------
    # GET GAME METADATA AND CACHE FALLBACKS
    # ---------------------------------

    date_cache_key = make_cache_key(
        "games",
        version,
        {
            "league": league,
            "date": cache_date,
            "timezone": "America/Toronto",
        }
    )

    cached_games = get_cached(date_cache_key)

    if cached_games is not None:
        for cached_game in cached_games:

            if str(cached_game.get("game_id")) == str(game_id):

                # Preserve data for inserting missing raw CSV row
                game_data = dict(cached_game)

                if cached_home_score is None:
                    cached_home_score = cached_game.get("home_score")

                if cached_away_score is None:
                    cached_away_score = cached_game.get("away_score")

                if cached_status is None:
                    cached_status = cached_game.get("status")

                if cached_game_phase is None:
                    cached_game_phase = cached_game.get("game_phase")

                if cached_phase_detail is None:
                    cached_phase_detail = cached_game.get("phase_detail")

                if cached_phase_remaining is None:
                    cached_phase_remaining = cached_game.get("phase_remaining")

                break

    # ---------------------------------
    # ALWAYS FETCH A FRESH LIVE SCORE
    # ---------------------------------

    provider_start = time.perf_counter()
    print(f"SCORE {game_id}: fetching provider score", flush=True)

    try:
        async with LIVE_SCORE_SEMAPHORE:
            score = await run_in_threadpool(
                get_live_score,
                league,
                game_id,
                game_date,
            )
    except Exception as e:
        print(f"Live score provider failed: {e}", flush=True)
        score = {}

    print(
        f"SCORE {game_id}: provider took "
        f"{time.perf_counter() - provider_start:.3f}s",
        flush=True,
    )

    score = score or {}

    if league == "pwhl":
        print(
            f"PWHL SCORE DEBUG {game_id}: "
            f"provider={score}, "
            f"cached_phase={cached_game_phase}, "
            f"cached_detail={cached_phase_detail}",
            flush=True,
        )

    # Provider values take priority; cached values are fallbacks.
    home_score = (
        score.get("home_score")
        if score.get("home_score") is not None
        else cached_home_score
    )

    away_score = (
        score.get("away_score")
        if score.get("away_score") is not None
        else cached_away_score
    )

    status = (
        score.get("status")
        if score.get("status") is not None
        else cached_status
    )

    game_phase = (
        score.get("game_phase")
        if score.get("game_phase") is not None
        else cached_game_phase
    )

    phase_detail = (
        score.get("phase_detail")
        if score.get("phase_detail") is not None
        else cached_phase_detail
    )

    phase_remaining = (
        score.get("phase_remaining")
        if score.get("phase_remaining") is not None
        else cached_phase_remaining
    )

    # ---------------------------------
    # PERSIST NEWLY COMPLETED GAME (BATCHED)
    # ---------------------------------

    is_completed = (
        home_score is not None
        and away_score is not None
        and is_final_game_status(status)
    )

    if is_completed:

        print(
            f"SCORE {game_id}: game completed; "
            f"queuing for batch persistence",
            flush=True,
        )

        slot = request.state.dataset_slot

        # Release this requests reader lease BEFORE waiting for batch
        # Otherwise the batch writer could wait on requests that are
        # themselves waiting for batch to finish
        try:
            await run_in_threadpool(
                release_dataset_reader,
                slot,
            )

            request.state.dataset_reader_released = True

        except Exception as e:
            print(
                f"SCORE {game_id}: failed to release dataset reader: {e}",
                flush=True,
            )

            return JSONResponse(
                status_code=503,
                content={
                    "error": "Could not release dataset reader"
                },
            )

        try:
            result = await enqueue_completed_game(
                league=league,
                slot=slot,
                game={
                    "game_id": game_id,
                    "home_score": home_score,
                    "away_score": away_score,
                    "game_phase": game_phase,
                    "phase_detail": phase_detail,
                    "game_data": game_data,
                },
            )

        except Exception as e:
            print(
                f"SCORE {game_id}: batched persistence failed: {e}",
                flush=True,
            )

            return JSONResponse(
                status_code=500,
                content={
                    "error": "Could not persist completed game"
                },
            )

        print(
            f"SCORE {game_id}: successfully persisted through batch",
            flush=True,
        )

        # ---------------------------------
        # REFRESH BOTH TEAM CACHES
        # ---------------------------------

        base_url = os.environ.get("NEXT_PUBLIC_API_URL")
        secret = os.environ.get("CACHE_WARM_KEY")

        if base_url and secret:

            home_name = (
                game_data.get("home_name")
                if game_data else None
            )

            away_name = (
                game_data.get("away_name")
                if game_data else None
            )

            home_id = (
                game_data.get("home_id")
                if game_data else None
            )

            away_id = (
                game_data.get("away_id")
                if game_data else None
            )

            teams_to_refresh = [
                (home_name, home_id),
                (away_name, away_id),
            ]

            for team_name, team_id in teams_to_refresh:

                if not team_name:
                    print(
                        f"[TEAM CACHE] Missing team name for "
                        f"{league} / Game {game_id}",
                        flush=True,
                    )
                    continue

                try:
                    await run_in_threadpool(
                        refresh_team_cache,
                        base_url,
                        secret,
                        version,
                        league,
                        team_name,
                        team_id,
                    )

                except Exception as exc:
                    print(
                        f"[TEAM CACHE] FAILED to refresh "
                        f"{league} / {team_name}: {repr(exc)}",
                        flush=True,
                    )

        else:
            print(
                "[TEAM CACHE] Missing NEXT_PUBLIC_API_URL or "
                "CACHE_WARM_KEY. Skipping team refresh.",
                flush=True,
            )

        return cached_response({
            "game_id": int(game_id),
            "home_score": result["home_score"],
            "away_score": result["away_score"],
            "status": encode_game_status("FINAL"),
            "game_phase": result.get("game_phase", game_phase),
            "phase_detail": result.get("phase_detail", phase_detail),
            "phase_remaining": phase_remaining,
            "actual_slop": result["actual_slop"],
            "actual_watchability": result["actual_watchability"],
            "watchability_percentile": result["watchability_percentile"],
            "slop_percentile": result["slop_percentile"],
        })

    # ---------------------------------
    # UPDATE LIVE-SCORE CACHE
    # ---------------------------------

    if any(
        score.get(field) is not None
        for field in (
            "home_score",
            "away_score",
            "status",
            "game_phase",
            "phase_detail",
            "phase_remaining",
        )
    ):
        set_cached(
            score_cache_key,
            {
                "game_id": int(game_id),
                "home_score": home_score,
                "away_score": away_score,
                "status": status,
                "game_phase": game_phase,
                "phase_detail": phase_detail,
                "phase_remaining": phase_remaining,
                "actual_slop": (
                    cached_score.get("actual_slop")
                    if cached_score is not None else None
                ),
                "actual_watchability": (
                    cached_score.get("actual_watchability")
                    if cached_score is not None else None
                ),
                "watchability_percentile": (
                    cached_score.get("watchability_percentile")
                    if cached_score is not None else None
                ),
                "slop_percentile": (
                    cached_score.get("slop_percentile")
                    if cached_score is not None else None
                ),
                "fetched_at": time.time(),
            },
            ttl=86400,
        )

    # ---------------------------------
    # UPDATE PER-DATE REDIS CACHE
    # ---------------------------------

    if cached_games is not None:
        for cached_game in cached_games:
            if str(cached_game.get("game_id")) == str(game_id):
                cached_game["home_score"] = home_score
                cached_game["away_score"] = away_score
                cached_game["status"] = status
                cached_game["game_phase"] = game_phase
                cached_game["phase_detail"] = phase_detail
                cached_game["phase_remaining"] = phase_remaining

                set_cached(date_cache_key, cached_games)
                break

    # ---------------------------------
    # UPDATE INDIVIDUAL GAME CACHE
    # ---------------------------------

    game_cache_key = make_cache_key(
        "game",
        version,
        {
            "game_id": game_id,
            "league": league,
            "date": cache_date,
        },
    )

    cached_game_detail = get_cached(game_cache_key)

    if cached_game_detail is not None:
        cached_game_detail["home_score"] = home_score
        cached_game_detail["away_score"] = away_score
        cached_game_detail["status"] = status
        cached_game_detail["game_phase"] = game_phase
        cached_game_detail["phase_detail"] = phase_detail
        cached_game_detail["phase_remaining"] = phase_remaining

        set_cached(game_cache_key, cached_game_detail)


    print(
        f"SCORE {game_id}: total took "
        f"{time.perf_counter() - score_start:.3f}s\n"
        f"\n{'-' * 65}\n",
        flush=True,
    )

    return cached_response({
        "game_id": int(game_id),
        "home_score": home_score,
        "away_score": away_score,
        "status": status,
        "game_phase": game_phase,
        "phase_detail": phase_detail,
        "phase_remaining": phase_remaining,
        "actual_slop": None,
        "actual_watchability": None,
        "watchability_percentile": None,
        "slop_percentile": None,
    })


@router.get("/api/teams")
def teams(request: Request):

    league = request.query_params.get("league")

    if not league:
        return JSONResponse(
            status_code=400,
            content={"error": "League is required"}
        )

    if league not in SPORT_CONFIG:
        return JSONResponse(
            status_code=400,
            content={"error": "Invalid league"}
        )

    version = request.state.cache_version

    cache_key = make_cache_key(
        "teams",
        version,
        {
            "league": league,
        },
    )

    cached = get_cached(cache_key)

    if cached is not None:
        return cached_response(cached)

    raw_path, processed_path = get_dataset_paths(
        league,
        request.state.dataset_slot,
    )

    result = get_teams(
        league,
        raw_path=raw_path,
        processed_path=processed_path,
    )

    cache_result(request, cache_key, result)

    return cached_response(result)

def refresh_team_cache(
    base_url: str,
    secret: str,
    version: int,
    league: str,
    team_name: str,
    team_id=None,
):
    if not team_name:
        return False

    team_slug = slugify(team_name)

    params = {
        "version": version,
        "refresh": "true",
    }

    if team_id is not None:
        params["id"] = str(team_id)

    response = requests.get(
        f"{base_url}/api/team/{league}/{team_slug}",
        params=params,
        headers={
            "X-Cache-Warm-Key": secret,
        },
        timeout=(5, 60),
    )

    response.raise_for_status()

    print(
        f"[TEAM CACHE] Successfully refreshed "
        f"{league} / {team_name}",
        flush=True,
    )

    return True

def slugify(value):
    return re.sub(
        r"-+",
        "-",
        re.sub(
            r"[^a-z0-9\s-]",
            "",
            value.lower().strip()
        ).replace(" ", "-")
    )

def unslugify(value):
    return " ".join(
        word.capitalize()
        for word in value.split("-")
    )

@router.post("/api/team-refresh/cancel")
async def cancel_team_refresh():
    generation = cancel_team_refresh_generation()

    print(
        f"[TEAM REFRESH] CANCELLATION REQUESTED | "
        f"Generation: {generation}",
        flush=True,
    )

    return {
        "success": True,
        "generation": generation,
    }

app.include_router(router)

if __name__ == "__main__":
    import uvicorn

    uvicorn.run(
        "app:app",
        host="127.0.0.1",
        port=5002,
        workers=APP_WORKERS,
        reload=False,
    )