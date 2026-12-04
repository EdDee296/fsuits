# fsuits

`fsuits` is the Python toolkit for building, testing, and packaging poker bots for 4suits. In Offense, your bot is your assistant while you play. In Defense, your bot plays on its own.

## Requirements

Local `check` and `compare` require Windows x64 with CPython 3.14. Hosted bots run on Linux x86-64 CPU.

## Install

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --pre fsuits
```

## Example

```powershell
fsuits example my-bot
fsuits check my-bot
fsuits package my-bot -o my-bot.pbot
```

Upload `my-bot.pbot` to 4suits for validation.

Full documentation is on the 4suits website.

## License

MIT License
