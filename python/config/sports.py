
from copy import deepcopy

# ---------------------------------
# BASKETBALL
# ---------------------------------

from sportsdataverse.nba import (
    espn_nba_schedule,
    espn_nba_game_team_statistics,
    espn_nba_summary,
)

from sportsdataverse.wnba import (
    espn_wnba_schedule,
    espn_wnba_game_team_statistics,
    espn_wnba_summary,
)

# ---------------------------------
# FOOTBALL
# ---------------------------------

from sportsdataverse.nfl import (
    espn_nfl_schedule,
    espn_nfl_game_team_statistics,
    espn_nfl_summary,
)

from sportsdataverse.cfb import (
    espn_cfb_schedule,
    espn_cfb_game_team_statistics,
    espn_cfb_summary,
)

# ---------------------------------
# HOCKEY
# ---------------------------------

from sportsdataverse.nhl import (
    espn_nhl_schedule,
    espn_nhl_game_team_statistics,
    espn_nhl_summary
)

from sportsdataverse.pwhl import (
    pwhl_schedule,
    pwhl_game_summary,
    pwhl_player_box,
)

# ---------------------------------
# BASEBALL
# ---------------------------------

from sportsdataverse.mlb import (
    espn_mlb_schedule,
    espn_mlb_game_team_statistics,
    espn_mlb_summary,
)

# ---------------------------------
# SOCCER
# ---------------------------------

from sportsdataverse.soccer import espn_soccer_scoreboard

from sportsdataverse.soccer.mls import espn_mls_summary
from sportsdataverse.soccer.epl import espn_epl_summary
from sportsdataverse.soccer.laliga import espn_laliga_summary
from sportsdataverse.soccer.seriea import espn_seriea_summary
from sportsdataverse.soccer.bundesliga import espn_bundesliga_summary
from sportsdataverse.soccer.ligue1 import espn_ligue1_summary


DATA_RANGE_YEARS = 10

NUMBER_OF_SEASONS = 1

SPORT_LEAGUES = {
    "basketball": ["nba", "wnba"],
    "football": ["nfl","cfb"],
    "hockey": ["nhl", "pwhl"],
    "baseball": ["mlb"],
    "soccer": [
        "mls",
        "epl",
        "laliga",
        "serie_a",
        "bundesliga",
        "ligue_1",
    ],
}


SPORT_CONFIG = {

    # ---------------------------------
    # BASKETBALL
    # ---------------------------------

    "nba": {

        # Type
        "sport": "basketball",
        "status_type": "espn",
        "schedule_type": "daily",
        "season_type_config": "provider",

        # Data
        "schedule_function": espn_nba_schedule,
        "statistics_function": espn_nba_game_team_statistics,
        "player_function": espn_nba_summary,
        "output": "data/raw/nba_games.csv",
        "processed_output": "data/processed/nba_games.csv",
        "extra_features": [
            "field_goal_pct",
            "three_point_pct",
            "free_throw_pct",
            "rebounds",
            "offensive_rebounds",
            "defensive_rebounds",
            "assists",
            "steals",
            "blocks",
            "turnovers",
            "points_conceded_off_turnovers",
            "fast_break_points",
            "points_in_paint",
            "fouls",
            "largest_lead",
        ],
        "performance_window": 82 * NUMBER_OF_SEASONS,

        # Slop config
        "point_diff_min": -20,
        "point_diff_max": 20,
        "total_points_min": 180,
        "total_points_max": 260,
        "margin_max": 30,
    },

    "wnba": {

        # Type
        "sport": "basketball",
        "status_type": "espn",
        "schedule_type": "daily",
        "season_type_config": "provider",

        # Data
        "schedule_function": espn_wnba_schedule,
        "statistics_function": espn_wnba_game_team_statistics,
        "player_function": espn_wnba_summary,
        "output": "data/raw/wnba_games.csv",
        "processed_output": "data/processed/wnba_games.csv",
        "extra_features": [
            "field_goal_pct",
            "three_point_pct",
            "free_throw_pct",
            "rebounds",
            "offensive_rebounds",
            "defensive_rebounds",
            "assists",
            "steals",
            "blocks",
            "turnovers",
            "points_conceded_off_turnovers",
            "fast_break_points",
            "points_in_paint",
            "fouls",
            "largest_lead",
        ],
        "performance_window": 44 * NUMBER_OF_SEASONS,

        # Slop config
        "point_diff_min": -20,
        "point_diff_max": 20,
        "total_points_min": 130,
        "total_points_max": 190,
        "margin_max": 30,
    },

    # ---------------------------------
    # FOOTBALL
    # ---------------------------------

    "nfl": {

        # Type
        "sport": "football",
        "status_type": "espn",
        "schedule_type": "daily",
        "season_type_config": "provider",

        # Data
        "schedule_function": espn_nfl_schedule,
        "statistics_function": espn_nfl_game_team_statistics,
        "player_function": espn_nfl_summary,
        "output": "data/raw/nfl_games.csv",
        "processed_output": "data/processed/nfl_games.csv",
        "extra_features": [
            "first_downs",
            "first_downs_passing",
            "first_downs_rushing",
            "first_downs_penalty",
            "third_down_efficiency",
            "fourth_down_efficiency",
            "total_yards",
            "passing_yards",
            "rushing_yards",
            "yards_per_pass",
            "yards_per_rush",
            "interceptions",
            "fumbles_lost",
            "sacks",
            "sack_yards",
            "penalties",
            "penalty_yards",
            "time_of_possession",
            "total_plays",
            "red_zone_efficiency",
        ],
        "performance_window": 17 * NUMBER_OF_SEASONS,

        # Slop config
        "point_diff_min": -30,
        "point_diff_max": 30,
        "total_points_min": 20,
        "total_points_max": 70,
        "margin_max": 21,
    },

    "cfb": {

        # Type
        "sport": "football",
        "status_type": "espn",
        "schedule_type": "daily",
        "season_type_config": "provider",

        # Data
        "schedule_function": espn_cfb_schedule,
        "statistics_function": espn_cfb_game_team_statistics,
        "player_function": espn_cfb_summary,
        "output": "data/raw/cfb_games.csv",
        "processed_output": "data/processed/cfb_games.csv",
        "extra_features": [
            "first_downs",
            "first_downs_passing",
            "first_downs_rushing",
            "first_downs_penalty",
            "third_down_efficiency",
            "fourth_down_efficiency",
            "total_yards",
            "passing_yards",
            "rushing_yards",
            "yards_per_pass",
            "yards_per_rush",
            "interceptions",
            "fumbles_lost",
            "sacks",
            "sack_yards",
            "penalties",
            "penalty_yards",
            "time_of_possession",
            "total_plays",
            "red_zone_efficiency",
        ],
        "performance_window": 12 * NUMBER_OF_SEASONS,

        # Slop config
        "point_diff_min": -30,
        "point_diff_max": 30,
        "total_points_min": 30,
        "total_points_max": 70,
        "margin_max": 28,
    },

    # ---------------------------------
    # HOCKEY
    # ---------------------------------

    "nhl": {

        # Type
        "sport": "hockey",
        "status_type": "espn",
        "schedule_type": "daily",
        "season_type_config": "provider",

        # Data
        "schedule_function": espn_nhl_schedule,
        "statistics_function": espn_nhl_game_team_statistics,
        "player_function": espn_nhl_summary,
        "output": "data/raw/nhl_games.csv",
        "processed_output": "data/processed/nhl_games.csv",
        "extra_features": [
            "blockedShots",
            "hits",
            "takeaways",
            "shotsTotal",
            "powerPlayGoals",
            "powerPlayOpportunities",
            "powerPlayPct",
            "shortHandedGoals",
            "shootoutGoals",
            "faceoffsWon",
            "faceoffPercent",
            "giveaways",
            "penalties",
            "penaltyMinutes",
        ],
        "performance_window": 82 * NUMBER_OF_SEASONS,

        # Slop config
        "point_diff_min": -5,
        "point_diff_max": 5,
        "total_points_min": 3,
        "total_points_max": 10,
        "margin_max": 4,
    },

    "pwhl": {

        # Type
        "sport": "hockey",
        "status_type": "pwhl",
        "schedule_type": "season",
        "schedule_start_season": 2024,
        "season_type_config": "pwhl",

        # Data
        "schedule_function": pwhl_schedule,
        "statistics_function": pwhl_game_summary,
        "player_function": pwhl_player_box,
        "output": "data/raw/pwhl_games.csv",
        "processed_output": "data/processed/pwhl_games.csv",
        "extra_features": [
            "shots_on_goal",
            "blocked_shots",
            "hits",
            "faceoffs_won",
            "faceoff_pct",
            "power_play_goals",
            "power_play_opportunities",
            "penalty_minutes",
            "giveaways",
            "takeaways",
        ],
        "performance_window": 30 * NUMBER_OF_SEASONS,

        # Slop config
        "point_diff_min": -5,
        "point_diff_max": 5,
        "total_points_min": 3,
        "total_points_max": 10,
        "margin_max": 4,
    },

    # ---------------------------------
    # BASEBALL
    # ---------------------------------

    "mlb": {

        # Type
        "sport": "baseball",
        "status_type": "espn",
        "schedule_type": "daily",
        "season_type_config": "provider",

        # Data
        "schedule_function": espn_mlb_schedule,
        "statistics_function": espn_mlb_game_team_statistics,
        "player_function": espn_mlb_summary,
        "output": "data/raw/mlb_games.csv",
        "processed_output": "data/processed/mlb_games.csv",
        "extra_features": [
            "runs",
            "hits",
            "RBIs",
            "homeRuns",
            "walks",
            "strikeouts",
            "avg",
            "onBasePct",
            "slugAvg",
            "earnedRuns",
            "ERA",
        ],
        "performance_window": 162 * NUMBER_OF_SEASONS,

        # Slop config
        "point_diff_min": -5,
        "point_diff_max": 5,
        "total_points_min": 3,
        "total_points_max": 12,
        "margin_max": 5,
    },

    # ---------------------------------
    # SOCCER
    # ---------------------------------

    "mls": {

        # Type
        "sport": "soccer",
        "status_type": "soccer",
        "schedule_type": "daily_league",
        "season_type_config": "fixed_regular",

        # Data
        "schedule_function": espn_soccer_scoreboard,
        "statistics_function": espn_mls_summary,
        "player_function": espn_mls_summary,
        "league": "usa.1",
        "output": "data/raw/mls_games.csv",
        "processed_output": "data/processed/mls_games.csv",
        "extra_features": [
            "shots",
            "shots_on_target",
            "possession",
            "passes",
            "pass_accuracy",
            "fouls",
            "yellow_cards",
            "red_cards",
            "offsides",
            "corner_kicks",
            "saves",
        ],
        "performance_window": 34 * NUMBER_OF_SEASONS,

        # Slop config
        "point_diff_min": -3,
        "point_diff_max": 3,
        "total_points_min": 1,
        "total_points_max": 6,
        "margin_max": 3,
    },

    "epl": {

        # Type
        "sport": "soccer",
        "status_type": "soccer",
        "schedule_type": "daily_league",
        "season_type_config": "fixed_regular",

        # Data
        "schedule_function": espn_soccer_scoreboard,
        "statistics_function": espn_epl_summary,
        "player_function": espn_epl_summary,
        "league": "eng.1",
        "output": "data/raw/epl_games.csv",
        "processed_output": "data/processed/epl_games.csv",
        "extra_features": [
            "shots",
            "shots_on_target",
            "possession",
            "passes",
            "pass_accuracy",
            "fouls",
            "yellow_cards",
            "red_cards",
            "offsides",
            "corner_kicks",
            "saves",
        ],
        "performance_window": 38 * NUMBER_OF_SEASONS,

        # Slop config
        "point_diff_min": -3,
        "point_diff_max": 3,
        "total_points_min": 1,
        "total_points_max": 6,
        "margin_max": 3,
    },

    "laliga": {

        # Type
        "sport": "soccer",
        "status_type": "soccer",
        "schedule_type": "daily_league",
        "season_type_config": "fixed_regular",

        # Data
        "schedule_function": espn_soccer_scoreboard,
        "statistics_function": espn_laliga_summary,
        "player_function": espn_laliga_summary,
        "league": "esp.1",
        "output": "data/raw/laliga_games.csv",
        "processed_output": "data/processed/laliga_games.csv",
        "extra_features": [
            "shots",
            "shots_on_target",
            "possession",
            "passes",
            "pass_accuracy",
            "fouls",
            "yellow_cards",
            "red_cards",
            "offsides",
            "corner_kicks",
            "saves",
        ],
        "performance_window": 38 * NUMBER_OF_SEASONS,

        # Slop config
        "point_diff_min": -3,
        "point_diff_max": 3,
        "total_points_min": 1,
        "total_points_max": 6,
        "margin_max": 3,
    },

    "serie_a": {

        # Type
        "sport": "soccer",
        "status_type": "soccer",
        "schedule_type": "daily_league",
        "season_type_config": "fixed_regular",

        # Data
        "schedule_function": espn_soccer_scoreboard,
        "statistics_function": espn_seriea_summary,
        "player_function": espn_seriea_summary,
        "league": "ita.1",
        "output": "data/raw/serie_a_games.csv",
        "processed_output": "data/processed/serie_a_games.csv",
        "extra_features": [
            "shots",
            "shots_on_target",
            "possession",
            "passes",
            "pass_accuracy",
            "fouls",
            "yellow_cards",
            "red_cards",
            "offsides",
            "corner_kicks",
            "saves",
        ],
        "performance_window": 38 * NUMBER_OF_SEASONS,

        # Slop config
        "point_diff_min": -3,
        "point_diff_max": 3,
        "total_points_min": 1,
        "total_points_max": 6,
        "margin_max": 3,
    },

    "bundesliga": {

        # Type
        "sport": "soccer",
        "status_type": "soccer",
        "schedule_type": "daily_league",
        "season_type_config": "fixed_regular",

        # Data
        "schedule_function": espn_soccer_scoreboard,
        "statistics_function": espn_bundesliga_summary,
        "player_function": espn_bundesliga_summary,
        "league": "ger.1",
        "output": "data/raw/bundesliga_games.csv",
        "processed_output": "data/processed/bundesliga_games.csv",
        "extra_features": [
            "shots",
            "shots_on_target",
            "possession",
            "passes",
            "pass_accuracy",
            "fouls",
            "yellow_cards",
            "red_cards",
            "offsides",
            "corner_kicks",
            "saves",
        ],
        "performance_window": 34 * NUMBER_OF_SEASONS,

        # Slop config
        "point_diff_min": -3,
        "point_diff_max": 3,
        "total_points_min": 1,
        "total_points_max": 6,
        "margin_max": 3,
    },

    "ligue_1": {

        # Type
        "sport": "soccer",
        "status_type": "soccer",
        "schedule_type": "daily_league",
        "season_type_config": "fixed_regular",

        # Data
        "schedule_function": espn_soccer_scoreboard,
        "statistics_function": espn_ligue1_summary,
        "player_function": espn_ligue1_summary,
        "league": "fra.1",
        "output": "data/raw/ligue_1_games.csv",
        "processed_output": "data/processed/ligue_1_games.csv",
        "extra_features": [
            "shots",
            "shots_on_target",
            "possession",
            "passes",
            "pass_accuracy",
            "fouls",
            "yellow_cards",
            "red_cards",
            "offsides",
            "corner_kicks",
            "saves",
        ],
        "performance_window": 34 * NUMBER_OF_SEASONS,

        # Slop config
        "point_diff_min": -3,
        "point_diff_max": 3,
        "total_points_min": 1,
        "total_points_max": 6,
        "margin_max": 3,
    },
}


# ---------------------------------
# RECORD CONFIG FEATURES
# ---------------------------------

def get_record_features():

    features = []

    for league in SPORT_CONFIG:

        config = get_record_config(league)

        for team in ("home", "away"):

            features.extend(
                f"{team}_season_{outcome}"
                for outcome in config["outcomes"]
            )

            features.extend([
                f"{team}_season_games_played",
                f"{team}_season_points",
                f"{team}_season_win_pct",
                f"{team}_season_point_diff",
            ])

    return list(dict.fromkeys(features))


SEASON_TYPE_CONFIG = {
    "provider": {
        "method": "provider",
        "field": "season_type",
        "default": 2,
    },

    "pwhl": {
        "method": "modulo",
        "field": "season_id",
        "divisor": 3,
        "mapping": {
            1: 1,
            2: 2,
            0: 3,
        },
    },

    "fixed_regular": {
        "method": "fixed",
        "value": 2,
    },
}


# ---------------------------------
# GAME STATUS
# ---------------------------------

GAME_STATUSES = {
    "UNKNOWN": -1,
    "SCHEDULED": 0,
    "LIVE": 1,
    "FINAL": 2,
    "POSTPONED": 3,
    "CANCELLED": 4,
    "SUSPENDED": 5,
}

STATUS_CONFIG = {
    "espn": {
        "fields": [
            "status_type_name",
            "status_type_description",
            "status_type_state",
            "status",
        ],
        "completed_field": "status_type_completed",
    },

    "soccer": {
        "fields": [
            "status",
            "status_type_name",
            "status_type_description",
            "status_type_state",
            "status_type_detail",
            "status_type_short_detail",
            "status_type_alt_detail",
        ],
    },

    "pwhl": {
        "fields": ["game_status"],
    },
}


def encode_game_status(status):
    if status is None:
        return GAME_STATUSES["UNKNOWN"]

    status = str(status).strip().upper()

    if status in GAME_STATUSES:
        return GAME_STATUSES[status]

    if status.startswith("FINAL"):
        return GAME_STATUSES["FINAL"]

    if status.startswith(("IN PROGRESS", "IN-PROGRESS", "LIVE")):
        return GAME_STATUSES["LIVE"]

    if status.startswith("SCHEDULED"):
        return GAME_STATUSES["SCHEDULED"]

    if status.startswith("POSTPONED"):
        return GAME_STATUSES["POSTPONED"]

    if status.startswith(("CANCELLED", "CANCELED")):
        return GAME_STATUSES["CANCELLED"]

    if status.startswith("SUSPENDED"):
        return GAME_STATUSES["SUSPENDED"]

    return GAME_STATUSES["UNKNOWN"]


# ---------------------------------
# GAME PHASE
# ---------------------------------


GAME_PHASES = {
    "UNKNOWN": -1,
    "NOT_STARTED": 0,
    "REGULATION": 1,
    "OVERTIME": 2,
    "EXTRA_TIME": 3,
    "SHOOTOUT": 4,
    "PENALTIES": 5,
    "HALFTIME": 6,
    "INTERMISSION": 7,
}


PHASE_CONFIG = {
    "basketball": {
        "period_fields": [
            "status_period",
            "period",
            "period_number",
        ],
        "period_name": "QUARTER",
        "regulation_periods": 4,
    },

    "football": {
        "period_fields": [
            "status_period",
            "period",
            "period_number",
        ],
        "period_name": "QUARTER",
        "regulation_periods": 4,
    },

    "hockey": {
        "period_fields": [
            "period",
            "period_number",
            "status_period",
        ],
        "period_name": "PERIOD",
        "text_field": "game_status",
        "text_periods": {
            "1ST": 1,
            "2ND": 2,
            "3RD": 3,
        },
        "regulation_periods": 3,
    },

    "baseball": {
        "period_fields": [
            "inning",
            "period",
            "inning_number",
        ],
        "half_fields": [
            "inning_half",
            "half_inning",
            "situation",
        ],
    },

    "soccer": {
        "period_fields": [
            "period",
            "period_number",
        ],
        "period_name": "HALF",
        "regulation_periods": 2,
    },
}

def encode_game_phase(phase):
    if phase is None:
        return GAME_PHASES["UNKNOWN"]

    phase = str(phase).strip().upper()

    if phase in GAME_PHASES:
        return GAME_PHASES[phase]

    if "SHOOTOUT" in phase:
        return GAME_PHASES["SHOOTOUT"]

    if "PENALT" in phase:
        return GAME_PHASES["PENALTIES"]

    if "EXTRA TIME" in phase:
        return GAME_PHASES["EXTRA_TIME"]

    if "OVERTIME" in phase or " OT" in phase or phase.endswith("OT"):
        return GAME_PHASES["OVERTIME"]

    if "HALFTIME" in phase or "HALF TIME" in phase:
        return GAME_PHASES["HALFTIME"]

    if "INTERMISSION" in phase:
        return GAME_PHASES["INTERMISSION"]

    if "REGULATION" in phase:
        return GAME_PHASES["REGULATION"]

    return GAME_PHASES["UNKNOWN"]


# ---------------------------------
# WIN LOSS FORMAT
# ---------------------------------

SPORT_RECORD_CONFIG = {

    "basketball": {
        "standings_type": "win_percentage",
        "outcomes": ["wins", "losses"],
        "points": {
            "win": 1,
            "loss": 0,
        },
    },

    "football": {
        "standings_type": "wins",
        "outcomes": ["wins", "losses"],
        "points": {
            "win": 1,
            "loss": 0,
        },
    },

    "hockey": {
        "standings_type": "points",
        "outcomes": ["wins", "losses", "overtime_losses"],
        "points": {
            "win": 2,
            "loss": 0,
            "overtime_loss": 1,
        },
    },

    "baseball": {
        "standings_type": "win_percentage",
        "outcomes": ["wins", "losses"],
        "points": {
            "win": 1,
            "loss": 0,
        },
    },

    "soccer": {
        "standings_type": "points",
        "outcomes": ["wins", "losses", "ties"],
        "points": {
            "win": 3,
            "loss": 0,
            "tie": 1,
        },
    },
}

LEAGUE_RECORD_CONFIG = {

    # ---------------------------------
    # HOCKEY
    # ---------------------------------

    "pwhl": {
        "standings_type": "points",
        "outcomes": ["wins", "losses", "overtime_wins", "overtime_losses"],
        "points": {
            "win": 3,
            "loss": 0,
            "overtime_win": 2,
            "overtime_loss": 1,
        },
    },

    # ---------------------------------
    # SOCCER
    # ---------------------------------

    "epl": {
        "standings_type": "points",
        "tiebreakers": [
            "points",
            "goal_difference",
            "goals_for",
        ],
    },

    "bundesliga": {
        "standings_type": "points",
        "tiebreakers": [
            "points",
            "goal_difference",
            "goals_for",
        ],
    },

    "ligue_1": {
        "standings_type": "points",
        "tiebreakers": [
            "points",
            "goal_difference",
            "goals_for",
        ],
    },

    "laliga": {
        "standings_type": "points",
        "tiebreakers": [
            "points",
            "head_to_head_points",
            "head_to_head_goal_difference",
            "goal_difference",
            "goals_for",
        ],
    },

    "serie_a": {
        "standings_type": "points",
        "tiebreakers": [
            "points",
            "head_to_head_points",
            "head_to_head_goal_difference",
            "goal_difference",
            "goals_for",
        ],
    },

    "mls": {
        "standings_type": "points",
        "tiebreakers": [
            "points",
            "wins",
            "goal_difference",
            "goals_for",
        ],
    },
}


def merge_config(base, override):
    result = deepcopy(base)

    for key, value in override.items():

        if (
            key in result
            and isinstance(result[key], dict)
            and isinstance(value, dict)
        ):
            result[key] = merge_config(result[key], value)

        else:
            result[key] = deepcopy(value)

    return result


def get_record_config(league):

    if league not in SPORT_CONFIG:
        raise ValueError(f"Unknown league: {league}")

    sport = SPORT_CONFIG[league]["sport"]

    config = SPORT_RECORD_CONFIG[sport]

    override = LEAGUE_RECORD_CONFIG.get(league, {})

    return merge_config(config, override)


GAME_FEATURES = [
    # Game information
    "game_id",
    "date",
    "month",
    "day",
    "year",
    "home_id",
    "away_id",
    "home_name",
    "away_name",
    "home_full_name",
    "away_full_name",
    "venue_full_name",
    "is_postseason",
    "season_type",
    "season",
    "status",
    "game_phase",
    "phase_detail",

    # Score
    "home_score",
    "away_score",

    # Pregame
    "predicted_slop",
    "slop_percentile",
    "predicted_watchability",
    "watchability_percentile",

    # Live
    "live_slop",
    "live_watchability",

    # Final
    "actual_slop",
    "actual_watchability",

    # Season performance
    "home_win_pct",
    "away_win_pct",
    "home_point_diff",
    "away_point_diff",

    # Recent performance
    "home_recent_win_pct",
    "away_recent_win_pct",
    "home_recent_point_diff",
    "away_recent_point_diff",

    # Last game
    "home_last_game_id",
    "away_last_game_id",

    # Playoffs
    "home_playoff_wins",
    "away_playoff_wins",
    "playoff_wins",

    # Season record
    *get_record_features(),

    # Standings
    "home_standings",
    "away_standings",

    # Badness
    "home_win_badness",
    "away_win_badness",
    "home_point_diff_badness",
    "away_point_diff_badness",
    "home_badness",
    "away_badness",
    "team_badness",

    # Scoring
    "total_points",
    "scoring_mean",
    "scoring_std",
    "ideal_scoring",
    "scoring_badness",
    "actual_margin",

    # Watchability components
    "team_quality",
    "competitiveness",
    "uncompetitiveness",
    "scoring_entertainment",

    "team_quality_weight",
    "competitiveness_weight",
    "scoring_weight",
    "uncompetitiveness_weight",
    "team_weight",
]

MODEL_FEATURES = [
    "month",
    "day",
    "year",
    "season_type",
    "is_postseason",
    "home_id",
    "away_id",


    "home_win_pct",
    "away_win_pct",
    "home_point_diff",
    "away_point_diff",
    "home_recent_win_pct",
    "away_recent_win_pct",
    "home_recent_point_diff",
    "away_recent_point_diff",

    # Season records
    *get_record_features(),
]

PREDICTION_FEATURES = [
    column
    for column in GAME_FEATURES
    if column not in [
        "live_slop",
        "live_watchability",
    ]
]


def normalize_season(date, season_start_month):
    year = date.year

    if date.month < season_start_month:
        year -= 1

    return year + 1


