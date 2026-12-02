from typing import Literal
from uuid import uuid4

from pydantic import UUID4, BaseModel
from sqlmodel import Field, SQLModel

type ActionName = Literal["fold", "check_or_call", "bet"]


# --- DATABASE MODELS ---
class Game(SQLModel, table=True):
    id: UUID4 = Field(primary_key=True, default_factory=uuid4)
    rust_json: str


# --- REQUEST MODELS ---
class CreateNewGameRequest(BaseModel):
    player_1_name: str = "Player 1"
    player_2_name: str = "Player 2"


class PlayerActionRequest(BaseModel):
    action: ActionName
    bet_size: int | None = None
    use_power_up: bool = False
    card_chosen_idx: int | None = None


# --- RESPONSE MODELS ---
class PlayerViewResponse(BaseModel):
    round: int
    phase: str
    community_cards: list[dict[str, str]] | None
    pot: int
    active_player: int
    your_hand: dict | None
    opponent_hand: dict | None
    played_power_ups: list[str | None]
    players: list[dict]
    game_winner: int | None
    last_showdown: dict | None


class TurnResponse(BaseModel):
    requested_player_view: PlayerViewResponse
    other_player_view: PlayerViewResponse
    result_text: str


class ShowdownResponse(BaseModel):
    player_0_view: PlayerViewResponse
    player_1_view: PlayerViewResponse
    result: dict | str
