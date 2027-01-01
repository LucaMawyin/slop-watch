import pandas as pd
import re

from config.sports import SPORT_CONFIG
from services.dataset import get_dataset_paths
from services.data_cache import (
    get_processed_data
)

def validate_games_against_processed(all_games, slot="primary"):

    print(
        f"[VALIDATION] STARTING\n"
        f"  Slot: {slot}\n"
        f"  Games received: {len(all_games)}\n"
        f"\n{'-' * 65}\n",
        flush=True,
    )

    errors = []
    total_checked = 0
    total_missing = 0
    total_date_mismatches = 0
    total_team_mismatches = 0

    for league in SPORT_CONFIG:

        all_league_games = [
            game for game in all_games
            if game.get("league") == league
        ]

        league_games = [
            game for game in all_league_games
            if game.get("actual_slop") is not None
        ]

        skipped = len(all_league_games) - len(league_games)

        print(
            f"[VALIDATION] {league.upper()}\n"
            f"  Total games: {len(all_league_games)}\n"
            f"  Completed: {len(league_games)}\n"
            f"  Skipped (not completed): {skipped}\n"
            f"\n{'-' * 65}\n",
            flush=True,
        )

        if not league_games:
            continue

        try:
            _, processed_path = get_dataset_paths(league, slot)

            print(
                f"[VALIDATION] {league.upper()}\n"
                f"  Loading: {processed_path}\n"
                f"\n{'-' * 65}\n",
                flush=True,
            )

            processed = get_processed_data(
                processed_path,
                dtype={"game_id": str},
            ).copy()

            processed["game_id"] = (
                processed["game_id"]
                .str.replace(r"\.0$", "", regex=True)
            )

            processed["date"] = pd.to_datetime(
                processed["date"],
                utc=True,
                errors="coerce",
            )

            processed = processed.drop_duplicates(
                subset=["game_id"],
                keep="last",
            )

            processed_lookup = processed.set_index("game_id")

            missing = 0
            date_mismatches = 0
            team_mismatches = 0
            checked = 0

            for game in league_games:

                game_id = str(game.get("game_id"))
                game_id = re.sub(r"\.0$", "", game_id)

                if game_id not in processed_lookup.index:

                    missing += 1
                    errors.append(
                        f"{league.upper()} | Game {game_id} "
                        f"missing from processed CSV"
                    )

                    continue

                csv_game = processed_lookup.loc[game_id]

                checked += 1
                total_checked += 1

                # Compare dates
                prediction_date = pd.to_datetime(
                    game.get("date"),
                    utc=True,
                    errors="coerce",
                )

                csv_date = csv_game["date"]

                if (
                    pd.isna(prediction_date)
                    or pd.isna(csv_date)
                    or prediction_date != csv_date
                ):
                    date_mismatches += 1

                    delta = (
                        prediction_date - csv_date
                        if pd.notna(prediction_date) and pd.notna(csv_date)
                        else None
                    )

                    errors.append(
                        f"{league.upper()} | Game {game_id} "
                        f"DATE MISMATCH | "
                        f"Prediction: {prediction_date.isoformat() if pd.notna(prediction_date) else 'NaT'} | "
                        f"CSV: {csv_date.isoformat() if pd.notna(csv_date) else 'NaT'} | "
                        f"Difference: {delta}"
                    )

                # Compare team names
                for side in ("home", "away"):

                    predicted_team = game.get(f"{side}_name")
                    csv_team = csv_game.get(f"{side}_name")

                    predicted_normalized = (
                        str(predicted_team).strip().casefold()
                        if predicted_team is not None else None
                    )

                    csv_normalized = (
                        str(csv_team).strip().casefold()
                        if csv_team is not None else None
                    )

                    if predicted_normalized != csv_normalized:

                        team_mismatches += 1

                        errors.append(
                            f"{league.upper()} | Game {game_id} "
                            f"{side.upper()} TEAM MISMATCH | "
                            f"Prediction: {predicted_team} | "
                            f"CSV: {csv_team}"
                        )

            total_missing += missing
            total_date_mismatches += date_mismatches
            total_team_mismatches += team_mismatches

            print(
                f"[VALIDATION] {league.upper()} COMPLETE\n"
                f"  Received: {len(league_games)}\n"
                f"  Matched IDs: {checked}\n"
                f"  Missing: {missing}\n"
                f"  Date mismatches: {date_mismatches}\n"
                f"  Team mismatches: {team_mismatches}\n"
                f"\n{'-' * 65}\n",
                flush=True,
            )

        except Exception as e:

            errors.append(
                f"{league.upper()} | Validation exception: {repr(e)}"
            )

            print(
                f"[VALIDATION] ERROR loading {league.upper()}: {repr(e)}",
                flush=True,
            )

    print(
        f"[VALIDATION] SUMMARY\n"
        f"  Checked: {total_checked}\n"
        f"  Missing: {total_missing}\n"
        f"  Date mismatches: {total_date_mismatches}\n"
        f"  Team mismatches: {total_team_mismatches}\n"
        f"  Errors: {len(errors)}\n"
        f"\n{'-' * 65}\n",
        flush=True,
    )

    if errors:

        print(
            f"[VALIDATION] FAILED: {len(errors)} discrepancies"
            f"\n\n{'-' * 65}\n",
            flush=True,
        )

        for error in errors:
            print(
                f"[VALIDATION ERROR] {error}"
                f"\n\n{'-' * 65}\n",
                flush=True,
            )

        return False

    print(
        "[VALIDATION] PASSED: All predicted games match processed CSV"
        f"\n\n{'-' * 65}\n",
        flush=True,
    )

    return True

