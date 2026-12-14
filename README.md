# Skill Updater for Codex

Find out which Codex skills have changed, what matters for your work and what deserves a closer review. Skill Updater compares installed skills with their GitHub sources, ranks updates by relevance and assesses installation risk separately. You choose which revisions to install. Each replacement starts with a backup.

**[Download the Windows x64 installer](https://github.com/asemiclab/skill-updater/releases/download/v2.3.2/Skill-Updater-2.3.2-Windows-x64.zip)** · [English release 2.3.2](https://github.com/asemiclab/skill-updater/releases/tag/v2.3.2) · [Manual setup ZIP](https://github.com/asemiclab/skill-updater/releases/download/v2.3.2/skill-updater-2.3.2.zip) · [MIT license](LICENSE)

## Install on Windows x64

1. Download the installer ZIP above. In File Explorer, right-click the file and choose **Extract All**.
2. Open the extracted folder and double-click **Skill-Updater-Setup.exe**.
3. Check the destination. Select **Install** or **Update** and wait for confirmation.
4. Restart Codex, open a new chat and send this message.

```text
$skill-updater Check for skill updates. Show the top three priorities, explain the risks and wait for my decision before installing anything.
```

Setup works offline and includes Python and Git for the current user. Checking for updates requires access to GitHub. If you only see source files, download the **Windows x64 installer** above.

The executable is unsigned. To check the integrity of the download, run this command in PowerShell from the download folder and compare the result with [SHA256SUMS.txt](SHA256SUMS.txt).

```powershell
Get-FileHash .\Skill-Updater-2.3.2-Windows-x64.zip -Algorithm SHA256
```

## Try it in Codex

| Goal | Example request |
| --- | --- |
| Prioritize work | Check the design profile and rank the three most useful updates. |
| Assess a change | Show what changed in the accessibility scripts and dependencies. Link to the diff. |
| Select updates | Install only the reviewed accessibility and seo revisions from the report. Show each result. |
| Undo a change | List the backups for seo and restore the previous version. |
| Diagnose problems | Check the dependencies of my installed skills and list missing commands. |
| Move to another computer | Inspect the skills I selected for personal data before exporting them. |

Use names from your own report. The profiles are `general`, `web`, `design`, `android` and `analytics`. A high-priority fix can also carry a high installation risk. A new outbound network call, for example, warrants review. Static checks cannot guarantee safety.

## Read the report

- **Update available** — review the exact revision, relevance and risk before selecting it.
- **Unknown source or failed check** — verify the upstream repository and network access. The current version remains unconfirmed.
- **Local changes** — preserve your edits and review the diff before replacing files.
- **Externally managed** — update through the original manager.

Checks do not install updates. Scheduled checks require separate configuration. You can also pin a skill, skip a revision, recover an interrupted update or transfer selected skills in a ZIP.

## Files and backups

The data directory is `CODEX_HOME`, which defaults to `~/.codex`. A fresh installation uses `skills/skill-updater` under that directory. Setup also detects an existing copy in `~/.agents/skills`. Private tools live in `skill-updates/.runtime/2.3.2`. Backups and receipts live together in `skill-updates/<skill-name>`. Keep the receipts with their backups.

## Manual installation and diagnostics

For macOS, Linux or an existing Python environment, download the [skill ZIP](https://github.com/asemiclab/skill-updater/releases/download/v2.3.2/skill-updater-2.3.2.zip). Install Python 3.12 or later and Git. For a fresh install, extract the `skill-updater` directory into `$CODEX_HOME/skills` or `~/.codex/skills`. Check that the resulting path ends in `skills/skill-updater/SKILL.md`, then restart Codex.

On macOS or Linux, run `python3 -B scripts/manage.py check --profile web` from the skill folder. For PowerShell diagnostics, open the folder containing `install.ps1` and run the following commands.

```powershell
.\install.ps1 -CheckOnly
.\install.ps1 -Arguments @('check','--profile','design')
```

See the [command guide](skill-updater/SKILL.md) and [built-in source catalog](skill-updater/scripts/sources.json). Use a newer skill-only ZIP for `self-update`. The English and [Russian editions](https://gitverse.ru/asemiclab/skill-updater) have separate checksums. Setup protects an existing installation against replacement by a different package with the same version.

## Build and test

Run `python -B -m unittest discover -s skill-updater/tests -q` from the repository root. Building the installer requires Windows x64, the .NET Framework 4.x C# compiler, Python 3.12+ and Pillow.

1. Create `setup-2.3/dependencies`.
2. Save [Python 3.14.11 embeddable x64](https://www.python.org/ftp/python/3.14.11/python-3.14.11-embed-amd64.zip) as `python.zip` and [MinGit 2.56.1.2 x64](https://github.com/git-for-windows/git/releases/download/v2.56.1.windows.2/MinGit-2.56.1.2-64-bit.zip) as `git.zip` in that directory.
3. Run `python setup-2.3/build.py`. The script checks the dependency hashes and writes the Windows ZIP to the repository root.
4. Run `python setup-2.3/verify.py` to test setup in a temporary directory. To also test upgrade and rollback, save the [previous skill ZIP](https://github.com/asemiclab/skill-updater/releases/download/v2.3.1/skill-updater-2.3.1.zip) as `backup-before-2.3/skill-updater.zip`.

## License

[MIT](LICENSE) · Copyright (c) 2026 Asemic Lab. Bundled third-party components retain [their own licenses](THIRD_PARTY_NOTICES.md).
