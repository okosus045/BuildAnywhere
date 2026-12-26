# BuildAnywhere · 0.2.0
[Русский](README.ru.md)

Native Rust portability tester for **explicitly trusted** build commands. No automatic discovery, install, cloud calls or dependency download. Native egui window and CLI.
```sh
cargo run --locked --features gui -- --gui
cargo run --locked -- --trust-project --project /path/to/reviewed/project -- cargo test
cargo run --locked -- --trust-project --project ./app --scenario plain --scenario unicode --timeout 90 --json report.json -- cargo build
```
Four independent fresh copies: plain, spaces, Cyrillic/Japanese/accented path, nested long path. Select scenarios, exact-name exclusions, copy cap and timeout; GUI takes one argument per line and requires trust checkbox. CLI also supports `--include-generated`, `--path`, repeated `--preserve`, and `--offline`. Defaults exclude .git, .venv, node_modules, __pycache__, .pytest_cache. Copied ordinary single-link files retain owner execute permission on Unix; symlinks, junctions, special files and hardlinks refused. Limits: 100k entries, depth 64, 2 GiB copy by default; maximum selectable 64 GiB. Separate home/config/cache/temp and reduced environment per scenario. The tool itself does not run shell expansion; invoke an interpreter explicitly when needed. Trusted commands can themselves spawn shells or network clients.

**NOT a security sandbox.** Build commands run with your normal OS access and can read/write other paths, use installed tools and the network. Only reviewed commands/source. Linux `--offline` requires a verified separate user/network namespace via system unshare; blocked/unsupported namespace refuses before launch. This controls ordinary network connectivity, not all host IPC. No build is run by default. Timeout and cancel attempt process-group/tree termination; detached descendants may escape. Copy limits do not bound files produced by builds. Combined output retained as last 48,000 bytes; a monitored 16 MiB log threshold attempts termination (polling can overshoot). Each temp copy is cleaned before the next, but failed cleanup is reported. Source changes during copying may not all be detected, so keep it stable. New-only JSON may contain confidential build output; do not share without inspection. The tool does not otherwise modify the original source. GUI's report saving and CLI JSON are explicit writes. Exit 0 all passed; 1 failed/cancelled; 2 validation/setup/report failure.

`cargo test --locked --all-features` tests using synthetic trusted Rust test executables (no network). GUI builds and links; Windows/macOS runtime and visible desktop rendering not verified here. MIT.

**Native 0.2.0 migration**: the prior Python 0.1.0 implementation remains available for rollback. The new build does not use Python at runtime. Windows runtime and visual GUI testing remain unverified.

[Native 0.2.0 source archive](BuildAnywhere-0.2.0-native-source.zip)
