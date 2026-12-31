"""ffmpeg helpers: find it, probe a video, and check that a recording really shows something."""
import os
import re
import shutil
import subprocess
import tempfile
import threading
import time

_card_lock = threading.Lock()
NO_WINDOW = 0x08000000 if os.name == 'nt' else 0
QUIET = NO_WINDOW | (0x00004000 if os.name == 'nt' else 0)      # below normal priority: the PC stays usable
THREADS = 0                                                      # most processor threads for making video; 0 = no limit
SHARE = threading.local()                                        # for work on several clips side by side: .threads each may use, .halt to stop them


MOST = ['-maxrate', '70M', '-bufsize', '140M']                    # a fast play at 120 pictures a second went past 100, which is hard to play and fills the disk

# Encoders in graphics cards, tried in this order. Each takes a quality number like the processor's (lower is better).
CARDS = (('h264_nvenc', 'NVIDIA graphics card', lambda q: ['-preset', 'p5', '-rc', 'vbr', '-cq', str(q + 1), '-b:v', '0'] + MOST + ['-bf', '0', '-pix_fmt', 'yuv420p']),
         ('h264_amf', 'AMD graphics card', lambda q: ['-quality', 'quality', '-rc', 'cqp', '-qp_i', str(q), '-qp_p', str(q + 2), '-pix_fmt', 'yuv420p']),
         ('h264_qsv', 'Intel graphics', lambda q: ['-preset', 'medium', '-global_quality', str(q + 1), '-bf', '0', '-pix_fmt', 'nv12']))
USE_CARD = True                                                  # the person can switch this off
_card = None                                                     # not looked for yet; '' = none; else the encoder's name


class CardTrouble(RuntimeError):
    """The graphics card stopped halfway. Everything that belongs together has to be made again on the processor."""


def tested(name, args):
    """Encodes a second of video and compares it with the original: a driver can fail, or return a wrong picture without saying so."""
    src = ['-f', 'lavfi', '-i', 'testsrc2=size=1920x1080:rate=60:duration=1']
    with tempfile.TemporaryDirectory(prefix='qlcs_enc_') as d:
        out = os.path.join(d, 'a.mp4')
        code, _ = run(['-y'] + src + ['-c:v', name] + args(19) + [out], 40, 15, 1)
        p = probe(out) if not code else None
        if not p or (p['width'], p['height']) != (1920, 1080) or abs(p['seconds'] - 1) > 0.1:
            return False
        _, err = run(['-i', out] + src + ['-lavfi', '[0:v]format=yuv420p[a];[1:v]format=yuv420p[b];[a][b]ssim', '-f', 'null', '-'], 40, 15, 1)
        m = re.search(r'All:([0-9.]+)', err)
        return bool(m) and float(m[1]) > 0.9


def card():
    """The first graphics card encoder that really works on this PC, or ''. Looked for once per start."""
    global _card
    with _card_lock:
        if _card is None:
            _card = next((n for n, _, a in CARDS if tested(n, a)), '') if ffmpeg() else None
        return _card or ''


def card_name():
    """What makes the videos, in words, or '' while that is not known yet."""
    if not USE_CARD or _card == '':
        return 'processor'
    return next((t for n, t, _ in CARDS if n == _card), '')


def video(quality):
    """How to encode: on the graphics card when one works, else on the processor."""
    c = card() if USE_CARD else ''
    if c:
        return ['-c:v', c] + next(a for n, _, a in CARDS if n == c)(quality)
    return ['-c:v', 'libx264', '-preset', 'veryfast', '-crf', str(quality)] + MOST + ['-pix_fmt', 'yuv420p']


def on_card(args):
    return any(n in args for n, _, _ in CARDS)


def give_up_card():
    """The processor does the rest until the app is opened again."""
    global _card
    _card = ''


def encode(before, quality, after, timeout=900):
    """One video by itself. If the graphics card fails, the same video is made on the processor."""
    for _ in range(2):
        v = video(quality)
        code, err = run(before + v + after, timeout)
        if not on_card(v) or not code and probe(after[-1]):
            break
        give_up_card()
    return code, err


def ffmpeg():
    try:
        import imageio_ffmpeg
        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception:
        return shutil.which('ffmpeg')


def picture(path, out, at=None, frames=1, height=90):
    """A JPEG of one frame (at seconds) or of several evenly spaced frames side by side. Returns True if made."""
    p = probe(path)
    if not p:
        return False
    if frames == 1:
        t = min(max(0.0, at if at is not None else p['seconds'] / 2), max(0.0, p['seconds'] - 0.1))
        args = ['-ss', '%.3f' % t, '-i', path, '-frames:v', '1', '-vf', 'scale=-2:%d' % height]
    else:
        args = ['-i', path, '-an', '-frames:v', '1', '-vf', 'fps=%.6f,scale=%d:%d:force_original_aspect_ratio=increase,'
                'crop=%d:%d,tile=%dx1' % (frames / p['seconds'], height * 16 // 9, height, height * 16 // 9, height, frames)]
    tmp = out + '.part.jpg'
    code, _ = run(['-y'] + args + ['-q:v', '4', tmp], 120)
    if code or not os.path.isfile(tmp):
        return False
    os.replace(tmp, out)
    return True


def run(args, timeout=900, stall=60, tries=2):
    """Runs ffmpeg. Some versions can freeze at the very end of a job, so one that stops reporting progress is ended and
    started once more. Returns (exit code, messages)."""
    most, halt = getattr(SHARE, 'threads', 0) or THREADS, getattr(SHARE, 'halt', None)      # halt: set when the person stops it
    if most and len(args) > 2 and args[-2] != '-i':
        args = ['-filter_threads', str(most), '-filter_complex_threads', str(most)] + args[:-1] + ['-threads', str(most), args[-1]]
    code, err = -1, ''
    for _ in range(tries):
        with tempfile.TemporaryFile() as f:
            p = subprocess.Popen([ffmpeg(), '-hide_banner', '-nostdin', '-stats_period', '1'] + args, stdin=subprocess.DEVNULL,
                                 stdout=subprocess.DEVNULL, stderr=f, creationflags=QUIET)
            begin = moved = time.monotonic()
            size, frozen = 0, False
            try:
                while p.poll() is None:
                    try:
                        p.wait(0.1 if time.monotonic() - begin < 5 else 0.5)
                    except subprocess.TimeoutExpired:
                        pass
                    now, n = time.monotonic(), os.fstat(f.fileno()).st_size
                    if n != size:
                        size, moved = n, now
                    if halt and halt.is_set():
                        break
                    if now - moved > stall or now - begin > timeout:
                        frozen = True
                        break
            finally:
                if p.poll() is None:
                    p.kill()
                    p.wait()
            f.seek(0)
            code, err = p.returncode, f.read().decode('utf-8', 'replace')
        if not frozen:
            return code, err
        code, err = -1, err + '\nThe video tools stopped responding.'
    return code, err


def probe(path):
    """dict(seconds, width, height, audio) or None if ffmpeg cannot read it."""
    if not os.path.isfile(path) or os.path.getsize(path) < 1000:
        return None
    _, err = run(['-i', path], 60)
    d = re.search(r'Duration: (\d+):(\d+):(\d+(?:\.\d+)?)', err)
    v = re.search(r'Video:.*?[ ,](\d{2,5})x(\d{2,5})', err)
    if not d or not v:
        return None
    r = re.search(r'Video:.*?([\d.]+) fps', err)
    return dict(seconds=int(d[1]) * 3600 + int(d[2]) * 60 + float(d[3]), width=int(v[1]), height=int(v[2]),
                audio='Audio:' in err, fps=float(r[1]) if r else 0.0)


def pictures(path):
    """The number of pictures in an MP4 file, from its own index; 0 when it has none. probe() only knows the length to a hundredth of a second."""
    try:
        with open(path, 'rb') as f:
            while True:
                h = f.read(8)
                if len(h) < 8:
                    return 0
                size, skip = int.from_bytes(h[:4], 'big'), 8
                if size == 1:
                    size, skip = int.from_bytes(f.read(8), 'big'), 16
                if h[4:] == b'moov':
                    box = f.read(size - skip)
                    break
                if size < skip:
                    return 0
                f.seek(size - skip, 1)
    except (OSError, ValueError):
        return 0
    for track in box.split(b'trak')[1:]:
        k = track.find(b'stts')
        if b'vide' in track[:k] and k >= 0:                 # a list of (how many pictures, how long each one is shown)
            n = int.from_bytes(track[k + 8:k + 12], 'big')
            return sum(int.from_bytes(track[k + 12 + 8 * e:k + 16 + 8 * e], 'big') for e in range(n))
    return 0


def silent(path):
    """True if there is no sound at all in it. A quiet moment of a game is still far above this."""
    _, err = run(['-i', path, '-vn', '-af', 'volumedetect', '-f', 'null', '-'], 120)
    m = re.search(r'max_volume: (-?[\d.]+|-?inf) dB', err)
    return not m or float(m[1]) < -80


def small_picture(path):
    """True if the game only fills part of the frame, None when the video cannot be read to the end. The engine leaves the rest exactly black when its window is smaller than
    the recording, while even a dark scene has some light in it at some moment, also when health and ammo are left out."""
    w, h = 64, 36
    with tempfile.TemporaryDirectory() as d:
        out = os.path.join(d, 'g.raw')
        code, _ = run(['-y', '-i', path, '-an', '-vf', 'fps=6,scale=%d:%d:flags=area,format=gray' % (w, h), '-f', 'rawvideo', out], 120)
        try:
            with open(out, 'rb') as f:
                b = f.read()
        except OSError:
            return None
    n = len(b) // (w * h)
    if code or not n:
        return None
    # brightest value each point ever reaches, then: is a whole side of the picture empty while the rest is not?
    top = [max(b[i::w * h]) for i in range(w * h)]
    low = min(top)
    empty = lambda pts: sum(top[i] <= low + 3 for i in pts) >= 0.97 * len(pts)
    rows, cols = range(h), range(w)
    sides = [[y * w + x for y in range(1, h // 3) for x in cols], [y * w + x for y in rows for x in range(2 * w // 3 + 1, w)]]
    return max(top) > low + 40 and low <= 20 and all(empty(s) for s in sides)


def whole(path):
    """Plays the whole file without showing it. True when every picture and all sound can be read."""
    p = probe(path)
    code, err = run(['-v', 'error', '-stats', '-xerror', '-i', path, '-f', 'null', '-'], 1800) if p else (1, '')
    return not code and played(err) > 0.95 * p['seconds'] - 0.2           # some versions stop at a broken picture and still report success


def played(err):
    """How many seconds ffmpeg says it went through."""
    t = re.findall(r'time=(\d+):(\d+):(\d+(?:\.\d+)?)', err)
    return int(t[-1][0]) * 3600 + int(t[-1][1]) * 60 + float(t[-1][2]) if t else 0.0


def check(path, want_seconds=None, still_ok=False):
    """List of problems with a recording (empty = good)."""
    p = probe(path)
    if not p:
        return ['the video file could not be read']
    bad = []
    if want_seconds and abs(p['seconds'] - want_seconds) > max(0.4, 0.06 * want_seconds):
        bad.append('it is %.1f s long but should be %.1f s' % (p['seconds'], want_seconds))
    code, err = run(['-i', path, '-an', '-vf', 'scale=320:-2,blackdetect=d=0.5:pix_th=0.08:pic_th=0.995,freezedetect=n=0.0005:d=1.5',
                  '-f', 'null', '-'], 300)
    if code or played(err) < 0.9 * p['seconds'] - 0.2:                        # not looked at is not the same as good
        return bad + ['it could not be played to the end']
    black = sum(float(x) for x in re.findall(r'black_duration:([\d.]+)', err))
    if black > 0.4 * p['seconds']:
        bad.append('it is black for %.1f s' % black)
    frozen = sum(float(x) for x in re.findall(r'freeze_duration: ([\d.]+)', err))
    if 'freeze_start' in err and 'freeze_end' not in err:
        s = float(re.findall(r'freeze_start: ([\d.]+)', err)[-1])
        frozen += p['seconds'] - s
    if frozen > 0.5 * p['seconds'] and not still_ok:
        bad.append('the picture does not move for %.1f s' % frozen)
    small = small_picture(path) if not bad else False
    if small is None:
        bad.append('it could not be played to the end')
    elif small:
        bad.append('the picture does not fill the frame')
    return bad
