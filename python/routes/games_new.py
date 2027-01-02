
import os
import time
import pandas as pd
import numpy as np
import asyncio

from zoneinfo import ZoneInfo
from fastapi import Request, BackgroundTasks, Query
from fastapi.responses import JSONResponse
from starlette.concurrency import run_in_threadpool

from config.sports import (
    SPORT_CONFIG,
    SPORT_LEAGUES,
    GAME_FEATURES,
    get_record_config,
)

from services.json import json_safe

from services.cache import (
    make_cache_key,
    get_cached,
    cache_result,
    set_cached,
    get_model_version,
    get_cached_many,
    cached_response,
    apply_cached_live_score,
    refresh_team_cache,
)

from services.dataset import (
    get_dataset_paths,
    release_dataset_reader,
)

from services.data_cache import (
    get_processed_data,
)

from services.teams import (
    build_team_result,
    calculate_team_record,
    get_pregame_team_standings,
)

from services.games import (
    acquire_games_priority,
    release_games_priority,
    get_processed_revision,
    process_league_games,
    is_final_game_status,
    enqueue_completed_game,
    encode_game_status,
)

from services.live import (
    get_live_score,
)

from services.predict import (
    run_prediction,
    acquire_team_prediction,
    release_team_prediction,
)

from services.refresh import (
    get_team_refresh_generation,
    is_team_refresh_cancelled,
)

from services.slugify import (
    slugify,
)

LIVE_SCORE_CACHE_SECONDS = 30
GAMES_REFRESH_TASKS = set()
GAME_REFRESH_TASKS = set()
LIVE_SCORE_SEMAPHORE = asyncio.Semaphore(4)
LIVE_SCORE_LOCKS = {}


async def get_game_live_score(game_id, league, date):
    try:
        async with LIVE_SCORE_SEMAPHORE:
            return await run_in_threadpool(
                get_live_score,
                league,
                game_id,
                date,
            ) or {}

    except Exception as exc:
        print(
            f"[GAME LIVE SCORE] Failed for "
            f"{league} / {game_id}: {exc}\n",
            flush=True,
        )
        return {}


def apply_game_live_score(game_data, live_score):
    for field in (
        "home_score",
        "away_score",
        "status",
        "game_phase",
        "phase_detail",
        "phase_remaining",
    ):
        value = live_score.get(field)

        if value is not None:
            game_data[field] = value

    return game_data



async def process_game(
    game_id: str,
    league: str,
    date: str,
    request: Request,
    force_refresh: bool = False,
):
    start_time = time.perf_counter()

    # ---------------------------------
    # VALIDATE LEAGUE
    # ---------------------------------

    if not league:
        return JSONResponse(
            status_code=400,
            content={"error": "Missing league"},
        )

    if league not in SPORT_CONFIG:
        return JSONResponse(
            status_code=400,
            content={"error": f"Unknown league: {league}"},
        )

    # ---------------------------------
    # GET ACTIVE DATASET
    # ---------------------------------

    slot = request.state.dataset_slot
    version = request.state.cache_version

    raw_path, processed_path = get_dataset_paths(
        league,
        slot,
    )

    # ---------------------------------
    # VALIDATE, NORMALIZE, AND PAD DATE
    # ---------------------------------

    try:
        parsed_date = pd.Timestamp(date)

        if parsed_date.tzinfo is not None:
            parsed_date = parsed_date.tz_convert(
                ZoneInfo("America/Toronto")
            )

        date_key = parsed_date.strftime("%Y-%m-%d")
        game_date = parsed_date.normalize()

    except Exception:
        return JSONResponse(
            status_code=400,
            content={"error": "Invalid date"},
        )


    # ---------------------------------
    # CHECK GAME CACHE
    # ---------------------------------

    cache_key = make_cache_key(
        "game",
        version,
        {
            "game_id": str(game_id),
            "league": league,
            "date": date_key,
        },
    )

    revision_key = make_cache_key(
        "game-revision",
        version,
        {
            "game_id": str(game_id),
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

    if (
        cached is not None
        and cached_revision == processed_revision
        and not force_refresh
    ):
        print(
            f"[GAME NEW CACHE] HIT: {league} / {game_id}\n",
            flush=True,
        )

        return cached

    print(
        f"[GAME NEW CACHE] "
        f"{'REFRESH' if force_refresh else 'MISS/STALE'}: "
        f"{league} / {game_id}\n",
        flush=True,
    )

    # ---------------------------------
    # GET MODEL VERSION
    # ---------------------------------

    model_version = await run_in_threadpool(
        get_model_version,
        version,
        league,
    )

    # ---------------------------------
    # GENERATE GAME PREDICTION
    # ---------------------------------

    prediction_start = game_date - pd.Timedelta(days=1)
    prediction_end = game_date + pd.Timedelta(days=1)

    days_ahead = (
        (prediction_end - prediction_start).days + 2
    )

    await acquire_games_priority()

    try:
        games_df = await run_prediction(
            priority=0,
            league=league,
            start_date=prediction_start,
            days_ahead=days_ahead,
            model_version=model_version,
            processed_path=processed_path,
        )

    finally:
        await release_games_priority()

    if games_df is None or games_df.empty:
        return JSONResponse(
            status_code=404,
            content={"error": "Game not found"},
        )

    # ---------------------------------
    # FIND REQUESTED GAME
    # ---------------------------------

    games_df = games_df.copy()

    games_df["game_id"] = (
        games_df["game_id"]
        .astype(str)
        .str.replace(r"\.0$", "", regex=True)
    )

    matching_game = games_df[
        games_df["game_id"] == str(game_id)
    ]

    if matching_game.empty:
        return JSONResponse(
            status_code=404,
            content={"error": "Game not found"},
        )

    game_row = matching_game.iloc[0]

    # ---------------------------------
    # EXTRACT GAME EXCLUSIVE DATA
    # ---------------------------------

    result = {}

    # Preserve the same game fields exposed by the old route.
    for column in GAME_FEATURES:

        if column not in game_row.index:
            continue

        value = game_row[column]

        if pd.isna(value):
            value = None

        elif isinstance(value, np.integer):
            value = int(value)

        elif isinstance(value, np.floating):
            value = float(value)

        elif isinstance(value, np.bool_):
            value = bool(value)

        result[column] = value

    # These identifiers/names are required to assemble the
    # home and away team responses.
    required_team_fields = (
        "game_id",
        "home_id",
        "away_id",
        "home_name",
        "away_name",
        "home_full_name",
        "away_full_name",
    )

    for column in required_team_fields:

        if column in game_row.index:
            value = game_row[column]

            if pd.isna(value):
                value = None

            elif isinstance(value, np.integer):
                value = int(value)

            elif isinstance(value, np.floating):
                value = float(value)

            result[column] = value

    result["game_id"] = str(game_id)
    result["league"] = league
    result["standings_type"] = get_record_config(
        league
    )["standings_type"]

    # ---------------------------------
    # CACHE GAME EXCLUSIVE DATA
    # ---------------------------------

    cache_result(
        request,
        cache_key,
        result,
    )

    # Only mark the cache fresh if the dataset did not
    # change while the prediction was being generated.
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

    else:
        print(
            f"[GAME NEW CACHE] Dataset changed during "
            f"processing: {league} / {game_id}",
            flush=True,
        )

    print(
        f"[GAME NEW] Processed {league} / {game_id} "
        f"in {time.perf_counter() - start_time:.3f}s",
        flush=True,
    )

    return result


def get_game_team_record(
    league,
    processed_path,
    game_date,
    season,
    team_id,
):
    processed = get_processed_data(processed_path).copy()

    processed["date"] = pd.to_datetime(
        processed["date"],
        utc=True,
        errors="coerce",
    )

    processed["season"] = pd.to_numeric(
        processed["season"],
        errors="coerce",
    )

    for column in ("home_id", "away_id"):
        processed[column] = (
            processed[column]
            .astype("string")
            .str.strip()
        )

    processed["home_score"] = pd.to_numeric(
        processed["home_score"],
        errors="coerce",
    )

    processed["away_score"] = pd.to_numeric(
        processed["away_score"],
        errors="coerce",
    )

    kickoff = pd.Timestamp(game_date)

    if kickoff.tzinfo is None:
        kickoff = kickoff.tz_localize("UTC")
    else:
        kickoff = kickoff.tz_convert("UTC")

    prior_completed = processed[
        (processed["date"] < kickoff)
        & processed["actual_slop"].notna()
        & processed["home_score"].notna()
        & processed["away_score"].notna()
    ]

    season_games = processed[
        (processed["season"] == float(season))
        & (processed["date"] < kickoff)
        & processed["actual_slop"].notna()
        & processed["home_score"].notna()
        & processed["away_score"].notna()
    ].copy()

    season_games = season_games.drop_duplicates(
        subset=["game_id"],
        keep="last",
    )

    if "season_type" in season_games.columns:
        season_games = season_games[
            pd.to_numeric(
                season_games["season_type"],
                errors="coerce",
            ) == 2
        ].copy()

    elif "is_postseason" in season_games.columns:
        season_games = season_games[
            pd.to_numeric(
                season_games["is_postseason"],
                errors="coerce",
            ) == 0
        ].copy()

    return calculate_team_record(
        season_games,
        str(team_id),
        "",
        league,
    )


def get_team_recent_games_before_date(
    processed_path,
    game_date,
    team_id,
    limit=5,
):
    processed = get_processed_data(processed_path).copy()

    processed["date"] = pd.to_datetime(
        processed["date"],
        utc=True,
        errors="coerce",
    )

    processed["home_id"] = (
        processed["home_id"].astype("string").str.strip()
    )

    processed["away_id"] = (
        processed["away_id"].astype("string").str.strip()
    )

    kickoff = pd.Timestamp(game_date)

    if kickoff.tzinfo is None:
        kickoff = kickoff.tz_localize("UTC")
    else:
        kickoff = kickoff.tz_convert("UTC")

    team_id = str(team_id)

    recent = processed[
        (
            (processed["home_id"] == team_id)
            | (processed["away_id"] == team_id)
        )
        & (processed["date"] < kickoff)
        & processed["actual_slop"].notna()
    ].copy()

    recent = (
        recent
        .drop_duplicates(subset=["game_id"], keep="last")
        .sort_values("date", ascending=False)
        .head(limit)
    )

    recent = recent.astype(object).where(
        pd.notna(recent),
        None,
    )

    return recent.to_dict(orient="records")



async def build_game_teams(
    league,
    game_data,
    request,
):
    slot = request.state.dataset_slot
    version = request.state.cache_version

    raw_path, processed_path = get_dataset_paths(
        league,
        slot,
    )

    # ---------------------------------
    # GET TEAM IDENTIFIERS
    # ---------------------------------

    home_id = game_data.get("home_id")
    away_id = game_data.get("away_id")

    home_name = game_data.get("home_name")
    away_name = game_data.get("away_name")

    if not home_name or not away_name:
        raise ValueError(
            "Game is missing home or away team names"
        )

    if pd.isna(home_id) or pd.isna(away_id):
        raise ValueError(
            "Game is missing home or away team IDs"
        )

    home_id = str(home_id)
    away_id = str(away_id)

    # ---------------------------------
    # GET TEAM PREDICTION DATA
    # ---------------------------------

    model_version = await run_in_threadpool(
        get_model_version,
        version,
        league,
    )

    generation = get_team_refresh_generation()

    await acquire_team_prediction(
        generation,
        is_team_refresh_cancelled,
    )

    try:
        if is_team_refresh_cancelled(generation):
            raise InterruptedError(
                "Team prediction cancelled"
            )

        prediction_start = pd.Timestamp.now(tz="UTC")

        team_games = await run_prediction(
            priority=1,
            league=league,
            start_date=prediction_start,
            days_ahead=14,
            model_version=model_version,
            processed_path=processed_path,
            cancel_check=lambda: is_team_refresh_cancelled(
                generation
            ),
        )

    finally:
        await release_team_prediction()

    if team_games is None:
        team_games = pd.DataFrame()

    # ---------------------------------
    # BUILD HOME TEAM
    # ---------------------------------

    home_team = await run_in_threadpool(
        build_team_result,
        league,
        slugify(str(home_name)),
        home_id,
        str(home_name),
        raw_path,
        processed_path,
        team_games,
    )

    # ---------------------------------
    # BUILD AWAY TEAM
    # ---------------------------------

    away_team = await run_in_threadpool(
        build_team_result,
        league,
        slugify(str(away_name)),
        away_id,
        str(away_name),
        raw_path,
        processed_path,
        team_games,
    )

    # ---------------------------------
    # CALCULATE FIXTURE-DATE RECORDS
    # ---------------------------------

    home_record = await run_in_threadpool(
        get_game_team_record,
        league,
        processed_path,
        game_data["date"],
        game_data["season"],
        home_id,
    )

    away_record = await run_in_threadpool(
        get_game_team_record,
        league,
        processed_path,
        game_data["date"],
        game_data["season"],
        away_id,
    )

    # ---------------------------------
    # CALCULATE PREGAME STANDINGS
    # ---------------------------------

    processed = await run_in_threadpool(
        get_processed_data,
        processed_path,
    )

    standings = await run_in_threadpool(
        get_pregame_team_standings,
        league,
        processed,
        game_data["date"],
        game_data["season"],
        home_id,
        away_id,
        game_data["home_full_name"],
        game_data["away_full_name"],
    )

    home_standings = standings["home_standings"]
    away_standings = standings["away_standings"]

    # ---------------------------------
    # GET LAST 5 GAMES BEFORE FIXTURE DATE
    # ---------------------------------

    home_recent_games = await run_in_threadpool(
        get_team_recent_games_before_date,
        processed_path,
        game_data["date"],
        home_id,
        5,
    )

    away_recent_games = await run_in_threadpool(
        get_team_recent_games_before_date,
        processed_path,
        game_data["date"],
        away_id,
        5,
    )

    # ---------------------------------
    # BUILD RESULT
    # ---------------------------------

    result = {
        "home_team": home_team,
        "away_team": away_team,
        "home_recent_games": home_recent_games,
        "away_recent_games": away_recent_games,
        "home_standings": home_standings,
        "away_standings": away_standings,
    }

    for outcome in get_record_config(league)["outcomes"]:
        result[f"home_season_{outcome}"] = home_record["record"][outcome]
        result[f"away_season_{outcome}"] = away_record["record"][outcome]

    return result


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
            f"[GAMES CACHE] Revalidation success\n"
            f"  League: {current_league.upper()}\n"
            f"  Dates: {dates}\n"
            f"\n{'-' * 65}\n",
            flush=True,
        )

    except Exception as exc:
        print(
            f"[GAMES CACHE] Revalidation failed\n"
            f"  League: {current_league.upper()}\n"
            f"  Error: {exc}\n"
            f"\n{'-' * 65}\n",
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
            current_revision = current_revisions[current_league]

            if cached is None:
                missing_dates[current_league].append(date)

            elif cached_revision != current_revision:
                stale_dates[current_league].append(date)

                print(
                    f"[GAMES CACHE STALE] {current_league.upper()}\n"
                    f"  Date: {date}\n"
                    f"  Cached revision: {cached_revision}\n"
                    f"  Current revision: {current_revision}\n"
                    f"\n{'-' * 65}\n",
                    flush=True,
                )

        print(
            f"[GAMES CACHE CHECK] {current_league.upper()}\n"
            f"  Stale: {len(stale_dates[current_league])}\n"
            f"  Missing: {len(missing_dates[current_league])}\n"
            f"  Current revision: {current_revisions[current_league]}\n",
            f"\n{'-' * 65}\n",
            flush=True,
        )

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
            print(
                f"[GAMES CACHE] Refresh already running\n"
                f"  League: {current_league.upper()}\n"
                f"  Dates: {dates_to_refresh}\n"
                f"\n{'-' * 65}\n",
                flush=True,
            )
            continue

        GAMES_REFRESH_TASKS.add(refresh_key)

        print(
            f"[GAMES CACHE] Scheduling background refresh\n"
            f"  League: {current_league.upper()}\n"
            f"  Dates: {dates_to_refresh}\n"
            f"\n{'-' * 65}\n",
            flush=True,
        )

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
        f"[GAMES TIMING] League processing:\n"
        f"  League: {current_league.upper()}\n"
        f"  Elapsed: {time.perf_counter() - start_time:.4f}s\n"
        f"\n{'-' * 65}\n",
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
            f"[GAMES WARNING] Failed leagues: {'\n  '.join(failed_leagues)}",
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
        f"[GAMES TIMING] Filtering and DataFrame:\n"
        f"  Games: {len(result)}\n"
        f"  Elapsed: {time.perf_counter() - start_time:.4f}s\n"
        f"\n{'-' * 65}\n",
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
        f"[GAMES TIMING] Live-score lookup:\n"
        f"  Keys: {len(score_keys)}\n"
        f"  Elapsed: {time.perf_counter() - start_time:.4f}s\n"
        f"\n{'-' * 65}\n",
        flush=True,
    )

    for game, cached_score in zip(score_games, score_results):
        apply_cached_live_score(game, cached_score)

    # ---------------------------------
    # CACHE COMPLETE REQUEST
    # ---------------------------------

    elapsed = time.perf_counter() - start_time


    return cached_response(result)


async def revalidate_game_response(
    refresh_key,
    game_id,
    league,
    date,
    request,
    version,
    response_cache_key,
    response_revision_key,
):
    try:
        slot = request.state.dataset_slot

        # Capture the dataset revision before refreshing.
        processed_revision = await run_in_threadpool(
            get_processed_revision,
            league,
            slot,
        )

        # ---------------------------------
        # REFRESH GAME PREDICTION
        # ---------------------------------

        game_data = await process_game(
            game_id=game_id,
            league=league,
            date=date,
            request=request,
            force_refresh=True,
        )

        if isinstance(game_data, JSONResponse):
            return

        # ---------------------------------
        # REFRESH TEAM COMPARISON
        # ---------------------------------

        team_data = await build_game_teams(
            league=league,
            game_data=game_data,
            request=request,
        )

        result = {
            **game_data,
            **team_data,
        }

        # ---------------------------------
        # APPLY LATEST LIVE SCORE
        # ---------------------------------

        live_score = await get_game_live_score(
            game_id,
            league,
            date,
        )

        result = apply_game_live_score(
            result,
            live_score,
        )

        result = json_safe(result)

        # ---------------------------------
        # UPDATE COMPLETE RESPONSE CACHE
        # ---------------------------------

        cache_result(
            request,
            response_cache_key,
            result,
        )

        # Only mark response fresh if the dataset
        # remained unchanged throughout refresh
        latest_revision = await run_in_threadpool(
            get_processed_revision,
            league,
            slot,
        )

        if latest_revision == processed_revision:

            await run_in_threadpool(
                set_cached,
                response_revision_key,
                processed_revision,
            )

        else:
            print(
                f"[GAME RESPONSE CACHE] Dataset changed "
                f"during refresh: {league} / {game_id}\n",
                flush=True,
            )

        print(
            f"[GAME RESPONSE CACHE] Revalidated: "
            f"{league} / {game_id}\n",
            flush=True,
        )

    except Exception as exc:
        print(
            f"[GAME RESPONSE CACHE] Revalidation failed "
            f"for {league} / {game_id}: {exc}\n",
            flush=True,
        )

    finally:
        GAME_REFRESH_TASKS.discard(refresh_key)


async def game(
    game_id: str,
    request: Request,
    background_tasks: BackgroundTasks,
):
    league = request.query_params.get("league")
    date = request.query_params.get("date")

    if not league:
        return JSONResponse(
            status_code=400,
            content={"error": "League is required"},
        )

    if not date:
        return JSONResponse(
            status_code=400,
            content={"error": "Date is required"},
        )

    if league not in SPORT_CONFIG:
        return JSONResponse(
            status_code=400,
            content={"error": f"Unknown league: {league}"},
        )

    force_refresh = (
        request.query_params.get(
            "force_refresh",
            "false",
        ).lower() == "true"
    )

    version = request.state.cache_version
    slot = request.state.dataset_slot

    # ---------------------------------
    # BUILD COMPLETE RESPONSE CACHE KEYS
    # ---------------------------------

    try:
        parsed_date = pd.Timestamp(date)

        if parsed_date.tzinfo is not None:
            parsed_date = parsed_date.tz_convert(
                ZoneInfo("America/Toronto")
            )

        date_key = parsed_date.strftime("%Y-%m-%d")

    except Exception:
        return JSONResponse(
            status_code=400,
            content={"error": "Invalid date"},
        )

    cache_params = {
        "game_id": str(game_id),
        "league": league,
        "date": date_key,
    }

    response_cache_key = make_cache_key(
        "game-response",
        version,
        cache_params,
    )

    response_revision_key = make_cache_key(
        "game-response-revision",
        version,
        cache_params,
    )

    # ---------------------------------
    # CHECK COMPLETE RESPONSE CACHE
    # ---------------------------------

    processed_revision = await run_in_threadpool(
        get_processed_revision,
        league,
        slot,
    )

    cached_response_data, cached_revision = await asyncio.gather(
        run_in_threadpool(
            get_cached,
            response_cache_key,
        ),
        run_in_threadpool(
            get_cached,
            response_revision_key,
        ),
    )

    if cached_response_data is not None and not force_refresh:

        is_stale = (
            cached_revision != processed_revision
        )

        # ---------------------------------
        # SCHEDULE BACKGROUND REVALIDATION
        # ---------------------------------

        if is_stale or force_refresh:

            refresh_key = (
                slot,
                version,
                league,
                str(game_id),
                date_key,
                processed_revision,
            )

            if refresh_key not in GAME_REFRESH_TASKS:

                GAME_REFRESH_TASKS.add(refresh_key)

                background_tasks.add_task(
                    revalidate_game_response,
                    refresh_key,
                    game_id,
                    league,
                    date,
                    request,
                    version,
                    response_cache_key,
                    response_revision_key,
                )

                print(
                    f"[GAME RESPONSE CACHE] "
                    f"Background refresh scheduled: "
                    f"{league} / {game_id} "
                    f"(stale={is_stale})\n",
                    flush=True,
                )

        print(
            f"[GAME RESPONSE CACHE] "
            f"{'STALE HIT' if is_stale else 'HIT'}: "
            f"{league} / {game_id}\n",
            flush=True,
        )

        # ---------------------------------
        # APPLY LATEST LIVE SCORE
        # ---------------------------------

        live_score = await get_game_live_score(
            game_id,
            league,
            date,
        )

        result = apply_game_live_score(
            dict(cached_response_data),
            live_score,
        )

        result = json_safe(result)

        return cached_response(result)

    # ---------------------------------
    # CACHE MISS: BUILD COMPLETE RESPONSE
    # ---------------------------------

    print(
        f"[GAME RESPONSE CACHE] MISS: "
        f"{league} / {game_id}\n",
        flush=True,
    )

    game_data = await process_game(
        game_id=game_id,
        league=league,
        date=date,
        request=request,
        force_refresh=force_refresh,
    )

    if isinstance(game_data, JSONResponse):
        return game_data

    # ---------------------------------
    # BUILD TEAM COMPARISON
    # ---------------------------------

    try:
        team_data = await build_game_teams(
            league=league,
            game_data=game_data,
            request=request,
        )

    except InterruptedError:
        return JSONResponse(
            status_code=409,
            content={
                "detail": "Team prediction cancelled",
            },
        )

    except Exception as error:
        print(
            f"[NEW GAME] Team assembly failed: {error}",
            flush=True,
        )

        return JSONResponse(
            status_code=500,
            content={
                "error": "Failed to build game team data",
            },
        )

    result = {
        **game_data,
        **team_data,
    }

    # ---------------------------------
    # APPLY LATEST LIVE SCORE
    # ---------------------------------

    live_score = await get_game_live_score(
        game_id,
        league,
        date,
    )

    result = apply_game_live_score(
        result,
        live_score,
    )

    result = json_safe(result)

    # ---------------------------------
    # CACHE COMPLETE RESPONSE
    # ---------------------------------

    cache_result(
        request,
        response_cache_key,
        result,
    )

    latest_revision = await run_in_threadpool(
        get_processed_revision,
        league,
        slot,
    )

    if latest_revision == processed_revision:

        await run_in_threadpool(
            set_cached,
            response_revision_key,
            processed_revision,
        )

    print(
        f"[GAME RESPONSE CACHE] Built complete response: "
        f"{league} / {game_id}\n",
        flush=True,
    )

    return result



async def _game_score(game_id: str, request: Request):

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

    cached_score = await run_in_threadpool(
        get_cached,
        score_cache_key,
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
                if cached_score is not None
                and cached_score.get("status") is not None
                else encode_game_status("FINAL")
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

            cached_games = await run_in_threadpool(
                get_cached,
                date_cache_key,
            )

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

                        await run_in_threadpool(
                            set_cached,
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

            cached_game = await run_in_threadpool(
                get_cached,
                game_cache_key,
            )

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

                await run_in_threadpool(
                    set_cached,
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

    cached_games = await run_in_threadpool(
        get_cached,
        date_cache_key,
    )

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

    print(f"SCORE {game_id}: waiting for provider slot", flush=True)

    semaphore_start = time.perf_counter()

    try:
        async with LIVE_SCORE_SEMAPHORE:

            print(
                f"SCORE {game_id}: acquired provider slot "
                f"after {time.perf_counter() - semaphore_start:.3f}s",
                flush=True,
            )

            provider_start = time.perf_counter()

            score = await run_in_threadpool(
                get_live_score,
                league,
                game_id,
                game_date,
            )

            print(
                f"SCORE {game_id}: actual provider call took "
                f"{time.perf_counter() - provider_start:.3f}s",
                flush=True,
            )

    except Exception as e:
        print(f"Live score provider failed: {e}", flush=True)
        score = {}


    score = score or {}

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
            f"queuing for background batch persistence",
            flush=True,
        )

        slot = request.state.dataset_slot

        # Release reader before the batch writer starts.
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

        if not game_data:
            print(
                f"SCORE {game_id}: cannot queue completed game; "
                f"game metadata missing from date cache",
                flush=True,
            )

            return JSONResponse(
                status_code=503,
                content={
                    "error": "Completed game metadata unavailable"
                },
            )

        # Register game for batch persistence WITHOUT waiting.
        try:
            print(
                f"SCORE {game_id}: BACKGROUND QUEUE ACCEPTED",
                flush=True,
            )

            await enqueue_completed_game(
                league=league,
                slot=slot,
                game={
                    "game_id": game_id,
                    "home_score": home_score,
                    "away_score": away_score,
                    "game_phase": game_phase,
                    "phase_detail": phase_detail,
                    "game_data": game_data,
                    "version": version,
                },
                wait=False,
            )

        except Exception as e:
            print(
                f"SCORE {game_id}: failed to queue persistence: {e}",
                flush=True,
            )

            return JSONResponse(
                status_code=500,
                content={
                    "error": "Could not queue completed game"
                },
            )

        # ---------------------------------
        # UPDATE LIVE SCORE CACHE
        # ---------------------------------

        pending_score = {
            "game_id": int(game_id),
            "home_score": home_score,
            "away_score": away_score,
            "status": encode_game_status("FINAL"),
            "game_phase": game_phase,
            "phase_detail": phase_detail,
            "phase_remaining": phase_remaining,

            # Preserve previously cached metrics.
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
        }

        await run_in_threadpool(
            set_cached,
            score_cache_key,
            pending_score,
            86400,
        )

        print(
            f"SCORE {game_id}: returned immediately; "
            f"persistence running in background",
            flush=True,
        )

        print(
            f"SCORE {game_id}: ABOUT TO RETURN RESPONSE",
            flush=True,
        )

        return cached_response(pending_score)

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
        await run_in_threadpool(
            set_cached,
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
            86400,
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

                await run_in_threadpool(
                    set_cached,
                    date_cache_key,
                    cached_games,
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

    cached_game_detail = await run_in_threadpool(
        get_cached,
        game_cache_key,
    )

    if cached_game_detail is not None:
        cached_game_detail["home_score"] = home_score
        cached_game_detail["away_score"] = away_score
        cached_game_detail["status"] = status
        cached_game_detail["game_phase"] = game_phase
        cached_game_detail["phase_detail"] = phase_detail
        cached_game_detail["phase_remaining"] = phase_remaining

        await run_in_threadpool(
            set_cached,
            game_cache_key,
            cached_game_detail,
        )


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



async def game_score(game_id: str, request: Request):

    league = request.query_params.get("league")
    game_date = request.query_params.get("date")

    lock_key = (
        request.state.dataset_slot,
        request.state.cache_version,
        league,
        str(game_id),
        game_date,
    )

    lock = LIVE_SCORE_LOCKS.get(lock_key)

    if lock is None:
        lock = asyncio.Lock()
        LIVE_SCORE_LOCKS[lock_key] = lock

    async with lock:
        return await _game_score(
            game_id,
            request,
        )