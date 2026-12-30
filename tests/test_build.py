"""What gets into the zip, and what stops it."""
import json
import os
import shutil
import struct
import sys
import tempfile
import unittest
import zipfile

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)
import build  # noqa: E402


def program(machine=0x8664, kind=0x22, magic=0x20b):
    """The beginning of a Windows program, and nothing more."""
    return b'MZ' + b'\0' * 58 + struct.pack('<I', 64) + b'PE\0\0' + struct.pack('<HHIIIHH', machine, 1, 0, 0, 0, 240, kind) + struct.pack('<H', magic) + b'\0' * 300


class Build(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.d, True)
        for k in build.PLACES:
            os.mkdir(os.path.join(self.d, k))
        self.listed = {}
        self.put('app/a.py', b'print(1)\n')

    def put(self, name, raw, listed=True, sha=None):
        with open(os.path.join(self.d, name), 'wb') as f:
            f.write(raw)
        if listed:
            self.listed[name] = sha

    def wrong(self):
        with open(os.path.join(self.d, 'build_files.json'), 'w', encoding='utf-8') as f:
            json.dump(self.listed, f)
        return ' | '.join(build.collect(self.d)[1])

    def test_this_repository(self):
        self.assertEqual(build.collect()[1] + build.around(), [])
        with open(os.path.join(HERE, 'build_files.json'), encoding='utf-8') as f:
            self.assertRegex(json.load(f)[build.LAUNCHER], '^[0-9a-f]{64}$')

    def test_only_what_is_on_the_list(self):
        self.assertEqual(self.wrong(), '')
        self.put('app/notes.txt', b'x', False)
        self.listed['app/gone.py'] = None
        self.assertEqual(self.wrong(), 'app/notes.txt: not in build_files.json | app/gone.py: missing')

    def test_other_bytes(self):
        self.put('app/tool.exe', b'MZ\0', sha='0' * 64)
        self.assertIn('not the bytes', self.wrong())
        self.put('app/tool.exe', b'MZ\0')
        self.assertIn('has to name its SHA-256', self.wrong())

    def test_private_things(self):
        steam = str(build.STEAM + 12345).encode()
        for raw, says in ((b'x = ' + steam, 'a Steam ID'), (b'C:\\' + b'Users\\someone\\x', 'a folder of somebody'), (b'/ho' + b'me/someone/x', 'a folder of somebody'), (b'-----BEGIN ' + b'PRIVATE KEY-----\n' + b'MI' + b'A' * 64, 'a key')):
            with self.subTest(says):
                self.put('app/a.py', raw)
                self.assertIn(says, self.wrong())
        self.put('app/a.py', b'')
        self.put('app/x.dm_91', b'')
        self.assertIn('must never be in here', self.wrong())

    def test_every_steam_id_there_can_be(self):
        """Made-up numbers: account 0, the last one there can be, the first that begins with 765612, and what is beside them."""
        first, last = build.STEAM, build.STEAM + (1 << 32) - 1
        for x, there in ((first, True), (first - 1, False), (last, True), (last + 1, False), (7656120 * 10 ** 10, True), (7656120 * 10 ** 10 - 1, True), (7656119 * 10 ** 10 + 1, False)):
            for raw in (b'x%dx' % x, ('id=%d;' % x).encode('utf-16-le')):
                with self.subTest(x):
                    self.assertEqual(bool(build.look('a', raw)), there)
        self.assertEqual(build.look('a', b'1%d %d1' % (first, first)), [])

    def test_private_things_in_a_name(self):
        """From a review: a file whose name alone had a Steam ID in it went through. In the name, in a folder, in an archive, and in an archive in an archive."""
        import io
        steam = str(build.STEAM + 77)
        key = 'gh' + 'p_' + 'a' * 36
        for name in (steam + '.txt', 'x_%s_y.py' % steam, steam + '/a.txt', 'a/%s/b/c.txt' % steam):
            self.assertEqual(build.look(name, b'nothing'), ['%s: a Steam ID is in its name' % name])
        for name in ('C:/' + 'Users/someone/a.txt', 'x/ho' + 'me/someone/a.txt', key + '.txt'):
            self.assertIn('is in its name', ' '.join(build.look(name, b'')))
        for name in ('1%s.txt' % steam, '%d.txt' % (build.STEAM - 1), 'a/b.txt'):
            self.assertEqual(build.look(name, b''), [])

        def zipped(*names, inside=None):
            b = io.BytesIO()
            with zipfile.ZipFile(b, 'w') as z:
                for n in names:
                    z.writestr(n, inside or '')
            return b.getvalue()
        for raw in (zipped('a/%s.txt' % steam), zipped(steam + '/'), zipped('in.zip', inside=zipped('%s.txt' % steam))):
            self.assertIn('a Steam ID is in its name', ' '.join(build.look('s.zip', raw)))
        self.put('app/%s.py' % steam, b'')
        self.assertIn('app/%s.py: a Steam ID is in its name' % steam, self.wrong())
        os.remove(os.path.join(self.d, 'app', steam + '.py'))

    def test_every_file_git_knows(self):
        """Also one in a folder that is left out otherwise, and only when git knows it."""
        import subprocess
        git = lambda *a: subprocess.run(['git', '-C', self.d, *a], check=True, capture_output=True)
        try:
            git('init', '-q')
        except (OSError, subprocess.CalledProcessError):
            self.skipTest('no git')
        for d in ('dist', '__pycache__', 'app/__pycache__'):
            os.makedirs(os.path.join(self.d, d))
            self.put(d + '/x.txt', b'%d' % (build.STEAM + 1), False)
        self.assertEqual(build.around(self.d), [])
        git('add', '-f', 'dist/x.txt', '__pycache__/x.txt', 'app/__pycache__/x.txt')
        self.assertEqual(build.around(self.d), ['%s/x.txt: a Steam ID is in it' % d for d in ('__pycache__', 'app/__pycache__', 'dist')])

    def test_no_symbolic_links(self):
        """From the review of build 39: a folder that was a link in app/ went through both checks. A link to a folder, to a file, to nowhere, to a private folder, inside and outside app/."""
        made = []
        for name, to in (('app/elsewhere', os.path.join(self.d, 'native')), ('app/one.py', os.path.join(self.d, 'app', 'a.py')), ('app/nowhere.py', os.path.join(self.d, 'gone')),
                         ('native/home', '/ho' + 'me/someone'), ('docs/x', os.path.join(self.d, 'app'))):
            os.makedirs(os.path.dirname(os.path.join(self.d, name)), exist_ok=True)
            try:
                os.symlink(to, os.path.join(self.d, name), target_is_directory=os.path.isdir(to))
            except (OSError, NotImplementedError):
                self.skipTest('this PC makes no links')
            made.append(name)
        self.assertEqual(self.wrong().count('a symbolic link'), 4)
        self.assertEqual(build.around(self.d), ['docs/x: a symbolic link, and none may be in here'])
        self.assertEqual(sorted(x.split(':')[0] for x in build.links(self.d)), sorted(made))
        for name in made:
            os.remove(os.path.join(self.d, name)) if not os.path.isdir(os.path.join(self.d, name)) or os.path.islink(os.path.join(self.d, name)) else None
        self.assertNotIn('symbolic', self.wrong() + ' '.join(build.around(self.d)))

    def test_a_link_that_git_knows(self):
        """Also one that is only in what git has, as when it was checked out without links."""
        import subprocess
        git = lambda *a: subprocess.run(['git', '-C', self.d, *a], check=True, capture_output=True, input=b'app/a.py')
        try:
            git('init', '-q')
            blob = git('hash-object', '-w', '--stdin').stdout.decode().strip()
            git('update-index', '--add', '--cacheinfo', '120000,%s,app/link' % blob)
        except (OSError, subprocess.CalledProcessError):
            self.skipTest('no git')
        self.assertIn('app/link: a symbolic link', self.wrong())

    def test_the_rest_of_the_repository(self):
        self.assertEqual(build.around(self.d), [])
        os.mkdir(os.path.join(self.d, 'docs'))
        self.put('docs/x.txt', b'%d' % (build.STEAM + 1), False)
        self.assertEqual(build.around(self.d), ['docs/x.txt: a Steam ID is in it'])

    def test_launcher(self):
        """From a review: a text file with the name of the launcher went into the zip."""
        import hashlib
        p, good = os.path.join(self.d, 'x.exe'), program()

        def wrong(raw, sha=None):
            with open(p, 'wb') as f:
                f.write(raw)
            with open(os.path.join(self.d, 'build_files.json'), 'w', encoding='utf-8') as f:
                json.dump({build.LAUNCHER: sha} if sha else {}, f)
            return ' '.join(build.launcher(p, self.d)[1])
        self.assertEqual(wrong(good, hashlib.sha256(good).hexdigest()), '')
        for raw in (b'just a text', b'', b'MZ', b'MZ' + b'x' * 200, good[:70], good.replace(b'PE', b'XX')):
            self.assertIn('not a Windows program', wrong(raw, hashlib.sha256(raw).hexdigest()))
        for raw in (program(0x14c), program(kind=0x2022), program(kind=0x20), program(magic=0x10b)):      # 32 bits, a DLL, cannot be started, 32 bits
            self.assertIn('not a 64-bit Windows program', wrong(raw, hashlib.sha256(raw).hexdigest()))
        self.assertIn('does not name its SHA-256', wrong(good))
        self.assertIn('not the bytes', wrong(good + b'1', hashlib.sha256(good).hexdigest()))
        private = good + b'%d' % (build.STEAM + 5)
        self.assertIn('a Steam ID', wrong(private, hashlib.sha256(private).hexdigest()))
        self.assertIn('cannot be read', ' '.join(build.launcher(os.path.join(self.d, 'none.exe'), self.d)[1]))

    def test_no_zip_with_another_launcher(self):
        import subprocess
        with open(os.path.join(self.d, 'x.exe'), 'w') as f:
            f.write('just a text')
        p = subprocess.run([sys.executable, '-B', os.path.join(HERE, 'build.py'), '--launcher', os.path.join(self.d, 'x.exe')], capture_output=True, text=True)
        self.assertNotEqual(p.returncode, 0)
        self.assertIn('not a Windows program', p.stderr)

    def test_inside_an_archive(self):
        import hashlib
        p = os.path.join(self.d, 'app', 's.zip')
        with zipfile.ZipFile(p, 'w') as z:
            z.writestr('a/b.txt', 'C:/' + 'Users/someone')
            z.writestr('a/game.pk3', '')
        with open(p, 'rb') as f:
            self.listed['app/s.zip'] = hashlib.sha256(f.read()).hexdigest()
        w = self.wrong()
        self.assertIn('app/s.zip/a/b.txt: a folder of somebody', w)
        self.assertIn('app/s.zip/a/game.pk3: such a file', w)


if __name__ == '__main__':
    unittest.main()
