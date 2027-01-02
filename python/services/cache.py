
import redis
import json
import hashlib
import time
import threading
import os
from fastapi import Request, HTTPException

from fastapi.responses import JSONResponse
from fastapi.encoders import jsonable_encoder
import pandas as pd
import numpy as np
import time
import requests
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo
from concurrent.futures import ThreadPoolExecutor, as_completed
import threading

from services.json import json_safe
from config.cache import REDIS_URL
from config.sports import SPORT_CONFIG
from services.update_metadata import (
    update_metadata,
    current_timestamp,
)
from services.validation import validate_games_against_processed
from services.slugify import (
    slugify
)

ACTIVE_VERSION_KEY = "slop-watch:active-data-version"
DATASET_SLOT_PREFIX = "slop-watch:dataset-slot:"
MODEL_VERSIONS_PREFIX = "slop-watch:model-versions:"
LATEST_MODEL_VERSIONS_KEY = "slop-watch:latest-model-versions"

redis_pool = redis.BlockingConnectionPool.from_url(
    REDIS_URL,
    decode_responses=True,
    max_connections=50,
    timeout=5,
    socket_connect_timeout=2,
    socket_timeout=2,
    health_check_interval=30,
)

cache = redis.Redis(connection_pool=redis_pool)

MODEL_VERSIONS_CACHE = {}
MODEL_VERSIONS_LOCK = threading.Lock()
MODEL_VERSIONS_CACHE_MAX = 128

WARM_CACHE_DAYS_START=60
WARM_CACHE_DAYS_END=60

WARM_CACHE_PREVIEW_DAYS_START=30
WARM_CACHE_PREVIEW_DAYS_END=30

WARM_CACHE_WORKERS = int(os.environ.get("WARM_CACHE_WORKERS"))
WARM_TEAM_LIST_WORKERS = int(os.environ.get("WARM_CACHE_WORKERS"))

def debug_redis_connection():
    try:
        info = cache.info("server")
        dbsize = cache.dbsize()

        print("========== REDIS CONNECTION DEBUG ==========", flush=True)
        print(f"Redis version: {info.get('redis_version')}", flush=True)
        print(f"Redis run ID: {info.get('run_id')}", flush=True)
        print(f"Redis DB size: {dbsize}", flush=True)
        print(f"Redis client: {cache.connection_pool.connection_kwargs}", flush=True)
        print("=============================================", flush=True)

    except Exception as e:
        print(f"REDIS CONNECTION DEBUG FAILED: {e}", flush=True)

def make_cache_key(endpoint: str, version: int, params: dict):

    normalized = json.dumps(
        params,
        sort_keys=True,
        default=str,
        separators=(",", ":"),
    )

    digest = hashlib.sha256(
        normalized.encode()
    ).hexdigest()

    return f"slop-watch:v{version}:{endpoint}:{digest}"


def get_cached(key: str):
    try:
        result = cache.get(key)

        if result is None:
            return None

        return json.loads(result)

    except (redis.RedisError, json.JSONDecodeError) as e:
        print(f"Redis read failed: {e}", flush=True)
        return None


def get_cached_many(keys: list[str]) -> list:

    try:
        with cache.pipeline(transaction=False) as pipe:
            for key in keys:
                pipe.get(key)

            results = pipe.execute()

        return [
            json.loads(result) if result is not None else None
            for result in results
        ]

    except (redis.RedisError, json.JSONDecodeError) as e:
        print(f"Redis bulk read failed: {e}", flush=True)
        return [None] * len(keys)


def set_cached(key: str, content, ttl: int = 86400) -> bool:
    try:
        safe_content = json_safe(content)

        return bool(
            cache.set(
                key,
                json.dumps(safe_content, allow_nan=False),
                ex=max(1, ttl),
            )
        )

    except (redis.RedisError, TypeError, ValueError) as e:
        print(f"Redis write failed: {e}", flush=True)
        return False


def get_active_version() -> int:
    try:
        version = cache.get(ACTIVE_VERSION_KEY)

        # Existing active version
        if version is not None:
            return int(version)

        # Initialize a new version if Redis has no version yet.
        # NX ensures only one process initializes it.
        initial_version = time.time_ns()

        cache.set(
            ACTIVE_VERSION_KEY,
            str(initial_version),
            nx=True,
        )

        version = cache.get(ACTIVE_VERSION_KEY)

        if version is None:
            raise RuntimeError("Could not initialize active cache version")

        return int(version)

    except (redis.RedisError, ValueError) as e:
        raise RuntimeError(
            f"Could not retrieve active cache version: {e}"
        ) from e


def set_active_version(version: int):
    try:
        model_versions = get_model_versions(version)

        with cache.pipeline(transaction=True) as pipe:
            pipe.set(
                ACTIVE_VERSION_KEY,
                str(version),
            )

            # Only promote model mappings belonging to successfully activated cache version
            if model_versions:
                pipe.delete(LATEST_MODEL_VERSIONS_KEY)
                pipe.hset(
                    LATEST_MODEL_VERSIONS_KEY,
                    mapping=model_versions,
                )

            pipe.execute()

        print(
            f"ACTIVE CACHE VERSION: {version}",
            flush=True,
        )

        if model_versions:
            print(
                "UPDATED LAST-KNOWN-GOOD MODEL VERSIONS:\n"
                + json.dumps(model_versions, indent=4, default=str),
                flush=True,
            )
        else:
            print(
                f"WARNING: No model versions registered for "
                f"version {version}. Keeping previous fallback.",
                flush=True,
            )

    except redis.RedisError as e:
        raise RuntimeError(
            f"Could not activate cache version: {e}"
        ) from e
    
def set_dataset_slot(cache_version: int, slot: str):
    if slot not in ("primary", "candidate"):
        raise ValueError(f"Invalid dataset slot: {slot}")

    try:
        result = cache.set(
            f"{DATASET_SLOT_PREFIX}{cache_version}",
            slot,
        )

        if not result:
            raise RuntimeError(
                "Redis did not confirm dataset slot update"
            )

    except redis.RedisError as e:
        raise RuntimeError(
            f"Could not save dataset slot: {e}"
        ) from e


def get_dataset_slot(cache_version: int) -> str:
    try:
        slot = cache.get(
            f"{DATASET_SLOT_PREFIX}{cache_version}"
        )

        # Existing versions created before dataset-slot
        # management use the original primary files.
        if slot is None:
            return "primary"

        if slot not in ("primary", "candidate"):
            raise RuntimeError(
                f"Invalid dataset slot registered for "
                f"version {cache_version}: {slot}"
            )

        return slot

    except redis.RedisError as e:
        raise RuntimeError(
            f"Could not retrieve dataset slot: {e}"
        ) from e


def set_model_versions(cache_version: int, model_versions: dict):
    key = f"slop-watch:model-versions:{cache_version}"

    try:
        if not isinstance(model_versions, dict) or not model_versions:
            raise ValueError("Model versions cannot be empty")

        if any(
            not league or version is None
            for league, version in model_versions.items()
        ):
            raise ValueError("Invalid model version mapping")

        mapping = {
            league: str(version)
            for league, version in model_versions.items()
        }

        with cache.pipeline(transaction=True) as pipe:
            pipe.delete(key)
            pipe.hset(key, mapping=mapping)
            pipe.execute()

        with MODEL_VERSIONS_LOCK:
            MODEL_VERSIONS_CACHE.pop(cache_version, None)

    except redis.RedisError as e:
        raise RuntimeError(
            f"Could not save model versions: {e}"
        ) from e


def get_model_versions(cache_version: int):
    key = f"{MODEL_VERSIONS_PREFIX}{cache_version}"

    with MODEL_VERSIONS_LOCK:

        # Return the in-memory mapping if already loaded
        cached = MODEL_VERSIONS_CACHE.get(cache_version)

        if cached is not None:
            return cached.copy()

        try:
            versions = cache.hgetall(key)

            if not versions:
                return None

            # Keep the cache bounded
            if len(MODEL_VERSIONS_CACHE) >= MODEL_VERSIONS_CACHE_MAX:
                oldest = next(iter(MODEL_VERSIONS_CACHE))
                MODEL_VERSIONS_CACHE.pop(oldest)

            MODEL_VERSIONS_CACHE[cache_version] = versions

            return versions.copy()

        except redis.RedisError as e:
            raise RuntimeError(
                f"Could not retrieve model versions: {e}"
            ) from e


def get_model_version(cache_version: int, league: str):
    versions = get_model_versions(cache_version)

    if versions and versions.get(league):
        return versions[league]

    print(
        f"MODEL VERSION MISSING: league={league}, "
        f"cache_version={cache_version}, "
        f"available_versions={versions}",
        flush=True,
    )

    try:
        fallback_versions = cache.hgetall(
            LATEST_MODEL_VERSIONS_KEY
        )

        fallback = fallback_versions.get(league)

        if fallback:
            print(
                f"MODEL VERSION FALLBACK: {league} -> {fallback}",
                flush=True,
            )
            return fallback

        print(
            f"NO FALLBACK MODEL: {league}. "
            f"Available fallback mappings: {fallback_versions}",
            flush=True,
        )

    except redis.RedisError as e:
        print(
            f"Could not retrieve fallback model versions: {e}",
            flush=True,
        )

    raise RuntimeError(
        f"No model version available for {league}. "
        f"Cache version: {cache_version}"
    )


def copy_cached(source_key: str, destination_key: str) -> bool:
    try:
        with cache.pipeline(transaction=True) as pipe:
            pipe.dump(source_key)
            pipe.pttl(source_key)

            value, ttl = pipe.execute()

        if value is None or ttl == -2:
            return False

        if ttl == -1:
            ttl = 0

        cache.restore(
            destination_key,
            ttl,
            value,
            replace=True,
        )

        return True

    except redis.RedisError as e:
        print(f"Redis cache copy failed: {e}", flush=True)
        return False
    

def delete_cached(key: str) -> bool:
    try:
        deleted = cache.delete(key)

        if deleted:
            print(
                f"REDIS CACHE INVALIDATED: {key}",
                flush=True,
            )

        return deleted > 0

    except redis.RedisError as e:
        print(
            f"Redis cache deletion failed: {e}",
            flush=True,
        )
        return False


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
        print(
            f"[WARM +{elapsed:.2f}s] {message}\n"
            f"\n{'-' * 65}\n",
            flush=True
        )

    today = datetime.now(ZoneInfo("America/Toronto")).date()
    start = (today - timedelta(days=WARM_CACHE_DAYS_START)).isoformat()
    end = (today + timedelta(days=WARM_CACHE_DAYS_END)).isoformat()

    # Only get first week of game previews either way
    preview_start = (today - timedelta(days=WARM_CACHE_PREVIEW_DAYS_START)).isoformat()
    preview_end = (today + timedelta(days=WARM_CACHE_PREVIEW_DAYS_END)).isoformat()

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
    league_team_results = []

    def fetch_league_teams(league):

        response = requests.get(
            f"{base_url}/api/teams",
            params={
                "league": league,
                "version": version,
            },
            headers=headers,
            timeout=(15, 300),
        )

        response.raise_for_status()

        return league, response.json()


    # Fetch all league team lists concurrently
    with ThreadPoolExecutor(
        max_workers=WARM_TEAM_LIST_WORKERS
    ) as executor:

        futures = {
            executor.submit(fetch_league_teams, league): league
            for league in SPORT_CONFIG
        }

        for future in as_completed(futures):

            league = futures[future]

            try:
                result_league, teams = future.result()

                league_team_results.append((
                    result_league,
                    teams,
                ))

                log(
                    f"SUCCESS {league} teams list: "
                    f"{len(teams)} teams"
                )

            except Exception as e:

                success = False

                failure_reasons.append(
                    f"{league} team-list warming failed: {repr(e)}"
                )

                log(
                    f"FAILED {league} teams list: {repr(e)}"
                )


    # Build all team cache keys
    team_cache_candidates = []

    for league, teams in league_team_results:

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

            team_cache_candidates.append((
                team_cache_key,
                league,
                str(team_name),
                str(team_id) if team_id is not None else None,
            ))


    # Check all team cache entries using Redis pipeline
    team_cache_keys = [
        candidate[0]
        for candidate in team_cache_candidates
    ]

    team_cache_results = get_cached_many(team_cache_keys)

    for candidate, cached_result in zip(
        team_cache_candidates,
        team_cache_results,
    ):

        _, league, team_name, team_id = candidate

        if cached_result is None:

            teams_to_warm.add((
                league,
                team_name,
                team_id,
            ))

        else:

            teams_cached += 1


    log(
        f"Team collection complete: "
        f"{teams_cached} cached, "
        f"{len(teams_to_warm)} need warming"
    )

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
            f"[WARM REQUEST START]\n"
            f"  TEAM {league} / {team_name}\n"
            f"\n{'-' * 65}\n",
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
            f"[WARM {task_number}/{total_tasks} START]\n"
            f"  GAME {league} / {game_id}\n"
            f"\n{'-' * 65}\n",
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
        f"[WARM] Starting detail cache warming:\n"
        f"  Teams: {len(teams_to_warm)}\n"
        f"  Games {len(games_to_warm)}\n"
        f"  Total Requests: {total_tasks}\n"
        f"\n{'-' * 65}\n",
        flush=True,
    )

    def run_warm_task(task_number, task_type, task_data, warm_function):
        max_attempts = 3
        last_error = None

        for attempt in range(1, max_attempts + 1):
            task_start = time.perf_counter()

            try:
                result = warm_function(task_data)
                elapsed = time.perf_counter() - task_start

                print(
                    f"[WARM {task_number}/{total_tasks}] SUCCESS\n"
                    f"  {task_type.capitalize()}: {result}\n"
                    f"  Attempt: {attempt}/{max_attempts}\n"
                    f"  Elapsed: {elapsed:.2f}s)\n"
                    f"\n{'-' * 65}\n",
                    flush=True,
                )

                return task_type, task_data, result, elapsed, None

            except Exception as e:
                last_error = repr(e)
                elapsed = time.perf_counter() - task_start

                print(
                    f"[WARM {task_number}/{total_tasks}] FAILED\n"
                    f"  {task_type.capitalize()}: {task_data}\n"
                    f"  Attempt: {attempt}/{max_attempts}\n"
                    f"  Elapsed: {elapsed:.2f}s)\n"
                    f"  Error: {last_error}\n"
                    f"\n{'-' * 65}\n",
                    flush=True,
                )

                if attempt < max_attempts:
                    delay = min(attempt * 2, 6)

                    print(
                        f"[WARM {task_number}/{total_tasks}] "
                        f"Retrying in {delay}s...\n"
                        f"\n{'-' * 65}\n",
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
                    f"[WARM] PROGRESS {completed}/{total_tasks}\n"
                    f"  Teams: {completed_teams}/{len(teams_to_warm)}\n"
                    f"  Games: {completed_games}/{len(games_to_warm)}\n"
                    f"  Elapsed: {time.perf_counter() - warm_start:.1f}s\n"
                    f"\n{'-' * 65}\n",
                    flush=True,
                )

            except Exception as e:
                success = False

                print(
                    f"[WARM] UNEXPECTED ERROR {task_type}: {e}"
                    f"\n\n{'-' * 65}\n",
                    flush=True,
                )

    print(
        f"[WARM] Detail cache warming finished:\n"
        f"  Teams: {completed_teams}/{len(teams_to_warm)}\n"
        f"  Games: {completed_games}/{len(games_to_warm)}\n"
        f"  Elapsed: {time.perf_counter() - warm_start:.2f}s\n"
        f"\n{'-' * 65}\n",
        flush=True,
    )

    if failure_reasons:
        print(
            f"[WARM] FAILED SUMMARY:",
            f"\n\n{'-' * 65}\n",
            flush=True
        )

        for reason in failure_reasons:
            print(
                f"[WARM] FAILURE: {reason}"
                f"\n\n{'-' * 65}\n",
                flush=True
            )

    else:
        print(
            f"[WARM] ALL CACHE WARMING STEPS PASSED"
            f"\n\n{'-' * 65}\n",
            flush=True
        )

    if success:
        update_metadata(
            last_cache_warm=current_timestamp(),
            data_version=str(version),
        )

    return success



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

