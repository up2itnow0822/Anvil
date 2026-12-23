"""Write local setup instructions for the release archives."""
from __future__ import annotations


CLAUDE = "claude-plugin"
DESKTOP = "claude-desktop"
CHATGPT = "chatgpt-plugin"
CODEX = "codex-mcp-plugin"
TITLES = {
    CLAUDE: "Claude Code",
    DESKTOP: "Claude Desktop",
    CHATGPT: "ChatGPT skills bundle",
    CODEX: "Codex CLI",
}
PURPOSE = {
    CLAUDE: "The Claude Code plugin provides 11 engineering skills, three specialist agents, lifecycle hooks and eight local MCP tools.",
    DESKTOP: "The Claude Desktop extension provides Anvil's eight local MCP tools. It omits plugin skills, specialist agents and hooks.",
    CHATGPT: "This bundle provides 11 engineering skills for local inspection and a local CLI. It omits MCP registration and hooks.",
    CODEX: "The Codex CLI plugin provides 11 engineering skills and eight local MCP tools. It omits lifecycle hooks.",
}
PREREQUISITES = {
    CLAUDE: "Install Python 3.9 or later and a Claude Code CLI with local plugin marketplace support.",
    DESKTOP: "Make Python 3.9 or later available as `python3` to Claude Desktop. To use the MCP tools, use an installation that allows local extensions.",
    CHATGPT: "To run the local CLI, install Python 3.9 or later and use a POSIX shell.",
    CODEX: "Install Python 3.9 or later and a Codex CLI with local plugin marketplace support.",
}
CLAUDE_SETUP = '''Register the extracted folder and install Anvil in your user profile. Keep the folder at this path while the marketplace is registered.

```sh
claude plugin marketplace add "$PWD" --scope user
claude plugin install anvil@anvil-marketplace --scope user
```
'''
CODEX_SETUP = '''Register the extracted folder and install Anvil. Keep the folder at this path while the marketplace is registered.

```sh
codex plugin marketplace add "$PWD"
codex plugin add anvil@anvil-local
```
'''
DESKTOP_SETUP = "Open the original `.mcpb` file with Claude Desktop to install the local extension. Use the extracted copy for the command-line check.\n"
CHATGPT_SETUP = "Read the workflows under `skills/` and run the CLI from the extracted folder. This setup uses the local files without registering a marketplace.\n"
SETUP = {CLAUDE: CLAUDE_SETUP, DESKTOP: DESKTOP_SETUP, CHATGPT: CHATGPT_SETUP, CODEX: CODEX_SETUP}
UNINSTALL = {
    CLAUDE: """Remove the plugin, then unregister the marketplace if you no longer use it.

```sh
claude plugin uninstall anvil@anvil-marketplace --scope user
claude plugin marketplace remove anvil-marketplace
```
""",
    DESKTOP: "Remove Anvil under **Settings → Extensions** in Claude Desktop. You can also delete any separately extracted copy.\n",
    CHATGPT: "Remove the extracted folder when you finish using it.\n",
    CODEX: """Remove the plugin, then unregister the marketplace if you no longer use it.

```sh
codex plugin remove anvil@anvil-local
codex plugin marketplace remove anvil-local
```
""",
}
DOCTOR = """From the extracted folder on macOS or Linux, run the local check. If your extractor dropped executable permissions, first run `chmod +x ./bin/anvil ./scripts/*.sh`.

```sh
./bin/anvil doctor
```
"""


def readme(edition: str, version: str) -> bytes:
    return f"""# Anvil for {TITLES[edition]}

Version `{version}`

{PURPOSE[edition]}

## Prerequisites

{PREREQUISITES[edition]}

## Setup

On macOS or Linux, start in this extracted folder. Use `unzip` so the
launchers keep their executable permissions.

{SETUP[edition]}
{DOCTOR}
## Uninstall

{UNINSTALL[edition]}
## Release evidence

Run the bundled CLI from your project using its absolute path. The
`uat init` command resumes an existing acceptance run.
Before starting a fresh run, stop all writers and archive the existing
`uat/ledger.json` and any `uat/UAT-LOG.md` together outside the checkout.
Preserve `uat/evidence/` and verify the archive before running init again.

[Release notes](CHANGELOG.md) · [License](LICENSE)
""".encode("utf-8")


def _guide_section(edition: str, version: str) -> str:
    title = TITLES[edition]
    base = f"anvil-{edition}-v{version}"
    artifact = f"{base}.mcpb" if edition == DESKTOP else f"{base}.zip"
    alternate = (
        f" The `{base}.plugin` contains the same files and can be extracted with the same command."
        if edition == CLAUDE else ""
    )
    directory = f"Anvil for {title}"
    return f"""## {title}

{PURPOSE[edition]} {PREREQUISITES[edition]}{alternate}

```sh
unzip -q "{artifact}" -d "{directory}"
cd "{directory}"
```

{SETUP[edition]}
{DOCTOR}
### Uninstall

{UNINSTALL[edition]}"""


def upload_guide(version: str) -> str:
    intro = f"""# Anvil v{version} local setup

On macOS or Linux, start in the folder containing the downloaded archives.
Use `unzip` to extract into a new folder and preserve the stored executable
permissions. Choose the section for your bundle.
"""
    sections = (_guide_section(edition, version) for edition in (CLAUDE, DESKTOP, CHATGPT, CODEX))
    return "\n".join((intro, *sections))
