
import asyncio

# Shared prediction priority state
PREDICTION_GATE = asyncio.Condition()

ACTIVE_TEAM_PREDICTIONS = 0
GAMES_WAITING = 0
GAMES_RUNNING = False


def get_active_team_predictions():
    return ACTIVE_TEAM_PREDICTIONS


async def acquire_games_priority():
    global GAMES_WAITING, GAMES_RUNNING

    async with PREDICTION_GATE:
        GAMES_WAITING += 1

        print(
            f"[PRIORITY]\n"
            f"  Games waiting: {GAMES_WAITING}\n"
            f"  Teams active: {ACTIVE_TEAM_PREDICTIONS}\n"
            f"\n{'-' * 65}\n",
            flush=True,
        )

        try:
            await PREDICTION_GATE.wait_for(
                lambda: (
                    not GAMES_RUNNING
                    and ACTIVE_TEAM_PREDICTIONS == 0
                )
            )

            GAMES_RUNNING = True

            print("[PRIORITY] GAMES ACQUIRED GATE", flush=True)

        finally:
            GAMES_WAITING -= 1


async def release_games_priority():
    global GAMES_RUNNING

    async with PREDICTION_GATE:
        GAMES_RUNNING = False
        PREDICTION_GATE.notify_all()


async def acquire_team_prediction(generation, is_cancelled):
    global ACTIVE_TEAM_PREDICTIONS

    while not is_cancelled(generation):
        async with PREDICTION_GATE:
            try:
                await asyncio.wait_for(
                    PREDICTION_GATE.wait_for(
                        lambda: GAMES_WAITING == 0
                        and not GAMES_RUNNING
                    ),
                    timeout=0.1,
                )
            except asyncio.TimeoutError:
                continue

            if is_cancelled(generation):
                raise InterruptedError("Team refresh cancelled")

            ACTIVE_TEAM_PREDICTIONS += 1
            return

    raise InterruptedError("Team refresh cancelled")


async def release_team_prediction():
    global ACTIVE_TEAM_PREDICTIONS

    async with PREDICTION_GATE:
        ACTIVE_TEAM_PREDICTIONS -= 1
        PREDICTION_GATE.notify_all()
