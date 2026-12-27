"""Library Cleaner - finds duplicate movies/episodes and empty folders. Nothing moves until you tick and confirm,
and removed files wait in a holding folder until you empty it.
Runs only on this computer. Nothing is sent anywhere."""
import os, re, sys, time, json, queue, shutil, threading, subprocess
from collections import defaultdict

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
EXTRA_FILE = re.compile(r"(?i)(-(trailer|sample|featurette|behindthescenes|deleted|interview|scene|short|other)$|^sample\b|[ ._-]sample$)")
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
    __slots__ = "path root size mtime ident res dur probed inode links langs".split()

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

def judge(row):
    """Decides if a pair is sure, and says why. Only identical files and picture-checked pairs can be sure."""
    bad, best = row["bad"], row["best"]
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
    row["sure"] = ok and not warn
    row["note"] = head + ("; but " + "; ".join(warn) if warn else "")

# ---- picture check: tiny grey pictures, so quality doesn't matter, and it searches for where the two copies line up
FPS, W, H, GW, GH, CLIP = 2, 160, 90, 16, 9, 10

def grab(path, start, secs, crop="", w=GW, h=GH):
    """Small grey frames, FPS a second."""
    r = subprocess.run([FFMPEG, "-v", "error", "-ss", f"{max(0, start):.2f}", "-t", f"{secs:.2f}", "-i", path, "-map", "0:v:0", "-an", "-sn", "-dn",
                        "-vf", f"fps={FPS},{crop}scale={w}:{h}:flags=area,format=gray", "-f", "rawvideo", "-"], capture_output=True, timeout=600, stdin=subprocess.DEVNULL, creationflags=QUIET)
    d = r.stdout; return [d[i:i + w * h] for i in range(0, len(d) - w * h + 1, w * h)]

def area(v):
    """A crop that takes off black bars, judged from 10 moments across the whole video."""
    fr = []
    for k in range(10): fr += grab(v.path, v.dur * (.06 + .088 * k), .5, "", W, H)[:1]
    if not fr: return ""
    rows = [y for y in range(H) if any(max(f[y * W:(y + 1) * W]) > 26 for f in fr)]
    cols = [x for x in range(W) if any(max(f[x::W]) > 26 for f in fr)]
    if not rows or not cols: return ""
    t, b, l, r = rows[0], rows[-1] + 1, cols[0], cols[-1] + 1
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

def compare(bad, best, stop=lambda: False):
    """Looks at 5 moments, or 9 when it is not clear. For each, finds the same moment in the other copy, wherever it is. Returns (matches, looked at, spots)."""
    if not (bad.dur and best.dur) or min(bad.dur, best.dur) < 60: return 0, 0, []
    diff = best.dur - bad.dur; reach = min(420, 100 + abs(diff)); shift = None; hits = n = 0; spots = []; box1, box2 = area(bad), area(best)
    for p in (.3, .5, .7, .85, .14, .4, .6, .22, .78):
        if n >= 5 and (hits <= 1 or hits >= n - 1): break      # already clear; otherwise look at 4 more moments
        if stop(): return None
        a = []
        for nudge in (0, 25, -25):                             # skip black or plain moments
            t = bad.dur * p + nudge; a = sig(grab(bad.path, t, CLIP, box1))
            if sum(x is not None for x in a) >= CLIP * FPS * .6 and any(sum(p1 * q1 for p1, q1 in zip(x, y)) < .97 for x, y in zip(a, a[1:]) if x and y): break
        else:
            if sum(x is not None for x in a) < CLIP * FPS * .5: continue
        n += 1; found = (-1.0, t)
        tries = ([(t + shift - 6, CLIP + 12)] if shift is not None else []) + [(t + diff / 2 - reach, CLIP + 2 * reach)]
        for start, secs in tries:
            if stop(): return None
            start = max(0, start); sc, o = slide(a, sig(grab(best.path, start, secs, box2)))
            if sc > found[0]: found = (sc, start + o / FPS)
            if sc >= .88: break
        ok = found[0] >= .88
        if ok: hits += 1; shift = found[1] - t
        spots.append((t + CLIP / 2, (found[1] if ok else t + (shift or 0)) + CLIP / 2, ok))
    return hits, n, sorted(spots)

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
    total, done, out = sum(len(s[0]) for s in sets), 0, []
    for g, mixed in sets:
        for v in g:
            if stop(): return None
            done += 1
            if done % 5 == 1: say(f"Checking the quality of possible dupes... {done} of {total}")
            probe(v)
            try: st = os.stat(lp(v.path)); v.inode, v.links = (st.st_dev, st.st_ino), st.st_nlink
            except OSError: v.inode, v.links = None, 1
        def tidy(v): return 0 if os.path.relpath(v.path, v.root).split(os.sep)[0].lower() in DOWNLOADS else 1
        best = max(g, key=lambda v: (v.res, v.size, tidy(v), v.mtime))
        for v in g:
            if v is best: continue
            same = v.inode is not None and v.inode[1] and v.inode == best.inode
            row = dict(kind="dupe", label=v.ident[5], bad=v, best=best, mixed=mixed, same=bool(same), size=0 if same else v.size, pic=None, spots=[])
            row["exact"] = bool(same) or identical(v, best)
            judge(row); out.append(row)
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
        bad, best = row["bad"], row["best"]
        try: k = os.stat(lp(best.path))
        except OSError: return "the copy to keep is missing"
        if k.st_size != best.size: return "the copy to keep has changed"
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
    foot = tk.StringVar(); ttk.Label(w, textvariable=foot, padding=(12, 8), font=("Segoe UI", 10, "bold")).pack(fill="x")
    rows, ticked, q, state = {}, set(), queue.Queue(), dict(busy=False, stop=False)

    def paint(i): tv.set(i, "t", "\u2611" if i in ticked else "\u2610")
    def total():
        r = [rows[i] for i in ticked]; d = sum(x["kind"] == "dupe" for x in r)
        foot.set(f"Ticked: {d} dupes and {len(r) - d} empty folders, {gb(sum(x['size'] for x in r))}" if rows else "")
        b_del.state(["!disabled" if r and not state["busy"] else "disabled"])
    def busy(on):
        state["busy"] = on
        for b in (b_sure, b_none): b.state(["disabled" if on or not rows else "!disabled"])
        b_scan.configure(text="Stop" if on == "scan" else "Scan"); b_scan.state(["disabled" if on in ("del", "pic") else "!disabled"])
        b_pic.configure(text="Stop" if on == "pic" else "Check pictures"); b_pic.state(["!disabled" if on == "pic" or not on and rows else "disabled"])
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
    def show(res):
        tv.delete(*tv.get_children()); rows.clear(); ticked.clear()
        for r in res["rows"]:
            if r["kind"] == "dupe":
                b, k = r["bad"], r["best"]; note = r["note"]
                vals = ("", r["label"], os.path.relpath(b.path, b.root), qual(b), os.path.relpath(k.path, k.root), qual(k), note)
            else:
                root = MOVIES if MOVIES and r["path"].startswith(MOVIES + os.sep) else SHOWS
                vals = ("", "Empty folder", os.path.relpath(r["path"], root), "", "", "", r["note"])
            i = tv.insert("", "end", values=vals, tags=() if r["sure"] else ("check",)); rows[i] = r; paint(i)
        d = [r for r in res["rows"] if r["kind"] == "dupe"]; c = sum(not r["sure"] for r in d)
        m = f"Looked at {res['videos']} videos. Found {len(d)} dupes and {len(res['rows']) - len(d)} empty folders."
        if c: m += f" {len(d) - c} are identical files. The {c} in yellow need Check pictures."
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
    def sure():
        ticked.clear(); ticked.update(i for i, r in rows.items() if r["sure"])
        for i in rows: paint(i)
        total()
    def none():
        ticked.clear(); [paint(i) for i in rows]; total()
    def do_del():
        ids = [i for i in tv.get_children() if i in ticked]; r = [rows[i] for i in ids]
        d = sum(x["kind"] == "dupe" for x in r); y = sum(not x["sure"] for x in r)
        msg = f"Move {d} dupes and {len(r) - d} empty folders ({gb(sum(x['size'] for x in r))}) to the holding folder?\n\nYou can put them back until you empty it. The space is freed when you empty it."
        if y: msg += f"\n\n{y} of them are yellow, so they may not be real dupes."
        if not messagebox.askyesno("Remove these?", msg, icon="warning", default="no", parent=w): return
        busy("del")
        def work():
            for n, i in enumerate(ids, 1): q.put(("gone", (i, remove(rows[i]), n, len(ids))))
            q.put(("deleted", None))
        state["fails"], state["freed"], state["ok"] = [], 0, 0
        threading.Thread(target=work, daemon=True).start()
    def do_pic():
        if state["busy"] == "pic": state["stop"] = True; info.set("Stopping after this one..."); return
        sel = [i for i in tv.selection() if rows[i]["kind"] == "dupe" and not rows[i]["exact"]]
        ids = sel if len(sel) > 1 else [i for i in tv.get_children() if rows[i]["kind"] == "dupe" and not rows[i]["exact"] and rows[i]["pic"] is None]
        if not ids: info.set("Nothing left to check. Identical files don't need it."); return
        state["stop"] = False; busy("pic"); info.set(f"Checking pictures... 0 of {len(ids)} done")
        def work():
            t0 = time.time()
            for n, i in enumerate(ids, 1):
                x = rows[i]
                try: c = compare(x["bad"], x["best"], lambda: state["stop"])
                except Exception: c = (0, 0, [])
                if c is None: break
                x["pic"], x["spots"] = c[:2], c[2]; judge(x)
                q.put(("pic", (i, n, len(ids), (time.time() - t0) / n * (len(ids) - n))))
                if state["stop"]: break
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
        lb = ttk.Treeview(t, columns=("p", "s"), show="headings", selectmode="extended"); lb.heading("p", text="Came from", anchor="w"); lb.heading("s", text="Size", anchor="w"); lb.column("p", width=720); lb.column("s", width=100, stretch=False)
        bar = ttk.Frame(t, padding=12); bar.pack(side="bottom", fill="x"); lb.pack(fill="both", expand=True, padx=12)
        cur = {}
        def fill(msg=""):
            lb.delete(*lb.get_children()); cur.clear()
            for h in held(): cur[lb.insert("", "end", values=(h["items"][0]["path"], gb(h["size"])))] = h
            head.set((msg + " " if msg else "") + (f"{len(cur)} items, {gb(sum(h['size'] for h in cur.values()))}. Nothing here is deleted until you empty it." if cur else "The holding folder is empty."))
        def back(ids):
            bad = [m for m in (put_back(cur[i]) for i in ids) if m]; fill(f"Put back {len(ids) - len(bad)}." + (f" {len(bad)} could not go back ({bad[0]})." if bad else ""))
        def wipe():
            if not cur or not messagebox.askyesno("Delete for good?", f"Permanently delete {len(cur)} items ({gb(sum(h['size'] for h in cur.values()))})?\n\nThis can't be undone.", icon="warning", default="no", parent=t): return
            err = 0
            for h in list(cur.values()):
                try: empty_hold(h)
                except OSError: err += 1
            fill("Emptied." if not err else f"{err} could not be deleted, they may be in use.")
        ttk.Button(bar, text="Put back selected", command=lambda: back(list(lb.selection()))).pack(side="left")
        ttk.Button(bar, text="Put everything back", command=lambda: back(list(cur))).pack(side="left", padx=8)
        ttk.Button(bar, text="Empty for good...", command=wipe).pack(side="right"); fill(); t._t = dict(back=back, wipe=wipe, cur=cur); return t
    b_pic.configure(command=do_pic); b_hold.configure(command=holding)
    def pump():
        try:
            while True:
                k, v = q.get_nowait()
                if k == "say": info.set(v)
                elif k == "fail": info.set("The scan hit a problem: " + v); busy(False)
                elif k == "done":
                    if v is None: info.set("Stopped. Press Scan to start again.")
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
                    info.set(f"{g} of {len(d)} dupes are sure. {no} look like different videos. Double-click a row to see both copies."); busy(False)
                elif k == "gone":
                    i, why, n, t = v; info.set(f"Moving {n} of {t}...")
                    if why: tv.set(i, "why", "Not moved: " + why); state["fails"].append(i)
                    else: state["freed"] += rows[i]["size"]; state["ok"] += 1; tv.delete(i); rows.pop(i); ticked.discard(i)
                elif k == "deleted":
                    f = len(state["fails"]); info.set(f"Moved {state['ok']} to the holding folder ({gb(state['freed'])})." + (f" {f} could not be moved (see Note)." if f else "") + " Check Plex, then empty it with Holding folder...")
                    busy(False)
        except queue.Empty: pass
        w.after(80, pump)
    b_scan.configure(command=do_scan); b_sure.configure(command=sure); b_none.configure(command=none); b_del.configure(command=do_del)
    busy(False); pump()
    if folder_problem(MOVIES, SHOWS) or not FFMPEG: w.after(200, folders)
    w._t = dict(scan=do_scan, sure=sure, rows=rows, state=state, tv=tv, ticked=ticked, delete=do_del, info=info, pic=do_pic, view=view, holding=holding, folders=folders)
    return w

if __name__ == "__main__":
    if "--check" in sys.argv: import tkinter; sys.exit(0)
    gui().mainloop()
