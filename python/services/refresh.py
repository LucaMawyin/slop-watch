import threading
import time
import asyncio

TEAM_REFRESH_GENERATION = 0
TEAM_REFRESH_START_DELAY = 1.5
TEAM_REFRESH_GENERATION_LOCK = threading.Lock()

def get_team_refresh_generation():
    with TEAM_REFRESH_GENERATION_LOCK:
        return TEAM_REFRESH_GENERATION


def cancel_team_refresh_generation():
    global TEAM_REFRESH_GENERATION

    with TEAM_REFRESH_GENERATION_LOCK:
        TEAM_REFRESH_GENERATION += 1
        return TEAM_REFRESH_GENERATION


def is_team_refresh_cancelled(generation):
    with TEAM_REFRESH_GENERATION_LOCK:
        return generation != TEAM_REFRESH_GENERATION


async def wait_for_team_refresh_delay(generation):
    deadline = time.monotonic() + TEAM_REFRESH_START_DELAY

    while time.monotonic() < deadline:
        if is_team_refresh_cancelled(generation):
            return False

        await asyncio.sleep(0.1)

    return not is_team_refresh_cancelled(generation)

