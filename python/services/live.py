import numpy as np
import pandas as pd
from pandas.errors import DtypeWarning
import warnings
import re

from config.sports import SPORT_CONFIG
from services.games import (
    get_game_status,
    get_game_phase,
    fetch_schedule,
)

warnings.filterwarnings("ignore", category=DtypeWarning)

from services.cache import (
    make_cache_key,
    get_cached,
    set_cached,
)

def get_cached_schedule(
    league,
    schedule_id,
    fetch_function,
    force_refresh=False,
):
    key = make_cache_key(
        "live-schedule",
        1,
        {
            "league": league,
            "schedule_id": str(schedule_id),
        },
    )

    if not force_refresh:
        cached = get_cached(key)

        if cached is not None:
            return pd.DataFrame(cached)

    games = fetch_function()

    if games is None:
        return pd.DataFrame()

    if not isinstance(games, pd.DataFrame):
        games = pd.DataFrame(games)

    set_cached(
        key,
        games.to_dict(orient="records"),
        ttl=30,
    )

    return games


def get_last_team_games(
    processed,
    home_name,
    away_name,
    game_date,
):

    game_date = pd.Timestamp(game_date).normalize()

    completed = processed[
        (processed["date"] < game_date) &
        (processed["actual_slop"].notna())
    ].copy()

    home_games = completed[
        (completed["home_name"] == home_name) |
        (completed["away_name"] == home_name)
    ].sort_values(
        "date",
        ascending=False
    )

    away_games = completed[
        (completed["home_name"] == away_name) |
        (completed["away_name"] == away_name)
    ].sort_values(
        "date",
        ascending=False
    )

    home_last = (
        home_games.iloc[0]
        if not home_games.empty
        else None
    )

    away_last = (
        away_games.iloc[0]
        if not away_games.empty
        else None
    )

    return home_last, away_last

def get_team_badness(game, team_name):
    if game is None:
        return None

    if game["home_name"] == team_name:
        return game["home_badness"]

    return game["away_badness"]

def get_live_metrics(
    league,
    home_name,
    away_name,
    game_date,
    home_score,
    away_score,
    is_postseason=False,
    playoff_wins=0,
):
    processed = pd.read_csv(
        SPORT_CONFIG[league]["processed_output"]
    )

    processed["date"] = (
        pd.to_datetime(processed["date"])
        .dt.normalize()
    )

    home_last, away_last = get_last_team_games(
        processed=processed,
        home_name=home_name,
        away_name=away_name,
        game_date=game_date,
    )

    home_badness = get_team_badness(
        home_last,
        home_name,
    )

    away_badness = get_team_badness(
        away_last,
        away_name,
    )

    historical = processed[
        processed["actual_slop"].notna()
    ]

    scoring_distribution = (
        historical["total_points"]
        .dropna()
        .to_numpy()
    )

    competitiveness_distribution = (
        historical["actual_margin"]
        .dropna()
        .to_numpy()
    )

    slop_distribution = (
        historical["actual_slop"]
        .dropna()
        .to_numpy()
    )

    watchability_distribution = (
        historical["actual_watchability"]
        .dropna()
        .to_numpy()
    )

    scoring_mean = scoring_distribution.mean()
    scoring_std = scoring_distribution.std()

    return calculate_live_metrics(
        home_score=home_score,
        away_score=away_score,
        home_badness=home_badness,
        away_badness=away_badness,
        scoring_mean=scoring_mean,
        scoring_std=scoring_std,
        competitiveness_distribution=competitiveness_distribution,
        scoring_distribution=scoring_distribution,
        slop_distribution=slop_distribution,
        watchability_distribution=watchability_distribution,
        is_postseason=is_postseason,
        playoff_wins=playoff_wins,
    )

def calculate_live_metrics(
    *,
    home_score,
    away_score,
    home_badness,
    away_badness,
    scoring_mean,
    scoring_std,
    competitiveness_distribution,
    scoring_distribution,
    slop_distribution,
    watchability_distribution,
    is_postseason=False,
    playoff_wins=0,
):
    if home_score is None or away_score is None:
        return {
            "live_slop": None,
            "live_watchability": None,
        }

    home_score = float(home_score)
    away_score = float(away_score)

    # ---------------------------------
    # TEAM BADNESS
    # ---------------------------------

    team_badness = (
        home_badness +
        away_badness
    ) / 2

    team_quality = (
        1 -
        min(home_badness, away_badness)
    )

    # ---------------------------------
    # SCORE
    # ---------------------------------

    total_points = (
        home_score +
        away_score
    )

    actual_margin = abs(
        home_score -
        away_score
    )

    # ---------------------------------
    # SCORING BADNESS
    # ---------------------------------

    scoring_std = max(
        float(scoring_std),
        1e-6
    )

    ideal_scoring = (
        scoring_mean +
        0.25 * scoring_std
    )

    scoring_badness = (
        1 -
        np.exp(
            -(
                total_points -
                ideal_scoring
            ) ** 2
            /
            (
                2 *
                scoring_std ** 2
            )
        )
    )

    # ---------------------------------
    # COMPETITIVENESS
    # ---------------------------------

    competitiveness = (
        np.asarray(
            competitiveness_distribution
        ) >= actual_margin
    ).mean()

    uncompetitiveness = (
        1 -
        competitiveness
    )

    # ---------------------------------
    # SCORING ENTERTAINMENT
    # ---------------------------------

    scoring_entertainment = (
        np.asarray(
            scoring_distribution
        ) < total_points
    ).mean()

    # ---------------------------------
    # WATCHABILITY WEIGHTS
    # ---------------------------------

    team_quality_weight = (
        0.15 +
        0.20 * uncompetitiveness
    )

    remaining_weight = (
        1 -
        team_quality_weight
    )

    competitiveness_weight = (
        remaining_weight *
        (
            0.10 +
            0.50 * team_quality
        )
    )

    scoring_weight = (
        remaining_weight -
        competitiveness_weight
    )

    weight_sum = (
        competitiveness_weight +
        scoring_weight +
        team_quality_weight
    )

    competitiveness_weight /= weight_sum
    scoring_weight /= weight_sum
    team_quality_weight /= weight_sum

    # ---------------------------------
    # WATCHABILITY
    # ---------------------------------

    playoff_boost = (
        0.01 * playoff_wins
        if is_postseason
        else 0
    )

    live_watchability = (
        competitiveness_weight *
        competitiveness
        +
        scoring_weight *
        scoring_entertainment
        +
        team_quality_weight *
        team_quality
        +
        playoff_boost
    )

    live_watchability = float(
        np.clip(
            live_watchability,
            0,
            1
        )
    )

    # ---------------------------------
    # SLOP
    # ---------------------------------

    scoring_weight = (
        0.10 +
        0.15 * team_badness
    )

    uncompetitiveness_weight = (
        0.25 +
        0.10 * team_badness
    )

    team_weight = (
        1 -
        scoring_weight -
        uncompetitiveness_weight
    )

    live_slop = (
        team_weight *
        team_badness
        +
        scoring_weight *
        scoring_badness
        +
        uncompetitiveness_weight *
        uncompetitiveness
    )

    live_slop = float(
        np.clip(
            live_slop,
            0,
            1
        )
    )

    live_slop_percentile = (
        (slop_distribution < live_slop).mean()
        if len(slop_distribution) > 0
        else np.nan
    )

    live_watchability_percentile = (
        (watchability_distribution < live_watchability).mean()
        if len(watchability_distribution) > 0
        else np.nan
    )

    return {
        "live_slop": live_slop_percentile,
        "live_watchability": live_watchability_percentile,
    }

def fetch_schedule_frame(league, start, end):

    schedules = fetch_schedule(
        league,
        start,
        end,
    )

    if not schedules:
        return pd.DataFrame()

    return pd.concat(
        schedules,
        ignore_index=True,
    )


def parse_clock_seconds(value):
    """
    Parse a countdown clock into remaining seconds.

    Supports:
        3:45
        12:00
        0:32
        3:45 - 2nd Quarter
    """
    if value is None:
        return None

    match = re.search(r"(\d{1,2}):(\d{2})", str(value))

    if not match:
        return None

    minutes = int(match.group(1))
    seconds = int(match.group(2))

    if seconds >= 60:
        return None

    return minutes * 60 + seconds


def parse_soccer_elapsed_seconds(value):
    """
    Parse an elapsed soccer clock.

    Supports formats such as:
        32'
        45+2'
        45:00
        90+4'
    """
    if value is None or pd.isna(value):
        return None

    value = str(value).strip()

    # MM:SS format
    match = re.search(
        r"(?<!\d)(\d{1,3}):([0-5]\d)(?!\d)",
        value,
    )

    if match:
        return (
            int(match.group(1)) * 60
            + int(match.group(2))
        )

    # Minute and stoppage-time format
    match = re.search(
        r"(?<!\d)(\d{1,3})(?:\s*\+\s*(\d{1,2}))?\s*['′]?",
        value,
    )

    if not match:
        return None

    minutes = int(match.group(1))
    stoppage = int(match.group(2) or 0)

    return (minutes + stoppage) * 60


def get_phase_remaining(game, league, game_phase, phase_detail):
    """
    Returns remaining seconds in the current period.

    Returns None when the clock cannot be determined reliably.
    """

    sport = SPORT_CONFIG[league]["sport"]

    # Baseball has no fixed-duration period clock.
    if sport == "baseball":
        return None

    # Only calculate during regulation.
    if game_phase != 1:
        return None

    # ---------------------------------
    # SOCCER
    # ---------------------------------

    if sport == "soccer":

        clock_fields = [
            "display_clock",
            "clock",
            "status_type_detail",
            "status_type_short_detail",
            "status_type_alt_detail",
        ]

        for field in clock_fields:
            value = game.get(field)

            if value is None or pd.isna(value):
                continue

            elapsed = parse_soccer_elapsed_seconds(value)

            if elapsed is None:
                continue

            detail = str(phase_detail or "").upper()

            if "1ST HALF" in detail:
                return max(0, (45 * 60) - elapsed)

            if "2ND HALF" in detail:
                return max(0, (90 * 60) - elapsed)

        return None

    # ---------------------------------
    # BASKETBALL / FOOTBALL / HOCKEY
    # ---------------------------------

    clock_fields = [
        "display_clock",
        "clock",
        "status_type_detail",
        "status_type_short_detail",
    ]

    for field in clock_fields:
        value = game.get(field)

        if value is None or pd.isna(value):
            continue

        remaining = parse_clock_seconds(value)

        if remaining is not None:
            return remaining

    # PWHL fallback
    if league == "pwhl":
        return parse_clock_seconds(game.get("game_status"))

    return None


def get_live_score(
    league,
    game_id,
    game_date,
    force_refresh=False,
):
    
    config = SPORT_CONFIG[league]

    game_date = pd.Timestamp(game_date).normalize()

    fetch_start = game_date - pd.Timedelta(days=1)
    fetch_end = game_date + pd.Timedelta(days=1)

    schedule_id = (
        f"{fetch_start.strftime('%Y%m%d')}-"
        f"{fetch_end.strftime('%Y%m%d')}"
    )

    games = get_cached_schedule(
        league,
        schedule_id,
        lambda: fetch_schedule_frame(
            league,
            fetch_start,
            fetch_end,
        ),
        force_refresh=force_refresh,
    )

    if games is None or games.empty:
        return {
            "home_score": None,
            "away_score": None,
            "status": None,
            "game_phase": None,
            "phase_detail": None,
            "phase_remaining": None,
        }

    games["game_id"] = (
        games["game_id"]
        .astype(str)
        .str.strip()
    )

    game = games[
        games["game_id"] == str(game_id)
    ]

    if game.empty:
        return {
            "home_score": None,
            "away_score": None,
            "status": None,
            "game_phase": None,
            "phase_detail": None,
            "phase_remaining": None,
        }

    game = game.iloc[0]

    status = get_game_status(game, league)

    game_phase, phase_detail = get_game_phase(
        game,
        league,
    )

    print(
        f"LIVE CLOCK DEBUG [{league}]:",
        {
            "clock": game.get("clock"),
            "display_clock": game.get("display_clock"),
            "game_status": game.get("game_status"),
            "status_type_detail": game.get("status_type_detail"),
            "status_type_short_detail": game.get("status_type_short_detail"),
            "status_type_alt_detail": game.get("status_type_alt_detail"),
            "status_detail": game.get("status_detail"),
            "period": game.get("period"),
            "status_period": game.get("status_period"),
        }
    )

    phase_remaining = get_phase_remaining(
        game=game,
        league=league,
        game_phase=game_phase,
        phase_detail=phase_detail,
    )

    home_score = game.get("home_score")
    away_score = game.get("away_score")

    if pd.isna(home_score):
        home_score = None
    else:
        home_score = float(home_score)

    if pd.isna(away_score):
        away_score = None
    else:
        away_score = float(away_score)

    return {
        "home_score": home_score,
        "away_score": away_score,
        "status": status,
        "game_phase": game_phase,
        "phase_detail": phase_detail,
        "phase_remaining": phase_remaining,
    }