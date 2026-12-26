import os
from dotenv import load_dotenv
from pathlib import Path

# ---------------------------------
# ENVIRONMENT
# ---------------------------------

ROOT_DIR = Path(__file__).resolve().parent.parent

load_dotenv(ROOT_DIR / ".env.local")


# ---------------------------------
# IMPORTS
# ---------------------------------

import asyncio
from fastapi import FastAPI, Request, BackgroundTasks
from fastapi.middleware.cors import CORSMiddleware
from fastapi import APIRouter
from threading import Thread

from services.predict import (
    prediction_worker,
)


# ---------------------------------
# API ROUTE IMPORTS
# ---------------------------------

from routes.middleware import (
    dataset_reader_middleware as handle_dataset_reader
)
from routes.update import (
    update_data_route as handle_update_data,
    update_model_route as handle_update_model,
)

from routes.games_new import (
    games as handle_games,
    game as handle_game,
    game_score as handle_game_score,
)

from routes.recover import (
    recover_completed_games as handle_recover_completed_games,
    recover_application as handle_recover_application,
)

from routes.rewarm import (
    rewarm_cache_route as handle_rewarm_cache,
)

from routes.version import (
    version as handle_version,
)

from routes.teams import (
    team as handle_team,
    teams as handle_teams,
    cancel_team_refresh as handle_cancel_team_refresh,
)

# ---------------------------------
# BASE SETUP
# ---------------------------------

app = FastAPI()
router = APIRouter(prefix="/slop-watch")

# ---------------------------------
# LIMIT PREDICTION WORKERS
# ---------------------------------

PREDICTION_SEMAPHORE = asyncio.Semaphore(4)

PREDICTION_WORKERS = int(os.environ.get("PREDICTION_WORKERS"))
APP_WORKERS = int(os.environ.get("APP_WORKERS"))

for _ in range(PREDICTION_WORKERS):
    Thread(
        target=prediction_worker,
        daemon=True,
    ).start()


# ---------------------------------
# MIDDLEWARE
# ---------------------------------

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"], 
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)

@app.middleware("http")
async def dataset_reader_middleware(request: Request, call_next):
    return await handle_dataset_reader(
        request=request,
        call_next=call_next,
    )


# ---------------------------------
# RECOVERY ROUTES
# ---------------------------------

@router.post("/api/recover/completed-games")
async def recover_completed_games(request: Request):
    return await handle_recover_completed_games(request=request)


@router.post("/api/recover")
async def recover_application(request: Request, slot: str):
    return await handle_recover_application(
        request=request,
        slot=slot,
    )


@router.post("/api/rewarm")
def rewarm_cache_route(request: Request):
    return handle_rewarm_cache(request=request)


@router.get("/api/version")
def version():
    return handle_version()


# ---------------------------------
# UPDATE ROUTES
# ---------------------------------

@router.post("/api/update/data")
def update_data_route(request: Request):
    return handle_update_data(request=request)


@router.post("/api/update/model")
def update_model_route(request: Request):
    return handle_update_model(request=request)


# ---------------------------------
# GAMES ROUTES
# ---------------------------------

@router.get("/api/games")
async def games(
    request: Request,
    background_tasks: BackgroundTasks,
):
    return await handle_games(
        request=request,
        background_tasks=background_tasks,
    )


@router.get("/api/game/{game_id}")
async def game(
    game_id: str,
    request: Request,
    background_tasks: BackgroundTasks,
):
    return await handle_game(
        game_id=game_id,
        request=request,
        background_tasks=background_tasks,
    )


@router.get("/api/game/{game_id}/score")
async def game_score(game_id: str, request: Request):
    return await handle_game_score(
        game_id=game_id,
        request=request,
    )


# ---------------------------------
# TEAMS ROUTES
# ---------------------------------

@router.get("/api/team/{league}/{team_slug}")
async def team(league: str, team_slug: str, request: Request):
    return await handle_team(
        league=league,
        team_slug=team_slug,
        request=request,
    )


@router.get("/api/teams")
def teams(request: Request):
    return handle_teams(request=request)


@router.post("/api/team-refresh/cancel")
async def cancel_team_refresh():
    return await handle_cancel_team_refresh()

# ---------------------------------
# APP
# ---------------------------------

app.include_router(router)

if __name__ == "__main__":
    import uvicorn

    uvicorn.run(
        "app:app",
        host="127.0.0.1",
        port=5002,
        reload=True,
    )