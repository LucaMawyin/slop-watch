
import pandas as pd
from pathlib import Path
from pandas.errors import DtypeWarning
import time
import warnings

from config.sports import (
    SPORT_CONFIG,
    STATUS_CONFIG,
    SEASON_TYPE_CONFIG,
    GAME_STATUSES,
    GAME_PHASES,
    PHASE_CONFIG,
    encode_game_status,
    encode_game_phase,
    get_record_config,
)

warnings.filterwarnings("ignore", category=DtypeWarning)

pd.set_option("display.max_rows", None)


def get_game_outcomes(
    home_score,
    away_score,
    game_phase,
    config,
    phase_detail=None,
):

    if home_score > away_score:
        winner = "home"
        loser = "away"

    elif away_score > home_score:
        winner = "away"
        loser = "home"

    else:
        return {
            "home": "ties",
            "away": "ties",
        }

    outcomes = {
        "home": None,
        "away": None,
    }

    available_outcomes = set(config["outcomes"])

    # Identify overtime or shootout games
    is_overtime = game_phase in {
        GAME_PHASES["OVERTIME"],
        GAME_PHASES["SHOOTOUT"],
    }

    detail = str(phase_detail or "").upper()

    if any(term in detail for term in ["OVERTIME", "SHOOTOUT"]):
        is_overtime = True

    if is_overtime:
        # Each side is classified independently based on
        # the outcomes supported by its league configuration
        outcomes[winner] = (
            "overtime_wins"
            if "overtime_wins" in available_outcomes
            else "wins"
        )

        outcomes[loser] = (
            "overtime_losses"
            if "overtime_losses" in available_outcomes
            else "losses"
        )

    else:
        outcomes[winner] = "wins"
        outcomes[loser] = "losses"

    return outcomes


def get_game_status(row, league):

    # Preserve an existing valid encoded status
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

    status_config = STATUS_CONFIG[
        SPORT_CONFIG[league]["status_type"]
    ]

    raw = " ".join(
        str(row.get(field, ""))
        for field in status_config["fields"]
        if pd.notna(row.get(field))
    ).upper()

    if "POSTPONED" in raw:
        status = "POSTPONED"

    elif "CANCEL" in raw:
        status = "CANCELLED"

    elif "SUSPEND" in raw:
        status = "SUSPENDED"

    else:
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
            "FULL TIME",
            "FULL-TIME",
            "COMPLETED",
            "FINISHED",
            "AFTER EXTRA TIME",
            "AFTER PENALTIES",
            "STATUS_AET",
            "STATUS_PEN",
        ]) or " FT" in f" {raw} ":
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
            "STATUS_FIRST_HALF",
            "STATUS_SECOND_HALF",
        ]):
            status = "LIVE"

        elif any(term in raw for term in [
            "SCHEDULED",
            "NOT_STARTED",
            "NOT STARTED",
            "PRE_GAME",
        ]):
            status = "SCHEDULED"

        elif (
            SPORT_CONFIG[league]["status_type"] == "pwhl"
            and ":" in raw
        ):
            status = "LIVE"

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


def add_season_type(df, league):

    config_key = SPORT_CONFIG[league]["season_type_config"]
    config = SEASON_TYPE_CONFIG[config_key]

    method = config["method"]

    df = df.copy()

    if league == "pwhl" and "season_type" in df.columns:
        df["season_type"] = pd.to_numeric(
            df["season_type"],
            errors="coerce",
        ).fillna(2)

        df["is_postseason"] = (
            df["season_type"] == 3
        ).astype(int)

        return df

    if method == "provider":

        field = config["field"]

        if field not in df.columns:
            df[field] = config["default"]

        df["season_type"] = pd.to_numeric(
            df[field],
            errors="coerce",
        ).fillna(config["default"])

    elif method == "modulo":

        field = config["field"]

        if field not in df.columns:
            raise ValueError(
                f"Missing season type field '{field}' for {league}"
            )

        values = (
            pd.to_numeric(df[field], errors="coerce")
            .mod(config["divisor"])
        )

        df["season_type"] = values.map(config["mapping"])

    elif method == "fixed":

        df["season_type"] = config["value"]

    else:
        raise ValueError(
            f"Unsupported season type method: {method}"
        )

    df["is_postseason"] = (
        df["season_type"] == 3
    ).astype(int)

    return df


def get_game_phase(row, league):

    sport = SPORT_CONFIG[league]["sport"]
    phase_config = PHASE_CONFIG.get(sport, {})

    # ---------------------------------
    # PRESERVE EXISTING ENCODED PHASE
    # ---------------------------------

    existing_phase = pd.to_numeric(
        row.get("game_phase"),
        errors="coerce",
    )

    if pd.notna(existing_phase):
        existing_phase = int(existing_phase)

        if (
            existing_phase in GAME_PHASES.values()
            and existing_phase != GAME_PHASES["UNKNOWN"]
        ):
            existing_detail = row.get("phase_detail")

            if pd.notna(existing_detail) and str(existing_detail).strip():
                return existing_phase, str(existing_detail).strip()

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

    details = " ".join(
        str(row.get(field, ""))
        for field in phase_fields
        if pd.notna(row.get(field))
    ).upper()

    phase = "UNKNOWN"
    phase_detail = None

    # ---------------------------------
    # EXPLICIT PHASE CLASSIFICATION
    # ---------------------------------

    if "SHOOTOUT" in details or "FINAL/SO" in details or details == "SO":

        phase = "SHOOTOUT"
        phase_detail = "SHOOTOUT"

    elif any(term in details for term in [
        "STATUS_FINAL_PEN",
        "FINAL/PEN",
        "PENALT",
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

    elif "STATUS_FIRST_HALF" in details:

        phase = "REGULATION"
        phase_detail = "1ST HALF"

    elif "STATUS_SECOND_HALF" in details:

        phase = "REGULATION"
        phase_detail = "2ND HALF"

    # ---------------------------------
    # INFER PHASE FROM PERIOD
    # Only run when no explicit phase was found.
    # ---------------------------------

    else:

        period = None

        for field in phase_config.get("period_fields", []):

            value = pd.to_numeric(
                row.get(field),
                errors="coerce",
            )

            if pd.notna(value) and value > 0:
                period = int(value)
                break

        # Support text-based periods, e.g. "10:36 1st".
        text_field = phase_config.get("text_field")

        if period is None and text_field:

            raw_period = str(
                row.get(text_field, "")
            ).upper()

            for label, number in phase_config.get(
                "text_periods", {}
            ).items():

                if label in raw_period:
                    period = number
                    break

        # Allow row-specific regulation periods to override config.
        regulation_periods = pd.to_numeric(
            row.get("format_regulation_periods"),
            errors="coerce",
        )

        if pd.isna(regulation_periods):
            regulation_periods = phase_config.get(
                "regulation_periods",
                phase_config.get("overtime_after"),
            )

        period_name = phase_config.get("period_name")

        if period is not None:

            # Baseball innings.
            if sport == "baseball":

                phase = "REGULATION"

                half_fields = phase_config.get("half_fields", [])

                inning_half = " ".join(
                    str(row.get(field, ""))
                    for field in half_fields
                    if pd.notna(row.get(field))
                ).upper()

                if "BOTTOM" in details or "BOTTOM" in inning_half:
                    phase_detail = f"BOTTOM {_ordinal(period)}"

                elif "TOP" in details or "TOP" in inning_half:
                    phase_detail = f"TOP {_ordinal(period)}"

                else:
                    phase_detail = f"{_ordinal(period)} INNING"

            elif regulation_periods is not None:

                if period > regulation_periods:

                    if sport == "soccer":
                        phase = "EXTRA_TIME"
                        phase_detail = "EXTRA TIME"

                    else:
                        phase = "OVERTIME"
                        phase_detail = "OVERTIME"

                else:

                    phase = "REGULATION"

                    if period_name:
                        phase_detail = (
                            f"{_ordinal(period)} {period_name}"
                        )

            else:
                phase = "UNKNOWN"

    return encode_game_phase(phase), phase_detail


def normalize_game_season(df, league):
    df = df.copy()

    if "season" not in df.columns:
        df["season"] = pd.NA

    df["season"] = pd.to_numeric(
        df["season"],
        errors="coerce",
    ).astype("Int64")

    if league == "pwhl":

        if "season_id" not in df.columns:
            raise ValueError(
                "PWHL data is missing season_id; cannot derive season"
            )

        season_id = pd.to_numeric(
            df["season_id"],
            errors="coerce",
        )

        start_season = SPORT_CONFIG[league].get(
            "schedule_start_season"
        )

        if start_season is None:
            raise ValueError(
                "PWHL schedule_start_season is not configured"
            )

        # Season IDs repeat in groups of three:
        # 1 = preseason, 2 = regular season, 3 = postseason.
        # 4 = next season preseason, etc.
        derived_season = (
            (season_id - 1) // 3 + int(start_season)
        )

        missing_season = df["season"].isna()

        df.loc[missing_season, "season"] = (
            derived_season.loc[missing_season]
            .astype("Int64")
        )

        # Derive season type from the season ID.
        # 1 = preseason, 2 = regular season, 3 = postseason
        derived_season_type = (
            (season_id - 1) % 3 + 1
        )

        if "season_type" not in df.columns:
            df["season_type"] = pd.NA

        df["season_type"] = pd.to_numeric(
            df["season_type"],
            errors="coerce",
        ).astype("Int64")

        missing_season_type = df["season_type"].isna()

        df.loc[missing_season_type, "season_type"] = (
            derived_season_type.loc[missing_season_type]
            .astype("Int64")
        )

    if df["season"].isna().any():
        missing_count = int(df["season"].isna().sum())

        raise ValueError(
            f"{league.upper()} has {missing_count} games "
            "with missing season values after normalization"
        )

    return df


def get_games(
    league="nba", 
    raw_path=None
):

    raw_path = Path(raw_path or SPORT_CONFIG[league]["output"])

    df = pd.read_csv(raw_path)

    df = normalize_game_season(
        df=df,
        league=league,
    )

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

    df = add_season_type(df, league)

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

    # Remove duplicates
    df = df.drop_duplicates(
        subset=["game_id"],
        keep="last",
    )
    
    df = df.dropna(subset=["home_score", "away_score"])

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

    optional_columns = [
        "venue_full_name",
        "home_display_name",
        "away_display_name",
        "season_id",
    ]

    columns = [
        column for column in columns
        if column not in optional_columns
    ]

    columns.extend(
        column for column in optional_columns
        if column in df.columns
    )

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

    if games.empty:
        raise ValueError(
            f"{league.upper()}: no completed games available "
            "to calculate team performance"
        )

    if league == "pwhl":
        games = games[
            games["season_type"] == 2
        ].copy()

        if games.empty:
            raise ValueError(
                "PWHL: no completed regular-season games available "
                "to calculate team performance"
            )

    window = SPORT_CONFIG[league]["performance_window"]
    config = get_record_config(league)

    outcomes = config["outcomes"]
    points_config = config["points"]

    # ---------------------------------
    # TEAM PERFORMANCE ROWS
    # ---------------------------------

    performance = pd.concat([

        pd.DataFrame({
            "game_id": games["game_id"],
            "date": games["date"],
            "season": games["season"],
            "team_id": games["home_id"],
            "team": games["home_name"],
            "opponent": games["away_name"],
            "score": games["home_score"],
            "opponent_score": games["away_score"],
            "game_phase": games["game_phase"],
            "point_diff": games["home_score"] - games["away_score"],
            "side": "home",
        }),

        pd.DataFrame({
            "game_id": games["game_id"],
            "date": games["date"],
            "season": games["season"],
            "team_id": games["away_id"],
            "team": games["away_name"],
            "opponent": games["home_name"],
            "score": games["away_score"],
            "opponent_score": games["home_score"],
            "game_phase": games["game_phase"],
            "point_diff": games["away_score"] - games["home_score"],
            "side": "away",
        }),

    ], ignore_index=True)

    performance = (
        performance
        .sort_values("date")
        .reset_index(drop=True)
    )

    performance = performance.dropna(
        subset=["team_id", "season", "date"]
    ).copy()

    performance["team_id"] = performance["team_id"].astype(str)

    # ---------------------------------
    # CLASSIFY GAME OUTCOMES
    # ---------------------------------

    game_outcomes = {}

    for row in games.itertuples(index=False):

        game_outcomes[row.game_id] = get_game_outcomes(
            home_score=row.home_score,
            away_score=row.away_score,
            game_phase=row.game_phase,
            config=config,
            phase_detail=row.phase_detail,
        )

    performance["outcome"] = [
        game_outcomes[game_id][side]
        for game_id, side in zip(
            performance["game_id"],
            performance["side"],
        )
    ]

    # ---------------------------------
    # OUTCOME INDICATORS
    # ---------------------------------

    for outcome in outcomes:

        performance[f"season_{outcome}"] = (
            performance["outcome"] == outcome
        ).astype(int)

    # ---------------------------------
    # STANDINGS POINTS
    # ---------------------------------

    outcome_point_keys = {
        "wins": "win",
        "losses": "loss",
        "ties": "tie",
        "overtime_wins": "overtime_win",
        "overtime_losses": "overtime_loss",
    }

    performance["game_points"] = performance["outcome"].map(
        lambda outcome: points_config.get(
            outcome_point_keys.get(outcome),
            0,
        )
    )

    # ---------------------------------
    # SEASON RECORDS
    # ---------------------------------

    group_columns = ["team_id", "season"]
    group = performance.groupby(group_columns, sort=False)

    # Games played before current game
    performance["season_games_played"] = (
        group.cumcount()
    )

    # Cumulative outcome totals before current game
    for outcome in outcomes:

        column = f"season_{outcome}"

        performance[column] = (
            performance.groupby(group_columns)[column]
            .cumsum()
            .groupby([
                performance["team_id"],
                performance["season"],
            ])
            .shift(1)
            .fillna(0)
        )

    # Cumulative standings points before current game
    performance["season_points"] = (
        performance.groupby(group_columns)["game_points"]
        .cumsum()
        .groupby([
            performance["team_id"],
            performance["season"],
        ])
        .shift(1)
        .fillna(0)
    )

    # Cumulative win percentage before current game
    wins = performance["season_wins"].copy()

    if "overtime_wins" in outcomes:
        wins += performance["season_overtime_wins"]

    if "ties" in outcomes:
        wins += performance["season_ties"] * 0.5

    performance["season_win_pct"] = (
        wins / performance["season_games_played"].replace(0, pd.NA)
    ).fillna(0)

    # ---------------------------------
    # CUMULATIVE SCORING STATISTICS
    # ---------------------------------

    performance["season_score_for"] = (
        performance.groupby(group_columns)["score"]
        .transform(lambda x: x.cumsum().shift(1))
        .fillna(0)
    )

    performance["season_score_against"] = (
        performance.groupby(group_columns)["opponent_score"]
        .transform(lambda x: x.cumsum().shift(1))
        .fillna(0)
    )

    performance["season_goal_difference"] = (
        performance["season_score_for"]
        - performance["season_score_against"]
    )

    # Average scoring differential before current game
    performance["season_point_diff"] = (
        performance.groupby(group_columns)["point_diff"]
        .transform(
            lambda x: x.shift(1).expanding(min_periods=1).mean()
        )
    ).fillna(0)

    # ---------------------------------
    # ROLLING PERFORMANCE
    # ---------------------------------

    group = performance.groupby("team_id", sort=False)

    performance["win"] = (
        performance["point_diff"] > 0
    ).astype(int)

    performance["win_pct"] = (
        group["win"]
        .transform(
            lambda x: x.shift(1).rolling(
                window,
                min_periods=1,
            ).mean()
        )
    )

    performance["point_diff_avg"] = (
        group["point_diff"]
        .transform(
            lambda x: x.shift(1).rolling(
                window,
                min_periods=1,
            ).mean()
        )
    )

    # ---------------------------------
    # LAST 10 GAMES
    # ---------------------------------

    performance["recent_win_pct"] = (
        group["win"]
        .transform(
            lambda x: x.shift(1).rolling(
                10,
                min_periods=1,
            ).mean()
        )
    )

    performance["recent_point_diff"] = (
        group["point_diff"]
        .transform(
            lambda x: x.shift(1).rolling(
                10,
                min_periods=1,
            ).mean()
        )
    )

    return performance


def get_future_games(prediction_date=None, days_ahead=30, league="nba"):

    from services.games import fetch_schedule

    start_time = time.perf_counter()

    if league not in SPORT_CONFIG:
        raise ValueError(f"Unsupported league: {league}")

    if prediction_date is None:
        prediction_date = pd.Timestamp.now(tz="UTC")

    prediction_date = pd.Timestamp(prediction_date)

    if prediction_date.tzinfo is None:
        prediction_date = prediction_date.tz_localize("UTC")
    else:
        prediction_date = prediction_date.tz_convert("UTC")

    prediction_date = prediction_date.normalize()
    end_date = prediction_date + pd.Timedelta(days=days_ahead)

    games = fetch_schedule(
        league,
        prediction_date,
        end_date,
    )

    if not games:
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

    df = add_season_type(df, league)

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


    return future_games