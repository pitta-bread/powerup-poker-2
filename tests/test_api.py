import random
from collections.abc import Generator

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, SQLModel, create_engine
from sqlmodel.pool import StaticPool

from powerup_poker_2.api import app, get_session


@pytest.fixture(name="client")
def client_fixture() -> Generator[TestClient]:
    """Provide a TestClient backed by a fresh in-memory SQLite database."""
    test_engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    SQLModel.metadata.create_all(test_engine)

    def get_test_session():
        with Session(test_engine) as session:
            yield session

    app.dependency_overrides[get_session] = get_test_session
    try:
        yield TestClient(app)
    finally:
        app.dependency_overrides.clear()


def _assert_chip_conservation(view: dict) -> None:
    p0, p1 = view["players"][0], view["players"][1]
    total = (
        p0["chips"] + p1["chips"] + view["pot"] + p0["current_bet"] + p1["current_bet"]
    )
    assert total == 30


def _play_random_game(
    client: TestClient,
    rng: random.Random,
    *,
    p1: str = "Player 1",
    p2: str = "Player 2",
    fold_prob: float = 0.15,
    bet_prob: float = 0.65,
    power_up_prob: float = 0.75,
    max_hands: int = 40,
) -> dict:
    resp = client.post(
        "/games/new-game", json={"player_1_name": p1, "player_2_name": p2}
    )
    assert resp.status_code == 200
    game_id = resp.json()

    power_ups_used: set[str] = set()
    result_texts: set[str] = set()
    showdowns = 0
    folds = 0
    winner = None
    hands_played = 0

    for hand_num in range(1, max_hands + 1):
        hands_played = hand_num
        resp = client.post(f"/games/next-hand?game_id={game_id}")
        assert resp.status_code == 200
        view = resp.json()
        assert view["phase"] == "PreFlop"
        assert view["your_hand"] is not None
        active = view["active_player"]
        _assert_chip_conservation(view)

        while True:
            phase = view["phase"]
            if phase == "Showdown":
                sd_resp = client.post(f"/games/resolve-showdown?game_id={game_id}")
                assert sd_resp.status_code == 200
                sd = sd_resp.json()
                _assert_chip_conservation(sd["player_0_view"])
                assert sd["player_0_view"]["last_showdown"] is not None
                showdowns += 1
                winner = sd["player_0_view"]["game_winner"]
                break

            if phase == "NotStarted":
                winner = view["game_winner"]
                break

            me = view["players"][active]
            opp = view["players"][1 - active]
            can_bet = me["chips"] > 0 and opp["current_bet"] == 0

            roll = rng.random()
            body: dict[str, str | int | bool] = {"action": "check_or_call"}
            if roll < fold_prob:
                body["action"] = "fold"
            elif can_bet and roll < fold_prob + bet_prob:
                body["action"] = "bet"
                body["bet_size"] = rng.choice([1, 2])

            power_up = (view["your_hand"] or {}).get("power_up")
            if (
                phase == "Flop"
                and power_up
                and body["action"] != "fold"
                and rng.random() < power_up_prob
            ):
                body["use_power_up"] = True
                if power_up != "ReDeal":
                    body["card_chosen_idx"] = rng.choice([0, 1])
                power_ups_used.add(power_up)

            action_resp = client.post(
                f"/games/player-action?game_id={game_id}&player_id={active}",
                json=body,
            )
            assert action_resp.status_code == 200, action_resp.text
            turn = action_resp.json()
            result_texts.add(turn["result_text"])
            if body["action"] == "fold":
                folds += 1

            rv = turn["requested_player_view"]
            ov = turn["other_player_view"]
            _assert_chip_conservation(rv)
            next_active = rv["active_player"]
            view = rv if next_active == active else ov
            active = next_active

        if winner is not None:
            break

    return {
        "game_id": game_id,
        "hands": hands_played,
        "winner": winner,
        "showdowns": showdowns,
        "folds": folds,
        "power_ups_used": power_ups_used,
        "result_texts": result_texts,
    }


def test_create_game_and_initial_read_endpoints(client: TestClient) -> None:
    resp = client.post(
        "/games/new-game", json={"player_1_name": "Alice", "player_2_name": "Bob"}
    )
    assert resp.status_code == 200
    game_id = resp.json()

    assert client.get(f"/games/current-phase?game_id={game_id}").json() == "NotStarted"
    assert client.get(f"/games/active-player?game_id={game_id}").json() == 0

    pv0 = client.get(f"/games/player-view?game_id={game_id}&player_id=0").json()
    assert pv0["round"] == 0
    assert pv0["phase"] == "NotStarted"
    assert pv0["pot"] == 0
    assert pv0["your_hand"] is None
    assert pv0["opponent_hand"] is None
    assert [p["name"] for p in pv0["players"]] == ["Alice", "Bob"]
    assert [p["chips"] for p in pv0["players"]] == [15, 15]

    full_state = client.get(f"/games/full-state?game_id={game_id}").json()
    assert full_state["phase"] == "NotStarted"
    assert len(full_state["players"]) == 2


def test_full_hand_to_showdown_and_hand_alternation(client: TestClient) -> None:
    game_id = client.post(
        "/games/new-game", json={"player_1_name": "Alice", "player_2_name": "Bob"}
    ).json()

    # Hand 1 starts with player 0 active and returns their view directly
    view = client.post(f"/games/next-hand?game_id={game_id}").json()
    assert view["round"] == 1
    assert view["phase"] == "PreFlop"
    assert view["active_player"] == 0
    assert view["pot"] == 2
    assert view["your_hand"] is not None
    assert view["opponent_hand"] is None

    # PreFlop: P0 bets 2, P1 calls -> advances to Flop
    t1 = client.post(
        f"/games/player-action?game_id={game_id}&player_id=0",
        json={"action": "bet", "bet_size": 2},
    ).json()
    assert t1["requested_player_view"]["active_player"] == 1
    assert "Over to active player: 1." in t1["result_text"]

    t2 = client.post(
        f"/games/player-action?game_id={game_id}&player_id=1",
        json={"action": "check_or_call"},
    ).json()
    assert t2["requested_player_view"]["phase"] == "Flop"
    assert len(t2["requested_player_view"]["community_cards"]) == 3
    assert t2["requested_player_view"]["pot"] == 6
    assert t2["result_text"] == "Game moved to Flop. Over to active player: 0."

    # Flop: both check -> advances to Showdown
    client.post(
        f"/games/player-action?game_id={game_id}&player_id=0",
        json={"action": "check_or_call"},
    )
    t4 = client.post(
        f"/games/player-action?game_id={game_id}&player_id=1",
        json={"action": "check_or_call"},
    ).json()
    assert t4["requested_player_view"]["phase"] == "Showdown"
    assert len(t4["requested_player_view"]["community_cards"]) == 5
    assert t4["requested_player_view"]["opponent_hand"] is not None
    assert "Call /resolve-showdown" in t4["result_text"]

    # Resolve showdown
    sd_resp = client.post(f"/games/resolve-showdown?game_id={game_id}")
    assert sd_resp.status_code == 200
    sd = sd_resp.json()
    assert sd["player_0_view"]["phase"] == "NotStarted"
    assert sd["player_0_view"]["pot"] == 0
    assert sd["player_0_view"]["last_showdown"] is not None
    _assert_chip_conservation(sd["player_0_view"])

    # Hand 2 alternates first-to-act to player 1
    hand2_view = client.post(f"/games/next-hand?game_id={game_id}").json()
    assert hand2_view["round"] == 2
    assert hand2_view["active_player"] == 1


def test_fold_paths_refund_uncalled_bet_and_award_pot(client: TestClient) -> None:
    game_id = client.post(
        "/games/new-game", json={"player_1_name": "P1", "player_2_name": "P2"}
    ).json()

    # Hand 1: P0 bets 2, P1 folds -> P0 gets uncalled 2 + 2 pot = 16 chips
    client.post(f"/games/next-hand?game_id={game_id}")
    client.post(
        f"/games/player-action?game_id={game_id}&player_id=0",
        json={"action": "bet", "bet_size": 2},
    )
    fold_resp = client.post(
        f"/games/player-action?game_id={game_id}&player_id=1",
        json={"action": "fold"},
    )
    assert fold_resp.status_code == 200
    rv = fold_resp.json()["requested_player_view"]
    assert rv["phase"] == "NotStarted"
    assert rv["last_showdown"] is None
    assert [p["chips"] for p in rv["players"]] == [16, 14]

    # Hand 2: P1 acts first and immediately folds -> P0 gets 17, P1 has 13
    hand2 = client.post(f"/games/next-hand?game_id={game_id}").json()
    assert hand2["active_player"] == 1
    fold2 = client.post(
        f"/games/player-action?game_id={game_id}&player_id=1",
        json={"action": "fold"},
    ).json()["requested_player_view"]
    assert [p["chips"] for p in fold2["players"]] == [17, 13]


def test_randomized_balanced_game(client: TestClient) -> None:
    stats = _play_random_game(
        client,
        random.Random(20261202),
        p1="Aria",
        p2="Bram",
        fold_prob=0.15,
        bet_prob=0.6,
        power_up_prob=0.75,
        max_hands=40,
    )
    assert stats["hands"] > 0
    assert stats["showdowns"] > 0
    assert stats["folds"] > 0


def test_aggressive_game_reaches_winner_and_blocks_next_hand(
    client: TestClient,
) -> None:
    stats = _play_random_game(
        client,
        random.Random(9999),
        p1="Shark",
        p2="Fish",
        fold_prob=0.02,
        bet_prob=0.95,
        power_up_prob=0.8,
        max_hands=50,
    )
    assert stats["winner"] in (0, 1)

    # Starting another hand after a winner exists should return 400 with Rust message
    after_resp = client.post(f"/games/next-hand?game_id={stats['game_id']}")
    assert after_resp.status_code == 400
    assert "no chips" in after_resp.json()["detail"].lower()


def test_fold_heavy_game_and_read_endpoint_consistency(client: TestClient) -> None:
    stats = _play_random_game(
        client,
        random.Random(42),
        p1="Cautious",
        p2="Tricky",
        fold_prob=0.35,
        bet_prob=0.3,
        power_up_prob=0.5,
        max_hands=20,
    )
    game_id = stats["game_id"]

    phase = client.get(f"/games/current-phase?game_id={game_id}").json()
    active = client.get(f"/games/active-player?game_id={game_id}").json()
    pv0 = client.get(f"/games/player-view?game_id={game_id}&player_id=0").json()
    full_state = client.get(f"/games/full-state?game_id={game_id}").json()

    assert phase == pv0["phase"] == full_state["phase"]
    assert active == pv0["active_player"] == full_state["active_player"]


def test_all_five_power_ups_exercised(client: TestClient) -> None:
    rng = random.Random(1337)
    seen: set[str] = set()
    for _ in range(5):
        stats = _play_random_game(
            client,
            rng,
            p1="Mage1",
            p2="Mage2",
            fold_prob=0.0,
            bet_prob=0.5,
            power_up_prob=1.0,
            max_hands=20,
        )
        seen |= stats["power_ups_used"]
        if len(seen) == 5:
            break

    assert seen == {
        "AutoAce",
        "DecreaseRank",
        "IncreaseRank",
        "PocketPair",
        "ReDeal",
    }


@pytest.mark.parametrize(
    ("method", "path_template", "body", "expected_status", "expected_substr"),
    [
        (
            "GET",
            "/games/current-phase?game_id=00000000-0000-4000-8000-000000000000",
            None,
            404,
            "Game not found",
        ),
        (
            "GET",
            "/games/current-phase?game_id=not-a-uuid",
            None,
            422,
            "uuid",
        ),
        (
            "GET",
            "/games/player-view?game_id={game_id}&player_id=2",
            None,
            400,
            "player id does not exist",
        ),
        (
            "GET",
            "/games/player-view?game_id={game_id}&player_id=-1",
            None,
            422,
            "OVERFLOW ERROR",
        ),
        (
            "POST",
            "/games/next-hand?game_id={game_id}",
            None,
            400,
            "hand already in progress",
        ),
        (
            "POST",
            "/games/resolve-showdown?game_id={game_id}",
            None,
            409,
            "not currently in showdown",
        ),
        (
            "POST",
            "/games/player-action?game_id={game_id}&player_id=1",
            {"action": "check_or_call"},
            400,
            "not this player's turn",
        ),
        (
            "POST",
            "/games/player-action?game_id={game_id}&player_id=0",
            {"action": "bet"},
            400,
            "bet_size is required",
        ),
        (
            "POST",
            "/games/player-action?game_id={game_id}&player_id=0",
            {"action": "bet", "bet_size": 3},
            400,
            "bet must be 1 or 2 chips",
        ),
        (
            "POST",
            "/games/player-action?game_id={game_id}&player_id=0",
            {"action": "bet", "bet_size": -1},
            422,
            "OVERFLOW ERROR",
        ),
        (
            "POST",
            "/games/player-action?game_id={game_id}&player_id=0",
            {"action": "check_or_call", "use_power_up": True, "card_chosen_idx": 0},
            400,
            "post-flop",
        ),
        (
            "POST",
            "/games/player-action?game_id={game_id}&player_id=0",
            {"action": "shove"},
            422,
            "literal_error",
        ),
        (
            "POST",
            "/games/player-action?game_id={game_id}&player_id=0",
            {"action": "check_or_call", "use_power_up": True, "card_chosen_idx": -1},
            422,
            "OVERFLOW ERROR",
        ),
    ],
)
def test_error_handling_matrix(
    client: TestClient,
    method: str,
    path_template: str,
    body: dict | None,
    expected_status: int,
    expected_substr: str,
) -> None:
    game_id = client.post(
        "/games/new-game", json={"player_1_name": "Err1", "player_2_name": "Err2"}
    ).json()
    client.post(f"/games/next-hand?game_id={game_id}")

    path = path_template.format(game_id=game_id)
    resp = client.request(method, path, json=body)
    assert resp.status_code == expected_status
    assert expected_substr.lower() in resp.text.lower()
