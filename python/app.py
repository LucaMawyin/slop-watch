from dotenv import load_dotenv
from pathlib import Path
import asyncio
from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi import APIRouter
from threading import Thread


from services.predict import (
    prediction_worker,
)


# ---------------------------------
# API ROUTE IMPORTS
# ---------------------------------

from routes.middleware import dataset_reader_middleware
from routes.update import (
    update_data_route,
    update_model_route
)
from routes.games import (
    games,
    game,
    game_score
)
from routes.recover import (
    recover_completed_games,
    recover_application
)
from routes.rewarm import (
    rewarm_cache_route
)
from routes.version import (
    version
)
from routes.teams import (
    team,
    teams,
    cancel_team_refresh
)

# ---------------------------------
# BASE SETUP
# ---------------------------------

ROOT_DIR = Path(__file__).resolve().parent.parent

load_dotenv(ROOT_DIR / ".env.local")

app = FastAPI()
router = APIRouter(prefix="/slop-watch")

# ---------------------------------
# LIMIT PREDICTION WORKERS
# ---------------------------------

PREDICTION_SEMAPHORE = asyncio.Semaphore(4)

PREDICTION_WORKERS = 3
APP_WORKERS = 1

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
    dataset_reader_middleware(request=request, call_next=call_next)


# ---------------------------------
# RECOVERY ROUTES
# ---------------------------------

@router.post("/api/recover/completed-games")
async def recover_completed_games(request: Request):
    recover_completed_games(request=request)

@router.post("/api/recover")
async def recover_application(request: Request, slot: str):
    recover_application(request=request, slot=slot)

@router.post("/api/rewarm")
def rewarm_cache_route(request: Request):
    rewarm_cache_route(request=request)
    

@router.get("/api/version")
def version():
    version()


# ---------------------------------
# UPDATE ROUTES
# ---------------------------------

@router.post("/api/update/data")
def update_data_route(request: Request):
    update_data_route(request=request)
    
@router.post("/api/update/model")
def update_model_route(request: Request):
    update_model_route(request=request)
    

# ---------------------------------
# GAMES ROUTES
# ---------------------------------

@router.get("/api/games")
async def games(request: Request):
    games(request=request)

@router.get("/api/game/{game_id}")
async def game(game_id: str, request: Request):
    game(game_id=game_id, request=request)

@router.get("/api/game/{game_id}/score")
async def game_score(game_id: str, request: Request):
    game_score(game_id=game_id, request=request)


# ---------------------------------
# TEAMS ROUTES
# ---------------------------------

@router.get("/api/team/{league}/{team_slug}")
async def team(league: str, team_slug: str, request: Request):
    team(league=league, team_slug=team_slug, request=request)


@router.get("/api/teams")
def teams(request: Request):
    teams(request=request)


@router.post("/api/team-refresh/cancel")
async def cancel_team_refresh():
    cancel_team_refresh()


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
        workers=APP_WORKERS,
        reload=False,
    )