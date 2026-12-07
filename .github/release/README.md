# fsuits releases

The toolkit source, package metadata, release workflow, and release inventories live in this repository. Release candidates use the version in the root `pyproject.toml`.

## Generate a candidate inventory

Create an isolated CPython 3.14 virtual environment outside this source tree. Use the same build tool versions as the workflow.

| Windows PowerShell | Linux/macOS |
| --- | --- |
| `py -3.14 -m venv ../fsuits-build` | `python3.14 -m venv ../fsuits-build` |
| `$python = '../fsuits-build/Scripts/python.exe'` | `python=../fsuits-build/bin/python` |

```powershell
& $python -m pip install build==1.3.0 setuptools==80.9.0 wheel==0.45.1 packaging==26.3 pyproject-hooks==1.3.3 twine==7.0.0
& $python .github/scripts/generate-fsuits-inventory.py --commit HEAD --output ../fsuits-review --sdk-approval .github/release/hosted-sdk-approved.json --previous .github/release/fsuits-0.1.0rc2-approved.json
& $python -m twine check --strict ../fsuits-review/artifacts/*.whl ../fsuits-review/artifacts/*.tar.gz
```

On Linux or macOS, run the same commands with `"$python"` in place of `& $python`.

Use a committed toolkit source revision and an unused output directory. Review the files, hashes and generated `inventory-diff.txt`, then place the approved `fsuits-<version>-approved.json` under `.github/release/` in a follow-up commit. The SDK approval inventory is separate. A release that changes SDK or wire files must receive matching hosted compatibility approval before that inventory is updated.

## TestPyPI

Configure a pending Trusted Publisher for project `fsuits`, owner `EdDee296`, repository `fsuits`, workflow `fsuits-release.yml`, and environment `testpypi`. After approval, manually dispatch the workflow on `main` with `target=testpypi`. The workflow verifies the approved contents before upload, then installs and smoke-tests the published wheel and retains the tested archives.

## Production promotion

After separate owner approval, dispatch `target=pypi` with the successful TestPyPI run ID from the same workflow commit. The production job requires the `pypi` environment, the repository owner as its sole required reviewer, and a recorded approval by that owner. It uses the matching production Trusted Publisher and publishes the exact archives that passed TestPyPI verification.
