"""Records real gameplay of a moment with WolfcamQL (free, open source, GPL-2.0), which plays Quake Live demos with
your own Quake Live game files and writes the video itself. Nothing is screen-grabbed, so other windows never appear.

How the right seconds are guaranteed:
  1. the analyzer's own extractor cuts the needed stretch from the original demo (the demo file is only read);
     the demo's fingerprint must match the one stored with the analysis, otherwise nothing is recorded
  2. WolfcamQL starts and stops the recording at exact demo server times ("at <server time> video ...")
  3. the camera follows the flagged player by slot number when the demo was recorded by someone else
  4. slow-motion replays are recorded again at a slower game speed, so every frame is real; nothing is stretched.
     Replays of moments about hidden enemies show them through walls, and the video says so on screen
  5. the finished file is checked: readable, right length, not black, not a still picture
WolfcamQL runs with its own home folder inside the studio's folder; its and Quake Live's settings are not changed.
"""
import concurrent.futures
import hashlib
import os
import re
import shutil
import subprocess
import threading
import time
import zipfile

import media

PREROLL_MS, POSTROLL_MS = 2500, 1500
FPS = 60
GAME = 'wolfcam-ql'
TIMEOUT = 240


class CaptureError(Exception):
    pass


class Closed(CaptureError):
    """The person closed the game window. That is a wish to stop, not a failed recording."""


def closed_by_hand(home):
    """WolfcamQL writes this line to its log when its window is closed, and another one when the script ends it."""
    try:
        with open(os.path.join(home, GAME, 'qconsole.log'), encoding='utf-8', errors='replace') as f:
            return 'Client Shutdown (Closed window)' in f.read()
    except OSError:
        return False


WHY = (('could not load OpenGL', 'the graphics of the game could not start. Restart the PC, and update the graphics driver if that does not help'),
       ('Hunk_Alloc failed', 'the game ran out of its own memory on this map'), ('Z_Malloc: failed', 'the game ran out of its own memory on this map'),
       ('No space left', 'the disk is full'), ("Couldn't load default.cfg", 'the game files of Quake Live were not found. Choose its folder in Settings, or start Quake Live once'))


def why_not(home):
    """The reason in the engine's own log, in plain words. '' when it gives none that is known."""
    try:
        with open(os.path.join(home, GAME, 'qconsole.log'), encoding='utf-8', errors='replace') as f:
            s = f.read()
        return next((w for k, w in WHY if k in s), '')
    except OSError:
        return ''


def no_sound_device(home):
    """The engine does not record at all when Windows has no working sound output, for example without speakers or a headset."""
    try:
        with open(os.path.join(home, GAME, 'qconsole.log'), encoding='utf-8', errors='replace') as f:
            return "can't record sound" in f.read()
    except OSError:
        return False


def sha1(path):
    h = hashlib.sha1()
    with open(path, 'rb') as f:
        for b in iter(lambda: f.read(1 << 20), b''):
            h.update(b)
    return h.hexdigest()


def steam_libraries():
    roots = []
    if os.name == 'nt':
        try:
            import winreg
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r'Software\Valve\Steam') as k:
                roots.append(winreg.QueryValueEx(k, 'SteamPath')[0].replace('/', os.sep))
        except OSError:
            pass
    for r in list(roots):
        try:
            with open(os.path.join(r, 'steamapps', 'libraryfolders.vdf'), encoding='utf-8', errors='replace') as f:
                roots += [m.replace('\\\\', '\\') for m in re.findall(r'"path"\s+"([^"]+)"', f.read())]
        except OSError:
            pass
    return list(dict.fromkeys(roots))


def quake_live_dir():
    for r in steam_libraries():
        p = os.path.join(r, 'steamapps', 'common', 'Quake Live')
        if os.path.isfile(os.path.join(p, 'baseq3', 'pak00.pk3')):
            return p
    return ''


def find_wolfcam(*places):
    """WolfcamQL program in the given folders (up to three levels deep), newest first."""
    hits = []
    for p in places:
        if not p:
            continue
        if os.path.isfile(p) and 'wolfcam' in os.path.basename(p).lower():
            return p
        for d, dns, fs in os.walk(p):
            if d[len(p):].count(os.sep) >= 3:
                dns[:] = []
            hits += [os.path.join(d, f) for f in fs
                     if re.fullmatch(r'wolfcamql[^\\/]*\.exe', f.lower()) and 'ded' not in f.lower()]
    return max(hits, key=os.path.getmtime) if hits else ''


def _link(src, dst):
    if os.path.exists(dst) and os.path.getsize(dst) == os.path.getsize(src):
        return
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    if os.path.exists(dst):
        os.remove(dst)
    try:
        os.link(src, dst)
    except OSError:
        shutil.copyfile(src, dst)


def map_pack(ql_dir, mapname, extra=()):
    """The .pk3 that holds this map: the game's own files first, then Steam Workshop items. '' if not found."""
    want = 'maps/%s.bsp' % (mapname or '').lower()
    dirs = [os.path.join(ql_dir, 'baseq3')] if ql_dir else []
    for r in steam_libraries():
        w = os.path.join(r, 'steamapps', 'workshop', 'content', '282440')
        if os.path.isdir(w):
            dirs += [os.path.join(w, x) for x in os.listdir(w)]
    for d in dirs + list(extra):
        if not os.path.isdir(d):
            continue
        for f in sorted(os.listdir(d)):
            if f.lower().endswith('.pk3'):
                try:
                    with zipfile.ZipFile(os.path.join(d, f)) as z:
                        if any(n.lower() == want for n in z.namelist()):
                            return os.path.join(d, f)
                except (OSError, zipfile.BadZipFile):
                    continue
    return ''


REPLAY_SPEED = {'wall': 0.5, 'aim': 0.25}
FULL = dict(name='1080p', size=(1920, 1080), offscreen=True, smooth=4)
PLAIN = dict(name='1080p without edge smoothing', size=(1920, 1080), offscreen=True, smooth=0)
SAFE = dict(name='720p in a window', size=(1280, 720), offscreen=False, smooth=0)
# The same picture, but saved without compressing it first. The engine's own compression is one old, slow step on a single core (about 50 ms
# for every picture, and there are 60 in a second), so this takes a fraction of the time. It needs room on the disk for a minute.
RAW = dict(FULL, raw=True)
MODES = [RAW, FULL, PLAIN, SAFE]           # tried in this order; a single failure is usually a one-off, so the best picture is tried twice
# Only with a WolfcamQL that can do it, such as wolfcamql-fast: it opens no window at all and hands every picture straight to the video tools, so
# there is no big file in between.
PIPE = dict(FULL, name='1080p without a window', pipe=True)
OPENAL = 'OpenAL64.dll'
SMOOTH_FPS = 120                           # best plays, when they are saved uncompressed: a song can slow them down, and then every picture is still a real one
SPARE = 6e9                                # bytes that stay free on the disk, whatever happens


def replay_kind(m):
    """Moments about hidden enemies get a see-through replay; everything else gets a close-up of the crosshair."""
    return 'wall' if any(k in ('sense', 'chase', 'wall', 'wallx', 'wallq', 'preaim', 'preaimq', 'wallshot', 'wallshotq', 'blind') for k in m.get('kinds') or []) else 'aim'


REPLAY_ZOOM = {'wall': 1.4, 'aim': 1.7}          # the crosshair is always in the exact center


def replay_window(m):
    """The short stretch that is shown again: (start, end) in demo server time, inside the main clip."""
    if m['t1'] - m['t0'] >= 400:
        a, b = m['t0'] - 300, min(m['t1'], m['t0'] + 3500) + 300
    elif replay_kind(m) == 'wall':
        a, b = m['t'] - 1300, m['t'] + 500
    else:
        a, b = m['t'] - 600, m['t'] + 350
    return max(a, m['start']), min(b, m['end'])


XRAY = ('off', 'replay', 'part', 'all')        # where hidden enemies can be seen: nowhere, slow replay, flagged part too, whole clip too
STYLES = dict(glow=('cg_wh', 2), lines=('r_shownormals', 1))


def looks(xray=None, style=None):
    """(look of the clip, look of its replay). '' is the normal picture; 'glow' and 'lines' show enemies through walls, and a
    clip can have that for the flagged part only ('glow-part'). Without a choice, enemies glow through walls all the time."""
    x = xray if xray in XRAY else 'all'
    s = style if style in STYLES else 'glow'
    return {'all': s, 'part': s + '-part'}.get(x, ''), '' if x == 'off' else s


def switches(m, start, end, seen):
    """Timed commands that turn the see-through view on and off inside one recording."""
    if not seen:
        return []
    style, _, part = seen.partition('-')
    k, v = STYLES[style]
    a, b = replay_window(m) if part else (start, end)
    on = ['at %d set %s %d' % (start - 40 if a <= start else a, k, v)]
    return on + (['at %d set %s 0' % (b, k)] if b < end else [])


def script(start, end, name, follow, client, speed=1.0, more=(), kind='avi'):
    """The timed commands WolfcamQL runs once the demo has loaded."""
    lines = ['// written by Clip Studio for one recording', 'clearat', 'set cg_enableAtCommands 1', 'set timescale 1']
    if follow:
        lines += ['set wolfcam_drawFollowing 0', 'set wolfcam_switchMode 1', 'at %d follow %d' % (start - 1200, client)]
    if speed != 1:
        lines += ['at %d set timescale %g' % (start - 60, speed)]
    lines += list(more)
    lines += ['at %d video %s name %s' % (start, kind, name), 'at %d stopvideo' % end, 'at %d quit' % (end + 100)]
    return '\n'.join(lines) + '\n'


WINDOWS = dict(hidden=0.25, small=0.25, medium=0.45, large=0.7)       # share of the screen's width; hidden: see Aside


def window(size='medium', screen=None):
    """How big the game window is while recording. It never changes the recording itself, which is drawn out of sight at
    full size. It cannot be dragged bigger: the engine would restart its graphics in the middle of a clip."""
    if not screen:
        screen = (1920, 1080)
        if os.name == 'nt':
            try:
                import ctypes
                screen = tuple(ctypes.windll.user32.GetSystemMetrics(i) for i in (0, 1))
            except Exception:
                pass
    w = min(1920, max(640, WINDOWS.get(size, 0.45) * screen[0]), max(640, screen[1] * 0.85 * 16 / 9))
    w = int(w // 64 * 64)
    return w, w * 9 // 16


class Aside:
    """Keeps the game window out of the way while it records: beyond the edge of the screen, without a taskbar button, and the program
    you were using keeps the keyboard. The clip is drawn out of sight anyway, so it stays the same. Never minimized, because then Windows
    stops drawing. Messages of the game, such as an error, are other windows and stay visible."""

    def __init__(self):
        self.api = self.before = None
        if os.name != 'nt':
            return
        try:
            import ctypes
            from ctypes import wintypes as w
            u, self.ct = ctypes.WinDLL('user32'), ctypes
            self.kind = ctypes.WINFUNCTYPE(w.BOOL, w.HWND, w.LPARAM)
            for name, back, takes in (('EnumWindows', w.BOOL, [self.kind, w.LPARAM]), ('GetWindowThreadProcessId', w.DWORD, [w.HWND, ctypes.POINTER(w.DWORD)]),
                                      ('GetClassNameW', ctypes.c_int, [w.HWND, w.LPWSTR, ctypes.c_int]), ('GetWindowRect', w.BOOL, [w.HWND, ctypes.POINTER(w.RECT)]),
                                      ('SetWindowPos', w.BOOL, [w.HWND, w.HWND] + [ctypes.c_int] * 4 + [w.UINT]), ('GetWindowLongW', w.LONG, [w.HWND, ctypes.c_int]),
                                      ('SetWindowLongW', w.LONG, [w.HWND, ctypes.c_int, w.LONG]), ('IsWindowVisible', w.BOOL, [w.HWND]), ('IsWindow', w.BOOL, [w.HWND]),
                                      ('GetForegroundWindow', w.HWND, []), ('SetForegroundWindow', w.BOOL, [w.HWND]),
                                      ('GetSystemMetrics', ctypes.c_int, [ctypes.c_int])):
                f = getattr(u, name)
                f.restype, f.argtypes = back, takes
            self.api, self.before = u, u.GetForegroundWindow()
        except Exception:                                    # then the window is simply visible
            self.api = None

    def look(self, pid):
        """Called again and again: the engine opens its window a second time when it restarts its graphics."""
        if not self.api:
            return
        try:
            self._look(pid)
        except Exception:
            self.api = None

    def _look(self, pid):
        u, ct, mine = self.api, self.ct, []

        def each(h, _):
            owner, name = ct.c_ulong(0), ct.create_unicode_buffer(32)
            u.GetWindowThreadProcessId(h, ct.byref(owner))
            if owner.value == pid and u.GetClassNameW(h, name, 32) and name.value == 'SDL_app':
                mine.append(h)
            return True
        u.EnumWindows(self.kind(each), 0)
        x, y = (u.GetSystemMetrics(i) + u.GetSystemMetrics(i + 2) + 100 for i in (76, 77))      # right of and below all screens
        for h in mine:
            r = ct.wintypes.RECT()
            u.GetWindowRect(h, ct.byref(r))
            if r.left < x - 50:
                if not u.IsWindowVisible(h):                 # a tool window has no taskbar button; only before it shows for the first time
                    u.SetWindowLongW(h, -20, u.GetWindowLongW(h, -20) | 0x80)
                u.SetWindowPos(h, 1, x, y, 0, 0, 0x4011)     # to the back, same size, not activated, without waiting for the game
        front = u.GetForegroundWindow()
        if front and front in mine:
            if self.before and u.IsWindow(self.before):      # does nothing when Windows does not allow it; record() also asks the engine not to come forward
                u.SetForegroundWindow(self.before)
        elif front:
            self.before = front                              # what the person uses now


# What the game draws over the picture, with its own usual values. For best plays all of it can be left out; the crosshair and "You fragged" stay.
# They are always set, one way or the other, because the engine remembers them.
SCREEN = dict(cg_drawStatus=1, cg_weaponBar=1, cg_drawCrosshairNames=1, cg_drawCrosshairTeammateHealth=1, cg_drawAmmoWarning=1, cg_drawProxWarning=1, cg_drawDominationPointStatus=1, cg_roundScoreBoard=1,
              cg_drawRewards=1, cg_teamChatTime=3000, cg_drawVote=1, cg_drawTeamVote=1, cg_lagometer=1, cg_drawAttacker=1, cg_drawTeamOverlay=1, cg_drawTimer=1, cg_drawClientItemTimer=1, cg_drawPlayersLeft=1,
              cg_drawPowerups=1, cg_drawScores=1, cg_drawItemPickups=3, cg_drawFollowing=1, cg_drawWaitingForPlayers=1, cg_scoreBoardWhenDead=1, cg_scoreBoardWarmup=1, cg_drawCenterPrint=1, cg_drawRaceTime=1,
              cg_scorePlums=1, cg_drawFriend=3)


def look(video, size=(640, 360), fps=FPS, clean=False, sound=True, wipe=False, fixed=False):
    """Picture settings: like the game itself, clean and sharp, at any window size. They go into autoexec.cfg in the
    studio's own folder, because the engine silently ignores everything after 32 startup options.
    wipe: empty the picture before every frame. Some Workshop maps leave parts of the view undrawn, and old pictures pile up there. The engine only wipes as
    much as its window shows, so the window has to be as large as the picture. That is only done while nobody sees it."""
    w, h = video['size']
    size, wipe = video['size'] if wipe else size, wipe or not video['offscreen']
    s = dict(r_fullscreen=0, r_mode=-1, r_customwidth=w, r_customheight=h, r_picmip=0, r_textureMode='GL_LINEAR_MIPMAP_LINEAR',
             r_ext_texture_filter_anisotropic=1, r_ext_max_anisotropy=8, r_lodbias=-2, r_subdivisions=1, r_enablePostProcess=1,
             r_enableColorCorrect=1, r_clear=int(wipe), r_clearColor='0x000000', r_jpegCompressionQuality=96,
             cg_drawFPS=0, cg_drawSpeed=0, cg_useDemoFov=int(not fixed), cg_fov=100,
             cg_drawPlayerNames=0, cg_wh=0, r_shownormals=0, in_nograb=1, cg_whEnemyColor='0xff8c1a', cg_whEnemyAlpha=150,
             s_useopenal=0, s_sdlWindowsForceDirectSound=int(sound), s_sdlBits=16, s_muteWhenMinimized=0, s_muteWhenUnfocused=0, com_hunkmegs=512,
             cl_aviFrameRate=fps, cl_aviCodec='uncompressed' if video.get('raw') else 'mjpeg', cl_aviFetchMode='GL_BGR' if video.get('raw') else 'GL_RGB',
             cl_aviAllowLargeFiles=1, r_swapInterval=0, nextdemo='quit', logfile=2)
    s.update({k: 0 if clean else v for k, v in SCREEN.items()})
    # normally "You fragged" is one of the messages in the middle of the screen; without those it is drawn by itself, in the game's own font
    # a blind check shows no names at all, also not who fragged whom
    s.update(cg_obituaryTokens='%i' if clean == 'blind' else '%k %i %v')
    s.update(cg_drawFragMessageSeparate=int(bool(clean) and clean != 'blind'), cg_drawFragMessageFont='fonts/handelgothic.ttf', cg_drawFragMessagePointSize=48, cg_drawFragMessageScale=0.28,
             cg_damagePlum='' if clean else 'none g mg sg gl rl lg rg pg bfg gh cg ng pl hmg')
    if video['offscreen']:                 # draws at full size out of sight; only a small window shows
        s.update(r_useFbo=1, r_fboAntiAlias=video['smooth'], r_visibleWindowWidth=size[0], r_visibleWindowHeight=size[1])
    else:
        # the engine remembers the small window from an earlier recording and would only draw a corner of the picture
        s.update(r_useFbo=0, r_visibleWindowWidth='', r_visibleWindowHeight='')
    if video.get('pipe'):                  # almost without loss, because _finish() makes the real video from it. The maps are linked by prepare(); looking through every
        s.update(r_headless=1, s_useopenal=1, s_alDriver=OPENAL, s_alLoopback=1, s_alLoopbackRate=48000, fs_searchWorkshops=0,         # Workshop item of the server takes seconds
                 cl_ffmpegPath=media.ffmpeg().replace('\\', '/'), cl_pipeEncoder=(media.card() if media.USE_CARD else '') or 'libx264', cl_pipeQp=12, cl_pipeBitrateKbps=0, cl_pipeScale='')
    return ''.join('set %s "%s"\n' % (k, v) for k, v in s.items())


def prepare(home, ql_dir, mapname):
    """Game files WolfcamQL needs, linked (not modified) into the studio's own folder. True for a map that is not the game's own."""
    if not ql_dir or not os.path.isfile(os.path.join(ql_dir, 'baseq3', 'pak00.pk3')):
        raise CaptureError('Quake Live\'s own files were not found (baseq3\\pak00.pk3). Install Quake Live in Steam.')
    base = os.path.join(home, 'baseq3')
    paks = [f for f in os.listdir(os.path.join(ql_dir, 'baseq3')) if f.lower().endswith('.pk3')]
    for f in paks:
        _link(os.path.join(ql_dir, 'baseq3', f), os.path.join(base, f))
    pk = map_pack(ql_dir, mapname)
    if not pk:
        raise CaptureError('The map "%s" is not on this PC. Subscribe to it in the Quake Live Steam Workshop, start '
                           'Quake Live once, then try again.' % mapname)
    if os.path.dirname(pk) != os.path.join(ql_dir, 'baseq3'):
        for f in os.listdir(os.path.dirname(pk)):      # a Workshop item can keep its textures in a second file
            if f.lower().endswith('.pk3'):
                _link(os.path.join(os.path.dirname(pk), f), os.path.join(base, f))
        return True
    return False


def can_pipe(exe):
    """Whether this WolfcamQL can record without a window. It says so by knowing the settings for it. Its sound needs OpenAL next to the program, and it only
    finds the video tools in a folder with plain letters."""
    tools = media.ffmpeg() or ''
    if not exe or not tools or not tools.isascii() or not os.path.isfile(os.path.join(os.path.dirname(exe), OPENAL)):
        return False
    try:
        with open(exe, 'rb') as f:
            b = f.read()
    except OSError:
        return False
    return all(x in b for x in (b'cl_pipeEncoder', b's_alLoopback', b'r_headless'))


def modes(exe, hidden):
    """The ways to record with this program, best first. Somebody who wants to see the game window gets one."""
    return ([PIPE] if hidden and can_pipe(exe) else []) + MODES


def raw_size(m, replay=False, fps=FPS):
    """Bytes that a recording without compression needs for a moment."""
    a, b = replay_window(m) if replay else (m['start'], m['end'])
    w, h = RAW['size']
    return (b - a) / 1000.0 / (REPLAY_SPEED[replay_kind(m)] if replay else 1.0) * fps * w * h * 3


def raw_fits(m, home, replay=False, fps=FPS):
    try:
        return shutil.disk_usage(home).free > 1.2 * raw_size(m, replay, fps) + SPARE
    except OSError:
        return False


def all_fit(jobs, home, fps):
    """Room for a run of clips. Each one is converted and removed while the next is being recorded, so a few of them exist at the same time.
    record_run() stops by itself when the disk gets full anyway."""
    try:
        return shutil.disk_usage(home).free > 1.2 * sum(sorted(raw_size(j['m'], j['replay'], fps) for j in jobs)[-4:]) + SPARE
    except OSError:
        return False


# the colors of an uncompressed recording, turned into those of a video in the same way as with the engine's own compression
COLORS = ['-vf', 'scale=out_range=pc:out_color_matrix=bt601:flags=accurate_rnd+full_chroma_int+bicubic,format=yuv420p,setparams=range=pc:colorspace=bt470bg']


# the same for one that came through the pipe, which has the usual colors of a video but does not say so
PIPE_COLORS = [COLORS[0], COLORS[1].replace('scale=', 'scale=in_range=tv:in_color_matrix=bt601:')]
PIPE_SOUND = ['-af', 'volume=3dB,alimiter=limit=0.95:level=0']        # OpenAL is 0 to 6 dB quieter than the engine's own sound, depending on the scene


def cut(extractor, demo, start, end, out):
    lst, src = out + '.txt', out + '.source' + os.path.splitext(demo)[1].lower()
    shutil.copyfile(demo, src)           # plain name: the extractor cannot open some special characters
    with open(lst, 'w', encoding='utf-8') as f:
        f.write('%d %d %s\n' % (start, end, out))
    try:
        try:
            p = subprocess.run([extractor, '--cut', src, lst], capture_output=True, text=True, errors='replace', timeout=300,
                               creationflags=media.NO_WINDOW)
        except OSError as ex:
            raise CaptureError('The demo reader could not start (%s). Antivirus may be blocking qla_extract in the app folder.' % (ex.strerror or ex))
    finally:
        os.remove(lst)
        os.remove(src)
    if p.returncode or not os.path.isfile(out) or os.path.getsize(out) < 1000:
        raise CaptureError('The demo could not be cut at this moment (%s)' % (p.stderr.strip()[:200] or 'no output'))


def _wanted(m, replay):
    """From when to when, in demo time, and how fast the demo plays meanwhile."""
    start, end = replay_window(m) if replay else (m['start'], m['end'])
    return start, end, REPLAY_SPEED[replay_kind(m)] if replay else 1.0


def _allowed(m, demo, cfg):
    if m['follow'] and m['client'] is None:
        raise CaptureError('This player\'s slot was not saved, so the camera cannot follow them.')
    if not demo or not os.path.isfile(demo):
        raise CaptureError('The original demo file is missing: %s' % (m['file'] or m['demo']))
    if m.get('sha1') and sha1(demo) != m['sha1']:
        raise CaptureError('The demo file is not the one that was analyzed (its fingerprint differs).')
    if not cfg.get('wolfcam') or not os.path.isfile(cfg['wolfcam']):
        raise CaptureError('WolfcamQL is not set up yet. Open Settings.')


def _name(m, start, end, speed):
    return 'qlcs_%s' % hashlib.sha1(('%s %d %d %g' % (m['id'], start, end, speed)).encode()).hexdigest()[:12]


def _tidy(home):
    """What is left behind when a recording is stopped; the engine would ask a question."""
    for f in os.listdir(os.path.join(home, GAME)):
        if f.lower().endswith('.pid') or f == 'qconsole.log':
            os.remove(os.path.join(home, GAME, f))


def _remove(files):
    for f in files:
        for _ in range(10):
            try:
                os.remove(f)
            except FileNotFoundError:
                pass
            except OSError:                                  # the video tools let go of it a moment after the engine was stopped
                time.sleep(0.1)
                continue
            break


def _start(home, cfg, video, demo, popen):
    aside = Aside() if cfg.get('hidden') and video['offscreen'] and not video.get('pipe') else None      # drawn in the window itself, it has to be visible
    env = dict(os.environ, **(dict(SDL_WINDOW_NO_ACTIVATION_WHEN_SHOWN='1') if aside else {}), **(dict(SDL_AUDIODRIVER='dummy') if cfg.get('no_sound') or video.get('pipe') else {}))
    p = popen([cfg['wolfcam'], '+set', 'fs_homepath', home, '+demo', demo], cwd=os.path.dirname(cfg['wolfcam']), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, env=env)
    return p, aside


def _finish(raw, out_mp4, seconds, fps, video, replay, times=None):
    """Checks what the engine wrote and turns it into the MP4."""
    times, t0 = {} if times is None else times, time.time()
    bad = media.check(raw, seconds, still_ok=replay)
    if video.get('pipe') and not replay and media.silent(raw):       # without a working OpenAL it records no sound and does not say so
        bad.append('it has no sound')
    if bad:
        raise CaptureError('The recording was rejected: ' + '; '.join(bad))
    times['check'], t0 = time.time() - t0, time.time()
    tmp = out_mp4 + '.part.mp4'
    code, err = media.encode(['-y', '-i', raw] + (PIPE_COLORS if video.get('pipe') else COLORS if video.get('raw') else []), 17, ['-g', str(fps // 2)] + (['-an'] if replay else (PIPE_SOUND if video.get('pipe') else []) + ['-c:a', 'aac', '-b:a', '192k']) + ['-movflags', '+faststart', tmp])
    if code or not media.probe(tmp):
        raise CaptureError('The recording could not be converted to MP4.')
    times['convert'] = time.time() - t0
    os.replace(tmp, out_mp4)


def record(m, demo, out_mp4, cfg, replay=False, popen=subprocess.Popen, video=None, seen=None):
    """Record one moment, or its slow-motion replay, to out_mp4. cfg: wolfcam, ql_dir, extractor, home.
    seen: a look from looks(); None is the usual one. Raises CaptureError with a plain reason."""
    seen = looks()[bool(replay)] if seen is None else seen
    video = video or cfg.get('video') or FULL
    start, end, speed = _wanted(m, replay)
    _allowed(m, demo, cfg)
    fps = SMOOTH_FPS if m.get('origin') == 'play' and not replay and (video.get('pipe') or video.get('raw') and raw_fits(m, cfg['home'], False, SMOOTH_FPS)) else FPS
    home, times = cfg['home'], cfg.setdefault('times', {})      # how long each step took, for recording_log.txt
    times.clear()
    times['fps'] = fps
    began = time.time()
    demos = os.path.join(home, GAME, 'demos')
    os.makedirs(demos, exist_ok=True)
    wipe = prepare(home, cfg['ql_dir'], m['map']) and bool(cfg.get('hidden')) and video['offscreen']
    ext, name = os.path.splitext(demo)[1].lower(), _name(m, start, end, speed)
    clip = os.path.join(demos, name + ext)
    cfgfile, setfile = os.path.join(home, GAME, 'cgamepostinit.cfg'), os.path.join(home, GAME, 'autoexec.cfg')
    _remove(_videos(home, name))
    _tidy(home)
    try:
        cut(cfg['extractor'], demo, start - PREROLL_MS, end + POSTROLL_MS, clip)
        with open(cfgfile, 'w', encoding='ascii') as f:
            f.write(script(start, end, name, m['follow'], m['client'], speed, switches(m, start, end, seen), 'pipe' if video.get('pipe') else 'avi'))
        with open(setfile, 'w', encoding='ascii') as f:
            f.write(look(video, cfg.get('window') or (640, 360), fps, m.get('origin') == 'play' and (cfg.get('clean') or False), not cfg.get('no_sound'), wipe, bool(m.get('drawn'))))
        p, aside = _start(home, cfg, video, name + ext, popen)
        t0 = seek = time.time()
        times['ready'] = t0 - began
        while p.poll() is None:
            if 'load' not in times and time.time() - seek > 0.2:
                seek = time.time()
                if _videos(home, name):
                    times['load'] = seek - t0
            if time.time() - t0 > TIMEOUT or cfg.get('cancel', lambda: False)():
                p.kill()
                p.wait()
                raise CaptureError('Stopped.' if cfg.get('cancel', lambda: False)() else
                                   'WolfcamQL did not finish within %d s and was closed.' % TIMEOUT)
            if aside:
                aside.look(p.pid)
            time.sleep(0.01 if aside else 0.2)
        times['film'] = time.time() - t0 - times.get('load', 0)
        vids = _done(home, name, video)
        if not vids and closed_by_hand(home):
            raise Closed('You closed the game window.')
        if not vids and not video.get('pipe') and no_sound_device(home) and not cfg.get('no_sound'):
            cfg['no_sound'] = True                           # it plays into nothing then; the sound of the game is still in the clip
            return record(m, demo, out_mp4, cfg, replay, popen, video, seen)
        if not vids:
            y = why_not(home)
            raise CaptureError('WolfcamQL closed without writing a video%s' % (': %s.' % y if y else '. Its log is in %s.' % os.path.join(home, GAME)))
        try:
            _finish(max(vids, key=os.path.getsize), out_mp4, (end - start) / 1000.0 / speed, fps, video, replay, times)
        except CaptureError:
            if closed_by_hand(home):
                raise Closed('You closed the game window.')
            raise
    finally:
        _remove([clip, cfgfile, setfile] + _videos(home, name))
    return out_mp4


RUN_MOST = 12                              # clips in one start of the engine


def parts(jobs):
    """Which clips can follow each other: [(demo, [jobs])]. Inside one demo they go forward in time and do not touch."""
    out = []
    for demo in dict.fromkeys(j['demo'] for j in jobs):
        rest = sorted((j for j in jobs if j['demo'] == demo), key=lambda j: j['start'])
        while rest:
            row, later = [], []
            for j in rest:
                (row if not row or j['start'] >= row[-1]['end'] + 300 else later).append(j)
            out.append((demo, row))
            rest = later
    return out


def run_script(row, following, kind='avi'):
    """The timed commands for one demo with several clips. following: the name of the demo that comes after it, or ''."""
    more = any(j['m']['follow'] for j in row)
    lines = ['// written by Clip Studio', 'clearat', 'set cg_enableAtCommands 1', 'set timescale 1', 'set cg_wh 0', 'set r_shownormals 0']
    for n, j in enumerate(row):
        m, a, b = j['m'], j['start'], j['end']
        if m['follow']:
            lines += ['set wolfcam_drawFollowing 0', 'set wolfcam_switchMode 1', 'at %d follow %d' % (a - 1200, m['client'])]
        elif more:
            lines.append('at %d follow -1' % (a - 1200))
        if j['speed'] != 1:
            lines.append('at %d set timescale %g' % (a - 60, j['speed']))
        on = switches(m, a, b, j['seen'])
        lines += on + ['at %d video %s name %s' % (a, kind, j['name']), 'at %d stopvideo' % b]
        lines += ['at %d set %s 0' % (b + 30, k) for k in sorted({x.split()[3] for x in on})]
        if j['speed'] != 1:
            lines.append('at %d set timescale 1' % (b + 30))
        if n + 1 < len(row):
            to = row[n + 1]['start'] - PREROLL_MS
            if to > b + 1000:
                lines.append('at %d seekservertime %d' % (b + 100, to))
        else:
            lines.append('at %d %s' % (b + 100, 'demo %s' % following if following else 'quit'))
    return '\n'.join(lines) + '\n'


def record_run(jobs, cfg, done, popen=subprocess.Popen, video=RAW, fps=FPS, clean=False):
    """Records several clips with one start of the engine, which is most of the waiting for a short clip. jobs: dicts with m, demo, out,
    replay, seen. Every finished clip is converted while the next one is being recorded; done(job) is then called.
    This is only a quicker way: whatever is missing afterwards is recorded by record(), one at a time. Returns how many are ready."""
    home = cfg['home']
    demos, base = os.path.join(home, GAME, 'demos'), os.path.join(home, GAME)
    os.makedirs(demos, exist_ok=True)
    good = []
    for j in jobs:
        j = dict(j, seen=looks()[bool(j['replay'])] if j.get('seen') is None else j['seen'])
        j['start'], j['end'], j['speed'] = _wanted(j['m'], j['replay'])
        j['name'] = _name(j['m'], j['start'], j['end'], j['speed'])
        try:
            _allowed(j['m'], j['demo'], cfg)
            j['own'] = prepare(home, cfg['ql_dir'], j['m']['map'])
            good.append(j)
        except CaptureError:                                 # record() says why
            pass
    rows, files, order, ready = parts(good), [os.path.join(base, 'cgamepostinit.cfg'), os.path.join(base, 'autoexec.cfg')], [], []
    if not rows:
        return 0
    cancel = cfg.get('cancel', lambda: False)
    _remove([v for j in good for v in _videos(home, j['name'])])
    _tidy(home)
    failed, wipe = threading.Event(), any(j['own'] for j in good) and bool(cfg.get('hidden')) and video['offscreen']

    def finish(j):
        if cancel():
            return
        try:
            vids = _done(home, j['name'], video)
            if vids:
                _finish(max(vids, key=os.path.getsize), j['out'], (j['end'] - j['start']) / 1000.0 / j['speed'], fps, video, j['replay'])
                ready.append(j)
                done(j)
        except Exception:
            failed.set()
        finally:
            _remove(_videos(home, j['name']))
    with concurrent.futures.ThreadPoolExecutor(1) as pool:
        p = None
        try:
            names = ['qlcs_run%d%s' % (n, os.path.splitext(d)[1].lower()) for n, (d, _) in enumerate(rows)]
            kept = []
            for n, (d, row) in enumerate(rows):
                clip = os.path.join(demos, names[n])
                files.append(clip)
                try:
                    cut(cfg['extractor'], d, row[0]['start'] - PREROLL_MS, row[-1]['end'] + POSTROLL_MS, clip)
                    kept.append((names[n], row))
                except CaptureError:
                    pass
            if not kept:
                return 0
            for n, (name, row) in enumerate(kept):
                file = os.path.join(base, 'qlcs_run%d.cfg' % n)
                files.append(file)
                with open(file, 'w', encoding='ascii') as f:
                    f.write('set qlcs_job "exec qlcs_run%d.cfg"\n' % (n + 1) + run_script(row, kept[n + 1][0] if n + 1 < len(kept) else '', 'pipe' if video.get('pipe') else 'avi'))
                order += row
            with open(files[0], 'w', encoding='ascii') as f:         # the engine runs this file whenever a demo has loaded
                f.write('vstr qlcs_job\n')
            with open(files[1], 'w', encoding='ascii') as f:
                f.write(look(video, cfg.get('window') or (640, 360), fps, clean, not cfg.get('no_sound'), wipe, any(j['m'].get('drawn') for j in jobs)) + 'set qlcs_job "exec qlcs_run0.cfg"\n')
            p, aside = _start(home, cfg, video, kept[0][0], popen)
            at, moved, seen, full = 0, time.time(), time.time(), False
            while p.poll() is None:
                if time.time() - seen > 0.3:
                    seen = time.time()
                    while at + 1 < len(order) and _videos(home, order[at + 1]['name']):      # the next one has begun, so this one is complete
                        pool.submit(finish, order[at])
                        at, moved = at + 1, seen
                    if cfg.get('note'):
                        cfg['note'](order[at], at, len(order))
                    full = shutil.disk_usage(home).free < SPARE / 3
                if cancel() or full or time.time() - moved > TIMEOUT or failed.is_set():
                    break
                if aside:
                    aside.look(p.pid)
                time.sleep(0.01 if aside else 0.2)
            else:
                if closed_by_hand(home):
                    raise Closed('You closed the game window.')
                for j in order[at:]:
                    pool.submit(finish, j)
        finally:
            if p and p.poll() is None:
                p.kill()
                p.wait()
            pool.shutdown(wait=True)
            _remove(files + [v for j in good for v in _videos(home, j['name'])])
    if not ready and not video.get('pipe') and not cfg.get('no_sound') and not cancel() and no_sound_device(home):
        cfg['no_sound'] = True                               # see record()
        return record_run(jobs, cfg, done, popen, video, fps, clean)
    return len(ready)


def _videos(home, name):
    out = []
    for dp, _, fs in os.walk(home):
        if os.path.basename(dp).startswith('video'):
            out += [os.path.join(dp, f) for f in fs if f.startswith(name) and f.lower().endswith(('.avi', '.mkv', '.mp4', '.wav', '.log'))]
    return out


def _done(home, name, video):
    """What can be made into a clip. Through the pipe, pictures and sound come as two files first; only the one that has both counts."""
    return [v for v in _videos(home, name) if not video.get('pipe') or os.path.basename(v) == name + '.mp4']
