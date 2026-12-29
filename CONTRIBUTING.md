# Helping with QL Clip Studio

1. Open an issue first for anything bigger than a small fix, so that nobody works for nothing.
2. Fork the repository, make a branch, and change one thing at a time.
3. Run `python -m unittest discover -s tests`, and add a test for what you fixed.
4. Open a pull request that says what changes for the person who uses the app.

Every change is looked at before it gets in, and some will be turned down. Please do not take that badly.

**Never put these in an issue, a pull request or a test:**

- demos, videos, maps, music or files of the game
- names or Steam IDs of players, and no accusations against anybody
- your own Windows user name or folders. "Copy problem details" in the app leaves these out

A new file in `app/`, `native/` or `launcher/` also has to go on the list in `build_files.json`: `null` for a text, its SHA-256 for a program or an archive. `python build.py --check` says whether everything is as it should be. A new launcher needs its SHA-256 there as well (`QL Clip Studio.exe`), otherwise no zip is made.

Changes to the checks for suspicious moments need numbers: how many more people would be listed, and measured on what.
