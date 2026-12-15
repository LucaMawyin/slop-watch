
import pandas as pd
from pandas.errors import DtypeWarning
from config.sports import SPORT_CONFIG
import warnings

warnings.filterwarnings("ignore", category=DtypeWarning)


def get_teams(league, raw_path=None):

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
        "season",
        "home_name",
        "home_id",
        "away_name",
        "away_id",
        "home_score",
        "away_score",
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

    # Some leagues use display_name instead of full_name.
    if "home_full_name" not in df.columns:
        if "home_display_name" in df.columns:
            df["home_full_name"] = df["home_display_name"]
        else:
            df["home_full_name"] = df["home_name"]

    if "away_full_name" not in df.columns:
        if "away_display_name" in df.columns:
            df["away_full_name"] = df["away_display_name"]
        else:
            df["away_full_name"] = df["away_name"]

    # ---------------------------------
    # FILTER REGULAR SEASON
    # ---------------------------------

    if "season_type" in df.columns:

        season_type = pd.to_numeric(
            df["season_type"],
            errors="coerce",
        )

        df = df[season_type == 2]

    elif "season_id" in df.columns:

        season_id = pd.to_numeric(
            df["season_id"],
            errors="coerce",
        )

        df = df[season_id % 3 == 2]

    elif "is_postseason" in df.columns:

        is_postseason = pd.to_numeric(
            df["is_postseason"],
            errors="coerce",
        )

        df = df[is_postseason == 0]

    else:
        raise ValueError(
            f"{league.upper()} raw dataset has no recognized "
            "season classification column"
        )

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
    # CALCULATE LATEST TEAM BADNESS
    # ---------------------------------

    badness_games = df[
        df["actual_slop"].notna()
    ].copy()

    badness_games["date"] = pd.to_datetime(
        badness_games["date"],
        utc=True,
        errors="coerce",
    )

    home_badness = pd.DataFrame({
        "id": badness_games["home_id"],
        "date": badness_games["date"],
        "team_badness": badness_games["home_badness"],
    })

    away_badness = pd.DataFrame({
        "id": badness_games["away_id"],
        "date": badness_games["date"],
        "team_badness": badness_games["away_badness"],
    })

    badness_records = pd.concat(
        [home_badness, away_badness],
        ignore_index=True,
    )

    badness_records = badness_records.dropna(
        subset=["id", "date"]
    )

    badness_records = (
        badness_records
        .sort_values("date", ascending=False)
        .drop_duplicates(subset=["id"], keep="first")
        [["id", "team_badness"]]
    )

    # ---------------------------------
    # GET LATEST SEASON
    # ---------------------------------

    df["season"] = pd.to_numeric(
        df["season"],
        errors="coerce",
    )

    valid_seasons = df["season"].dropna()

    if valid_seasons.empty:
        raise ValueError(
            f"{league.upper()} has no valid season values"
        )

    current_season = valid_seasons.max()

    season_df = df[
        df["season"] == current_season
    ]

    # ---------------------------------
    # CALCULATE TEAM RECORDS
    # ---------------------------------

    season_df["home_score"] = pd.to_numeric(
        season_df["home_score"],
        errors="coerce",
    )

    season_df["away_score"] = pd.to_numeric(
        season_df["away_score"],
        errors="coerce",
    )

    completed_games = season_df.dropna(
        subset=["home_score", "away_score"]
    )

    home_results = pd.DataFrame({
        "id": completed_games["home_id"],
        "wins": (
            completed_games["home_score"]
            > completed_games["away_score"]
        ).astype(int),
        "losses": (
            completed_games["home_score"]
            < completed_games["away_score"]
        ).astype(int),
    })

    away_results = pd.DataFrame({
        "id": completed_games["away_id"],
        "wins": (
            completed_games["away_score"]
            > completed_games["home_score"]
        ).astype(int),
        "losses": (
            completed_games["away_score"]
            < completed_games["home_score"]
        ).astype(int),
    })

    records = pd.concat(
        [home_results, away_results],
        ignore_index=True,
    )

    records = records.groupby("id").agg(
        wins=("wins", "sum"),
        losses=("losses", "sum"),
    ).reset_index()

    # ---------------------------------
    # COLLECT HOME AND AWAY TEAMS
    # ---------------------------------

    home_teams = season_df[
        ["home_name", "home_full_name", "home_id"]
    ].rename(columns={
        "home_name": "name",
        "home_full_name": "full_name",
        "home_id": "id",
    })

    away_teams = season_df[
        ["away_name", "away_full_name", "away_id"]
    ].rename(columns={
        "away_name": "name",
        "away_full_name": "full_name",
        "away_id": "id",
    })

    teams = pd.concat(
        [home_teams, away_teams],
        ignore_index=True,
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

    # Merge latest team badness
    teams = teams.merge(
        badness_records,
        on="id",
        how="left",
    )

    # Merge season records
    teams = teams.merge(
        records,
        on="id",
        how="left",
    )

    teams[["wins", "losses"]] = (
        teams[["wins", "losses"]]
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
        ]
    ].to_dict(orient="records")

    print(
        f"[GET_TEAMS] {league.upper()} returned "
        f"{len(result)} teams for season {int(current_season)}",
        flush=True,
    )

    return result
