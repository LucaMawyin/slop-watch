
import pandas as pd
import numpy as np
from pandas.errors import DtypeWarning
from config.sports import (
    SPORT_CONFIG,
    GAME_PHASES,
    get_record_config,
)
import warnings
import time
import asyncio

from services.data_cache import get_processed_data
from services.slugify import slugify
from services.json import json_safe
from services.refresh import (
    is_team_refresh_cancelled,
)

warnings.filterwarnings("ignore", category=DtypeWarning)

TEAM_REFRESH_SEMAPHORE = asyncio.Semaphore(3)


def calculate_team_record(team_games, team_id, team_full_name, league):
    config = get_record_config(league)

    outcomes = config["outcomes"]
    point_values = config["points"]

    outcome_point_keys = {
        "wins": "win",
        "losses": "loss",
        "ties": "tie",
        "overtime_wins": "overtime_win",
        "overtime_losses": "overtime_loss",
    }

    counts = {
        outcome: 0
        for outcome in outcomes
    }

    games_played = 0
    points = 0
    point_diff = 0
    goals_for = 0
    goals_against = 0

    for _, game in team_games.iterrows():

        # Determine whether the played at home or away
        if team_id is not None:
            is_home = (
                str(game["home_id"]) == str(team_id)
            )
            is_away = (
                str(game["away_id"]) == str(team_id)
            )
        else:
            is_home = game["home_full_name"] == team_full_name
            is_away = game["away_full_name"] == team_full_name

        if not is_home and not is_away:
            continue

        home_score = pd.to_numeric(
            game["home_score"],
            errors="coerce",
        )

        away_score = pd.to_numeric(
            game["away_score"],
            errors="coerce",
        )

        if pd.isna(home_score) or pd.isna(away_score):
            continue

        team_score = home_score if is_home else away_score
        opponent_score = away_score if is_home else home_score

        games_played += 1
        point_diff += team_score - opponent_score
        goals_for += team_score
        goals_against += opponent_score

        # Determine outcome.
        if team_score == opponent_score:
            outcome = "ties" if "ties" in outcomes else None

        else:
            phase_detail_value = game.get("phase_detail")

            phase_detail = (
                str(phase_detail_value).upper()
                if pd.notna(phase_detail_value)
                else ""
            )

            game_phase = pd.to_numeric(
                game.get("game_phase"),
                errors="coerce",
            )

            is_overtime = (
                "OVERTIME" in phase_detail
                or "SHOOTOUT" in phase_detail
                or phase_detail.strip() in ("OT", "SO")
                or game_phase in (
                    GAME_PHASES["OVERTIME"],
                    GAME_PHASES["SHOOTOUT"],
                )
            )

            won = team_score > opponent_score

            if is_overtime:
                if won:
                    outcome = (
                        "overtime_wins"
                        if "overtime_wins" in outcomes
                        else "wins"
                    )
                else:
                    outcome = (
                        "overtime_losses"
                        if "overtime_losses" in outcomes
                        else "losses"
                    )
            else:
                outcome = "wins" if won else "losses"

        if outcome is not None:
            counts[outcome] += 1

            point_key = outcome_point_keys[outcome]
            points += point_values.get(point_key, 0)

    wins = (
        counts.get("wins", 0)
        + counts.get("overtime_wins", 0)
    )

    win_pct = (
        wins / games_played
        if games_played > 0
        else 0
    )

    return {
        "record": {
            outcome: int(counts[outcome])
            for outcome in outcomes
        },
        "wins": int(wins),
        "losses": int(counts.get("losses", 0)),
        "points": int(points),
        "games_played": int(games_played),
        "win_pct": float(win_pct),
        "point_diff": int(point_diff),
        "goals_for": int(goals_for),
        "goals_against": int(goals_against),
    }


def get_teams(league, raw_path=None, processed_path=None):

    if league not in SPORT_CONFIG:
        raise ValueError(f"Unknown league: {league}")

    raw_path = raw_path or SPORT_CONFIG[league]["output"]

    print(
        f"[GET_TEAMS] Loading {league.upper()} from {raw_path}",
        flush=True,
    )

    df = pd.read_csv(raw_path)

    # ---------------------------------
    # VALIDATE AND NORMALIZE TEAM COLUMNS
    # ---------------------------------

    required_columns = [
        "game_id",
        "home_name",
        "home_id",
        "away_name",
        "away_id",
    ]

    missing_columns = [
        column for column in required_columns
        if column not in df.columns
    ]

    if missing_columns:
        raise ValueError(
            f"{league.upper()} raw dataset missing columns: "
            f"{missing_columns}"
        )

    # ---------------------------------
    # LOAD PROCESSED DATASET
    # ---------------------------------

    if processed_path is None:
        raise ValueError(
            f"{league.upper()} processed dataset path was not provided"
        )

    print(
        f"[GET_TEAMS] Loading processed data from {processed_path}",
        flush=True,
    )

    processed_df = get_processed_data(processed_path).copy()

    required_processed_columns = [
        "game_id",
        "season",
        "date",
        "home_id",
        "away_id",
        "home_full_name",
        "away_full_name",
        "home_score",
        "away_score",
        "actual_slop",
        "home_badness",
        "away_badness",
    ]

    missing = [
        column for column in required_processed_columns
        if column not in processed_df.columns
    ]

    if missing:
        raise ValueError(
            f"{league.upper()} processed dataset missing columns: {missing}"
        )

    # ---------------------------------
    # NORMALIZE SEASON DATA
    # ---------------------------------

    df["season"] = pd.to_numeric(
        df["season"],
        errors="coerce",
    ).astype("Int64")

    processed_df["season"] = pd.to_numeric(
        processed_df["season"],
        errors="coerce",
    )

    # Normalize game IDs for matching.
    df["game_id"] = (
        df["game_id"]
        .astype("string")
        .str.replace(r"\.0$", "", regex=True)
        .str.strip()
    )

    processed_df["game_id"] = (
        processed_df["game_id"]
        .astype("string")
        .str.replace(r"\.0$", "", regex=True)
        .str.strip()
    )

    # ---------------------------------
    # FILL MISSING RAW SEASONS
    # FROM PROCESSED DATA
    # ---------------------------------

    # First match individual games by game_id.
    processed_seasons = (
        processed_df[
            ["game_id", "season"]
        ]
        .dropna(subset=["game_id", "season"])
        .drop_duplicates(
            subset=["game_id"],
            keep="last",
        )
        .set_index("game_id")["season"]
    )

    missing_seasons = df["season"].isna()

    game_id_seasons = pd.to_numeric(
        df.loc[missing_seasons, "game_id"].map(processed_seasons),
        errors="coerce",
    ).astype("Int64")

    df.loc[missing_seasons, "season"] = game_id_seasons

    # Some raw schedules contain games that are not yet represented in processed data
    # For those, use season_id to identify their season when that column is available.
    if (
        "season_id" in df.columns
        and "season_id" in processed_df.columns
    ):

        df["season_id"] = (
            df["season_id"]
            .astype("string")
            .str.strip()
        )

        processed_df["season_id"] = (
            processed_df["season_id"]
            .astype("string")
            .str.strip()
        )

        season_id_mapping = (
            processed_df[
                ["season_id", "season"]
            ]
            .dropna(subset=["season_id", "season"])
            .drop_duplicates(
                subset=["season_id"],
                keep="last",
            )
            .set_index("season_id")["season"]
        )

        missing_seasons = df["season"].isna()

        season_id_seasons = pd.to_numeric(
            df.loc[missing_seasons, "season_id"].map(season_id_mapping),
            errors="coerce",
        ).astype("Int64")

        df.loc[missing_seasons, "season"] = season_id_seasons

    # ---------------------------------
    # GET CURRENT AND PREVIOUS SEASONS
    # ---------------------------------

    valid_seasons = sorted(
        pd.to_numeric(
            processed_df["season"],
            errors="coerce",
        ).dropna().astype(int).unique(),
        reverse=True,
    )

    # Fall back to raw season values if processed seasons are unavailable.
    if not valid_seasons:
        valid_seasons = sorted(
            pd.to_numeric(
                df["season"],
                errors="coerce",
            ).dropna().astype(int).unique(),
            reverse=True,
        )

    if not valid_seasons:
        raise ValueError(
            f"{league.upper()} has no valid season values "
            "in either the processed or raw dataset"
        )

    allowed_seasons = valid_seasons[:2]

    season_df = df[
        df["season"].isin(allowed_seasons)
    ].copy()

    if season_df.empty:
        raise ValueError(
            f"{league.upper()} has no raw schedule games "
            f"matching processed seasons {allowed_seasons}"
        )

    # ---------------------------------
    # EXCLUDE WNBA ALL-STAR TEAMS
    # ---------------------------------

    if league == "wnba":

        all_star_mask = (
            df["home_name"].str.contains(
                r"Team Spoon|Team Coop",
                case=False,
                na=False,
            )
            |
            df["away_name"].str.contains(
                r"Team Spoon|Team Coop",
                case=False,
                na=False,
            )
        )

        df = df[~all_star_mask].copy()

        season_df = season_df[
            ~(
                season_df["home_name"].str.contains(
                    r"Team Spoon|Team Coop",
                    case=False,
                    na=False,
                )
                |
                season_df["away_name"].str.contains(
                    r"Team Spoon|Team Coop",
                    case=False,
                    na=False,
                )
            )
        ].copy()

    if df.empty:
        return []


    # Normalize IDs so merges work even if CSVs infer different ID types.
    processed_df["home_id"] = (
        processed_df["home_id"].astype("string").str.strip()
    )
    processed_df["away_id"] = (
        processed_df["away_id"].astype("string").str.strip()
    )

    # ---------------------------------
    # COLLECT HOME AND AWAY TEAMS
    # ---------------------------------

    # Get full names from the processed dataset.
    home_teams = processed_df[
        ["home_id", "home_full_name"]
    ].rename(columns={
        "home_id": "id",
        "home_full_name": "full_name",
    }) if "home_full_name" in processed_df.columns else pd.DataFrame()

    away_teams = processed_df[
        ["away_id", "away_full_name"]
    ].rename(columns={
        "away_id": "id",
        "away_full_name": "full_name",
    }) if "away_full_name" in processed_df.columns else pd.DataFrame()

    processed_teams = pd.concat(
        [home_teams, away_teams],
        ignore_index=True,
    )

    processed_teams["id"] = (
        processed_teams["id"].astype("string").str.strip()
    )

    processed_teams["full_name"] = (
        processed_teams["full_name"].astype("string").str.strip()
    )

    processed_teams = processed_teams.dropna(
        subset=["id", "full_name"]
    )

    processed_teams = processed_teams[
        processed_teams["full_name"] != ""
    ].drop_duplicates(
        subset=["id"],
        keep="last",
    )

    # Collect team names and IDs from raw data.
    home_teams = season_df[
        ["home_name", "home_id"]
    ].rename(columns={
        "home_name": "name",
        "home_id": "id",
    })

    away_teams = season_df[
        ["away_name", "away_id"]
    ].rename(columns={
        "away_name": "name",
        "away_id": "id",
    })

    teams = pd.concat(
        [home_teams, away_teams],
        ignore_index=True,
    )

    teams["id"] = teams["id"].astype("string").str.strip()

    # Attach full names from processed data.
    teams = teams.merge(
        processed_teams,
        on="id",
        how="left",
    )

    # Fall back to the raw team name if no processed full name exists.
    teams["full_name"] = (
        teams["full_name"]
        .fillna(teams["name"])
    )

    # ---------------------------------
    # EXCLUDE ALL-STAR TEAMS
    # ---------------------------------

    teams = teams[
        ~teams["name"].str.contains(
            r"all[- ]?star",
            case=False,
            na=False,
            regex=True,
        )
        &
        ~teams["full_name"].str.contains(
            r"all[- ]?star",
            case=False,
            na=False,
            regex=True,
        )
    ]

    # ---------------------------------
    # CLEAN TEAM DATA
    # ---------------------------------

    teams = teams.dropna(
        subset=["id", "name"]
    )

    teams["id"] = teams["id"].astype("string").str.strip()

    teams["name"] = (
        teams["name"]
        .astype(str)
        .str.strip()
    )

    teams["full_name"] = (
        teams["full_name"]
        .fillna(teams["name"])
        .astype(str)
        .str.strip()
    )

    teams = teams[
        teams["name"] != ""
    ]

    teams = teams.drop_duplicates(
        subset=["id"]
    )

    # ---------------------------------
    # CALCULATE EACH TEAM'S STATS
    # USING THE SAME LOGIC AS THE
    # INDIVIDUAL TEAM ENDPOINT
    # ---------------------------------

    # Normalize IDs
    teams["id"] = teams["id"].astype("string").str.strip()

    processed_df["home_id"] = (
        processed_df["home_id"].astype("string").str.strip()
    )

    processed_df["away_id"] = (
        processed_df["away_id"].astype("string").str.strip()
    )

    # Normalize dates and numeric values
    processed_df["date"] = pd.to_datetime(
        processed_df["date"],
        utc=True,
        errors="coerce",
    )

    processed_df["season"] = pd.to_numeric(
        processed_df["season"],
        errors="coerce",
    )

    processed_df["home_score"] = pd.to_numeric(
        processed_df["home_score"],
        errors="coerce",
    )

    processed_df["away_score"] = pd.to_numeric(
        processed_df["away_score"],
        errors="coerce",
    )

    # Same completed-game filtering as individual team endpoint
    completed_games = processed_df[
        processed_df["actual_slop"].notna()
    ].copy()

    # Same duplicate-game handling
    completed_games = completed_games.drop_duplicates(
        subset=["game_id"],
        keep="last",
    )

    # ---------------------------------
    # DETERMINE THE COMMON CURRENT SEASON
    # ---------------------------------

    # Only use completed regular-season games.
    if "season_type" in completed_games.columns:
        completed_regular_games = completed_games[
            pd.to_numeric(
                completed_games["season_type"],
                errors="coerce",
            ) == 2
        ].copy()

    elif "is_postseason" in completed_games.columns:
        completed_regular_games = completed_games[
            pd.to_numeric(
                completed_games["is_postseason"],
                errors="coerce",
            ) == 0
        ].copy()

    else:
        completed_regular_games = completed_games.copy()

    if completed_regular_games.empty:
        return []

    current_season = completed_regular_games["season"].max()

    # ---------------------------------
    # KEEP ONLY TEAMS IN THE CURRENT SEASON
    # ---------------------------------

    current_season_schedule = season_df[
        season_df["season"] == current_season
    ]

    active_team_ids = set(
        current_season_schedule["home_id"].dropna().astype(str)
    ) | set(
        current_season_schedule["away_id"].dropna().astype(str)
    )

    teams = teams[
        teams["id"].astype(str).isin(active_team_ids)
    ].copy()

    team_stats = []

    for _, team in teams.iterrows():

        team_id = str(team["id"])
        team_name = team["full_name"]

        team_games = completed_games[
            (completed_games["home_id"] == team_id) |
            (completed_games["away_id"] == team_id)
        ].copy()

        team_badness = None

        if not team_games.empty:

            # Every team uses the same season.
            season = current_season

            season_games = team_games[
                team_games["season"] == current_season
            ].copy()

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

            # Get badness from the team's latest game in this season.
            if not season_games.empty:

                latest_game = (
                    season_games
                    .sort_values("date", ascending=False)
                    .iloc[0]
                )

                is_home = str(latest_game["home_id"]) == team_id

                team_badness = pd.to_numeric(
                    latest_game[
                        "home_badness" if is_home else "away_badness"
                    ],
                    errors="coerce",
                )

            record_stats = calculate_team_record(
                season_games,
                team_id,
                team_name,
                league,
            )

        else:
            record_stats = calculate_team_record(
                pd.DataFrame(),
                team_id,
                team_name,
                league,
            )

        team_stats.append({
            "id": team_id,
            "team_badness": (
                float(team_badness)
                if pd.notna(team_badness)
                else None
            ),
            **record_stats,
        })

    stats_df = pd.DataFrame(team_stats)

    teams = teams.merge(
        stats_df,
        on="id",
        how="left",
    )

    teams = teams.sort_values("name")

    teams["league"] = league

    standings_type = get_record_config(league).get(
        "standings_type",
        "win_percentage",
    )

    result = teams[
        [
            "name",
            "full_name",
            "id",
            "league",
            "record",
            "games_played",
            "wins",
            "losses",
            "points",
            "win_pct",
            "team_badness",
            "point_diff",
            "goals_for",
            "goals_against",
        ]
    ].to_dict(orient="records")

    for team in result:
        team["standings_type"] = standings_type

    print(
        f"[GET_TEAMS] {league.upper()} returned "
        f"{len(result)} teams for seasons {allowed_seasons}",
        flush=True,
    )

    return result


def get_standings(league, raw_path=None, processed_path=None):

    if league not in SPORT_CONFIG:
        raise ValueError(f"Unknown league: {league}")

    config = get_record_config(league)
    standings_type = config.get("standings_type", "win_percentage")

    # Reuse existing team calculations.
    teams = get_teams(
        league,
        raw_path=raw_path,
        processed_path=processed_path,
    )

    # ---------------------------------
    # SORT STANDINGS
    # ---------------------------------

    tiebreakers = config.get("tiebreakers", [])

    # Map config names to fields returned by get_teams()
    field_map = {
        "points": "points",
        "goal_difference": "point_diff",
        "goals_for": "goals_for",
        "wins": "wins",
        "win_percentage": "win_pct",
        "point_diff": "point_diff",
    }

    def sort_value(team, field):
        value = pd.to_numeric(
            team.get(field),
            errors="coerce",
        )

        return (
            float(value)
            if pd.notna(value)
            else 0.0
        )

    if standings_type == "points":

        # Use league specific configured tiebreakers
        # Fall back to standard points order if none are configured
        if not tiebreakers:
            tiebreakers = [
                "points",
                "goal_difference",
                "goals_for",
            ]

        sort_fields = [
            field_map[field]
            for field in tiebreakers
            if field in field_map
        ]

        teams.sort(
            key=lambda team: (
                *(
                    -sort_value(team, field)
                    for field in sort_fields
                ),
                team["name"].casefold(),
            )
        )

    elif standings_type == "wins":

        teams.sort(
            key=lambda team: (
                -team["wins"],
                -team["win_pct"],
                -team["point_diff"],
                team["name"].casefold(),
            )
        )

    else:

        teams.sort(
            key=lambda team: (
                -team["win_pct"],
                -team["wins"],
                -team["point_diff"],
                team["name"].casefold(),
            )
        )


    # ---------------------------------
    # ASSIGN RANKS
    # ---------------------------------

    for rank, team in enumerate(teams, start=1):
        team["rank"] = rank

    return {
        "league": league,
        "standings_type": standings_type,
        "teams": teams,
    }


def get_pregame_team_standings(
    league,
    processed,
    game_date,
    season,
    home_id,
    away_id,
    home_full_name,
    away_full_name,
):
    config = get_record_config(league)
    standings_type = config.get("standings_type", "win_percentage")

    df = processed.copy()

    # ---------------------------------
    # NORMALIZE DATA
    # ---------------------------------

    df["date"] = pd.to_datetime(
        df["date"],
        utc=True,
        errors="coerce",
    )

    df["season"] = pd.to_numeric(
        df["season"],
        errors="coerce",
    )

    df["home_score"] = pd.to_numeric(
        df["home_score"],
        errors="coerce",
    )

    df["away_score"] = pd.to_numeric(
        df["away_score"],
        errors="coerce",
    )

    for column in ("home_id", "away_id"):
        if column in df.columns:
            df[column] = (
                df[column]
                .astype("string")
                .str.strip()
            )

    kickoff = pd.Timestamp(game_date)

    if kickoff.tzinfo is None:
        kickoff = kickoff.tz_localize("UTC")
    else:
        kickoff = kickoff.tz_convert("UTC")

    # ---------------------------------
    # ONLY GAMES BEFORE THIS FIXTURE
    # ---------------------------------

    season_games = df[
        (df["season"] == float(season))
        & (df["date"] < kickoff)
        & df["home_score"].notna()
        & df["away_score"].notna()
    ].copy()

    # ---------------------------------
    # ONLY COUNT COMPLETED GAMES
    # ---------------------------------

    season_games = season_games[
        season_games["actual_slop"].notna()
    ].copy()

    # Require valid scores to calculate a record.
    season_games = season_games[
        season_games["home_score"].notna()
        & season_games["away_score"].notna()
    ].copy()

    # Prevent duplicate games from affecting records.
    season_games = season_games.drop_duplicates(
        subset=["game_id"],
        keep="last",
    )

    # ---------------------------------
    # COLLECT ALL TEAMS IN THIS SEASON
    # ---------------------------------

    teams = {}

    season_schedule = df[
        df["season"] == float(season)
    ].copy()

    if "season_type" in season_schedule.columns:
        season_schedule = season_schedule[
            pd.to_numeric(
                season_schedule["season_type"],
                errors="coerce",
            ) == 2
        ].copy()

    elif "is_postseason" in season_schedule.columns:
        season_schedule = season_schedule[
            pd.to_numeric(
                season_schedule["is_postseason"],
                errors="coerce",
            ) == 0
        ].copy()

    for _, row in season_schedule.iterrows():
        for side in ("home", "away"):
            team_id = row.get(f"{side}_id")
            full_name = row.get(f"{side}_full_name")

            if pd.isna(team_id):
                continue

            team_id = str(team_id).strip()

            if not team_id:
                continue

            teams[team_id] = (
                str(full_name)
                if pd.notna(full_name)
                else team_id
            )

    # Ensure both teams in the fixture are included.
    for team_id, full_name in (
        (home_id, home_full_name),
        (away_id, away_full_name),
    ):
        if pd.notna(team_id):
            teams[str(team_id).strip()] = str(full_name)

    # ---------------------------------
    # CALCULATE RECORDS
    # ---------------------------------

    standings = []

    for team_id, full_name in teams.items():

        record = calculate_team_record(
            season_games,
            team_id,
            full_name,
            league,
        )

        standings.append({
            "id": team_id,
            "name": full_name,
            **record,
        })

    # ---------------------------------
    # SORT USING LEAGUE CONFIG
    # ---------------------------------

    tiebreakers = config.get("tiebreakers", [])

    field_map = {
        "points": "points",
        "goal_difference": "point_diff",
        "goals_for": "goals_for",
        "wins": "wins",
        "win_percentage": "win_pct",
        "point_diff": "point_diff",
    }

    def sort_value(team, field):
        value = pd.to_numeric(
            team.get(field),
            errors="coerce",
        )

        return float(value) if pd.notna(value) else 0.0

    if standings_type == "points":

        if not tiebreakers:
            tiebreakers = [
                "points",
                "goal_difference",
                "goals_for",
            ]

        sort_fields = [
            field_map[field]
            for field in tiebreakers
            if field in field_map
        ]

        standings.sort(
            key=lambda team: (
                *(
                    -sort_value(team, field)
                    for field in sort_fields
                ),
                team["name"].casefold(),
            )
        )

    elif standings_type == "wins":

        standings.sort(
            key=lambda team: (
                -sort_value(team, "wins"),
                -sort_value(team, "win_pct"),
                -sort_value(team, "point_diff"),
                team["name"].casefold(),
            )
        )

    else:

        standings.sort(
            key=lambda team: (
                -sort_value(team, "win_pct"),
                -sort_value(team, "wins"),
                -sort_value(team, "point_diff"),
                team["name"].casefold(),
            )
        )

    # ---------------------------------
    # ASSIGN RANKS
    # ---------------------------------

    ranks = {
        team["id"]: rank
        for rank, team in enumerate(standings, start=1)
    }

    return {
        "home_standings": ranks.get(
            str(home_id).strip()
        ) if pd.notna(home_id) else None,

        "away_standings": ranks.get(
            str(away_id).strip()
        ) if pd.notna(away_id) else None,
    }


def build_team_result(
    league,
    team_slug,
    team_id,
    team_name,
    raw_path,
    processed_path,
    games,
    standings_teams=None,
):
    start_time = time.perf_counter()

    standings_type = get_record_config(league).get(
        "standings_type",
        "win_percentage",
    )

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
    record_stats = calculate_team_record(
        pd.DataFrame(),
        team_id,
        team_name,
        league,
    )


    # ---------------------------------
    # GET CURRENT TEAM STANDING
    # ---------------------------------

    if standings_teams is None:
        standings_teams = get_standings(
            league,
            raw_path=raw_path,
            processed_path=processed_path,
        )["teams"]

    team_standing = next(
        (
            team["rank"]
            for team in standings_teams
            if (
                str(team["id"]) == str(team_id)
                if team_id
                else team["full_name"] == team_full_name
            )
        ),
        None,
    )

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

        # Only count completed regular-season games
        season_games = team_games[
            team_games["season"] == season
        ].copy()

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

        record_stats = calculate_team_record(
            season_games,
            team_id,
            team_full_name,
            league,
        )

        print(
            f"TEAM RECORD DEBUG {league} / {team_full_name}: "
            f"Season={season}, "
            f"Games={record_stats['games_played']}, "
            f"Record={record_stats['record']}, "
            f"Points={record_stats['points']}, "
            f"Point Diff={record_stats['point_diff']}",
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
        "standing": team_standing,
        "team_badness": (
            float(team_badness)
            if pd.notna(team_badness)
            else None
        ),
        "record": record_stats["record"],
        "league": league,
        "standings_type": standings_type,
        "season": str(season) if season is not None else None,
        "win_pct": record_stats["win_pct"],
        "point_diff": record_stats["point_diff"],
        "games_played": record_stats["games_played"],
        "points": record_stats["points"],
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

