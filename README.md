# Plex Library Cleaner

A free Windows app that safely removes duplicate movies and TV episodes, and empty folders, from a Plex library.

> **Test version.** It has mostly been tested on made-up videos. Start with two or three files and check them in Plex before you do more.

Finds the same movie or episode saved twice, keeps the highest-resolution copy (then the biggest file), and lets you approve everything first. It checks the video itself, not just the name, so a wrongly numbered episode is caught instead of deleted. Everything stays on your PC.

![The list of duplicates, with sure matches ticked and doubtful ones in yellow](screenshot-list.png)

## Features

- **Finds duplicates by name**, even when the folders and file names are laid out differently
- **Checks the pictures**, so two different episodes with the same number are caught
- **Compares side by side**, with Play buttons for both copies
- **Undo**: files go to a holding folder first, and you can put them back
- **Finds empty folders** with only leftovers like `.nfo` files in them

## Install

**You need:** [Python 3](https://www.python.org/downloads/) and [FFmpeg](https://ffmpeg.org/download.html) (`ffmpeg.exe`). Windows only.

Press **Code > Download ZIP** above and extract it.

## How to use it

1. Double-click `Library Cleaner.bat` and pick your folders.
2. **Scan** lists possible duplicates. Files that are exactly the same are marked right away.
3. **Check pictures** compares the rest by looking at the video itself. It copes with different quality, longer intros and extra scenes.
4. Double-click a row to see both copies side by side, with a **Play** button for each.
5. **Tick the sure ones**, then **Remove ticked...**. Files move to a `Library Cleaner holding` folder next to your library.
6. Check Plex, then open **Holding folder...** to put files back or empty it for good. Space is freed when you empty it.

![Two copies compared at the same five moments](screenshot-compare.png)

*The pictures use made-up test videos.*

## How the picture check works

It takes a 10-second clip from five places in one copy, shrinks it to tiny gray pictures, and searches the other copy for the same scene. Because each place is searched for separately, the two copies don't have to line up. If at least four of the five are found, the pair is marked **Verified**.

## Good to know

- Yellow rows need a look first. They are never ticked for you.
- A row stays yellow if the copy to remove has an extra audio language, is a different cut, or is more than 90 seconds longer.
- Files changed in the last hour, unfinished downloads, and names it can't read clearly are skipped.
- Sonarr or Radarr may download something again if you remove the copy they track.
- The holding folder must not be inside a Plex library.

## Problems or ideas

Open an [issue](../../issues) and say what you did and what happened. Please take out anything private first.

## License

[MIT](LICENSE): free to use, change and share. It comes with no warranty.

Made with [Claude](https://claude.ai).
