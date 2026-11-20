# Python poker bot SDK

This private release candidate uses the working distribution name `pbot-sdk`. A bot author supplies a Python adapter around their strategy. The SDK calls it with information visible to its seat and sends its answer back to the game.

## Try one decision

Use a Python 3.11+ environment. From the SDK checkout, install the supplied wheel and run the example. On Windows use the environment's `Scripts/python` executable. The example and tests ship in the source archive and repository.

```sh
python -m pip install --no-index --no-deps path/to/pbot_sdk-0.1.0rc1-py3-none-any.whl
python examples/quickstart.py
python -m unittest discover -s tests
```

With the small blind facing a one-chip call into a three-chip pot, the example calls. Its selected metrics include a 25% call price and a 1.5 BB pot. The example runs twice in metrics mode with different four-signal selections. Edit `examples/price_reader.py` to try your own strategy.

## Connect an existing strategy

1. Implement `decide(game)` and `metrics(game, ids)` in a Python file. Translate the visible cards, action history and stack sizes into your model's features. Load compatible weights once at initialization or module import.
2. In `decide`, choose one of the entries in `game["legal_actions"]`. Return a string such as `"check"` or `"call"`. For a bet or raise return a dictionary such as `{"kind": "raise", "amount": 12}`. Amounts are whole chips and specify the total bet on this street. Use the returned inclusive minimum and maximum for sizing. For `all_in`, `show` and `muck`, return the advertised kind alone.
3. Give each signal a stable ID, label, description and units, as in `examples/price_reader.metrics.json`. In `metrics`, return a dictionary with exactly the selected IDs and one finite number per ID. The example offers six signals. The session fixes the selection at initialization. The assistant supplies these values while the human chooses the action.
4. Use the developer toolkit to declare your adapter, model files and offline dependencies and check your finished package against its target runtime. The SDK itself has zero runtime dependencies. Training tools can differ from the inference environment. The current packaged-bot runtime targets CPython 3.14 on Windows x64 CPU.

## Observation and lifecycle

`viewer`, `button` and `actor` are seat indices. `actor` is null after settlement. Index `starting_stacks`, `stacks`, `bets` and `hole_cards` by seat. Opponent hole cards are null until legally revealed. `small_blind`, `big_blind`, `stacks`, `bets` and `pot` use chips. The pot includes outstanding bets. `community_cards`, `street`, `phase`, `legal_actions` and ordered seat-visible `events` describe the current hand. Reading the snapshot gives no access to future cards.

Optional callbacks take one dictionary each.

| Callback | Data and use |
| --- | --- |
| `initialize(data)` | Seat, action or metrics mode, opaque opponent ID and selected metric IDs. Initialize model and match-local memory here. |
| `hand_start(data)` | Starting observation. Clear per-hand features here. |
| `hand_end(data)` | Final seat-visible observation and result with winners and net chips. Update match-local statistics here. |
| `close(data)` | Empty payload. Finish session-local cleanup. |

Module memory persists across hands in one session. A fresh process starts a new match or duplicate half. Ordinary Python `print()` during import or callbacks goes to stderr. Use stderr for diagnostics from native libraries and child processes as well. Raw writes to the stdout file descriptor would corrupt communication.

The SDK release version, the supported communication protocol (v1), and your strategy's package version have independent lifecycles. Pin the SDK candidate when reproducing results. The final project name and licensing notice are pending.
