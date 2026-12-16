
import pandas as pd
import numpy as np
from pandas.errors import DtypeWarning
from config.sports import SPORT_CONFIG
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
    # GET CURRENT AND PREVIOUS SEASON
    # ---------------------------------

    df["season"] = pd.to_numeric(
        df["season"],
        errors="coerce",
    )

    valid_seasons = sorted(
        df["season"].dropna().unique(),
        reverse=True,
    )

    if not valid_seasons:
        raise ValueError(
            f"{league.upper()} has no valid season values"
        )

    allowed_seasons = valid_seasons[:2]

    season_df = df[
        df["season"].isin(allowed_seasons)
    ].copy()

    # ---------------------------------
    # EXCLUDE WNBA ALL-STAR TEAMS
    # ---------------------------------

    if league == "wnba":

        df = df[
            ~df["home_name"].str.contains(
                r"Team Spoon|Team Coop",
                case=False,
                na=False,
            )
            &
            ~df["away_name"].str.contains(
                r"Team Spoon|Team Coop",
                case=False,
                na=False,
            )
        ]

    if df.empty:
        return []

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

    team_stats = []

    for _, team in teams.iterrows():

        team_id = str(team["id"])

        # Find this team's completed games
        team_games = completed_games[
            (completed_games["home_id"] == team_id) |
            (completed_games["away_id"] == team_id)
        ].copy()

        wins = 0
        losses = 0
        point_diff = 0
        team_badness = None

        if not team_games.empty:

            # Latest completed game determines the team's season
            latest_game = (
                team_games
                .sort_values("date", ascending=False)
                .iloc[0]
            )

            season = latest_game["season"]

            is_home = (
                str(latest_game["home_id"]) == team_id
            )

            # Get badness from the team's latest completed game
            if is_home:
                team_badness = pd.to_numeric(
                    latest_game["home_badness"],
                    errors="coerce",
                )
            else:
                team_badness = pd.to_numeric(
                    latest_game["away_badness"],
                    errors="coerce",
                )

            # Only count games from this team's latest season
            season_games = team_games[
                team_games["season"] == season
            ].copy()

            # Same regular-season filtering as individual endpoint
            if "season_type" in season_games.columns:

                season_type = pd.to_numeric(
                    season_games["season_type"],
                    errors="coerce",
                )

                season_games = season_games[
                    season_type == 2
                ].copy()

            elif "is_postseason" in season_games.columns:

                is_postseason = pd.to_numeric(
                    season_games["is_postseason"],
                    errors="coerce",
                )

                season_games = season_games[
                    is_postseason == 0
                ].copy()

            # Determine home and away games
            home_mask = season_games["home_id"] == team_id
            away_mask = season_games["away_id"] == team_id

            season_games["team_score"] = season_games[
                "home_score"
            ].where(
                home_mask,
                season_games["away_score"],
            )

            season_games["opponent_score"] = season_games[
                "away_score"
            ].where(
                home_mask,
                season_games["home_score"],
            )

            season_games = season_games.dropna(
                subset=["team_score", "opponent_score"]
            )

            wins = int(
                (
                    season_games["team_score"]
                    > season_games["opponent_score"]
                ).sum()
            )

            losses = int(
                (
                    season_games["team_score"]
                    < season_games["opponent_score"]
                ).sum()
            )

            point_diff = int(
                (
                    season_games["team_score"]
                    - season_games["opponent_score"]
                ).sum()
            )

        team_stats.append({
            "id": team_id,
            "team_badness": (
                float(team_badness)
                if pd.notna(team_badness)
                else None
            ),
            "wins": wins,
            "losses": losses,
            "point_diff": point_diff,
        })

    stats_df = pd.DataFrame(team_stats)

    teams = teams.merge(
        stats_df,
        on="id",
        how="left",
    )

    teams[["wins", "losses", "point_diff"]] = (
        teams[["wins", "losses", "point_diff"]]
        .fillna(0)
        .astype(int)
    )

    total_games = teams["wins"] + teams["losses"]

    teams["win_pct"] = (
        teams["wins"] / total_games.where(total_games > 0)
    ).fillna(0)

    teams["record"] = teams.apply(
        lambda row: {
            "wins": int(row["wins"]),
            "losses": int(row["losses"]),
        },
        axis=1,
    )

    teams = teams.sort_values("name")

    teams["league"] = league

    result = teams[
        [
            "name",
            "full_name",
            "id",
            "league",
            "record",
            "win_pct",
            "team_badness",
            "point_diff",
        ]
    ].to_dict(orient="records")

    print(
        f"[GET_TEAMS] {league.upper()} returned "
        f"{len(result)} teams for seasons {allowed_seasons}",
        flush=True,
    )

    return result


def build_team_result(
    league,
    team_slug,
    team_id,
    team_name,
    processed_path,
    games,
):
    start_time = time.perf_counter()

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
    wins = 0
    losses = 0
    point_diff = 0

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

        # Only count completed regular season games
        season_games = team_games[
            team_games["season"] == season
        ].copy()

        if "season_type" in season_games.columns:
            season_games = season_games[
                season_games["season_type"] == 2
            ].copy()
        elif "is_postseason" in season_games.columns:
            season_games = season_games[
                season_games["is_postseason"] == 0
            ].copy()

        # Determine which side the team played on
        if team_id:
            home_mask = (
                season_games["home_id"].astype(str) == str(team_id)
            )
            away_mask = (
                season_games["away_id"].astype(str) == str(team_id)
            )
        else:
            home_mask = (
                season_games["home_full_name"] == team_full_name
            )
            away_mask = (
                season_games["away_full_name"] == team_full_name
            )

        # Get the team's score and opponent's score for every game
        season_games["team_score"] = np.where(
            home_mask,
            season_games["home_score"],
            season_games["away_score"],
        )

        season_games["opponent_score"] = np.where(
            home_mask,
            season_games["away_score"],
            season_games["home_score"],
        )

        # Ensure scores are numeric
        season_games["team_score"] = pd.to_numeric(
            season_games["team_score"],
            errors="coerce",
        )

        season_games["opponent_score"] = pd.to_numeric(
            season_games["opponent_score"],
            errors="coerce",
        )

        # Exclude games with missing scores
        season_games = season_games.dropna(
            subset=["team_score", "opponent_score"]
        )

        # Calculate record
        wins = int(
            (season_games["team_score"] > season_games["opponent_score"]).sum()
        )

        losses = int(
            (season_games["team_score"] < season_games["opponent_score"]).sum()
        )

        point_diff = int(
            (
                season_games["team_score"] -
                season_games["opponent_score"]
            ).sum()
        )

        print(
            f"TEAM RECORD DEBUG {league} / {team_full_name}: "
            f"Season={season}, Games={len(season_games)}, "
            f"Record={wins}-{losses}, Point Diff={point_diff}",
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
        "team_badness": (
            float(team_badness)
            if pd.notna(team_badness)
            else None
        ),
        "record": {
            "wins": int(wins),
            "losses": int(losses),
        },
        "league": league,
        "season": str(season) if season is not None else None,
        "win_pct": (
            wins / (wins + losses)
            if wins + losses > 0
            else 0
        ),
        "point_diff": int(point_diff),
        "games_played": wins + losses,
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

