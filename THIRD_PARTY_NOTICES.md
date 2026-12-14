# Third-party notices

The [MIT license](LICENSE) covers the original Skill Updater code and documentation. The Windows installer bundles the following independent tools in their original archives. The skill-only ZIP does not bundle these runtimes.

| Component | License and source | License files after installation |
| --- | --- | --- |
| CPython 3.14.11 embeddable x64 | [Python license and notices](https://docs.python.org/3/license.html) · [Source](https://github.com/python/cpython/tree/v3.14.11) | `python/LICENSE.txt` |
| MinGit 2.56.1.2 x64 | [Git for Windows, GPL v2](https://github.com/git-for-windows/git/blob/v2.56.1.windows.2/COPYING) · [Git source](https://github.com/git-for-windows/git/tree/v2.56.1.windows.2) · [Packaging scripts](https://github.com/git-for-windows/build-extra) | `git/LICENSE.txt`, `git/ucrt64/share/licenses/` and accompanying notices |

Paths are relative to `skill-updates/.runtime/2.3.2` under the Codex data directory. MinGit includes additional components with individual licenses. See the [upstream distribution](https://github.com/git-for-windows/git/releases/tag/v2.56.1.windows.2) and the [pinned archive hashes](setup-2.3/build.py).
