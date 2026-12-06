import pandas as pd
from pandas.errors import DtypeWarning
import time
import warnings

from config.sports import (
    SPORT_CONFIG,
    DATA_RANGE_YEARS,
    encode_game_status,
    encode_game_phase,
)

warnings.filterwarnings("ignore", category=DtypeWarning)


def get_game_status(row, league):

    # ESPN leagues
    if league in ["nba", "wnba", "nfl", "cfb", "nhl"]:

        raw = str(row.get("status_type_name", "")).upper()

    # MLB
    elif league == "mlb":

        completed = row.get("status_type_completed")

        if pd.notna(completed) and str(completed).strip().lower() in [
            "true", "1"
        ]:
            return encode_game_status("FINAL")

        raw = str(row.get("status_type_name", "")).upper()

    # PWHL
    elif league == "pwhl":

        raw = str(row.get("game_status", "")).upper()

    # Soccer
    else:
        raw = " ".join(
            str(row.get(column, ""))
            for column in [
                "status",
                "status_type_name",
                "status_type_description",
                "status_type_state",
                "status_type_detail",
                "status_type_short_detail",
                "status_type_alt_detail",
            ]
            if pd.notna(row.get(column))
        ).upper()

    if any(term in raw for term in ["POSTPONED"]):
        status = "POSTPONED"

    elif any(term in raw for term in ["CANCEL"]):
        status = "CANCELLED"

    elif any(term in raw for term in ["SUSPEND"]):
        status = "SUSPENDED"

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

    else:
        status = "UNKNOWN"

    return encode_game_status(status)


def get_game_phase(row, league):

    existing_phase = pd.to_numeric(
        row.get("game_phase"),
        errors="coerce",
    )

    valid_phases = set(
        # Numeric values from the phase enum
        encode_game_phase(name)
        for name in [
            "UNKNOWN",
            "NOT_STARTED",
            "REGULATION",
            "OVERTIME",
            "EXTRA_TIME",
            "SHOOTOUT",
            "PENALTIES",
            "HALFTIME",
            "INTERMISSION",
        ]
    )

    if pd.notna(existing_phase) and int(existing_phase) in valid_phases:
        existing_detail = row.get("phase_detail")

        if pd.notna(existing_detail) and str(existing_detail).strip():
            return int(existing_phase), existing_detail

        existing_phase = int(existing_phase)

    phase_fields = [
        "status_type_detail",
        "status_type_short_detail",
        "status_detail",
        "game_status",
        "status",
        "period_name",
        "inning_half",
        "half_inning",
    ]

    details = " ".join(
        str(row.get(column, ""))
        for column in phase_fields
        if pd.notna(row.get(column))
    ).upper()

    phase = "UNKNOWN"
    phase_detail = None

    # ---------------------------------
    # BROAD PHASE
    # ---------------------------------

    if "SHOOTOUT" in details or "FINAL/SO" in details:
        phase = "SHOOTOUT"
        phase_detail = "SHOOTOUT"

    elif "PENALT" in details or "FINAL/PEN" in details:
        phase = "PENALTIES"
        phase_detail = "PENALTIES"

    elif "EXTRA TIME" in details or "AET" in details:
        phase = "EXTRA_TIME"
        phase_detail = "EXTRA TIME"

    elif "OVERTIME" in details or "/OT" in details:
        phase = "OVERTIME"
        phase_detail = "OVERTIME"

    elif "HALFTIME" in details or "HALF TIME" in details:
        phase = "HALFTIME"
        phase_detail = "HALFTIME"

    elif "INTERMISSION" in details:
        phase = "INTERMISSION"
        phase_detail = "INTERMISSION"

    elif "STATUS_FIRST_HALF" in details:
        phase = "REGULATION"
        phase_detail = "1ST HALF"

    elif "STATUS_SECOND_HALF" in details:
        phase = "REGULATION"
        phase_detail = "2ND HALF"

    # ---------------------------------
    # SPORT-SPECIFIC DESCRIPTORS
    # ---------------------------------

    elif league == "mlb":

        # Prefer a provider-supplied description when available.
        phase = "REGULATION"

        inning = pd.to_numeric(
            row.get("inning", row.get("period")),
            errors="coerce"
        )

        if pd.notna(inning):

            inning = int(inning)

            if "BOTTOM" in details:
                phase_detail = f"BOTTOM {inning}{_ordinal(inning)}"

            elif "TOP" in details:
                phase_detail = f"TOP {inning}{_ordinal(inning)}"

            else:
                phase_detail = f"{inning}{_ordinal(inning)} INNING"

    elif league in ["nba", "wnba", "nfl", "cfb"]:

        period = pd.to_numeric(
            row.get(
                "status_period",
                row.get("period", row.get("period_number"))
            ),
            errors="coerce"
        )

        if pd.notna(period):

            period = int(period)

            if league in ["nfl", "cfb"]:

                if period > 4:
                    phase = "OVERTIME"
                    phase_detail = "OVERTIME"
                else:
                    phase = "REGULATION"
                    phase_detail = f"{period}{_ordinal(period)} QUARTER"

            else:

                if period > 4:
                    phase = "OVERTIME"
                    phase_detail = "OVERTIME"
                else:
                    phase = "REGULATION"
                    phase_detail = f"{period}{_ordinal(period)} QUARTER"

    elif league in ["nhl", "pwhl"]:

        phase = "REGULATION"

        period = pd.to_numeric(
            row.get("period", row.get("period_number")),
            errors="coerce"
        )

        if pd.notna(period):
            period = int(period)
            phase_detail = f"{period}{_ordinal(period)} PERIOD"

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
        "season",
        "season_type",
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

    config = SPORT_CONFIG[league]
    schedule_function = config["schedule_function"]

    games = []

    # ---------------------------------
    # PWHL
    # ---------------------------------

    if league == "pwhl":

        first_season = 2024

        for season in range(
            max(fetch_start.year, first_season),
            fetch_end.year + 1
        ):

            try:
                df = schedule_function(
                    season=season,
                    return_as_pandas=True
                )

            except ValueError as e:
                if "no pwhl season" in str(e).lower():
                    continue

                raise

            if df is not None and not df.empty:

                df = df.rename(columns={
                    "game_date": "date",
                    "home_team_id": "home_id",
                    "home_team": "home_name",
                    "away_team_id": "away_id",
                    "away_team": "away_name",
                    "venue": "venue_full_name",
                })

                df["date"] = pd.to_datetime(
                    df["date"],
                    utc=True,
                    errors="coerce"
                )

                df["month"] = df["date"].dt.month
                df["day"] = df["date"].dt.day
                df["year"] = df["date"].dt.year

                df["season_id"] = pd.to_numeric(
                    df["season_id"],
                    errors="coerce"
                )

                df["season_type"] = (
                    df["season_id"]
                    .mod(3)
                    .replace({
                        1: 1,  # Preseason
                        2: 2,  # Regular season
                        0: 3,  # Postseason
                    })
                )

                df["is_postseason"] = (
                    df["season_type"] == 3
                ).astype(int)

                games.append(df)

    # ---------------------------------
    # SOCCER
    # ---------------------------------

    elif "league" in SPORT_CONFIG[league]:

        current_date = fetch_start

        while current_date <= fetch_end:

            df = schedule_function(
                league=config["league"],
                dates=current_date.strftime("%Y%m%d"),
                return_as_pandas=True,
                limit=500
            )

            if df is not None and not df.empty:

                print("\n========== SOCCER DEBUG ==========")
                print("LEAGUE:", league)
                print("AVAILABLE COLUMNS:")
                print(df.columns.tolist())

                print("\nGAME STATUS DATA:")
                print(
                    df.filter(regex="status|period|quarter|clock|minute")
                    .head(5)
                    .to_string()
                )
                print("==================================\n")

                df = df.rename(columns={
                    "event_id" : "game_id",
                    "home_team": "home_name",
                    "home_team_id": "home_id",
                    "away_team": "away_name",
                    "away_team_id": "away_id",
                    "venue": "venue_full_name",
                })

                df["date"] = pd.to_datetime(
                    df["date"],
                    utc=True,
                    errors="coerce"
                )

                df["month"] = df["date"].dt.month
                df["day"] = df["date"].dt.day
                df["year"] = df["date"].dt.year

                df["season_type"] = 2
                df["is_postseason"] = 0

                games.append(df)

            current_date += pd.Timedelta(days=1)

    # ---------------------------------
    # ESPN
    # ---------------------------------

    else:

        current_date = fetch_start

        while current_date <= fetch_end:

            df = schedule_function(
                dates=current_date.strftime("%Y%m%d"),
                return_as_pandas=True,
                limit=50
            )

            if df is not None and not df.empty:

                df["date"] = pd.to_datetime(
                    df["date"],
                    utc=True,
                    errors="coerce"
                )

                df["month"] = df["date"].dt.month
                df["day"] = df["date"].dt.day
                df["year"] = df["date"].dt.year

                df["season_type"] = pd.to_numeric(
                    df["season_type"],
                    errors="coerce"
                )

                df["is_postseason"] = (
                    df["season_type"] == 3
                ).astype(int)

                games.append(df)

            current_date += pd.Timedelta(days=1)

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

        phase_data = fetched_games.apply(
            lambda row: get_game_phase(row, league),
            axis=1,
            result_type="expand",
        )

        phase_data.columns = ["game_phase", "phase_detail"]

        fetched_games["game_phase"] = phase_data["game_phase"]
        fetched_games["phase_detail"] = phase_data["phase_detail"]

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
    # GET HISTORICAL DATA
    # ---------------------------------

    historical = processed.copy()

    historical = historical.sort_values("date")

    # ---------------------------------
    # LATEST TEAM PERFORMANCE
    # ---------------------------------

    team_performance = pd.concat([
        historical[
            [
                "date",
                "home_name",
                "home_win_pct",
                "home_point_diff",
                "home_recent_win_pct",
                "home_recent_point_diff",
            ]
        ].rename(columns={
            "home_name": "team",
            "home_win_pct": "win_pct",
            "home_point_diff": "point_diff",
            "home_recent_win_pct": "recent_win_pct",
            "home_recent_point_diff": "recent_point_diff",
        }),

        historical[
            [
                "date",
                "away_name",
                "away_win_pct",
                "away_point_diff",
                "away_recent_win_pct",
                "away_recent_point_diff",
            ]
        ].rename(columns={
            "away_name": "team",
            "away_win_pct": "win_pct",
            "away_point_diff": "point_diff",
            "away_recent_win_pct": "recent_win_pct",
            "away_recent_point_diff": "recent_point_diff",
        }),
    ])

    latest = (
        team_performance
        .sort_values("date")
        .groupby("team")
        .tail(1)
    )

    home = latest[
        [
            "team",
            "win_pct",
            "point_diff",
            "recent_win_pct",
            "recent_point_diff",
        ]
    ].rename(columns={
        "team": "home_name",
        "win_pct": "home_win_pct",
        "point_diff": "home_point_diff",
        "recent_win_pct": "home_recent_win_pct",
        "recent_point_diff": "home_recent_point_diff",
    })

    away = latest[
        [
            "team",
            "win_pct",
            "point_diff",
            "recent_win_pct",
            "recent_point_diff",
        ]
    ].rename(columns={
        "team": "away_name",
        "win_pct": "away_win_pct",
        "point_diff": "away_point_diff",
        "recent_win_pct": "away_recent_win_pct",
        "recent_point_diff": "away_recent_point_diff",
    })

    # ---------------------------------
    # LATEST TEAM BADNESS
    # ---------------------------------

    badness_performance = pd.concat([
        historical[
            [
                "date",
                "home_name",
                "home_win_badness",
                "home_point_diff_badness",
                "home_badness",
            ]
        ].rename(columns={
            "home_name": "team",
            "home_win_badness": "win_badness",
            "home_point_diff_badness": "point_diff_badness",
            "home_badness": "badness",
        }),

        historical[
            [
                "date",
                "away_name",
                "away_win_badness",
                "away_point_diff_badness",
                "away_badness",
            ]
        ].rename(columns={
            "away_name": "team",
            "away_win_badness": "win_badness",
            "away_point_diff_badness": "point_diff_badness",
            "away_badness": "badness",
        }),
    ])

    latest_badness = (
        badness_performance
        .sort_values("date")
        .groupby("team")
        .tail(1)
    )

    home_badness = latest_badness[
        [
            "team",
            "win_badness",
            "point_diff_badness",
            "badness",
        ]
    ].rename(columns={
        "team": "home_name",
        "win_badness": "home_win_badness",
        "point_diff_badness": "home_point_diff_badness",
        "badness": "home_badness",
    })

    away_badness = latest_badness[
        [
            "team",
            "win_badness",
            "point_diff_badness",
            "badness",
        ]
    ].rename(columns={
        "team": "away_name",
        "win_badness": "away_win_badness",
        "point_diff_badness": "away_point_diff_badness",
        "badness": "away_badness",
    })

    # ---------------------------------
    # SEASON STATS FOR FUTURE GAMES
    # ---------------------------------

    season_stats = {}

    if not historical.empty:

        historical = historical.sort_values("date")

        # Season is based on most recent game
        current_season = historical.iloc[-1]["season"]

        season_games = historical[
            historical["season"] == current_season
        ].copy()

        # Determine which games are regular season
        if "season_type" in season_games.columns:

            regular_season = (
                pd.to_numeric(
                    season_games["season_type"],
                    errors="coerce"
                ) == 2
            )

            season_games = season_games[regular_season]

        else:
            raise ValueError(
                f"{league} historical data is missing season_type"
            )

        season_games = season_games[
            regular_season
        ].sort_values("date")

        # Build season record from completed games
        for _, game in season_games.iterrows():

            home_score = game["home_score"]
            away_score = game["away_score"]

            if pd.isna(home_score) or pd.isna(away_score):
                continue

            home_name = game["home_name"]
            away_name = game["away_name"]

            home_stats = season_stats.setdefault(
                home_name,
                {
                    "wins": 0,
                    "losses": 0,
                    "points_for": 0,
                    "points_against": 0,
                }
            )

            away_stats = season_stats.setdefault(
                away_name,
                {
                    "wins": 0,
                    "losses": 0,
                    "points_for": 0,
                    "points_against": 0,
                }
            )

            # Update wins/losses
            if home_score > away_score:

                home_stats["wins"] += 1
                away_stats["losses"] += 1

            elif away_score > home_score:

                away_stats["wins"] += 1
                home_stats["losses"] += 1

            # Update points
            home_stats["points_for"] += home_score
            home_stats["points_against"] += away_score

            away_stats["points_for"] += away_score
            away_stats["points_against"] += home_score

    home_season = pd.DataFrame(
        [
            {
                "home_name": team,
                "home_season_wins": stats["wins"],
                "home_season_losses": stats["losses"],
                "home_season_win_pct": (
                    stats["wins"] /
                    (stats["wins"] + stats["losses"])
                    if stats["wins"] + stats["losses"] > 0
                    else None
                ),
                "home_season_point_diff": (
                    stats["points_for"] -
                    stats["points_against"]
                ),
            }
            for team, stats in season_stats.items()
        ],
        columns=[
            "home_name",
            "home_season_wins",
            "home_season_losses",
            "home_season_win_pct",
            "home_season_point_diff",
        ],
    )

    away_season = pd.DataFrame(
        [
            {
                "away_name": team,
                "away_season_wins": stats["wins"],
                "away_season_losses": stats["losses"],
                "away_season_win_pct": (
                    stats["wins"] /
                    (stats["wins"] + stats["losses"])
                    if stats["wins"] + stats["losses"] > 0
                    else None
                ),
                "away_season_point_diff": (
                    stats["points_for"] -
                    stats["points_against"]
                ),
            }
            for team, stats in season_stats.items()
        ],
        columns=[
            "away_name",
            "away_season_wins",
            "away_season_losses",
            "away_season_win_pct",
            "away_season_point_diff",
        ],
    )

    # ---------------------------------
    # ATTACH TO FUTURE GAMES
    # ---------------------------------

    if not fetched_games.empty:

        fetched_games = (
            fetched_games
            .merge(
                home,
                on="home_name",
                how="left"
            )
            .merge(
                away,
                on="away_name",
                how="left"
            )
            .merge(
                home_season,
                on="home_name",
                how="left"
            )
            .merge(
                away_season,
                on="away_name",
                how="left"
            )
            .merge(
                home_badness,
                on="home_name",
                how="left"
            )
            .merge(
                away_badness,
                on="away_name",
                how="left"
            )
        )

        # Use latest badness for future games
        fetched_games["team_badness"] = (
            fetched_games["home_badness"] +
            fetched_games["away_badness"]
        ) / 2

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

    print(
        f"get_games took "
        f"{time.perf_counter() - start_time:.3f}s"
    )

    return result