"""Makes the zip that people download:  python build.py --launcher "QL Clip Studio.exe"
Only looks at everything:              python build.py --check

Only what is named in build_files.json gets in. It stops when a file is there that is not on that list, when one of the list is missing, when a program or an archive has other bytes than it
says there, and when a name or a text looks like something that must never be given to anybody. A new file has to be put on the list by hand, which somebody then sees in the pull request.
The launcher has to be a Windows program and exactly the one whose SHA-256 is there, too. The finished zip is looked at once more, with every archive inside it."""
import argparse
import hashlib
import io
import json
import os
import re
import struct
import subprocess
import sys
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
PLACES, LAUNCHER = ('app', 'native', 'launcher'), 'QL Clip Studio.exe'
STEAM = 0x0110000100000000                                  # the Steam ID of account 0. An ordinary account has this plus its number, which has 32 bits
NEVER = re.compile(r'\.(dm_\d+|bsp|pk3|jsonl|mp4|avi|mkv|csv|log|mp3|wav|ogg|flac|db|sqlite|env|pem|key|pdb)$', re.I)
PRIVATE = {'a folder of somebody': re.compile(rb'(?i)[a-z]:[\\/]{1,2}users[\\/]{1,2}(?!public\b)[a-z0-9]|/home/[a-z0-9]|/Users/[a-z0-9]'),
           'a key': re.compile(rb'-----BEGIN [A-Z ]*PRIVATE KEY-----(\\[rn]|\s)*(M[A-Z]|b3Bl)[A-Za-z0-9+/=]{30}|\bgh[pousr]_[A-Za-z0-9]{30}|github_pat_\w{20}|discord(app)?\.com/api/webhooks/\d')}


def steam_ids(raw):
    """Every number in it that can be the Steam ID of somebody."""
    return [x for x in map(int, re.findall(rb'(?<!\d)7656\d{13}(?!\d)', raw)) if 0 <= x - STEAM < 1 << 32]


def look(name, raw, deep=0):
    """What must not be in this file, in its name with all folders, or in an archive inside it."""
    if NEVER.search(name):
        return ['%s: such a file must never be in here' % name]
    called = name.encode('utf-8', 'surrogateescape')
    wrong = ['%s: %s is in it' % (name, what) for what, x in PRIVATE.items() if x.search(raw) or x.search(raw.replace(b'\0', b''))]
    wrong += ['%s: %s is in its name' % (name, what) for what, x in PRIVATE.items() if x.search(called)]
    if steam_ids(raw) or steam_ids(raw.replace(b'\0', b'')):
        wrong.append('%s: a Steam ID is in it' % name)
    if steam_ids(called):
        wrong.append('%s: a Steam ID is in its name' % name)
    if raw[:2] == b'PK':
        if deep > 2:
            return wrong + ['%s: too many archives in one another' % name]
        try:
            with zipfile.ZipFile(io.BytesIO(raw)) as z:
                for i in z.infolist():
                    wrong += look(name + '/' + i.filename, b'' if i.is_dir() else z.read(i), deep + 1)
        except (zipfile.BadZipFile, RuntimeError, NotImplementedError) as ex:
            wrong.append('%s: cannot be opened (%s)' % (name, ex))
    return wrong


def no_program(raw):
    """Why this is no 64-bit Windows program, or ''."""
    if len(raw) < 64 or raw[:2] != b'MZ':
        return 'not a Windows program'
    at = struct.unpack_from('<I', raw, 60)[0]
    if raw[at:at + 4] != b'PE\0\0' or len(raw) < at + 26:
        return 'not a Windows program'
    machine, kind, magic = struct.unpack_from('<H', raw, at + 4)[0], struct.unpack_from('<H', raw, at + 22)[0], struct.unpack_from('<H', raw, at + 24)[0]
    return '' if machine == 0x8664 and magic == 0x20b and kind & 2 and not kind & 0x2000 else 'not a 64-bit Windows program that can be started'


def launcher(path, here=HERE):
    """(what is in the launcher, what is wrong with it)."""
    with open(os.path.join(here, 'build_files.json'), encoding='utf-8') as f:
        sha = json.load(f).get(LAUNCHER)
    try:
        with open(path, 'rb') as f:
            raw = f.read()
    except OSError as ex:
        return b'', ['%s: cannot be read (%s)' % (LAUNCHER, ex.strerror)]
    why = no_program(raw) or (not sha and 'build_files.json does not name its SHA-256') or (hashlib.sha256(raw).hexdigest() != sha and 'not the bytes that build_files.json names')
    return raw, ['%s: %s' % (LAUNCHER, why)] if why else look(LAUNCHER, raw)


def tracked(here=HERE):
    """Every file that git knows, wherever it is, also in a folder that is left out otherwise. Nothing when this is no repository or there is no git."""
    if not os.path.exists(os.path.join(here, '.git')):
        return []
    try:
        out = subprocess.run(['git', '-C', here, 'ls-files', '-z'], capture_output=True, check=True).stdout
    except (OSError, subprocess.CalledProcessError) as ex:
        raise SystemExit('git could not say which files belong to this repository: %s' % ex)
    return [os.fsdecode(x) for x in out.split(b'\0') if x]


def around(here=HERE):
    """What must not be in the rest of the repository, which is not in the zip but can be read by everybody."""
    wrong, seen = [x for x in links(here) if x.split('/')[0] not in PLACES], set()
    for d, sub, names in os.walk(here):
        sub[:] = [x for x in sub if x not in ('.git', 'dist', '__pycache__') and (d != here or x not in PLACES) and not os.path.islink(os.path.join(d, x))]
        for n in sorted(names):
            seen.add(os.path.relpath(os.path.join(d, n), here).replace(os.sep, '/'))
    here_too = {k for k in tracked(here) if os.path.lexists(os.path.join(here, k))}
    for k in sorted(seen | {k for k in here_too if k.split('/')[0] not in PLACES or '__pycache__' in k.split('/')}):
        p = os.path.join(here, *k.split('/'))
        if os.path.islink(p):
            continue
        if os.path.isdir(p):
            wrong.append('%s: another repository, which cannot be looked into' % k)
            continue
        with open(p, 'rb') as f:
            wrong += look(k, f.read())
    return wrong


def links(here=HERE):
    """Every symbolic link in the repository, as a file, as a folder or pointing nowhere, and every one git knows. None may be in it: a link can point anywhere on the PC of whoever builds,
    and nothing here needs one."""
    out = set()
    for d, sub, names in os.walk(here):
        sub[:] = [x for x in sub if x != '.git' or d != here]
        for n in sub + names:
            if os.path.islink(os.path.join(d, n)):
                out.add(os.path.relpath(os.path.join(d, n), here).replace(os.sep, '/'))
    if os.path.exists(os.path.join(here, '.git')):
        try:
            text = subprocess.run(['git', '-C', here, 'ls-files', '-s', '-z'], capture_output=True, check=True).stdout
        except (OSError, subprocess.CalledProcessError) as ex:
            raise SystemExit('git could not say which files belong to this repository: %s' % ex)
        out |= {os.fsdecode(x.split(b'\t', 1)[1]) for x in text.split(b'\0') if x.startswith(b'120000 ')}
    return ['%s: a symbolic link, and none may be in here' % k for k in sorted(out)]


def collect(here=HERE):
    """({file: what is in it}, what is wrong). build_files.json: {file: SHA-256 of a program or an archive, or null for a text}. The launcher is on it, but not in the repository."""
    with open(os.path.join(here, 'build_files.json'), encoding='utf-8') as f:
        listed = json.load(f)
    listed.pop(LAUNCHER, None)
    there, raw, wrong = set(), {}, []
    for place in PLACES:
        for d, sub, names in os.walk(os.path.join(here, place)):
            sub[:] = [x for x in sub if x != '__pycache__' and not os.path.islink(os.path.join(d, x))]
            there |= {os.path.relpath(os.path.join(d, n), here).replace(os.sep, '/') for n in names if not os.path.islink(os.path.join(d, n))}
    wrong += [x for x in links(here) if x.split('/')[0] in PLACES]
    wrong += ['%s: not in build_files.json' % k for k in sorted(there - set(listed))] + ['%s: missing' % k for k in sorted(set(listed) - there)]
    for k in sorted(there & set(listed)):
        with open(os.path.join(here, *k.split('/')), 'rb') as f:
            raw[k] = f.read()
        if listed[k] and hashlib.sha256(raw[k]).hexdigest() != listed[k]:
            wrong.append('%s: not the bytes that build_files.json names' % k)
        elif not listed[k] and b'\0' in raw[k]:
            wrong.append('%s: not a text, so build_files.json has to name its SHA-256' % k)
        wrong += look(k, raw[k])
    return raw, wrong


def main():
    p = argparse.ArgumentParser()
    p.add_argument('--launcher', help='QL Clip Studio.exe, built from launcher/')
    p.add_argument('--check', action='store_true', help='only say whether everything is as it should be')
    a = p.parse_args()
    raw, wrong = collect()
    wrong += around()
    if a.launcher:
        start, bad = launcher(a.launcher)
        wrong += bad
    if wrong:
        sys.exit('Not as it should be, and no zip was made:\n' + '\n'.join(wrong))
    if a.check:
        return print('%d files for the zip and everything around them: as it should be' % len(raw))
    if not a.launcher:
        p.error('--launcher is missing')
    out = {k: v for k, v in raw.items() if k.startswith('app/')}
    out['app/files.json'] = json.dumps({k[4:]: hashlib.sha256(v).hexdigest() for k, v in out.items()}, indent=1).encode()
    out[LAUNCHER] = start
    for k, path in (('Read me.txt', os.path.join(HERE, 'Read me.txt')), ('LICENSE.txt', os.path.join(HERE, 'LICENSE'))):
        with open(path, 'rb') as f:
            out[k] = f.read()
    out.update({'app/analyzer/source/' + k[7:]: v for k, v in raw.items() if k.startswith('native/')})      # the GPL wants the source beside the programs
    version = re.search(rb"^VERSION = '([\d.]+)", raw['app/studio.py'], re.M)[1].decode()
    os.makedirs(os.path.join(HERE, 'dist'), exist_ok=True)
    path = os.path.join(HERE, 'dist', 'QL_Clip_Studio_%s.zip' % version)
    whole = io.BytesIO()
    with zipfile.ZipFile(whole, 'w', zipfile.ZIP_DEFLATED) as z:
        for k in sorted(out):
            z.writestr('QL Clip Studio/' + k, out[k])
    wrong = look(os.path.basename(path), whole.getvalue())
    if wrong:
        sys.exit('Not as it should be, and no zip was made:\n' + '\n'.join(wrong))
    with open(path, 'wb') as f:
        f.write(whole.getvalue())
    print(path, hashlib.sha256(whole.getvalue()).hexdigest())


if __name__ == '__main__':
    main()
