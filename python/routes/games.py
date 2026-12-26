import os
import asyncio
from fastapi import Request, BackgroundTasks
from fastapi.responses import JSONResponse
from starlette.concurrency import run_in_threadpool
import pandas as pd
import numpy as np
import time
from zoneinfo import ZoneInfo


from config.sports import (
    SPORT_CONFIG,
    SPORT_LEAGUES,
    GAME_FEATURES,
    get_record_config,
)
from services.cache import (
    make_cache_key,
    get_cached_many,
    cached_response,
    apply_cached_live_score,
    get_cached,
    apply_live_score,
    get_model_version,
    cache_result,
    set_cached,
    refresh_team_cache
)
from services.dataset import (
    get_dataset_paths,
    release_dataset_reader
)
from services.games import (
    process_league_games,
    acquire_games_priority,
    release_games_priority,
    is_final_game_status,
    enqueue_completed_game,
    encode_game_status,
    get_processed_revision
)
from services.teams import (
    get_standings,
)
from services.live import (
    get_live_score,
)
from services.data_cache import (
    get_processed_data,
)
from services.predict import (
    run_prediction
)

LIVE_SCORE_CACHE_SECONDS = 30
LIVE_SCORE_SEMAPHORE = asyncio.Semaphore(4)
GAMES_REFRESH_TASKS = set()

GAME_REFRESH_TASKS = set()


async def revalidate_game_cache(
    refresh_key,
    game_id,
    request,
):
    try:
        await game(
            game_id,
            request,
            None,
            True,
        )

    except Exception as exc:
        print(
            f"[GAME CACHE] Revalidation failed for "
            f"{game_id}: {exc}",
            flush=True,
        )

    finally:
        GAME_REFRESH_TASKS.discard(refresh_key)



async def revalidate_games_cache(
    refresh_key,
    current_league,
    dates,
    request,
    version,
    local_tz,
    timezone,
    processed_revision,
):
    try:
        await process_league_games(
            current_league=current_league,
            dates=dates,
            cache_lookup={
                (current_league, date): None
                for date in dates
            },
            request=request,
            version=version,
            local_tz=local_tz,
            timezone=timezone,
            force_refresh_dates=set(dates),
        )

        latest_revision = await run_in_threadpool(
            get_processed_revision,
            current_league,
            request.state.dataset_slot,
        )

        if latest_revision != processed_revision:
            print(
                f"[GAMES CACHE] Dataset changed during refresh "
                f"for {current_league}; not marking cache as fresh.",
                flush=True,
            )
            return

        # Only mark revision after a successful rebuild
        for date in dates:
            revision_key = make_cache_key(
                "games-revision",
                version,
                {
                    "league": current_league,
                    "date": date,
                    "timezone": timezone,
                },
            )

            await run_in_threadpool(
                set_cached,
                revision_key,
                processed_revision,
            )

        print(
            f"[GAMES CACHE] Revalidated {current_league}: {dates}",
            flush=True,
        )

    except Exception as exc:
        print(
            f"[GAMES CACHE] Revalidation failed for "
            f"{current_league}: {exc}",
            flush=True,
        )

    finally:
        GAMES_REFRESH_TASKS.discard(refresh_key)



async def games(
    request: Request,
    background_tasks: BackgroundTasks,
):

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

    cache_keys = []
    revision_keys = []
    current_revisions = {}

    for current_league in leagues:

        revision = await run_in_threadpool(
            get_processed_revision,
            current_league,
            request.state.dataset_slot,
        )

        current_revisions[current_league] = revision

        for date in dates:

            cache_keys.append(
                make_cache_key(
                    "games",
                    version,
                    {
                        "league": current_league,
                        "date": date,
                        "timezone": timezone,
                    },
                )
            )

            revision_keys.append(
                make_cache_key(
                    "games-revision",
                    version,
                    {
                        "league": current_league,
                        "date": date,
                        "timezone": timezone,
                    },
                )
            )

    cache_results, cached_revisions = await asyncio.gather(
        run_in_threadpool(get_cached_many, cache_keys),
        run_in_threadpool(get_cached_many, revision_keys),
    )

    cache_lookup = {
        key: result
        for key, result in zip(cache_tasks, cache_results)
    }

    revision_lookup = {
        key: revision
        for key, revision in zip(cache_tasks, cached_revisions)
    }

    stale_dates = {
        current_league: []
        for current_league in leagues
    }

    missing_dates = {
        current_league: []
        for current_league in leagues
    }

    for current_league in leagues:
        for date in dates:

            cached = cache_lookup[(current_league, date)]
            cached_revision = revision_lookup[(current_league, date)]

            if cached is None:
                missing_dates[current_league].append(date)

            elif cached_revision != current_revisions[current_league]:
                stale_dates[current_league].append(date)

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

    for current_league in leagues:

        dates_to_refresh = stale_dates[current_league]

        if not dates_to_refresh:
            continue

        refresh_key = (
            request.state.dataset_slot,
            version,
            current_league,
            timezone,
            tuple(dates_to_refresh),
            current_revisions[current_league],
        )

        if refresh_key in GAMES_REFRESH_TASKS:
            continue

        GAMES_REFRESH_TASKS.add(refresh_key)

        background_tasks.add_task(
            revalidate_games_cache,
            refresh_key,
            current_league,
            dates_to_refresh,
            request,
            version,
            local_tz,
            timezone,
            current_revisions[current_league],
        )

    print(
        f"[GAMES TIMING] League processing: "
        f"{time.perf_counter() - start_time:.4f}s"
        f"\n\n{'-' * 65}\n",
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

    for current_league, league_result in zip(leagues, league_results):

        if isinstance(league_result, Exception):
            continue

        for date in missing_dates[current_league]:

            revision_key = make_cache_key(
                "games-revision",
                version,
                {
                    "league": current_league,
                    "date": date,
                    "timezone": timezone,
                },
            )

            await run_in_threadpool(
                set_cached,
                revision_key,
                current_revisions[current_league],
            )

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
        f"Games: {len(result)}"
        f"\n\n{'-' * 65}\n",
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
        f"Keys: {len(score_keys)}"
        f"\n\n{'-' * 65}\n",
        flush=True,
    )

    for game, cached_score in zip(score_games, score_results):
        apply_cached_live_score(game, cached_score)

    # ---------------------------------
    # CACHE COMPLETE REQUEST
    # ---------------------------------

    elapsed = time.perf_counter() - start_time


    return cached_response(result)


async def game(
    game_id: str,
    request: Request,
    background_tasks: BackgroundTasks,
    force_refresh: bool = False,
):

    start_time = time.perf_counter()

    league = request.query_params.get("league")
    game_date = request.query_params.get("date")

    force_refresh = (
        request.query_params.get("force_refresh", "false").lower()
        == "true"
    )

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
    slot = request.state.dataset_slot

    cache_key = make_cache_key(
        "game",
        version,
        {
            "game_id": game_id,
            "league": league,
            "date": date_key,
        },
    )

    revision_key = make_cache_key(
        "game-revision",
        version,
        {
            "game_id": game_id,
            "league": league,
            "date": date_key,
        },
    )

    processed_revision = await run_in_threadpool(
        get_processed_revision,
        league,
        slot,
    )

    cached, cached_revision = await asyncio.gather(
        run_in_threadpool(get_cached, cache_key),
        run_in_threadpool(get_cached, revision_key),
    )

    print(
        f"[GAME CACHE DEBUG] {league} / {game_id}\n"
        f"  actual_slop: {cached.get('actual_slop') if cached else None}\n"
        f"  cached_revision: {cached_revision}\n"
        f"  processed_revision: {processed_revision}\n"
        f"  revision_matches: {cached_revision == processed_revision}\n"
        f"  force_refresh: {force_refresh}",
        flush=True,
    )

    if (
        cached is not None
        and (
            not force_refresh
            or cached.get("actual_slop") is not None
        )
    ):

        print(
            f"GAME CACHE HIT: {league} / {game_id}",
            flush=True,
        )

        # Only refresh predictions for games without actual results.
        if (
            cached.get("actual_slop") is None
            and cached_revision != processed_revision
        ):

            refresh_key = (
                slot,
                version,
                league,
                str(game_id),
                processed_revision,
            )

            if refresh_key not in GAME_REFRESH_TASKS:

                GAME_REFRESH_TASKS.add(refresh_key)

                background_tasks.add_task(
                    revalidate_game_cache,
                    refresh_key,
                    game_id,
                    request,
                )

                print(
                    f"[GAME CACHE] Scheduled revalidation: "
                    f"{league} / {game_id}",
                    flush=True,
                )

        apply_live_score(
            cached,
            league,
            cached.get("date", game_date),
        )

        return cached_response(cached)

    if force_refresh:
        print(
            f"GAME CACHE REFRESH: {league} / {game_id}",
            flush=True,
        )

    else:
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

    # ---------------------------------
    # GET CURRENT TEAM STANDINGS
    # ---------------------------------

    standings = await run_in_threadpool(
        get_standings,
        league,
        processed_path=processed_path,
    )

    team_standings = {
        str(team["id"]): team["rank"]
        for team in standings["teams"]
        if team.get("id") is not None
    }

    home_standings = team_standings.get(
        str(game["home_id"])
    )

    away_standings = team_standings.get(
        str(game["away_id"])
    )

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
    result["standings_type"] = get_record_config(league)["standings_type"]

    result["home_standings"] = home_standings
    result["away_standings"] = away_standings

    result["home_recent_games"] = home_recent_games
    result["away_recent_games"] = away_recent_games

    elapsed = time.perf_counter() - start_time
    print(f"Game {game_id} took {elapsed:.3f}s")

    # ---------------------------------
    # CACHE THE ORIGINAL PREDICTION RESPONSE
    # ---------------------------------

    cache_result(request, cache_key, result)

    # Only mark the cache fresh if the dataset did not change
    # while the game was being rebuilt.
    latest_revision = await run_in_threadpool(
        get_processed_revision,
        league,
        slot,
    )

    if latest_revision == processed_revision:

        await run_in_threadpool(
            set_cached,
            revision_key,
            processed_revision,
        )

        print(
            f"[GAME CACHE] Revalidated: {league} / {game_id}",
            flush=True,
        )

    else:
        print(
            f"[GAME CACHE] Dataset changed during rebuild: "
            f"{league} / {game_id}. Leaving revision stale.",
            flush=True,
        )

    # Overlay the latest independently cached score
    apply_live_score(
        result,
        league,
        result["date"],
    )

    return cached_response(result)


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
                        f"{league} / {team_name}: {repr(exc)}"
                        f"\n\n{'-' * 65}\n",
                        flush=True,
                    )

        else:
            print(
                "[TEAM CACHE] Missing NEXT_PUBLIC_API_URL or "
                "CACHE_WARM_KEY. Skipping team refresh."
                f"\n\n{'-' * 65}\n",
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

