# Installation and distribution

## Purpose
Install, launch, upgrade and package Anvil for each supported host.

## Ownership
This directory owns install targets, platform shims and archive contents. The repository root owns the manifests and CLI entry point.

## Local Contracts
- Preserve persistent data across upgrades and ordinary uninstall. Keep unrelated user tools intact.
- Validate the staged bundle and retained SQLite health before a doctor-assisted swap. Both installers use the staged runtime's `verify_retained_state` for retained databases.
- Use `verify_doctor.py` to require a complete report for the intended full bundle, native host and data path before accepting success. Standalone diagnostics must fail if the installation is missing or too old to report the selected host. Use `bin/anvil doctor` for a checkout.
- `codex_bridge.py` manages only links to the installed skills. Archive an old single-file copy outside discovery only if installation metadata and bytes match. Preserve other entries.
- Keep staging directories and previous workspace installations out of the copied bundle.
- Exclude source-root `dist/` release outputs and `tests/analyzers/node_modules/` from full installs and upgrades. Keep source outputs, lockfiles and unrelated paths intact.
- Resolve Python with a minimal PATH. Keep launcher diagnostics off protocol stdout.
- Load CLI, MCP and hook modules from the launcher's own bundle while preserving the caller's working directory. Another checkout in that directory must not supply the runtime.
- Keep archive layouts aligned with `server/engines/doctor_layout.py`. Only the ChatGPT archive omits local MCP. Only the two Claude plugin archives ship hooks.
- Generate each archive's local README and `UPLOAD-GUIDE.md` from `_dist_docs.py`. Ship the self-contained local marketplace in the Claude plugin archives and the separate Codex catalog only in the Codex ZIP. Both CLI hosts install directly from an extracted release archive.
- Keep runtime dependencies of each bundled entry point executable after extraction.
- Build distribution archives only when the three host manifests, Anvil's local Claude marketplace entry, and the runtime source declare the same valid version as the loaded builder.
- Filter directory names relative to the source checkout. Check declared inputs and required runtime imports. Stage all five archives and validate each edition, including applicable Windows launchers, before copying to the requested output. A validation failure must leave prior files intact.
- Use `_dist_validate.py` for time-limited checks with disposable state. Check declared imports and symbols once per distinct runtime. Run the native doctor for each distinct edition and archive digest. Require its version, paths, applicable MCP tools and hook events. Check HTTP launcher help on POSIX. Preserve LF and Unix executable bits for shell launchers on Windows builds.
- Use `_dist_outputs.py` for all seven outputs. Reject links and nonregular targets. Stage files and backups on the destination filesystem under an exclusive `.anvil-publish` directory. Replace checksums last. Roll back replacement failures and preserve recovery files if restoration fails. Never remove another build's staging directory.
- On Windows, use the resolved Python executable for MCP and the host's native shell for hooks. Keep installed paths independent of the working directory and write rewritten JSON as UTF-8 without a BOM.
- Keep Windows upgrade validation in the staging directory. Run `run-cli.cmd`, `run-hook.cmd`, and `run-mcp.cmd` through their shared `run-python.cmd` launcher.

## Work Guidance
Use disposable homes and source copies for installer checks.

## Verification
Run the installer and distribution test modules, `python3 scripts/build-dist.py` and the installed doctor in an isolated home.

## Child DOX Index
No child boundaries.
