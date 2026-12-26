import pandas as pd
import numpy as np
from pandas.errors import DtypeWarning
import time
import warnings
import re
import os
import requests
import asyncio
from starlette.concurrency import run_in_threadpool

from config.sports import (
    SPORT_CONFIG,
    STATUS_CONFIG,
    SEASON_TYPE_CONFIG,
    PHASE_CONFIG,
    GAME_PHASES,
    DATA_RANGE_YEARS,
    PREDICTION_FEATURES,
    get_record_config,
    encode_game_status,
    encode_game_phase,
)
from services.prediction_scheduler import (
    acquire_games_priority,
    release_games_priority,
)
from services.live_persistence import(
    persist_completed_games_batch,
    normalize_game_id,
)
from services.dataset import (
    begin_dataset_write,
    end_dataset_write,
    get_dataset_paths
)
from services.data_cache import (
    get_processed_data,
)
from services.cache import (
    get_cached_many,
    get_model_version,
    make_cache_key,
    cache_result
)

warnings.filterwarnings("ignore", category=DtypeWarning)


# ---------------------------------
# COMPLETED GAME BATCHING
# ---------------------------------

COMPLETED_GAME_BATCH_DELAY = 0.35

completed_game_batches = {}
completed_game_batch_lock = asyncio.Lock()


def _add_date_columns(df):
    """Normalize dates and add calendar columns."""

    df = df.copy()

    df["date"] = pd.to_datetime(
        df["date"],
        utc=True,
        errors="coerce",
    )

    df["month"] = df["date"].dt.month
    df["day"] = df["date"].dt.day
    df["year"] = df["date"].dt.year

    return df


def fetch_schedule_with_retry(
    schedule_function,
    max_attempts=3,
    **kwargs,
):
    for attempt in range(1, max_attempts + 1):

        try:
            return schedule_function(**kwargs)

        except requests.exceptions.RequestException as exc:

            if attempt == max_attempts:
                raise RuntimeError(
                    f"Schedule provider failed after "
                    f"{max_attempts} attempts: {exc}"
                ) from exc

            delay = 0.5 * (2 ** (attempt - 1))

            print(
                f"[SCHEDULE RETRY] Attempt {attempt}/{max_attempts} "
                f"failed: {exc}. Retrying in {delay}s.",
                flush=True,
            )

            time.sleep(delay)


def fetch_daily_schedule(config, start, end):
    """Fetch standard ESPN schedules one day at a time."""

    schedule_function = config["schedule_function"]
    schedules = []

    current_date = start

    while current_date <= end:

        date_string = current_date.strftime("%Y%m%d")

        df = fetch_schedule_with_retry(
            schedule_function,
            dates=date_string,
            return_as_pandas=True,
            limit=50,
        )

        if df is not None and not df.empty:

            df = _add_date_columns(df)

            df = add_season_type(df, config)

            schedules.append(df)

        current_date += pd.Timedelta(days=1)

    return schedules


def fetch_daily_league_schedule(config, start, end):
    """Fetch soccer schedules one day at a time."""

    schedule_function = config["schedule_function"]
    schedules = []

    current_date = start

    while current_date <= end:

        df = schedule_function(
            league=config["league"],
            dates=current_date.strftime("%Y%m%d"),
            return_as_pandas=True,
            limit=500,
        )

        if df is not None and not df.empty:

            df = df.rename(columns={
                "event_id": "game_id",
                "home_team": "home_name",
                "home_team_id": "home_id",
                "away_team": "away_name",
                "away_team_id": "away_id",
                "venue": "venue_full_name",
            })

            df = _add_date_columns(df)

            df = add_season_type(df, config)

            schedules.append(df)

        current_date += pd.Timedelta(days=1)

    return schedules


def fetch_season_schedule(config, start, end):
    """Fetch PWHL schedules by season."""

    schedule_function = config["schedule_function"]

    first_season = config["schedule_start_season"]

    schedules = []

    for season in range(
        max(start.year, first_season),
        end.year + 1,
    ):

        try:
            df = schedule_function(
                season=season,
                return_as_pandas=True,
            )

        except ValueError as e:

            if "no pwhl season" in str(e).lower():
                continue

            raise

        if df is None or df.empty:
            continue

        df = df.rename(columns={
            "game_date": "date",
            "home_team_id": "home_id",
            "home_team": "home_name",
            "away_team_id": "away_id",
            "away_team": "away_name",
            "venue": "venue_full_name",
        })

        df = _add_date_columns(df)

        # The schedule was fetched for this specific season
        df["season"] = season

        df = add_season_type(df, config)

        df["is_postseason"] = (
            df["season_type"] == 3
        ).astype(int)

        schedules.append(df)

    return schedules


SCHEDULE_FETCHERS = {
    "daily": fetch_daily_schedule,
    "daily_league": fetch_daily_league_schedule,
    "season": fetch_season_schedule,
}


def fetch_schedule(league, start, end):
    """Fetch schedules using the league's configured schedule type."""

    if league not in SPORT_CONFIG:
        raise ValueError(f"Unsupported league: {league}")

    config = SPORT_CONFIG[league]

    schedule_type = config.get("schedule_type")

    fetcher = SCHEDULE_FETCHERS.get(schedule_type)

    if fetcher is None:
        raise ValueError(
            f"Unsupported schedule type '{schedule_type}' "
            f"for league '{league}'"
        )

    return fetcher(config, start, end)


def get_game_status(row, league):

    status_config = STATUS_CONFIG[
        SPORT_CONFIG[league]["status_type"]
    ]

    # Collect status descriptions from configuration.
    raw = " ".join(
        str(row.get(field, ""))
        for field in status_config["fields"]
        if pd.notna(row.get(field))
    ).upper()

    # Exceptional statuses take priority over completion.
    if "POSTPONED" in raw:
        status = "POSTPONED"

    elif "CANCEL" in raw:
        status = "CANCELLED"

    elif "SUSPEND" in raw:
        status = "SUSPENDED"

    else:
        # Check an optional provider completion field.
        completed_field = status_config.get("completed_field")
        completed = (
            str(row.get(completed_field, "")).strip().lower()
            if completed_field else ""
        )

        if completed in {"true", "1"}:
            status = "FINAL"

        elif any(term in raw for term in [
            "FINAL",
            "FULL_TIME",
            "STATUS_FULL_TIME",
        ]):
            status = "FINAL"

        elif any(term in raw for term in [
            "IN_PROGRESS",
            "IN PROGRESS",
            "LIVE",
            "STATUS_FIRST_HALF",
            "STATUS_SECOND_HALF",
            "STATUS_HALFTIME",
        ]):
            status = "LIVE"

        elif any(term in raw for term in [
            "SCHEDULED",
            "NOT_STARTED",
            "STATUS_SCHEDULED",
        ]):
            status = "SCHEDULED"

        # PWHL can provide a clock and period, e.g. "10:36 1st".
        elif (
            SPORT_CONFIG[league]["status_type"] == "pwhl"
            and ":" in raw
        ):
            status = "LIVE"

        else:
            status = "UNKNOWN"

    return encode_game_status(status)


def is_period_break(details):
    details = str(details or "").upper()

    break_patterns = [
        r"\bHALFTIME\b",
        r"\bHALF TIME\b",
        r"\bHALF-TIME\b",
        r"\bINTERMISSION\b",
        r"\bBETWEEN PERIODS\b",
        r"\bEND OF (?:THE )?(?:1ST|2ND|3RD|4TH|FIRST|SECOND|THIRD|FOURTH)\s+(?:PERIOD|QUARTER|HALF)\b",
        r"\bEND OF (?:THE )?(?:PERIOD|QUARTER|HALF)\b",
        r"\b(?:PERIOD|QUARTER) BREAK\b",
    ]

    return any(
        re.search(pattern, details)
        for pattern in break_patterns
    )


def get_game_phase(row, league):

    config = SPORT_CONFIG[league]
    sport = config["sport"]
    phase_config = PHASE_CONFIG[sport]

    # ---------------------------------
    # COLLECT ALL AVAILABLE TEXT FIELDS
    # ---------------------------------

    phase_fields = [
        "status_type_name",
        "status_type_description",
        "status_type_detail",
        "status_type_short_detail",
        "status_type_alt_detail",
        "status_detail",
        "game_status",
        "status",
        "period_name",
        "period_display",
        "inning_half",
        "half_inning",
        "situation",
    ]

    details = " ".join(
        str(row.get(field))
        for field in phase_fields
        if pd.notna(row.get(field))
        and str(row.get(field)).strip()
    ).upper()

    # ---------------------------------
    # DETECT EXPLICIT PERIOD BREAKS
    # ---------------------------------

    if is_period_break(details):

        if any(term in details for term in [
            "HALFTIME",
            "HALF TIME",
            "HALF-TIME",
            "END OF HALF",
        ]):

            return (
                encode_game_phase("HALFTIME"),
                "HALFTIME",
            )

        return (
            encode_game_phase("INTERMISSION"),
            "INTERMISSION",
        )

    # ---------------------------------
    # PRESERVE EXISTING VALID PHASE
    # ---------------------------------

    existing_phase = pd.to_numeric(
        row.get("game_phase"),
        errors="coerce",
    )

    valid_phases = set(GAME_PHASES.values())

    if pd.notna(existing_phase) and int(existing_phase) in valid_phases:

        existing_detail = row.get("phase_detail")

        if pd.notna(existing_detail) and str(existing_detail).strip():
            return int(existing_phase), str(existing_detail)

    phase = "UNKNOWN"
    phase_detail = None

    # ---------------------------------
    # SHARED SPECIAL PHASES
    # ---------------------------------

    if "SHOOTOUT" in details or "FINAL/SO" in details:

        phase = "SHOOTOUT"
        phase_detail = "SHOOTOUT"

    elif "PENALT" in details or "FINAL/PEN" in details:

        phase = "PENALTIES"
        phase_detail = "PENALTIES"

    elif (
        "HALFTIME" in details
        or "HALF TIME" in details
        or "HALF-TIME" in details
    ):

        phase = "HALFTIME"
        phase_detail = "HALFTIME"

    elif "EXTRA TIME" in details or "EXTRA-TIME" in details or "AET" in details:

        phase = "EXTRA_TIME"
        phase_detail = "EXTRA TIME"

    elif "OVERTIME" in details or "/OT" in details or " OT" in details:

        phase = "OVERTIME"
        phase_detail = "OVERTIME"

    # ---------------------------------
    # GET NUMERIC PERIOD
    # ---------------------------------

    else:

        period = None

        for field in phase_config.get("period_fields", []):

            value = pd.to_numeric(
                row.get(field),
                errors="coerce",
            )

            if pd.notna(value):
                period = int(value)
                break

        # ---------------------------------
        # BASKETBALL / FOOTBALL
        # ---------------------------------

        if sport in ["basketball", "football"]:

            # Extract textual period if numeric field is missing.
            if period is None:

                match = re.search(
                    r"\b(1ST|2ND|3RD|4TH)\s*"
                    r"(?:QUARTER|QTR|Q)\b|"
                    r"\b(?:QUARTER|QTR|Q)\s*(\d+)\b",
                    details,
                )

                if match:

                    if match.group(1):
                        period = {
                            "1ST": 1,
                            "2ND": 2,
                            "3RD": 3,
                            "4TH": 4,
                        }[match.group(1)]
                    else:
                        period = int(match.group(2))

            regulation_periods = phase_config.get(
                "regulation_periods",
                4,
            )

            if period is not None and period > 0:

                if period > regulation_periods:

                    phase = "OVERTIME"
                    phase_detail = "OVERTIME"

                else:

                    phase = "REGULATION"
                    phase_detail = (
                        f"{period}{_ordinal(period)} "
                        f"{phase_config['period_name']}"
                    )

        # ---------------------------------
        # HOCKEY
        # ---------------------------------

        elif sport == "hockey":

            # Extract textual period if numeric field is missing.
            if period is None:

                text_periods = phase_config.get(
                    "text_periods",
                    {},
                )

                for token, number in text_periods.items():

                    if re.search(
                        rf"\b{re.escape(token)}\b",
                        details,
                    ):
                        period = number
                        break

            regulation_periods = phase_config.get(
                "regulation_periods",
                3,
            )

            if period is not None and period > 0:

                if period > regulation_periods:

                    phase = "OVERTIME"
                    phase_detail = "OVERTIME"

                else:

                    phase = "REGULATION"
                    phase_detail = (
                        f"{period}{_ordinal(period)} "
                        f"{phase_config['period_name']}"
                    )

        # ---------------------------------
        # BASEBALL
        # ---------------------------------

        elif sport == "baseball":

            if period is not None and period > 0:

                phase = "REGULATION"

                half = " ".join(
                    str(row.get(field))
                    for field in phase_config.get("half_fields", [])
                    if pd.notna(row.get(field))
                ).upper()

                if "BOTTOM" in details or "BOTTOM" in half:

                    phase_detail = (
                        f"BOTTOM {period}{_ordinal(period)}"
                    )

                elif "TOP" in details or "TOP" in half:

                    phase_detail = (
                        f"TOP {period}{_ordinal(period)}"
                    )

                else:

                    phase_detail = (
                        f"{period}{_ordinal(period)} "
                        f"{phase_config.get('period_name', 'INNING')}"
                    )

        # ---------------------------------
        # SOCCER
        # ---------------------------------

        elif sport == "soccer":

            if (
                "STATUS_FIRST_HALF" in details
                or re.search(r"\b1ST HALF\b", details)
                or "FIRST HALF" in details
            ):

                phase = "REGULATION"
                phase_detail = "1ST HALF"

            elif (
                "STATUS_SECOND_HALF" in details
                or re.search(r"\b2ND HALF\b", details)
                or "SECOND HALF" in details
            ):

                phase = "REGULATION"
                phase_detail = "2ND HALF"

            elif period is not None and period > 0:

                regulation_periods = phase_config.get(
                    "regulation_periods",
                    2,
                )

                if period <= regulation_periods:

                    phase = "REGULATION"
                    phase_detail = (
                        f"{period}{_ordinal(period)} HALF"
                    )

                else:

                    phase = "EXTRA_TIME"
                    phase_detail = "EXTRA TIME"

    return encode_game_phase(phase), phase_detail


def _ordinal(number):
    if 10 <= number % 100 <= 20:
        suffix = "TH"
    else:
        suffix = {
            1: "ST",
            2: "ND",
            3: "RD",
        }.get(number % 10, "TH")

    return suffix


def add_season_type(df, config):

    config_key = config["season_type_config"]
    season_config = SEASON_TYPE_CONFIG[config_key]

    method = season_config["method"]

    if method == "provider":

        field = season_config["field"]

        if field not in df.columns:
            df[field] = season_config["default"]

        df["season_type"] = pd.to_numeric(
            df[field],
            errors="coerce",
        ).fillna(season_config["default"])

    elif method == "modulo":

        field = season_config["field"]

        if field not in df.columns:
            raise ValueError(
                f"Missing season type field '{field}'"
            )

        values = (
            pd.to_numeric(df[field], errors="coerce")
            .mod(season_config["divisor"])
        )

        df["season_type"] = values.map(
            season_config["mapping"]
        )

    elif method == "fixed":

        df["season_type"] = season_config["value"]

    else:
        raise ValueError(
            f"Unsupported season type method: {method}"
        )

    df["is_postseason"] = (
        df["season_type"] == 3
    ).astype(int)

    return df


def get_games(
    league="mlb",
    start_date=None,
    days_ahead=7,
    processed_path=None,
):
    
    start_time = time.perf_counter()

    if league not in SPORT_CONFIG:
        raise ValueError(f"Unsupported league: {league}")

    # Default to today
    
    if start_date is None:
        start_date = pd.Timestamp.now("UTC")
    else:
        start_date = pd.Timestamp(start_date)

        if start_date.tzinfo is None:
            start_date = start_date.tz_localize("UTC")
        else:
            start_date = start_date.tz_convert("UTC")

    start_date = start_date.normalize()

    end_date = (
        start_date
        + pd.Timedelta(days=days_ahead + 1)
        - pd.Timedelta(nanoseconds=1)
    )

    data_start_date = (
        pd.Timestamp.now("UTC")
        - pd.DateOffset(years=DATA_RANGE_YEARS)
    ).normalize()

    # ---------------------------------
    # LOAD PROCESSED CSV
    # ---------------------------------

    if processed_path is None:
        processed_path = SPORT_CONFIG[league]["processed_output"]

    processed = get_processed_data(processed_path)

    required_columns = [
        "game_id",
        "date",
        "season",
        "season_type",
        "home_name",
        "away_name",
        "home_score",
        "away_score",
    ]

    missing_columns = [
        col for col in required_columns
        if col not in processed.columns
    ]

    if missing_columns:
        raise ValueError(
            f"{league} processed CSV is missing columns: {missing_columns}. "
            f"File: {processed_path}"
        )

    processed["date"] = pd.to_datetime(
        processed["date"],
        utc=True
    )

    latest_date = processed["date"].max()

    # ---------------------------------
    # READ PROCESSED DATA IF NEEDED
    # ---------------------------------

    if start_date >= data_start_date:

        processed_games = processed[
            (processed["date"] >= start_date) &
            (processed["date"] <= end_date)
        ].copy()

    else:
        processed_games = pd.DataFrame()

    # ---------------------------------
    # ENSURE STANDARDIZED STATUS COLUMNS
    # ---------------------------------

    if not processed_games.empty:

        if "status" not in processed_games.columns:
            processed_games["status"] = encode_game_status("FINAL")

        else:
            processed_games["status"] = (
                processed_games["status"]
                .fillna(encode_game_status("FINAL"))
            )

        if "game_phase" not in processed_games.columns:
            processed_games["game_phase"] = encode_game_phase("UNKNOWN")
        else:
            processed_games["game_phase"] = (
                pd.to_numeric(
                    processed_games["game_phase"],
                    errors="coerce",
                )
                .fillna(encode_game_phase("UNKNOWN"))
                .astype(int)
            )

        if "phase_detail" not in processed_games.columns:
            processed_games["phase_detail"] = None

    # ---------------------------------
    # FETCH MISSING GAMES FROM API
    # ---------------------------------

    if start_date >= data_start_date and not processed.empty:

        fetch_start = max(
            start_date,
            latest_date.normalize() - pd.Timedelta(days=1)
        )

    else:

        fetch_start = start_date

    fetch_end = end_date

    games = fetch_schedule(
        league,
        fetch_start,
        fetch_end,
    )

    # ---------------------------------
    # COMBINE API DATA
    # ---------------------------------
    if games:

        fetched_games = pd.concat(
            games,
            ignore_index=True
        )

        fetched_games["date"] = pd.to_datetime(
            fetched_games["date"],
            utc=True,
            errors="coerce"
        )

        fetched_games = fetched_games[
            (fetched_games["date"] >= fetch_start) &
            (fetched_games["date"] <= fetch_end)
        ].copy()

        fetched_games = fetched_games.drop_duplicates(
            subset="game_id",
            keep="last"
        ).copy()

        # ---------------------------------
        # NORMALIZE GAME STATUS AND PHASE
        # ---------------------------------

        phase_results = fetched_games.apply(
            lambda row: get_game_phase(row, league),
            axis=1,
        )

        fetched_games["game_phase"] = phase_results.apply(
            lambda result: result[0]
        )

        fetched_games["phase_detail"] = phase_results.apply(
            lambda result: result[1]
        )

        fetched_games["status"] = fetched_games.apply(
            lambda row: get_game_status(row, league),
            axis=1,
        )

    else:
        fetched_games = pd.DataFrame()

    # ---------------------------------
    # TEAM FULL NAMES
    # ---------------------------------

    if not fetched_games.empty:

        fetched_games["home_full_name"] = fetched_games.get(
            "home_display_name",
            fetched_games["home_name"]
        )

        fetched_games["away_full_name"] = fetched_games.get(
            "away_display_name",
            fetched_games["away_name"]
        )


    # ---------------------------------
    # BUILD HISTORICAL TEAM TIMELINES
    # ---------------------------------

    historical = processed.copy()
    historical = historical.sort_values("date").copy()

    if "status" not in historical.columns:
        historical["status"] = encode_game_status("FINAL")

    # ---------------------------------
    # ENSURE FETCHED GAMES HAVE A SEASON
    # ---------------------------------

    if not fetched_games.empty:

        if "season" not in fetched_games.columns:
            fetched_games["season"] = np.nan

        missing_season = fetched_games["season"].isna()

        if missing_season.any():

            # Determine when each season begins in processed data
            season_calendar = (
                historical[["date", "season"]]
                .dropna()
                .groupby("season", as_index=False)["date"]
                .min()
                .rename(columns={"date": "season_start"})
                .sort_values("season_start")
            )

            if not season_calendar.empty:

                missing_games = fetched_games.loc[
                    missing_season,
                    ["date"],
                ].copy()

                missing_games["_row_id"] = missing_games.index

                season_lookup = pd.merge_asof(
                    missing_games.sort_values("date"),
                    season_calendar,
                    left_on="date",
                    right_on="season_start",
                    direction="backward",
                )

                season_lookup = season_lookup.set_index("_row_id")

                fetched_games.loc[
                    missing_season,
                    "season",
                ] = season_lookup["season"].reindex(
                    fetched_games.index[missing_season]
                ).to_numpy()

        if fetched_games["season"].isna().any():
            raise ValueError(
                f"{league.upper()} could not determine the season "
                "for some fetched games."
            )

    performance_columns = [
        "win_pct",
        "point_diff",
        "recent_win_pct",
        "recent_point_diff",
        "win_badness",
        "point_diff_badness",
        "badness",
    ]

    required_history_columns = [
        "home_win_pct",
        "home_point_diff",
        "home_recent_win_pct",
        "home_recent_point_diff",
        "home_win_badness",
        "home_point_diff_badness",
        "home_badness",
        "away_win_pct",
        "away_point_diff",
        "away_recent_win_pct",
        "away_recent_point_diff",
        "away_win_badness",
        "away_point_diff_badness",
        "away_badness",
    ]

    missing_history_columns = [
        col for col in required_history_columns
        if col not in historical.columns
    ]

    if missing_history_columns:
        raise ValueError(
            f"{league.upper()} processed CSV is missing historical "
            f"team statistics: {missing_history_columns}"
        )

    home_history = historical[
        ["date", "season", "home_name"] +
        [f"home_{col}" for col in performance_columns]
    ].copy()

    home_history = home_history.rename(columns={
        "home_name": "team",
        **{
            f"home_{col}": col
            for col in performance_columns
        },
    })

    away_history = historical[
        ["date", "season", "away_name"] +
        [f"away_{col}" for col in performance_columns]
    ].copy()

    away_history = away_history.rename(columns={
        "away_name": "team",
        **{
            f"away_{col}": col
            for col in performance_columns
        },
    })

    team_history = pd.concat(
        [home_history, away_history],
        ignore_index=True,
    )

    team_history = (
        team_history
        .dropna(subset=["date", "team"])
        .sort_values("date")
        .drop_duplicates(
            subset=["team", "date"],
            keep="last",
        )
    )

    # ---------------------------------
    # ATTACH LATEST PRIOR TEAM PERFORMANCE
    # ---------------------------------

    def attach_team_history(targets, team_column, prefix):

        left = targets[
            ["date", team_column]
        ].copy()

        left["_row_id"] = range(len(left))

        left = left.rename(columns={
            team_column: "team",
        })

        right = team_history[
            ["date", "team"] + performance_columns
        ].copy()

        right = right.rename(columns={
            "date": "history_date",
        })

        left = left.sort_values("date")
        right = right.sort_values("history_date")

        merged = pd.merge_asof(
            left,
            right,
            left_on="date",
            right_on="history_date",
            by="team",
            direction="backward",
            allow_exact_matches=False,
        )

        merged = merged.sort_values("_row_id")

        for column in performance_columns:
            targets[f"{prefix}{column}"] = (
                merged[column].to_numpy()
            )

    if not fetched_games.empty:

        fetched_games = fetched_games.reset_index(drop=True)

        attach_team_history(
            fetched_games,
            "home_name",
            "home_",
        )

        attach_team_history(
            fetched_games,
            "away_name",
            "away_",
        )

        fetched_games["team_badness"] = (
            fetched_games["home_badness"] +
            fetched_games["away_badness"]
        ) / 2

    # ---------------------------------
    # SEASON STATS FOR FUTURE GAMES
    # ---------------------------------

    record_config = get_record_config(league)
    outcomes = record_config["outcomes"]
    point_values = record_config["points"]

    season_stats = {}

    def get_outcome_and_points(home_score, away_score, game):
        """Return each team's configured outcome and standings points."""

        phase_detail_value = game.get("phase_detail")

        phase_detail = (
            str(phase_detail_value).upper()
            if pd.notna(phase_detail_value)
            else ""
        )

        phase = pd.to_numeric(
            game.get("game_phase"),
            errors="coerce",
        )

        overtime_phases = {
            encode_game_phase("OVERTIME"),
            encode_game_phase("SHOOTOUT"),
        }

        is_overtime = (
            any(term in phase_detail for term in [
                "OVERTIME",
                "SHOOTOUT",
            ])
            or (
                pd.notna(phase)
                and int(phase) in overtime_phases
            )
        )

        if home_score > away_score:

            home_outcome = (
                "overtime_wins"
                if is_overtime and "overtime_wins" in outcomes
                else "wins"
            )

            away_outcome = (
                "overtime_losses"
                if is_overtime and "overtime_losses" in outcomes
                else "losses"
            )

        elif away_score > home_score:

            away_outcome = (
                "overtime_wins"
                if is_overtime and "overtime_wins" in outcomes
                else "wins"
            )

            home_outcome = (
                "overtime_losses"
                if is_overtime and "overtime_losses" in outcomes
                else "losses"
            )

        elif "ties" in outcomes:

            home_outcome = "ties"
            away_outcome = "ties"

        else:
            # A tied result is not a configured outcome for this sport
            home_outcome = None
            away_outcome = None

        def get_points(outcome):
            if outcome is None:
                return 0

            point_key = {
                "wins": "win",
                "losses": "loss",
                "ties": "tie",
                "overtime_wins": "overtime_win",
                "overtime_losses": "overtime_loss",
            }.get(outcome)

            return point_values.get(point_key, 0)

        return (
            home_outcome,
            away_outcome,
            get_points(home_outcome),
            get_points(away_outcome),
        )

    # ---------------------------------
    # SEASON STATS AS OF EACH GAME
    # ---------------------------------

    if not historical.empty and not fetched_games.empty:

        historical["date"] = pd.to_datetime(
            historical["date"],
            utc=True,
            errors="coerce",
        )

        historical["home_score"] = pd.to_numeric(
            historical["home_score"],
            errors="coerce",
        )

        historical["away_score"] = pd.to_numeric(
            historical["away_score"],
            errors="coerce",
        )

        historical["season_type"] = pd.to_numeric(
            historical["season_type"],
            errors="coerce",
        )

        historical["season"] = pd.to_numeric(
            historical["season"],
            errors="coerce",
        )

        fetched_games["season"] = pd.to_numeric(
            fetched_games["season"],
            errors="coerce",
        )

        completed_games = historical[
            historical["status"].map(is_final_game_status)
            & (historical["season_type"] == 2)
            & historical["home_score"].notna()
            & historical["away_score"].notna()
            & historical["date"].notna()
        ].copy()

        season_records = []

        def initialize_team():
            return {
                **{outcome: 0 for outcome in outcomes},
                "games_played": 0,
                "points": 0,
                "points_for": 0,
                "points_against": 0,
            }

        for preview_id, target in fetched_games.iterrows():

            game_date = target["date"]
            game_season = target["season"]

            prior_games = completed_games[
                (completed_games["season"] == game_season)
                & (completed_games["date"] < game_date)
            ]

            if league == "nfl" and str(target["game_id"]) == "401873145":

                for team in [target["home_name"], target["away_name"]]:

                    team_games = prior_games[
                        (prior_games["home_name"] == team)
                        | (prior_games["away_name"] == team)
                    ].sort_values("date")

                    print(
                        f"\n[NFL TEAM HISTORY] {team}\n",
                        team_games[[
                            "game_id",
                            "date",
                            "season",
                            "season_type",
                            "status",
                            "home_name",
                            "away_name",
                            "home_score",
                            "away_score",
                        ]].to_string(index=False),
                        flush=True,
                    )

                print(
                    "\n[NFL PRIOR GAME SUMMARY]",
                    "\nSeason type counts:",
                    prior_games["season_type"].value_counts(dropna=False).to_dict(),
                    "\nStatus counts:",
                    prior_games["status"].value_counts(dropna=False).to_dict(),
                    "\nDate range:",
                    prior_games["date"].min(),
                    "through",
                    prior_games["date"].max(),
                    flush=True,
                )

            if league == "nfl":
                print(
                    f"[NFL SEASON RECORD DEBUG] "
                    f"Game: {target['game_id']} | "
                    f"Date: {game_date} | "
                    f"Season: {game_season} | "
                    f"Home: {target['home_name']} | "
                    f"Away: {target['away_name']} | "
                    f"Prior games: {len(prior_games)} | "
                    f"Historical seasons: "
                    f"{sorted(completed_games['season'].dropna().unique().tolist())}",
                    flush=True,
                )

            stats = {}

            for _, previous_game in prior_games.iterrows():

                home_name = previous_game["home_name"]
                away_name = previous_game["away_name"]

                home_score = previous_game["home_score"]
                away_score = previous_game["away_score"]

                (
                    home_outcome,
                    away_outcome,
                    home_points,
                    away_points,
                ) = get_outcome_and_points(
                    home_score,
                    away_score,
                    previous_game,
                )

                home_stats = stats.setdefault(
                    home_name,
                    initialize_team(),
                )

                away_stats = stats.setdefault(
                    away_name,
                    initialize_team(),
                )

                home_stats["games_played"] += 1
                away_stats["games_played"] += 1

                if home_outcome is not None:
                    home_stats[home_outcome] += 1

                if away_outcome is not None:
                    away_stats[away_outcome] += 1

                home_stats["points"] += home_points
                away_stats["points"] += away_points

                home_stats["points_for"] += home_score
                home_stats["points_against"] += away_score

                away_stats["points_for"] += away_score
                away_stats["points_against"] += home_score

            record = {"_preview_id": preview_id}

            for side, team_name in [
                ("home", target["home_name"]),
                ("away", target["away_name"]),
            ]:

                team_stats = stats.get(
                    team_name,
                    initialize_team(),
                )

                games_played = team_stats["games_played"]

                record[f"{side}_season_games_played"] = games_played
                record[f"{side}_season_points"] = team_stats["points"]

                record[f"{side}_season_win_pct"] = (
                    (
                        team_stats["wins"]
                        + team_stats.get("overtime_wins", 0)
                        + team_stats.get("ties", 0) * 0.5
                    ) / games_played
                    if games_played > 0
                    else None
                )

                record[f"{side}_season_points_for"] = (
                    team_stats["points_for"]
                )

                record[f"{side}_season_points_against"] = (
                    team_stats["points_against"]
                )

                goal_difference = (
                    team_stats["points_for"]
                    - team_stats["points_against"]
                )

                record[f"{side}_season_goal_difference"] = goal_difference

                record[f"{side}_season_point_diff"] = (
                    goal_difference if games_played > 0 else None
                )

                for outcome in outcomes:
                    record[f"{side}_season_{outcome}"] = (
                        team_stats[outcome]
                    )

            season_records.append(record)

        season_features = pd.DataFrame(season_records)

        fetched_games["_preview_id"] = fetched_games.index

        fetched_games = fetched_games.merge(
            season_features,
            on="_preview_id",
            how="left",
        )

        if league == "nfl":
            print(
                "[NFL CALCULATED RECORDS]",
                fetched_games[[
                    "game_id",
                    "date",
                    "season",
                    "home_season_games_played",
                    "home_season_wins",
                    "home_season_losses",
                    "away_season_games_played",
                    "away_season_wins",
                    "away_season_losses",
                ]].to_string(index=False),
                flush=True,
            )

        fetched_games = fetched_games.drop(
            columns=["_preview_id"]
        )


    # ---------------------------------
    # COMBINE PROCESSED W/ API
    # ---------------------------------

    if not processed_games.empty:
        processed_games["game_id"] = (
            processed_games["game_id"]
            .astype(str)
            .str.strip()
        )

    if not fetched_games.empty:
        fetched_games["game_id"] = (
            fetched_games["game_id"]
            .astype(str)
            .str.strip()
        )

    if not processed_games.empty and not fetched_games.empty:

        processed_games = (
            processed_games
            .drop_duplicates("game_id", keep="last")
            .set_index("game_id")
        )

        fetched_games = (
            fetched_games
            .drop_duplicates("game_id", keep="last")
            .set_index("game_id")
        )

        result = fetched_games.combine_first(processed_games)


        season_feature_columns = [
            "season_games_played",
            "season_points",
            "season_win_pct",
            "season_points_for",
            "season_points_against",
            "season_goal_difference",
            "season_point_diff",
            *[
                f"season_{outcome}"
                for outcome in outcomes
            ],
        ]

        pregame_columns = [
            "home_win_pct",
            "home_point_diff",
            "home_recent_win_pct",
            "home_recent_point_diff",
            "home_win_badness",
            "home_point_diff_badness",
            "home_badness",
            "away_win_pct",
            "away_point_diff",
            "away_recent_win_pct",
            "away_recent_point_diff",
            "away_win_badness",
            "away_point_diff_badness",
            "away_badness",
            "team_badness",
            *[
                f"{team}_{column}"
                for team in ("home", "away")
                for column in season_feature_columns
            ],
        ]

        for column in pregame_columns:

            if column not in processed_games.columns:
                continue

            if column in {
                f"{team}_{season_column}"
                for team in ("home", "away")
                for season_column in season_feature_columns
            }:
                # Keep the freshly calculated season statistics,
                # including intentional null values.
                pass
            else:
                result[column] = processed_games[column].combine_first(
                    result[column]
                )


        result = result.reset_index()

    elif not processed_games.empty:

        result = processed_games.drop_duplicates(
            "game_id",
            keep="last"
        )

    elif not fetched_games.empty:

        result = fetched_games.drop_duplicates(
            "game_id",
            keep="last"
        )

    else:

        result = pd.DataFrame()

    return result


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


async def process_league_games(
    current_league,
    dates,
    cache_lookup,
    request,
    version,
    local_tz,
    timezone,
    force_refresh_dates=None,
):

    force_refresh_dates = force_refresh_dates or set()
    
    cached_by_date = {}
    missing_dates = []

    force_refresh_dates = force_refresh_dates or set()

    slot = request.state.dataset_slot

    for current_date in dates:

        cached = cache_lookup.get(
            (current_league, current_date)
        )

        if cached is not None and current_date not in force_refresh_dates:
            cached_by_date[current_date] = cached
        else:
            missing_dates.append(current_date)

    if missing_dates:

        from services.predict import (
            get_league_prediction_lock,
            run_prediction,
        )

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
                f"Still missing: {len(still_missing)}"
                f"\n\n{'-' * 65}\n",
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


def get_processed_revision(league, slot):
    _, processed_path = get_dataset_paths(league, slot)

    stat = os.stat(processed_path)

    return f"{stat.st_mtime_ns}:{stat.st_size}"


