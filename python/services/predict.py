import time
import joblib
import pandas as pd
from pandas.errors import DtypeWarning
import numpy as np
import warnings
from pathlib import Path
import queue
import itertools
from concurrent.futures import ThreadPoolExecutor, as_completed, Future
import asyncio

from config.sports import SPORT_CONFIG
from services.games import get_games
from services.data_cache import get_processed_data
from services.refresh import is_team_refresh_cancelled


warnings.filterwarnings("ignore", category=DtypeWarning)


# ---------------------------------
# PRIORITY PREDICTION SCHEDULER
# ---------------------------------

PREDICTION_QUEUE = queue.PriorityQueue()
PREDICTION_SEQUENCE = itertools.count()
PREDICTION_GATE = asyncio.Condition()
ACTIVE_TEAM_PREDICTIONS = 0
GAMES_WAITING = 0
GAMES_RUNNING = False

# ---------------------------------
# PREDICTION PRIORITY GATE
# ---------------------------------

# Prevent overlapping requests from predicting same league
# using same dataset/model generation simultaneously
LEAGUE_PREDICTION_LOCKS = {}
LEAGUE_PREDICTION_LOCKS_GUARD = asyncio.Lock()


async def get_league_prediction_lock(key):
    async with LEAGUE_PREDICTION_LOCKS_GUARD:
        if key not in LEAGUE_PREDICTION_LOCKS:
            LEAGUE_PREDICTION_LOCKS[key] = asyncio.Lock()

        return LEAGUE_PREDICTION_LOCKS[key]


def predict(
    start_date=None,
    days_ahead=100,
    league="mlb",
    model_version=None,
    processed_path=None,
    cancel_check=None,
):

    def check_cancelled():
        if cancel_check and cancel_check():
            raise InterruptedError("Prediction cancelled")

    start_time = time.perf_counter()

    # Default to today
    if start_date is None:
        start_date = pd.Timestamp.now("UTC")
    else:
        start_date = pd.Timestamp(start_date)

        if start_date.tzinfo is None:
            start_date = start_date.tz_localize("UTC")
        else:
            start_date = start_date.tz_convert("UTC")

    start_date = start_date.normalize() - pd.Timedelta(days=1)

    # ---------------------------------
    # GET GAMES IN DATE RANGE
    # ---------------------------------

    games = get_games(
        start_date=start_date,
        days_ahead=days_ahead,
        league=league,
        processed_path=processed_path,
    )

    check_cancelled()

    # Return if no games
    if games.empty:
        return games

    # ---------------------------------
    # LOAD PROCESSED DATA
    # ---------------------------------

    if processed_path is None:
        processed_path = SPORT_CONFIG[league]["processed_output"]

    processed = get_processed_data(processed_path)

    check_cancelled()

    processed["game_id"] = (
        processed["game_id"]
        .astype(str)
        .str.strip()
    )

    games["game_id"] = (
        games["game_id"]
        .astype(str)
        .str.strip()
    )

    games["slop_percentile"] = np.nan
    games["watchability_percentile"] = np.nan
    games["predicted_slop"] = np.nan
    games["predicted_watchability"] = np.nan

    # ---------------------------------
    # IDENTIFY PROCESSED GAMES
    # ---------------------------------

    processed_ids = set(
        processed["game_id"]
    )

    is_processed = games["game_id"].isin(
        processed_ids
    )

    is_missing = ~is_processed

    # ---------------------------------
    # GET STORED VALUES
    # ---------------------------------

    processed_values = processed[
        [
            "game_id",
            "actual_slop",
            "actual_watchability",
            "slop_percentile",
            "watchability_percentile",
        ]
    ].copy()

    processed_values = processed_values.drop_duplicates(
        subset="game_id",
        keep="last"
    )

    processed_values = processed_values.set_index(
        "game_id"
    )

    # Only fill values from processed data
    for column in [
        "actual_slop",
        "actual_watchability",
        "slop_percentile",
        "watchability_percentile",
    ]:

        if column not in games.columns:
            games[column] = np.nan

        if is_processed.any():
            values = (
                games.loc[is_processed, "game_id"]
                .map(processed_values[column])
            )

            games[column] = games[column].astype("float64")

            games.loc[is_processed, column] = pd.to_numeric(
                values,
                errors="coerce"
            )

    # ---------------------------------
    # PREDICT MISSING GAMES
    # ---------------------------------

    if is_missing.any():

        # ---------------------------------
        # LOAD MODEL ARTIFACT
        # ---------------------------------

        models_dir = Path("models")

        if model_version is None:
            artifact_paths = [
                models_dir / f"{league}_current.pkl",
            ]
        else:
            artifact_paths = [
                models_dir / f"{league}_candidate.pkl",
                models_dir / f"{league}_current.pkl",
                models_dir / f"{league}_previous.pkl",
            ]

        artifact = None

        for artifact_path in artifact_paths:

            if not artifact_path.exists():
                continue

            candidate_artifact = joblib.load(artifact_path)

            if (
                model_version is None
                or candidate_artifact["version"] == str(model_version)
            ):
                artifact = candidate_artifact
                break

        if artifact is None:
            raise FileNotFoundError(
                f"No model artifact found for "
                f"{league} version {model_version}"
            )
        
        check_cancelled()

        model = artifact["model"]
        prediction_distribution = artifact["distribution"]

        # ---------------------------------
        # GET MODEL FEATURES
        # ---------------------------------

        model_features = list(model.feature_names_in_)

        # Check that all required columns exist
        missing_columns = [
            column
            for column in model_features
            if column not in games.columns
        ]

        if missing_columns:
            raise ValueError(
                f"{league.upper()} is missing required model columns: "
                f"{missing_columns}"
            )

        print(
            f"{league.upper()} model version: {artifact['version']}",
            flush=True,
        )

        # ---------------------------------
        # VALIDATE GAMES
        # ---------------------------------

        valid = (
            games.loc[is_missing, model_features]
            .notna()
            .all(axis=1)
        )

        missing_indices = games.loc[is_missing].index
        valid_indices = missing_indices[valid]

        # ---------------------------------
        # PREDICTIONS
        # ---------------------------------

        if len(valid_indices) > 0:

            prediction_batches = []

            batch_size = 8

            for start in range(0, len(valid_indices), batch_size):

                check_cancelled()

                batch_indices = valid_indices[start:start + batch_size]

                batch_predictions = model.predict(
                    games.loc[batch_indices, model_features]
                )

                prediction_batches.append(batch_predictions)

            check_cancelled()

            predictions = np.concatenate(
                prediction_batches,
                axis=0,
            )

            games.loc[
                valid_indices,
                "predicted_slop"
            ] = predictions[:, 0]

            games.loc[
                valid_indices,
                "predicted_watchability"
            ] = predictions[:, 1]

            historical_predicted_slop = np.asarray(
                prediction_distribution["slop"]
            )

            historical_predicted_watchability = np.asarray(
                prediction_distribution["watchability"]
            )

            predicted_slop = games.loc[
                valid_indices,
                "predicted_slop"
            ].to_numpy()

            predicted_watchability = games.loc[
                valid_indices,
                "predicted_watchability"
            ].to_numpy()

            if len(historical_predicted_slop) > 0:
                games.loc[
                    valid_indices,
                    "slop_percentile"
                ] = (
                    historical_predicted_slop[None, :] < predicted_slop[:, None]
                ).mean(axis=1)

            if len(historical_predicted_watchability) > 0:
                games.loc[
                    valid_indices,
                    "watchability_percentile"
                ] = (
                    historical_predicted_watchability[None, :] < predicted_watchability[:, None]
                ).mean(axis=1)
            
    # ---------------------------------
    # SORT BY SLOP
    # ---------------------------------

    games = games.sort_values(
        "slop_percentile", 
        ascending=False
    )

    elapsed = time.perf_counter() - start_time

    return games


def prediction_worker():
    while True:
        priority, sequence, future, kwargs = (
            PREDICTION_QUEUE.get()
        )

        try:
            if future.set_running_or_notify_cancel():

                print(
                    f"[PREDICTION QUEUE] STARTING | "
                    f"Priority: {priority} | "
                    f"Sequence: {sequence} | "
                    f"League: {kwargs.get('league')}",
                    flush=True,
                )

                try:
                    cancel_check = kwargs.get("cancel_check")

                    if cancel_check and cancel_check():
                        raise InterruptedError("Team refresh cancelled")

                    start_time = time.perf_counter()

                    print(
                        f"[PREDICTION QUEUE] EXECUTING | "
                        f"Priority: {priority} | "
                        f"Sequence: {sequence}",
                        flush=True,
                    )

                    result = predict(**kwargs)

                    elapsed = time.perf_counter() - start_time

                    print(
                        f"[PREDICTION QUEUE] FINISHED | "
                        f"Priority: {priority} | "
                        f"Sequence: {sequence} | "
                        f"Time: {elapsed:.2f}s",
                        flush=True,
                    )

                    future.set_result(result)
                except Exception as exc:
                    future.set_exception(exc)

        finally:
            PREDICTION_QUEUE.task_done()


def submit_prediction(priority, **kwargs):

    future = Future()

    PREDICTION_QUEUE.put((
        priority,
        next(PREDICTION_SEQUENCE),
        future,
        kwargs,
    ))

    return future


async def run_prediction(priority, **kwargs):

    print(
        f"[PREDICTION SUBMITTED] Priority: {priority} | "
        f"League: {kwargs.get('league')}",
        flush=True,
    )

    cancel_check = kwargs.get("cancel_check")

    future = submit_prediction(
        priority,
        **kwargs,
    )

    wrapped_future = asyncio.wrap_future(future)

    # Consume a possible exception if the request stops waiting
    # while an already-running worker finishes.
    def consume_exception(done_future):
        if not done_future.cancelled():
            done_future.exception()

    wrapped_future.add_done_callback(consume_exception)

    while True:

        if cancel_check and cancel_check():

            # If the job hasn't started, this removes its ability
            # to execute when a worker eventually reaches it.
            future.cancel()

            raise InterruptedError("Team refresh cancelled")

        try:
            return await asyncio.wait_for(
                asyncio.shield(wrapped_future),
                timeout=0.1,
            )

        except asyncio.TimeoutError:
            continue


def run_prediction_sync(priority, **kwargs):

    future = submit_prediction(
        priority,
        **kwargs,
    )

    return future.result()


async def acquire_team_prediction(generation):
    global ACTIVE_TEAM_PREDICTIONS

    while not is_team_refresh_cancelled(generation):

        async with PREDICTION_GATE:
            try:
                await asyncio.wait_for(
                    PREDICTION_GATE.wait_for(
                        lambda: (
                            GAMES_WAITING == 0
                            and not GAMES_RUNNING
                        )
                    ),
                    timeout=0.1,
                )

            except asyncio.TimeoutError:
                continue

            if is_team_refresh_cancelled(generation):
                raise InterruptedError("Team refresh cancelled")

            ACTIVE_TEAM_PREDICTIONS += 1

            print(
                f"[PRIORITY] TEAM ACQUIRED GATE | "
                f"Active teams: {ACTIVE_TEAM_PREDICTIONS}",
                flush=True,
            )

            return

    raise InterruptedError("Team refresh cancelled")


async def release_team_prediction():

    global ACTIVE_TEAM_PREDICTIONS

    async with PREDICTION_GATE:
        ACTIVE_TEAM_PREDICTIONS -= 1
        PREDICTION_GATE.notify_all()




if __name__ == "__main__":
    predictions = predict()