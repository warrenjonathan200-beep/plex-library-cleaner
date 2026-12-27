"""Library Cleaner - finds duplicate movies/episodes and empty folders. Nothing moves until you tick and confirm,
and removed files wait in a holding folder until you empty it.
Runs only on this computer. Nothing is sent anywhere."""
import os, re, sys, time, json, queue, shutil, threading, subprocess
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor

HERE = os.path.dirname(os.path.abspath(__file__))
SETTINGS = os.path.join(HERE, "settings.json")
HOLD_NAME = "Library Cleaner holding"            # made next to your library folders, on the same drive
MOVIES = SHOWS = ""; FFMPEG = "ffmpeg"
DOWNLOADS = {"tv", "downloads", "torrents", "complete", "completed"}   # a copy in one of these is kept only if it is better

def load():
    global MOVIES, SHOWS, FFMPEG
    try:
        with open(SETTINGS, encoding="utf-8") as f: d = json.load(f)
    except (OSError, ValueError): d = {}
    MOVIES, SHOWS = d.get("movies", ""), d.get("shows", "")
    near = [os.path.join(HERE, "ffmpeg.exe"), os.path.join(HERE, "ffmpeg")]
    FFMPEG = next((p for p in [d.get("ffmpeg", "")] + near if p and os.path.isfile(p)), None) or shutil.which("ffmpeg") or ""

def save():
    with open(SETTINGS, "w", encoding="utf-8") as f: json.dump(dict(movies=MOVIES, shows=SHOWS, ffmpeg=FFMPEG), f, indent=2)

def roots(): return [r for r in (MOVIES, SHOWS) if r]

def holds():
    return list(dict.fromkeys(os.path.join(os.path.dirname(r), HOLD_NAME) for r in roots()))

def hold_for(path):
    n = os.path.normcase(os.path.abspath(path))
    for r in roots():
        if n.startswith(os.path.normcase(os.path.abspath(r)) + os.sep): return os.path.join(os.path.dirname(r), HOLD_NAME)
    raise OSError("it is outside the library folders")

def folder_problem(movies, shows):
    """Why these two folders can't be used, or None."""
    a, b = (os.path.normcase(os.path.abspath(x)) if x else "" for x in (movies, shows))
    if not a and not b: return "Pick a movies folder, a shows folder, or both."
    for x in (a, b):
        if x and os.path.dirname(x) == x: return "Pick a folder inside the drive, not the whole drive."
    if a and b and (a == b or a.startswith(b + os.sep) or b.startswith(a + os.sep)): return "Movies and shows need two separate folders."

LOG = os.path.join(HERE, "deleted_log.txt")
QUIET = getattr(subprocess, "CREATE_NO_WINDOW", 0) | getattr(subprocess, "BELOW_NORMAL_PRIORITY_CLASS", 0)   # Plex goes first
VIDEO = {".mkv", ".mp4", ".avi", ".m4v", ".mov", ".wmv", ".ts", ".m2ts", ".mpg", ".mpeg", ".webm", ".flv", ".vob", ".iso", ".divx", ".ogm", ".3gp", ".img", ".mts", ".rmvb", ".strm"}
JUNK = {".nfo", ".txt", ".jpg", ".jpeg", ".png", ".tbn", ".url", ".srt", ".sub", ".idx", ".ass", ".ssa", ".vtt", ".sfv", ".md5", ".db", ".ini", ".xml", ".htm", ".html", ".ds_store", ".website", ".lnk"}
SIDE = {".nfo", ".jpg", ".jpeg", ".png", ".tbn", ".srt", ".sub", ".idx", ".ass", ".ssa", ".vtt"}
BUSY = (".!qb", ".part", ".crdownload", ".partial", ".tmp", ".aria2", ".parts")
SKIP_DIRS = {HOLD_NAME.lower(), "plex versions", "$recycle.bin", "system volume information", "@eadir"}
EXTRA_DIRS = {"extras", "extra", "featurettes", "featurette", "behind the scenes", "deleted scenes", "trailers", "trailer", "sample", "samples", "interviews", "scenes", "shorts", "other", "others", "bonus", "specials features", "special features"}
EXTRA_FILE = re.compile(r"(?i)(^(www[ ._])?(rarbg|yts|yify|etrg)[ ._]?(com|to|mx|ag|am|lt|bz)?$|\(sample\)$|-(trailer|sample|featurette|behindthescenes|deleted|interview|scene|short|other)$|^sample\b|[ ._-]sample$)")
EP = re.compile(r"(?i)(?<![a-z0-9])S(\d{1,4})[ ._-]*E(\d{1,4})((?:[ ._]*-?[ ._]*E\d{1,4}(?!\d))*)(?:-(\d{2,3})(?![\dpi]))?")
EPX = re.compile(r"(?i)(?<![a-z0-9])(\d{1,2})x(\d{2,3})(?![\dp])")
YEAR = re.compile(r"(?<!\d)((?:19|20)\d{2})(?![\dxpi])")
PART = re.compile(r"(?i)(?<![a-z])(?:cd|disc|disk|pt|part)[ ._-]?(\d{1,2})(?!\d)")
EDITION = re.compile(r"(?i)(?<![a-z])(extended|director'?s?[ ._]cut|unrated|uncut|theatrical|imax|remastered|final[ ._]cut|special[ ._]edition|ultimate|redux|noir|black[ ._]and[ ._]white|3d|h-?sbs|criterion|open[ ._]matte|despecialized|fan[ ._]?edit)(?![a-z])")
RES = re.compile(r"(?i)(?<!\d)(4320|2160|1440|1080|720|576|480|360)[pi](?![a-z])|(?<![a-z0-9])(4k|uhd)(?![a-z0-9])")
FRESH = 60 * 60          # files changed in the last hour are left alone

def norm(s):
    s = re.sub(r"\[[^\]]*\]|\{[^}]*\}", " ", s)
    s = s.lower().replace("&", " and ").replace("'", "").replace("\u2019", "")
    s = re.sub(r"[\W_]+", " ", s).strip()
    return re.sub(r"^(the|a|an) ", "", s)

def split_year(s):
    """title, year. The last year wins, so '2001 A Space Odyssey 1968' and 'Blade Runner 2049 2017' work."""
    for m in reversed(list(YEAR.finditer(s))):
        t = norm(s[:m.start()])
        if t: return t, m.group(1)
    return norm(s), ""

def edition(s): return tuple(sorted({re.sub(r"[\W_]+", "", m.group(1).lower()) for m in EDITION.finditer(s)}))

def identify(path, root, is_show):
    """What a video is: (kind, title, year, number, part, label) or None when the name doesn't say clearly."""
    rel = os.path.relpath(path, root).split(os.sep)
    stem = os.path.splitext(rel[-1])[0]
    if EXTRA_FILE.search(stem) or any(p.lower() in EXTRA_DIRS for p in rel[:-1]): return None
    m = EP.search(stem)
    x = None if m else (EPX.search(stem) if is_show else None)
    if m or x:
        if m:
            eps = [int(m.group(2))] + [int(n) for n in re.findall(r"\d+", m.group(3) or "")] + ([int(m.group(4))] if m.group(4) else [])
            num, start, end = (int(m.group(1)), tuple(eps)), m.start(), m.end()
        else: num, start, end = (int(x.group(1)), (int(x.group(2)),)), x.start(), x.end()
        head = stem[:start]
        title, year = split_year(head)
        if not title:                                     # "S01E02.mkv": the show's name is in the folder above
            for p in reversed(rel[:-1]):
                if re.match(r"(?i)^(season|series|staffel|s)[ ._-]*\d+$|^specials$", p): continue
                title, year = split_year(EP.split(p)[0]); break
        if not title: return None
        p = PART.search(stem[end:end + 60]) if re.search(r"(?i)[ ._-](cd|pt|part|disc)[ ._-]?\d+$", stem) else None
        return ("show", title, year, num, p.group(1) if p else "", f"{title.title()} S{num[0]:02}" + "".join(f"E{e:02}" for e in num[1]))
    if is_show: return None                               # episode number not clear: never guess
    title, year = split_year(stem)
    if not year and len(rel) > 1: title, year = split_year(rel[-2])
    if not title or not year: return None
    after = stem[stem.rfind(year) + 4:] if year in stem else stem
    p = PART.search(after)
    return ("movie", title, year, None, p.group(1) if p else "", f"{title.title()} ({year})")

class Vid:
    __slots__ = "path root size mtime ident res dur probed inode links langs ok".split()

def lp(p):
    return "\\\\?\\" + os.path.abspath(p) if os.name == "nt" and not p.startswith("\\\\") else p

def walk(root, errors):
    """Yields (folder, subfolders, files-with-stat). Never follows links."""
    stack = [root]
    while stack:
        d = stack.pop()
        subs, files, ok = [], [], True
        try:
            with os.scandir(lp(d)) as it:
                for e in it:
                    p = os.path.join(d, e.name)
                    try:
                        if e.is_symlink() or (hasattr(e, "is_junction") and e.is_junction()): files.append((e.name, p, None)); continue
                        if e.is_dir(follow_symlinks=False): subs.append((e.name, p))
                        else: files.append((e.name, p, e.stat(follow_symlinks=False)))
                    except OSError: ok = False
        except OSError: ok = False
        if not ok: errors.append(d)
        yield d, subs, files, ok
        stack += [p for n, p in subs if n.lower() not in SKIP_DIRS]

def probe(v):
    """Real picture height and length, read from the file itself."""
    v.probed, v.res, v.dur, v.langs = False, 0, 0, set()
    try:
        r = subprocess.run([FFMPEG, "-hide_banner", "-i", v.path], capture_output=True, timeout=60, stdin=subprocess.DEVNULL,
                           creationflags=QUIET)
        t = r.stderr.decode("utf-8", "replace")
        dims = [(int(a), int(b)) for l in t.splitlines() if "Video:" in l and "attached pic" not in l for a, b in re.findall(r"[ ,](\d{3,5})x(\d{3,5})(?=[ ,\[]|$)", l)[:1]]
        d = re.search(r"Duration: (\d+):(\d+):(\d+)", t)
        if dims:
            w, h = max(dims)
            v.res = tier(w, h); v.probed = True
        v.langs = {x.lower() for x in re.findall(r"Stream #\d+:\d+(?:\[\w+\])?\((\w{2,3})\): Audio", t)} - {"und"}
        if d: v.dur = int(d[1]) * 3600 + int(d[2]) * 60 + int(d[3])
    except Exception: pass
    if not v.res:
        m = RES.search(os.path.basename(v.path)) or RES.search(os.path.basename(os.path.dirname(v.path)))
        if m: v.res = int(m.group(1)) if m.group(1) else 2160

def healthy(v):
    """Can this copy be trusted? It must open, have a length, and not have holes: places with nothing but zeros, as in an unfinished or damaged file."""
    if not (v.probed and v.dur): return False
    try:
        holes = 0
        with open(lp(v.path), "rb") as f:
            for i in range(80):
                f.seek(max(0, (v.size - 65536) * i // 79)); d = f.read(65536)
                if not any(d):
                    holes += 1
                    if i == 0 or holes > 1: return False
        return True
    except OSError: return False

def tier(w, h):
    """Wide movies are cropped (1920x800 is still 1080p), so width counts too."""
    for t, tw in ((4320, 7600), (2160, 3800), (1440, 2500), (1080, 1880), (720, 1240)):
        if w >= tw or h >= t * 0.97: return t
    return 576 if h >= 560 else 480 if h >= 400 or w >= 700 else 360

def mins(n): return f"{n / 60:.0f} min" if n >= 90 else f"{n:.0f} sec"

def identical(a, b):
    """Same size to the byte, and the same contents at 8 places spread through the file."""
    if a.size != b.size or not a.size: return False
    try:
        with open(lp(a.path), "rb") as x, open(lp(b.path), "rb") as y:
            for i in range(8):
                at = max(0, (a.size - 262144) * i // 7); x.seek(at); y.seek(at)
                if x.read(262144) != y.read(262144): return False
        return True
    except OSError: return False

def lined_up(spots):
    """How the matching moments line up: "" when steady, "speed" when one copy just plays a little faster, "cut" when scenes were added or removed."""
    p = [(k, b - k) for b, k, ok in spots if ok]
    if len(p) < 3 or max(d for _, d in p) - min(d for _, d in p) <= 12: return ""
    n = len(p); mx, my = sum(x for x, _ in p) / n, sum(y for _, y in p) / n
    m = sum((x - mx) * (y - my) for x, y in p) / sum((x - mx) ** 2 for x, _ in p)
    return "speed" if abs(m) < .06 and max(abs(y - my - m * (x - mx)) for x, y in p) <= 5 else "cut"

def judge(row):
    """Decides if a pair is sure, and says why. Only identical files and picture-checked pairs can be sure."""
    bad, best = row["bad"], row["best"]
    if not best.ok: row["sure"], row["note"] = False, "BOTH COPIES ARE BROKEN. Removing this removes both, so you can download it again"; return
    if best.ident[0] == "movie" and best.dur < 40 * 60: row["sure"], row["note"] = False, f"The copy to keep is only {mins(best.dur)} long, so it may not be the movie"; return
    if not bad.ok: row["sure"], row["note"] = False, "The copy to remove is broken (won't open or has missing parts)"; return
    if row["exact"]:
        row["sure"], row["note"] = True, "Identical file" + (", listed twice (frees no space)" if row["same"] else ""); return
    warn = []
    extra = bad.langs - best.langs if best.langs else set()
    if extra: warn.append("the copy to remove has extra audio: " + ", ".join(sorted(extra)))
    if bad.dur and best.dur and bad.dur - best.dur > 90: warn.append(f"the copy to remove is {mins(bad.dur - best.dur)} longer")
    if edition(bad.path) != edition(best.path): warn.append("different version (extended, 3D...)")
    if not (bad.probed and best.probed): warn.append("could not read its quality")
    if row["pic"] is None:
        if row["mixed"]: warn.append("one name has no year")
        if bad.dur and best.dur and abs(bad.dur - best.dur) > max(90, 0.06 * max(bad.dur, best.dur)) and bad.dur < best.dur: warn.append("lengths differ")
        row["sure"], row["note"] = False, "Not picture-checked yet" + ("; " + "; ".join(warn) if warn else ""); return
    hit, n = row["pic"]
    if n < 3: row["sure"], row["note"] = False, "Could not compare the pictures" + ("; " + "; ".join(warn) if warn else ""); return
    if hit >= 3 and (hit >= n - 1 or n >= 8 and hit >= .75 * n): head, ok = f"Verified, pictures match ({hit} of {n})", True
    elif hit <= 1: head, ok = f"PICTURES DON'T MATCH ({hit} of {n}), probably different videos", False
    else: head, ok = f"Pictures only partly match ({hit} of {n})", False
    way = lined_up(row["spots"])
    if way == "speed": head += ", one just plays a little faster"; warn = [x for x in warn if "longer" not in x]
    if way == "cut": warn.append("scenes were added or removed, probably a different cut")
    row["sure"] = ok and not warn
    row["note"] = head + ("; but " + "; ".join(warn) if warn else "")

# ---- picture check: tiny grey pictures, so quality doesn't matter, and it searches for where the two copies line up
FPS, W, H, GW, GH, CLIP = 2, 160, 90, 16, 9, 10
FAST = ["-skip_loop_filter", "all", "-skip_frame", "noref", "-threads", "4"]     # skip work that tiny pictures don't need

def grab(path, start, secs, crop="", w=GW, h=GH):
    """Small grey frames, FPS a second."""
    r = subprocess.run([FFMPEG, "-v", "error", *FAST, "-ss", f"{max(0, start):.2f}", "-t", f"{secs:.2f}", "-i", path, "-map", "0:v:0", "-an", "-sn", "-dn",
                        "-vf", f"fps={FPS},{crop}scale={w}:{h}:flags=area,format=gray", "-f", "rawvideo", "-"], capture_output=True, timeout=600, stdin=subprocess.DEVNULL, creationflags=QUIET)
    d = r.stdout; return [d[i:i + w * h] for i in range(0, len(d) - w * h + 1, w * h)]

def quick(path, t):
    """One small grey frame near a moment: the nearest full picture in the file, so nothing else has to be decoded."""
    r = subprocess.run([FFMPEG, "-v", "error", "-skip_loop_filter", "all", "-skip_frame", "nokey", "-noaccurate_seek", "-ss", f"{max(0, t):.2f}", "-i", path, "-map", "0:v:0", "-an", "-sn", "-dn",
                        "-frames:v", "1", "-vf", f"scale={W}:{H}:flags=area,format=gray", "-f", "rawvideo", "-"], capture_output=True, timeout=120, stdin=subprocess.DEVNULL, creationflags=QUIET)
    return [r.stdout[:W * H]] if len(r.stdout) >= W * H else []

def area(v):
    """A crop that takes off black bars, judged from 10 moments across the whole video."""
    fr = []
    for k in range(10): fr += quick(v.path, v.dur * (.06 + .088 * k))
    if not fr: return ""
    rows = [y for y in range(H) if any(max(f[y * W:(y + 1) * W]) > 14 for f in fr)]
    cols = [x for x in range(W) if any(max(f[x::W]) > 14 for f in fr)]
    if not rows or not cols: return ""
    t, l = min(rows[0], H - 1 - rows[-1]), min(cols[0], W - 1 - cols[-1]); b, r = H - t, W - l      # real bars are the same on both sides; dark scenes aren't
    if b - t < H * .5 or r - l < W * .5 or (b - t > H - 3 and r - l > W - 3): return ""
    return f"crop=iw*{(r - l) / W:.4f}:ih*{(b - t) / H:.4f}:iw*{l / W:.4f}:ih*{t / H:.4f},"

def sig(frames):
    """Each frame as a short list of numbers with brightness and contrast evened out. None for blank frames."""
    out = []
    for f in frames:
        m = sum(f) / len(f); v = [x - m for x in f]; e = sum(x * x for x in v) ** .5
        out.append([x / e for x in v] if e > 6 * len(v) ** .5 else None)
    return out

def slide(a, b):
    """Best place of clip a inside b: (score, frame index). 1.0 = the same pictures."""
    best = (-1.0, 0); use = [i for i, x in enumerate(a) if x]
    if len(use) < len(a) * .5: return best
    for o in range(0, len(b) - len(a) + 1):
        t = n = 0
        for k, i in enumerate(use):
            y = b[o + i]; n += 1
            if y: t += sum(p * q for p, q in zip(a[i], y))
            if k == 4 and t < 2.2: break                       # clearly not here
        else:
            if t / n > best[0]: best = (t / n, o)
    return best

BIG = (64, 36)                                             # a little more detail, so parts of the picture can be compared
VIEWS = [None, (.745, 1), (.79, 1), (1, .75)]             # whole picture, or only the middle of it, up-down or side to side

def ranks(f):
    """The picture as an order from dark to bright, which 4K HDR colors and dark copies don't change much."""
    o = sorted(range(len(f)), key=f.__getitem__); out = [0.0] * len(f); i = 0
    while i < len(o):
        j = i
        while j + 1 < len(o) and f[o[j + 1]] == f[o[i]]: j += 1
        for k in range(i, j + 1): out[o[k]] = (i + j) / 2
        i = j + 1
    return out

def even(v, least):
    m = sum(v) / len(v); v = [x - m for x in v]; e = sum(x * x for x in v) ** .5
    return [x / e for x in v] if e > least else None

def shrink(f, view):
    """The middle part of a bigger frame, made as small as the others."""
    w, h = BIG; vh, vw = view or (1, 1); y0, x0 = h * (1 - vh) / 2, w * (1 - vw) / 2; out = []
    for gy in range(GH):
        ya = y0 + gy * h * vh / GH; yb = max(int(ya) + 1, round(y0 + (gy + 1) * h * vh / GH))
        for gx in range(GW):
            xa = x0 + gx * w * vw / GW; xb = max(int(xa) + 1, round(x0 + (gx + 1) * w * vw / GW)); t = c = 0
            for y in range(int(ya), min(yb, h)):
                q = f[y * w + int(xa):y * w + min(xb, w)]; t += sum(q); c += len(q)
            out.append(t / c)
    return out

def closer(a, b):
    """A second look at clip a inside clip b: by order of brightness, and for copies that show more or less of the picture."""
    A, B = {}, {}; best = (-1.0, 0)
    for va, vb in [(None, None)] + [(None, v) for v in VIEWS[1:]] + [(v, None) for v in VIEWS[1:]] + [(VIEWS[1], VIEWS[1])]:
        for store, fr, v in ((A, a, va), (B, b, vb)):
            if v not in store:
                small = [shrink(f, v) for f in fr]
                store[v] = [even(ranks(x), 0) if even(x, 3 * len(x) ** .5) else None for x in small]
        got = slide(A[va], B[vb])
        if got[0] > best[0]: best = got
        if best[0] >= .95: break
    return best

def keyed(path, t, secs, crop="", w=GW, h=GH):
    """Small grey frames from the full picture just before t, so nothing before it has to be decoded. Returns (where it really started, frames)."""
    r = subprocess.run([FFMPEG, "-hide_banner", "-nostats", *FAST, "-noaccurate_seek", "-ss", f"{max(0, t):.2f}", "-copyts", "-i", path, "-map", "0:v:0", "-an", "-sn", "-dn",
                        "-vf", f"showinfo=checksum=0,setpts=PTS-STARTPTS,fps={FPS},{crop}scale={w}:{h}:flags=area,format=gray", "-frames:v", str(int(secs * FPS)), "-f", "rawvideo", "-"],
                       capture_output=True, timeout=120, stdin=subprocess.DEVNULL, creationflags=QUIET)
    m = re.search(rb"pts_time:\s*(-?[\d.]+)", r.stderr); d = r.stdout; z = w * h
    return (float(m[1]), [d[i:i + z] for i in range(0, len(d) - z + 1, z)]) if m else (t, [])

def moves(a, need):
    """Enough real pictures in it, and something changes, so it can't match by luck."""
    return sum(x is not None for x in a) >= need and any(sum(p * q for p, q in zip(x, y)) < .97 for x, y in zip(a, a[1:]) if x and y)

STRONG, WEAK = .88, .85  # for closer(): to line two copies up at first, and at a place where they already lined up

def compare(bad, best, stop=lambda: False):
    """Looks at 5 moments, or 9 when it is not clear. Each is a short clip from the copy to keep (the bigger file, so as little of it as possible is read),
    then found in the other copy, wherever it is. Returns (matches, looked at, spots)."""
    if not (bad.dur and best.dur) or min(bad.dur, best.dur) < 60: return 0, 0, []
    diff = bad.dur - best.dur; reach = min(420, 100 + abs(diff)); shift = None; hits = n = 0; spots = []; box1, box2 = area(best), area(bad)
    for p in (.3, .5, .7, .85, .14, .4, .6, .22, .78):
        if n >= 5 and (hits <= 1 or hits >= n - 1) or n >= 3 and not hits: break      # already clear; otherwise look at 4 more moments
        if stop(): return None
        t = best.dur * p
        # quick way: 3 seconds, looked for only where it should be
        at, fr = keyed(best.path, t, 3, box1, *BIG); a = sig([shrink(f, None) for f in fr])
        if len(a) == 3 * FPS and moves(a, 5):
            room = 6 if shift is None else 1.5; done = False
            for s in ([shift] if shift is not None else [0] if abs(diff) < 6 else [0, diff]):
                start = max(0, at + s - room); hay = grab(bad.path, start, 3 + 2 * room, box2, *BIG); sc, o = slide(a, sig([shrink(f, None) for f in hay])); need = .92
                if sc < need: sc, o = closer(fr, hay); need = STRONG if shift is None else WEAK
                if sc >= need:
                    n += 1; hits += 1; shift = start + o / FPS - at; spots.append((at + shift + 1.5, at + 1.5, True)); done = True; break
            if done: continue
        # careful way: 10 seconds, and a wide search if the likely places miss
        for nudge in (0, 25, -25):                             # skip black or plain moments
            if stop(): return None
            t = best.dur * p + nudge; a = sig(grab(best.path, t, CLIP, box1))
            if moves(a, CLIP * FPS * .6): break
        else:
            if sum(x is not None for x in a) < CLIP * FPS * .5: continue
        n += 1; found = (-1.0, t)
        tries = ([(t + shift - 6, CLIP + 12)] if shift is not None else []) + [(t + diff / 2 - reach, CLIP + 2 * reach)]
        for start, secs in tries:
            if stop(): return None
            start = max(0, start); sc, o = slide(a, sig(grab(bad.path, start, secs, box2)))
            if sc > found[0]: found = (sc, start + o / FPS)
            if sc >= .88: break
        ok = found[0] >= .88
        if ok: hits += 1; shift = found[1] - t
        spots.append(((found[1] if ok else t + (shift or 0)) + CLIP / 2, t + CLIP / 2, ok))
    return hits, n, sorted(spots)

# finished picture checks are remembered, so closing the program never loses them
CHECKS = os.path.join(HERE, "picture_checks.json")
PAIRS = 2                # pairs checked at the same time
lock = threading.Lock()

def pair_key(a, b): return "|".join(f"{v.path}|{v.size}|{int(v.mtime)}" for v in (a, b))

def load_checks():
    try:
        with open(CHECKS, encoding="utf-8") as f: d = json.load(f)
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError): return {}

def save_check(row):
    """Only clear results are kept. One that could not be compared is tried again next time."""
    if row["pic"][1] < 3: return
    with lock:
        d = load_checks(); d[pair_key(row["bad"], row["best"])] = [row["pic"], row["spots"], 2]
        try:
            with open(CHECKS + ".new", "w", encoding="utf-8") as f: json.dump(d, f)
            os.replace(CHECKS + ".new", CHECKS)
        except OSError: pass

def recall(row, d):
    try:
        pic, spots, *v = d[pair_key(row["bad"], row["best"])]
        hit, n = pic
        if not v and hit < n - 1: return                       # an older, stricter check that wasn't clear: look again
        row["pic"], row["spots"] = (int(hit), int(n)), [(float(a), float(b), bool(c)) for a, b, c in spots]
    except (KeyError, TypeError, ValueError): pass

GROUPS = [("sure", "Sure dupes"), ("broken", "Broken copies, the kept one works"), ("warn", "Pictures match, but read the note"), ("cut", "Probably a different cut"),
          ("partly", "Pictures only partly match"), ("nomatch", "Pictures don't match"), ("todo", "Not checked, or could not compare"), ("both", "Both copies broken, removes both"), ("only", "Broken, and no other copy"), ("spare", "Broken, but another copy works"), ("kept", "Keeping both"), ("empty", "Empty folders")]

def group(row):
    if row["kind"] == "empty": return "empty"
    if row["kind"] == "file": return "spare" if row["other"] else "only"
    if row.get("kept"): return "kept"
    if not row["best"].ok: return "both"
    if "may not be the movie" in row["note"]: return "nomatch"
    if not row["bad"].ok: return "broken"
    if row["sure"]: return "sure"
    if row["pic"] is None or row["pic"][1] < 3: return "todo"
    n = row["note"]
    return "nomatch" if "DON'T MATCH" in n else "partly" if "only partly" in n else "cut" if "different cut" in n else "warn"

def still(path, t, w=300):
    r = subprocess.run([FFMPEG, "-v", "error", "-ss", f"{max(0, t):.2f}", "-i", path, "-frames:v", "1", "-an", "-vf", f"scale={w}:-2", "-f", "image2pipe", "-c:v", "ppm", "-"],
                       capture_output=True, timeout=90, stdin=subprocess.DEVNULL, creationflags=QUIET)
    return r.stdout

def scan(say=lambda *_: None, stop=lambda: False):
    vids, tree, errors = [], {}, []
    missing = [r for r in roots() if not os.path.isdir(r)]
    now = time.time(); n = 0
    for root, is_show in ((MOVIES, False), (SHOWS, True)):
        if not root or root in missing: continue
        for d, subs, files, ok in walk(root, errors):
            if stop(): return None
            info = dict(subs=[p for _, p in subs], busy=False, keep=not ok, root=d == root, depth=0 if d == root else os.path.relpath(d, root).count(os.sep) + 1, newest=0, names=[x[0] for x in files])
            info["busy"] = any(f[0].lower().endswith(BUSY) for f in files)
            for name, p, st in files:
                ext = os.path.splitext(name)[1].lower() or (name.lower() if name.startswith(".") else "")
                if st is None or ext not in JUNK: info["keep"] = True          # a video, or anything we don't recognise
                if st: info["newest"] = max(info["newest"], st.st_mtime)
                if st is None or ext not in VIDEO or ext in (".iso", ".img", ".vob", ".strm"): continue
                n += 1
                if n % 50 == 0: say(f"Looking through your library... {n} videos")
                if info["busy"] or now - st.st_mtime < FRESH: continue
                v = Vid(); v.path, v.root, v.size, v.mtime = p, root, st.st_size, st.st_mtime
                v.ident = identify(p, root, is_show)
                if v.ident: vids.append(v)
            info["base"] = root; tree[d] = info
    groups = defaultdict(list)
    for v in vids: k = v.ident; groups[(k[0], k[1], k[3], k[4])].append(v)
    sets = []
    for g in groups.values():
        years = {v.ident[2] for v in g} - {""}
        if len(years) > 1:                                   # same name, different years = different titles
            for y in years: sets.append(([v for v in g if v.ident[2] == y], False))
        else: sets.append((g, bool(years) and any(not v.ident[2] for v in g)))
    sets = [s for s in sets if len(s[0]) > 1]
    known = load_checks(); keep = set(read_json(KEEP, list)); total, done, out = sum(len(s[0]) for s in sets), 0, []
    for g, mixed in sets:
        for v in g:
            if stop(): return None
            done += 1
            if done % 5 == 1: say(f"Checking the quality of possible dupes... {done} of {total}")
            probe(v); v.ok = healthy(v)
            try: st = os.stat(lp(v.path)); v.inode, v.links = (st.st_dev, st.st_ino), st.st_nlink
            except OSError: v.inode, v.links = None, 1
        def tidy(v): return 0 if os.path.relpath(v.path, v.root).split(os.sep)[0].lower() in DOWNLOADS else 1
        best = max(g, key=lambda v: (v.ok, v.dur >= .5 * max(x.dur for x in g), v.res, v.size, tidy(v), v.mtime))
        for v in g:
            if v is best: continue
            same = v.inode is not None and v.inode[1] and v.inode == best.inode
            row = dict(kind="dupe", label=v.ident[5], bad=v, best=best, mixed=mixed, same=bool(same), size=0 if same else v.size + (0 if best.ok else best.size), pic=None, spots=[])
            row["exact"] = bool(same) or identical(v, best)
            recall(row, known); judge(row); row["kept"] = both_key(row) in keep; out.append(row)
    # empty folders: no video and nothing unknown anywhere inside
    memo = {}
    for d in sorted(tree, key=lambda x: -x.count(os.sep)):
        t = tree[d]
        memo[d] = not t["keep"] and not t["busy"] and now - t["newest"] > FRESH and all(memo.get(s, False) for s in t["subs"])
    for d, t in tree.items():
        if not memo[d] or t["root"]: continue
        if os.path.relpath(d, t["base"]).lower() in DOWNLOADS: continue           # download folder: keep it
        par = os.path.dirname(d)
        if memo.get(par) and not tree[par]["root"] and os.path.relpath(par, t["base"]).lower() not in DOWNLOADS: continue
        try:
            if now - os.stat(lp(d)).st_mtime < FRESH: continue
        except OSError: continue
        out.append(dict(kind="empty", label=os.path.basename(d), path=d, sure=True, note="No videos inside", size=0))
    out.sort(key=lambda r: (r["kind"] == "empty", r["label"].lower()))
    return dict(rows=out, videos=n, errors=errors, missing=missing)

GOOD = os.path.join(HERE, "file_checks.json")             # files that passed, so the next look is quick
KEEP = os.path.join(HERE, "keep_both.json")               # pairs you chose to keep
BROKEN_LIST = os.path.join(HERE, "broken_files.txt")

def read_json(p, kind):
    try:
        with open(p, encoding="utf-8") as f: d = json.load(f)
        return d if isinstance(d, kind) else kind()
    except (OSError, ValueError): return kind()

def write_json(p, d):
    try:
        with open(p + ".new", "w", encoding="utf-8") as f: json.dump(d, f)
        os.replace(p + ".new", p)
    except OSError: pass

def both_key(row): return "|".join(sorted((row["bad"].path, row["best"].path)))

def trouble(v):
    """What is wrong with one video, or "" when it looks fine."""
    probe(v); holes = first = 0
    try:
        with open(lp(v.path), "rb") as f:
            for i in range(40):
                f.seek(max(0, (v.size - 65536) * i // 39)); d = f.read(65536)
                if not any(d): holes += 1; first = first or i == 0
    except OSError as e: return f"Windows can't read it ({e.strerror or e})"
    if holes >= 20: return "Mostly empty, the download never finished"
    if holes > 1 or first: return "Parts are missing"
    if not v.probed: return "Won't open. Try playing it before you remove it"
    return ""

def find_broken(say=lambda *_: None, stop=lambda: False):
    """Checks every video in the library, also the ones with a single copy. Only reads."""
    vids, errors, busy = [], [], 0; now = time.time(); missing = [r for r in (MOVIES, SHOWS) if r and not os.path.isdir(r)]
    for root, is_show in ((MOVIES, False), (SHOWS, True)):
        if not root or root in missing: continue
        for d, subs, files, ok in walk(root, errors):
            if stop(): return None
            working = any(x[0].lower().endswith(BUSY) for x in files)
            for name, p, st in files:
                ext = os.path.splitext(name)[1].lower()
                if st is None or ext not in VIDEO or ext in (".iso", ".img", ".vob", ".strm"): continue
                if working or now - st.st_mtime < FRESH: busy += 1; continue          # may still be downloading
                v = Vid(); v.path, v.root, v.size, v.mtime = p, root, st.st_size, st.st_mtime; v.ident = identify(p, root, is_show); vids.append(v)
                if len(vids) % 50 == 0: say(f"Looking through your library... {len(vids)} videos")
    good = set(read_json(GOOD, list)); key = lambda v: f"{v.path}|{v.size}|{int(v.mtime)}"; bad = {}; count = [0]; t0 = time.time(); known = sum(key(v) in good for v in vids)
    def one(v):
        if stop(): return
        if key(v) not in good:
            why = trouble(v)
            with lock:
                if why: bad[v.path] = why
                else: good.add(key(v))
        with lock:
            count[0] += 1; n = count[0]; real = n - known
            if n % 200 == 0: write_json(GOOD, sorted(good))
        if n % 5 == 0 and real > 20: say(f"Checking every video... {n} of {len(vids)}, {len(bad)} broken so far, about {mins((time.time() - t0) / real * (len(vids) - n))} left")
        elif n % 5 == 0: say(f"Checking every video... {n} of {len(vids)}, {len(bad)} broken so far")
    with ThreadPoolExecutor(PAIRS) as pool: list(pool.map(one, sorted(vids, key=lambda v: key(v) not in good)))
    write_json(GOOD, sorted(good & {key(v) for v in vids} if not stop() else good))
    if stop(): return None
    spare = {v.ident[:2] + v.ident[3:5]: v for v in vids if v.ident and v.path not in bad}
    out = []
    for v in vids:
        if v.path not in bad: continue
        v.ok = False; o = spare.get(v.ident[:2] + v.ident[3:5]) if v.ident else None
        if o and v.ident[2] and o.ident[2] and o.ident[2] != v.ident[2]: o = None            # same name, another year
        if o and not hasattr(o, "res"): probe(o)
        out.append(dict(kind="file", label=v.ident[5] if v.ident else os.path.splitext(os.path.basename(v.path))[0], bad=v, other=o, sure=False, note=bad[v.path] + ("" if o else ". You have no other copy"), size=v.size))
    out.sort(key=lambda r: (r["other"] is not None, r["label"].lower()))
    try:
        with open(BROKEN_LIST, "w", encoding="utf-8") as f:
            f.write("Broken, and no other copy. Download these again:\n" + "".join(f"  {x}\n" for x in dict.fromkeys(r["label"] for r in out if not r["other"])) + "\nBroken, but another copy works:\n" + "".join(f"  {x}\n" for x in dict.fromkeys(r["label"] for r in out if r["other"])))
    except OSError: pass
    return dict(rows=out, videos=len(vids), errors=errors, missing=missing, broken=True, busy=busy)

def log(t):
    try:
        with open(LOG, "a", encoding="utf-8") as f: f.write(time.strftime("%Y-%m-%d %H:%M:%S  ") + t + "\n")
    except OSError: pass

def still_empty(d):
    errs = []
    for _, _, files, ok in walk(d, errs):
        if not ok: return False
        for name, _, st in files:
            ext = os.path.splitext(name)[1].lower() or (name.lower() if name.startswith(".") else "")
            if st is None or ext not in JUNK: return False
    # skipped folders (Plex Versions...) are never emptied
    for dp, dn, _ in os.walk(lp(d)):
        if any(x.lower() in SKIP_DIRS for x in dn): return False
    return True

def held():
    """Everything in the holding folder: [{items, size, when, dir}]"""
    out = []
    for h in holds():
        try: ids = sorted(os.listdir(h))
        except OSError: continue
        for i in ids:
            try:
                with open(os.path.join(h, i, "from.json"), encoding="utf-8") as f: d = json.load(f)
                d["dir"] = os.path.join(h, i); out.append(d)
            except (OSError, ValueError): pass
    return out

def hold(paths, size):
    """Moves files or a folder into the holding folder. Same drive, so it is instant and nothing is copied."""
    n = 0; base = hold_for(paths[0])
    while True:
        i = f"{time.strftime('%Y%m%d-%H%M%S')}-{n:03}"; d = os.path.join(base, i)
        try: os.makedirs(lp(d)); break
        except FileExistsError: n += 1
    items = [dict(path=p, name=str(k) + os.path.splitext(p)[1]) for k, p in enumerate(paths)]
    with open(os.path.join(d, "from.json"), "w", encoding="utf-8") as f: json.dump(dict(items=items, size=size, when=time.time()), f)
    for k, it in enumerate(items):
        try: os.rename(lp(it["path"]), lp(os.path.join(d, it["name"])))
        except OSError:
            if k == 0: shutil.rmtree(lp(d), ignore_errors=True); raise     # the main file didn't move: nothing happened

def put_back(h):
    """Returns None or why it could not go back."""
    d = h["dir"]; left = None
    for it in h["items"]:
        src = lp(os.path.join(d, it["name"]))
        if not os.path.lexists(src): continue
        if os.path.lexists(lp(it["path"])): left = "something with that name is there now"; continue
        try: os.makedirs(lp(os.path.dirname(it["path"])), exist_ok=True); os.rename(src, lp(it["path"]))
        except OSError as e: left = e.strerror or str(e)
    if not left: shutil.rmtree(lp(d), ignore_errors=True); log(f"put back  {h['items'][0]['path']}")
    return left

def empty_hold(h):
    d = h["dir"]
    if os.path.dirname(d) not in holds(): return
    shutil.rmtree(lp(d)); log(f"deleted for good  {h['items'][0]['path']}")

def remove(row):
    """Moves one approved row to the holding folder, after checking again that it is still safe. Returns None or why it was skipped."""
    try:
        if row["kind"] == "empty":
            d = row["path"]
            if not os.path.isdir(lp(d)): return None
            if os.path.normcase(d) in [os.path.normcase(x) for x in roots()] or not still_empty(d): return "it is not empty any more"
            hold([d], 0); log(f"held empty folder  {d}"); return None
        if row["kind"] == "file":
            v = row["bad"]
            try: b = os.stat(lp(v.path))
            except FileNotFoundError: return None
            if b.st_size != v.size or int(b.st_mtime) != int(v.mtime): return "it has changed since the check, it may be downloading"
            if not trouble(v): return "it looks fine now"
            hold([v.path], v.size); log(f"held broken file  {v.path}"); return None
        if row.get("kept"): return "you chose to keep both"
        bad, best = row["bad"], row["best"]
        if not best.ok:                                        # neither works: take both away, but only if that is still true
            left = [v for v in (bad, best) if os.path.exists(lp(v.path))]
            for v in left:
                b = os.stat(lp(v.path))
                if b.st_size != v.size or int(b.st_mtime) != int(v.mtime): return "it has changed since the scan, it may be downloading"
                if not trouble(v) and healthy(v): return "one of them looks fine now, scan again"
            for v in left: hold([v.path], v.size); log(f"held broken file  {v.path}")
            return None
        try: k = os.stat(lp(best.path))
        except OSError: return "the copy to keep is missing"
        if k.st_size != best.size: return "the copy to keep has changed"
        probe(best)
        if not healthy(best): return "the copy to keep is broken"
        try: b = os.stat(lp(bad.path))
        except FileNotFoundError: return None
        if b.st_size != bad.size: return "it has changed since the scan"
        if os.path.normcase(bad.path) == os.path.normcase(best.path): return "it is the copy to keep"
        folder, stem = os.path.dirname(bad.path), os.path.splitext(os.path.basename(bad.path))[0]
        names = [n for n in os.listdir(lp(folder)) if n != os.path.basename(bad.path)]
        side = []
        if not any(os.path.splitext(n)[0] == stem and os.path.splitext(n)[1].lower() in VIDEO for n in names):
            side = [os.path.join(folder, n) for n in names if n.startswith(stem + ".") and os.path.splitext(n)[1].lower() in SIDE]
        hold([bad.path] + side, row["size"]); log(f"held dupe  {bad.path}  (kept {best.path})"); return None
    except PermissionError: return "it is in use (Plex or qBittorrent has it open)"
    except OSError as e: return e.strerror or str(e)

def gb(n): return f"{n / 1024**3:.1f} GB" if n >= 1024**3 / 10 else f"{n / 1024**2:.0f} MB"

def gui():
    import tkinter as tk
    from tkinter import ttk, messagebox, filedialog
    load()
    w = tk.Tk(); w.title("Library Cleaner"); w.geometry("1280x720"); w.minsize(900, 480)
    if os.name == "nt": w.state("zoomed")
    st = ttk.Style(); st.theme_use("clam" if os.name != "nt" else "vista")
    st.configure("Treeview", rowheight=26, font=("Segoe UI", 10)); st.configure("Treeview.Heading", font=("Segoe UI", 10, "bold"))
    top = ttk.Frame(w, padding=(12, 10)); top.pack(fill="x")
    info = tk.StringVar(value="Press Scan. Nothing moves until you tick it and confirm.")
    b_scan = ttk.Button(top, text="Scan"); b_scan.pack(side="left")
    b_sure = ttk.Button(top, text="Tick the sure ones"); b_sure.pack(side="left", padx=(8, 0))
    b_none = ttk.Button(top, text="Untick all"); b_none.pack(side="left", padx=(8, 0))
    b_pic = ttk.Button(top, text="Check pictures"); b_pic.pack(side="left", padx=(8, 0), before=b_sure)
    b_find = ttk.Button(top, text="Find broken files"); b_find.pack(side="left", padx=(8, 0), before=b_sure)
    b_hold = ttk.Button(top, text="Holding folder..."); b_hold.pack(side="right")
    b_set = ttk.Button(top, text="Folders..."); b_set.pack(side="right", padx=(8, 0), before=b_hold)
    b_del = ttk.Button(top, text="Remove ticked..."); b_del.pack(side="right", padx=(0, 8))
    ttk.Label(w, textvariable=info, padding=(12, 0, 12, 8), font=("Segoe UI", 10)).pack(fill="x")
    fr = ttk.Frame(w, padding=(12, 0)); fr.pack(fill="both", expand=True)
    cols = [("t", "", 40), ("name", "What", 190), ("del", "Remove this", 270), ("dq", "Quality", 115), ("keep", "Keep this", 270), ("kq", "Quality", 115), ("why", "Note", 300)]
    tv = ttk.Treeview(fr, columns=[c[0] for c in cols], show="headings", selectmode="extended", displaycolumns=("t", "name", "why", "del", "dq", "keep", "kq"))
    for c, h, wd in cols: tv.heading(c, text=h, anchor="w"); tv.column(c, width=wd, minwidth=36, anchor="w", stretch=c in ("del", "keep", "why"))
    sy = ttk.Scrollbar(fr, command=tv.yview); sx = ttk.Scrollbar(fr, orient="horizontal", command=tv.xview); tv.configure(yscrollcommand=sy.set, xscrollcommand=sx.set)
    sy.pack(side="right", fill="y"); sx.pack(side="bottom", fill="x"); tv.pack(fill="both", expand=True)
    tv.tag_configure("check", background="#fff3cd", foreground="#4a3b00")
    bar = ttk.Frame(w, padding=(12, 8, 12, 0)); bar.pack(fill="x", before=fr, pady=(0, 8))
    ttk.Label(bar, text="Show").pack(side="left")
    pick = ttk.Combobox(bar, state="readonly", width=50, height=16, font=("Segoe UI", 10)); pick.pack(side="left", padx=8)
    b_all = ttk.Button(bar, text="Tick all shown"); b_all.pack(side="left"); b_un = ttk.Button(bar, text="Untick all shown"); b_un.pack(side="left", padx=8)
    b_both = ttk.Button(bar, text="Keep both"); b_both.pack(side="right"); b_swap = ttk.Button(bar, text="Swap"); b_swap.pack(side="right", padx=8)
    foot = tk.StringVar(); ttk.Label(w, textvariable=foot, padding=(12, 8), font=("Segoe UI", 10, "bold")).pack(fill="x")
    rows, ticked, q, state = {}, set(), queue.Queue(), dict(busy=False, stop=False)

    shown = dict(g=None, keys=[None])
    def refill():
        """Counts for the Show list, and only the picked group in the table."""
        by = defaultdict(list)
        for r in rows.values(): by[group(r)].append(r)
        by["kept"] = by.get("kept", [])
        if not by.get(shown["g"]): shown["g"] = None
        shown["keys"] = [None] + [k for k, _ in GROUPS if by[k]]; names = dict(GROUPS)
        pick.configure(values=[f"Everything ({len(rows) - len(by['kept'])})"] + [f"{names[k]} ({len(by[k])}" + (f", {gb(sum(x['size'] for x in by[k]))})" if k != "empty" else ")") for k in shown["keys"][1:]])
        pick.current(shown["keys"].index(shown["g"]))
        n = 0
        for i, r in rows.items():
            if shown["g"] == group(r) or shown["g"] is None and not r.get("kept"): tv.move(i, "", n); n += 1
            else: tv.detach(i)
    def picked(e=None): shown["g"] = shown["keys"][pick.current()]; refill(); tv.yview_moveto(0); pick.selection_clear()
    pick.bind("<<ComboboxSelected>>", picked)
    def all_shown(on):
        for i in tv.get_children(): (ticked.add if on else ticked.discard)(i); paint(i)
        total()
    def paint(i): tv.set(i, "t", "\u2611" if i in ticked else "\u2610")
    def words(r):
        c = [sum(x["kind"] == k for x in r) for k in ("dupe", "file", "empty")]
        return ", ".join(f"{n} {a if n == 1 else b}" for n, a, b in zip(c, ("dupe", "broken file", "empty folder"), ("dupes", "broken files", "empty folders")) if n) or "nothing"
    def total():
        r = [rows[i] for i in ticked]
        foot.set(f"Ticked: {words(r)}, {gb(sum(x['size'] for x in r))}" if rows else "")
        b_del.state(["!disabled" if r and not state["busy"] else "disabled"])
    def busy(on):
        state["busy"] = on
        for b in (b_sure, b_none, b_all, b_un, b_both, b_swap): b.state(["disabled" if on or not rows else "!disabled"])
        b_scan.configure(text="Stop" if on == "scan" else "Scan"); b_scan.state(["disabled" if on in ("del", "pic", "find") else "!disabled"])
        b_find.configure(text="Stop" if on == "find" else "Find broken files"); b_find.state(["disabled" if on in ("del", "pic", "scan") else "!disabled"])
        b_pic.configure(text="Stop" if on == "pic" else "Check pictures"); b_pic.state(["!disabled" if on == "pic" or not on and any(x["kind"] == "dupe" for x in rows.values()) else "disabled"])
        b_hold.state(["disabled" if on else "!disabled"]); b_set.state(["disabled" if on else "!disabled"]); total()
    def toggle(ids):
        on = not all(i in ticked for i in ids)
        for i in ids: (ticked.add if on else ticked.discard)(i); paint(i)
        total()
    def click(e):
        i = tv.identify_row(e.y)
        if i and tv.identify_column(e.x) == "#1" and state["busy"] in (False, "pic"): toggle([i]); return "break"
    tv.bind("<Button-1>", click)
    tv.bind("<space>", lambda e: (state["busy"] in (False, "pic") and tv.selection() and toggle(list(tv.selection())), "break")[1])
    def qual(v): return (f"{v.res}p, " if v.res else "") + gb(v.size)
    def cells_of(r):
        if r["kind"] == "empty": return ("", "Empty folder", os.path.relpath(r["path"], next((x for x in (MOVIES, SHOWS) if x and r["path"].startswith(x + os.sep)), os.path.dirname(r["path"]))), "", "", "", r["note"])
        b = r["bad"]; k = r["other"] if r["kind"] == "file" else r["best"]
        return ("", r["label"], os.path.relpath(b.path, b.root), qual(b), os.path.relpath(k.path, k.root) if k else "", qual(k) if k else "", ("Keeping both. " if r.get("kept") else "") + r["note"])
    def redo(i):
        r = rows[i]; tv.item(i, values=cells_of(r), tags=() if r["sure"] or r.get("kept") else ("check",)); paint(i)
    def show(res):
        tv.delete(*rows); rows.clear(); ticked.clear()
        for r in res["rows"]: i = tv.insert("", "end"); rows[i] = r; redo(i)
        shown["g"] = None; refill()
        if res.get("broken"):
            o = sum(not r["other"] for r in res["rows"])
            m = f"Checked {res['videos']} videos. {len(res['rows'])} are broken, and {o} of those have no other copy. The names are saved in broken_files.txt." if res["rows"] else f"Checked {res['videos']} videos. None are broken."
            if res["busy"]: m += f" Skipped {res['busy']} that are new or still downloading."
            if res["missing"]: m += " Could not find: " + ", ".join(res["missing"]) + "."
            info.set(m); return
        d = [r for r in res["rows"] if r["kind"] == "dupe" and not r["kept"]]; c = sum(group(r) == "todo" for r in d); g = sum(r["sure"] for r in d)
        m = f"Looked at {res['videos']} videos. Found {len(d)} dupes and {sum(r['kind'] == 'empty' for r in res['rows'])} empty folders."
        if c: m += f" {g} are already sure. {c} need Check pictures."
        if res["missing"]: m += " Could not find: " + ", ".join(res["missing"]) + "."
        if res["errors"]: m += f" {len(res['errors'])} folders could not be read and were left alone."
        info.set(m)
    def do_scan():
        if state["busy"] == "scan": state["stop"] = True; return
        why = folder_problem(MOVIES, SHOWS)
        if why or not FFMPEG: folders(why or "Pick where ffmpeg.exe is."); return
        state["stop"] = False; info.set("Starting..."); busy("scan")
        def work():
            try: q.put(("done", scan(lambda t: q.put(("say", t)), lambda: state["stop"])))
            except Exception as e: q.put(("fail", f"{type(e).__name__}: {e}"))
        threading.Thread(target=work, daemon=True).start()
    def do_find():
        if state["busy"] == "find": state["stop"] = True; info.set("Stopping..."); return
        why = None if any(x and os.path.isdir(x) for x in (MOVIES, SHOWS)) else "Your library folders were not found."
        if why: info.set(why); return
        if rows and any(r["kind"] != "file" for r in rows.values()) and ticked and not messagebox.askyesno("Find broken files?", "This replaces the list on screen, and your ticks are cleared.", parent=w): return
        state["stop"] = False; info.set("Starting... This only reads. Nothing is changed."); busy("find")
        def work():
            try: q.put(("done", find_broken(lambda t: q.put(("say", t)), lambda: state["stop"])))
            except Exception as e: q.put(("fail", f"{type(e).__name__}: {e}"))
        threading.Thread(target=work, daemon=True).start()
    def chosen(need):
        ids = [i for i in tv.selection() if rows[i]["kind"] == "dupe"]
        if not ids: info.set(f"Click a pair in the list first, then press {need}. Hold Ctrl to pick more than one.")
        return ids
    def do_both():
        ids = chosen("Keep both")
        if not ids: return
        keep = set(read_json(KEEP, list)); on = not all(rows[i].get("kept") for i in ids)
        for i in ids:
            rows[i]["kept"] = on; (keep.add if on else keep.discard)(both_key(rows[i])); ticked.discard(i); redo(i)
        write_json(KEEP, sorted(keep)); refill(); total()
        info.set(f"Keeping both for {len(ids)}. They won't show up again. To undo, pick Keeping both in the Show list, click it, and press Keep both again." if on else f"{len(ids)} back in the list.")
    def do_swap():
        ids = chosen("Swap"); n = 0
        for i in ids:
            r = rows[i]
            if not (r["bad"].ok and r["best"].ok) or r["same"]: continue
            r["bad"], r["best"] = r["best"], r["bad"]; r["size"] = r["bad"].size; r["spots"] = [(b, a, c) for a, b, c in r["spots"]]
            judge(r); r["sure"] = False; r["note"] = "Swapped by you. " + r["note"]; ticked.discard(i); redo(i); n += 1
        if ids: refill(); total(); info.set(f"Swapped {n}. Tick it when you are ready to remove the other copy." if n else "That one can't be swapped, because one copy is broken or both are the same file.")
    def sure():
        ticked.clear(); ticked.update(i for i, r in rows.items() if r["sure"] and not r.get("kept"))
        for i in rows: paint(i)
        total()
    def none():
        ticked.clear(); [paint(i) for i in rows]; total()
    def do_del():
        ids = [i for i in rows if i in ticked]; r = [rows[i] for i in ids]
        br = sum(group(x) == "broken" for x in r); y = sum(not x["sure"] and x["kind"] == "dupe" for x in r) - br; lone = sum(group(x) == "only" for x in r)
        msg = f"Move {words(r)} ({gb(sum(x['size'] for x in r))}) to the holding folder?\n\nYou can put them back until you empty it. The space is freed when you empty it."
        if br: msg += f"\n\n{br} of them are broken copies. The copy you keep works."
        two = sum(group(x) == "both" for x in r); y -= two
        if two: msg += f"\n\nFor {two} of them both copies are broken, so both are removed. You would need to download those again."
        if lone: msg += f"\n\n{lone} of them have no other copy, so you would need to download those again. The names are in broken_files.txt."
        if y: msg += f"\n\n{y} of them are yellow, so they may not be real dupes."
        if not messagebox.askyesno("Remove these?", msg, icon="warning", default="no", parent=w): return
        busy("del")
        def work():
            for n, i in enumerate(ids, 1): q.put(("gone", (i, remove(rows[i]), n, len(ids))))
            q.put(("deleted", None))
        state["fails"], state["freed"], state["ok"] = [], 0, 0
        threading.Thread(target=work, daemon=True).start()
    def do_pic():
        if state["busy"] == "pic": state["stop"] = True; info.set("Stopping..."); return
        sel = [i for i in tv.selection() if rows[i]["kind"] == "dupe" and not rows[i]["exact"]]
        ids = sel if len(sel) > 1 else [i for i in rows if rows[i]["kind"] == "dupe" and not rows[i]["exact"] and rows[i]["pic"] is None and rows[i]["bad"].ok and rows[i]["best"].ok and not rows[i].get("kept")]
        if not ids: info.set("Nothing left to check. Identical and broken files don't need it."); return
        state["stop"] = False; busy("pic"); info.set(f"Checking pictures... 0 of {len(ids)} done")
        def work():
            t0 = time.time(); count = [0]
            def one(i):
                if state["stop"]: return
                x = rows[i]
                try: c = compare(x["bad"], x["best"], lambda: state["stop"])
                except Exception: c = (0, 0, [])
                if c is None: return
                x["pic"], x["spots"] = c[:2], c[2]; judge(x); save_check(x)
                with lock: count[0] += 1; n = count[0]
                q.put(("pic", (i, n, len(ids), (time.time() - t0) / n * (len(ids) - n))))
            with ThreadPoolExecutor(PAIRS) as pool: list(pool.map(one, ids))
            q.put(("picdone", None))
        threading.Thread(target=work, daemon=True).start()
    def play(p):
        try: os.startfile(p) if os.name == "nt" else None
        except OSError as e: messagebox.showinfo("Can't play it", str(e), parent=w)
    def view(e=None):
        sel = tv.identify_row(e.y) if e else (tv.selection() or [""])[0]
        if not sel or rows[sel]["kind"] != "dupe" or e and tv.identify_column(e.x) == "#1": return
        x = rows[sel]; t = tk.Toplevel(w); t.title("Compare: " + x["label"]); t.imgs = []; box = queue.Queue()
        spots = x["spots"] or [(x["bad"].dur * p, x["best"].dur * p, None) for p in (.14, .3, .5, .7, .85)]
        ttk.Label(t, text=x["note"], padding=(12, 10, 12, 2), font=("Segoe UI", 11, "bold")).pack(anchor="w")
        cells = []
        for title, v in (("Remove this", x["bad"]), ("Keep this", x["best"])):
            f = ttk.Frame(t, padding=(12, 6)); f.pack(fill="x")
            h = ttk.Frame(f); h.pack(fill="x")
            ttk.Label(h, text=title, font=("Segoe UI", 10, "bold")).pack(side="left")
            ttk.Label(h, text="  " + qual(v) + (f", {v.dur // 3600}:{v.dur // 60 % 60:02}:{v.dur % 60:02} long" if v.dur else "") + (", audio: " + ", ".join(sorted(v.langs)) if v.langs else "")).pack(side="left")
            ttk.Button(h, text="Play", command=lambda p=v.path: play(p)).pack(side="right")
            ttk.Label(f, text=os.path.relpath(v.path, v.root), wraplength=1150).pack(anchor="w", pady=(2, 4))
            g = ttk.Frame(f); g.pack(anchor="w")
            row = []
            for c in range(len(spots)):
                l = ttk.Label(g, text="loading...", width=24, anchor="center"); l.grid(row=0, column=c, padx=2); row.append(l)
            cells.append((v, row))
        ttk.Label(t, text="Each column is the same moment in both copies." if any(sp[2] for sp in x["spots"]) else "No matching moments were found, so each column is just about the same time in both." if x["spots"] else "Not lined up yet, so moments can be a little off. Use Check pictures to line them up.", padding=(12, 2, 12, 12)).pack(anchor="w")
        def load():
            for c, sp in enumerate(spots):
                for k, (v, _) in enumerate(cells):
                    try: d = still(v.path, sp[k], 230)
                    except Exception: d = b""
                    box.put((k, c, d))
        def fill():
            try:
                while True:
                    k, c, d = box.get_nowait(); l = cells[k][1][c]
                    if d: im = tk.PhotoImage(data=d, master=t); t.imgs.append(im); l.configure(image=im, text="", width=0)
                    else: l.configure(text="no picture")
            except queue.Empty: pass
            except tk.TclError: return
            if t.winfo_exists(): t.after(100, fill)
        threading.Thread(target=load, daemon=True).start(); fill(); return t
    tv.bind("<Double-1>", view)
    def folders(msg=""):
        t = tk.Toplevel(w); t.title("Folders"); t.transient(w); say = tk.StringVar(value=msg); v = [tk.StringVar(value=x) for x in (MOVIES, SHOWS, FFMPEG)]
        f = ttk.Frame(t, padding=14); f.pack()
        def pick(i):
            p = filedialog.askopenfilename(parent=t, title="Where is ffmpeg.exe?") if i == 2 else filedialog.askdirectory(parent=t, mustexist=True)
            if p: v[i].set(os.path.normpath(p))
        for i, n in enumerate(("Movies folder", "Shows folder", "ffmpeg.exe")):
            ttk.Label(f, text=n).grid(row=i, column=0, sticky="w", pady=4); ttk.Entry(f, textvariable=v[i], width=70).grid(row=i, column=1, padx=8); ttk.Button(f, text="Browse...", command=lambda i=i: pick(i)).grid(row=i, column=2)
        ttk.Label(f, text="Leave movies or shows empty if you don't have one. FFmpeg is free: https://ffmpeg.org/download.html").grid(row=3, column=0, columnspan=3, sticky="w", pady=(8, 0))
        ttk.Label(f, textvariable=say, foreground="#a33").grid(row=4, column=0, columnspan=2, sticky="w", pady=6)
        def ok():
            global MOVIES, SHOWS, FFMPEG
            m, s, x = (z.get().strip().strip('"') for z in v); m, s = (os.path.normpath(z) if z else "" for z in (m, s))
            why = folder_problem(m, s) or next((f"This folder is not there: {z}" for z in (m, s) if z and not os.path.isdir(z)), None) or (None if os.path.isfile(x) or shutil.which(x or "-") else "ffmpeg.exe was not found there.")
            if why: say.set(why); return
            MOVIES, SHOWS, FFMPEG = m, s, x
            try: save()
            except OSError as e: say.set(f"Could not save settings: {e.strerror}"); return
            show(dict(rows=[], videos=0, errors=[], missing=[])); info.set("Saved. Press Scan. Nothing moves until you tick it and confirm."); foot.set(""); busy(False); t.destroy()
        ttk.Button(f, text="Save", command=ok).grid(row=4, column=2, pady=6); t._t = dict(v=v, ok=ok, say=say); return t
    b_set.configure(command=folders)
    def holding():
        t = tk.Toplevel(w); t.title("Holding folder"); t.geometry("900x480")
        head = tk.StringVar(); ttk.Label(t, textvariable=head, padding=(12, 10), font=("Segoe UI", 10, "bold")).pack(anchor="w")
        look = ttk.Frame(t, padding=(12, 0, 12, 8)); look.pack(fill="x"); find = tk.StringVar(); found = tk.StringVar()
        ttk.Label(look, text="Search").pack(side="left"); box = ttk.Entry(look, textvariable=find, width=40); box.pack(side="left", padx=8); box.focus_set()
        ttk.Label(look, textvariable=found).pack(side="left")
        lb = ttk.Treeview(t, columns=("p", "s"), show="headings", selectmode="extended"); lb.heading("p", text="Came from", anchor="w"); lb.heading("s", text="Size", anchor="w"); lb.column("p", width=720); lb.column("s", width=100, stretch=False)
        bar = ttk.Frame(t, padding=12); bar.pack(side="bottom", fill="x"); lb.pack(fill="both", expand=True, padx=12)
        cur = {}
        def flat(x): return re.sub(r"[\W_]+", " ", x.lower().replace("'", "").replace("\u2019", ""))
        def search(*_):
            """Shows only the rows with every typed word. Dots, dashes and apostrophes don't matter."""
            words = flat(find.get()).split(); n = 0; lb.selection_set(())
            for i, h in cur.items():
                name = flat(" ".join(x["path"] for x in h["items"]))
                if all(x in name for x in words): lb.move(i, "", n); n += 1
                else: lb.detach(i)
            found.set(f"{n} found" if words else "")
        def fill(msg=""):
            lb.delete(*cur); cur.clear()
            for h in held(): cur[lb.insert("", "end", values=(h["items"][0]["path"], gb(h["size"])))] = h
            head.set((msg + " " if msg else "") + (f"{len(cur)} items, {gb(sum(h['size'] for h in cur.values()))}. Nothing here is deleted until you empty it." if cur else "The holding folder is empty."))
            search()
        def back(ids):
            bad = [m for m in (put_back(cur[i]) for i in ids) if m]; fill(f"Put back {len(ids) - len(bad)}." + (f" {len(bad)} could not go back ({bad[0]})." if bad else ""))
        def wipe():
            if not cur or not messagebox.askyesno("Delete for good?", f"Permanently delete ALL {len(cur)} items in the holding folder ({gb(sum(h['size'] for h in cur.values()))})?\n\nThis can't be undone.", icon="warning", default="no", parent=t): return
            err = 0
            for h in list(cur.values()):
                try: empty_hold(h)
                except OSError: err += 1
            fill("Emptied." if not err else f"{err} could not be deleted, they may be in use.")
        ttk.Button(bar, text="Put back selected", command=lambda: back(list(lb.selection()))).pack(side="left")
        ttk.Button(bar, text="Put everything back", command=lambda: back(list(cur))).pack(side="left", padx=8)
        ttk.Button(bar, text="Empty all for good...", command=wipe).pack(side="right"); find.trace_add("write", search); fill(); t._t = dict(find=find, found=found, lb=lb, back=back, wipe=wipe, cur=cur); return t
    b_pic.configure(command=do_pic); b_hold.configure(command=holding)
    def pump():
        try:
            while True:
                k, v = q.get_nowait()
                if k == "say": info.set(v)
                elif k == "fail": info.set("The scan hit a problem: " + v); busy(False)
                elif k == "done":
                    if v is None: info.set("Stopped. Press the same button to start again.")
                    else: show(v)
                    busy(False)
                elif k == "pic":
                    i, n, t, eta = v
                    if i in rows:
                        tv.set(i, "why", rows[i]["note"]); tv.item(i, tags=() if rows[i]["sure"] else ("check",))
                        if not rows[i]["sure"] and i in ticked and rows[i]["pic"] and rows[i]["pic"][0] <= 1: ticked.discard(i); paint(i); total()
                    info.set(f"Checking pictures... {n} of {t} done" + (f", about {mins(eta)} left" if eta else ""))
                elif k == "picdone":
                    d = [r for r in rows.values() if r["kind"] == "dupe"]; g = sum(r["sure"] for r in d); no = sum(bool(r["pic"]) and r["pic"][1] >= 3 and r["pic"][0] <= 1 for r in d)
                    info.set(f"{g} of {len(d)} dupes are sure. {no} look like different videos. Double-click a row to see both copies."); refill(); busy(False)
                elif k == "gone":
                    i, why, n, t = v; info.set(f"Moving {n} of {t}...")
                    if why: tv.set(i, "why", "Not moved: " + why); state["fails"].append(i)
                    else: state["freed"] += rows[i]["size"]; state["ok"] += 1; tv.delete(i); rows.pop(i); ticked.discard(i)
                elif k == "deleted":
                    refill(); f = len(state["fails"]); info.set(f"Moved {state['ok']} to the holding folder ({gb(state['freed'])})." + (f" {f} could not be moved (see Note)." if f else "") + " Check Plex, then empty it with Holding folder...")
                    busy(False)
        except queue.Empty: pass
        w.after(80, pump)
    b_all.configure(command=lambda: all_shown(True)); b_un.configure(command=lambda: all_shown(False))
    b_scan.configure(command=do_scan); b_sure.configure(command=sure); b_none.configure(command=none); b_find.configure(command=do_find); b_both.configure(command=do_both); b_swap.configure(command=do_swap); b_del.configure(command=do_del)
    busy(False); pump()
    if folder_problem(MOVIES, SHOWS) or not FFMPEG: w.after(200, folders)
    w._t = dict(find=do_find, both=do_both, swap=do_swap, pick=pick, picked=picked, all_shown=all_shown, foot=foot, scan=do_scan, sure=sure, rows=rows, state=state, tv=tv, ticked=ticked, delete=do_del, info=info, pic=do_pic, view=view, holding=holding, folders=folders)
    return w

if __name__ == "__main__":
    if "--check" in sys.argv: import tkinter; sys.exit(0)
    gui().mainloop()
