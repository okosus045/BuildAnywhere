# BuildAnywhere

**Preview 0.1.0** — [Download the complete source tree (ZIP)](BuildAnywhere-0.1.0-source.zip). Extract the archive before running the instructions below. The package includes tests and all nested files.


[Русский](README.ru.md)

**Will your project still build when it leaves your computer?** BuildAnywhere runs your own build command in fresh copies at intentionally inconvenient paths, with a different temporary home and a reduced environment. No project rewrite, no global dependency installation, no telemetry.

## Native desktop app

Run `python gui.py` (Tk included with standard Windows Python installations; Linux may require its distribution’s Tk package). Choose a project, executable, arguments (one per line), scenarios, timeout and copy limit. Real asynchronous tests populate the scenario table and output pane; cancellation stops the active command and skips remaining scenarios. Export JSON locally. No web server or HTML. The CLI remains available for automation.

## Quick start

Requires Python 3.10+ (standard library only). Download or clone this project and run:

```sh
python buildanywhere.py --trust-project --project /path/to/your/project -- python -m pytest
```

Windows example (PowerShell):

```powershell
py -3 buildanywhere.py --trust-project --project 'D:\My Project' -- cmake -S . -B build
```

For CMake, create a build script in your trusted source to configure **and** compile, then pass that script's invocation. The example above tests configuration only. BuildAnywhere does not guess your build command.

Four independent scenarios run by default:

| Scenario | What changes |
|---|---|
| `plain` | New project root |
| `spaces` | Spaces in the project directory |
| `unicode` | Cyrillic, Japanese and accented characters |
| `nested` | Nested directories and a longer path |

Every scenario gets a unique copy and a temporary HOME/USERPROFILE, settings, cache and temp directories. Most environment variables are removed. System essentials and PATH are inherited unless overridden. The selected build command executes without shell expansion, in the copied directory. Each copy is removed before the next scenario; the original is not edited by BuildAnywhere.

```sh
python buildanywhere.py --trust-project --project ./app --scenario plain --scenario unicode --timeout 90 --json report.json -- ./gradlew build
```

Useful flags:

- `--exclude NAME` excludes exact names at any directory level; repeat as needed.
- `--include-generated` disables default exclusions: `.git`, `.venv`, `node_modules`, `__pycache__`, `.pytest_cache`.
- `--max-copy-mib 512` limits each source copy size (default 2048 MiB; build artifacts/logs are additional).
- `--path PATH` replaces host PATH; `--preserve NAME` explicitly keeps an additional variable (home/cache variables remain isolated).
- `--offline` requests a new Linux network namespace. A real probe must succeed before any build runs. Unsupported platforms or blocked namespaces return error rather than simulating offline access.
- `--json report.json` writes a local report with exit codes, times and final 48,000 bytes of combined command output (UTF-8 with replacement). Existing reports are not overwritten. Read the report before sharing: builds may print secrets or local paths.

Exit status: `0` all scenarios passed; `1` at least one scenario failed, timed out or couldn't copy; `2` argument, setup or report error.

## Scope and safety

This is a **portability test, not a VM, container or security sandbox**. Only use source and commands you trust. Your build runs with your normal OS access. It can write anywhere your account can and access the internet by default; do not pass unreviewed code or commands. The tool does not copy links, junctions or special files, and reports them unless excluded. Do not edit the source while a copy runs. Timeout attempts to end the process group/tree; intentionally detached processes may escape it. A Linux network namespace limits ordinary network connectivity, not all host IPC. It still shares host files and installed tools. It cannot certify different hardware, OSes, missing tools, or an arbitrary clean machine. Run it in CI on other operating systems and with a deliberately selected PATH for better coverage. A successful command means only that the supplied command succeeded in those scenarios.

## Tests

```sh
python -m unittest discover -s tests -v
```

19 tests cover actual subprocess invocation, path-sensitive failure, untouched source, missing binaries, timeout, output truncation, env filtering, copy size, link handling, report safety, namespace verification, cancellation and GUI input/controller. On Linux/Python 3.12: 18 passed, one native-window smoke test skipped (cloud has no display). Actual offline run verified a distinct network namespace with only loopback listed in `/proc/net/dev`. The CI matrix is included for further platform verification. Live offline enforcement requires host support and may be refused. Windows/macOS real execution and desktop rendering have not yet been verified here.

MIT license.

**Windows UI QA:** native Tk 9.0 window creation and hidden geometry checks passed after a layout adjustment (1295×679 → 747×679 natural requested size). Visible layout has not yet been inspected.
