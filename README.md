# LLM Chess Eval

Benchmark language models in color-balanced chess tournaments. Play through one OpenRouter key, run local models or compare against Stockfish and seeded bots. Each pairing plays the same opening with both colors. Inspect every move, clock and result in an offline browser viewer.

## Knockout study

[Read online](https://mujakayadan.com/papers/llm-chess-knockout) · [PDF](studies/knockout/paper/main.pdf) · [Download replays and data (ZIP)](studies/knockout/replays.zip?raw=true) · [All 48 games (PGN)](studies/knockout/games.pgn?raw=true)

**Gemini 4 Carbon won the 16-model knockout on a Stockfish tiebreak.** Both final games reached the move cap. Half of the 30 cup games ended in forfeits after truncated replies, so the winner alone tells us little about relative chess strength.

| Event | Result |
| --- | --- |
| Knockout, 30 games | Gemini beat GPT-6.3 Astra by 1.011 to 0.989 on the engine tiebreak. |
| Points league, 12 games | Claude Opus 5.6, Gemini and GPT shared first place with 4/6 each. |
| Move menus, 6 games | Kimi and Step split the no-list games. Step won the legal-list pair and Kimi won the Stockfish shortlist pair. |
| Fixed positions, 96 trials | On 18 matched decisions across two positions, mean loss fell from 28.21 percentage points with all legal moves to 8.44 with five engine candidates. |

Extract the ZIP and open `results/knockout/index.html` in a browser. Select a match to replay both colors. The archive includes the game histories, model usage, analysis tables and fixed-position responses. You can also load the PGN directly in a chess viewer.

<details>
<summary>Study design, reproduction and publication</summary>

The [LaTeX source](studies/knockout/paper/main.tex), [bibliography](studies/knockout/paper/refs.bib), [field](studies/knockout/field.json) and [fixed positions](studies/knockout/positions.json) accompany the study.

Each knockout match reverses colors. Games still in progress after 40 half-moves beyond the opening score a draw. Tied matches use the combined final-board expected score from Stockfish, then centipawns, then bracket order. The separate league allows tied ranks. The additional two-player experiment allows 80 half-moves and compares no list, all legal moves and up to five unranked Stockfish candidates.

Run these offline checks from the project root with the extracted data and the matching Stockfish 16 binary at `stockfish/stockfish.exe`. The audit verifies its SHA-256 digest against `results/knockout/protocol.json`. The figures have an isolated uv lockfile. Compile `studies/knockout/paper/main.tex` with ops-latex using pdfLaTeX and Biber.

```sh
uv sync --locked
uv run --frozen python studies/knockout/audit.py
uv run --frozen python studies/knockout/sensitivity.py
uv run --frozen python studies/knockout/modes.py score
uv run --frozen python studies/knockout/summarize.py
uv run --frozen python studies/knockout/viewer.py
uv run --locked --script studies/knockout/paper/figures/plot.py
```

For a **new paid run**, use a clean checkout with the same engine, the pinned catalog revisions and a dedicated OpenRouter key in the ignored `.env.tournament`. Run `uv run --frozen python studies/knockout/run.py check` for a catalog and engine preflight. The following commands share a $20 study limit. Run one phase at a time and check remaining funds between phases. Repeating a command resumes its records. The runner reserves estimated charges for pending requests. Set a provider-side key limit too, since charges can arrive late or exceed quoted prices.

```sh
uv run --frozen --env-file .env.tournament python studies/knockout/run.py cup
uv run --frozen --env-file .env.tournament python studies/knockout/run.py league
uv run --frozen python studies/knockout/modes.py prepare
uv run --frozen --env-file .env.tournament python studies/knockout/modes.py run
uv run --frozen --env-file .env.tournament python studies/knockout/play_modes.py
```

The [publication workflow](.github/workflows/notify-blog.yml) validates the knockout article against the portfolio importer on pull requests to `dev` and `main`. A validated change to the paper or workflow on `main` sends `paper-updated` using the repository secret `BLOG_DISPATCH_TOKEN`. The portfolio imports [the metadata](studies/knockout/paper/meta.json), LaTeX, bibliography, figures and PDF. To retry publication, run **Publish knockout paper** from `main`.

</details>

## Rapid chess study

[Choosing a move in rapid chess](paper/main.pdf) compares 450 played moves across six 10+5 games. All 454 replies were legal, but four arrived after the clock expired. The paper reports move quality separately from tournament points.

The [LaTeX source](paper/main.tex) uses the [bibliography](paper/refs.bib) and [figures](paper/figures/) in `paper/`. Build it with ops-latex using pdfLaTeX and Biber. To regenerate the evaluation plots offline from the included data once the locked dependencies are installed, run `uv run --locked --script paper/figures/plot.py`.

## Quick start with uv

[uv](https://docs.astral.sh/uv/) reads Python 3.13 from [`.python-version`](.python-version) for local runs and CI. From the repository root, install the locked dependencies and play a complete offline tournament.

```sh
uv sync --locked
uv run --frozen chess-eval run config/demo.toml --out results/demo
```

Open `results/demo/index.html` to see the standings and replay games. [The demo](config/demo.toml) plays 12 games with three bots and two openings. It needs no model credentials or engine.

## Benchmark frontier models with OpenRouter

| Tournament | Field and format | Maximum model requests |
| --- | --- | ---: |
| [Bullet Cup](config/bullet.toml) | GPT-6.3 Astra, Claude Opus 5.6 and Gemini 4 Carbon. Six games from the initial position, 1+0, low reasoning, 40 plies per game. | 240 |
| [Frontier Chess](config/frontier.toml) | Adds Grok 4.7, GLM 5.4, Qwen4 Max and Kimi K3.1 Pro. 126 untimed games across three openings, high reasoning, 160 plies per game. | 20,160 |

Both fields allow one attempt per turn without a legal-move list. The short cup measures response speed and move validity under a clock. Use longer games and several openings to study playing strength.

### Check the field and schedule

```sh
uv run --frozen chess-eval models gemini
uv run --frozen chess-eval plan config/bullet.toml --check-models
uv run --frozen chess-eval plan config/frontier.toml --pair "GPT-6.3 Astra" "Claude Opus 5.6" --opening Sicilian --mode blitz
```

`models` prints routable IDs and canonical revisions from the [OpenRouter catalog](https://openrouter.ai/models), newest first. Omit the filter to see all compatible entries. `plan` works offline. Add `--check-models` to verify revisions, advertised parameters and output limits without a key or inference. The runner checks the catalog before hosted play and records the resolved revisions. Provider availability and routing can still vary.

Use `--pair`, `--opening` and `--mode` on either `plan` or `run`. For a custom field, copy the TOML to `config/local.toml` and edit the players. Use the two columns from `models` for `model` and `revision`. A revision mismatch stops the run.

### Play the cup

Set **`OPENROUTER_API_KEY`** in the environment or the ignored `.env` at the repository root. Environment values take precedence. See the [environment template](.env.example) and [OpenRouter key settings](https://openrouter.ai/settings/keys). Keep credentials out of tournament files.

```sh
uv run --frozen chess-eval run config/bullet.toml --out results/bullet
```

For a dedicated ignored environment file, use `uv run --frozen --env-file .env.tournament chess-eval run config/bullet.toml --out results/frontier-bullet`.

**Hosted inference costs money.** Check pricing and set a provider-side key limit. Bullet stops before the next hosted request once reported costs reach $5. The last request can exceed that threshold. Missing cost data stops a budgeted run. Frontier has no spending limit by default. Add `--max-requests 10` to pause after ten hosted calls per invocation. A pause exits nonzero and keeps the saved attempts for `--resume`.

## Clocks and replay

| Mode | Initial time per side | Increment per accepted move |
| --- | ---: | ---: |
| `bullet` | 1 minute | 0 s |
| `blitz` | 3 minutes | 2 s |
| `rapid` | 10 minutes | 5 s |
| `untimed` | Unlimited | — |

Each response uses the player's clock, including invalid attempts and network latency. Rate-limit waits and opening moves are free. A reply at or beyond zero loses on time before the move is played. If the opponent has insufficient mating material, the game is drawn. A request timeout interrupts the run without awarding points.

Open the output directory's **`index.html`**. Choose **Games** to search for a player, opening or result. In **Moves**, click a move or a time bar, drag the slider, or press **← / →** to step, **Home / End** to jump, **Space** to play and **F** to flip. Right-drag to draw arrows, right-click to circle a square and left-click to clear. Copy the position with **Copy FEN**. **Standings** includes head-to-head results, response times, usage and tournament rules.

## Player configuration

Each `[[players]]` entry needs a unique `name` and a `kind`. Names start with an ASCII letter or digit and are limited to 48 characters. Use distinct labels for two configurations of the same model. A field can contain 2–32 entrants.

| Kind | Extra fields | Connection or policy |
| --- | --- | --- |
| `openrouter` | `model`, optional `revision` | OpenRouter chat completions with `OPENROUTER_API_KEY` |
| `local` | `model` | OpenAI-compatible server at `http://127.0.0.1:11434/v1/chat/completions` without authentication |
| `stockfish` | `skill` from 0 to 20, optional `nodes` (10,000) | Set `STOCKFISH_PATH` to a trusted [Stockfish executable](https://stockfishchess.org/download/). Each game gets a fresh process. |
| `random` | — | Uniform legal move |
| `greedy` | — | Prioritizes mate, then immediate material gain |
| `checks` | — | Prioritizes mate, then check, then immediate material gain |

Model endpoints must accept system and user messages and `max_tokens`, then return a text chat completion. Set `temperature` only for models that support it. Hosted reasoning settings apply to the whole OpenRouter field.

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
| `mode` | `untimed` | Tournament clock, overridable with `--mode` |
| `spend_limit_usd` | unset | Positive threshold for cumulative reported OpenRouter costs across resumes |
| `timeout_seconds` | 180 | Deadline per model request or engine operation |
| `requests_per_minute` | 60 | Evenly spaces requests across entrants sharing a provider kind in one run |
| `temperature` | unset | Optional sampling temperature from 0 to 2 |
| `reasoning_effort` | unset | Hosted reasoning level, one of `low`, `medium`, `high`, `xhigh`, `max` |
| `max_tokens` | 8,192 | Output tokens per request including reasoning, 8–131,072 |

**Move policy.** Every model gets the side to move, FEN and complete UCI history. A response must contain exactly one legal lowercase UCI move such as `e2e4`, `e1g1` or `a7a8q`, allowing surrounding whitespace. An invalid or truncated response triggers another attempt with a reminder. Exhausting the turn budget forfeits the game. No substitute move is played.

**Scoring.** A win earns 1 point, a draw ½ and a loss 0. Equal scores share rank, with names ordered alphabetically. Automatic chess outcomes take priority over the ply cap. Claimable draws are not claimed. Timeouts, provider errors, invalid response envelopes and engine failures stop the run with a nonzero exit code. The unfinished game awards no points.

**Comparison.** Keep the field, openings, attempt limit, assistance mode and sampling settings fixed. Report games played, forfeits and capped draws alongside points. First-try legality measures how often the player returns a legal move without a retry. A high score against weak bots or a short schedule does not establish an Elo rating.

## Results and recovery

Use a new output directory for each run. To continue after interruption, use the original configuration and directory.

```sh
uv run --frozen chess-eval run config/demo.toml --out results/demo --resume
```

Each completed game is saved atomically. Repeat the original selection and clock options on resume. The runner checks rules, Python and chess versions, source fingerprint and engine digest, then replays the saved games and pending attempts. Incomplete hosted runs also check catalog revisions. A request interrupted before its response is saved may be billed again. Resuming a completed tournament regenerates the reports offline. Only one writer can use a directory at a time.

| File | Contents |
| --- | --- |
| `manifest.json` | UTC start time, rules, resolved model revisions and fingerprints |
| `pending-NNNN.jsonl` | Attempt journal for a game involving a model, cleared after the completed game is saved |
| `game-NNNN.json` | Fixture, result, termination and attempts with player, UCI (null for invalid), latency, truncation and reported model, provider, usage and cost |
| `standings.csv` | Points, W/D/L, forfeits, time losses, legality, timing, token counts, truncation and costs with reporting coverage |
| `games.pgn` | Opening, colors, termination, time control, elapsed move times and remaining clocks for timed games |
| `index.html` | Self-contained replay, standings, head-to-head records and rules. Keep the CSV and PGN beside it for download links. |

The viewer reports first-try legality (`first_legal / turns`). CSV `legal_percent` counts all attempts including retries. Legal replies can arrive too late to be played. Mean response time excludes rate-limit waits. The move chart sums retries per played move. The final clock also reflects any unsuccessful last turn. Usage totals include only replies with the corresponding data. Reports include completed games only. Raw replies, reasoning text and credentials are excluded.

## Development

Run the checks on a feature branch. The commit hook protects `main`, `dev`, `qa` and `staging`.

```sh
uv sync --locked
uv run --frozen prek run --all-files
uv run --frozen pytest -q
uv build --no-sources
```

Run `uv run --frozen prek install` to enable the commit and push hooks in your checkout. The checks use Ruff for formatting and linting, `ty` for types and pytest for tests. The test suite uses simulated chat responses and a simulated UCI engine. CI also plays and resumes the offline tournament.

The typed package lives in [src/chess_eval](src/chess_eval) and the test suite in [tests](tests).

[Project license](LICENSE.md) · [python-chess](https://github.com/niklasf/python-chess) supplies chess rules, PGN support and the SVG pieces by Cburnett. Stockfish is installed separately.
