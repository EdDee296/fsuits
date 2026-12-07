# fsuits

`fsuits` is the Python toolkit for creating and packaging poker bots for 4suits. In Offense, your bot is your assistant while you play. In Defense, your bot plays on its own.

## Requirements

CPython 3.14 is required. Hosted bots run on Linux x86-64.

## Install and package a starter bot

| Step | Windows PowerShell | Linux/macOS |
| --- | --- | --- |
| Create a virtual environment | `py -3.14 -m venv .venv` | `python3.14 -m venv .venv` |
| Install | `.\.venv\Scripts\python.exe -m pip install --pre fsuits` | `./.venv/bin/python -m pip install --pre fsuits` |
| Create a starter project | `.\.venv\Scripts\fsuits.exe example my-bot` | `./.venv/bin/fsuits example my-bot` |
| Build the upload package | `.\.venv\Scripts\fsuits.exe package my-bot -o my-bot.pbot` | `./.venv/bin/fsuits package my-bot -o my-bot.pbot` |

The packager warns if it cannot find top-level `decide` or `metrics` names in the manifest entry point. It finds names defined locally or imported and reads the source without running it. Upload `my-bot.pbot` to 4suits for validation.

Full documentation is on the 4suits website.

## License

MIT License
