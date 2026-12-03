from powerup_poker_rust_engine import PyGameState
from sqlmodel import Session, select

from powerup_poker_2.models import (
    Game,
    PlayerActionRequest,
    PlayerDecision,
    PlayerViewResponse,
)


def log_decision(
    session: Session,
    game: Game,
    state: PyGameState,
    player_id: int,
    action_request: PlayerActionRequest,
):
    player_view_json = state.player_view(player_id)
    player_view_model = PlayerViewResponse.model_validate_json(player_view_json)
    decision = PlayerDecision(
        **action_request.model_dump(),
        game_id=game.id,
        round=player_view_model.round,
        phase=state.phase,
        player_id=player_id,
        player_view_json=player_view_json,
    )
    session.add(decision)


def log_outcome(
    session: Session, game: Game, post_hand_state: PyGameState, player_id: int = 0
):
    """
    Only needs to be called once per hand. Chip delta is a gain for player_id's
    decisions, and therefore the exact same loss for (1 - player_id)'s decisions.
    """
    if game.hand_start_p0_chips is None or game.hand_start_p1_chips is None:
        raise ValueError("Hand starting chips were not recorded on Game.")

    post_hand_view = PlayerViewResponse.model_validate_json(
        post_hand_state.player_view(player_id)
    )
    round = post_hand_view.round
    start_chips = (
        game.hand_start_p0_chips if player_id == 0 else game.hand_start_p1_chips
    )
    chip_delta = post_hand_view.players[player_id]["chips"] - start_chips

    all_hero_decisions_statement = (
        select(PlayerDecision)
        .where(PlayerDecision.game_id == game.id)
        .where(PlayerDecision.round == round)
        .where(PlayerDecision.player_id == player_id)
    )
    all_villain_decisions_statement = (
        select(PlayerDecision)
        .where(PlayerDecision.game_id == game.id)
        .where(PlayerDecision.round == round)
        .where(PlayerDecision.player_id == (1 - player_id))
    )

    all_hero_decisions = session.exec(all_hero_decisions_statement)
    all_villain_decisions = session.exec(all_villain_decisions_statement)

    for decision in all_hero_decisions:
        decision.hand_outcome_chip_delta = chip_delta
        session.add(decision)
    for decision in all_villain_decisions:
        decision.hand_outcome_chip_delta = -chip_delta
        session.add(decision)

    game.hand_start_p0_chips = None
    game.hand_start_p1_chips = None
