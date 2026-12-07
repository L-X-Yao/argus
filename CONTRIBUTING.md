# Contributing to Argus

Thanks for your interest! Here's how to get started.

Bug and security fixes are welcome. New features are taken up at the maintainer's discretion, so open an issue before starting one. See Project Status in the README.

## Setup

```bash
npm install && pip install -e '.[dev]'
python run.py --sim   # backend + simulator
npm run dev           # frontend dev server at :5173
```

Enable the hooks once per clone with `git config core.hooksPath .githooks`. The pre-commit hook runs lint + type-check; pre-push runs the unit, contract and frontend tests.

## Before Submitting a PR

All five must pass:

```bash
npx svelte-check --tsconfig ./tsconfig.json   # 0 errors 0 warnings
npx vitest run                                # frontend tests
python -m pytest tests/test_unit_*.py tests/test_contract_*.py  # backend tests
ruff check backend/ scripts/ tests/           # Python lint
npm run format:check                          # Prettier + ruff format
```

## What CI Checks

CI runs on every push to `main` and every PR. On top of the five checks above, it requires:

| Check | Requirement |
| --- | --- |
| Generated files | `scripts/sync_modes.py` and `scripts/sync_crc.py` leave no diff |
| Backend coverage | At least 95% |
| Frontend coverage | At least 85% of lines, of the files under `src/lib/` that a unit test imports. The Svelte components have no unit tests: the e2e specs drive them |
| Build | `npm run build` succeeds |
| Bundle size | `dist/assets/` is at most 3 MiB |
| npm audit | No high or critical issue in what the web build ships (`--omit=dev`) |
| pip-audit | No known vulnerability in the Python dependencies |
| Dependency review | On a pull request, a newly added dependency with a high or critical advisory fails it |
| Oldest Python | Unit and contract tests on the oldest Python `pyproject.toml` allows. Every other job runs on the version the Windows package bundles, `PY_VER` in `scripts/build_package.py` |
| CodeQL | `.github/workflows/codeql.yml`, on every push and weekly |
| Published package | `.github/workflows/audit-release.yml`, weekly: pip-audit on the wheels inside the newest release's zip, and whether the Python it bundles is still the newest of its line. A failure means a new release is due |
| Open work | `.github/workflows/watch.yml`, weekly: fails while an open code scanning alert or an open pull request is left behind |
| Integration tests | `tests/test_integration.py`: real backend and simulator over WebSocket. `tests/test_integration_rest.py`: REST routes with real files and the real terrain and firmware servers. Locally a server that cannot be reached skips its test; in CI it fails it (`ARGUS_REQUIRE_NETWORK`) |
| macOS | Unit and contract tests on `macos-latest`, then the app itself in a browser. SITL ships as a Linux binary, so the SITL jobs stay on Linux |
| Windows | The same on `windows-latest`, and the zip built and smoke-tested by `scripts/smoke_package.py`. pip-audit then runs on the wheels inside the zip, as it does before a release is published |
| SITL smoke test | `tests/sitl_verify.py`: a full flight on real ArduCopter firmware in simulation, through the backend |
| WebSerial on SITL | `tests/e2e/run-webserial-sitl.sh`: a full flight and both interactive calibrations, through the browser stack |
| Panels on SITL | `tests/e2e/run-panels-sitl.sh`: the panels driven with the mouse on real firmware through the backend, each result read back from the FC, and a whole flight |
| Other vehicles | `tests/sitl_vehicles.py` and `tests/sitl_flights.py`: Plane, QuadPlane, Rover and Sub on real firmware: recognition, mode numbers, parameters, and a whole mission each |
| Links | `tests/sitl_links.py`: what the jobs above leave out, through the backend on real firmware |
| End-to-end tests | Playwright specs in `tests/e2e/` |

A superseded push or pull-request run is cancelled, so a new commit does not queue behind the run it replaced. A release call runs on its own tag and is not cancelled.

`make test-integration` runs the integration tests locally, in about 3 minutes.

An advisory with no fixed version does not lower `--audit-level`: move the build-only packages out of the production tree first, since they do not ship, and record a dated exception where that is not possible.

GitHub turns two things off in a public repository where nothing happens. Scheduled workflows, here the weekly CodeQL run, stop after 60 days without activity. Dependabot stops opening pull requests, the security ones included, once one of its pull requests has been open for more than 90 days and nobody has merged or closed one in that time. Merging or closing the monthly Dependabot pull request keeps both running.

CI only runs the specs named in `.github/workflows/ci.yml`, so add a new spec to that list. The specs that need SITL are named in their run scripts, `tests/e2e/run-webserial-sitl.sh` and `tests/e2e/run-panels-sitl.sh`.

## Commit Messages

Format: `<type>: <imperative description>`

Types: `feat` / `fix` / `perf` / `refactor` / `test` / `docs` / `ci` / `chore`

`scripts/make-release.sh` writes the `release:` commit. Release notes are built from commit subjects, so write them for someone deciding whether to install.

## Branches

`main` is the only long-lived branch. Contributors open a PR against it; the maintainer can push to it directly. GitHub blocks force pushes to `main` and deleting it, but requires neither a PR nor a passing CI run, so check the run after pushing and fix a red `main` before starting anything else.

## Protocol Code

Code coupled to ArduPilot behavior (MAVLink commands, ACKs, field offsets, mode IDs, parameter semantics) must cite the upstream source in a code comment. See `CLAUDE.md` for details and examples.

## Two Links

Argus reaches the flight controller over two separate stacks: the Python backend (`backend/`) and WebSerial in the browser (`src/lib/serial.ts`, `src/lib/transport.ts`, `src/lib/serialHandlers.ts`). A change to what goes to or comes from the FC has to land in both. If one link cannot support it, `docs/VERIFICATION.md` shows `n/a` for that link.

Contract tests keep the two aligned:

| Test | Compares |
| --- | --- |
| `tests/test_contract_serial_dispatch.py` | Command names. A backend-only command goes in its `_WS_ONLY` list |
| `tests/test_contract_dualstack_parity.py` | Frames both stacks send for the same operation |
| `tests/test_contract_dualstack_state_parity.py` | State both stacks produce from the same frames |

## Tests

- A bug fix comes with a test that fails without the fix.
- Test with what the real caller sends: a `<select>` sends strings, JSON numbers can arrive as floats, fields can be missing.
- When two layers must agree, compare their output (wire bytes, call arguments, resulting state). Matching names do not show that they agree.
- Before adding a test for bad input, ask whether a runtime check that logs and drops it would catch the problem sooner.
- A bug seen only on hardware gets a replay test, see `docs/DEV_WORKFLOW.md`. Only use recordings from hardware you own and may publish, and run them through `scripts/scrub_tlog.py` first.

## Review

Bug fixes and FC-facing changes get a second read before release, from a person or a new AI session that did not write them. Give the reviewer the merged result, not the branch diff alone and not your conclusion.

A security fix names every entry point it guards: an HTTP route, the websocket handshake, a websocket message, a timer or thread, and the other link. One test per entry point. A middleware runs for HTTP only.

A bug fix or an FC-coupled change is reviewed as a packet bound to the exact commit that will be pushed. The writer commits on a branch, the integrator merges it into `main` locally, and the reviewer writes a verdict against the merge commit. The push is refused without a PASS:

```bash
python scripts/review_packet.py packet --task-id argus-2026-12-07-topic --base origin/main --brief <brief>
python scripts/review_packet.py verdict --packet <packet.json> --verdict PASS --model step-5 --session argus-step --findings <findings.json>
python scripts/review_packet.py verify --repo . --base origin/main --head HEAD
```

Docs, CI, test and chore commits (Dependabot included) need no packet. A dirty worktree gives a provisional packet, and a provisional packet cannot PASS. [docs/REVIEW_PACKETS.md](docs/REVIEW_PACKETS.md) has the schema, the exemptions and the bypass rule.

## Several Sessions at Once

More than one AI session can work on this repository at the same time. Each follows the rules above, and these:

- Each session works in its own worktree: `git worktree add ../argus-wt-<name> -b collab/<topic>`. `node_modules` and `tile_cache` are not in it, and the tests and the dev server want both: link them in (`ln -s`). The main checkout belongs to the integrator.
- Before starting, a session claims its work in `$(git rev-parse --git-common-dir)/CLAIMS.md`, one line per topic: the files it will touch, the session, the reviewer. The line goes when the work is merged or dropped. Every worktree shares the file, and it stays out of version control, like `.git/info/sensitive-words`. A session takes the same file's lock around a heavy test.
- Heavy tests run one session at a time: `make test-integration` (its ports are fixed in `tests/conftest.py`), the Playwright specs and the SITL scripts. Each session's own servers get fixed ports of their own.
- Branches stay local. The integrator merges a reviewed branch into `main` and pushes once per batch, so a batch costs one CI run. Only one session runs `scripts/make-release.sh`; the others keep off `main` until the release is out.
- The writer is never the only reader: the claim names the reviewer of that batch. The author hands over `git diff main...<branch>`, not a conclusion.
- The integrator resolves a conflict that is mechanical (adjacent lines, import order). Any other the two sessions settle before it is merged.
- `CLAUDE.local.md` exists only in the main checkout: it is excluded from git, not present in a worktree. Append your own section to it by absolute path, titled with the date, and leave the other sections alone. `docs/VERIFICATION.md` is updated by whoever made the change.

## Verification Status

`docs/VERIFICATION.md` records how far every command, message, REST route, panel and platform feature has been tested.

- `tests/test_contract_verification_doc.py` fails until a new command, message, route or panel has a row and the summary matches the tables.
- Set the level to what actually ran, not to what should work.
- After a session on a real flight controller, update the rows it covered and the dates in the Evidence column. Leave board and firmware names out.

## i18n

All user-visible strings use `t('key')` from `src/lib/i18n.svelte.ts`. Add new keys to `src/lib/locales/zh.ts` and `en.ts`, then run `python scripts/sync_locales.py --write` to propagate to the other 8 locales.

## Formatting

`npm run format` applies Prettier to `src/` and `ruff format` to the Python code, and CI fails on anything it would change. Run it after `scripts/sync_locales.py`, which writes long strings on one line.

## Releases

### When a release is cut

A release is cut for one of three reasons:

- a security fix;
- a defect in a version someone may have installed;
- a group of features or fixes that can be described to a user in one note.

Test-only, documentation, CI and internal refactor commits do not justify a release. They stay on `main` until the next one. Releases are batched, not put on a calendar, and are at least seven days apart; a security fix or a regression in the newest release may go out at once.

Versions are `MAJOR.MINOR.PATCH`: PATCH for fixes, MINOR for a batch of features and for leaving behind a Python that has reached its end of life, MAJOR for other changes that break existing setups. Do not turn every commit into a PATCH release.

Release notes are grouped from commit subjects by `scripts/changelog.sh`. Rewrite them for someone deciding whether to install: state what changes for the user, and leave out test, CI and internal entries. The workflow publishes the generated notes; the title and notes of a published release stay editable, even when the release is immutable, so correct them on the Release page after the publish. Releases and their assets are never deleted: an old package is the rollback path and a record of what shipped, and the README points only at the latest. Tags without a Release stay in the repository, because the tag ruleset refuses deletion and movement: `v3.14.0`, `v3.14.3`, `v3.14.4`, `v3.16.4`. A release that fails after tagging gets the next PATCH number.

Release from `main`, on a commit whose CI run is green. `scripts/make-release.sh` checks the branch, a clean tree and that `main` is where `origin/main` is, but not CI: the release workflow runs every check again on the tagged commit, and publishes nothing unless all of them pass.

Before the tag, rehearse with `gh workflow run release.yml` from `main`: every job runs except the publishing. A tag cannot be moved, so the rehearsal is the only way to see the packaging jobs before that number is spent.

1. Fetch the parameter data pack with `python scripts/fetch_param_i18n.py`; it verifies `param_i18n.lock` and extracts the GPL-3.0 pack into `param_i18n/`. Build the Windows package with `python scripts/build_package.py`, on Python 3.11 or newer. It writes a zip to `release/`. The package bundles the Python named by `PY_VER`: move it to a version python.org still builds for Windows when the current one stops getting them. The release workflow does the fetch itself from the pinned data release.
2. On a real Windows machine, run `python scripts/smoke_package.py release/<zip>`. It extracts the zip and checks the license texts, the REST API, the WebSocket, that a request from another origin or under another host name is rejected, and token login. CI runs the same on a hosted runner, and also builds the installer from that zip with `scripts/build_installer.py` (Inno Setup 6) and runs `smoke_package.py` on it: it installs for the current user into a folder of its own, runs the same checks there, uninstalls, and checks what is left. It refuses to run where Argus is already installed for that user.
3. Run `bash scripts/make-release.sh X.Y.Z`. It bumps the version, runs the frontend, unit and contract tests, commits, tags and pushes.
4. The tag starts `.github/workflows/release.yml`. It runs the whole of CI on the tagged commit, builds the zip, starts that zip on Windows with `scripts/smoke_package.py`, builds the installer from it and tests that the same way, and only then attests both and publishes the GitHub Release with `SHA256SUMS.txt`: about 30 minutes. A failed job publishes nothing. Rerun it from the Actions page if the failure was not the code's.
5. Repeat step 2 on the published zip and installer.

After a change to `release.yml`, rehearse it with `gh workflow run release.yml`: every job runs except the publishing.

## Work of Others

A contribution goes under the MIT license of this repository. Code, pictures and data that someone else made keep their own license: say where they come from in the PR, and list them in `THIRD_PARTY_NOTICES.md` with the license text in `LICENSES/`.

| What | Kept current by |
| --- | --- |
| Libraries in the web build | The build, which writes `dist/THIRD-PARTY-LICENSES.txt` from the bundle (`vite.config.ts`) |
| Libraries in the Windows package | `scripts/build_package.py`, which stops when a Python library has no license text |
| Credit of a map server | `src/lib/tileAttribution.ts`. `tests/test_contract_tile_attribution.py` fails when a tile source in `backend/tiles.py` has none |
| Parameter metadata and translations (GPL-3.0 data pack) | The public [argus-param-i18n](https://github.com/L-X-Yao/argus-param-i18n) releases, pinned by `param_i18n.lock` and fetched by `scripts/fetch_param_i18n.py` |

A new server that Argus reads goes in the table of `THIRD_PARTY_NOTICES.md`, and is asked under `USER_AGENT` from `backend/config.py`.

## Reporting Issues

- Bugs: [GitHub Issues](https://github.com/L-X-Yao/argus/issues)
- Feature requests: unlikely to be picked up, see Project Status in the README
- Security vulnerabilities: see `SECURITY.md`
