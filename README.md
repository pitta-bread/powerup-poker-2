# PowerUp Poker

> [!NOTE]  
> All code written by me. AI was only used in the writing of this README and for unit tests.

PowerUp Poker is a game of skill and luck. Uses a [new Rust engine](https://github.com/pitta-bread/powerup-poker-rust-engine) underneath.

In development.

## Description

Simplified Power-up Texas Hold'Em Poker. 2 players max. All cards.

Only 2 rounds of betting, pre-flop, and immediately after the flop.

2 chips max per round (non-continuous betting).

Balatro-style power-ups, 5 of them, 1 randomly dealt to each player along with their 2 hole cards, if used must be used post-flop and at same time as confirming the bet. Power-up usage is revealed after showdown.

See [rules.md](https://github.com/pitta-bread/powerup-poker-rust-engine/blob/main/rules.md) for the detailed game rules.

## Setup

```bash
uv sync
```

## Run API

```bash
uv run fastapi dev src/powerup_poker_2/api.py
```

Interactive OpenAPI docs are available at `http://127.0.0.1:8000/docs`.

### Endpoints

| Method | Path | Purpose |
| --- | --- | --- |
| `POST` | `/games/new-game` | Create a new 2-player game and return its `game_id` |
| `POST` | `/games/next-hand` | Deal a new hand and return the active player's view |
| `POST` | `/games/player-action` | Submit a turn (`fold`, `check_or_call`, or `bet`, plus optional power-up) |
| `POST` | `/games/resolve-showdown` | Evaluate the showdown, award the pot, and return the result |
| `GET` | `/games/player-view` | Get the player-scoped view of the current game state |
| `GET` | `/games/current-phase` | Get the current phase (`NotStarted`, `PreFlop`, `Flop`, `Showdown`) |
| `GET` | `/games/active-player` | Get the index (`0` or `1`) of the active player |
| `GET` | `/games/full-state` | Debug endpoint returning the full serialized Rust game state |

## Run Tests

The test suite uses `pytest` with FastAPI's `TestClient` and an isolated in-memory SQLite database (via `Depends(get_session)` overrides), so running tests never modifies `local.db`:

```bash
uv run pytest
```
