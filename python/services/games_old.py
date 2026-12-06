
import pandas as pd
from pathlib import Path
from pandas.errors import DtypeWarning
import time
import warnings

from config.sports import (
    SPORT_CONFIG,
    GAME_STATUSES,
    GAME_PHASES,
    encode_game_status,
    encode_game_phase,
)

warnings.filterwarnings("ignore", category=DtypeWarning)

pd.set_option("display.max_rows", None)


def get_game_status(row, league):

    # ---------------------------------
    # PRESERVE ALREADY-ENCODED STATUSES
    # ---------------------------------

    existing_status = pd.to_numeric(
        row.get("status"),
        errors="coerce",
    )

    if pd.notna(existing_status):
        valid_statuses = set(GAME_STATUSES.values())

        if (
            int(existing_status) in valid_statuses
            and int(existing_status) != GAME_STATUSES["UNKNOWN"]
        ):
            return int(existing_status)

    # ---------------------------------
    # COLLECT PROVIDER STATUS FIELDS
    # ---------------------------------

    status_fields = [
        "status_type_name",
        "status_type_description",
        "status_type_state",
        "game_status",
        "status",
    ]

    statuses = []

    for column in status_fields:
        value = row.get(column)

        if pd.isna(value):
            continue

        value = str(value).strip().upper()

        if value and value not in ["NAN", "NONE", "-1"]:
            statuses.append(value)

    raw = " ".join(statuses)

    # ---------------------------------
    # EXPLICIT STATUS CLASSIFICATION
    # ---------------------------------

    if "POSTPONED" in raw:
        status = "POSTPONED"

    elif "CANCEL" in raw:
        status = "CANCELLED"

    elif "SUSPEND" in raw:
        status = "SUSPENDED"

    elif league == "mlb" and str(
        row.get("status_type_completed")
    ).strip().lower() in ["true", "1"]:
        status = "FINAL"

    elif any(term in raw for term in [
        "FINAL",
        "FULL_TIME",
        "FULL TIME",
        "FULL-TIME",
        "COMPLETED",
        "FINISHED",
        "AFTER EXTRA TIME",
        "AFTER PENALTIES",
        "STATUS_AET",
        "STATUS_PEN",
    ]) or any(value == "FT" for value in statuses):
        status = "FINAL"

    elif any(term in raw for term in [
        "IN_PROGRESS",
        "IN PROGRESS",
        "LIVE",
        "HALFTIME",
        "HALF TIME",
        "INTERMISSION",
        "OVERTIME",
        "EXTRA TIME",
        "SHOOTOUT",
    ]):
        status = "LIVE"

    elif any(term in raw for term in [
        "SCHEDULED",
        "NOT_STARTED",
        "NOT STARTED",
        "PRE_GAME",
    ]):
        status = "SCHEDULED"

    else:
        status = "UNKNOWN"

    return encode_game_status(status)


def _ordinal(number):
    if 10 <= number % 100 <= 20:
        suffix = "TH"
    else:
        suffix = {
            1: "ST",
            2: "ND",
            3: "RD",
        }.get(number % 10, "TH")

    return f"{number}{suffix}"


def get_game_phase(row, league):

    phase_detail = None

    # ---------------------------------
    # PRESERVE ALREADY-ENCODED PHASE
    # ---------------------------------

    existing_phase = pd.to_numeric(
        row.get("game_phase"),
        errors="coerce",
    )

    valid_phases = set(GAME_PHASES.values())

    if (
        pd.notna(existing_phase)
        and int(existing_phase) in valid_phases
        and int(existing_phase) != GAME_PHASES["UNKNOWN"]
    ):
        phase = next(
            name
            for name, value in GAME_PHASES.items()
            if value == int(existing_phase)
        )

        existing_detail = row.get("phase_detail")

        if pd.notna(existing_detail) and str(existing_detail).strip():
            return int(existing_phase), str(existing_detail).strip()

    else:
        phase = "UNKNOWN"

    # ---------------------------------
    # COLLECT PROVIDER DETAILS
    # ---------------------------------

    phase_fields = [
        "status_type_alt_detail",
        "status_type_detail",
        "status_type_short_detail",
        "status_type_description",
        "status_detail",
        "game_status",
        "status",
    ]

    details = []

    for column in phase_fields:
        value = row.get(column)

        if pd.isna(value):
            continue

        value = str(value).strip().upper()

        if value and value not in ["NAN", "NONE", "-1"]:
            details.append(value)

    details = " ".join(details)

    # ---------------------------------
    # EXPLICIT PHASE CLASSIFICATION
    # ---------------------------------

    if any(term in details for term in [
        "SHOOTOUT",
        "FINAL/SO",
    ]) or details == "SO":

        phase = "SHOOTOUT"
        phase_detail = "SHOOTOUT"

    elif any(term in details for term in [
        "STATUS_FINAL_PEN",
        "FINAL/PEN",
        "PENALTIES",
    ]):

        phase = "PENALTIES"
        phase_detail = "PENALTIES"

    elif any(term in details for term in [
        "STATUS_FINAL_AET",
        "FINAL/AET",
        "EXTRA TIME",
        "AET",
    ]):

        phase = "EXTRA_TIME"
        phase_detail = "EXTRA TIME"

    elif any(term in details for term in [
        "OVERTIME",
        "FINAL/OT",
    ]) or details == "OT":

        phase = "OVERTIME"
        phase_detail = "OVERTIME"

    elif "HALFTIME" in details or "HALF TIME" in details:

        phase = "HALFTIME"
        phase_detail = "HALFTIME"

    elif "INTERMISSION" in details:

        phase = "INTERMISSION"
        phase_detail = "INTERMISSION"

    # ---------------------------------
    # SOCCER HALVES
    # ---------------------------------

    elif "STATUS_FIRST_HALF" in details:

        phase = "REGULATION"
        phase_detail = "1ST HALF"

    elif "STATUS_SECOND_HALF" in details:

        phase = "REGULATION"
        phase_detail = "2ND HALF"

    # ---------------------------------
    # PERIOD-BASED CLASSIFICATION
    # ---------------------------------

    else:

        period = pd.to_numeric(
            row.get("status_period"),
            errors="coerce",
        )

        if pd.isna(period):
            period = pd.to_numeric(
                row.get("period"),
                errors="coerce",
            )

        if pd.isna(period):
            period = pd.to_numeric(
                row.get("period_number"),
                errors="coerce",
            )

        regulation_periods = pd.to_numeric(
            row.get("format_regulation_periods"),
            errors="coerce",
        )

        default_regulation_periods = {
            "nba": 4,
            "wnba": 4,
            "nfl": 4,
            "cfb": 4,
            "nhl": 3,
            "pwhl": 3,
            "mls": 2,
            "epl": 2,
            "laliga": 2,
            "serie_a": 2,
            "bundesliga": 2,
            "ligue_1": 2,
        }

        if pd.isna(regulation_periods):
            regulation_periods = default_regulation_periods.get(league)

        if pd.notna(period) and period > 0:

            period = int(period)

            if league == "mlb":

                phase = "REGULATION"

                inning_half = " ".join(
                    str(row.get(column, ""))
                    for column in [
                        "inning_half",
                        "half_inning",
                        "situation",
                    ]
                    if pd.notna(row.get(column))
                ).upper()

                if "BOTTOM" in inning_half:
                    phase_detail = f"BOTTOM {_ordinal(period)}"

                elif "TOP" in inning_half:
                    phase_detail = f"TOP {_ordinal(period)}"

                else:
                    phase_detail = f"{_ordinal(period)} INNING"

            elif pd.notna(regulation_periods):

                if period > regulation_periods:

                    if league in [
                        "mls",
                        "epl",
                        "laliga",
                        "serie_a",
                        "bundesliga",
                        "ligue_1",
                    ]:
                        phase = "EXTRA_TIME"
                        phase_detail = "EXTRA TIME"

                    else:
                        phase = "OVERTIME"
                        phase_detail = "OVERTIME"

                else:

                    phase = "REGULATION"

                    if league in ["nba", "wnba", "nfl", "cfb"]:
                        phase_detail = f"{_ordinal(period)} QUARTER"

                    elif league in ["nhl", "pwhl"]:
                        phase_detail = f"{_ordinal(period)} PERIOD"

                    elif league in [
                        "mls",
                        "epl",
                        "laliga",
                        "serie_a",
                        "bundesliga",
                        "ligue_1",
                    ]:
                        phase_detail = f"{_ordinal(period)} HALF"

            else:
                phase = "UNKNOWN"

        elif "FINAL" in details or "FULL_TIME" in details:
            phase = "REGULATION"

        else:
            phase = "UNKNOWN"

    return encode_game_phase(phase), phase_detail


def get_games(
    league="nba", 
    raw_path=None
):

    raw_path = Path(raw_path or SPORT_CONFIG[league]["output"])

    df = pd.read_csv(raw_path)

    # ---------------------------------
    # GAME STATUS AND PHASE
    # ---------------------------------

    phase_data = df.apply(
        lambda row: get_game_phase(row, league),
        axis=1,
        result_type="expand",
    )

    phase_data.columns = ["game_phase", "phase_detail"]

    df["game_phase"] = phase_data["game_phase"]
    df["phase_detail"] = phase_data["phase_detail"]

    df["status"] = df.apply(
        lambda row: get_game_status(row, league),
        axis=1,
    )

    # ---------------------------------
    # REGULAR VS POSTSEASON
    # ---------------------------------

    # PWHL
    if league == "pwhl":

        df["season_id"] = pd.to_numeric(
            df["season_id"],
            errors="coerce",
        )

        df["season_type"] = (
            df["season_id"]
            .mod(3)
            .map({
                1: 1,  # Preseason
                2: 2,  # Regular season
                0: 3,  # Postseason
            })
        )

    # ESPN leagues
    elif league in ["nba", "wnba", "nfl", "cfb", "nhl", "mlb"]:

        if "season_type" not in df.columns:
            df["season_type"] = 2

        df["season_type"] = pd.to_numeric(
            df["season_type"],
            errors="coerce",
        ).fillna(2)

    # Soccer leagues
    else:
        df["season_type"] = 2

    # Postseason indicator
    df["is_postseason"] = (
        df["season_type"] == 3
    ).astype(int)

    # Convert the date column to datetime and ensure scores are numeric
    df["date"] = pd.to_datetime(df["date"], utc=True)
    df["month"] = df["date"].dt.month
    df["day"] = df["date"].dt.day
    df["year"] = df["date"].dt.year

    df["home_score"] = pd.to_numeric(df["home_score"], errors="coerce")
    df["away_score"] = pd.to_numeric(df["away_score"], errors="coerce")

    # Sort by date
    df = df.sort_values("date").reset_index(drop=True)

    # ---------------------------------
    # FILTER COMPLETED GAMES
    # ---------------------------------

    df = df[
        df["status"] == encode_game_status("FINAL")
    ].copy()

    if league == "mls":
        print("Rows after FINAL filter:", len(df))
        print("Scores before score filtering:")
        print("Home scores:", df["home_score"].notna().sum())
        print("Away scores:", df["away_score"].notna().sum())

    # Remove duplicates
    df = df.drop_duplicates(
        subset=["game_id"],
        keep="last",
    )
    
    df = df.dropna(subset=["home_score", "away_score"])

    if league == "mls":
        print("Rows after score filter:", len(df))
        print("========================================")

    # Reduce dataframe to the columns needed
    columns = [
        "game_id",
        "date",
        "month",
        "day",
        "year",
        "home_id",
        "home_name",
        "home_score",
        "away_id",
        "away_name",
        "away_score",
        "venue_full_name",
        "season_type",
        "is_postseason",
        "season",
        "status",
        "game_phase",
        "phase_detail",
    ]
    
    # Team full names
    if "home_display_name" in df.columns:
        columns.append("home_display_name")

    if "away_display_name" in df.columns:
        columns.append("away_display_name")

    if league == "pwhl":
        columns.append("season_id")

    games = df[columns].copy()

    return games

def get_performance(
    league="nba", 
    raw_path=None
):

    games = get_games(
        league=league,
        raw_path=raw_path,
    )
    window = SPORT_CONFIG[league]["performance_window"]

    # Performance per team per game
    performance = pd.concat([

        # Home team performance
        pd.DataFrame({
            "game_id": games["game_id"],
            "date" : games["date"],
            "team": games["home_name"],
            "opponent": games["away_name"],
            "win" : games["home_score"] > games["away_score"],
            "point_diff" : games["home_score"] - games["away_score"],
        }),

        # Away team performance
        pd.DataFrame({
            "game_id": games["game_id"],
            "date" : games["date"],
            "team": games["away_name"],
            "opponent": games["home_name"],
            "win" : games["away_score"] > games["home_score"],
            "point_diff" : games["away_score"] - games["home_score"],
        }),
    ], ignore_index=True)

    # Sort by date
    performance = (
        performance
        .sort_values("date")
        .reset_index(drop=True)
    )

    group = performance.groupby("team")

    # ---------------------------------
    # WIN PCT AND POINT DIFF AVG OF GAMES IN WINDOW
    # ---------------------------------

    performance["win_pct"] = (
        group["win"]
        .transform(
            lambda x: (
                x.shift(1)
                .rolling(window, min_periods=1)
                .mean()
            )
        )
    )

    performance["point_diff_avg"] = (
        group["point_diff"]
        .transform(
            lambda x: (
                x.shift(1)
                .rolling(window, min_periods=1)
                .mean()
            )
        )
    )

    # ---------------------------------
    # LAST 10 GAMES
    # ---------------------------------

    performance["recent_win_pct"] = (
        group["win"]
        .transform(
            lambda x: (
                x.shift(1)
                .rolling(10, min_periods=1)
                .mean()
            )
        )
    )

    performance["recent_point_diff"] = (
        group["point_diff"]
        .transform(
            lambda x: (
                x.shift(1)
                .rolling(10, min_periods=1)
                .mean()
            )
        )
    )

    return performance

def get_future_games(prediction_date=None, days_ahead=30, league="nba"):

    start_time = time.perf_counter()

    if league not in SPORT_CONFIG:
        raise ValueError(f"Unsupported league: {league}")

    schedule_function = SPORT_CONFIG[league]["schedule_function"]

    if prediction_date is None:
        prediction_date = pd.Timestamp.now(tz="UTC")

    prediction_date = pd.Timestamp(prediction_date)

    if prediction_date.tzinfo is None:
        prediction_date = prediction_date.tz_localize("UTC")
    else:
        prediction_date = prediction_date.tz_convert("UTC")


    prediction_date = prediction_date.normalize()
    end_date = prediction_date + pd.Timedelta(days=days_ahead)

    games = []

    # PWHL
    if league == "pwhl":

        for season in range(
            prediction_date.year,
            end_date.year + 1
        ):
            try:
                df = schedule_function(
                    season=season,
                    return_as_pandas=True
                )
            except ValueError:
                continue

            if df is not None and not df.empty:
                df = df.rename(columns={
                    "game_date": "date",
                    "home_team_id": "home_id",
                    "home_team": "home_name",
                    "away_team_id": "away_id",
                    "away_team": "away_name",
                    "venue":"venue_full_name",
                })

                df["season_id"] = pd.to_numeric(
                    df["season_id"],
                    errors="coerce"
                )
                
                games.append(df)
                
    # Soccer
    elif "league" in SPORT_CONFIG[league]:

        current_date = prediction_date.normalize()

        while current_date <= end_date:

            df = schedule_function(
                league=SPORT_CONFIG[league]["league"],
                dates=current_date.strftime("%Y%m%d"),
                return_as_pandas=True,
                limit=500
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

                games.append(df)

            current_date += pd.Timedelta(days=1)

    # ESPN
    else:
        current_date = prediction_date.normalize()
        while current_date <= end_date:

            df = schedule_function(
                dates=current_date.strftime("%Y%m%d"),
                return_as_pandas=True,
                limit=50
            )

            if df is not None and not df.empty:
                games.append(df)

            current_date += pd.Timedelta(days=1)

    if not games:
        print(
            f"get_games took "
            f"{time.perf_counter() - start_time:.3f}s"
        )
        return pd.DataFrame()

    df = pd.concat(games, ignore_index=True)

    # ---------------------------------
    # GAME STATUS AND PHASE
    # ---------------------------------

    df["status"] = df.apply(
        lambda row: get_game_status(row, league),
        axis=1,
    )

    phase_data = df.apply(
        lambda row: get_game_phase(row, league),
        axis=1,
        result_type="expand",
    )

    phase_data.columns = ["game_phase", "phase_detail"]

    df["game_phase"] = phase_data["game_phase"]
    df["phase_detail"] = phase_data["phase_detail"]

    # ---------------------------------
    # REGULAR VS POSTSEASON
    # ---------------------------------

    # ESPN
    if league in ["nba", "wnba", "nfl", "cfb", "nhl", "mlb"]:

        df["season_type"] = pd.to_numeric(
            df["season_type"],
            errors="coerce"
        )

    # PWHL
    elif league == "pwhl":

        df["season_type"] = (
            pd.to_numeric(df["season_id"], errors="coerce")
            .mod(3)
            .replace({
                1: 1,  # Preseason
                2: 2,  # Regular season
                0: 3,  # Postseason
            })
        )

    # Soccer
    elif league in [
        "mls",
        "epl",
        "laliga",
        "serie_a",
        "bundesliga",
        "ligue_1",
    ]:

        df["season_type"] = 2

    # Binary postseason indicator
    df["is_postseason"] = (
        df["season_type"] == 3
    ).astype(int)

    df["date"] = pd.to_datetime(df["date"], utc=True)

    prediction_date = prediction_date.normalize()
    end_date = prediction_date + pd.Timedelta(days=days_ahead)

    df["month"] = df["date"].dt.month
    df["day"] = df["date"].dt.day
    df["year"] = df["date"].dt.year

    future_games = df[
        (df["date"].dt.normalize() >= prediction_date) &
        (df["date"].dt.normalize() <= end_date)
    ].copy()

    # Remove duplicates
    future_games = future_games.drop_duplicates(
        subset=["game_id"]
    ).copy()

    print(
        f"get_games took "
        f"{time.perf_counter() - start_time:.3f}s"
    )

    return future_games