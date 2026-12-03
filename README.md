# 4suits developer toolkit

The 4suits toolkit includes the Python SDK, `.pbot` packager, Windows local simulator and four official baseline bots. You write the strategy or inference code. The SDK supplies the cards, betting state and legal actions visible to your seat and sends back your decisions or metrics. The distribution and command are both named `fsuits`.

## From a new bot to an upload

Local `check` and simulation with `compare` require standard Windows x64 CPython 3.14. Hosted bots run on Linux x86-64 CPU with CPython 3.14. Use a fresh virtual environment for the toolkit.

After the prerelease is published to PyPI, install it with:

```powershell
py -3.14 -m pip install --pre fsuits
```

For private evaluation, install the supplied `fsuits-0.1.0rc1-py3-none-any.whl` instead.

Start a project, then open `my-bot/price_reader.py` and change the call-price rule or replace it with your inference code. Run these commands from the parent directory.

```powershell
fsuits example my-bot
fsuits check my-bot
fsuits compare my-bot --report comparison.json
fsuits package my-bot -o my-bot.pbot
```

`check` runs the action callback and four-metric selections against actual local hands. `compare` reports each opponent separately. It plays the same seeded decks with the seats swapped and starts fresh processes for each half. The default sample is a quick check. For a larger sample, set `--blocks 8 --pairs 10`. An approximate confidence interval uses variation across complete blocks from the same opponent. For a head-to-head with an earlier bot, add `--previous path/to/earlier-project` or a previous `.pbot` built with `--target local`. Use `--baseline tight` to choose a particular baseline. The four included styles are always-call, tight, pressure and pot-odds.

`package` defaults to the hosted Linux CPU profile. Upload the resulting `.pbot` for deployment validation. Checking that Linux file from Windows verifies its package integrity. Checking the source project locally exercises its Python callbacks under the Windows environment. A passed local check and comparison prepare you for upload. The platform checks the actual package again under its Linux resource and isolation limits.

Only run trusted code locally. The simulator uses Python subprocesses with deadlines and bounded output. Those processes have your operating system permissions.

## SDK callbacks

In a local developer script, `import fsuits` gives you `pack_sdk`, `inspect_package`, and `PackageError`. The facade is part of the installed toolkit. The packaged bot implements the callbacks below through the embedded SDK.

- `decide(game)` returns an advertised action such as `check`, `fold`, `call`, `all_in`, `show` or `muck`. For a bet or raise use `{"kind": "raise", "amount": 12}`. The amount is the total bet for this street in whole chips. Read the `min_amount` and `max_amount` in `game["legal_actions"]` before choosing a size.
- `metrics(game, ids)` returns a dictionary with one finite number for every selected ID. Name the metrics and include clear units in the manifest label or description. Players select four per match. The table defaults to chips and allows switching table amounts and the result to big blinds (BB). That toggle leaves your metric values and units as you defined them. Metrics are private to the attacker and run alongside their decision clock. The human chooses every action.
- Optional `initialize(data)`, `hand_start(data)`, `hand_end(data)` and `close(data)` callbacks take one dictionary. Load weights, create your inference session and warm up during `initialize(data)`. The SDK reports ready after this callback. Reuse the model in `decide` and `metrics` so the first decision can start with a ready model. A fresh process starts a new match or duplicate half.

Read `viewer`, `button` and `actor` as seat indices. Use them to index the two entries in `stacks`, `bets` and `hole_cards`. An unrevealed opponent hand is `null`. Chip amounts include a pot that accounts for outstanding bets. `community_cards`, `street`, `phase`, `legal_actions` and seat-visible `events` describe the current hand. Results contain final stacks and net chips. The local simulator follows the SDK observation contract through its own PokerKit adapter. Use the hosted validation result to confirm deployment compatibility.

Ordinary Python `print()` during import and inference goes to stderr. Keep native-library and direct file-descriptor diagnostics on stderr as well. The SDK uses stdout to send replies.

### Save decision metrics for later review

Set `compatibility.protocol_version` to `2` in `manifest.json`. Declare every returned metric ID in the existing `metrics` list. When calling is legal, `decide(game)` can return `{"kind": "call", "values": {"estimated_equity": 0.38}}` if the catalog declares `estimated_equity`. The assistant must return all four IDs supplied to `metrics(game, ids)` and can return extra declared IDs. Use finite numbers. The defaults are 4096 serialized bytes and 32 values per decision, including the four selected values. Compute and return them inside the existing deadline.

The four selected metrics appear live. After a hosted match, your private report and JSON download show all stored values from your bot. Add `--report check.json` to `check` to inspect local values for both roles. A JSON report from `compare` includes your candidate's values for each decision and seat swap. Existing protocol v1 packages can still run with the toolkit.

## Hosted compute profile

`secure.cpython-3.14-linux-amd64-cpu-v1` uses standard CPython 3.14, Linux x86-64 and CPU-only inference. You can train on a GPU or other hardware locally, then export a model that runs on CPU. Smaller models and quantized weights can help fit the limits. The manifest must explicitly list the code, model, assets and dependency wheels. For local Windows runs use compatible Windows wheels. For upload use compatible Linux CPU wheels for the entire dependency graph. Use `--linux-wheels PATH` with a hash-locked Linux wheel directory and a recipe with no declared dependency files. The included wheel helper is available through `py -3.14 -m pbot_sdk.linux_wheels --help`. Fetching a new lock uses `uv` if you choose that workflow. An existing compatible lock can be bundled without it.

| Resource | Hosted limit |
| --- | --- |
| CPU and memory | One logical CPU's worth of time and 512 MiB including runtime and scratch. Swap is disabled. |
| Startup | 10 seconds to become ready after a prepared package is launched. |
| Live decisions | 1 second by default per defender action or assistant metric reply, including I/O. Bots have no time bank. An action timeout uses check/fold when applicable. A metric timeout leaves the values unavailable for that decision. The default consecutive timeout limit is three. A hung exchange also has a separate 15-second hard ceiling. |
| Validation and local simulator | Upload validation and `check` and `compare` use the same one-second decision default. Set the host-side `PBOT_LIVE_BOT_SECONDS` environment variable to test another positive integer in seconds. Lifecycle replies have a separate two-second limit. |
| Files and network | Read-only package and runtime. Private 32 MiB scratch. One bot process with native threads allowed. Network and child processes are disabled. |
| Package | Up to 256 MiB archived, 1 GiB expanded and 10,000 entries. A separate 1 GiB and 10,000-file limit covers the prepared payload and installed dependencies combined. |

## Review and test

From the standalone source tree, run `py -3.14 -m unittest discover -s tests -v` after installing the toolkit. Wire protocols v1 and v2 are supported. The toolkit uses public [PokerKit](https://pypi.org/project/pokerkit/0.7.7/) and [packaging](https://pypi.org/project/packaging/26.3/) releases as dependencies. The platform sends the authoritative match results for hosted play.

## License

The toolkit is licensed under the [MIT License](LICENSE). This candidate awaits release approval.
