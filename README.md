# LLM Chess Eval

Run a paired round robin between language models, Stockfish and seeded chess bots. Each opponent pair plays the same opening twice with colors reversed. The offline report lets you inspect standings, compare opponents and replay every game.

## Run a tournament

Use Python 3.12 or newer and [uv](https://docs.astral.sh/uv/). Run commands from the repository root.

```sh
uv sync --frozen
uv run --frozen chess-eval plan config/demo.toml
uv run --frozen chess-eval run config/demo.toml --out results/demo
```

Open `results/demo/index.html` in a browser. [The demo](config/demo.toml) plays 12 games with three bots and two openings. It needs no model credentials or engine. Select a game, click any move, or use the arrow keys. The viewer starts at the end of the prescribed opening.

## Benchmark models

1. Review [the model example](config/models.toml). Choose model IDs available from your provider. Use a versioned ID when possible. Keep private configurations in `config/local.toml`.
2. Preview the fixtures and maximum number of model requests. Planning reads the configuration without starting an engine or calling a model.

   ```sh
   uv run --frozen chess-eval plan config/models.toml
   ```

3. Set the required environment variables in the process or in an ignored `.env` in the current directory. Process values take precedence. [The environment template](.env.example) lists the supported variables. Keep secrets out of TOML and player names.
4. Run the tournament. **Hosted calls can incur charges.** The example schedules six games and up to 800 requests across both models. A request includes the position and move history. The output token limit does not bound input charges.

   ```sh
   uv run --frozen chess-eval run config/models.toml --out results/models
   ```

Each `[[players]]` entry needs a unique `name` and a `kind`. Names start with an ASCII letter or digit and are limited to 48 characters. Use distinct labels for two configurations of the same model. A field can contain 2–32 entrants.

| Kind | Extra fields | Connection or policy |
| --- | --- | --- |
| `openrouter` | `model` | OpenRouter chat completions with `OPENROUTER_API_KEY` |
| `openai` | `model` | OpenAI chat completions with `OPENAI_API_KEY` |
| `local` | `model` | OpenAI-compatible server at `http://127.0.0.1:11434/v1/chat/completions` without authentication |
| `stockfish` | `skill` from 0 to 20, optional `nodes` (10,000) | Set `STOCKFISH_PATH` to a trusted [Stockfish executable](https://stockfishchess.org/download/). Each game gets a fresh process. |
| `random` | — | Uniform legal move |
| `greedy` | — | Prioritizes mate, then immediate material gain |
| `checks` | — | Prioritizes mate, then check, then immediate material gain |

Model endpoints must accept a system message, `temperature` and `max_tokens`, and return chat completions with text content. Models requiring different request parameters need a compatible endpoint. Provider routing, model availability and sampling can vary between runs.

### A local model against Stockfish

Save this as `config/local.toml`. Set the model ID to one served locally and configure the engine path before running.

```toml
name = "Local match"
max_plies = 120
attempts = 2
show_legal_moves = true

[[players]]
name = "Local model"
kind = "local"
model = "local-model"

[[players]]
name = "Stockfish 5"
kind = "stockfish"
skill = 5
nodes = 5000

[[openings]]
name = "Sicilian Defense"
moves = ["e2e4", "c7c5"]
```

```sh
uv run --frozen chess-eval plan config/local.toml
uv run --frozen chess-eval run config/local.toml --out results/local
```

## Benchmark protocol

For *n* players, the schedule has *n × (n − 1) × openings × repeats* games. The runner plays them sequentially. Omit `[[openings]]` to start from the initial position. Each named opening accepts up to 80 legal UCI moves and must end in a playable position. Prescribed moves appear in PGN and replay but consume no player turns or attempts. A run supports up to 100 openings, 5,000 games and 500,000 scheduled plies after openings.

Set these tournament options before the first TOML table.

| Option | Default | Meaning |
| --- | ---: | --- |
| `seed` | 42 | Seeds bot decisions by repeat, opening and player. Does not seed remote models or Stockfish. |
| `repeats` | 1 | Number of complete paired schedules, up to 100 |
| `max_plies` | 160 | Half-moves after the opening, 1–600. A game still in progress at the cap is a draw. |
| `attempts` | 2 | Total attempts per turn, 1–5, including the first response |
| `show_legal_moves` | false | Adds a sorted list of legal UCI moves to each model prompt |
| `timeout_seconds` | 30 | Deadline per model request or engine operation |
| `requests_per_minute` | 60 | Evenly spaces requests across entrants sharing a provider kind in one run |
| `temperature` | 0 | Sampling temperature from 0 to 2 |
| `max_tokens` | 128 | Output token budget per request, 8–16,384 |

**Move policy.** Every model gets the side to move, FEN and complete UCI history. A response must contain exactly one legal lowercase UCI move such as `e2e4`, `e1g1` or `a7a8q`, allowing surrounding whitespace. An invalid response triggers another attempt with a reminder. Exhausting the turn budget forfeits the game. No substitute move is played.

**Scoring.** A win earns 1 point, a draw ½ and a loss 0. Equal scores share rank, with names ordered alphabetically. Automatic chess outcomes take priority over the ply cap. Claimable draws are not claimed. Timeouts, provider errors, invalid response envelopes and engine failures stop the run with a nonzero exit code. The unfinished game awards no points.

**Comparison.** Keep the field, openings, attempt limit, assistance mode and sampling settings fixed. Report games played, forfeits and capped draws alongside points. First-try legality measures how often the player returns a legal move without a retry. A high score against weak bots or a short schedule does not establish an Elo rating.

## Results and recovery

Use a new output directory for each run. To continue after interruption, use the original configuration and directory.

```sh
uv run --frozen chess-eval run config/demo.toml --out results/demo --resume
```

Each completed game is saved atomically. Resume checks the rules, Python and chess versions, benchmark source fingerprint and engine digest, then replays each saved game to verify legality and results. Missing games start from their opening. Requests from interrupted games can be billed again. Resuming a complete run regenerates its reports. Only one writer can use a directory at a time.

| File | Contents |
| --- | --- |
| `manifest.json` | UTC start time, resolved configuration and fingerprints |
| `game-NNNN.json` | Fixture, result, termination and each attempt's player, UCI move (null for invalid), milliseconds and reported tokens |
| `standings.csv` | Points, W/D/L, forfeits, first legal replies, turns, invalid replies, attempt count, legal percentage, timing and token totals |
| `games.pgn` | Completed games with opening moves, colors and termination tags |
| `index.html` | Self-contained replay, standings, head-to-head records and rules. Keep the CSV and PGN beside it for download links. |

The viewer reports `first_legal / turns`. CSV `legal_percent` counts all attempts including retries. Mean response time excludes provider pacing. Token totals cover only the `reported` responses with usage data. Raw model replies and credentials are excluded. A partial report includes completed games only.

## Development

```sh
uv lock --check
uv sync --frozen
uv run --frozen ruff format --check .
uv run --frozen ruff check .
uv run --frozen mypy --strict src
uv run --frozen pytest -q
uv build --no-sources
```

Tests use simulated chat responses and a simulated UCI engine. CI also plays the offline tournament. The package lives in [src/chess_eval](src/chess_eval) and the test suite in [tests](tests).

[Project license](LICENSE.md) · [python-chess](https://github.com/niklasf/python-chess) supplies chess rules, PGN support and the SVG pieces by Cburnett. Stockfish is installed separately.
