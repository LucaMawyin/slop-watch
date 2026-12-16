
import pandas as pd
from pandas.errors import DtypeWarning
from config.sports import SPORT_CONFIG
import warnings

from services.data_cache import get_processed_data

warnings.filterwarnings("ignore", category=DtypeWarning)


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
