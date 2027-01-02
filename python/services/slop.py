import numpy as np
import pandas as pd
from pandas.errors import DtypeWarning
import warnings

from services.games_old import get_games, get_performance
from config.sports import (
    SPORT_CONFIG,
    GAME_PHASES,
    get_record_config,
)

warnings.filterwarnings("ignore", category=DtypeWarning)

PHASE_WATCHABILITY_BOOSTS = {
    GAME_PHASES["UNKNOWN"]: 0.00,
    GAME_PHASES["NOT_STARTED"]: 0.00,
    GAME_PHASES["REGULATION"]: 0.00,
    GAME_PHASES["OVERTIME"]: 0.05,
    GAME_PHASES["EXTRA_TIME"]: 0.05,
    GAME_PHASES["SHOOTOUT"]: 0.07,
    GAME_PHASES["PENALTIES"]: 0.07,
    GAME_PHASES["HALFTIME"]: 0.00,
    GAME_PHASES["INTERMISSION"]: 0.00,
}

PHASE_SLOP_BOOSTS = {
    GAME_PHASES["UNKNOWN"]: 0.00,
    GAME_PHASES["NOT_STARTED"]: 0.00,
    GAME_PHASES["REGULATION"]: 0.00,
    GAME_PHASES["OVERTIME"]: 0.05,
    GAME_PHASES["EXTRA_TIME"]: 0.05,
    GAME_PHASES["SHOOTOUT"]: 0.07,
    GAME_PHASES["PENALTIES"]: 0.07,
    GAME_PHASES["HALFTIME"]: 0.00,
    GAME_PHASES["INTERMISSION"]: 0.00,
}


def calculate_game_standings(games, league):
    config = get_record_config(league)

    standings_type = config["standings_type"]
    record_outcomes = config["outcomes"]

    outcomes = list(dict.fromkeys([
        *record_outcomes,
        "wins",
        "losses",
        "ties",
        "overtime_wins",
        "overtime_losses",
    ]))

    point_values = config["points"]

    outcome_point_keys = {
        "wins": "win",
        "losses": "loss",
        "ties": "tie",
        "overtime_wins": "overtime_win",
        "overtime_losses": "overtime_loss",
    }

    games = games.copy()

    games["home_standings"] = pd.NA
    games["away_standings"] = pd.NA

    # Calculate each season independently
    for season, season_games in games.groupby("season", sort=False):

        teams = pd.unique(
            pd.concat([
                season_games["home_full_name"],
                season_games["away_full_name"],
            ]).dropna()
        )

        records = {
            team: {
                **{outcome: 0 for outcome in outcomes},
                "games_played": 0,
                "points": 0,
                "points_for": 0,
                "points_against": 0,
            }
            for team in teams
        }

        def get_ranks():
            tiebreakers = config.get("tiebreakers", [])

            field_map = {
                "points": "points",
                "wins": "wins",
                "win_percentage": "win_pct",
                "goal_difference": "goal_difference",
                "goals_for": "points_for",
            }

            def sort_key(item):
                team, record = item

                games_played = record["games_played"]

                values = {
                    "points": record["points"],
                    "wins": record.get("wins", 0),
                    "win_percentage": (
                        record.get("wins", 0) / games_played
                        if games_played else 0
                    ),
                    "goal_difference": (
                        record["points_for"] - record["points_against"]
                    ),
                    "goals_for": record["points_for"],
                }

                fields = tiebreakers or ["points", "goal_difference", "goals_for"]

                return (
                    *(-values[field] for field in fields if field in values),
                    team.casefold(),
                )

            ordered = sorted(records.items(), key=sort_key)

            ranks = {}
            previous_key = None
            current_rank = 0

            for position, (team, record) in enumerate(ordered, start=1):
                key = sort_key((team, record))[:-1]

                if key != previous_key:
                    current_rank = position
                    previous_key = key

                ranks[team] = current_rank

            return ranks

        # Process all games at same timestamp together
        for date, date_games in season_games.groupby("date", sort=True):

            # Capture rankings before any games at this timestamp
            ranks = get_ranks()

            for index, game in date_games.iterrows():
                games.at[index, "home_standings"] = ranks.get(
                    game["home_full_name"], pd.NA
                )

                games.at[index, "away_standings"] = ranks.get(
                    game["away_full_name"], pd.NA
                )

            # Update standings only after assigning every game's ranks
            for _, game in date_games.iterrows():

                if game["season_type"] != 2:
                    continue

                home_score = game["home_score"]
                away_score = game["away_score"]

                if pd.isna(home_score) or pd.isna(away_score):
                    continue

                home = game["home_full_name"]
                away = game["away_full_name"]

                if home not in records or away not in records:
                    continue

                if home_score == away_score:
                    if "ties" not in record_outcomes:
                        continue

                    home_outcome = "ties"
                    away_outcome = "ties"

                else:
                    winner = (
                        "home" if home_score > away_score else "away"
                    )

                    phase_detail = game.get("phase_detail")

                    phase_detail = (
                        str(phase_detail).upper()
                        if pd.notna(phase_detail)
                        else ""
                    )

                    game_phase = game.get("game_phase")

                    is_overtime = (
                        any(
                            term in phase_detail
                            for term in (
                                "OVERTIME",
                                "EXTRA_TIME",
                                "EXTRA TIME",
                                "SHOOTOUT",
                                "PENALTIES",
                            )
                        )
                        or phase_detail in ("OT", "ET", "SO", "PK")
                        or game_phase in (
                            GAME_PHASES["OVERTIME"],
                            GAME_PHASES["EXTRA_TIME"],
                            GAME_PHASES["SHOOTOUT"],
                            GAME_PHASES["PENALTIES"],
                        )
                    )

                    if is_overtime and "overtime_wins" in outcomes:
                        winner_outcome = "overtime_wins"
                    else:
                        winner_outcome = "wins"

                    if is_overtime and "overtime_losses" in outcomes:
                        loser_outcome = "overtime_losses"
                    else:
                        loser_outcome = "losses"

                    if winner == "home":
                        home_outcome = winner_outcome
                        away_outcome = loser_outcome
                    else:
                        home_outcome = loser_outcome
                        away_outcome = winner_outcome

                records[home]["points_for"] += home_score
                records[home]["points_against"] += away_score

                records[away]["points_for"] += away_score
                records[away]["points_against"] += home_score

                for team, outcome in (
                    (home, home_outcome),
                    (away, away_outcome),
                ):
                    records[team][outcome] += 1
                    records[team]["games_played"] += 1

                    point_key = outcome_point_keys[outcome]

                    records[team]["points"] += point_values.get(
                        point_key, 0
                    )


    games["home_standings"] = pd.to_numeric(
        games["home_standings"],
        errors="coerce",
    ).astype("Int64")

    games["away_standings"] = pd.to_numeric(
        games["away_standings"],
        errors="coerce",
    ).astype("Int64")

    return games


def normalize_badness(value, min_value, max_value):
    normalized = (
        (value - min_value) /
        (max_value - min_value)
    )

    return 1 - normalized.clip(0, 1)

def get_slop(league="nba", raw_path=None):

    games = get_games(
        league=league,
        raw_path=raw_path,
    )
    games = games.rename(
        columns={
            "home_display_name": "home_full_name",
            "away_display_name": "away_full_name",
        }
    )

    # ---------------------------------
    # SEASON TYPE
    # ---------------------------------

    games["season_type"] = pd.to_numeric(
        games["season_type"],
        errors="coerce"
    ).fillna(2).astype(int)

    games["is_postseason"] = (
        games["season_type"] == 3
    ).astype(int)

    # ---------------------------------
    # TEAM NAMES
    # ---------------------------------

    if "home_full_name" not in games.columns:
        games["home_full_name"] = games["home_name"]

    if "away_full_name" not in games.columns:
        games["away_full_name"] = games["away_name"]
        
    performance = get_performance(
        league=league,
        raw_path=raw_path,
    )
    config=SPORT_CONFIG[league]

    # ---------------------------------
    # PRE-GAME TEAM STATS
    # ---------------------------------

    home_features = performance[
        [
            "game_id",
            "team",
            "win_pct",
            "point_diff_avg",
            "recent_win_pct",
            "recent_point_diff",            
        ]
    ].rename(
        columns={
            "team": "home_name",
            "win_pct": "home_win_pct",
            "point_diff_avg": "home_point_diff",
            "recent_win_pct": "home_recent_win_pct",
            "recent_point_diff": "home_recent_point_diff",
        }
    )

    away_features = performance[
        [
            "game_id",
            "team",
            "win_pct",
            "point_diff_avg",
            "recent_win_pct",
            "recent_point_diff",            
        ]
    ].rename(
        columns={
            "team": "away_name",
            "win_pct": "away_win_pct",
            "point_diff_avg": "away_point_diff",
            "recent_win_pct": "away_recent_win_pct",
            "recent_point_diff": "away_recent_point_diff",
        }
    )

    # ---------------------------------
    # ATTACH PRE-GAME STATS TO GAMES
    # ---------------------------------

    games = games.merge(
        home_features, 
        on=["game_id", "home_name"], 
        how="left"
    ).merge(
        away_features, 
        on=["game_id", "away_name"], 
        how="left"
    )

    # ---------------------------------
    # PLAYOFF EXPERIENCE
    # ---------------------------------

    games = games.sort_values("date").reset_index(drop=True)

    # ---------------------------------
    # PRE-GAME STANDINGS
    # ---------------------------------

    games = calculate_game_standings(
        games=games,
        league=league,
    )

    team_playoff_wins = {}

    home_playoff_wins = []
    away_playoff_wins = []

    current_season = None

    for _, game in games.iterrows():

        season = game["season"]

        if season != current_season:
            team_playoff_wins = {}
            current_season = season

        home = game["home_full_name"]
        away = game["away_full_name"]

        home_wins = team_playoff_wins.get(home, 0)
        away_wins = team_playoff_wins.get(away, 0)

        home_playoff_wins.append(home_wins)
        away_playoff_wins.append(away_wins)

        game_completed = (
            pd.notna(game["home_score"]) and
            pd.notna(game["away_score"])
        )

        if (
            game_completed
            and game["season_type"] == 3
        ):

            if game["home_score"] > game["away_score"]:
                team_playoff_wins[home] = home_wins + 1

            elif game["away_score"] > game["home_score"]:
                team_playoff_wins[away] = away_wins + 1

    games["home_playoff_wins"] = home_playoff_wins
    games["away_playoff_wins"] = away_playoff_wins

    games["playoff_wins"] = (
        games["home_playoff_wins"]
        .combine(
            games["away_playoff_wins"],
            np.maximum
        )
    )

    # ---------------------------------
    # REGULAR-SEASON TEAM STATS
    # ---------------------------------

    record_config = get_record_config(league)

    record_outcomes = record_config["outcomes"]

    # Ensure every league generates the complete season record schema
    outcomes = list(dict.fromkeys([
        *record_outcomes,
        "wins",
        "losses",
        "ties",
        "overtime_wins",
        "overtime_losses",
    ]))

    point_values = record_config["points"]

    regular_season = games["season_type"] == 2

    team_season_stats = {}

    home_season_records = []
    away_season_records = []

    home_last_game_id = []
    away_last_game_id = []

    last_game_by_team = {}

    current_season = None

    outcome_point_keys = {
        "wins": "win",
        "losses": "loss",
        "ties": "tie",
        "overtime_wins": "overtime_win",
        "overtime_losses": "overtime_loss",
    }


    def initialize_team():
        return {
            **{outcome: 0 for outcome in outcomes},
            "games_played": 0,
            "points": 0,
            "points_for": 0,
            "points_against": 0,
        }


    def get_game_outcomes(home_score, away_score, game):
        if home_score == away_score:
            if "ties" in record_outcomes:
                return "ties", "ties"

            return None, None

        winner = "home" if home_score > away_score else "away"

        phase_detail = str(
            game.get("phase_detail", "")
        ).upper().strip()

        game_phase = pd.to_numeric(
            game.get("game_phase"),
            errors="coerce",
        )

        is_overtime = (
            any(
                term in phase_detail
                for term in ("OVERTIME", "SHOOTOUT")
            )
            or phase_detail in ("OT", "SO")
            or game_phase in (
                GAME_PHASES["OVERTIME"],
                GAME_PHASES["SHOOTOUT"],
            )
        )

        if is_overtime:
            winner_outcome = (
                "overtime_wins"
                if "overtime_wins" in outcomes
                else "wins"
            )

            loser_outcome = (
                "overtime_losses"
                if "overtime_losses" in outcomes
                else "losses"
            )
        else:
            winner_outcome = "wins"
            loser_outcome = "losses"

        if winner == "home":
            return winner_outcome, loser_outcome

        return loser_outcome, winner_outcome


    def get_standings_points(outcome):
        point_key = outcome_point_keys.get(outcome)

        return point_values.get(point_key, 0)


    for index, game in games.iterrows():

        season = game["season"]

        if season != current_season:
            team_season_stats = {}
            current_season = season

        home = game["home_full_name"]
        away = game["away_full_name"]

        home_last_game_id.append(last_game_by_team.get(home))
        away_last_game_id.append(last_game_by_team.get(away))

        home_stats = team_season_stats.get(home, initialize_team())
        away_stats = team_season_stats.get(away, initialize_team())

        # ---------------------------------
        # PRE-GAME STATS
        # ---------------------------------

        home_record = {
            **{
                f"season_{outcome}": home_stats[outcome]
                for outcome in outcomes
            },
            "season_games_played": home_stats["games_played"],
            "season_points": home_stats["points"],
            "season_win_pct": (
                home_stats["wins"] / home_stats["games_played"]
                if home_stats["games_played"] > 0
                else np.nan
            ),
            "season_point_diff": (
                home_stats["points_for"] -
                home_stats["points_against"]
            ),
        }

        away_record = {
            **{
                f"season_{outcome}": away_stats[outcome]
                for outcome in outcomes
            },
            "season_games_played": away_stats["games_played"],
            "season_points": away_stats["points"],
            "season_win_pct": (
                away_stats["wins"] / away_stats["games_played"]
                if away_stats["games_played"] > 0
                else np.nan
            ),
            "season_point_diff": (
                away_stats["points_for"] -
                away_stats["points_against"]
            ),
        }

        home_season_records.append(home_record)
        away_season_records.append(away_record)

        # ---------------------------------
        # UPDATE AFTER COMPLETED GAMES
        # ---------------------------------

        home_score = game["home_score"]
        away_score = game["away_score"]

        game_completed = (
            pd.notna(home_score) and
            pd.notna(away_score)
        )

        if game_completed:

            if regular_season.loc[index]:

                home_outcome, away_outcome = get_game_outcomes(
                    home_score,
                    away_score,
                    game,
                )

                if home_outcome is not None:

                    home_stats[home_outcome] += 1
                    away_stats[away_outcome] += 1

                    home_stats["points"] += get_standings_points(home_outcome)
                    away_stats["points"] += get_standings_points(away_outcome)

                    home_stats["games_played"] += 1
                    away_stats["games_played"] += 1

                    home_stats["points_for"] += home_score
                    home_stats["points_against"] += away_score

                    away_stats["points_for"] += away_score
                    away_stats["points_against"] += home_score

                    team_season_stats[home] = home_stats
                    team_season_stats[away] = away_stats

            last_game_by_team[home] = game["game_id"]
            last_game_by_team[away] = game["game_id"]


    games["home_last_game_id"] = home_last_game_id
    games["away_last_game_id"] = away_last_game_id

    # Attach dynamic season features
    for outcome in outcomes:
        games[f"home_season_{outcome}"] = [
            record[f"season_{outcome}"]
            for record in home_season_records
        ]

        games[f"away_season_{outcome}"] = [
            record[f"season_{outcome}"]
            for record in away_season_records
        ]

    for feature in (
        "season_games_played",
        "season_points",
        "season_win_pct",
        "season_point_diff",
    ):
        games[f"home_{feature}"] = [
            record[feature]
            for record in home_season_records
        ]

        games[f"away_{feature}"] = [
            record[feature]
            for record in away_season_records
        ]

    # ---------------------------------
    # TEAM BADNESS
    # ---------------------------------

    games["home_win_badness"] = 1 - games["home_win_pct"]
    games["away_win_badness"] = 1 - games["away_win_pct"]

    games["home_point_diff_badness"] = normalize_badness(
        games["home_point_diff"],
        config["point_diff_min"],
        config["point_diff_max"],
    )

    games["away_point_diff_badness"] = normalize_badness(
        games["away_point_diff"],
        config["point_diff_min"],
        config["point_diff_max"],
    )

    games["home_badness"] = (
        games["home_win_badness"] +
        games["home_point_diff_badness"] + 
        (1 - games["home_recent_win_pct"]) +
        normalize_badness(
            games["home_recent_point_diff"],
            config["point_diff_min"],
            config["point_diff_max"],
        )
    ) / 4

    games["away_badness"] = (
        games["away_win_badness"] +
        games["away_point_diff_badness"] + 
        (1 - games["away_recent_win_pct"]) +
        normalize_badness(
            games["away_recent_point_diff"],
            config["point_diff_min"],
            config["point_diff_max"],
        )
    ) / 4

    # ---------------------------------
    # NORMALIZE TEAM BADNESS
    # ---------------------------------

    games["home_badness"] = (
        games["home_badness"]
        .expanding(min_periods=30)
        .apply(
            lambda x: (
                (x.iloc[:-1] < x.iloc[-1]).mean()
                if len(x) > 1
                else np.nan
            )
        )
    )

    games["away_badness"] = (
        games["away_badness"]
        .expanding(min_periods=30)
        .apply(
            lambda x: (
                (x.iloc[:-1] < x.iloc[-1]).mean()
                if len(x) > 1
                else np.nan
            )
        )
    )

    games["team_badness"] = (
        games["home_badness"] +
        games["away_badness"]
    ) / 2

    # ---------------------------------
    # SCORING BADNESS
    # ---------------------------------

    games["total_points"] = (
        games["home_score"] +
        games["away_score"]
    )

    games["scoring_mean"] = (
        games["total_points"]
        .shift(1)
        .expanding(min_periods=30)
        .mean()
    )

    games["scoring_std"] = (
        games["total_points"]
        .shift(1)
        .expanding(min_periods=30)
        .std()
    )

    games["scoring_std"] = games["scoring_std"].clip(lower=1e-6)

    SCORING_IDEAL_OFFSET = 0.25

    games["ideal_scoring"] = (
        games["scoring_mean"] +
        SCORING_IDEAL_OFFSET * games["scoring_std"]
    )

    games["scoring_badness"] = (
        1 - np.exp(
            -(
                (
                    games["total_points"] -
                    games["ideal_scoring"]
                ) ** 2
            ) /
            (
                2 *
                games["scoring_std"].pow(2)
            )
        )
    )

    # ---------------------------------
    # ACTUAL WATCHABILITY
    # ---------------------------------

    games["actual_margin"] = (
        games["home_score"] -
        games["away_score"]
    ).abs()

    games["team_quality"] = (
        1 -
        games[["home_badness", "away_badness"]].min(axis=1)
    )

    games["competitiveness"] = (
        games["actual_margin"]
        .expanding(min_periods=30)
        .apply(
            lambda x: (
                (x.iloc[:-1] >= x.iloc[-1]).mean()
                if len(x) > 1
                else np.nan
            )
        )
    )

    games["uncompetitiveness"] = 1 - games["competitiveness"]

    games["scoring_entertainment"] = (
        games["total_points"]
        .expanding(min_periods=30)
        .apply(
            lambda x: (
                (x.iloc[:-1] < x.iloc[-1]).mean()
                if len(x) > 1
                else np.nan
            )
        )
    )

    # ---------------------------------
    # DYNAMIC WATCHABILITY WEIGHTING
    # ---------------------------------

    # Team quality matters more when the game is uncompetitive.
    games["team_quality_weight"] = (
        0.15 +
        0.20 * (1 - games["competitiveness"])
    )

    # Whatever remains goes to competitiveness + scoring.
    remaining_weight = 1 - games["team_quality_weight"]

    # Good teams -> competitiveness matters more.
    games["competitiveness_weight"] = (
        remaining_weight *
        (
            0.10 +
            0.50 * games["team_quality"]
        )
    )

    # Bad teams -> scoring matters more.
    games["scoring_weight"] = (
        remaining_weight -
        games["competitiveness_weight"]
    )

    # Normalize weights so they always sum to 1
    weight_sum = (
        games["competitiveness_weight"] +
        games["scoring_weight"] +
        games["team_quality_weight"]
    )

    games["competitiveness_weight"] /= weight_sum
    games["scoring_weight"] /= weight_sum
    games["team_quality_weight"] /= weight_sum

    playoff_watchability_boost = np.where(
        games["is_postseason"] == 1,
        0.01 * games["playoff_wins"],
        0.0
    )

    # ---------------------------------
    # GAME PHASE WATCHABILITY
    # ---------------------------------

    if "game_phase" not in games.columns:
        games["game_phase"] = GAME_PHASES["UNKNOWN"]

    if "phase_detail" not in games.columns:
        games["phase_detail"] = None

    games["game_phase"] = pd.to_numeric(
        games["game_phase"],
        errors="coerce"
    ).fillna(GAME_PHASES["UNKNOWN"]).astype(int)

    games["phase_watchability_boost"] = (
        games["game_phase"]
        .map(PHASE_WATCHABILITY_BOOSTS)
        .fillna(0.0)
    )

    # ---------------------------------
    # ACTUAL WATCHABILITY
    # ---------------------------------

    games["actual_watchability"] = (
        games["competitiveness_weight"] * games["competitiveness"] +
        games["scoring_weight"] * games["scoring_entertainment"] +
        games["team_quality_weight"] * games["team_quality"] +
        playoff_watchability_boost +
        games["phase_watchability_boost"]
    ).clip(0, 1)

    # ---------------------------------
    # BASE ACTUAL SLOP
    # ---------------------------------

    games["scoring_weight"] = (
        0.10 + 0.15 * games["team_badness"]
    )

    games["uncompetitiveness_weight"] = (
        0.25 + 0.10 * games["team_badness"]
    )

    games["team_weight"] = (
        1
        - games["scoring_weight"]
        - games["uncompetitiveness_weight"]
    )

    games["base_slop"] = (
        games["team_weight"] *
        games["team_badness"]
        +
        games["scoring_weight"] *
        games["scoring_badness"]
        +
        games["uncompetitiveness_weight"] *
        games["uncompetitiveness"]
    )

    # ---------------------------------
    # PHASE SLOP
    # ---------------------------------

    games["phase_slop_weight"] = (
        games["game_phase"]
        .map(PHASE_SLOP_BOOSTS)
        .fillna(0.0)
    )

    games["phase_slop_boost"] = (
        games["base_slop"] *
        games["phase_slop_weight"]
    )

    # ---------------------------------
    # FINAL ACTUAL SLOP
    # ---------------------------------

    games["actual_slop"] = (
        games["base_slop"] +
        games["phase_slop_boost"]
    ).clip(0, 1)

    # ---------------------------------
    # PERCENTILES
    # ---------------------------------

    games["slop_percentile"] = (
        games["actual_slop"]
        .expanding(min_periods=30)
        .apply(
            lambda x: (
                (x.iloc[:-1] < x.iloc[-1]).mean()
                if len(x) > 1
                else np.nan
            )
        )
    )

    games["watchability_percentile"] = (
        games["actual_watchability"]
        .expanding(min_periods=30)
        .apply(
            lambda x: (
                (x.iloc[:-1] < x.iloc[-1]).mean()
                if len(x) > 1
                else np.nan
            )
        )
    )

    # Sort games by date and reset index
    games = games.sort_values("date").reset_index(drop=True)

    return games