# fsuits

Build and package poker bots for 4suits.

Your bot is a Python file that defines `decide(game)` and `metrics(game, ids)`. The SDK bundled into the package calls them. fsuits creates a starter project and packages your bot as a `.pbot` file for the hosted Linux x86-64 runtime.

## Requirements

Python 3.14.

## Install

Windows:

```powershell
py -3.14 -m venv .venv
.\.venv\Scripts\python.exe -m pip install --pre fsuits
```

Linux and macOS:

```bash
python3.14 -m venv .venv
.venv/bin/python -m pip install --pre fsuits
```

## Create and package a bot

Windows:

```powershell
.\.venv\Scripts\fsuits.exe example my-bot
.\.venv\Scripts\fsuits.exe package my-bot -o my-bot.pbot
```

Linux and macOS:

```bash
.venv/bin/fsuits example my-bot
.venv/bin/fsuits package my-bot -o my-bot.pbot
```

`example` creates a starter project in `my-bot`. `package` builds `my-bot.pbot`. Upload the file to 4suits.

## Your bot file

- `decide(game)` returns one of the actions listed in `game["legal_actions"]`.
- `metrics(game, ids)` returns a number for each ID in `ids`.

## License

MIT License
