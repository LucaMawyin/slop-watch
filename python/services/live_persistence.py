
from pathlib import Path
import os
import re
import shutil
import uuid

import pandas as pd

from config.sports import SPORT_CONFIG, encode_game_status
from services.dataset import get_dataset_paths
from services.process_league import process_league
from services.data_cache import clear_processed_cache


def normalize_game_id(value):
    if pd.isna(value):
        return ""

    return re.sub(
        r"\.0$",
        "",
        str(value).strip(),
    )


def persist_completed_game(
    league,
    game_id,
    home_score,
    away_score,
    game_data=None,
    game_phase=None,
    phase_detail=None,
    slot="primary",
):

    if league not in SPORT_CONFIG:
        raise ValueError(f"Unknown league: {league}")

    if home_score is None or away_score is None:
        raise ValueError("Both final scores are required")

    home_score = pd.to_numeric(home_score, errors="raise")
    away_score = pd.to_numeric(away_score, errors="raise")

    raw_path, processed_path = get_dataset_paths(
        league,
        slot,
    )

    if not raw_path.exists():
        raise FileNotFoundError(raw_path)

    if not processed_path.exists():
        raise FileNotFoundError(processed_path)

    token = uuid.uuid4().hex

    raw_temp = raw_path.with_name(
        f"{raw_path.stem}_{token}.tmp{raw_path.suffix}"
    )

    processed_temp = processed_path.with_name(
        f"{processed_path.stem}_{token}.tmp{processed_path.suffix}"
    )

    raw_backup = raw_path.with_name(
        f"{raw_path.stem}_{token}.bak{raw_path.suffix}"
    )

    processed_backup = processed_path.with_name(
        f"{processed_path.stem}_{token}.bak{processed_path.suffix}"
    )

    raw_replaced = False
    processed_replaced = False

    try:
        # ---------------------------------
        # READ RAW DATA
        # ---------------------------------

        raw = pd.read_csv(
            raw_path,
            dtype={"game_id": str},
        )

        if "phase_detail" in raw.columns:
            raw["phase_detail"] = raw["phase_detail"].astype("object")

        if "game_id" not in raw.columns:
            raise RuntimeError("Raw dataset has no game_id column")

        raw_ids = raw["game_id"].apply(normalize_game_id)
        game_id_normalized = normalize_game_id(game_id)

        matches = raw_ids == game_id_normalized

        if not matches.any():

            # Game doesnt exist so insert it
            if not isinstance(game_data, dict) or not game_data:
                raise ValueError(
                    f"Cannot insert game {game_id}: missing game metadata"
                )

            new_game = pd.DataFrame([game_data])

            # Preserve existing raw CSV columns
            new_game = new_game.reindex(columns=raw.columns)

            # Normalize date to format expected by process_league
            if "date" in new_game.columns and pd.notna(new_game.at[0, "date"]):
                parsed_date = pd.to_datetime(
                    new_game.at[0, "date"],
                    utc=True,
                    errors="raise",
                )

                new_game.at[0, "date"] = parsed_date.strftime(
                    "%Y-%m-%d %H:%M:%S%z"
                )

            new_game["game_id"] = game_id_normalized
            new_game["home_score"] = home_score
            new_game["away_score"] = away_score

            raw = pd.concat(
                [raw, new_game],
                ignore_index=True,
            )

        # Recalculate matches after inserting
        raw_ids = raw["game_id"].apply(normalize_game_id)
        matches = raw_ids == game_id_normalized

        if not matches.any():
            raise RuntimeError(
                f"Game {game_id} missing after insertion"
            )

        # ---------------------------------
        # UPDATE FINAL SCORES
        # ---------------------------------

        raw.loc[matches, "home_score"] = home_score
        raw.loc[matches, "away_score"] = away_score

        raw["status"] = raw.get(
            "status",
            pd.Series(-1, index=raw.index),
        )

        raw.loc[matches, "status"] = encode_game_status("FINAL")

        # Update provider specific completion fields
        if league == "pwhl":
            raw["game_status"] = raw.get(
                "game_status",
                pd.Series("", index=raw.index),
            )
            raw.loc[matches, "game_status"] = "FINAL"

        elif league == "mlb":
            raw["status_type_completed"] = raw.get(
                "status_type_completed",
                pd.Series(False, index=raw.index),
            )
            raw["status_type_description"] = raw.get(
                "status_type_description",
                pd.Series("", index=raw.index),
            )

            raw.loc[matches, "status_type_completed"] = True
            raw.loc[matches, "status_type_description"] = "Final"

        elif "league" not in SPORT_CONFIG[league]:
            raw["status_type_name"] = raw.get(
                "status_type_name",
                pd.Series("", index=raw.index),
            )
            raw.loc[matches, "status_type_name"] = "STATUS_FINAL"

        if game_phase is not None:
            if "game_phase" not in raw.columns:
                raw["game_phase"] = -1

            raw.loc[matches, "game_phase"] = game_phase

        if phase_detail is not None:
            if "phase_detail" not in raw.columns:
                raw["phase_detail"] = pd.Series(
                    None,
                    index=raw.index,
                    dtype="object",
                )

            raw["phase_detail"] = raw["phase_detail"].astype("object")
            raw.loc[matches, "phase_detail"] = phase_detail

        # ---------------------------------
        # WRITE TEMPORARY RAW CSV
        # ---------------------------------

        raw.to_csv(raw_temp, index=False)

        if not raw_temp.exists() or raw_temp.stat().st_size == 0:
            raise RuntimeError("Temporary raw CSV is empty")

        # ---------------------------------
        # REBUILD PROCESSED CSV
        # ---------------------------------

        process_league(
            league,
            raw_path=raw_temp,
            output_path=processed_temp,
        )

        if (
            not processed_temp.exists()
            or processed_temp.stat().st_size == 0
        ):
            raise RuntimeError("Temporary processed CSV is empty")

        rebuilt = pd.read_csv(
            processed_temp,
            dtype={"game_id": str},
        )

        if rebuilt.empty:
            raise RuntimeError("Rebuilt processed CSV is empty")

        if "game_id" not in rebuilt.columns:
            raise RuntimeError("Processed CSV has no game_id column")

        rebuilt_ids = rebuilt["game_id"].apply(normalize_game_id)

        completed = rebuilt[
            rebuilt_ids == normalize_game_id(game_id)
        ]

        if completed.empty:
            raise RuntimeError(
                f"Game {game_id} missing from rebuilt processed CSV"
            )

        completed = completed.iloc[-1]

        if (
            pd.isna(completed["home_score"])
            or pd.isna(completed["away_score"])
        ):
            raise RuntimeError(
                f"Game {game_id} has missing scores after processing"
            )

        # ---------------------------------
        # BACK UP EXISTING FILES
        # ---------------------------------

        shutil.copy2(raw_path, raw_backup)
        shutil.copy2(processed_path, processed_backup)

        # ---------------------------------
        # REPLACE BOTH DATASETS
        # ---------------------------------

        os.replace(raw_temp, raw_path)
        raw_replaced = True

        os.replace(processed_temp, processed_path)
        processed_replaced = True

        clear_processed_cache(processed_path)

        # ---------------------------------
        # RETURN CALCULATED METRICS
        # ---------------------------------

        def optional_float(column):
            if column not in completed.index:
                return None

            value = completed[column]

            return (
                float(value)
                if pd.notna(value)
                else None
            )

        return {
            "home_score": int(home_score)
                if float(home_score).is_integer()
                else float(home_score),

            "away_score": int(away_score)
                if float(away_score).is_integer()
                else float(away_score),

            "game_phase": (
                int(completed["game_phase"])
                if "game_phase" in completed.index
                and pd.notna(completed["game_phase"])
                else None
            ),

            "phase_detail": (
                completed["phase_detail"]
                if "phase_detail" in completed.index
                and pd.notna(completed["phase_detail"])
                else None
            ),

            "actual_slop": optional_float("actual_slop"),
            "actual_watchability": optional_float(
                "actual_watchability"
            ),
            "slop_percentile": optional_float(
                "slop_percentile"
            ),
            "watchability_percentile": optional_float(
                "watchability_percentile"
            ),
        }

    except Exception:

        # Restore the original files if either replacement failed.
        if processed_replaced and processed_backup.exists():
            os.replace(processed_backup, processed_path)

        if raw_replaced and raw_backup.exists():
            os.replace(raw_backup, raw_path)

        raise

    finally:
        for path in (
            raw_temp,
            processed_temp,
            raw_backup,
            processed_backup,
        ):
            if path.exists():
                path.unlink()

def persist_completed_games_batch(
    league,
    games,
    slot="primary",
):

    if league not in SPORT_CONFIG:
        raise ValueError(f"Unknown league: {league}")

    if not games:
        return {}

    raw_path, processed_path = get_dataset_paths(
        league,
        slot,
    )

    if not raw_path.exists():
        raise FileNotFoundError(raw_path)

    if not processed_path.exists():
        raise FileNotFoundError(processed_path)

    token = uuid.uuid4().hex

    raw_temp = raw_path.with_name(
        f"{raw_path.stem}_{token}.tmp{raw_path.suffix}"
    )

    processed_temp = processed_path.with_name(
        f"{processed_path.stem}_{token}.tmp{processed_path.suffix}"
    )

    raw_backup = raw_path.with_name(
        f"{raw_path.stem}_{token}.bak{raw_path.suffix}"
    )

    processed_backup = processed_path.with_name(
        f"{processed_path.stem}_{token}.bak{processed_path.suffix}"
    )

    raw_replaced = False
    processed_replaced = False

    try:
        raw = pd.read_csv(
            raw_path,
            dtype={"game_id": str},
        )

        if "phase_detail" in raw.columns:
            raw["phase_detail"] = raw["phase_detail"].astype("object")

        if "game_id" not in raw.columns:
            raise RuntimeError("Raw dataset has no game_id column")

        raw_ids = raw["game_id"].apply(normalize_game_id)

        # Normalize incoming IDs and reject duplicates.
        normalized_games = {}

        for game in games:
            game_id = normalize_game_id(game["game_id"])

            if not game_id:
                raise ValueError("Invalid game ID")

            if game_id in normalized_games:
                raise ValueError(
                    f"Duplicate recovery entry for game {game_id}"
                )

            if (
                game.get("home_score") is None
                or game.get("away_score") is None
            ):
                raise ValueError(
                    f"Missing scores for game {game_id}"
                )

            normalized_games[game_id] = game

        # ---------------------------------
        # INSERT MISSING GAMES
        # ---------------------------------

        missing_rows = []

        for game_id, game in normalized_games.items():

            matches = raw_ids == game_id

            if matches.any():
                continue

            # Prefer explicitly supplied metadata
            # Fall back to the dictionary itself
            game_data = game.get("game_data")

            if not isinstance(game_data, dict):
                game_data = game

            required_metadata = [
                "date",
                "home_name",
                "away_name",
                "home_id",
                "away_id",
            ]

            missing_metadata = [
                column
                for column in required_metadata
                if column not in game_data
                or pd.isna(game_data[column])
            ]

            if missing_metadata:
                raise ValueError(
                    f"Cannot insert game {game_id} into "
                    f"{league} raw dataset. Missing metadata: "
                    f"{missing_metadata}"
                )

            new_game = {
                column: game_data.get(column, pd.NA)
                for column in raw.columns
            }

            new_game["game_id"] = game_id

            parsed_date = pd.to_datetime(
                game_data["date"],
                utc=True,
                errors="raise",
            )

            new_game["date"] = parsed_date.strftime(
                "%Y-%m-%d %H:%M:%S%z"
            )

            missing_rows.append(new_game)

        if missing_rows:

            raw = pd.concat(
                [
                    raw,
                    pd.DataFrame(missing_rows),
                ],
                ignore_index=True,
            )

            print(
                f"[BATCH PERSIST]\n"
                f"  League: {league.upper()}\n"
                f"  Missing games inserted: {len(missing_rows)}\n"
                f"  Games: {[row['game_id'] for row in missing_rows]}\n"
                f"\n{'-' * 65}\n",
                flush=True,
            )

        # Recalculate IDs after insertion
        raw_ids = raw["game_id"].apply(normalize_game_id)

        # ---------------------------------
        # UPDATE RAW DATA
        # ---------------------------------

        raw["status"] = raw.get(
            "status",
            pd.Series(-1, index=raw.index),
        )

        for game_id, game in normalized_games.items():

            matches = raw_ids == game_id

            if not matches.any():
                raise ValueError(
                    f"Game {game_id} missing after insertion"
                )

            raw.loc[matches, "home_score"] = pd.to_numeric(
                game["home_score"],
                errors="raise",
            )

            raw.loc[matches, "away_score"] = pd.to_numeric(
                game["away_score"],
                errors="raise",
            )

            raw.loc[matches, "status"] = encode_game_status("FINAL")

            if game.get("game_phase") is not None:
                if "game_phase" not in raw.columns:
                    raw["game_phase"] = -1

                raw.loc[matches, "game_phase"] = game["game_phase"]

            if game.get("phase_detail") is not None:
                if "phase_detail" not in raw.columns:
                    raw["phase_detail"] = pd.Series(
                        None,
                        index=raw.index,
                        dtype="object",
                    )

                raw["phase_detail"] = raw["phase_detail"].astype("object")
                raw.loc[matches, "phase_detail"] = game["phase_detail"]

            if league == "pwhl":
                raw["game_status"] = raw.get(
                    "game_status",
                    pd.Series("", index=raw.index),
                )
                raw.loc[matches, "game_status"] = "FINAL"

            elif league == "mlb":
                raw["status_type_completed"] = raw.get(
                    "status_type_completed",
                    pd.Series(False, index=raw.index),
                )

                raw["status_type_description"] = raw.get(
                    "status_type_description",
                    pd.Series("", index=raw.index),
                )

                raw.loc[matches, "status_type_completed"] = True
                raw.loc[matches, "status_type_description"] = "Final"

            elif "league" not in SPORT_CONFIG[league]:
                raw["status_type_name"] = raw.get(
                    "status_type_name",
                    pd.Series("", index=raw.index),
                )

                raw.loc[matches, "status_type_name"] = "STATUS_FINAL"

        # ---------------------------------
        # WRITE TEMPORARY RAW CSV
        # ---------------------------------

        raw.to_csv(raw_temp, index=False)

        if not raw_temp.exists() or raw_temp.stat().st_size == 0:
            raise RuntimeError("Temporary raw CSV is empty")

        # ---------------------------------
        # REBUILD PROCESSED CSV ONCE
        # ---------------------------------

        process_league(
            league,
            raw_path=raw_temp,
            output_path=processed_temp,
        )

        if (
            not processed_temp.exists()
            or processed_temp.stat().st_size == 0
        ):
            raise RuntimeError("Temporary processed CSV is empty")

        rebuilt = pd.read_csv(
            processed_temp,
            dtype={"game_id": str},
        )

        if rebuilt.empty or "game_id" not in rebuilt.columns:
            raise RuntimeError("Invalid rebuilt processed CSV")

        rebuilt_ids = rebuilt["game_id"].apply(normalize_game_id)


        # Validate every recovered game and retain its processed row.
        completed_rows = {}

        for game_id in normalized_games:

            completed = rebuilt[
                rebuilt_ids == game_id
            ]

            if completed.empty:
                raise RuntimeError(
                    f"Game {game_id} missing after processing"
                )

            completed = completed.iloc[-1]

            if (
                pd.isna(completed["home_score"])
                or pd.isna(completed["away_score"])
            ):
                raise RuntimeError(
                    f"Game {game_id} has missing scores after processing"
                )

            completed_rows[game_id] = completed

        # ---------------------------------
        # BACK UP ORIGINAL FILES
        # ---------------------------------

        shutil.copy2(raw_path, raw_backup)
        shutil.copy2(processed_path, processed_backup)

        # ---------------------------------
        # REPLACE BOTH FILES
        # ---------------------------------

        os.replace(raw_temp, raw_path)
        raw_replaced = True

        os.replace(processed_temp, processed_path)
        processed_replaced = True

        clear_processed_cache(processed_path)

        def optional_float(row, column):
            if column not in row.index:
                return None

            value = row[column]

            return float(value) if pd.notna(value) else None


        def optional_int(row, column):
            if column not in row.index:
                return None

            value = row[column]

            return int(value) if pd.notna(value) else None


        return {
            game_id: {
                "home_score": (
                    int(row["home_score"])
                    if float(row["home_score"]).is_integer()
                    else float(row["home_score"])
                ),
                "away_score": (
                    int(row["away_score"])
                    if float(row["away_score"]).is_integer()
                    else float(row["away_score"])
                ),
                "game_phase": optional_int(row, "game_phase"),
                "phase_detail": (
                    row["phase_detail"]
                    if "phase_detail" in row.index
                    and pd.notna(row["phase_detail"])
                    else None
                ),
                "actual_slop": optional_float(row, "actual_slop"),
                "actual_watchability": optional_float(
                    row, "actual_watchability"
                ),
                "slop_percentile": optional_float(
                    row, "slop_percentile"
                ),
                "watchability_percentile": optional_float(
                    row, "watchability_percentile"
                ),
            }
            for game_id, row in completed_rows.items()
        }

    except Exception:

        if processed_replaced and processed_backup.exists():
            os.replace(processed_backup, processed_path)

        if raw_replaced and raw_backup.exists():
            os.replace(raw_backup, raw_path)

        raise

    finally:
        for path in (
            raw_temp,
            processed_temp,
            raw_backup,
            processed_backup,
        ):
            if path.exists():
                path.unlink()