from enum import StrEnum
from uuid import uuid4

from pydantic import UUID4, BaseModel
from sqlmodel import Field, SQLModel


class ActionName(StrEnum):
    FOLD = "fold"
    CALL = "check_or_call"
    BET = "bet"


# --- DATABASE MODELS ---
class Game(SQLModel, table=True):
    id: UUID4 = Field(primary_key=True, default_factory=uuid4)
    rust_json: str
    hand_start_p0_chips: int | None = None
    hand_start_p1_chips: int | None = None


class PlayerActionBase(SQLModel):
    action: ActionName
    bet_size: int | None = None
    use_power_up: bool = False
    card_chosen_idx: int | None = None


class PlayerDecision(PlayerActionBase, table=True):
    id: int | None = Field(primary_key=True, default=None)
    game_id: UUID4 = Field(foreign_key="game.id", index=True)
    round: int
    phase: str
    player_id: int = Field(le=1, ge=0)
    player_view_json: str
    hand_outcome_chip_delta: int | None = Field(nullable=True, default=None)

    @property
    def player_view(self) -> PlayerViewResponse:
        return PlayerViewResponse.model_validate_json(self.player_view_json)


# --- REQUEST MODELS ---
class CreateNewGameRequest(BaseModel):
    player_1_name: str = "Player 1"
    player_2_name: str = "Player 2"


class PlayerActionRequest(PlayerActionBase):
    pass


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
