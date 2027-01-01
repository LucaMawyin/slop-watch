from pathlib import Path
import os
import uuid
import warnings
import pandas as pd
import numpy as np

from services.slop import get_slop
from config.sports import (
    SPORT_CONFIG,
    GAME_PHASES,
    get_record_config,
)
from pandas.errors import DtypeWarning

warnings.filterwarnings("ignore", category=DtypeWarning)


def assign_seasons(games):

    games = games.copy()

    games["date"] = pd.to_datetime(
        games["date"],
        utc=True,
        errors="coerce",
    )

    if games["date"].isna().any():
        raise ValueError(
            "Cannot assign seasons: invalid game dates found"
        )

    games = games.sort_values(
        "date",
        kind="stable",
    ).copy()

    # ---------------------------------
    # IDENTIFY SEASON GROUPS
    # ---------------------------------

    season_break = (
        games["date"].diff() > pd.Timedelta(days=30)
    )

    games["season_group"] = season_break.cumsum()

    # ---------------------------------
    # ASSIGN SEASON YEARS
    # ---------------------------------

    group_years = (
        games.groupby("season_group")["date"]
        .max()
        .dt.year
    )

    season_by_group = {}

    previous_season = None

    for group, calendar_year in group_years.items():

        if previous_season is None:
            season = calendar_year

        else:
            season = max(
                calendar_year,
                previous_season + 1,
            )

        season_by_group[group] = season
        previous_season = season

    games["season"] = (
        games["season_group"]
        .map(season_by_group)
        .astype(int)
    )

    games = games.drop(columns="season_group")

    return games.reset_index(drop=True)



def calculate_pre_game_standings(games, league):
    config = get_record_config(league)

    outcomes = config["outcomes"]
    points_config = config["points"]
    standings_type = config["standings_type"]

    games = games.copy()

    games["date"] = pd.to_datetime(
        games["date"],
        utc=True,
        errors="coerce",
    )

    if games["date"].isna().any():
        raise ValueError(
            "Cannot calculate pre-game standings: invalid game dates found"
        )

    games["home_standings"] = pd.NA
    games["away_standings"] = pd.NA

    # Only completed regular-season games affect standings.
    completed = (
        games["status"].eq(2)
        & games["season_type"].eq(2)
        & games["home_score"].notna()
        & games["away_score"].notna()
    )

    # Process each season independently.
    for season, season_games in games.groupby("season", sort=False):

        season_indexes = season_games.sort_values(
            "date",
            kind="stable",
        ).index

        # Initialize every team in the season.
        team_ids = pd.unique(
            pd.concat([
                season_games["home_id"],
                season_games["away_id"],
            ]).dropna()
        )

        records = {
            team_id: {
                **{outcome: 0 for outcome in outcomes},
                "games_played": 0,
                "points": 0,
                "points_for": 0,
                "points_against": 0,
            }
            for team_id in team_ids
        }

        def get_ranks():
            tiebreakers = config.get("tiebreakers", [])

            if not tiebreakers:
                if standings_type == "points":
                    tiebreakers = [
                        "points",
                        "goal_difference",
                        "goals_for",
                    ]
                elif standings_type == "wins":
                    tiebreakers = ["wins"]
                else:
                    tiebreakers = ["win_percentage"]

            def get_sort_key(item):
                team_id, record = item

                values = {
                    "points": record["points"],
                    "wins": record.get("wins", 0),
                    "win_percentage": (
                        record.get("wins", 0) / record["games_played"]
                        if record["games_played"] else 0
                    ),
                    "goal_difference": (
                        record["points_for"] -
                        record["points_against"]
                    ),
                    "goals_for": record["points_for"],
                }

                return (
                    *(
                        -values[field]
                        for field in tiebreakers
                        if field in values
                    ),
                    str(team_id),
                )

            ordered = sorted(
                records.items(),
                key=get_sort_key,
            )

            ranks = {}
            previous_key = None
            current_rank = 0

            for position, (team_id, record) in enumerate(
                ordered,
                start=1,
            ):
                key = get_sort_key((team_id, record))[:-1]

                if key != previous_key:
                    current_rank = position
                    previous_key = key

                ranks[team_id] = current_rank

            return ranks
        

        # Group by timestamp so simultaneous games use identical standings.
        dated_indexes = games.loc[
            season_indexes
        ].groupby("date", sort=True).groups

        for game_date, indexes in dated_indexes.items():

            # Snapshot standings BEFORE any games at this timestamp.
            ranks = get_ranks()

            for index in indexes:
                home_id = games.at[index, "home_id"]
                away_id = games.at[index, "away_id"]

                games.at[index, "home_standings"] = ranks.get(
                    home_id, pd.NA
                )

                games.at[index, "away_standings"] = ranks.get(
                    away_id, pd.NA
                )

            # Update records only after assigning pre-game standings.
            for index in indexes:

                if not completed.at[index]:
                    continue

                home_id = games.at[index, "home_id"]
                away_id = games.at[index, "away_id"]

                if home_id not in records or away_id not in records:
                    continue

                home_score = games.at[index, "home_score"]
                away_score = games.at[index, "away_score"]

                phase_detail_value = games.at[index, "phase_detail"]

                phase_detail = (
                    str(phase_detail_value).upper()
                    if pd.notna(phase_detail_value)
                    else ""
                )

                game_phase = games.at[index, "game_phase"]

                is_overtime = (
                    "OVERTIME" in phase_detail
                    or "SHOOTOUT" in phase_detail
                    or phase_detail in ("OT", "SO")
                    or game_phase in (
                        GAME_PHASES["OVERTIME"],
                        GAME_PHASES["SHOOTOUT"],
                    )
                )

                if home_score > away_score:
                    winner = home_id
                    loser = away_id
                elif away_score > home_score:
                    winner = away_id
                    loser = home_id
                else:
                    winner = None
                    loser = None

                records[home_id]["points_for"] += home_score
                records[home_id]["points_against"] += away_score

                records[away_id]["points_for"] += away_score
                records[away_id]["points_against"] += home_score

                if winner is None:
                    if "ties" in outcomes:
                        records[home_id]["ties"] += 1
                        records[away_id]["ties"] += 1

                        records[home_id]["points"] += points_config.get(
                            "tie", 0
                        )
                        records[away_id]["points"] += points_config.get(
                            "tie", 0
                        )

                    records[home_id]["games_played"] += 1
                    records[away_id]["games_played"] += 1
                    continue

                if is_overtime and "overtime_wins" in outcomes:
                    winner_outcome = "overtime_wins"
                else:
                    winner_outcome = "wins"

                if is_overtime and "overtime_losses" in outcomes:
                    loser_outcome = "overtime_losses"
                else:
                    loser_outcome = "losses"

                records[winner][winner_outcome] += 1
                records[loser][loser_outcome] += 1

                winner_point_key = {
                    "wins": "win",
                    "overtime_wins": "overtime_win",
                }[winner_outcome]

                loser_point_key = {
                    "losses": "loss",
                    "overtime_losses": "overtime_loss",
                }[loser_outcome]

                records[winner]["points"] += points_config.get(
                    winner_point_key, 0
                )

                records[loser]["points"] += points_config.get(
                    loser_point_key, 0
                )

                records[winner]["games_played"] += 1
                records[loser]["games_played"] += 1

    games["home_standings"] = pd.to_numeric(
        games["home_standings"],
        errors="coerce",
    ).astype("Int64")

    games["away_standings"] = pd.to_numeric(
        games["away_standings"],
        errors="coerce",
    ).astype("Int64")

    return games


def process_league(league, raw_path=None, output_path=None):
    config = SPORT_CONFIG[league]

    raw_path = Path(raw_path or config["output"])
    output_path = Path(output_path or config["processed_output"])

    if raw_path.resolve() == output_path.resolve():
        raise ValueError(
            "Raw and processed dataset paths cannot be the same"
        )

    # ---------------------------------
    # READ RAW DATA
    # ---------------------------------

    raw_games = pd.read_csv(raw_path)

    if raw_games.empty:
        raise RuntimeError(
            f"{league.upper()}: raw dataset is empty"
        )

    # ---------------------------------
    # ASSIGN SEASONS
    # ---------------------------------

    raw_games = assign_seasons(raw_games)

    # ---------------------------------
    # ASSIGN SEASON TYPE
    # ---------------------------------

    if league == "pwhl":

        if "season_id" not in raw_games.columns:
            raise ValueError(
                "PWHL data is missing season_id"
            )

        season_id = pd.to_numeric(
            raw_games["season_id"],
            errors="coerce",
        )

        if season_id.isna().any():
            raise ValueError(
                "PWHL data contains invalid season_id values"
            )

        raw_games["season_type"] = (
            season_id % 3
        ).map({
            1: 1,
            2: 2,
            0: 3,
        }).astype("Int64")

    else:

        if "season_type" not in raw_games.columns:
            raw_games["season_type"] = 2

        raw_games["season_type"] = pd.to_numeric(
            raw_games["season_type"],
            errors="coerce",
        ).fillna(2).astype("Int64")

    # ---------------------------------
    # SAVE ASSIGNED CANDIDATE RAW DATA
    # ---------------------------------

    raw_games.to_csv(
        raw_path,
        index=False,
    )

    # ---------------------------------
    # PROCESS GAMES
    # ---------------------------------

    games = get_slop(
        league=league,
        raw_path=raw_path,
    )

    # ---------------------------------
    # VALIDATE PROCESSING OUTPUT
    # ---------------------------------

    if games is None:
        raise RuntimeError(
            f"{league.upper()}: get_slop() returned None"
        )

    if games.empty:
        raise RuntimeError(
            f"{league.upper()}: get_slop() returned zero games. "
            "Refusing to overwrite the processed dataset."
        )

    required_columns = [
        "game_id",
        "season",
        "season_type",
        "status",
        "game_phase",
        "phase_detail",
    ]

    missing_columns = [
        column for column in required_columns
        if column not in games.columns
    ]

    if missing_columns:
        raise RuntimeError(
            f"{league.upper()}: processed data missing columns: "
            f"{missing_columns}"
        )

    # ---------------------------------
    # VALIDATE SEASONS
    # ---------------------------------

    games["season"] = pd.to_numeric(
        games["season"],
        errors="coerce",
    ).astype("Int64")

    if games["season"].isna().any():
        raise ValueError(
            f"{league.upper()}: processed games contain missing seasons"
        )

    # ---------------------------------
    # VALIDATE GAME PHASE
    # ---------------------------------

    games["game_phase"] = pd.to_numeric(
        games["game_phase"],
        errors="coerce",
    ).fillna(-1).astype(int)

    games["phase_detail"] = (
        games["phase_detail"]
        .replace("", None)
    )

    # ---------------------------------
    # NORMALIZE GAME IDs
    # ---------------------------------

    games["game_id"] = (
        games["game_id"]
        .astype("string")
        .str.strip()
    )

    if games["game_id"].isna().any() or games["game_id"].eq("").any():
        raise RuntimeError(
            f"{league.upper()}: processed data contains invalid game IDs"
        )

    # ---------------------------------
    # REMOVE DUPLICATE GAMES
    # ---------------------------------

    games = games.drop_duplicates(
        subset="game_id",
        keep="last",
    ).reset_index(drop=True)

    # ---------------------------------
    # CALCULATE PRE-GAME STANDINGS
    # ---------------------------------

    games = calculate_pre_game_standings(
        games=games,
        league=league,
    )

    # ---------------------------------
    # ATOMICALLY REPLACE PROCESSED DATA
    # ---------------------------------

    output_path.parent.mkdir(
        parents=True,
        exist_ok=True,
    )

    temp_path = output_path.with_name(
        f"{output_path.stem}_{uuid.uuid4().hex}.tmp"
    )

    try:
        games.to_csv(
            temp_path,
            index=False,
        )

        if not temp_path.exists() or temp_path.stat().st_size == 0:
            raise RuntimeError(
                f"{league.upper()}: temporary processed CSV is empty"
            )

        os.replace(
            temp_path,
            output_path,
        )

    finally:
        if temp_path.exists():
            temp_path.unlink()

    print(
        f"[LEAGUE PROCESSING]\n"
        f"  League: {league.upper()}\n"
        f"  Games: {len(games)}\n",
        f"\n{'-' * 65}\n",
        flush=True,
    )


if __name__ == "__main__":
    for league in SPORT_CONFIG:
        process_league(league)
