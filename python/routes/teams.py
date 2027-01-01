from fastapi import Request
from fastapi.responses import JSONResponse
from starlette.concurrency import run_in_threadpool
import pandas as pd
import time


from config.sports import (
    SPORT_CONFIG,
)
from services.cache import (
    make_cache_key,
    cached_response,
    get_cached,
    get_model_version,
    cache_result,
)
from services.dataset import (
    get_dataset_paths,
)
from services.predict import (
    run_prediction,
    acquire_team_prediction,
    release_team_prediction
)
from services.refresh import (
    get_team_refresh_generation,
    wait_for_team_refresh_delay,
    is_team_refresh_cancelled,
    cancel_team_refresh_generation
)
from services.slugify import (
    unslugify
)
from services.teams import (
    acquire_team_refresh_slot,
    build_team_result,
    get_standings,
    TEAM_REFRESH_SEMAPHORE,
)


def teams(request: Request):

    start = time.perf_counter()

    def log(stage):
        print(
            f"[TEAMS TIMING] {stage}: "
            f"{time.perf_counter() - start:.2f}s",
            flush=True,
        )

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
    log("Cache lookup")

    if cached is not None:
        log("Cache hit")
        return cached_response(cached)

    raw_path, processed_path = get_dataset_paths(
        league,
        request.state.dataset_slot,
    )
    log("Dataset paths")

    result = get_standings(
        league,
        raw_path=raw_path,
        processed_path=processed_path,
    )["teams"]
    
    log("get_teams completed")

    cache_result(request, cache_key, result)
    log("Cache write")

    response = cached_response(result)
    log("Response serialization")

    return response


def standings(league: str, request: Request):

    if league not in SPORT_CONFIG:
        return JSONResponse(
            status_code=400,
            content={"error": f"Unknown league: {league}"}
        )

    version = request.state.cache_version

    cache_key = make_cache_key(
        "standings",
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

    result = get_standings(
        league,
        raw_path=raw_path,
        processed_path=processed_path,
    )

    cache_result(request, cache_key, result)

    return cached_response(result)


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
            f"TEAM REFRESH: Rebuilding {league} / {team_slug}"
            f"\n\n{'-' * 65}\n",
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

    raw_path, processed_path = get_dataset_paths(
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

            await acquire_team_prediction(
                team_refresh_generation,
                is_team_refresh_cancelled,
            )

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

                # ---------------------------------
                # GET CACHED TEAM STANDINGS
                # ---------------------------------

                teams_cache_key = make_cache_key(
                    "teams",
                    version,
                    {"league": league},
                )

                standings_teams = await run_in_threadpool(
                    get_cached,
                    teams_cache_key,
                )

                # Fallback if the teams cache has not been populated yet.
                if standings_teams is None:
                    standings_teams = await run_in_threadpool(
                        lambda: get_standings(
                            league,
                            raw_path=raw_path,
                            processed_path=processed_path,
                        )["teams"]
                    )

                    await run_in_threadpool(
                        cache_result,
                        request,
                        teams_cache_key,
                        standings_teams,
                    )

                # ---------------------------------
                # BUILD TEAM RESULT
                # ---------------------------------

                result = await run_in_threadpool(
                    build_team_result,
                    league,
                    team_slug,
                    team_id,
                    team_name,
                    raw_path,
                    processed_path,
                    games,
                    standings_teams,
                )

                if is_team_refresh_cancelled(team_refresh_generation):
                    raise InterruptedError("Team refresh cancelled")

            finally:
                await release_team_prediction()

        finally:
            TEAM_REFRESH_SEMAPHORE.release()

    except InterruptedError:
        print(
            f"TEAM REFRESH CANCELLED: {league} / {team_slug}"
            f"\n\n{'-' * 65}\n",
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
                f"{league} / {team_slug}"
                f"\n\n{'-' * 65}\n",
                flush=True,
            )

            # Keep existing cached response
            return cached_response(cached)

        print(
            f"TEAM REFRESH: Changes detected for "
            f"{league} / {team_slug}. Updating cache."
            f"\n\n{'-' * 65}\n",
            flush=True,
        )

    # Do not cache results from an obsolete refresh
    if is_team_refresh_cancelled(team_refresh_generation):
        print(
            f"TEAM REFRESH CANCELLED BEFORE CACHE: "
            f"{league} / {team_slug}"
            f"\n\n{'-' * 65}\n",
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


async def cancel_team_refresh():
    generation = cancel_team_refresh_generation()

    print(
        f"[TEAM REFRESH] CANCELLATION REQUESTED\n"
        f"  Generation: {generation}\n"
        f"\n{'-' * 65}\n",
        flush=True,
    )

    return {
        "success": True,
        "generation": generation,
    }

