import pandas as pd
import numpy as np
from pandas.errors import DtypeWarning
import time
import warnings
import re

from config.sports import (
    SPORT_CONFIG,
    STATUS_CONFIG,
    SEASON_TYPE_CONFIG,
    PHASE_CONFIG,
    GAME_PHASES,
    DATA_RANGE_YEARS,
    encode_game_status,
    encode_game_phase,
)

warnings.filterwarnings("ignore", category=DtypeWarning)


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


def fetch_daily_schedule(config, start, end):
    """Fetch standard ESPN schedules one day at a time."""

    schedule_function = config["schedule_function"]
    schedules = []

    current_date = start

    while current_date <= end:

        df = schedule_function(
            dates=current_date.strftime("%Y%m%d"),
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

    processed = pd.read_csv(processed_path)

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
    # BUILD HISTORICAL SEASON RECORDS
    # ---------------------------------

    season_history = historical[
        [
            "date",
            "season",
            "season_type",
            "home_name",
            "away_name",
            "home_score",
            "away_score",
        ]
    ].copy()

    season_history["season_type"] = pd.to_numeric(
        season_history["season_type"],
        errors="coerce",
    )

    season_history = season_history[
        season_history["season_type"] == 2
    ].copy()

    season_history["home_score"] = pd.to_numeric(
        season_history["home_score"],
        errors="coerce",
    )

    season_history["away_score"] = pd.to_numeric(
        season_history["away_score"],
        errors="coerce",
    )

    season_history = season_history.dropna(
        subset=[
            "date",
            "season",
            "home_score",
            "away_score",
        ]
    )

    home_season_history = pd.DataFrame({
        "date": season_history["date"],
        "season": season_history["season"],
        "team": season_history["home_name"],
        "wins": (
            season_history["home_score"] >
            season_history["away_score"]
        ).astype(int),
        "losses": (
            season_history["home_score"] <
            season_history["away_score"]
        ).astype(int),
        "points_for": season_history["home_score"],
        "points_against": season_history["away_score"],
    })

    away_season_history = pd.DataFrame({
        "date": season_history["date"],
        "season": season_history["season"],
        "team": season_history["away_name"],
        "wins": (
            season_history["away_score"] >
            season_history["home_score"]
        ).astype(int),
        "losses": (
            season_history["away_score"] <
            season_history["home_score"]
        ).astype(int),
        "points_for": season_history["away_score"],
        "points_against": season_history["home_score"],
    })

    season_timeline = pd.concat(
        [
            home_season_history,
            away_season_history,
        ],
        ignore_index=True,
    )

    season_timeline = season_timeline.dropna(
        subset=["date", "season", "team"]
    )

    season_timeline = season_timeline.sort_values("date")

    # Represent performance through each historical game including that games result
    season_timeline[
        [
            "wins",
            "losses",
            "points_for",
            "points_against",
        ]
    ] = (
        season_timeline
        .groupby(["team", "season"])[
            [
                "wins",
                "losses",
                "points_for",
                "points_against",
            ]
        ]
        .cumsum()
    )

    season_timeline["win_pct"] = (
        season_timeline["wins"] /
        (
            season_timeline["wins"] +
            season_timeline["losses"]
        ).replace(0, np.nan)
    )

    season_timeline["point_diff"] = (
        season_timeline["points_for"] -
        season_timeline["points_against"]
    )

    season_timeline = season_timeline.rename(columns={
        "date": "history_date",
    })

    # ---------------------------------
    # ATTACH LATEST PRIOR SEASON RECORD
    # ---------------------------------

    def attach_season_history(targets, team_column, prefix):

        left = targets[
            ["date", "season", team_column]
        ].copy()

        left["_row_id"] = range(len(left))

        left = left.rename(columns={
            team_column: "team",
        })

        right = season_timeline[
            [
                "history_date",
                "season",
                "team",
                "wins",
                "losses",
                "win_pct",
                "point_diff",
            ]
        ].copy()

        # Normalize season dtype on both sides
        left["season"] = pd.to_numeric(
            left["season"],
            errors="coerce",
        ).astype("Int64")

        right["season"] = pd.to_numeric(
            right["season"],
            errors="coerce",
        ).astype("Int64")

        # Remove rows without valid season or team
        left = left.dropna(subset=["season", "team"])
        right = right.dropna(subset=["season", "team"])

        left = left.sort_values("date")
        right = right.sort_values("history_date")

        merged = pd.merge_asof(
            left,
            right,
            left_on="date",
            right_on="history_date",
            by=["team", "season"],
            direction="backward",
            allow_exact_matches=False,
        )

        merged = (
            merged
            .set_index("_row_id")
            .reindex(range(len(targets)))
        )

        targets[f"{prefix}season_wins"] = merged["wins"].to_numpy()
        targets[f"{prefix}season_losses"] = merged["losses"].to_numpy()
        targets[f"{prefix}season_win_pct"] = merged["win_pct"].to_numpy()
        targets[f"{prefix}season_point_diff"] = merged["point_diff"].to_numpy()

    if not fetched_games.empty:

        attach_season_history(
            fetched_games,
            "home_name",
            "home_",
        )

        attach_season_history(
            fetched_games,
            "away_name",
            "away_",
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

        # Prefer API values & fall back to processed values
        result = fetched_games.combine_first(processed_games)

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