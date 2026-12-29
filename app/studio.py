"""QL Clip Studio: a desktop app that watches a folder of Quake Live demos, analyzes new ones with the released
QL Demo Analyzer, records the flagged moments as real gameplay, and joins them into one video with music.

    py studio.py                 open the app
    py studio.py --no-window     only start the local server (prints the address)

Everything runs on this PC. The app only listens on 127.0.0.1 and every request needs a random key, so other PCs and
web pages cannot use it. Demos and existing analyzer results are only read.
"""
import base64
import collections
import functools
import hashlib
import http.server
import importlib
import importlib.util
import ipaddress
import json
import mimetypes
import os
import re
import secrets
import shutil
import site
import subprocess
import sys
import threading
import time
import traceback
import urllib.parse
import urllib.request
import webbrowser
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.dont_write_bytecode = True                             # Python's own copies of these files hold the path of this folder, and the folder may be handed on
os.environ['PYTHONDONTWRITEBYTECODE'] = '1'
for _old in ('__pycache__', os.path.join('analyzer', '__pycache__')):
    shutil.rmtree(os.path.join(HERE, _old), ignore_errors=True)

def no_start(err):
    """Opened without a console, a problem this early would leave no trace at all: nothing happens, as if the app were already open."""
    try:
        with open(os.path.join(os.environ.get('LOCALAPPDATA') or HERE, 'QL Clip Studio', 'studio.log'), 'a', encoding='utf-8') as f:
            f.write(time.strftime('%Y-%m-%d %H:%M:%S ') + err + '\n')
    except OSError:
        pass
    if os.name == 'nt':
        import ctypes
        ctypes.windll.user32.MessageBoxW(None, 'QL Clip Studio could not start.\n\n' + err[-900:], 'QL Clip Studio', 0x10)


try:
    import blind  # noqa: E402
    import cases  # noqa: E402
    import gameplay  # noqa: E402
    import media  # noqa: E402
    import insight  # noqa: E402
    import moments  # noqa: E402
    import plays  # noqa: E402
    import reader  # noqa: E402
    import stats  # noqa: E402
    import steam  # noqa: E402
    import triggers  # noqa: E402
except Exception:                                          # a file is missing or an older one was left: only part of the folder was replaced
    no_start('Part of the app is missing or from another version. Delete the QL Clip Studio folder, unzip the whole new one and open it from there. Results are kept.\n\n' + traceback.format_exc())
    raise

VERSION = '0.28.1 build 38'            # what people see is NAME. The build goes up with every change, so that two of them are never taken for the same
NAME = VERSION.split(' ')[0]
DEMO_EXT = ('.dm_91', '.dm_90', '.dm_73')
MUSIC_EXT = ('.mp3', '.wav', '.m4a', '.ogg', '.opus', '.flac', '.aac')
VIDEO_EXT = ('.mp4', '.mov', '.mkv', '.webm', '.avi', '.m4v')
VERDICTS = ('suspicious', 'unsure', 'fine')
POLL_S = 5
PARTS = dict(numpy='numpy', PIL='pillow', imageio_ffmpeg='imageio-ffmpeg')
WOLFCAM_API = 'https://api.github.com/repos/brugal/wolfcamql/releases?per_page=10'


def python():
    """python.exe next to a windowless pythonw.exe: with a hidden console, no helper program can flash a window."""
    p = os.path.join(os.path.dirname(sys.executable), 'python.exe')
    return p if os.name == 'nt' and os.path.isfile(p) else sys.executable


def cores():
    """Real processor cores of this PC (not the doubled number Windows shows as logical processors)."""
    n = 0
    try:
        if os.name == 'nt':
            import ctypes
            import struct
            k, size = ctypes.windll.kernel32, ctypes.c_ulong(0)
            k.GetLogicalProcessorInformationEx(0, None, ctypes.byref(size))            # 0 = one record per core
            buf = ctypes.create_string_buffer(size.value)
            if k.GetLogicalProcessorInformationEx(0, buf, ctypes.byref(size)):
                n = count_records(buf.raw[:size.value], struct)
        else:
            with open('/proc/cpuinfo', encoding='utf-8') as f:
                n = len({(re.search(r'physical id\s*: (\d+)', b)[1], re.search(r'core id\s*: (\d+)', b)[1]) for b in f.read().split('\n\n') if 'core id' in b})
    except Exception:
        n = 0
    logical = os.cpu_count() or 2
    return n if 0 < n <= logical else max(1, logical // 2)


def count_records(raw, struct):
    n = at = 0
    while at + 8 <= len(raw):
        kind, size = struct.unpack_from('<II', raw, at)
        if size < 8:
            break
        n, at = n + (kind == 0), at + size
    return n


CORES = cores()


def memory():
    """Memory of this PC in GB, or 0 when it cannot be read."""
    try:
        if os.name == 'nt':
            import ctypes
            m = (ctypes.c_ulonglong * 8)()                    # MEMORYSTATUSEX: two 32-bit fields, then the total
            ctypes.memmove(m, ctypes.byref(ctypes.c_ulong(64)), 4)
            return m[1] / 2 ** 30 if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(m)) else 0
        return os.sysconf('SC_PAGE_SIZE') * os.sysconf('SC_PHYS_PAGES') / 2 ** 30
    except Exception:
        return 0


MEMORY = memory()
STAGES = dict(part='Every check', scan='The analyzer', checks='The newer checks', plays='The search for best plays', stats='The stats')
DOING = dict(scan='Checking', checks='Taking a closer look at', plays='Looking for best plays in', stats='Reading the score of')      # what the person reads; the helpers' own lines go to the activity log
NOBODY = 'no player could be read in it, so it is damaged or not a full recording'
FOUND_MOST = 500                              # clips one kill search shows at most
LOOK_FOR = ('sus', 'play', 'both')           # what a scan is for: suspicious moments, best plays, or both
CLOSED = 'You closed the game window, so recording stopped.'
AWAY = ' If it is in your way, choose Out of sight in Settings.'
BIG_SCAN = 300                  # with more new demos than this, a scan goes in portions, and there are results after each of them
PORTION = 1000                  # the biggest one. Every portion costs a few minutes extra in a collection of thousands
PER_BYTE = 6                    # memory the analyzer needs for each byte of its result files, measured with 1,500 demos
PAUSE_S = 20                    # a scan that waits for a recording goes on this long after the last one
STEP_COST = (1.0, 0.7, 0.25)   # about how long the steps of a scan take, against the first: the analyzer, the app's own checks, best plays


def free_memory():
    """Memory in GB that nothing uses right now, or 0 when it cannot be read."""
    try:
        if os.name == 'nt':
            import ctypes
            m = (ctypes.c_ulonglong * 8)()
            ctypes.memmove(m, ctypes.byref(ctypes.c_ulong(64)), 4)
            return m[2] / 2 ** 30 if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(m)) else 0
        with open('/proc/meminfo', encoding='utf-8') as f:
            return int(re.search(r'MemAvailable:\s+(\d+)', f.read())[1]) / 2 ** 20
    except Exception:
        return 0


def room(gb=None, free=None):
    """Demos that fit in memory at once: a long one needs 0.9 GB, and 4 GB are left for Windows and everything else. When other programs
    already use most of the memory, only what is free now counts."""
    if gb is None:
        gb, free = MEMORY, free_memory() if free is None else free
    return max(1, min(int((gb - 4) / 0.9) if gb else 8, int((free - 1) / 0.6) if free else 60))


def workers(speed, n=None, gb=None):
    """Demos checked at the same time. Processor heat follows this number, so by itself the app uses half of the cores.
    Windows cannot wait for more than 60 helpers."""
    n = n or CORES
    return max(1, min(60, room(gb), {'cool': n // 4, 'fast': n}.get(speed, n // 2)))


def threads(speed, n=None):
    """Processor threads used for making video. 0 = all of them."""
    n = n or CORES
    return 0 if speed == 'fast' else max(1, n // 4 if speed == 'cool' else n // 2)


def missing_parts():
    importlib.invalidate_caches()
    return [pip for mod, pip in PARTS.items() if importlib.util.find_spec(mod) is None]


def stay_awake(on, screen=False):
    """Keeps Windows from going to sleep while a task runs, so it can be left alone. Ends with the task."""
    if os.name == 'nt':
        try:
            import ctypes
            ctypes.windll.kernel32.SetThreadExecutionState(ctypes.c_uint(0x80000000 | (1 if on else 0) | (2 if on and screen else 0)))
        except Exception:
            pass


def keep(tmp, dst):
    """Gives a finished file its real name. A virus scanner or OneDrive can hold a new file for a moment, so this tries for a while."""
    for i in range(20):
        try:
            return os.replace(tmp, dst)
        except PermissionError:
            if i == 19:
                raise
            time.sleep(0.25)


def writable(folder):
    p = os.path.join(folder, '.%s.tmp' % secrets.token_hex(4))
    try:
        with open(p, 'xb') as f:
            f.write(b'1')
        os.remove(p)
        return True
    except OSError:
        return False


def alive(pid):
    """Whether that program still runs."""
    if not pid or pid == os.getpid():
        return False
    try:
        if os.name == 'nt':
            import ctypes
            k = ctypes.windll.kernel32
            h, code = k.OpenProcess(0x1000, False, int(pid)), ctypes.c_ulong(0)      # 0x1000 = only look
            if not h:
                return False
            k.GetExitCodeProcess(h, ctypes.byref(code))
            k.CloseHandle(h)
            return code.value == 259                                                 # still active
        os.kill(int(pid), 0)
        return True
    except Exception:
        return False


def fetch_text(url, online):
    """One request, at most one per second and never waiting long, with an honest name."""
    time.sleep(max(0.0, 1.0 - (time.time() - online._last)))
    online._last = time.time()
    with urllib.request.urlopen(urllib.request.Request(url, headers={'User-Agent': 'QL Clip Studio (community demo review)'}), timeout=6) as r:
        return r.read(2_000_000).decode('utf-8', 'replace')


def downloads():
    if os.environ.get('QLCS_DOWNLOADS'):
        return os.environ['QLCS_DOWNLOADS']
    p = os.path.join(os.path.expanduser('~'), 'Downloads')
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r'Software\Microsoft\Windows\CurrentVersion\Explorer\User Shell Folders') as k:
            p = os.path.expandvars(winreg.QueryValueEx(k, '{374DE290-123F-4565-9164-39C4925E467B}')[0])
    except (ImportError, OSError):
        pass
    return p


def documents():
    if os.environ.get('QLCS_HOME'):
        return os.environ['QLCS_HOME']
    home = os.path.expanduser('~')
    try:
        import ctypes
        buf = ctypes.create_unicode_buffer(260)
        if ctypes.windll.shell32.SHGetFolderPathW(None, 5, None, 0, buf) == 0 and buf.value:
            home = buf.value
    except Exception:
        home = os.path.join(home, 'Documents')
    return os.path.join(home, 'QL Clip Studio')


def ends_properly(path):
    """A finished demo recording ends with an end marker. Without it the file was cut off, so only part was checked."""
    with open(path, 'rb') as f:
        f.seek(max(0, os.path.getsize(path) - 8))
        return f.read(8) == b'\xff' * 8


def count(n, word):
    return '%d %s%s' % (n, word, '' if n == 1 else 's')


def working(home):
    """Large working files (game links, recordings, thumbnails) stay on this PC. Documents is often synced to OneDrive, which
    would upload gigabytes of them."""
    if os.environ.get('QLCS_HOME') or not os.environ.get('LOCALAPPDATA'):
        return home
    old = os.path.join(home, 'Gameplay clips')
    if os.path.isdir(old) and os.listdir(old):
        return home                              # recordings from an earlier version are already there
    return os.path.join(os.environ['LOCALAPPDATA'], 'QL Clip Studio')


def result_sizes(reports):
    try:
        return [f.stat().st_size for f in os.scandir(os.path.join(reports, 'data'))]
    except OSError:
        return []


def stamp_of(reports):
    """Changes whenever one of the files does that results are read from."""
    out = [reports]
    for d, names in (('data', None), ('evidence', None), ('', ('players.csv', triggers.STORE))):
        try:
            out += [(d, f.name, f.stat().st_size, f.stat().st_mtime_ns) for f in os.scandir(os.path.join(reports, d)) if (f.name in names if names else f.name.endswith('.json'))]
        except OSError:
            continue
    return sorted(out[1:]), out[0]


STORE_LINE, STORE_RULE = re.compile(rb'^\{"slug":("(?:[^"\\]|\\.)*"),"v":(\d+)'), re.compile(rb'"rule":(\d+)')      # of a line of triggers.STORE


def slug(rel):
    """The name of a demo's results, exactly as the analyzer makes it."""
    return re.sub(r'[^A-Za-z0-9._()@-]+', '_', os.path.splitext(rel)[0])[:150]


def when(rel, changed):
    """When a demo was played: from its name, which copying does not change, or else from the file."""
    m = re.search(r'(20\d\d)[_-](\d\d)[_-](\d\d)(?:\D(\d\d)[_-](\d\d))?', os.path.basename(rel))
    return '%s-%s-%s %s:%s' % (m[1], m[2], m[3], m[4] or '00', m[5] or '00') if m else time.strftime('%Y-%m-%d %H:%M', time.localtime(changed))


def blocked(error):
    """Whether an analyzer error means that the demo reader itself could not start. Windows does not name the program then, but it does name a file it cannot open."""
    return any(k in error for k in ('PermissionError', 'FileNotFoundError', 'OSError')) and ('qla_extract' in error or ('[WinError ' in error and ": '" not in error))


def in_turn(f):
    """The page asks for several things at once. What belongs to a blind check is read, changed and written by one at a time."""
    @functools.wraps(f)
    def g(self, *a):
        with self.blind_lock:
            return f(self, *a)
    return g


def fingerprint(path):
    """The SHA-256 of a file."""
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        for x in iter(lambda: f.read(1 << 20), b''):
            h.update(x)
    return h.hexdigest()


class Studio:
    def __init__(self, home=None):
        self.home = home or documents()
        work = self.home if home else working(self.home)
        self.asked = self.home                               # where the person's own files should be
        self.lock = threading.RLock()
        self.dirs = {k: os.path.join(self.home, v) for k, v in dict(demos='Demos', music='Music', reels='Finished videos', shared='Reports').items()}
        self.dirs.update({k: os.path.join(work, v) for k, v in dict(
            reports='Analyzer results', gameplay='Gameplay clips', wolfcam='WolfcamQL', engine='engine', projects='projects',
            cache='cache', single='Single demos', own='Own clips', saved='saved reports', blind='Blind check').items()})
        self.home = work
        for k, d in list(self.dirs.items()):
            try:
                os.makedirs(d, exist_ok=True)
            except OSError:                                       # Documents can be forbidden for programs, see elsewhere()
                if os.path.normcase(os.path.dirname(d)) == os.path.normcase(work):
                    raise
                self.dirs[k] = os.path.join(work, os.path.basename(d))
                os.makedirs(self.dirs[k], exist_ok=True)
        self.moved = self.elsewhere(work)
        self.set_path = os.path.join(self.home, 'settings.json')
        self.bar_lock = threading.Lock()
        self.blind_lock = threading.RLock()
        self.settings = dict(demo_folder=self.dirs['demos'], results_folder='', auto_scan=False, wolfcam='', ql_dir='', steam_names=True, speed='auto', window='hidden', window_asked=True, clean=True, hud=True, hud_play=False, theme='auto', look_for='sus', encoder='auto', me='', checks_off=[], plays_out=dict(by=[], on=[]), plays_wide=True)
        self.fresh = dict(self.settings)
        saved = self._load(self.set_path) or {}
        if saved.get('window') == 'medium' and not saved.get('window_asked'):
            saved.pop('window')                              # the standard before 0.15.0, so nobody chose it: now it is out of sight
        self.settings.update(saved, window_asked=True)
        self.online, self.qlstats_off, self.net_lock = None, 0, threading.Lock()
        self.set_speed()
        self.problems = self._load(os.path.join(self.home, 'scan_problems.json')) or {}      # {path: {file, why: {stage: reason}, stamp, at}}
        self.found = self._load(os.path.join(self.home, 'found_kills.json')) or dict(ask=None, items=[], unseen=0, more=0)
        self.stage_error, self.stopped_early = {}, self.look_back()
        self._ls, self.no_replay = {}, set()
        self.picked = None                                  # one demo that was chosen and waits for Scan
        self.job = dict(kind='', state='idle', text='', frac=0, log=[])
        self.plays_seen, self.plays_list = (-1, {}), []
        self.seen, self.done = {}, self._load(os.path.join(self.home, 'scanned.json')) or {}
        self.data = dict(moments=[], demos=0, bot_games=0, no_walls=[], list=[], broken=[])
        self.version = 0
        self.fails = self._load(os.path.join(self.home, 'failed_recordings.json')) or {}
        self.drawn = self._load(os.path.join(self.dirs['cache'], 'drawn.json')) or {}      # {moment: what to draw on its video}
        self.verdicts = self._load(os.path.join(self.home, 'your_calls.json')) or {}
        self.cases = self._load(os.path.join(self.home, 'cases.json')) or {}
        self.rate = self._load(os.path.join(self.home, 'scan_rate.json')) or {}      # {speed and what for: seconds for one demo}
        self.looked = self._load(os.path.join(self.home, 'looked_up.json')) or []      # players somebody looked up, the last ones
        self.watched = set(self._load(os.path.join(self.home, 'watched.json')) or [])
        self.last_scan = self._load(os.path.join(self.home, 'last_scan.json')) or []
        self.stop = threading.Event()
        self.proc = None
        self.last_seen, self.answered = time.time(), False
        self.cancel = self.loading = False
        self.loaded = None, None                             # what moments.load_all found, and in which files
        self.uncompared = ''
        self.part, self.resume = None, 0                    # the portion of a big folder that is being scanned; when a scan that waits goes on
        self.read_before, self.files_seen = set(), (0, '', {})
        self.names_seen = (0, '', {})
        self.pic_lock, self.measuring = threading.Lock(), threading.Lock()
        self.earlier, self.not_newest, self.rules = 0, 0, (0, {})                  # demos with results of older checks, and by which rules each was looked at
        self.stats_lock, self.stats_seen = threading.Lock(), (0, [], {})

    def elsewhere(self, work):
        """Windows can forbid programs to write into Documents (Controlled folder access). Songs, videos and reports then go into the
        app's own folder, instead of failing one by one. Returns that folder, or '' when all is well."""
        out = work if any(os.path.normcase(os.path.dirname(self.dirs[k])) == os.path.normcase(work) != os.path.normcase(self.asked) for k in ('music', 'reels', 'shared')) else ''
        for k in ('music', 'reels', 'shared'):
            if not writable(self.dirs[k]) and os.path.normcase(os.path.dirname(self.dirs[k])) != os.path.normcase(work):
                self.dirs[k] = os.path.join(work, os.path.basename(self.dirs[k]))
                os.makedirs(self.dirs[k], exist_ok=True)
                out = work
        return out

    def trouble(self, text):
        """Something that did not work, outside of a task: kept for Copy problem details."""
        with self.lock:
            self.job['log'] = (self.job['log'] + [text])[-200:]
        print(time.strftime('%Y-%m-%d %H:%M:%S ') + text, flush=True)

    def look_back(self):
        """What the app was doing when it ended without finishing, for example because Windows closed it. '' when it ended properly."""
        p = os.path.join(self.home, 'last_job.json')
        j = self._load(p)
        if not j or alive(j.get('pid')):
            return ''
        os.remove(p)
        return j

    def journal(self, **k):
        """Kept on disk while a task runs, so that the next start knows about a task that never finished."""
        p = os.path.join(self.home, 'last_job.json')
        try:
            if k:
                self._save(p, dict(self._load(p) or {}, pid=os.getpid(), **k))
            elif os.path.isfile(p):
                os.remove(p)
        except OSError:
            pass

    @staticmethod
    def _load(p):
        try:
            with open(p, encoding='utf-8') as f:
                return json.load(f)
        except (OSError, ValueError):
            return None

    @staticmethod
    def _save(p, d):
        with open(p + '.tmp', 'w', encoding='utf-8') as f:
            json.dump(d, f, indent=1)
        os.replace(p + '.tmp', p)

    # ------------------------------------------------------------------------------------------ folders
    @property
    def reports(self):
        return self.settings['results_folder'] or self.dirs['reports']

    def analyzer(self):
        return os.path.join(HERE, 'analyzer')

    def extractor(self):
        for n in ('qla_extract.exe', 'qla_extract'):
            p = os.path.join(self.analyzer(), n)
            if os.path.isfile(p):
                return p
        return ''

    def wolfcam(self):
        w = self.settings.get('wolfcam')
        return w if w and os.path.isfile(w) else gameplay.find_wolfcam(self.dirs['wolfcam'], os.path.join(HERE, 'WolfcamQL'),
                                                                                       os.path.join(documents(), 'WolfcamQL'))

    def ql_dir(self):
        q = self.settings.get('ql_dir')
        return q if q and os.path.isfile(os.path.join(q, 'baseq3', 'pak00.pk3')) else gameplay.quake_live_dir()

    def demo_files(self):
        root, out = self.settings['demo_folder'], {}
        for dp, dns, fs in os.walk(root):
            dns[:] = [d for d in dns if os.path.normcase(os.path.join(dp, d)) not in
                      {os.path.normcase(self.reports), os.path.normcase(self.dirs['engine'])}]
            for f in fs:
                if f.lower().endswith(DEMO_EXT):
                    p = os.path.join(dp, f)
                    try:
                        st = os.stat(p)
                    except OSError:
                        continue
                    out[os.path.relpath(p, root)] = [st.st_size, int(st.st_mtime)]
        return out

    # ------------------------------------------------------------------------------------------ scanning
    def pending(self):
        """New or changed demos that have finished copying (same size on two looks in a row)."""
        now = self.demo_files()
        new = self.unscanned(now)
        ready = [p for p, s in now.items() if p in new and self.seen.get(p) == s and s[0] > 0]
        waiting = [p for p in now if p in new and p not in ready]
        self.seen = now
        return sorted(ready), sorted(waiting), now

    def unscanned(self, files):
        """Demos that still have something to be scanned for, by what the person wants to find."""
        want, out, new, self.older = self.settings['look_for'], set(), set(), 0
        if want != 'play':
            out |= {p for p, s in files.items() if self.done.get(self._k(p)) != s and not self.failed(p, s, 'scan') or self.mended(p, s)}
            new = set(out)
        if want != 'sus':
            path = os.path.join(self.dirs['reports'], plays.STORE)
            stamp = os.stat(path).st_mtime_ns if os.path.isfile(path) else 0
            if self.plays_seen[0] != stamp:                            # read again only when it changed
                self.plays_seen = (stamp, {f: [x['size'], x['mtime'], x['v'] == plays.VERSION] for f, x in plays.load(self.dirs['reports']).items()})
            older = {p for p, s in files.items() if self.plays_seen[1].get(p) == [*s, False]}      # still shown, but without the newest kinds of plays
            out |= {p for p, s in files.items() if self.plays_seen[1].get(p) != [*s, True] and not self.failed(p, s, 'plays')}
            self.older = len(older - new & out)
        return out

    def failed(self, rel, stamp, stage):
        """This very file was tried and did not work. It is not tried again by itself, only when somebody asks for it."""
        x = self.problems.get(self._k(rel))
        return bool(x) and x['stamp'] == list(stamp) and stage in x['why']

    def problem_list(self):
        """Demos that could not be checked (fully), with the reason. A demo that was removed or replaced is not a problem any more."""
        out = []
        for p, x in list(self.problems.items()):
            try:
                st = os.stat(x['path'])
            except OSError:
                continue
            if [st.st_size, int(st.st_mtime)] == x['stamp']:
                same = {}
                for k in STAGES:                              # one reason for several steps is said once
                    if k in x['why']:
                        same.setdefault(x['why'][k], []).append(k)
                out.append(dict(file=x['file'], path=p, at=x['at'], left_out=all(reader.on_purpose(v) for v in x['why'].values()), why=[dict(stage=ks[0], stages=ks, what=' and '.join([STAGES[ks[0]]] + [STAGES[k][0].lower() + STAGES[k][1:] for k in ks[1:]]), why=v) for v, ks in same.items()]))
        return sorted(out, key=lambda x: (x['left_out'], x['file'].lower()))

    def stage(self, name, script, args, folder, step, steps, total=0):
        """One step of a scan, in a program of its own. Keeps for every demo whether it worked. Returns {demo: reason} of those that did not."""
        if self.cancel:                                      # stopped between two steps
            return {}
        note = os.path.join(self.dirs['cache'], 'stage_results.jsonl')
        if os.path.isfile(note):
            os.remove(note)
        env = dict(os.environ, PYTHONIOENCODING='utf-8', PYTHONUNBUFFERED='1', PYTHONFAULTHANDLER='1', QLCS_RESULTS=note, QLCS_ECO='1' if self.settings['speed'] == 'cool' else '')
        if self.part:                                        # a portion of a big folder, see scan()
            env.update(QLCS_ONLY=os.path.join(self.dirs['cache'], 'portion.json'), QLCS_SHA=os.path.join(self.dirs['cache'], 'fingerprints.json'))
        env.update({k: '1' for k in ('OMP_NUM_THREADS', 'OPENBLAS_NUM_THREADS', 'MKL_NUM_THREADS')})     # one thread per helper, as counted
        self.stage_error.pop(name, None)
        self.journal(stage=name)
        self.pace(step, steps, 0, total)
        self.proc = subprocess.Popen([python(), os.path.join(HERE, script), self.analyzer(), *args], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                                     encoding='utf-8', errors='replace', env=env, creationflags=media.QUIET, start_new_session=os.name != 'nt')
        self.note('%s %s' % (DOING[name], count(total, 'demo') if total else 'your demos'), log=False)
        for line in self.proc.stdout:
            if line.strip():
                m = re.search(r'\[(\d+)/(\d+)\]', line)
                self.log(line.strip())
                if m:
                    of = total or int(m[2])                  # for a portion, the analyzer counts the whole folder
                    self.pace(step, steps, min(int(m[1]), of), of)
                    if of > 1:
                        self.note('%s demo %s of %s' % (DOING[name], m[1], of), log=False)
        code, good, bad, part = self.proc.wait(), set(), {}, {}
        try:
            with open(note, encoding='utf-8') as f:
                for line in f:
                    x = json.loads(line)
                    rel = os.path.relpath(x['file'], folder) if os.path.isabs(x['file']) else x['file'].replace('\\', os.sep)
                    if x.get('part'):
                        part[rel] = x['part']
                    elif x['error']:
                        bad[rel] = x['error']
                    else:
                        good.add(rel)
        except (OSError, ValueError):
            pass
        self.keep_problems(name, folder, good, bad)
        self.keep_problems('part', folder, set(), part)
        if code and not self.cancel:
            with open(os.path.join(self.home, 'last_error.txt'), 'w', encoding='utf-8') as f:      # to look at later, also after the app was closed
                f.write('%s\n%s stopped with %s\n\n%s\n' % (time.strftime('%Y-%m-%d %H:%M:%S'), STAGES[name], reader.code_text(code), '\n'.join(self.job['log'][-60:])))
            self.stage_error[name] = '%s stopped with an error (%s)' % (STAGES[name], reader.code_text(code))
            self.note(self.stage_error[name])
        return bad

    def keep_problems(self, name, folder, good, bad):
        for rel in good | set(bad):
            path = os.path.join(folder, rel)
            k, x = os.path.normcase(path), None
            try:
                st = os.stat(path)
                stamp = [st.st_size, int(st.st_mtime)]
            except OSError:
                stamp = None
            x = self.problems.pop(k, None)
            why = dict(x['why']) if x and x['stamp'] == stamp else {}
            tried = {w: self.tried(x, w) for w in why}       # by which version each step was tried last: another step says nothing about this one
            if rel in bad:
                why[name], tried[name] = bad[rel], VERSION
            else:
                why.pop(name, None)
                tried.pop(name, None)
            if why and stamp:
                self.problems[k] = dict(file=rel, path=path, why=why, stamp=stamp, at=time.strftime('%Y-%m-%d %H:%M') if rel in bad else x['at'], tried=tried)
        self._save(os.path.join(self.home, 'scan_problems.json'), self.problems)

    @staticmethod
    def tried(x, step):
        """The version that tried this step last. Up to 0.34.0 only one was kept for all steps, and reading the stats made it look as if the checks had been tried again."""
        return x['tried'].get(step) if 'tried' in x else None if x.get('version') == '0.34.0' else x.get('version')

    def failed_text(self, bad, what='could not be read'):
        """Says which demos did not work, and why: ' 2 demos could not be read: a.dm_91 (reason), b.dm_91 (reason).'"""
        if not bad:
            return ''
        return ' %s %s: %s%s.' % (count(len(bad), 'demo'), what, ', '.join('%s (%s)' % (f, w) for f, w in sorted(bad.items())[:2]), ' and more, see Settings' if len(bad) > 2 else '')

    def _k(self, rel):
        return os.path.normcase(os.path.join(self.settings['demo_folder'], rel))

    def watch(self):
        tried = None
        while not self.stop.is_set():
            try:
                if self.resume and time.time() > self.resume and self.job['state'] != 'running':
                    self.resume = 0
                    self.start('scan', self.scan)
                elif self.settings['auto_scan'] and not missing_parts() and not self.settings['results_folder'] and self.job['state'] != 'running':
                    ready, waiting, _ = self.pending()
                    if ready and not waiting and not (self.job['state'] == 'failed' and ready == tried):      # the very same demos just failed: once is enough
                        tried = ready
                        self.start('scan', self.scan)
            except Exception:
                traceback.print_exc()
            self.stop.wait(POLL_S)

    def scan(self):
        said = self.scan_all()
        if os.path.isfile(os.path.join(self.dirs['reports'], stats.STORE)):      # somebody uses the stats, so they are kept up to date. It takes a tenth of a second for each demo
            try:
                self.read_stats()
            except RuntimeError:
                pass                                         # stopped, or a demo did not work, which is listed with the other problems. The scan itself worked
            except Exception:
                traceback.print_exc()
        return said

    # ------------------------------------------------------------------------------------------ stats
    def read_stats(self):
        """The scoreboard of every demo that was not read yet. Nothing else of a demo is looked at, so this is quick and needs no scan."""
        reports = self.dirs['reports']
        files = {p: s for p, s in self.demo_files().items() if not self.failed(p, s, 'stats')}
        new = stats.todo(stats.known(stats.load(reports)), files)
        if new:
            if not stats.works(self.extractor()):
                raise RuntimeError('The part that reads the score (qla_stats) could not start. Security software may have blocked it. Everything else in the app works without it.')
            os.makedirs(reports, exist_ok=True)
            listed = os.path.join(self.dirs['cache'], 'stats_todo.json')
            self._save(listed, new)
            bad = self.stage('stats', 'stats.py', [self.extractor(), self.settings['demo_folder'], reports, str(workers(self.settings['speed'])), listed], self.settings['demo_folder'], 1, 1, len(new))
            if self.cancel:
                raise RuntimeError('Stopped. What was read is kept.')
            if 'stats' in self.stage_error:
                raise RuntimeError(self.stage_error['stats'] + '. What was read is kept. Use Copy problem details in Settings to report it.')
        else:
            bad = {}
        self.version += 1
        return '%s read for the stats.%s' % (count(len(new) - len(bad), 'demo'), self.failed_text(bad))

    def all_stats(self):
        """(every match of the demos in the folder once, the newest first; which demos were read). Read again only when something was added or a demo is gone."""
        path, files = os.path.join(self.dirs['reports'], stats.STORE), self.demo_files()
        try:
            st = os.stat(path)
            stamp = st.st_mtime_ns, st.st_size, self.settings['demo_folder'], hash(frozenset((f, *x) for f, x in files.items()))
        except OSError:
            return [], {}
        with self.stats_lock:
            if self.stats_seen[0] != stamp:
                saved = stats.load(self.dirs['reports'])
                self.stats_seen = stamp, stats.played({f: x for f, x in saved.items() if f in files and (x.get('size'), x.get('mtime')) == tuple(files[f])}), stats.known(saved)
            return self.stats_seen[1:]

    def chosen_matches(self, d):
        some, days = lambda k: {x for x in d.get(k) or () if isinstance(x, (int, str))} if isinstance(d.get(k), list) else set(), d.get('days')
        return stats.chosen(self.all_stats()[0], some('kinds'), some('maps'), time.time() - 86400 * int(days) if str(days or '').isdigit() and int(days) else 0)

    def chat_view(self, d):
        """Search in what was written in the demos. It is only there to be found again: no check, no list and no report reads it."""
        files, reports = self.demo_files(), self.dirs['reports']
        if d.get('file'):
            return dict(lines=stats.around(reports, files, str(d['file']), int(d.get('t') or 0)))
        have, days = self.all_stats()[1], d.get('days')
        got = stats.search_chat(reports, files, str(d.get('text') or '')[:200], str(d.get('who') or '')[:200], 'named' if d.get('role') == 'named' else 'wrote',
                                time.time() - 86400 * int(days) if str(days or '').isdigit() and int(days) else 0, d.get('team') is not False, min(3000, max(1, int(d.get('most') or 300))))
        return dict(got, total=len(files), left=len(stats.todo(have, {p: s for p, s in files.items() if not self.failed(p, s, 'stats')})))

    def stats_view(self, d):
        """What the page Stats shows: everybody added up, or with a key all about one person."""
        ms = self.chosen_matches(d)
        if d.get('key'):
            return dict(person=stats.person(ms, str(d['key'])))
        (every, have), maps, kinds = self.all_stats(), {}, {}
        for m in every:
            maps[m['map']] = maps.get(m['map'], 0) + 1
            kinds[m['kind']] = kinds.get(m['kind'], 0) + 1
        files = {p: s for p, s in self.demo_files().items() if not self.failed(p, s, 'stats')}
        todo = stats.todo(have, files)
        return dict(left=len(todo), older=sum(have.get(f, (0, 0, 0))[1:] == tuple(files[f]) for f in todo), demos=len(files), matches=len(ms), of=len(every), people=stats.board(ms), maps=sorted(maps.items(), key=lambda x: (-x[1], x[0])),
                    kinds=[(k, stats.TYPES.get(k, 'Not known'), n) for k, n in sorted(kinds.items(), key=lambda x: -x[1])], undated=sum(not m['at'] for m in every))

    def scan_all(self):
        if self.settings['results_folder']:
            raise RuntimeError('You are viewing existing results. Switch back to the studio\'s own results to analyze.')
        files = self.demo_files()
        if not files:
            raise RuntimeError('There are no demos in %s yet.' % self.settings['demo_folder'])
        want, single, bad, had = self.settings['look_for'], {}, {}, {x['sha1'] for x in self.data['list']}
        todo, full = self.in_order(files), ''
        if len(todo) <= BIG_SCAN:
            began, n = time.time(), sum(1 for x in todo if not x[0])
            bad, single = self.scan_part(files, files, want)
            self.took(began, n)
        else:                                                    # results after every portion, instead of hours later
            half = sum(1 for x in todo if x[0])
            self.part, k = dict(total=len(todo), base=0, size=0, ref=None), 0
            try:
                while k < len(todo):
                    n = min(PORTION, max(BIG_SCAN // 3, k), (half if k < half else len(todo)) - k)
                    full = self.no_room(n) if k >= half else ''
                    if full:
                        break
                    names = [x[2] for x in todo[k:k + n]]
                    self.part.update(base=k, size=n, quick=k < half, more=k + n < half)
                    self._save(os.path.join(self.dirs['cache'], 'portion.json'), names)
                    began = time.time()
                    b, s = self.scan_part(files, {x: files[x] for x in names}, want)
                    self.took(began, 0 if k < half else n)
                    bad.update(b)
                    single.update(s)
                    self.refresh()
                    k += n
            finally:
                self.part = None
        if want == 'play':
            self.refresh()
            return self.whole_failure(bad, len(files)) + self.plays_text() + self.failed_text(bad) + self.part_text({self._k(p) for p in files})
        blind, now = {}, self.demo_files()
        self.refresh()
        new = [x['sha1'] for x in self.data['list'] if x['sha1'] not in had]
        if new:
            self.last_scan = new
            self._save(os.path.join(self.home, 'last_scan.json'), new)
        blind = {f: NOBODY for f in self.data['broken'] if f in now and f not in bad}                      # damaged files come back empty
        self.keep_problems('scan', self.settings['demo_folder'], set(), blind)
        bad.update(blind)
        if bad and not self.data['demos']:
            raise RuntimeError(self.failed_text(bad).strip() + ' Demos can be damaged, or not fully downloaded from OneDrive yet.')
        n = sum(1 for m in self.data['moments'] if m['suggested'] and m['origin'] not in ('own', 'play'))
        return '%s checked. %s from players who stand out.%s%s%s%s' % (
            count(self.data['demos'], 'demo'), count(n, 'moment'), ' ' + self.plays_text() if want == 'both' else '', self.failed_text(bad),
            self.failed_text({f: w for f, w in single.items() if f not in bad}, 'could not be searched for best plays'), self.half_text(set(bad)) + self.part_text({self._k(p) for p in files}) + self.uncompared_text() + full)

    def scan_part(self, files, only, want):
        """Everything a scan does, for all demos or for one portion of them. Returns what did not work: ({demo: reason}, the same for best plays)."""
        root, reports = self.settings['demo_folder'], self.dirs['reports']
        if want == 'play':
            return self.find_plays(root, reports, only, 1, 1), {}
        bad = self.analyze(root, reports, 3 if want == 'both' else 2, sum(1 for p in only if not self.analyzed(p)) if self.part else 0)
        single = self.find_plays(root, reports, only, 3, 3) if want == 'both' else {}
        now = self.demo_files()
        self.done.update({self._k(p): s for p, s in only.items() if now.get(p) == s and p not in bad})
        self._save(os.path.join(self.home, 'scanned.json'), self.done)
        if not self.cancel:                                  # each of them had its new chance now, whatever came of it
            for p, s in only.items():
                if self.mended(p, s):
                    self.problems[self._k(p)].setdefault('tried', {})['checks'] = VERSION
        return bad, single

    def took(self, began, n):
        """Remembers how long demos take on this PC, for each speed and each kind of scan, so that the next one can say it beforehand."""
        if n >= 8 and not self.cancel:
            self.rate[self.rate_key()] = round((time.time() - began) / n, 2)
            self._save(os.path.join(self.home, 'scan_rate.json'), self.rate)

    def rate_key(self):
        return self.settings['speed'] + ' ' + self.settings['look_for']

    def mended(self, rel, stamp):
        """The newer checks went wrong on this demo in another version of this app. This one may be able to do it, so it is tried once more by itself."""
        x = self.problems.get(self._k(rel))
        return bool(x) and x['stamp'] == list(stamp) and 'checks' in x['why'] and self.tried(x, 'checks') != VERSION and not reader.on_purpose(x['why']['checks'])

    def analyzed(self, rel):
        """The analyzer is done with this demo. Its file has the demo's name, written the analyzer's way."""
        return os.path.isfile(os.path.join(self.dirs['reports'], 'data', slug(rel) + '.json'))

    def in_order(self, files):
        """What a scan has to do, in the best order: [(0 when nothing was started, else 1; when it was played; name)]. First what an interrupted
        scan left half done, then the newest matches, and at the end the ones that failed before."""
        new = self.unscanned(files)
        again = {p for p, s in files.items() if p not in new and (self.settings['look_for'] != 'play' and self.failed(p, s, 'scan') or self.settings['look_for'] != 'sus' and self.failed(p, s, 'plays'))}
        half = {p for p in new if self.settings['look_for'] != 'play' and self.analyzed(p)}
        return sorted(((int(p in half), when(p, files[p][1]), p) for p in new), reverse=True) + [(0, '', p) for p in sorted(again)]

    def no_room(self, n):
        """The analyzer keeps the results of all demos in memory to compare the players. '' while that fits, otherwise what to say."""
        sizes = result_sizes(self.dirs['reports'])
        if len(sizes) < 1000 or not MEMORY or (sum(sizes) + n * sum(sizes) / len(sizes)) * PER_BYTE < 0.8 * MEMORY * 2 ** 30:
            return ''
        return ' The rest was left out, because this PC does not have enough memory to compare the players of more demos than that. To look at others, choose a smaller folder and use Clear app data first.'

    def part_text(self, files):
        """For demos that were read and checked, but not to the end."""
        part = {x['file']: x['why']['part'] for p, x in self.problems.items() if 'part' in x['why'] and p in files}
        return self.failed_text(part, 'only counted in part')

    def half_text(self, but=()):
        """For demos where the analyzer worked, but this app's own checks did not."""
        root = os.path.normcase(self.settings['demo_folder'])
        half = {x['file']: x['why']['checks'] for p, x in self.problems.items() if 'checks' in x['why'] and x['file'] not in but and p.startswith(root)}
        return self.failed_text(half, 'only got the analyzer\'s checks') + (' %s.' % self.stage_error['checks'] if 'checks' in self.stage_error else '')

    def whole_failure(self, bad, of):
        """Nothing worked at all: that is an error, not an empty result."""
        if bad and len(bad) >= of:
            raise RuntimeError(self.failed_text(bad).strip())
        return ''

    def find_plays(self, folder, reports, files, step, steps):
        """The best plays in every demo that was not looked at for them yet. Has nothing to do with the cheat checks."""
        todo = plays.todo(folder, reports, files)
        if not todo:
            return {}
        listed = os.path.join(self.dirs['cache'], 'plays_todo.json')
        self._save(listed, todo)
        bad = self.stage('plays', 'plays.py', [self.extractor(), folder, reports, str(workers(self.settings['speed'])), listed], folder, step, steps, len(todo))
        if self.cancel:
            if self.resume:
                raise RuntimeError('The scan waits.')
            if reports == self.dirs['reports']:
                self.settings['auto_scan'] = False
                self._save(self.set_path, self.settings)
            self.refresh()
            raise RuntimeError('Stopped. Finished demos are kept.')
        if 'plays' in self.stage_error:
            self.refresh()
            raise RuntimeError(self.stage_error['plays'] + '. Finished demos are kept. Use Copy problem details in Settings to report it.')
        return bad

    def plays_text(self):
        got = plays.load(self.dirs['reports'])
        n = sum(len(x['plays']) for x in got.values())
        return '%s in %s.' % (count(n, 'play'), count(len(got), 'demo'))

    def play_demos(self):
        return [(x, single) for folder, single in [(self.reports, '')] + self.singles() for x in plays.load(folder).values()]

    def kill_people(self):
        """Everybody who appears in a kill, most kills first: what the search offers as names."""
        got = {}
        for x, _ in self.play_demos():
            for k in x['kills']:
                for i, side in ((k[1], 0), (k[2], 1)):
                    key, name, _c = x['people'][i]
                    p = got.setdefault(key, dict(key=key, names={}, n=[0, 0]))
                    p['names'][name] = p['names'].get(name, 0) + 1
                    p['n'][side] += 1
        return dict(guns=plays.GUNS, last=self.found['ask'], people=[dict(key=p['key'], name=max(p['names'], key=p['names'].get), aka=sorted(p['names'], key=lambda n: -p['names'][n])[1:4], kills=p['n'][0], deaths=p['n'][1])
                                                                     for p in sorted(got.values(), key=lambda p: (-p['n'][0], -p['n'][1]))[:3000]])

    def find_kills(self, d):
        """The kill search in best plays. Its clips are kept with the app's own data, so that a video made of them survives a restart."""
        if d.get('clear'):
            self.found = dict(ask=None, items=[dict(m, hit=False) for m in self.found['items'] if self.in_use(m)], unseen=0, more=0)
        else:
            ask = dict(who=str(d.get('who') or ''), victim=str(d.get('victim') or ''), guns=[g for g, _ in plays.GUNS if g in (d.get('guns') or [])], every=bool(d.get('every', True)), least=max(1, min(20, int(d.get('least') or 1))),
                       exact=bool(d.get('exact')), span=max(0.0, min(plays.SPAN_MOST, float(d.get('span') or plays.SPAN))), life=bool(d.get('life', True)))
            demos = self.play_demos()
            if not demos:
                raise RuntimeError('Scan your demos for best plays first. The search looks through what that scan found.')
            clips, unseen = plays.find_kills(demos, **ask)
            clips.sort(key=lambda c: (-len(c[3]), c[3][-1][0] - c[3][0][0], c[0]['file']))
            new = [self.kill_moment(*c) for c in clips[:FOUND_MOST]]
            name = {k[0]: k[1] for x, _ in demos for k in x['people'] if k[0] in (ask['who'], ask['victim'])}
            ask.update(who_name=name.get(ask['who'], ''), victim_name=name.get(ask['victim'], ''))
            have = {m['id'] for m in new}
            self.found = dict(ask=ask, items=new + [dict(m, hit=False) for m in self.found['items'] if m['id'] not in have and self.in_use(m)], unseen=unseen, more=max(0, len(clips) - FOUND_MOST))
        self._save(os.path.join(self.home, 'found_kills.json'), self.found)
        self.refresh()
        return dict(n=sum(1 for m in self.found['items'] if m['hit']), unseen=self.found['unseen'], more=self.found['more'])

    def in_use(self, m):
        """A found clip that is in the video, or recorded already."""
        proj = self._load(self.project_file('play')) or {}
        return any(c.get('id') == m['id'] for c in proj.get('clips') or []) or bool(self.filmed(m))

    def kill_moment(self, x, single, a, g):
        key, name, client = x['people'][a]
        n, t0, t1, exact = len(g), g[0][0], g[-1][0], all(k[5] for k in g)
        gun = dict(plays.GUNS)
        guns, them = list(dict.fromkeys(gun.get(k[3], 'something else').lower() if k[3] not in ('BFG', 'OT') else dict(BFG='BFG', OT='something else')[k[3]] for k in g)), [x['people'][k[2]][1] for k in g]
        title = plays.NAMES.get(n, '%d kills' % n) if n > 1 else guns[0][:1].upper() + guns[0][1:] + ' kill'
        say = '%d kills in %.1f seconds: %s.' % (n, (t1 - t0) / 1000, ', '.join(guns)) if n > 1 else ''
        clock = '%d:%02d' % divmod(max(0, t1 - x['first']) // 1000, 60)
        return dict(id='kill_%s_%d_%d_%d' % (x['sha1'][:10], client, t0, t1), origin='play', found=True, hit=True, file=x['file'], demo=x['slug'], single=single, title=title, player=name, key=key, steam=moments.steam_of(key),
                    target=', '.join(dict.fromkeys(them)), victims=them, on=[x['people'][k[2]][0] for k in g], guns=list(dict.fromkeys(k[3] for k in g)), kills=[k[0] for k in g], zaps=[[k[0] - k[8], k[0]] for k in g if k[8] >= 300], shots=[], target_key='', level='', status='', map=x['map'], demo_clock=clock, t=t1, t0=t0, t1=t1, start=max(x['first'] + 200, t0 - 3000), end=min(x['last'], t1 + 2000),
                    checks=[], aka=[], reasons=[dict(title=title, why=say, key='search', say=say)], kinds=['search'], cautions=[], explained=[], unexplained=[], pattern=[], strength='play', score=round(n + max(0.0, 1 - (t1 - t0) / 15000.0), 2),
                    suggested=True, follow=not exact, client=client, by=dict(kind='own' if exact and x['by'] and x['by'].get('key') == key else 'live' if exact else 'camera', name=(x['by'] or {}).get('name') or '', steam=moments.steam_of((x['by'] or {}).get('key') or '')),
                    stems=[], sha1=x['sha1'], size=x['size'], version='', gametype=x['gametype'], teams=x.get('teams'), date='', root='', weight=['', ''], spike=False, public=dict(say=[say] if say else [], against=[], pro=[], habit=''))

    def play_moments(self):
        """Best plays, in the same shape as moments, so recording and editing work the same way. They carry no judgement at all."""
        out, seen, demos = [], set(), []
        for x, single in self.play_demos():
            if True:
                demos.append(dict(sha1=x['sha1'], file=x['file'], map=x['map'], walls=True, bots=[], date=''))
                named = {n: k for k, n, _ in reversed(x['people'])}
                for p in sorted(x['plays'], key=lambda p: not p['exact']):
                    same = (p['key'], x['map'], p['t'], p['title'])                 # the same match, recorded by somebody else too
                    if same in seen:
                        continue
                    seen.add(same)
                    sid, own = moments.steam_of(p['key']), bool(x['by']) and x['by'].get('key') == p['key']
                    out.append(dict(id='play_' + hashlib.sha1(('%s|%d|%d' % (x['sha1'], p['client'], p['t'])).encode()).hexdigest()[:16], origin='play', file=x['file'], demo=x['slug'], single=single,
                                    title=p['title'], player=p['player'], key=p['key'], steam=sid, target=', '.join(dict.fromkeys(p['against'])), victims=p['against'], on=p.get('on') or [named.get(n, 'name:' + n) for n in p['against']], kills=[k[0] for k in x['kills'] if p['t0'] <= k[0] <= p['t1'] and x['people'][k[1]][0] == p['key'] and not k[7]] or [p['t']],
                                    guns=p.get('guns') or list(dict.fromkeys(k[3] for k in x['kills'] if p['t0'] <= k[0] <= p['t1'] and x['people'][k[1]][0] == p['key'] and not k[7])), zaps=p['zaps'], shots=p['shots'], target_key='', level='', status='',
                                    map=x['map'], demo_clock=p['clock'], t=p['t'], t0=p['t0'], t1=p['t1'], start=max(x['first'] + 200, p['t0'] - 3000), end=min(x['last'], p['t1'] + 2000),
                                    checks=[], aka=[], reasons=[dict(title=p['title'], why=p['say'], key=p['kinds'][0], say=p['say'])], kinds=p['kinds'], cautions=[], explained=[],
                                    unexplained=[], pattern=[], strength='play', score=p['score'], suggested=p['score'] >= plays.GOOD, follow=not p['exact'], client=p['client'] % 64,
                                    by=dict(kind='own' if own else 'live' if p['exact'] else 'camera', name=(x['by'] or {}).get('name') or '', steam=moments.steam_of((x['by'] or {}).get('key') or '')),
                                    stems=[], sha1=x['sha1'], size=x['size'], version='', gametype=x['gametype'], teams=x.get('teams'), date='', root='', weight=['', ''], spike=False,
                                    public=dict(say=[p['say']], against=[], pro=[], habit='')))
        self.plays_list = demos
        return sorted(out, key=lambda m: -m['score'])

    def scan_single(self, path):
        """One demo on its own, in its own folder. The demo folder and its results are not involved."""
        root = os.path.dirname(os.path.dirname(path))
        want, results = self.settings['look_for'], os.path.join(root, 'results')
        digest, st = gameplay.sha1(path), os.stat(path)
        name, bad = os.path.basename(path), {}
        if want != 'play':
            bad = self.analyze(os.path.dirname(path), results, 3 if want == 'both' else 2)
        if want != 'sus':
            os.makedirs(os.path.join(results, 'data'), exist_ok=True)
            last = 3 if want == 'both' else 1
            late = self.find_plays(os.path.dirname(path), results, {os.path.basename(path): [st.st_size, int(st.st_mtime)]}, last, last)
        self.refresh()
        if want != 'sus' and late and (want == 'play' or bad):
            raise RuntimeError('%s could not be read: %s.' % (name, late.get(name) or bad.get(name)))
        if want == 'play':
            n = sum(1 for m in self.data['moments'] if m['sha1'] == digest and m['origin'] == 'play' and not m.get('found'))
            return dict(text='%s in %s.' % (count(n, 'play') if n else 'No standout plays', os.path.basename(path)), demo=digest, kind='play', cut_off=not ends_properly(path))
        if not any(x['sha1'] == digest for x in self.data['list']):
            raise RuntimeError('%s could not be read%s.' % (name, ': ' + bad[name] if name in bad else ', it may be damaged or incomplete'))
        half = self.problems.get(os.path.normcase(path)) or dict(why={})
        n = sum(1 for m in self.data['moments'] if m['sha1'] == digest and m['origin'] != 'play')
        warn = '%s%s' % ('It could not be searched for best plays: %s.' % half['why']['plays'] if 'plays' in half['why'] else '',
                         ' Only the analyzer\'s checks ran: %s.' % (half['why'].get('checks') or self.stage_error['checks']) if 'checks' in half['why'] or 'checks' in self.stage_error else '')
        return dict(text='%s in %s. %s' % (count(n, 'moment') if n else 'Nothing flagged', name, warn.strip()), warn=warn.strip(), demo=digest, cut_off=not ends_properly(path))

    def unpick(self):
        """Forgets a chosen demo that was never scanned. Only the app's own copy is removed."""
        p, self.picked = self.picked, None
        if p:
            shutil.rmtree(os.path.dirname(os.path.dirname(p)), ignore_errors=True)

    def singles(self):
        out = []
        for d in sorted(os.listdir(self.dirs['single'])):
            p = os.path.join(self.dirs['single'], d)
            f = [x for x in (os.listdir(os.path.join(p, 'demo')) if os.path.isdir(os.path.join(p, 'demo')) else []) if x.lower().endswith(DEMO_EXT)]
            if f and os.path.isdir(os.path.join(p, 'results', 'data')):
                out.append((os.path.join(p, 'results'), os.path.join(p, 'demo', f[0])))
        return out

    def set_speed(self):
        media.THREADS = threads(self.settings['speed'])
        media.USE_CARD = self.settings['encoder'] != 'cpu'

    def analyze(self, folder, reports, steps=2, total=0):
        speed, held = self.settings['speed'], sum(result_sizes(reports)) * PER_BYTE / 2 ** 30      # memory for the results of earlier demos is not free for new ones
        n = min(workers(speed), workers(speed, gb=max(1, MEMORY - held)) if MEMORY and held > 1 else 60)
        if self.part and self.part.get('more'):              # all of these were read before a stop, and more like them follow: the players are compared once, after the last
            bad = {}
        else:
            bad = self.stage('scan', 'scan_worker.py', [folder, reports, '--offline', '--no-videos', '--workers', str(n)], folder, 1, steps, total)
        if self.cancel:
            if self.resume:
                raise RuntimeError('The scan waits.')
            auto = self.settings['auto_scan'] and reports == self.dirs['reports']
            if auto:
                self.settings['auto_scan'] = False       # otherwise it would start again by itself a moment later
                self._save(self.set_path, self.settings)
            self.refresh()
            raise RuntimeError('Stopped. Finished demos are kept.' + (
                ' Automatic checking is off until you turn it on in Settings.' if auto else ''))
        if 'scan' in self.stage_error and self.all_read(reports):
            self.uncompared = self.stage_error.pop('scan')         # every demo is done, only its comparison of the players failed: go on without that
        else:
            self.uncompared = ''
        if 'scan' in self.stage_error:
            raise RuntimeError(self.stage_error['scan'] + '. Finished demos are kept. Use Copy problem details in Settings to report it.')
        self.trigger_check(folder, reports, 2, steps)
        if any(blocked(x) for x in bad.values()):
            raise RuntimeError('The part that reads demos (qla_extract.exe) could not start, so %s not checked. Security software may have blocked '
                               'it. Allow the QL Clip Studio folder there, or unzip the app again, then scan again.' % (
                                   count(len(bad), 'demo') + (' was' if len(bad) == 1 else ' were')))
        return bad

    def all_read(self, reports):
        """Whether the analyzer had finished every demo when it stopped."""
        return str((self._load(os.path.join(reports, 'scan_progress.json')) or {}).get('status') or '').startswith('analysis finished')

    def uncompared_text(self):
        return ' The analyzer could not finish its own comparison of the players, so its overall levels are missing or old. Everything else is complete.' if self.uncompared else ''

    def trigger_check(self, folder, reports, step=1, steps=1):
        """The studio's own check, for every demo that does not have it yet. The analyzer's results are complete without it,
        so a problem here never throws those away, but it is always said."""
        bad = self.stage('checks', 'triggers.py', [self.extractor(), folder, reports, str(workers(self.settings['speed']))], folder, step, steps)
        self.leave_out()
        if self.cancel:
            if self.resume:
                raise RuntimeError('The scan waits.')
            self.refresh()
            raise RuntimeError('Stopped. Finished demos are kept.')
        return bad

    def leave_out(self):
        """What older checks found in demos that nobody can be judged in goes, so that such a demo counts the same whether it was scanned today or long ago. Until 0.28 it stayed on the list."""
        path = os.path.join(self.dirs['reports'], triggers.STORE)
        no = {slug(p) for p, st in self.demo_files().items() for x in [self.problems.get(self._k(p))] if x and x['stamp'] == list(st) and reader.on_purpose(x['why'].get('checks', ''))}
        if not no or not os.path.isfile(path):
            return 0
        mine, gone = lambda line: (lambda a: a and json.loads(a[1]) in no)(STORE_LINE.match(line)), 0
        with open(path, 'rb') as f:
            if not any(mine(x) for x in f):
                return 0
        with open(path, 'rb') as f, open(path + '.part', 'wb') as out:
            for x in f:
                if mine(x):
                    gone += 1
                else:
                    out.write(x)
        os.replace(path + '.part', path)
        return gone

    def scan_more(self):
        """Only the studio's own checks, for demos that were scanned before those existed."""
        before = set(moments.put_forward(self.data['moments']))
        try:
            bad = self.trigger_check(self.settings['demo_folder'], self.dirs['reports'])
        except RuntimeError as ex:                           # stopped, or it makes way for a recording: what is done counts already
            raise RuntimeError(str(ex) + self.changed(before)['text']) if self.cancel and not self.resume else ex
        self.refresh()
        gone = self.not_newest - self.earlier - sum(not reader.on_purpose(w) for w in bad.values())
        if 'checks' in self.stage_error:
            raise RuntimeError(self.stage_error['checks'] + '. Finished demos are kept. Use Copy problem details in Settings to report it.')
        change = self.changed(before)
        return dict(change, text=('Every scanned demo has the newer checks now.' if not self.not_newest and not bad else 'The newer checks are done.' + self.failed_text(bad, 'could not be checked again') + (
            ' %s could not be checked again, because the demo file is no longer there.' % count(gone, 'demo') if gone > 0 else '')) + change['text'])

    def changed(self, before):
        """Who is on the list of players who stand out now and was not before, and the other way round. The text has no names, because it can end up in the problem details."""
        now, name = set(moments.put_forward(self.data['moments'])), lambda k: ((self.data.get('people') or {}).get(k) or {}).get('name') or 'somebody'
        new, gone = now - before, before - now
        text = ' and '.join('%d player%s %s' % (len(x), ' is' if len(x) == 1 else 's are', t) for x, t in ((new, 'new on the list'), (gone, 'not on it any more')) if x)
        return dict(text=' %s.' % text if text else ' The same players stand out as before.', new=sorted(map(name, new)), gone=sorted(map(name, gone)))

    def try_again(self):
        """Once more, only for the steps that did not work."""
        steps, root = {k for x in self.problem_list() if not x['left_out'] for w in x['why'] for k in w['stages']}, self.settings['demo_folder']
        if not steps - {'part'}:
            return 'There is nothing to try again: what can be read of these demos was checked.' if steps else 'There is nothing to try again.'
        if steps & {'scan', 'checks'}:
            self.analyze(root, self.dirs['reports'], 3 if 'plays' in steps else 2)
        if 'plays' in steps:
            n = 3 if steps & {'scan', 'checks'} else 1
            self.find_plays(root, self.dirs['reports'], {p: s for p, s in self.demo_files().items() if self.failed(p, s, 'plays')}, n, n)
        self.refresh()
        left = [x for x in self.problem_list() if not x['left_out']]
        return 'It worked. Every demo is checked now.' if not left else '%s still could not be checked%s.' % (count(len(left), 'demo'), ': ' + left[0]['why'][0]['why'] if len(left) == 1 else '')

    def end_scan(self):
        if self.proc and self.proc.poll() is None:
            if os.name == 'nt':                  # the analyzer has helper processes; end them together
                subprocess.run(['taskkill', '/PID', str(self.proc.pid), '/T', '/F'], capture_output=True, creationflags=media.NO_WINDOW)
            else:
                try:
                    os.killpg(self.proc.pid, 15)
                except OSError:
                    self.proc.terminate()

    # ------------------------------------------------------------------------------------------ jobs
    def log(self, text):
        with self.lock:
            self.job['log'] = (self.job['log'] + [text])[-200:]

    def note(self, text, frac=None, log=True):
        with self.lock:
            self.job['text'] = text
            if log:
                self.log(text)
            if frac is not None:
                self.job['frac'] = frac

    def pace(self, step, steps, n, of):
        """How far a scan is, and when it should be done. A scan of several demos has two steps: the analyzer, then the studio's own
        checks. Each step is timed by itself, because one demo does not take equally long in both."""
        now = time.time()
        with self.lock:
            p = self.job.get('pace') or {}
            if p.get('step') != step:
                p = dict(step=step, since=now if step > 1 else self.job.get('began', now))
            p.update(steps=steps, n=n, of=of, left=None)
            took = now - p['since']
            if of and n >= max(2, min(of, 2 * workers(self.settings['speed']))) and took > 15:
                p['left'] = took / n * (of - n) + took / n * of * (sum(STEP_COST[step:steps]) / STEP_COST[step - 1])
            p['at'] = now
            cost = STEP_COST[:steps]
            frac = (sum(cost[:step - 1]) + cost[step - 1] * (n / of if of else 0)) / sum(cost)
            x = self.part
            if x:                                            # what counts is the whole folder
                at = x['base'] + frac * x['size']
                if x['quick'] or not x['ref']:               # finishing what was started is quicker than the rest will be
                    x['ref'] = (now, at)
                t, k = now - x['ref'][0], at - x['ref'][1]
                p = dict(step=step, since=p['since'], steps=1, n=int(at), of=x['total'], left=t / k * (x['total'] - at) if t > 60 and k > 5 else None, at=now, portions=True)
                frac = at / x['total']
            self.job.update(pace=p, frac=frac)

    def pause(self):
        """A long scan makes way for a recording, and goes on by itself afterwards, see watch()."""
        self.resume = time.time() + 3600
        self.cancel = True
        self.end_scan()
        end = time.time() + 30
        while self.job['state'] == 'running' and time.time() < end:
            time.sleep(.1)
        if self.job['state'] == 'running':
            self.resume = time.time() + PAUSE_S
            raise RuntimeError('The scan is still finishing something. Try again in a moment.')

    def start(self, kind, fn, *a):
        if kind in ('capture', 'export', 'stats') and self.part and self.job['state'] == 'running' and self.job['kind'] == 'scan':
            self.pause()
        with self.lock:
            if self.job['state'] == 'running':
                raise RuntimeError('Please wait until the current task finishes.')
            self.cancel, self.resume = False, 0 if kind == 'scan' else self.resume
            self.job = dict(kind=kind, state='running', text='Starting', frac=0, log=[], result=None, began=time.time())

        def go():
            if kind != 'load':
                self.journal(kind=kind, at=time.strftime('%Y-%m-%d %H:%M'))
            stay_awake(True, kind in ('capture', 'export'))
            try:
                res = fn(*a)
                with self.lock:
                    self.job.update(state='done', text=res if isinstance(res, str) else res.get('text', 'Done'), frac=1,
                                    result=res if isinstance(res, dict) else None)
            except Exception as ex:
                if not isinstance(ex, (RuntimeError, gameplay.CaptureError)):
                    traceback.print_exc()
                with self.lock:
                    self.job.update(state='failed', text=str(ex) or type(ex).__name__)
            if self.resume and kind != 'scan':
                self.resume = time.time() + (1 if kind == 'stats' else PAUSE_S)      # somebody may want to record another one
            self.journal()
            self.version += 1
        threading.Thread(target=go, daemon=True).start()

    # ------------------------------------------------------------------------------------------ moments and media
    def big(self):
        try:
            return sum(1 for f in os.scandir(os.path.join(self.reports, 'data')) if f.name not in self.read_before) > 300
        except OSError:
            return False

    def open_results(self):
        """Reads the results. Thousands of them take a while the first time, so that happens behind the window."""
        if self.big():
            self.loading = True
            self.start('load', self.load_big)
        else:
            self.refresh()

    def begin(self):
        """Everything that has to be read before there is something to show."""
        self.loading = True
        self.start('load', self.load_big, True)

    def load_big(self, clips=False):
        try:
            if clips:
                self.recheck_clips()
                try:
                    self.leave_out()
                except OSError:
                    traceback.print_exc()
            self.refresh(lambda i, n: self.note('Reading results, %s of %s' % (format(i, ','), format(n, ',')), i / max(1, n), log=False))
        finally:
            self.loading = False
        return '%s ready.' % count(self.data['demos'], 'demo')

    def refresh(self, progress=None):
        singles = self.singles()
        now = [stamp_of(r) for r in [self.reports] + [r for r, _ in singles]] + self.looked
        if self.loaded[0] != now:                            # with thousands of demos this takes seconds, so only when there is something new
            self.loaded = now, moments.load_all(self.reports, singles, os.path.join(self.dirs['cache'], 'results_read.jsonl'), progress, self.looked, not self.settings['results_folder'])
        d = dict(self.loaded[1], moments=[dict(m) for m in self.loaded[1]['moments']])
        try:
            self.read_before = {f.name for f in os.scandir(os.path.join(self.reports, 'data'))}
        except OSError:
            self.read_before = set()
        d['moments'] += self.own_clips() + self.play_moments() + [dict(m) for m in self.found['items']]
        for m in d['moments']:
            if m['id'] in self.drawn:
                self.with_drawing(m)
            m['verdict'] = self.verdicts.get(m['id'], '')
            m['watched'] = m['id'] in self.watched
            m['media'] = self.media_for(m)
            m['problem'] = self.fails.get(m['id'], '')
            m['demo_found'] = bool(self.demo_path(m))
        with self.lock:
            self.data, self.earlier = d, self.earlier_demos()
            self.version += 1

    def earlier_demos(self):
        """How many scanned demos still have results of older checks and can be looked at again: not those whose file is gone, that are left out on purpose, or that did not work in this version."""
        path, self.not_newest = os.path.join(self.dirs['reports'], triggers.STORE), 0
        if self.settings['results_folder'] or not self.read_before:
            return 0
        try:
            stamp = os.stat(path).st_mtime_ns
        except OSError:
            stamp = None
        if self.rules[0] != stamp or stamp is None:
            rules = {}
            if stamp is not None:
                with open(path, 'rb') as f:                      # reading all of it as JSON would take seconds
                    for line in f:
                        a = STORE_LINE.match(line)
                        if a and int(a[2]) == triggers.VERSION:
                            r = STORE_RULE.search(line)
                            rules[json.loads(a[1])] = int(r[1]) if r else 0
            self.rules = stamp, rules
        no = {slug(p) for p in self.demo_files() for x in [self.problems.get(self._k(p))] if x and reader.on_purpose(x['why'].get('checks', ''))}
        self.not_newest = sum(self.rules[1].get(f[:-5]) != triggers.RULE for f in self.read_before if f.endswith('.json') and f[:-5] not in no)      # moments.load_all also counts those that were looked at and had nobody to measure
        n = 0
        for p, st in self.demo_files().items():
            if slug(p) + '.json' in self.read_before and self.rules[1].get(slug(p)) != triggers.RULE:
                x = self.problems.get(self._k(p))
                n += not (x and x['stamp'] == list(st) and 'checks' in x['why'] and (reader.on_purpose(x['why']['checks']) or self.tried(x, 'checks') == VERSION))
        return n

    def gameplay_file(self, m, look=''):
        """The exact time window is part of the name, so a clip made for other times is never shown for this moment."""
        return os.path.join(self.dirs['gameplay'], '%s_%d-%d%s.mp4' % (m['id'], m['start'], m['end'], '_' + look if look else ''))

    def replay_file(self, m, look=None):
        a, b = gameplay.replay_window(m)
        usual = 'glow' if gameplay.replay_kind(m) == 'wall' else ''        # the names older versions used
        look = gameplay.looks()[1] if look is None else look
        return os.path.join(self.dirs['gameplay'], '%s_%d-%d_%s%s.mp4' % (m['id'], a, b, gameplay.replay_kind(m), '' if look == usual else '-' + (look or 'off')))

    def filmed(self, m):
        """Which versions of this moment exist: 'm:' clips and 'r:' replays, each with its look. 'x:' is a replay that could not be made."""
        if m['origin'] == 'own':
            return []
        have = self._listing(self.dirs['gameplay'])
        out = ['m:' + k for k in ('', 'glow', 'lines', 'glow-part', 'lines-part') if os.path.basename(self.gameplay_file(m, k)) in have]
        for k in ('', 'glow', 'lines'):
            f = os.path.basename(self.replay_file(m, k))
            out += ['r:' + k] if f in have else ['x:' + k] if f in self.no_replay else []
        return out

    def ready(self, m, c):
        """Is this moment filmed the way the clip asks for?"""
        md = self.usable(m, c)
        if not md or md['source'] != 'gameplay' or c.get('replay') is False:
            return bool(md)
        k = md['replay_look']
        return any(x in self.filmed(m) for x in ('r:' + k, 'x:' + k))

    def own_clips(self):
        """Videos added by hand. They are never analyzed, and the finished video says so."""
        out = []
        for f in sorted(os.listdir(self.dirs['own'])):
            if f.endswith('.mp4') and '.part' not in f:
                name = f[:-4]
                out.append(dict(id='own_' + hashlib.sha1(f.encode()).hexdigest()[:16], origin='own', file=f, title=name, player=name, key='own:' + f,
                                target='', target_key='', steam='', level='', status='', map='', demo='', demo_clock='', t=0, t0=0, t1=0, start=0, end=0,
                                checks=[], aka=[], reasons=[], kinds=[], cautions=[], explained=[], unexplained=[], pattern=[], strength='', suggested=True, follow=False,
                                client=None, stems=[], sha1='', size=0, version='', gametype='', date='', root='',
                                public=dict(say=[], against=[], pro=[], habit='')))
        return out

    def usable(self, m, c=None):
        """Real footage that may go into a video. Reconstructions never do, nor Quake Live clips from someone else's view."""
        md = self.media_for(m, c)
        return md if md and (md['source'] in ('gameplay', 'own') or md['source'] == 'gameplay_ql' and not m['follow']) else None

    def steam_name(self, m):
        return steam.name(m.get('steam'), os.path.join(self.dirs['cache'], 'steam_names.json'), self.reports, self.settings['steam_names'])

    def qlstats(self, sid):
        """Rating and earlier names from qlstats.net, through the analyzer's own polite and cached lookup. Background only:
        it never changes a score. dict(rating, names)."""
        out = dict(rating='', names=[])
        if not (self.settings['steam_names'] and steam.valid(sid)) or time.time() < self.qlstats_off:
            return out
        try:
            with self.net_lock:
                if self.online is None:
                    if self.analyzer() not in sys.path:
                        sys.path.append(self.analyzer())
                    import qla_online
                    self.online = qla_online.Online(os.path.join(self.dirs['cache'], 'online'), log=lambda *a: None)
                    self.online._fetch = lambda url: fetch_text(url, self.online)
                was = self.online.failures
                r = (self.online.ratings([sid]) or {}).get(sid) or {}
                if self.online.failures > was:                # not reachable: leave it alone for a while
                    self.qlstats_off = time.time() + 600
                    return out
                best = max(r.items(), key=lambda x: x[1][1], default=None)
                if best and best[1][1]:
                    out['rating'] = '%s rating %d after %s games' % (best[0].upper(), best[1][0], format(best[1][1], ','))
                out['names'] = list(dict.fromkeys(steam.plain(n) for n, _ in self.online.aliases(sid)))[:8]
        except Exception:
            self.qlstats_off = time.time() + 600
        return out

    # ------------------------------------------------------------------------------------------ reports
    def reports_list(self):
        import report
        have = {x['sha1'] for x in self.data['list']}
        return [dict(id=r['id'], title=r['title'], updated=r['updated'], demos=len(r['demos']), only=r['only'], hide=r['hide'], new=len(have - set(r['demos'])),
                     listed=len(report.people(r)), files=[f for f in r.get('files') or [] if os.path.isfile(os.path.join(self.dirs['shared'], f))])
                for r in report.every(self.dirs['saved'])]

    def make_report(self, d):
        """A new report, or more demos for an ongoing one."""
        import report
        r = report.load(self.dirs['saved'], d['id']) if d.get('id') else report.new(d.get('title'), d.get('only'), d.get('hide'))
        demos = self.data['list']
        if d.get('demo'):
            demos = [x for x in demos if x['sha1'] == d['demo']]
        elif d.get('scope') == 'last':
            demos = [x for x in demos if x['sha1'] in set(self.last_scan)]
        if not demos:
            raise RuntimeError('There are no checked demos to put in it yet.')
        off = set(self.settings['checks_off'])
        r['off'], r['quiet'] = sorted(off), self.data.get('quiet', 0) if d.get('scope') != 'last' and not d.get('demo') else 0
        n = report.add(r, demos, [m for m in self.data['moments'] if m['origin'] == 'own' or m['origin'] != 'play' and (not m['checks'] or set(m['checks']) - off)])
        self.note('Writing the report', 0.3)
        names = {}
        if not r['hide']:
            for sid in [ms[0]['steam'] for _, ms in report.people(r)][:60]:
                names[sid] = self.steam_name(dict(steam=sid))
        now = {m['id']: m for m in self.data['moments']}

        def still(i):
            m = now.get(i)
            if not m or r['hide'] or (m['media'] or {}).get('source') != 'gameplay':
                return ''
            return self.picture(m['media']['path'], 'still', (m['t'] - m['start']) / 1000)
        r['files'] = report.write(r, self.dirs['shared'], browser(), still, names)
        report.save(self.dirs['saved'], r)
        return dict(text='%s saved, %s%s.' % (r['title'], count(len(r['demos']), 'demo'), ', %d new' % n if d.get('id') else ''), report=r['id'])

    def case(self, d):
        """Opens, changes, removes or saves the case file of one player."""
        key = str(d.get('key') or '')
        if d.get('remove'):
            self.cases.pop(key, None)
        else:
            c = self.cases.get(key)
            c = c or self.new_case(key)
            if key in self.cases or d.get('notes') or d.get('status', 'new') != 'new':       # only looking somebody up leaves nothing behind
                self.cases[key] = cases.change(c, d)
        self._save(os.path.join(self.home, 'cases.json'), self.cases)
        self.version += 1
        return None if d.get('remove') else self.case_view(key)

    def new_case(self, key):
        m = next((m for m in self.data['moments'] if m['origin'] not in ('play', 'own') and cases.key_of(m) == key), None)
        p = (self.data.get('people') or {}).get(key)
        if not m and not p:
            raise RuntimeError('That player is not in the demos that were checked.')
        return cases.empty(key, m['player'], m['steam']) if m else cases.empty(key, p['name'], moments.steam_of(key))

    def look_up(self, key):
        """Everything about any player of the checked demos, also when nothing was flagged. Their most telling seconds become moments that can be watched."""
        self.new_case(key)
        if key not in self.looked:
            self.looked = (self.looked + [key])[-12:]
            self._save(os.path.join(self.home, 'looked_up.json'), self.looked)
            self.refresh()
        return self.case_view(key)

    def people(self):
        """For the search: everybody who is in the checked demos, those in most of them first."""
        flagged = {cases.key_of(m) for m in self.data['moments'] if m['suggested'] and m['origin'] not in ('play', 'own')}
        return sorted((dict(key=k, flagged=k in flagged, **p) for k, p in (self.data.get('people') or {}).items()), key=lambda p: (-p['matches'], p['name'].lower()))

    def case_view(self, key):
        c = self.cases.get(key) or self.new_case(key)
        ms = cases.evidence(key, self.data['moments'])
        return c and dict(c, covers=cases.coverage(key, self.data['list'], self.problem_list()), level=ms[0]['level'] if ms else '', compared=cases.compared(key, self.data.get('tally') or {}), result=cases.result(key, self.data) if key in (self.data.get('people') or {}) else None, aim=cases.aims((self.data.get('aim') or {}).get(key)), answers=cases.answer((self.data.get('aim') or {}).get(key), c['name']), saved=key in self.cases, statuses=cases.STATUS,
                          moments=[dict(id=m['id'], title=m['reasons'][0]['title'], map=m['map'], clock=m['demo_clock'], strength=m['strength'], verdict=m['verdict']) for m in ms])

    def save_case(self, d):
        c = self.cases.get(str(d.get('key') or '')) or self.new_case(str(d.get('key') or ''))
        self.note('Writing the case file', 0.3)
        doc = cases.document(c, self.data['moments'], self.data['list'], self.problem_list(), VERSION, bool(d.get('share')), bool(d.get('hide')), self.data.get('tally'), self.data)
        files = cases.write(doc, self.dirs['shared'], browser())
        c['files'] = (c.get('files') or [])[-20:] + [files[0]]
        self.cases[c['key']] = c
        self._save(os.path.join(self.home, 'cases.json'), self.cases)
        return dict(text='Saved: %s' % files[0], file=files[0])

    # ------------------------------------------------------------------------------------------ the blind check
    def blind_file(self, n, j):
        return os.path.join(self.dirs['blind'], '%02d_%d.mp4' % (int(n), int(j)))

    def blind_have(self, n, j, c):
        """Is this film there, and is it a film of exactly this clip? One that was left over from another portion, or put there by hand, is not shown."""
        return bool(self.blind_film(n, j, c))

    def blind_film(self, n, j, c):
        """The SHA-256 of that film, read from the file itself, or '' when it is not there or not the one that was written down. Size and date say nothing: both can be put back."""
        f = self.blind_file(n, j)
        x = (self._load(os.path.join(self.dirs['blind'], 'films.json')) or {}).get(os.path.basename(f))
        try:
            return x['sha256'] if x and x['clip'] == blind.stamp(c) and fingerprint(f) == x['sha256'] else ''
        except OSError:
            return ''

    def blind_fix(self, b):
        """Before anybody watches a portion of a test: which films both people get to see. From then on nothing is recorded for it any more."""
        blind.lock(b, [[self.blind_film(k, j, c) or None for j, c in enumerate(x['clips'])] for k, x in enumerate(b['items'])])
        self._save(os.path.join(self.home, 'blind_check.json'), b)

    def blind_made(self, n, j, c):
        """Writes down which clip a film shows, as soon as it was filmed."""
        f, p = self.blind_file(n, j), os.path.join(self.dirs['blind'], 'films.json')
        self._save(p, dict(self._load(p) or {}, **{os.path.basename(f): dict(clip=blind.stamp(c), sha256=fingerprint(f))}))

    @in_turn
    def blind_view(self, pass_=''):
        """What the screen may show. Before the last answer nothing in it says who anybody is, or who was put forward. Clips are only named to whoever said that it is their turn (pass_)."""
        b = self._load(os.path.join(self.home, 'blind_check.json'))
        test = self.blind_test()
        if not b:
            return dict(there=False, listed=len(blind.listed(self.data)), test=test)
        fixed = b.get('films') is not None
        if b.get('test') and fixed and blind.turn(b) is not None:      # is everything that somebody is still to see as it was fixed?
            off = [k for k, x in enumerate(b['items']) if str(x['set']) not in b['gone'] and any(str(k) not in r['answers'] for r in b['rounds']) and [self.blind_film(k, j, c) for j, c in enumerate(x['clips'])] != [f['sha256'] for f in b['films'][k]]]
            for k in off:
                blind.lose(b, k)
            if off:
                self._save(os.path.join(self.home, 'blind_check.json'), b)
        i, mine = blind.turn(b), blind.seat(b, pass_) is not None
        names = lambda k: ((self.data.get('people') or {}).get(k) or {}).get('name') or 'Not in the results any more'
        r = b['rounds'][i] if i is not None else dict(order=[], answers={})
        least = {}                                            # when one clip of somebody could not be recorded, nobody of that set is shown more than the others
        there = [[] if b.get('test') and fixed and str(x['set']) in b['gone'] else [j for j, c in enumerate(x['clips']) if self.blind_have(k, j, c)] for k, x in enumerate(b['items'])]
        for k, x in enumerate(b['items']):
            have = len(there[k])
            least[x['set']] = min(have, least.get(x['set'], blind.CLIPS)) if have else least.get(x['set'], blind.CLIPS)
        if b.get('test') and i is None:                       # what came out is shown when everything of the test was watched, so that nobody is influenced by the part before
            self.keep_answers(b)
            test = self.blind_test()
            return dict(there=True, made=b['made'], watchers=2, turn=None, result=None, items=[], test=test, of_test=True)
        ready = [0 if b.get('test') and not fixed else min(len(there[k]), least[x['set']]) for k, x in enumerate(b['items'])]
        return dict(there=True, made=b['made'], watchers=len(b['rounds']), turn=i, result=self.blind_result(b, names), of_test=bool(b.get('test')), fixed=fixed, films=[sum(map(len, there)), sum(len(x['clips']) for x in b['items'])],
                    ask=i is not None and not mine, begun=bool(r.get('begun')), part=b.get('part'),
                    items=[dict(n=n, clips=there[k][:ready[k]] if mine else [], ready=ready[k], of=len(b['items'][k]['clips']), done=str(k) in r['answers'], out=str(b['items'][k]['set']) in (b.get('gone') or {})) for n, k in enumerate(r['order'])])

    def blind_test(self):
        """The sets of a test on new demos, when somebody put them there (research/holdout.py writes them): how far they were watched, and at the end what came out."""
        t = self._load(os.path.join(self.home, 'blind_sets.json'))
        if not t or not t.get('sets'):
            return None
        done = [b for b in self._load(os.path.join(self.home, 'blind_done.json')) or [] if b.get('test') == t['test']]
        ready, wrong = {b['part'] for b in done if not blind.part_wrong(b, t)}, blind.sets_wrong(t) and blind.test_wrong(done, t)
        left = next((n for n in range(blind.portions(t)) if n not in ready), None)
        why = blind.test_wrong(done, t)
        return dict(sets=len(t['sets']), portions=blind.portions(t), done=len(ready), next=None if wrong else left, text=blind.test_text(done, t) if not why else None, wrong=why if wrong or left is None else '')

    def keep_answers(self, b):
        p = os.path.join(self.home, 'blind_done.json')
        done = self._load(p) or []
        if not any(x['made'] == b['made'] and x['rounds'] == b['rounds'] or b.get('test') and (x.get('test'), x.get('part')) == (b['test'], b['part']) for x in done):
            done.append(b if b.get('test') else dict(b, items=[dict(x, clips=[dict(id=c['id'], t=c['t'], sha1=c.get('sha1')) for c in x['clips']]) for x in b['items']]))      # those of a test have to say everything that was shown
            self._save(p, done)
        return done

    def blind_result(self, b, names):
        """What came out, and all finished checks together: one check holds at most ten people who were put forward, and the plan asks for twenty."""
        r = blind.result(b, names)
        if r:
            all_ = blind.together(self.keep_answers(b))
            r['text'] += [all_] if all_ else []
        return r

    @in_turn
    def blind_clip(self, pass_, n, j):
        """The film of clip j of whoever is n-th for the one with this pass, read once: what is sent is what was looked at here. b'' when it is not their turn, or not the film that was fixed."""
        b = self._load(os.path.join(self.home, 'blind_check.json'))
        k = blind.asked(b, pass_, n) if b else None
        if k is None or not 0 <= j < len(b['items'][k]['clips']) or b.get('test') and (b.get('films') is None or str(b['items'][k]['set']) in b['gone']):
            return b''
        want = b['films'][k][j]['sha256'] if b.get('test') else self.blind_film(k, j, b['items'][k]['clips'][j])
        try:
            with open(self.blind_file(k, j), 'rb') as f:
                film = f.read()
        except OSError:
            return b''
        return film if hashlib.sha256(film).hexdigest() == want else b''

    @in_turn
    def blind_sent(self, pass_, n, j):
        """All of that film went out. Written down for whoever watches now, unless somebody else took over meanwhile."""
        p = os.path.join(self.home, 'blind_check.json')
        b = self._load(p)
        if b and b.get('test') and blind.sent(b, pass_, n, j):
            self._save(p, b)

    def blind_make(self, d):
        """Chooses the people and records their clips, without names."""
        p = os.path.join(self.home, 'blind_check.json')
        b = None if d.get('new') else self._load(p)
        if d.get('test') and (not b or b.get('test') and blind.turn(b) is None):
            t, now_ = self._load(os.path.join(self.home, 'blind_sets.json')), self.blind_test()
            if now_ and blind.sets_wrong(t):
                raise RuntimeError('The clips of this test cannot be used: %s.' % blind.sets_wrong(t))
            if not now_ or now_['next'] is None:
                raise RuntimeError('Everything of the test was watched already.')
            if t.get('version') != VERSION:
                raise RuntimeError('These clips belong to a test of version %s. Please record them with that version.' % t.get('version'))
            for f in os.listdir(self.dirs['blind']):
                os.remove(os.path.join(self.dirs['blind'], f))
            b = blind.part_of(t, now_['next'], VERSION)
            self._save(p, b)
        if not b:
            who = blind.choose(self.data, max(1, min(10, int(d.get('most') or 5))))
            if not who:
                raise RuntimeError('Nobody is put forward at the moment, so there is nothing to compare.')
            self.note('Choosing the clips')
            data = moments.load_all(self.reports, self.singles(), os.path.join(self.dirs['cache'], 'results_read.jsonl'), None, [q for k, some in who for q in [k] + some], not self.settings['results_folder'], False)
            items = blind.sets(who, data['moments'], self.demo_path, data['list'])
            if not items:
                raise RuntimeError('No clips of these players and of others from the same demos can be made. The demos may not be in the demos folder any more.')
            for f in os.listdir(self.dirs['blind']):
                os.remove(os.path.join(self.dirs['blind'], f))
            b = blind.new(items, VERSION, d.get('watchers') or 1)
            self._save(p, b)
        if b.get('test') and b.get('films') is not None:
            raise RuntimeError('What is watched in this portion was fixed before the first person began. Nothing is recorded for it any more.')
        jobs = [dict(m=m, demo=self.demo_path(m), out=self.blind_file(i, j), replay=False, seen='', at=(i, j)) for i, x in enumerate(b['items']) for j, m in enumerate(x['clips']) if not self.blind_have(i, j, m)]
        for q in jobs:
            if os.path.isfile(q['out']):
                os.remove(q['out'])                          # of another clip
        for q in jobs if b.get('test') else ():              # before anything is filmed: is it the very demo that was sealed?
            if fingerprint(q['demo'] or os.devnull) != q['m']['sha256']:
                raise RuntimeError('A demo of this test is missing, or is not the one that was tested any more. Nothing was recorded.')
        at, of, bad = [0], max(1, len(jobs)), ''
        step = lambda n: self.note('Recording without names, clip %d of %d' % (min(of, int(n) + 1), of), min(1, n / of), log=False)
        cfg = dict(wolfcam=self.wolfcam(), ql_dir=self.ql_dir(), extractor=self.extractor(), home=self.dirs['engine'], cancel=lambda: self.cancel, window=gameplay.window(self.settings['window']),
                   hidden=self.settings['window'] == 'hidden', clean='blind', modes=list(gameplay.MODES), note=lambda j, n, _: step(at[0] + n))
        step(0)
        try:
            for at[0] in range(0, len(jobs), gameplay.RUN_MOST):
                part = jobs[at[0]:at[0] + gameplay.RUN_MOST]
                mode = self.best_first(cfg['modes'], part[0]['m'], False)[0]
                fps = gameplay.SMOOTH_FPS if mode.get('raw') else gameplay.FPS
                if len(part) > 1 and (not mode.get('raw') or gameplay.all_fit(part, self.dirs['engine'], fps)):
                    gameplay.record_run(part, cfg, lambda j: None, video=mode, fps=fps, clean='blind')
                for n, j in enumerate(part):
                    if not self.cancel and not os.path.isfile(j['out']):
                        step(at[0] + n)
                        try:
                            self.record(j['m'], j['out'], cfg, False, '')
                        except gameplay.Closed:
                            raise
                        except gameplay.CaptureError as ex:
                            bad = str(ex)
                for j in part:
                    if os.path.isfile(j['out']):
                        self.blind_made(*j['at'], j['m'])
                if self.cancel:
                    break
        except gameplay.Closed:
            self.cancel = self.job['closed'] = True
            for j in jobs:
                if os.path.isfile(j['out']) and not self.blind_have(*j['at'], j['m']):
                    self.blind_made(*j['at'], j['m'])
        if b.get('test') and all(self.blind_have(k, j, c) for k, x in enumerate(b['items']) for j, c in enumerate(x['clips'])):
            self.blind_fix(b)
        v = self.blind_view()
        if b.get('test') and not v['fixed'] and v['films'][0]:
            return '%d of %d clips are ready. Press Watch the test, and record the rest.' % tuple(v['films'])
        ready = sum(x['ready'] == x['of'] for x in v['items'])
        if not any(x['ready'] for x in v['items']):
            raise RuntimeError('Nothing was recorded. ' + bad)
        return 'The blind check is ready: %d players.' % ready if ready == len(v['items']) else '%d of %d players are ready. Open the blind check and record the rest.' % (ready, len(v['items']))

    @in_turn
    def blind_answer(self, d):
        p = os.path.join(self.home, 'blind_check.json')
        b = self._load(p)
        if d.get('remove'):
            if b and b.get('test') and not (blind.turn(b) is None) and any(r['answers'] for r in b['rounds']):
                raise RuntimeError('This belongs to a test, and answers of a test cannot be deleted. Please go on until the last player.')
            for f in os.listdir(self.dirs['blind']):
                os.remove(os.path.join(self.dirs['blind'], f))
            if os.path.isfile(p):
                os.remove(p)
            return self.blind_view()
        if not b:
            raise RuntimeError('There is no blind check at the moment.')
        if d.get('skip') and b.get('test'):
            if self.job['state'] == 'running':
                raise RuntimeError('The clips are still being recorded.')
            self.blind_fix(b)
            return self.blind_view()
        if 'begin' in d:                                     # I am person so-and-so: the only way to a pass
            pass_ = blind.begin(b, d['begin'])
            self._save(p, b)
            return dict(self.blind_view(pass_), **{'pass': pass_})
        if d.get('skip'):                                    # whoever has no clip cannot be judged, and that is counted
            for x in self.blind_view()['items']:
                if not x['done'] and not x['ready']:
                    blind.leave(b, x['n'])
        else:
            blind.answer(b, d.get('n', -1), d)
        self._save(p, b)
        return self.blind_view(str(d.get('pass') or ''))

    def delete_report(self, rid):
        """Takes the report off the list. The files already made stay in the Reports folder."""
        import report
        report.load(self.dirs['saved'], rid)
        os.remove(os.path.join(self.dirs['saved'], rid + '.json'))

    # ------------------------------------------------------------------------------------------ starting over
    def clear(self, what):
        """Only the app's own data. Demos, finished videos, written reports, Quake Live and results made elsewhere are never touched."""
        def empty(folder):
            for f in os.listdir(folder):
                p = os.path.join(folder, f)
                shutil.rmtree(p, ignore_errors=True) if os.path.isdir(p) else os.remove(p)

        def drop(*names):
            for n in names:
                if os.path.isfile(os.path.join(self.home, n)):
                    os.remove(os.path.join(self.home, n))
        if 'results' in what:
            self.unpick()
            empty(self.dirs['reports'])
            empty(self.dirs['single'])
            drop('scanned.json', 'last_scan.json', 'scan_problems.json', 'found_kills.json')
            self.problems, self.found = {}, dict(ask=None, items=[], unseen=0, more=0)
            p = os.path.join(self.dirs['cache'], 'results_read.jsonl')
            if os.path.isfile(p):
                os.remove(p)
            moments.forget()
            self.done, self.seen, self.last_scan, self.settings['results_folder'] = {}, {}, [], ''
            self._save(self.set_path, self.settings)
        if 'calls' in what:
            drop('cases.json', 'looked_up.json', 'blind_check.json', 'blind_done.json', 'blind_sets.json')
            empty(self.dirs['blind'])
            self.looked = []
            self.cases = {}
            drop('your_calls.json', os.path.join('projects', 'current.json'), os.path.join('projects', 'plays.json'))
            self.verdicts = {}
            drop('watched.json')
            self.watched = set()
        if 'clips' in what:
            empty(self.dirs['gameplay'])
            drop('failed_recordings.json', 'clips_checked.json')
            self.fails = {}
        if 'reports' in what:
            empty(self.dirs['saved'])
        if 'settings' in what:
            keep = self.settings.get('shortcut')
            self.settings = dict(self.fresh, **({'shortcut': keep} if keep else {}))
            self._save(self.set_path, self.settings)
            self.set_speed()
        self.files_seen = self.names_seen = (0, '', {})
        self.refresh()

    def media_for(self, m, c=None):
        """Best picture available for a moment: own gameplay, then Quake Live recordings, then the reconstruction.
        c: a clip with its own see-through choice (xray, xstyle). Without it, or with any=True in it, another version will do."""
        if m['origin'] == 'own':
            return dict(source='own', path=os.path.join(self.dirs['own'], m['file']))
        look, again = gameplay.looks((c or {}).get('xray'), (c or {}).get('xstyle'))
        strict = c and not c.get('any')
        for k in (look,) if strict else (look, 'glow', 'glow-part', '') + (('lines', 'lines-part') if again == 'lines' else ()):
            p = self.gameplay_file(m, k)
            if os.path.isfile(p):
                for g in (again,) if strict else (again, 'glow', ''):
                    r = self.replay_file(m, g)
                    if os.path.isfile(r):
                        return dict(source='gameplay', path=p, replay=r, look=k, replay_look=g)
                return dict(source='gameplay', path=p, replay='', look=k, replay_look=again)
        if look and strict:                                     # only the studio's own recordings can show enemies through walls
            return None
        for s in m['stems']:
            p = os.path.join(m['root'], 'clips', s + '.mp4')
            if os.path.isfile(p):
                return dict(source='gameplay_ql', path=p)
        vd = os.path.join(m['root'], 'videos')
        for s in m['stems']:
            want = '%s__%s_r' % (s, m['steam'] or 'nosteamid')
            hits = [os.path.join(vd, f) for f in self._listing(vd) if f.startswith(want) and f.endswith('.mp4')]
            if hits:
                return dict(source='reconstruction', path=max(hits, key=os.path.getmtime))
        return None

    def _listing(self, d):
        try:
            key = (d, os.stat(d).st_mtime_ns)
        except OSError:
            return []
        if self._ls.get(d, (None,))[0] != key:
            self._ls[d] = (key, set(os.listdir(d)))
        return self._ls[d][1]

    def details(self):
        """What helps to find a problem, as text to paste. Names, folders, demo names, Steam IDs and addresses are taken out."""
        import platform
        lines = ['QL Clip Studio %s' % VERSION, '%s, Python %s' % (platform.platform(), platform.python_version()),
                 '%d cores, %.0f GB memory, videos made on: %s' % (CORES, MEMORY, media.card_name() or 'not known yet'),
                 'Recording, ms per picture: %s' % (', '.join('%s %s' % (k, v) for k, v in (self._load(os.path.join(self.home, 'recording_speed.json')) or {}).items()) or 'not measured yet'),
                 'Set up: video tools %s, WolfcamQL %s, Quake Live %s, demo reader %s' % tuple('yes' if x else 'NO' for x in (
                     not missing_parts() and media.ffmpeg(), self.wolfcam(), self.ql_dir(), self.extractor())),
                 'Settings: ' + ', '.join('%s %s' % (k, self.settings[k]) for k in ('speed', 'window', 'look_for', 'encoder', 'theme')) + (', using saved results' if self.settings['results_folder'] else ''),
                 'Demos checked %d, best plays from %d, moments %d' % (self.data['demos'], len(self.plays_list), len(self.data['moments'])),
                 'Last task: %s, %s: %s' % (self.job['kind'] or 'none', self.job['state'], self.job['text']), '', 'Activity:'] + self.job['log'][-40:]
        bad = self.problem_list()
        if self.stopped_early:
            lines.insert(-1, 'Ended in the middle of a task before: %s %s' % (self.stopped_early.get('kind'), self.stopped_early.get('stage') or ''))
        if bad:
            for title, some in (('Demos that did not work', [x for x in bad if not x['left_out']]), ('Demos left out on purpose', [x for x in bad if x['left_out']])):
                why = collections.Counter('%s: %s' % (w['what'], re.sub(r'\d+', 'N', w['why']) if x['left_out'] else w['why']) for x in some for w in x['why'])
                lines += ['', '%s: %d' % (title, len(some))] + ['%d x %s' % (n, w) for w, n in why.most_common(20)] if some else []
        try:
            with open(os.path.join(self.home, 'last_error.txt'), encoding='utf-8', errors='replace') as f:
                lines += ['', 'Last error of a scan:'] + [x[:300] for x in f.read().splitlines()][-45:]
        except OSError:
            pass
        try:
            with open(os.path.join(self.home, 'recording_log.txt'), encoding='utf-8', errors='replace') as f:
                lines += ['', 'Recording log:'] + [x[:300] for x in f.read().splitlines() if not x.startswith('    ') or re.search(r'error|could ?n.t|fail|GL_|sound|not found', x, re.I)][-40:]
        except OSError:
            pass
        who = {os.path.splitext(os.path.basename(x['file']))[0] for x in bad} | {n for m in self.data['moments'] for n in [m['player'], m['demo'], os.path.splitext(os.path.basename(m['file'].replace('\\', '/')))[0]] + (m['target'] or '').split(', ') + m['aka'] + [(m.get('by') or {}).get('name')]}
        return scrub('\n'.join(lines), who)

    def project_file(self, kind):
        """Suspicious moments and best plays each have a video of their own."""
        return os.path.join(self.dirs['projects'], 'plays.json' if kind == 'play' else 'current.json')

    def demo_path(self, m):
        if m.get('single'):
            return m['single'] if os.path.isfile(m['single']) else ''
        root = self.settings['demo_folder']
        for p in (os.path.join(root, (m['file'] or '').replace('\\', os.sep)), os.path.join(root, os.path.basename((m['file'] or '').replace('\\', '/')))):
            if m['file'] and os.path.isfile(p):
                return p
        p = self.demo_names().get(os.path.basename((m['file'] or '').replace('\\', '/')).lower(), '')
        return p if p and os.path.isfile(p) else ''

    def demo_names(self):
        """Demos by file name, for results made when the demos were in another folder. The right demo is confirmed before recording."""
        at, where, names = self.names_seen
        root = self.settings['demo_folder']
        if where != root or time.time() - at > 60:
            names = {os.path.basename(p).lower(): os.path.join(root, p) for p in (self.demo_files() if os.path.isdir(root) else {})}
            self.names_seen = (time.time(), root, names)
        return names

    def by_id(self, i):
        for m in self.data['moments']:
            if m['id'] == i:
                return m
        raise RuntimeError('That moment is no longer in the results. Refresh and try again.')

    def capture(self, ids):
        cfg = dict(wolfcam=self.wolfcam(), ql_dir=self.ql_dir(), extractor=self.extractor(), home=self.dirs['engine'],
                   cancel=lambda: self.cancel, window=gameplay.window(self.settings['window']), hidden=self.settings['window'] == 'hidden', clean=self.settings['clean'], modes=list(gameplay.MODES))
        # an entry is a moment's id, or dict(id, xray, xstyle, replay) for a clip with its own see-through choice
        ids = [c for c in (x if isinstance(x, dict) else dict(id=x) for x in ids) if self.by_id(c['id'])['origin'] != 'own']
        for c in ids:
            m = self.by_id(c['id'])
            if c.get('again') and self.demo_path(m):                       # an older recording, for which nothing could be drawn at the right place
                for f in os.listdir(self.dirs['gameplay']):
                    if f.startswith('%s_%d-%d' % (m['id'], m['start'], m['end'])) or f.startswith('%s_%d-%d' % (m['id'], *gameplay.replay_window(m))):
                        os.remove(os.path.join(self.dirs['gameplay'], f))
                self.drawn.pop(c['id'], None)
                m['drawn'] = m['fired'] = None
        ok, bad = 0, []
        self.draw([c['id'] for c in ids])
        try:
            self.many(ids, cfg)
        except gameplay.Closed:                                  # like Stop: nothing is tried again and nothing else opens
            self.cancel = self.job['closed'] = True
            ok = sum(os.path.isfile(self.gameplay_file(self.by_id(c['id']), gameplay.looks(c.get('xray'), c.get('xstyle'))[0])) for c in ids)
        for n, c in enumerate(ids):
            if self.cancel:
                break
            i = c['id']
            m = self.by_id(i)
            look, again = gameplay.looks(c.get('xray'), c.get('xstyle'))
            self.note('Recording %d of %d: %s at %s' % (n + 1, len(ids), m['player'], m['demo_clock']), n / len(ids))
            try:
                p, r = self.gameplay_file(m, look), self.replay_file(m, again)
                if not os.path.isfile(p):
                    self.record(m, p, cfg, False, look)
                    with self.lock:                          # it can be watched while its replay is still being recorded
                        m['media'], m['problem'] = self.media_for(m), ''
                        self.version += 1
                self.fails.pop(i, None)
                ok += 1
                if not self.cancel and c.get('replay') is not False and not os.path.isfile(r):
                    self.note('Recording the replay for %d of %d' % (n + 1, len(ids)), (n + 0.6) / len(ids))
                    try:
                        self.record(m, r, cfg, True, again)
                        self.no_replay.discard(os.path.basename(r))
                    except gameplay.Closed:
                        raise
                    except gameplay.CaptureError as ex:      # the clip itself is fine, so it is used without a replay
                        if not self.cancel:
                            self.no_replay.add(os.path.basename(r))
                        self.note('No replay for this one: %s' % ex)
            except gameplay.Closed:                              # like Stop: nothing is tried again and nothing else opens
                self.cancel = self.job['closed'] = True
            except gameplay.CaptureError as ex:
                if self.cancel:
                    break
                self.fails[i] = str(ex)
                bad.append(str(ex))
                self.note('Not recorded: %s' % ex)
        self._save(os.path.join(self.home, 'failed_recordings.json'), self.fails)
        self.refresh()
        if self.job.get('closed'):
            return CLOSED + (' %d of %d clips are ready.' % (ok, len(ids)) if len(ids) > 1 else '') + (AWAY if self.settings['window'] != 'hidden' else '')
        if self.cancel:
            return 'Stopped after %d of %d clips.' % (ok, len(ids))
        if not ok:
            raise RuntimeError('Nothing was recorded. %s' % (bad[0] if bad else ''))
        return '%d of %d clips recorded.%s' % (ok, len(ids), ' First problem: ' + bad[0] if bad else '')

    def draw(self, ids):
        """Works out where the enemy was and where the shots went, for suspected moments that have no recording yet. An older recording has another field of view, so nothing
        could be drawn on it at the right place."""
        todo = [i for i in ids if self.by_id(i)['origin'] not in ('own', 'play') and not self.by_id(i).get('drawn') and not [x for x in self.filmed(self.by_id(i)) if x[0] != 'x'] and self.demo_path(self.by_id(i))]
        if todo and not self.cancel:
            self.note('Working out where the shots went')
            self.picture_out(todo, True)

    def measure(self, i):
        """The numbers of every shot in one clip that is there already: how far beside the enemy, how long the enemy had been in view. Takes some seconds once, then they are kept."""
        m = self.by_id(i)
        with self.measuring:
            if m['origin'] != 'own' and m.get('fired') is None and self.demo_path(m):
                self.picture_out([i], bool(m.get('drawn')))
        return dict(shots=len(self.by_id(i).get('fired') or []))

    def picture_out(self, ids, fixed):
        """fixed: recorded with the field of view the drawing is made for, so that rings and lines land in the right place."""
        by = {}
        for i in ids:
            m = self.by_id(i)
            r = next(iter(m.get('reasons') or ()), {})
            by.setdefault(self.demo_path(m), []).append(dict(id=i, client=m.get('client'), key=m['key'], player=m['player'], target=r.get('of') or '', name=r.get('target') or m.get('target') or '', at=int(r.get('at') or (m['start'] + m['end']) // 2),
                                                             start=m['start'], end=m['end']))
        jobs, out = (os.path.join(self.dirs['cache'], '%s_%s.json' % (n, secrets.token_hex(6))) for n in ('pictures', 'drawn'))
        try:
            self._save(jobs, dict(extractor=self.extractor(), analyzer=self.analyzer(), reports=self.dirs['reports'], demos=[dict(path=p, moments=x) for p, x in by.items()]))
            p = subprocess.run([python(), os.path.join(HERE, 'pictures.py'), jobs, out], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=60 + 60 * len(by),
                               env=dict(os.environ, PYTHONIOENCODING='utf-8'), creationflags=media.NO_WINDOW)
            for line in p.stdout.decode('utf-8', 'replace').splitlines()[-8:]:
                self.log(line)
            got = self._load(out) or {}
        except (OSError, subprocess.SubprocessError) as ex:
            self.log('Nothing is drawn on these clips: %s' % ex)
            return
        finally:
            for f in (jobs, out):
                if os.path.isfile(f):
                    os.remove(f)
        with self.lock:
            for i in ids:
                x = got.get(i) or {}
                self.drawn[i] = dict(rows=x.get('rows') or self.by_id(i).get('drawn') or [], shots=x.get('shots') or [], fixed=bool(fixed and (x.get('rows') or self.by_id(i).get('drawn'))))
                self.with_drawing(self.by_id(i))
            self.version += 1
            p = os.path.join(self.dirs['cache'], 'drawn.json')
            with open(p + '.tmp', 'w', encoding='utf-8') as f:
                json.dump(self.drawn, f, separators=(',', ':'))
            os.replace(p + '.tmp', p)

    def with_drawing(self, m):
        x = self.drawn.get(m['id'])
        x = dict(rows=x, shots=None, fixed=True) if isinstance(x, list) else x or {}      # a list is what 0.25.0 to 0.26.0 kept, without the numbers of each shot
        m['drawn'], m['fired'] = x.get('rows') if x.get('fixed') else None, x.get('shots')

    def many(self, ids, cfg):
        """Several clips with one start of the game. Only to save time: capture() then records one at a time whatever is still missing."""
        kinds = {}
        for c in ids:
            m, (look, again) = self.by_id(c['id']), gameplay.looks(c.get('xray'), c.get('xstyle'))
            both = [(self.gameplay_file(m, look), False, look)] + ([(self.replay_file(m, again), True, again)] if c.get('replay') is not False else [])
            both = [dict(m=m, demo=self.demo_path(m), out=p, replay=r, seen=x) for p, r, x in both if not os.path.isfile(p)]
            if both:
                kinds.setdefault(m['origin'] == 'play', []).append(both)
        of, before = sum(len(b) for x in kinds.values() for b in x), 0
        for play, todo in kinds.items():                         # best plays look different: smoother, and without health and ammo
            while todo and not self.cancel:
                jobs = []
                while todo and len(jobs) + len(todo[0]) <= gameplay.RUN_MOST:
                    jobs += todo.pop(0)
                if len(jobs) < 2:
                    before += len(jobs)
                    continue
                jobs.sort(key=lambda j: j['replay'])             # first all clips, then the replays: they are ready to watch sooner
                mode = self.best_first(cfg['modes'], jobs[0]['m'], False)[0]
                fps = gameplay.SMOOTH_FPS if play and mode.get('raw') else gameplay.FPS
                if mode.get('raw') and not gameplay.all_fit(jobs, self.dirs['engine'], fps):
                    return
                began, shown = time.time(), [None]

                def note(j, n, _):
                    if shown[0] != n:
                        shown[0] = n
                        self.note('Recording %s%d of %d: %s at %s' % ('replay ' if j['replay'] else '', before + n + 1, of, j['m']['player'], j['m']['demo_clock']), (before + n) / of)

                def done(j):
                    self.log_recording(j['m'], j['replay'], mode, 'ok', began, dict(together=len(jobs)))
                    with self.lock:
                        self.no_replay.discard(os.path.basename(j['out']))
                        j['m']['media'], j['m']['problem'] = self.media_for(j['m']), ''
                        self.version += 1
                run = dict(cfg, note=note)
                ready = gameplay.record_run(jobs, run, done, video=mode, fps=fps, clean=play and bool(cfg.get('clean')))
                cfg['no_sound'] = run.get('no_sound')
                before += len(jobs)
                if ready < len(jobs) / 2:                        # something does not work here, so no more of these
                    return

    def record(self, m, out, cfg, replay, look=None):
        """Full HD first, and once more if it fails. Only then a simpler mode, and only for this batch: the next one starts with
        full HD again. Every try is written to recording_log.txt with the engine's own last words."""
        modes = self.best_first(cfg['modes'], m, replay)
        for n, mode in enumerate(modes):
            began = time.time()
            cfg['hidden'] = cfg.get('hidden') and not n             # something is wrong: from now on the window can be seen
            try:
                gameplay.record(m, self.demo_path(m), out, cfg, replay, video=mode, seen=look)
                self.learn(mode, m, replay, cfg.get('times') or {})
                self.log_recording(m, replay, mode, 'ok', began, cfg.get('times'))
                if not replay:
                    q = os.path.join(self.home, 'recording_speed.json')
                    ms = self._load(q) or {}
                    ms['clips'] = (ms.get('clips') or [])[-6:] + [round(time.time() - began, 1)]          # how long one takes on this PC
                    self._save(q, ms)
                if n and not replay:
                    cfg['modes'] = modes[n:]
                return
            except gameplay.CaptureError as ex:
                if mode.get('raw') and not self.cancel and not isinstance(ex, gameplay.Closed):
                    self.learn(mode, m, replay, {}, True)
                self.log_recording(m, replay, mode, str(ex), began, cfg.get('times'))
                if self.cancel or isinstance(ex, gameplay.Closed) or n == len(modes) - 1 or not re.search('without writing|did not finish|rejected', str(ex)):
                    raise
                self.note('That recording was not good (%s). Trying again: %s' % (ex, modes[n + 1]['name']))

    def best_first(self, modes, m, replay):
        """Which way to record is quicker depends on the PC: saving pictures as they are needs a fast disk, compressing them a fast processor.
        Both look the same. The app starts with the first, tries the other one once if that was slow, and stays with the quicker one."""
        if not any(x.get('raw') for x in modes):
            return modes
        ms = self._load(os.path.join(self.home, 'recording_speed.json')) or {}
        raw, packed = ms.get('raw'), ms.get('packed')
        slow = raw and raw > 45 and (packed is None or packed < raw) or ms.get('raw_failed', 0) > 1
        if slow or not gameplay.raw_fits(m, self.dirs['engine'], replay):
            rest = [x for x in modes if not x.get('raw')]
            return rest[:1] + rest
        return modes

    def clip_seconds(self):
        """How long recording a clip usually takes here, 0 when that is not known yet."""
        t = sorted((self._load(os.path.join(self.home, 'recording_speed.json')) or {}).get('clips') or [])
        return t[len(t) // 2] if t else 0

    def learn(self, mode, m, replay, times, failed=False):
        """Milliseconds per picture, for each of the two ways. One that failed twice in a row is not tried again."""
        a, b = gameplay.replay_window(m) if replay else (m['start'], m['end'])
        n = (b - a) / 1000.0 / (gameplay.REPLAY_SPEED[gameplay.replay_kind(m)] if replay else 1.0) * times.get('fps', gameplay.FPS)
        p, k = os.path.join(self.home, 'recording_speed.json'), 'raw' if mode.get('raw') else 'packed'
        ms = self._load(p) or {}
        if failed:
            self._save(p, dict(ms, raw_failed=ms.get('raw_failed', 0) + 1))
        elif times.get('film') and n > 60:
            if k == 'raw':
                ms.pop('raw_failed', None)
            new = 1000.0 * (times['film'] + times.get('convert', 0) + times.get('check', 0)) / n
            ms[k] = round(new if ms.get(k) is None else 0.6 * ms[k] + 0.4 * new, 1)
            self._save(p, ms)

    def log_recording(self, m, replay, mode, result, began, times=None):
        tail = ''
        if result != 'ok':
            try:
                with open(os.path.join(self.dirs['engine'], gameplay.GAME, 'qconsole.log'), encoding='utf-8', errors='replace') as f:
                    tail = ''.join('    ' + x for x in f.readlines()[-25:])
            except OSError:
                tail = '    (the engine left no log)\n'
        p = os.path.join(self.home, 'recording_log.txt')
        try:
            if os.path.isfile(p) and os.path.getsize(p) > 2_000_000:
                os.remove(p)
            with open(p, 'a', encoding='utf-8') as f:
                f.write('%s  %s  %s%s  %s  %.1f s%s\n%s' % (time.strftime('%Y-%m-%d %H:%M:%S'), mode['name'] + (' raw' if mode.get('raw') else ''), m['id'], ' (replay)' if replay else '', result, time.time() - began, ' (%s)' % ', '.join('%s %.1f' % x for x in times.items()) if times else '', tail))
        except OSError:
            pass

    def recheck_clips(self):
        """Version 0.4.0 and earlier could save clips where the game only filled a corner. Those are set aside, so they can be
        recorded again. Every clip is looked at once."""
        p, d = os.path.join(self.home, 'clips_checked.json'), self.dirs['gameplay']
        seen = self._load(p) or {}
        now = [f for f in os.listdir(d) if f.endswith('.mp4') and '.part' not in f]
        new = [f for f in now if f not in seen]
        for i, f in enumerate(new):
            seen[f] = 1
            if i and not i % 20:
                self.note('Looking at new clips, %d of %d' % (i, len(new)), i / len(new), log=False)
                self._save(p, seen)
            if media.small_picture(os.path.join(d, f)):
                aside = os.path.join(d, 'Too small, not used')
                os.makedirs(aside, exist_ok=True)
                os.replace(os.path.join(d, f), os.path.join(aside, f))
                seen.pop(f)
        if new:
            self._save(p, seen)

    def create(self, proj):
        """Records whatever is missing, then builds the video."""
        need = [c for c in (own_look(c, proj) for c in proj.get('clips') or []) if not self.ready(self.by_id(c['id']), c)]
        if need:
            try:
                self.capture(need)
            except RuntimeError:
                pass                                 # the reason is kept per clip and reported below
            left = [c['id'] for c in need if not self.usable(self.by_id(c['id']), c)]
            if left and proj.get('kind') == 'play' and not self.cancel and len(left) < len(proj['clips']):
                r = self.export(dict(proj, clips=[c for c in proj['clips'] if c['id'] not in left]))          # a frag video goes on without them
                return dict(r, text=r['text'] + ' %s could not be recorded and %s left out.' % (count(len(left), 'play'), 'was' if len(left) == 1 else 'were'))
            if left or self.cancel:
                raise RuntimeError(CLOSED + AWAY if self.job.get('closed') else 'Stopped.' if self.cancel else '%s could not be recorded: %s' % (
                    count(len(left), 'clip'), self.fails.get(left[0], '')) + ' Take %s out or try again.' % ('it' if len(left) == 1 else 'them'))
        return self.export(proj)

    def hud(self, d):
        """The on-screen explanation exactly as the video will show it, for the preview."""
        import hud
        import render
        clips = [self.by_id(c['id']) for c in d.get('clips') or []] or [self.by_id(d['id'])]
        m = dict(self.by_id(d['id']))
        m.update({k: v for k, v in (self.media_for(m, dict(xray=d.get('xray'), xstyle=d.get('xstyle'))) or {}).items() if k != 'path'})
        m['source'] = m.get('source') or 'gameplay'
        m['look'], m['replay_look'] = gameplay.looks(d.get('xray'), d.get('xstyle'))
        m['replay_label'] = render.replay_label(m)
        n = next((i for i, c in enumerate(clips) if c['id'] == m['id']), 0)
        part = 'replay' if d.get('part') == 'replay' else 'main'
        names = render.alias_map([c for c in clips if c['origin'] != 'own']) if d.get('hide') and m['origin'] != 'own' else None
        out = {}
        tmp = os.path.join(self.dirs['cache'], 'hud_%s.png' % secrets.token_hex(6))
        try:
            if d.get('steam', True) and not d.get('hide') and m['origin'] != 'own':
                x, y, w, h = hud.steam_strip(dict(m, steam_name=self.steam_name(m)), tmp)
                with open(tmp, 'rb') as f:
                    out['steam'] = dict(src='data:image/png;base64,' + base64.b64encode(f.read()).decode(), x=x, y=y, w=w, h=h)
            if not d.get('explain', True):
                return out
            x, y, w, h = hud.panel(m, tmp, n + 1, len(clips), part, names, str(d.get('note') or '')[:200])
            with open(tmp, 'rb') as f:
                out['panel'] = dict(src='data:image/png;base64,' + base64.b64encode(f.read()).decode(), x=x, y=y, w=w, h=h)
            if (m.get('drawn') or m.get('fired')) and m['source'] == 'gameplay':
                k, slow = gameplay.replay_kind(m), part == 'replay'
                out['shots'] = dict(rows=m.get('drawn') or [], edge=m.get('fired') is not None, player=next(({k: r[k] for k in ('value', 'looks', 'above', 'others')} for r in (self.data.get('aim') or {}).get(m['key']) or [] if r['id'] == 'first'), None) if m['origin'] != 'play' else None, told=[dict(x, name=hud.GUN.get(x['gun'], x['gun']), lines=hud.told(x), quicker=hud.quicker(x), soon=hud.quicker(x) is not None and x['seen'] < hud.SOON_MS) for x in m.get('fired') or []], base=gameplay.replay_window(m)[0] if slow else m['start'], speed=gameplay.REPLAY_SPEED[k] if slow else 1.0, zoom=gameplay.REPLAY_ZOOM[k] if slow else 1.0, half=hud.HALF)
            mk = render.marks(m, part) if m['origin'] != 'play' else None
            if mk:
                zoom = 1.0 if part != 'replay' else 1.5 if gameplay.replay_kind(m) == 'aim' else 1.3
                x, y = hud.marker(m, tmp, zoom)
                with open(tmp, 'rb') as f:
                    out['mark'] = dict(src='data:image/png;base64,' + base64.b64encode(f.read()).decode(), x=x, y=y, w=hud.W - 2 * x, a=mk[0], b=mk[1])
        finally:
            if os.path.isfile(tmp):
                os.remove(tmp)
        return out

    def import_video(self, src, name):
        """A video the person adds: converted once to a format every part of the app can play."""
        stem = re.sub(r'[^A-Za-z0-9 _.()-]+', '', os.path.splitext(name)[0]).strip()[:60] or 'My clip'
        out, n = os.path.join(self.dirs['own'], stem + '.mp4'), 2
        while os.path.exists(out):
            out, n = os.path.join(self.dirs['own'], '%s (%d).mp4' % (stem, n)), n + 1
        try:
            p = media.probe(src)
            if not p:
                raise RuntimeError('%s is not a video this app can read.' % name)
            self.note('Adding %s' % name, 0.2)
            tmp = out + '.part.mp4'
            code, _ = media.encode(['-y', '-i', src, '-map', '0:v:0', '-map', '0:a:0?', '-vf',
                                    "scale='min(1920,iw)':'min(1080,ih)':force_original_aspect_ratio=decrease:force_divisible_by=2,setsar=1"], 18, [
                                 '-g', '30', '-c:a', 'aac', '-b:a', '192k',
                                 '-movflags', '+faststart', tmp], 3600)
            if code or not media.probe(tmp):
                raise RuntimeError('%s could not be converted.' % name)
            os.replace(tmp, out)
        finally:
            if os.path.isfile(src):
                os.remove(src)
        self.refresh()
        f = os.path.basename(out)
        return dict(text='%s was added.' % f, own='own_' + hashlib.sha1(f.encode()).hexdigest()[:16])

    def parts_of(self, proj):
        """The clips of an edit with their recordings, and the file of its song."""
        clips = []
        for c in proj.get('clips') or []:
            m = self.by_id(c['id'])
            md = self.usable(m, own_look(c, proj))
            if not md:
                raise RuntimeError('%s at %s has no real gameplay yet. Record it or take it out.' % (m['player'], m['demo_clock']))
            clips.append(dict(m, source=md['source'], path=md['path'], replay_path=md.get('replay') or '', replay=c.get('replay', m['origin'] != 'play'), slow_in=c.get('slow_in') or 0, slow_out=c.get('slow_out') or 0, slow_speed=c.get('slow_speed') or 1, look=md.get('look') or '', replay_look=md.get('replay_look') or '',
                              trim_in=c.get('trim_in') or 0, trim_out=c.get('trim_out') or 0, speed=c.get('speed') or 1.0,
                              note=str(c.get('note') or '')[:200]))
        music = None
        if proj.get('music'):
            music = os.path.join(self.dirs['music'], os.path.basename(proj['music']))
            if not os.path.isfile(music):
                raise RuntimeError('The music file is missing.')
        return clips, music

    def bars(self, proj):
        """Clips and song on one time scale, worked out exactly as for the finished video. Without recordings nobody can tell yet."""
        import render
        if any(not self.usable(self.by_id(c['id']), own_look(c, proj)) for c in proj.get('clips') or []) or not proj.get('clips'):
            music = proj.get('music') and os.path.join(self.dirs['music'], os.path.basename(proj['music']))
            import beats
            return dict(waiting=True, song=round(beats.seconds(music), 3) if music and os.path.isfile(music) else 0, wave=beats.wave(music) if music and os.path.isfile(music) else [])
        clips, music = self.parts_of(proj)
        with self.bar_lock:                                   # one after another: listening to a new song takes a few seconds
            return render.bars(clips, music, proj)

    def export(self, proj):
        import render
        clips, music = self.parts_of(proj)
        if proj.get('steam', True) and not proj.get('hide_names'):
            self.note('Looking up Steam profiles', 0)
            for c in clips:
                c['steam_name'] = self.steam_name(c)
        title = proj.get('title') or ''
        if proj.get('lone'):                                 # one clip by itself is named after what it shows
            title = ('Clip' if proj.get('hide_names') else clips[0]['player'] or 'Clip') + ' ' + (clips[0]['reasons'][0]['title'] if clips[0]['reasons'] else '')
        base = re.sub(r'[^A-Za-z0-9 _-]+', '', title).strip()[:60] or ('Best plays' if proj.get('kind') == 'play' else 'Moments for review')
        out, n = os.path.join(self.dirs['reels'], base + '.mp4'), 2
        while os.path.exists(out):
            out, n = os.path.join(self.dirs['reels'], '%s (%d).mp4' % (base, n)), n + 1
        def step(f, s):
            if self.cancel:
                raise RuntimeError('Stopped. No video was made.')
            self.note(s, f)
        doc = render.build(clips, proj.get('title') or '', out, music, dict(proj, free=free_memory(), private=os.path.join(self.home, 'Lists with names')), step)
        beat = '%d of %s land on the beat.' % (doc['kills_on_beat'], count(doc['kills'], 'kill')) if doc.get('kills') and music and proj.get('on_beat', True) else ''
        mb = os.path.getsize(out) / 1e6
        return dict(text='Saved: %s. %s' % (os.path.basename(out), beat) if beat else 'Saved: %s' % os.path.basename(out), file=os.path.basename(out), beat=beat, mb=round(mb, 1))

    def copy(self, name):
        """Puts a finished video on the clipboard as a file, so that Ctrl+V in Discord attaches it."""
        p = os.path.join(self.dirs['reels'], os.path.basename(name))
        if not name or not os.path.isfile(p):
            raise RuntimeError('That video is not there any more.')
        try:
            if os.name != 'nt':
                raise OSError
            r = subprocess.run(['powershell', '-NoProfile', '-STA', '-Command', 'Set-Clipboard -LiteralPath $env:QLCS_COPY -ErrorAction Stop'], capture_output=True, timeout=30,
                               creationflags=media.NO_WINDOW, env=dict(os.environ, QLCS_COPY=p))      # the name goes in beside the command, never inside it
            if r.returncode:
                raise OSError
        except (OSError, subprocess.SubprocessError):
            raise RuntimeError('Windows did not take the copy. Use Show in folder and drag the video into Discord.')

    def picture(self, path, kind, at=None):
        """Cached still or filmstrip of a video, for the interface only."""
        if not path or not os.path.isfile(path):
            return ''
        st = os.stat(path)
        key = hashlib.sha1(('%s|%d|%d|%s|%s' % (path, st.st_mtime_ns, st.st_size, kind, at)).encode()).hexdigest()[:20]
        out = os.path.join(self.dirs['cache'], key + '.jpg')
        with self.pic_lock:
            if not os.path.isfile(out):
                ok = media.picture(path, out, frames=12, height=72) if kind == 'strip' else media.picture(path, out, at, height=540)
                if not ok:
                    return ''
        return out

    # ------------------------------------------------------------------------------------------ setting up
    def install_parts(self):
        """The free video parts, from Python's own package site."""
        need = missing_parts()
        if need:
            self.note('Downloading the video tools', 0.2)
            if importlib.util.find_spec('pip') is None:       # some copies of Python come without it
                subprocess.run([python(), '-m', 'ensurepip', '--user'], capture_output=True, timeout=300, creationflags=media.NO_WINDOW)
            p = subprocess.run([python(), '-m', 'pip', 'install', '--disable-pip-version-check'] + need, capture_output=True, text=True,
                               errors='replace', timeout=900, creationflags=media.NO_WINDOW)
            for ln in (p.stdout + p.stderr).splitlines()[-30:]:
                self.job['log'].append(ln)
            site.addsitedir(site.getusersitepackages())
            if p.returncode or missing_parts():
                raise RuntimeError('The video tools could not be installed. Check your internet connection and try again.')
        self.refresh()
        return 'The video tools are ready.'

    def install_all(self):
        if missing_parts():
            self.install_parts()
        if not self.wolfcam():
            self.install_wolfcam()
        return 'Everything is installed.'

    def install_wolfcam(self):
        """A WolfcamQL zip already in Downloads is used first; otherwise the newest one is fetched from its own GitHub page."""
        zips = []
        try:
            d = downloads()
            zips = [os.path.join(d, f) for f in os.listdir(d) if re.fullmatch(r'wolfcam.*\.zip', f.lower())]
        except OSError:
            pass
        src, tmp = max(zips, key=os.path.getmtime) if zips else '', ''
        try:
            if not src:
                self.note('Finding the newest WolfcamQL', 0.05)
                src = tmp = self._fetch_wolfcam()
            self.note('Unpacking WolfcamQL', 0.9)
            unpack_wolfcam(src, self.dirs['wolfcam'])
        finally:
            if tmp and os.path.isfile(tmp):
                os.remove(tmp)
        self.version += 1
        return 'WolfcamQL is ready.'

    def _fetch_wolfcam(self):
        help_ = 'Download the zip yourself from github.com/brugal/wolfcamql/releases, then press Install again.'
        out = os.path.join(self.dirs['cache'], 'wolfcam_download.zip')
        try:
            req = urllib.request.Request(WOLFCAM_API, headers={'User-Agent': 'QL-Clip-Studio', 'Accept': 'application/vnd.github+json'})
            with urllib.request.urlopen(req, timeout=30) as x:
                rel = json.load(x)
            a = next((a for v in rel for a in v.get('assets') or [] if re.fullmatch(r'wolfcam.*\.zip', a['name'].lower())
                      and not re.search(r'mac|linux|src|source', a['name'].lower())), None)
            if not a or not a['browser_download_url'].startswith('https://github.com/brugal/wolfcamql/'):
                raise RuntimeError('No Windows download was found. ' + help_)
            h, got = hashlib.sha256(), 0
            req = urllib.request.Request(a['browser_download_url'], headers={'User-Agent': 'QL-Clip-Studio'})
            with urllib.request.urlopen(req, timeout=60) as x, open(out, 'wb') as f:
                for b in iter(lambda: x.read(1 << 18), b''):
                    f.write(b)
                    h.update(b)
                    got += len(b)
                    self.note('Downloading WolfcamQL', 0.1 + 0.75 * min(1, got / max(1, a['size'])))
            want = (a.get('digest') or '').replace('sha256:', '')
            if got != a['size'] or (want and want != h.hexdigest()):
                os.remove(out)
                raise RuntimeError('The download arrived damaged. Try again.')
            return out
        except (OSError, ValueError, KeyError) as ex:
            raise RuntimeError('WolfcamQL could not be downloaded (%s). %s' % (ex, help_))

    # ------------------------------------------------------------------------------------------ what the page shows
    def status(self):
        root = self.settings['demo_folder']
        at, where, files = self.files_seen
        if where != root or time.time() - at > (2 if len(files) < 500 else 60):      # looking through thousands of files takes a while
            files = self.demo_files() if os.path.isdir(root) else {}
            self.files_seen = (time.time(), root, files)
        waiting = len(self.unscanned(files))
        return dict(of_test=os.path.isfile(os.path.join(self.home, 'blind_sets.json')), clip=self.clip_seconds(), resume=bool(self.resume), needs=self.rate.get(self.rate_key(), 0) * waiting, moved=self.moved, problems=self.problem_list(), stopped_early=self.stopped_early, version=NAME, build=VERSION.split(' ')[-1], data_version=self.version, job=self.job, settings=self.settings, home=self.home,
                    demos_in_folder=len(files), waiting=waiting, older=self.older, demos_analyzed=self.data['demos'], bot_games=self.data['bot_games'], found=dict(ask=self.found['ask'], n=sum(1 for m in self.found['items'] if m['hit']), unseen=self.found['unseen'], more=self.found['more']), plays=sum(1 for m in self.data['moments'] if m['origin'] == 'play' and not m.get('found')), plays_demos=len(self.plays_list), play_guns=[g for g in plays.GUNS if g[0] != 'OT'], play_kinds=plays.KINDS,
                    no_walls=self.data['no_walls'], other_maps=self.data.get('other_maps') or [], unsure_maps=self.data.get('unsure_maps') or 0, crowded=self.data.get('crowded') or 0, unshot=self.data.get('unshot') or 0, checks=[dict(id=c[0], group=c[1], name=c[2], what=c[3], video=c[5], seen=(self.data.get('checks') or {}).get(c[0], [0, 0])) for c in insight.CHECKS], quiet=self.data.get('quiet', 0), earlier=self.earlier, unmeasured=min(self.data.get('unmeasured', 0), self.not_newest), made_with=media.card_name(), cores=CORES, workers={k: workers(k) for k in ('cool', 'auto', 'fast')}, loading=self.loading, now=time.time(), picked=os.path.basename(self.picked) if self.picked else '', broken=self.data['broken'],
                    setup=dict(ffmpeg=not missing_parts() and bool(media.ffmpeg()), wolfcam=self.wolfcam(), ql=self.ql_dir(), extractor=bool(self.extractor()),
                               demo_folder=os.path.isdir(root)),
                    music=sorted(f for f in os.listdir(self.dirs['music']) if f.lower().endswith(MUSIC_EXT)),
                    reels=sorted((f for f in os.listdir(self.dirs['reels']) if f.lower().endswith('.mp4')),
                                 key=lambda f: -os.path.getmtime(os.path.join(self.dirs['reels'], f))))

    def public_moments(self):
        return [{k: v for k, v in m.items() if k not in ('media', 'stems', 'root', 'single', 'public', 'drawn', 'shots', 'fired')} |
                dict(drawn=bool(m.get('drawn')), shots=None if m.get('fired') is None else len(m['fired']), source=(m['media'] or {}).get('source'), usable=bool(self.usable(m)), have=self.filmed(m), replay=bool((m['media'] or {}).get('replay')))
                for m in self.data['moments']]

    def set(self, d):
        s = self.settings
        for k in ('demo_folder', 'results_folder', 'wolfcam', 'ql_dir'):
            if k in d:
                v = str(d[k] or '').strip().strip('"')
                if v and not os.path.exists(v):
                    raise RuntimeError('This does not exist: %s' % v)
                if k == 'results_folder' and v and not os.path.isdir(os.path.join(v, 'data')):
                    raise RuntimeError('That folder has no analyzer results in it (no "data" folder).')
                if k == 'demo_folder' and not v:
                    v = self.dirs['demos']
                if k == 'wolfcam' and v:
                    v = gameplay.find_wolfcam(v)
                    if not v:
                        raise RuntimeError('No WolfcamQL program was found there.')
                if k == 'ql_dir' and v and not os.path.isfile(os.path.join(v, 'baseq3', 'pak00.pk3')):
                    raise RuntimeError('Quake Live is not in that folder. Choose the folder named Quake Live, inside Steam, steamapps, common.')
                s[k] = v
        if 'auto_scan' in d:
            s['auto_scan'] = bool(d['auto_scan'])
        if 'checks_off' in d:
            s['checks_off'] = [c[0] for c in insight.CHECKS if c[0] in (d['checks_off'] or []) and c[5] != 'score']
        if d.get('theme') in ('auto', 'light', 'dark'):
            s['theme'] = d['theme']
        if d.get('encoder') in ('auto', 'cpu'):
            s['encoder'] = d['encoder']
        if 'me' in d and (d['me'] == '' or steam.valid(str(d['me']))):
            s['me'] = str(d['me'])
        if d.get('look_for') in LOOK_FOR:
            s['look_for'] = d['look_for']
        if d.get('window') in gameplay.WINDOWS:
            s['window'] = d['window']
        if isinstance(d.get('plays_out'), dict):             # whose plays are not shown, and frags on whom are not
            s['plays_out'] = {k: sorted({str(x)[:80] for x in d['plays_out'].get(k) or []})[:2000] for k in ('by', 'on')}
        for k in ('clean', 'hud', 'hud_play', 'plays_wide'):
            if k in d:
                s[k] = bool(d[k])
        if set(d) <= {'steam_names', 'speed', 'auto_scan', 'checks_off', 'window', 'clean', 'hud', 'hud_play', 'theme', 'look_for', 'encoder', 'me', 'plays_out', 'plays_wide'}:      # nothing to read again
            s['steam_names'] = bool(d.get('steam_names', s['steam_names']))
            s['speed'] = d['speed'] if d.get('speed') in ('cool', 'auto', 'fast') else s['speed']
            self.set_speed()
            return self._save(self.set_path, s)
        self._save(self.set_path, s)
        self.files_seen = self.names_seen = (0, '', {})
        self.open_results()


def view(q):
    """The see-through choice in a request for a clip, or None when it does not matter."""
    return dict(xray=q['xray'][0], xstyle=q.get('xstyle', [''])[0], any='any' in q) if q.get('xray') else None


PLAIN = set('a an and as at by for if in int is it line main no not of ok on or out str the to true'.split())


def no_ipv6(text):
    """Takes out every IPv6 address. The times 12:34:56 and the [1::2] of a program are none, and ::1 is this very PC."""
    def hide(m):
        x, rest = m[0], ''
        if re.fullmatch(r'\d{0,3}::\d{0,3}', x):              # x[1::3]
            return x
        while x:
            try:
                return ('[address]' if int(ipaddress.IPv6Address(x.partition('%')[0])) >> 16 else x) + rest
            except ValueError:                               # the colon or the dot behind it can belong to the sentence
                if x[-1] not in ':.':
                    return m[0]
                x, rest = x[:-1], x[-1] + rest
        return m[0]
    return re.sub(r'(?<![\w:.])(?=[0-9A-Fa-f.]*:[0-9A-Fa-f.]*:)[0-9A-Fa-f:.]+(?:%[\w-]+(?:\.[\w-]+)*)?', hide, text)


def scrub(text, names=()):
    """Takes out everything that says who or where: folders, computer and account name, demo and player names, Steam IDs, addresses."""
    text = re.sub(r'Recording (\d+) of (\d+): .* at ', r'Recording \1 of \2: [player] at ', text)
    text = re.sub(r'https?://\S+', '[address]', text)
    text = re.sub(r'(\] (?:closer look|best plays)) .+', r'\1 [demo]', text)
    text = re.sub(r'(?:(?<![A-Za-z])[A-Za-z]:[\\/]|\\\\|/(?=(?:home|Users|tmp|root|mnt|var)/))[^\n"\'<>|]*[\\/]', '[folder]/', text)
    text = re.sub(r'[^\s"\'\\/][^"\'\\/\n\[\]]*\.dm_\d+', '[demo]', text)
    text = re.sub(r'\S+__\S+_\d+(_f)?(?= |$)', '[moment]', text, flags=re.M)
    text = re.sub(r'(?<!\d)7656(?:119|120)\d{10}(?!\d)|STEAM_[0-5]:[01]:\d+|\[?U:1:\d+\]?', '[steam id]', text)
    text = re.sub(r'[\w.+-]+@[\w-]+\.[\w.]+', '[address]', text)
    text = no_ipv6(text)
    text = re.sub(r'(?<![\d.])\d{1,3}(?:\.\d{1,3}){3}(?::\d+)?(?![\d.])', '[address]', text)
    for v in ('USERNAME', 'USER', 'COMPUTERNAME', 'USERDOMAIN', 'LOGNAME'):
        if len(os.environ.get(v) or '') >= 3:
            text = re.sub(re.escape(os.environ[v]), '[name]', text, flags=re.I)
    for n in sorted({n for n in names if n}, key=len, reverse=True):          # one and two letter names only as whole words
        if len(n) < 4 and n.isdigit() or len(n) == 1 and not n.isalnum() or n.lower() in PLAIN | {'nobody'}:   # says nothing about anybody, and would make every 0 and every "it" unreadable
            continue
        text = re.sub(r'%s%s%s' % (r'(?<!\w)' if n[0].isalnum() else '', re.escape(n), r'(?!\w)' if n[-1].isalnum() else ''), '[player]', text, flags=re.I)
    return text


def own_look(c, proj):
    """A clip with its see-through choice filled in: its own, or else the whole video's."""
    return dict(c, xray=c.get('xray') or proj.get('xray') or ('off' if proj.get('kind') == 'play' else 'all'), xstyle=proj.get('xstyle') or 'glow')


def unpack_wolfcam(src, folder):
    """Unpacks into its own folder. Refuses a zip without the program in it or with paths that lead outside."""
    try:
        z = zipfile.ZipFile(src)
    except (OSError, zipfile.BadZipFile):
        raise RuntimeError('The WolfcamQL zip cannot be opened. Download it again.')
    with z:
        names = z.namelist()
        if not any(re.fullmatch(r'wolfcamql[^/]*\.exe', n.rsplit('/', 1)[-1].lower()) for n in names):
            raise RuntimeError('%s does not contain the Windows version of WolfcamQL.' % os.path.basename(src))
        dst = os.path.join(folder, re.sub(r'[^A-Za-z0-9._-]', '_', os.path.splitext(os.path.basename(src))[0]))
        root = os.path.realpath(dst) + os.sep
        if any(not os.path.realpath(os.path.join(dst, n)).startswith(root) for n in names if n.strip('/')):
            raise RuntimeError('That zip has unsafe file paths and was not unpacked.')
        z.extractall(dst)


SKIP = {'appdata', 'node_modules', 'windows', 'program files', 'program files (x86)', 'programdata', '$recycle.bin', '.git', 'system volume information',
        'windows.old', '$sysreset', 'recovery', 'perflogs'}


def places(ql=''):
    """Where demos are usually kept: the Quake Live folder, the user's own folders (OneDrive included) and other drives."""
    home = os.path.expanduser('~')
    out = [ql] if ql else []
    out += [os.environ[k] for k in ('OneDrive', 'OneDriveConsumer', 'OneDriveCommercial') if os.environ.get(k)] + [home]
    if os.name == 'nt':
        out += ['%s:\\' % c for c in 'CDEFGHIJKLMNOPQRSTUVWXYZ' if os.path.isdir('%s:\\' % c)]
    return out


def find_folders(roots, avoid=(), seconds=25, depth=9):
    """Folders that hold demos, and folders with analyzer results. Only names are read, so files that OneDrive keeps online are
    not downloaded. Returns (demo folders, result folders, whether time ran out), biggest first, each as (path, how many)."""
    end, been, demos, results = time.time() + seconds, set(), {}, {}
    avoid = {os.path.normcase(os.path.realpath(a)) for a in avoid}
    todo = [(r, 0) for r in reversed(roots) if r and os.path.isdir(r)]
    late = False
    while todo:
        if time.time() > end:
            late = True
            break
        d, n = todo.pop()
        k = os.path.normcase(os.path.realpath(d))
        if k in been or k in avoid:
            continue
        been.add(k)
        try:
            items = list(os.scandir(d))
        except OSError:
            continue
        c, subs, names = 0, [], set()
        for x in items:
            low = x.name.lower()
            names.add(low)
            try:
                if x.is_dir():
                    if low not in SKIP and not low.startswith('.') and n < depth and not x.is_symlink():
                        subs.append((x.path, n + 1))
                elif low.endswith(DEMO_EXT):
                    c += 1
            except OSError:
                pass
        if 'players.csv' in names and 'data' in names:
            try:
                r = sum(1 for x in os.scandir(os.path.join(d, 'data')) if x.name.lower().endswith('.json'))
            except OSError:
                r = 0
            if r:
                results[d] = r
            continue                                     # the analyzer's own cut clips are not the user's demos
        if c:
            demos[d] = c
        todo += reversed(subs)
    for p in list(demos):                                # a folder that holds several demo folders is offered as one
        up = os.path.dirname(p)
        kids = [q for q in demos if os.path.dirname(q) == up]
        if len(kids) > 1 and up not in demos and up not in roots:
            demos[up] = sum(demos.pop(q) for q in kids)
    top = lambda x: sorted(x.items(), key=lambda i: (-i[1], i[0]))[:8]
    return top(demos), top(results), late


def pick(kind):
    """The normal Windows folder or file picker, in its own process."""
    code = ('import tkinter as t,tkinter.filedialog as f;r=t.Tk();r.withdraw();r.attributes("-topmost",1);'
            'print(%s or "")' % ('f.askdirectory()' if kind == 'folder' else 'f.askopenfilename(filetypes=[("Program","*.exe")])'))
    p = subprocess.run([python(), '-X', 'utf8', '-c', code], capture_output=True, text=True, encoding='utf-8', timeout=600,
                       creationflags=media.NO_WINDOW)
    if p.returncode:
        raise RuntimeError('The folder window could not open. Paste the path instead.')
    return os.path.normpath(p.stdout.strip()) if p.stdout.strip() else ''


def handler(st, key, port_box):
    naming = threading.Lock()

    class H(http.server.BaseHTTPRequestHandler):
        protocol_version = 'HTTP/1.1'

        def log_message(self, *a):
            pass

        def _send(self, code, body, ctype='application/json', extra=()):
            if not isinstance(body, bytes):
                body = json.dumps(body, ensure_ascii=False).encode('utf-8')
            self.send_response(code)
            self.send_header('Content-Type', ctype)
            self.send_header('Content-Length', str(len(body)))
            self.send_header('Cache-Control', 'no-store')
            self.send_header('X-Content-Type-Options', 'nosniff')
            for k, v in extra:
                self.send_header(k, v)
            self.end_headers()
            if self.command != 'HEAD':
                self.wfile.write(body)

        def _ok(self, q):
            host = self.headers.get('Host', '')
            if host not in ('127.0.0.1:%d' % port_box[0], 'localhost:%d' % port_box[0]):
                return False
            got = q.get('k', [''])[0] or self.headers.get('X-Key', '')
            good = secrets.compare_digest(got.encode(), key.encode())
            if good:
                st.last_seen, st.answered = time.time(), True
            return good

        def _file(self, path):
            if not path or not os.path.isfile(path):
                return self._send(404, dict(error='Not found'))
            size = os.path.getsize(path)
            a, b, code = 0, size - 1, 200
            m = re.fullmatch(r'bytes=(\d*)-(\d*)', self.headers.get('Range', ''))
            if m and (m[1] or m[2]) and size:
                if m[1]:
                    a, b = int(m[1]), min(size - 1, int(m[2]) if m[2] else size - 1)
                else:
                    a = max(0, size - int(m[2]))
                code = 206
                if a > b:
                    return self._send(416, dict(error='Bad range'), extra=[('Content-Range', 'bytes */%d' % size)])
            self.send_response(code)
            self.send_header('Content-Type', mimetypes.guess_type(path)[0] or 'application/octet-stream')
            self.send_header('Accept-Ranges', 'bytes')
            self.send_header('Content-Length', str(max(0, b - a + 1)))
            if code == 206:
                self.send_header('Content-Range', 'bytes %d-%d/%d' % (a, b, size))
            self.end_headers()
            if self.command == 'HEAD':
                return
            with open(path, 'rb') as f:
                f.seek(a)
                left = b - a + 1
                while left > 0:
                    chunk = f.read(min(1 << 18, left))
                    if not chunk:
                        break
                    self.wfile.write(chunk)
                    left -= len(chunk)

        def do_GET(self):
            u = urllib.parse.urlsplit(self.path)
            q = urllib.parse.parse_qs(u.query)
            if not self._ok(q):
                return self._send(403, dict(error='Open the app from its shortcut.'))
            try:
                name = os.path.basename(q.get('f', [''])[0].replace('\\', '/'))
                if u.path == '/':
                    once = secrets.token_urlsafe(16)              # only the page's own script runs, not one that got into it
                    with open(os.path.join(HERE, 'ui.html'), 'rb') as f:
                        return self._send(200, f.read().replace(b'data-theme="auto"', b'data-theme="%s"' % st.settings['theme'].encode(), 1).replace(b'<script>', b'<script nonce="%s">' % once.encode()), 'text/html; charset=utf-8', [
                            ('Referrer-Policy', 'no-referrer'), ('Content-Security-Policy', "default-src 'self'; style-src 'unsafe-inline'; script-src 'nonce-" + once + "'; base-uri 'none'; form-action 'none'; "
                                                        "media-src 'self' blob:; img-src 'self' data:; frame-ancestors 'none'")])
                if u.path == '/api/status':
                    return self._send(200, st.status())
                if u.path == '/api/details':
                    return self._send(200, dict(text=st.details()))
                if u.path == '/api/changes':
                    return self._send(200, dict(changes=st._load(os.path.join(HERE, 'changes.json')) or []))
                if u.path == '/api/reports':
                    return self._send(200, dict(cases=[dict(key=c['key'], name=c['name'], status=dict(cases.STATUS)[c['status']], updated=c['updated'], n=len(cases.evidence(c['key'], st.data['moments']))) for c in sorted(st.cases.values(), key=lambda c: c['updated'], reverse=True)], reports=st.reports_list(), demos=len(st.data['list']), last=len(st.last_scan)))
                if u.path == '/api/kill_people':
                    return self._send(200, st.kill_people())
                if u.path == '/api/moments':
                    return self._send(200, dict(moments=st.public_moments(), demos=[{k: v for k, v in x.items() if k != 'people'} for x in st.data['list']], play_demos=st.plays_list))
                if u.path == '/api/blind':
                    return self._send(200, st.blind_view(q.get('p', [''])[0]))
                if u.path == '/media/blind':
                    pass_, n, j = (q.get(k, [''])[0] for k in 'pnj')
                    film = st.blind_clip(pass_, int(n), int(j)) if re.fullmatch(r'[0-9]{1,2}', n) and re.fullmatch('[0-9]', j) else b''
                    if not film:
                        return self._send(409, dict(error=blind.NOT_YOURS))
                    self._send(200, film, 'video/mp4')        # always the whole film, and never kept by the browser
                    self.wfile.flush()
                    if self.command == 'GET':
                        st.blind_sent(pass_, int(n), int(j))
                    return
                if u.path == '/api/people':
                    return self._send(200, dict(people=st.people()))
                if u.path == '/api/project':
                    return self._send(200, st._load(st.project_file(q.get('kind', [''])[0])) or {})
                if u.path == '/media/clip':
                    md = st.media_for(st.by_id(q.get('id', [''])[0]), view(q))
                    return self._file(md and (md.get('replay') if q.get('part', [''])[0] == 'replay' else md['path']))
                if u.path in ('/media/strip', '/media/poster'):
                    m = st.by_id(q.get('id', [''])[0])
                    md, own = st.media_for(m, view(q)), None
                    if md and md['source'] == 'gameplay':
                        own = (m['t'] - m['start']) / 1000.0
                    return self._file(st.picture(md and md['path'], u.path[7:], own if u.path[7:] == 'poster' else None))
                if u.path == '/media/reelposter':
                    return self._file(name and st.picture(os.path.join(st.dirs['reels'], name), 'poster', 4.6))
                if u.path == '/icon.png':
                    return self._file(os.path.join(HERE, 'icon.png'))
                if u.path == '/media/music':
                    return self._file(name and os.path.join(st.dirs['music'], name))
                if u.path == '/media/reel':
                    return self._file(name and os.path.join(st.dirs['reels'], name))
                return self._send(404, dict(error='Not found'))
            except (BrokenPipeError, ConnectionError):
                pass
            except RuntimeError as ex:
                self._send(400, dict(error=str(ex)))

        do_HEAD = do_GET

        def do_POST(self):
            u = urllib.parse.urlsplit(self.path)
            q = urllib.parse.parse_qs(u.query)
            size = self.headers.get('Content-Length') or '0'
            if not self._ok(q):
                self.close_connection = True
                return self._send(403, dict(error='Open the app from its shortcut.'))
            if not re.fullmatch(r'\d{1,12}', size):
                self.close_connection = True
                return self._send(400, dict(error='Bad request'))
            n = int(size)
            self.connection.settimeout(60)                       # a sender that stops halfway does not hold on forever
            try:
                if u.path == '/api/upload':
                    return self._upload(q, n)
                if n > 5_000_000:
                    self.close_connection = True
                    return self._send(413, dict(error='Too large'))
                d = json.loads(self.rfile.read(n) or b'{}')
                if u.path == '/api/settings':
                    if st.job['state'] == 'running':
                        raise RuntimeError('Please wait until the current task finishes.')
                    st.set(d)
                elif u.path == '/api/pick':
                    return self._send(200, dict(path=pick(d.get('kind', 'folder'))))
                elif u.path == '/api/find':
                    a, b, late = find_folders(places(st.ql_dir()), [st.dirs['single'], st.dirs['engine'], st.dirs['reports'], st.dirs['gameplay']])
                    return self._send(200, dict(demos=a, results=b, late=late))
                elif u.path == '/api/kills':
                    if st.job['state'] == 'running':
                        raise RuntimeError('Please wait until the current task finishes.')
                    return self._send(200, st.find_kills(d))
                elif u.path == '/api/scan':
                    if d.get('picked'):
                        if not st.picked:
                            raise RuntimeError('Choose a demo first.')
                        st.start('single', st.scan_single, st.picked)
                        st.picked = None
                    else:
                        st.start('scan', st.scan_more if d.get('more') else st.try_again if d.get('again') else st.scan)
                elif u.path == '/api/stats':
                    return self._send(200, st.stats_view(d))
                elif u.path == '/api/chat':
                    return self._send(200, st.chat_view(d))
                elif u.path == '/api/stats_read':
                    st.start('stats', st.read_stats)
                elif u.path == '/api/report':
                    st.start('report', st.make_report, d)
                elif u.path == '/api/look_up':
                    return self._send(200, st.look_up(str(d.get('key') or '')))
                elif u.path == '/api/blind':
                    return self._send(200, st.blind_answer(d))
                elif u.path == '/api/blind_make':
                    st.start('capture', st.blind_make, d)
                elif u.path == '/api/measure':
                    return self._send(200, st.measure(str(d.get('id') or '')))
                elif u.path == '/api/roster':
                    return self._send(200, dict(rows=cases.roster(str(d.get('text') or ''), st.data)))
                elif u.path == '/api/case':
                    return self._send(200, st.case(d) or {})
                elif u.path == '/api/case_save':
                    st.start('case', st.save_case, d)
                elif u.path == '/api/report_remove':
                    st.delete_report(d['id'])
                elif u.path == '/api/clear':
                    if st.job['state'] == 'running':
                        raise RuntimeError('Please wait until the current task finishes, or stop it first.')
                    st.clear(set(d.get('what') or []))
                elif u.path == '/api/unpick':
                    st.unpick()
                elif u.path == '/api/install':
                    st.start('install', dict(tools=st.install_parts, wolfcam=st.install_wolfcam, all=st.install_all)[d['what']])
                elif u.path == '/api/stop':
                    if st.job['kind'] == 'scan':
                        st.resume = 0
                    if st.job['state'] == 'running' and st.job['kind'] in ('scan', 'single', 'capture', 'export', 'stats'):
                        st.cancel = True
                        if st.job['kind'] in ('scan', 'single', 'stats'):
                            st.end_scan()
                elif u.path == '/api/seen_stop':
                    st.stopped_early = ''
                elif u.path == '/api/refresh':
                    st.refresh()
                elif u.path == '/api/capture':
                    st.start('capture', st.capture, [c for c in d['ids'] if st.by_id(c['id'] if isinstance(c, dict) else c)])
                elif u.path == '/api/watched':
                    m = st.by_id(d['id'])
                    if not m.get('watched'):
                        m['watched'] = True
                        st.watched.add(m['id'])
                        st._save(os.path.join(st.home, 'watched.json'), sorted(st.watched))
                elif u.path == '/api/project':
                    st._save(st.project_file(d.get('kind')), d)
                elif u.path == '/api/bars':
                    return self._send(200, st.bars(d))
                elif u.path == '/api/export':
                    st.start('export', st.create, d)
                elif u.path == '/api/copy':
                    st.copy(str(d.get('file') or ''))
                elif u.path == '/api/hud':
                    return self._send(200, st.hud(d))
                elif u.path == '/api/steam':
                    sid = st.by_id(d['id']).get('steam')
                    return self._send(200, st.qlstats(sid) if d.get('more') else dict(name=st.steam_name(dict(steam=sid))))
                elif u.path == '/api/verdict':
                    m = st.by_id(d['id'])
                    if d.get('v') in VERDICTS:
                        st.verdicts[m['id']] = d['v']
                    else:
                        st.verdicts.pop(m['id'], None)
                    m['verdict'] = st.verdicts.get(m['id'], '')
                    st._save(os.path.join(st.home, 'your_calls.json'), st.verdicts)
                elif u.path == '/api/open':
                    p = st.dirs.get(d.get('what'), st.home) if d.get('what') != 'demo_folder' else st.settings['demo_folder']
                    name = os.path.basename(str(d.get('file') or ''))
                    if os.name == 'nt' and name and os.path.isfile(os.path.join(p, name)):
                        subprocess.Popen('explorer /select,"%s"' % os.path.join(p, name))
                    elif os.name == 'nt':
                        os.startfile(p)
                else:
                    return self._send(404, dict(error='Not found'))
                return self._send(200, dict(ok=True))
            except TimeoutError:
                self.close_connection = True
            except (RuntimeError, ValueError, KeyError, OSError) as ex:
                self._send(400, dict(error=str(ex) or type(ex).__name__))
            finally:
                self.connection.settimeout(None)

        def _drain(self, n):
            """Take in a refused file before answering, so the reason reaches the window instead of a broken connection."""
            left, end = min(n, 2_000_000_000), time.time() + 30
            while left > 0 and time.time() < end:
                b = self.rfile.read(min(1 << 20, left))
                if not b:
                    break
                left -= len(b)
            self.close_connection = True

        def _upload(self, q, n):
            """Adds a demo or a music file. Never overwrites: a different file with the same name gets a number."""
            name = os.path.basename(q.get('f', [''])[0].replace('\\', '/'))
            name = re.sub(r'[<>:"|?*\x00-\x1f]', '_', name).strip(' .')
            ext = os.path.splitext(name)[1].lower()
            song = ext in MUSIC_EXT or ext not in DEMO_EXT and q.get('music', [''])[0] == '1'
            one = ext in DEMO_EXT and q.get('one', [''])[0] == '1'
            if one and st.job['state'] == 'running':
                self._drain(n)
                return self._send(400, dict(error='Please wait until the current task finishes.'))
            if one:
                base = re.sub(r'[^A-Za-z0-9._-]+', '_', os.path.splitext(name)[0])[:60].strip('._') or 'demo'
                folder, limit = os.path.join(st.dirs['single'], '%s_%d' % (base, time.time_ns() // 1000000), 'demo'), 500_000_000
                os.makedirs(folder)
            elif ext in DEMO_EXT:
                folder, limit = st.settings['demo_folder'], 500_000_000
            elif song:
                folder, limit = st.dirs['music'], 300_000_000
            elif ext in VIDEO_EXT:
                if st.job['state'] == 'running':
                    self._drain(n)
                    return self._send(400, dict(error='Please wait until the current task finishes.'))
                folder, limit = st.dirs['cache'], 4_000_000_000
            else:
                self._drain(n)
                return self._send(400, dict(error='%s is not a demo (.dm_91, .dm_90, .dm_73), a video or a music file.' % (name or 'That')))
            if not 0 < n <= limit:
                self._drain(n)
                return self._send(400, dict(error='That file is empty or too large.'))
            tmp = os.path.join(folder, '%s.%s.uploading' % (name, secrets.token_hex(4)))      # two files with one name never share it
            left, why = n, ''
            try:
                with open(tmp, 'xb') as f:
                    while left:
                        b = self.rfile.read(min(1 << 20, left))
                        if not b:
                            break
                        left -= len(b)                    # first: if writing fails, these bytes have arrived all the same
                        f.write(b)
            except TimeoutError:                                  # the sender stopped
                left = left or 1
            except OSError as ex:
                why = ex.strerror or str(ex)
            if left or why:
                if os.path.isfile(tmp):
                    os.remove(tmp)
                if why:
                    self._drain(left)
                    st.trouble('Adding %s failed: %s' % (name, why))
                    return self._send(400, dict(error='%s could not be saved: %s. Windows or a security program may not let this app write into %s.' % (name, why, folder)))
                self.close_connection = True
                st.trouble('Adding %s failed: it did not arrive completely' % name)
                return self._send(400, dict(error='The file did not arrive completely.'))
            if ext in VIDEO_EXT and not song:
                st.start('import', st.import_video, tmp, name)
                return self._send(200, dict(name=name, kind='video'))
            if song:
                _, err = media.run(['-i', tmp], 60)
                if 'Audio:' not in err:
                    os.remove(tmp)
                    st.trouble('Adding %s failed: no sound found. %s' % (name, ' / '.join(err.strip().splitlines()[-2:])[:300]))
                    return self._send(400, dict(error='%s has no sound that can be read. If it comes from OneDrive or a music store, it may not be a real copy of the song.' % name))
                if ext not in MUSIC_EXT:                                 # only the sound of the video is kept
                    code, _ = media.run(['-y', '-i', tmp, '-map', '0:a:0', '-vn', '-c:a', 'aac', '-b:a', '256k', '-f', 'ipod', tmp + '.m4a'])
                    os.remove(tmp)
                    if code:
                        return self._send(400, dict(error='The sound of %s could not be read.' % name))
                    name, tmp = os.path.splitext(name)[0] + '.m4a', tmp + '.m4a'
                    ext, n = '.m4a', os.path.getsize(tmp)
            stem, k, dst = os.path.splitext(name)[0], 2, os.path.join(folder, name)
            with naming:                                          # one at a time, from choosing a name to using it
                while os.path.exists(dst):
                    if os.path.getsize(dst) == n and gameplay.sha1(dst) == gameplay.sha1(tmp):
                        os.remove(tmp)
                        return self._send(200, dict(name=os.path.basename(dst), kind='demo' if ext in DEMO_EXT else 'music', same=True))
                    dst, k = os.path.join(folder, '%s (%d)%s' % (stem, k, ext)), k + 1
                keep(tmp, dst)
            if one:
                digest = gameplay.sha1(dst)
                if any(x['sha1'] == digest for x in st.data['list']):       # already checked: just show it
                    os.remove(dst)
                    os.rmdir(folder)
                    os.rmdir(os.path.dirname(folder))
                    return self._send(200, dict(name=name, kind='demo', demo=digest))
                st.unpick()
                st.picked = dst
                return self._send(200, dict(name=name, kind='demo', picked=True))
            return self._send(200, dict(name=os.path.basename(dst), kind='demo' if ext in DEMO_EXT else 'music'))
    return H


def serve(st, port=0):
    key, box = secrets.token_urlsafe(24), [0]
    class Server(http.server.ThreadingHTTPServer):
        def handle_error(self, request, client_address):
            if not isinstance(sys.exc_info()[1], ConnectionError):      # the player closing a video early is normal
                super().handle_error(request, client_address)
    srv = Server(('127.0.0.1', port), handler(st, key, box))
    srv.daemon_threads = True
    box[0] = srv.server_address[1]
    return srv, 'http://127.0.0.1:%d/?k=%s' % (box[0], key), key


def desktop_shortcut(st):
    """One desktop shortcut with the app's icon, made on the first start only (deleting it is respected)."""
    exe = os.path.join(os.path.dirname(HERE), 'QL Clip Studio.exe')
    if st.settings.get('shortcut') or not os.path.isfile(exe):
        return
    q = exe.replace("'", "''")
    ps = ("$d=[Environment]::GetFolderPath('Desktop');$s=(New-Object -ComObject WScript.Shell).CreateShortcut((Join-Path $d "
          "'QL Clip Studio.lnk'));$s.TargetPath='%s';$s.WorkingDirectory='%s';$s.Save()" % (q, os.path.dirname(q)))
    try:
        subprocess.run(['powershell', '-NoProfile', '-Command', ps], capture_output=True, timeout=30, creationflags=media.NO_WINDOW)
        st.settings['shortcut'] = True
        st._save(st.set_path, st.settings)
    except (OSError, subprocess.SubprocessError):
        pass


def browser():
    """Edge, which is part of Windows, or Chrome. '' if neither is there."""
    cands = [os.path.join(os.environ.get(v, ''), *p) for v in ('ProgramFiles(x86)', 'ProgramFiles', 'LocalAppData')
             for p in (('Microsoft', 'Edge', 'Application', 'msedge.exe'), ('Google', 'Chrome', 'Application', 'chrome.exe'))]
    found = [c for c in cands if os.path.isabs(c) and os.path.isfile(c)]
    return found[0] if found else shutil.which('google-chrome') or shutil.which('chromium') or ''


def open_window(url, home):
    """An app window without browser bars (Edge is part of Windows). Returns the process, or None for a normal tab."""
    c = browser() if os.name == 'nt' else ''
    if c:
        return subprocess.Popen([c, '--app=' + url, '--user-data-dir=' + os.path.join(home, 'window'), '--no-first-run', '--window-size=1360,880',
                                 '--disable-backgrounding-occluded-windows', '--disable-features=CalculateNativeWinOcclusion'])      # or the browser may stop drawing video while the game is recording in front of it)
    webbrowser.open(url)
    return None


def other_window(st, url, wait=30):
    """If the app window never came up (Edge can hang on its own files), the page opens in the browser this PC uses."""
    if not st.stop.wait(wait) and not st.answered:
        print('The app window did not open, so this goes to the normal browser.', flush=True)
        webbrowser.open(url)


def log_file(home):
    p = os.path.join(home, 'studio.log')
    try:
        if os.path.getsize(p) > 2_000_000:
            os.replace(p, p + '.old')
    except OSError:
        pass
    return p


def main():
    st = Studio()
    if sys.stdout is None:                      # started from the shortcut, without a console
        sys.stdout = sys.stderr = open(log_file(st.home), 'a', encoding='utf-8', buffering=1)
    try:
        import faulthandler
        faulthandler.enable(sys.stderr)          # a hard crash leaves its place in the log
    except Exception:
        pass
    print('%s QL Clip Studio %s starts' % (time.strftime('%Y-%m-%d %H:%M:%S'), VERSION), flush=True)
    st.begin()                                   # behind the window: with nothing to see for a minute, people think that it does not open
    if os.name == 'nt':
        threading.Thread(target=desktop_shortcut, args=(st,), daemon=True).start()
    srv, url, _ = serve(st)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    threading.Thread(target=st.watch, daemon=True).start()
    if media.USE_CARD and not missing_parts():
        threading.Thread(target=media.card, daemon=True).start()               # takes a second or two, and is known when it is needed
    p = None if '--no-window' in sys.argv else open_window(url, st.home)
    if p:
        threading.Thread(target=other_window, args=(st, url), daemon=True).start()
    print('QL Clip Studio %s is running. Keep this window open.%s' % (VERSION, '' if p else '\n' + url), flush=True)       # the address holds this session's key: only written when somebody has to open it
    try:
        if p:
            p.wait()
            # finish a running task first; also covers a browser that hands the window to an already open copy
            while st.job['state'] == 'running' or time.time() - st.last_seen < 90:
                time.sleep(1)
        else:
            while True:
                time.sleep(3600)
    except KeyboardInterrupt:
        pass
    st.stop.set()
    st.end_scan()
    srv.shutdown()


if __name__ == '__main__':
    try:
        main()
    except Exception:
        no_start(traceback.format_exc())
        raise
