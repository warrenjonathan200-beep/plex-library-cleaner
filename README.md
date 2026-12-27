# Plex Library Cleaner

A free Windows app that safely removes duplicate movies and TV episodes, broken files and empty folders from a Plex library.

> **Start small.** It has been used on one real library of about 4,700 videos, plus made-up test videos. Remove two or three files first and check them in Plex before you do more.

Finds the same movie or episode saved twice, keeps the highest-resolution copy (then the biggest file), and lets you approve everything first. A broken copy is never kept over one that works. It checks the video itself, not just the name, so a wrongly numbered episode is caught instead of deleted. Everything stays on your PC.

![The list of duplicates, with sure matches ticked and doubtful ones in yellow](screenshot-list.png)

## Features

- **Finds duplicates by name**, even when the folders and file names are laid out differently
- **Checks the pictures**, so two different episodes with the same number are caught
- **Finds broken files**: downloads that never finished or have parts missing, even when there is only one copy
- **Compares side by side**, with Play buttons for both copies
- **Handles a lot at once**: show one type, like broken copies, and tick them all
- **Undo**: files go to a holding folder first, where you can search for them and put them back
- **Finds empty folders** with only leftovers like `.nfo` files in them

## Install

**You need:** [Python 3](https://www.python.org/downloads/) and [FFmpeg](https://ffmpeg.org/download.html) (`ffmpeg.exe`). Windows only.

Press **Code > Download ZIP** above and extract it.

## How to use it

1. Double-click `Library Cleaner.bat` and pick your folders.
2. **Scan** lists possible duplicates. Files that are exactly the same are marked right away.
3. **Check pictures** compares the rest by looking at the video itself. It copes with different quality, HDR, black bars and longer intros. You can stop at any time, and finished checks are remembered.
4. Double-click a row to see both copies side by side, with a **Play** button for each.
5. **Tick the sure ones**, or pick a type in the **Show** list and press **Tick all shown**. Then press **Remove ticked...**. Files move to a `Library Cleaner holding` folder next to your library.
6. Check Plex, then open **Holding folder...** to put files back or empty it for good. Space is freed when you empty it.

**Other buttons**

- **Find broken files** checks every video and saves the names in `broken_files.txt`, so you know what to download again.
- **Swap** keeps the other copy of the selected pair instead.
- **Keep both** stops the selected pair from showing up in later scans.

![Two copies compared at the same five moments](screenshot-compare.png)

*The pictures use made-up test videos.*

## How the picture check works

It takes a short clip from five places in one copy, shrinks it to tiny gray pictures, and looks for the same scene in the other copy. It tries the likely spot first and searches wider if that misses. If at least four of the five are found, the pair is marked **Verified**. If it isn't clear, it looks at up to nine places.

It also watches how the clips line up. If the gap between the copies jumps around, scenes were added or removed, so the row stays yellow as a different cut.

## Good to know

- Yellow rows need a look first. They are never ticked for you.
- A row stays yellow if the copy to remove has an extra audio language, is a different cut, or is more than 90 seconds longer.
- Broken files are found by testing spots spread through each video, so very small damage can be missed.
- If both copies are broken, removing that row removes both.
- Files changed in the last hour, unfinished downloads, and names it can't read clearly are skipped.
- If you remove the copy Sonarr or Radarr tracks, they may download it again or stop monitoring it.
- The holding folder must not be inside a Plex library.

## Problems or ideas

Open an [issue](../../issues) and say what you did and what happened. Please take out anything private first.

## License

[MIT](LICENSE): free to use, change and share. It comes with no warranty.
