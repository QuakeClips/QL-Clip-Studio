# QL Clip Studio

A free Windows app for Quake Live demos. It finds the good moments, records them as real gameplay with WolfcamQL, and joins them into a video with music. Your demos and videos stay on your PC.

Created by QuakeClips. Version 0.28.1.

## What it does

- **Best plays:** multikills, pixel rails, rail streaks, one-sided LG fights, last one standing, and more, with filters by weapon, kind and player
- **Edit:** clips and song on one time scale, with trimming and cuts on the beat
- **Stats:** K/D, wins, accuracy by weapon, maps and opponents
- **Chat:** search what was written in your demos
- **Suspicious moments:** plays that look unusual, to be watched by a person

## About suspicious moments

What the app shows is a reason to look at a play, **never proof of cheating**. The checks were tried with aim help planted into real recordings, not on proven cheaters, and have not been validated on new demos yet. Do not ban or accuse anybody because of this list.

## What goes over the internet

The app itself runs on your PC, and no demo, result or video is sent anywhere. It does go online for this:

- **Install everything** gets Python parts from PyPI, and WolfcamQL from its page on GitHub.
- **Look up players online** (Settings) is **on** when you first start the app. When you look at a player, it asks steamcommunity.com for the current profile name, and qlstats.net for the rating and earlier names. Only the Steam ID is sent, and as with any website, they see your IP address. Switch it off to keep the app from asking.
- Links to player pages open in your browser when you click them.

## The older analyzer

`app/analyzer/` is an older program that reads the demos for this app. It can also write reports of its own, which the app does not use, and it knows labels for players in a file `players.txt`. The app never writes such a label and does not need any. If you write one by hand: "trusted" and "cleared" are **your word, not a finding**. They only change whom the older analyzer compares others with, and keep the app from suggesting that player on its own. The newer checks (`app/detect.py` and what it uses) do not look at them, and nobody is ever taken for proven clean.

## Install

Download the zip from Releases, unzip it, and open `QL Clip Studio.exe`. It needs 64-bit Windows and Quake Live. On first start, press **Install everything**.

## Run it from the source

Python 3.11 or newer:

```
pip install numpy pillow imageio-ffmpeg
python app/studio.py
```

Tests, which need no demos:

```
python -m unittest discover -s tests
```

Make the zip:

```
python build.py --launcher "QL Clip Studio.exe"
```

## What is where

| Folder | |
| --- | --- |
| `app/` | The app: Python and one page, `ui.html` |
| `app/analyzer/` | Reads demos |
| `launcher/` | The small Windows program that starts the app |
| `native/` | The programs that read demos, built on [Uber Demo Tools](https://github.com/mightycow/uberdemotools) |
| `tests/` | Tests |
| `build.py`, `build_files.json` | Makes the zip, and the list of what may be in it |

## Help

See [CONTRIBUTING.md](CONTRIBUTING.md). License: GPL v2, see [LICENSE](LICENSE). Quake Live belongs to id Software. This project has nothing to do with them, and no game files are in here.
