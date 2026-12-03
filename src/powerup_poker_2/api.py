import json
from contextlib import asynccontextmanager
from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Depends, FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse
from powerup_poker_rust_engine import PyGameState
from pydantic import UUID4, Json
from sqlmodel import Session, SQLModel, create_engine

from powerup_poker_2.log_decisions import log_decision, log_outcome
from powerup_poker_2.models import (
    CreateNewGameRequest,
    Game,
    PlayerActionRequest,
    PlayerViewResponse,
    ShowdownResponse,
    TurnResponse,
)

SQLITE_FILE_NAME = "local.db"
SQLITE_URL = f"sqlite:///{SQLITE_FILE_NAME}"
CONNECT_ARGS = {"check_same_thread": False}

# --- SETUP ---
engine = create_engine(SQLITE_URL, echo=True, connect_args=CONNECT_ARGS)


def create_db_and_tables():
    SQLModel.metadata.create_all(engine)


def get_session():
    with Session(engine) as session:
        yield session


SessionDep = Annotated[Session, Depends(get_session)]


@asynccontextmanager
async def lifespan(app: FastAPI):
    create_db_and_tables()
    yield


game_router = APIRouter(prefix="/games", tags=["Games"])


# --- HELPERS ---
def _load_game(session: Session, game_id: UUID) -> tuple[Game, PyGameState]:
    row = session.get(Game, game_id)
    if row is None:
        raise HTTPException(status_code=404, detail="Game not found.")
    return row, PyGameState.from_json(row.rust_json)


def _save_then_player_view(
    session: Session, game: Game, state: PyGameState, player_id: int = 0
) -> PlayerViewResponse:
    # state has been modified, but game hasn't been saved yet
    game.rust_json = state.to_json()
    session.add(game)
    session.commit()
    return PlayerViewResponse.model_validate_json(state.player_view(player_id))


# --- API ENDPOINTS ---
# 1 - create or retrieve state
# 2 - modify as needed
# 3 - save and return
@game_router.post("/new-game", response_model=UUID4)
def new_game(create_spec: CreateNewGameRequest, session: SessionDep):
    # 1 - create or retrieve state
    state = PyGameState(create_spec.player_1_name, create_spec.player_2_name)

    # 2 - modify as needed
    # nothing to do here

    # 3 - save and return
    json_state = state.to_json()
    game = Game(rust_json=json_state)
    session.add(game)
    session.commit()
    session.refresh(game)
    return game.id


@game_router.get("/full-state", response_model=Json[Any])
def get_game(game_id: UUID4, session: SessionDep):
    _game, state = _load_game(session, game_id)
    return state.to_json()


@game_router.get("/current-phase", response_model=str)
def get_current_phase(game_id: UUID4, session: SessionDep):
    _game, state = _load_game(session, game_id)
    return state.phase


@game_router.get("/active-player", response_model=int)
def get_active_player(game_id: UUID4, session: SessionDep):
    _game, state = _load_game(session, game_id)
    return state.active_player


@game_router.get("/player-view", response_model=PlayerViewResponse)
def get_player_view(game_id: UUID4, player_id: int, session: SessionDep):
    _game, state = _load_game(session, game_id)
    return PlayerViewResponse.model_validate_json(state.player_view(player_id))


@game_router.post(
    "/next-hand",
    description="Starts the next hand and returns the active player's view.",
    response_model=PlayerViewResponse,
)
def new_hand(game_id: UUID4, session: SessionDep):
    game, state = _load_game(session, game_id)
    pre_hand_view = PlayerViewResponse.model_validate_json(state.player_view(0))
    state.start_hand()
    game.hand_start_p0_chips = pre_hand_view.players[0]["chips"]
    game.hand_start_p1_chips = pre_hand_view.players[1]["chips"]
    return _save_then_player_view(session, game, state, state.active_player)


@game_router.post(
    "/player-action",
    response_model=TurnResponse,
    description=(
        "Returns the player view for the same player as an action was just submitted "
        "for, whether successful or not."
    ),
)
def register_player_action(
    game_id: UUID4,
    player_id: int,
    action: PlayerActionRequest,
    session: SessionDep,
):
    # 1 - create or retrieve state
    game, state = _load_game(session, game_id)
    preaction_state_snapshot_json = state.to_json()
    # 2 - modify as needed
    turn_outcome = state.step_turn(
        player_id=player_id,
        action=action.action.value,
        bet_size=action.bet_size,
        use_power_up=action.use_power_up,
        card_chosen_idx=action.card_chosen_idx,
    )
    preaction_state_snapshot = state.from_json(preaction_state_snapshot_json)
    log_decision(session, game, preaction_state_snapshot, player_id, action)
    if turn_outcome == "NextPlayer":
        result_text = (
            f"Player {player_id} done for now. "
            f"Over to active player: {state.active_player}."
        )
    elif turn_outcome == "NextHand":
        log_outcome(session, game, state)
        result_text = (
            f"Player {player_id} folded! Hand over. Start next hand when ready."
        )
    else:
        state.advance_phase()
        if state.phase == "Showdown":
            result_text = (
                "Game moved to Showdown. Call /resolve-showdown to settle the hand."
            )
        else:
            result_text = (
                f"Game moved to {state.phase}. "
                f"Over to active player: {state.active_player}."
            )
    # 3 - save and return
    other_player_view = PlayerViewResponse.model_validate_json(
        state.player_view(1 - player_id)
    )
    return TurnResponse(
        requested_player_view=_save_then_player_view(session, game, state, player_id),
        other_player_view=other_player_view,
        result_text=result_text,
    )


@game_router.post("/resolve-showdown", response_model=ShowdownResponse)
def showdown(game_id: UUID4, session: SessionDep):
    game, state = _load_game(session, game_id)
    if state.phase != "Showdown":
        raise HTTPException(409, "Hand not currently in showdown phase.")
    outcome_string = state.resolve_showdown()
    parsed_outcome: dict | str = json.loads(outcome_string)
    log_outcome(session, game, state)
    player_0_view = _save_then_player_view(session, game, state)
    player_1_view = PlayerViewResponse.model_validate_json(state.player_view(1))
    return ShowdownResponse(
        player_0_view=player_0_view,
        player_1_view=player_1_view,
        result=parsed_outcome,
    )


# --- RUN FASTAPI APP ---
app = FastAPI(
    lifespan=lifespan,
    title="PowerUp Poker API",
    version="1.1.0",
    summary="PowerUp Poker is a game of skill and luck.",
    description=(
        "Simplified Power-up Texas Hold'Em Poker. 2 players max. All cards.\n\n"
        "Only 2 rounds of betting, pre-flop, and immediately after the flop.\n\n"
        "2 chips max per round (non-continuous betting).\n\n"
        "Balatro-style power-ups, 5 of them, 1 randomly dealt to each player along "
        "with their 2 hole cards, if used must be used post-flop and at same time as "
        "confirming the bet. Power-up usage is revealed after showdown."
    ),
)


@app.exception_handler(ValueError)
async def rust_value_error_handler(request: Request, exc: ValueError):
    return JSONResponse(
        status_code=400,
        content={"detail": str(exc)},
    )


@app.exception_handler(OverflowError)
async def rust_overflow_error_handler(request: Request, exc: OverflowError):
    return JSONResponse(
        status_code=422,
        content={"detail": "OVERFLOW ERROR: " + str(exc)},
    )


app.include_router(game_router)
