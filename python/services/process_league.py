from pathlib import Path
import os
import uuid
import warnings
import pandas as pd

from services.slop import get_slop
from config.sports import SPORT_CONFIG
from pandas.errors import DtypeWarning

warnings.filterwarnings("ignore", category=DtypeWarning)


def process_league(league, raw_path=None, output_path=None):
    config = SPORT_CONFIG[league]

    raw_path = Path(raw_path or config["output"])
    output_path = Path(output_path or config["processed_output"])

    if raw_path.resolve() == output_path.resolve():
        raise ValueError("Raw and processed dataset paths cannot be the same")

    # Read and process the specified raw dataset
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

    # Remove duplicate games
    games["game_id"] = (
        games["game_id"]
        .astype(str)
        .str.strip()
    )

    if games["game_id"].isna().any() or games["game_id"].eq("").any():
        raise RuntimeError(
            f"{league.upper()}: processed data contains invalid game IDs"
        )

    games = games.drop_duplicates(
        subset="game_id",
        keep="last"
    ).reset_index(drop=True)

    if games.empty:
        raise RuntimeError(
            f"{league.upper()}: no games remain after deduplication"
        )

    # ---------------------------------
    # ATOMICALLY REPLACE PROCESSED DATA
    # ---------------------------------
    
    output_path.parent.mkdir(parents=True, exist_ok=True)

    temp_path = output_path.with_name(
        f"{output_path.stem}_{uuid.uuid4().hex}.tmp"
    )

    try:
        games.to_csv(temp_path, index=False)

        # Verify temporary output before replacing existing dataset
        if not temp_path.exists() or temp_path.stat().st_size == 0:
            raise RuntimeError(
                f"{league.upper()}: temporary processed CSV is empty"
            )

        os.replace(temp_path, output_path)

    finally:
        if temp_path.exists():
            temp_path.unlink()

    print(
        f"Processed {league.upper()}: {len(games)} games",
        flush=True,
    )


if __name__ == "__main__":
    for league in SPORT_CONFIG:
        process_league(league)
