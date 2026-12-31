"""Tests of the checks on made-up input only. They need Python and numpy, no demos, no maps and no names, so anybody can run them:

    python tests/test_checks.py

Most of them are the counterexamples of independent reviews."""
import itertools
import math
import os
import shutil
import struct
import subprocess
import sys
import tempfile
import types
import unittest
import unittest.mock

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
for p in (os.path.join(HERE, '..', 'app'), os.path.join(HERE, '..', 'clip_studio'), os.path.join(HERE, '..')):
    if os.path.isfile(os.path.join(p, 'detect.py')):
        sys.path.insert(0, p)
        break
import blind as blind_check
import detect
import integrity
import moments
import reader
import stats
import triggers

CA = ('x', 'Clan Arena')


def scene(n=801, **k):
    q = np.tile([800.0, 0.0, 0.0], (n, 1))
    s = types.SimpleNamespace(n=n, t=np.arange(n) * 25, pos={1: q * 0, 2: q}, foe=lambda a, b: np.ones(n, bool), same=lambda e, a, b: True)
    s.__dict__.update(k)
    return s


def blind(s, look, i=403, yaw=0.0):
    return integrity.blind(s, types.SimpleNamespace(c=1), (np.full(s.n, yaw), np.zeros(s.n), np.zeros((s.n, 3))), [(i, 'RL')], look)


def person(gametype='Clan Arena', **counts):
    return detect.review([dict(sha1='a', slug='a', bots=False, map='x', gametype=gametype, counts=[('p', counts)])])


class Blind(unittest.TestCase):
    """Shots with nobody in sight."""
    def moving(self):
        s = scene()
        s.pos[2] = s.pos[2].copy()
        s.pos[2][:, 1] = 700 * np.sin(np.arange(s.n) / 37)          # never long at one spot, so the same enemy is elsewhere seconds earlier and later
        s.pos[2][380:421, 1] = 0
        return s

    def test_seen_at_the_very_moment_of_the_shot_is_not_blind(self):
        for i in (400, 401, 402, 403):
            self.assertEqual(len(blind(self.moving(), lambda e, j: False, i)), 1)
            self.assertEqual(blind(self.moving(), lambda e, j: j == i, i), [])

    def test_seen_just_before_is_not_blind(self):
        for back in (1, 2, 3, 4, 8, 12, 24):
            self.assertEqual(blind(self.moving(), lambda e, j: j == 403 - back), [], back)

    def test_an_unknown_past_is_not_hidden(self):
        s = self.moving()
        s.pos[2][400] = np.nan
        self.assertEqual(blind(s, lambda e, j: False), [])

    def test_only_within_one_life(self):
        s = self.moving()
        s.same = lambda e, a, b: b - a < 100                          # they respawned in between
        self.assertEqual(blind(s, lambda e, j: False), [])

    def test_one_who_cannot_be_compared_counts_neither_way(self):
        s = self.moving()
        s.pos[3] = np.tile([800.0, 0.0, 0.0], (s.n, 1))                 # right in front, behind a wall, but only for a second
        s.pos[2][380:421, 1] = 300.0
        s.same = lambda e, a, b: e == 2 or b - a < 41
        x, = blind(s, lambda e, j: False)
        self.assertEqual((x[2], x[4]), (False, -1))

    def test_several_hidden_enemies_are_one_question(self):
        """Two teammates who take turns at one spot: somebody is always there, so somebody being there now says nothing. One by one it would look like half as often."""
        n = 801
        a, b = (np.tile([800.0, 900.0, 0.0], (n, 1)) for _ in '12')
        s = scene(pos={1: a * 0, 2: a, 3: b})
        for k, o in enumerate(integrity.ELSEWHEN):
            (a if k % 2 else b)[403 + o, 1] = 0
        a[403, 1] = b[403, 1] = 0
        self.assertEqual(blind(s, lambda e, j: False)[0][2:4], (True, 1.0))
        a[:, 1] = b[:, 1] = 900                                         # and together at the same moments: half of them, not three quarters
        for o in (*integrity.ELSEWHEN[::2], 0):
            a[403 + o, 1] = b[403 + o, 1] = 0
        self.assertEqual(blind(s, lambda e, j: False)[0][2:4], (True, .5))

    def test_unknown_sight_is_not_hidden(self):
        self.assertEqual(blind(self.moving(), lambda e, j: None), [])
        self.assertEqual(blind(self.moving(), lambda e, j: None if j == 403 else False), [])

    def test_the_shooter_has_to_be_the_same_too(self):
        s = self.moving()
        s.same = lambda e, a, b: e != 1
        self.assertEqual(blind(s, lambda e, j: False), [])

    def test_no_match_carries_it_alone(self):
        rows = [dict(group=CA, blind=[k, 40, e]) for k, e in ((6, .7), (4, .3), (12, 6.4))]
        self.assertGreater(detect.blind_look(rows)['p'] * detect.TRIES, .01)
        for order in itertools.permutations(rows):
            self.assertAlmostEqual(detect.blind_look(list(order))['p'], detect.blind_look(rows)['p'], places=12)


class Rails(unittest.TestCase):
    def test_one_far_hit_names_nobody(self):
        for hits in (1, 40, 1000):
            self.assertEqual(person(zaps=[0, 0, 0, 0, 1, hits, 1]), {})
        self.assertTrue(person(zaps=[0, 0, 0, 0, 2, 40, 2]))

    M = types.SimpleNamespace(CENTER_Z=4.0, HALF_W=15.0, HALF_H=28.0, angdiff_=lambda a, b: (a - b + 180) % 360 - 180)

    def demo(self, i=50, n=100, up=None, dead=(), ping=None, late=None, q=None, steps=25, start=None, end=(1000.0, 0.0, 0.0), **k):
        """A rail along x at snapshot i. up: did the hit counter go up; dead: whom the server says it killed; late: how old the shooter's last command was."""
        t = np.arange(n) * steps
        pov = dict(t=t, client=np.full(n, 1 if up is not None or late is not None else 9), pers1=np.zeros(n), viewheight=np.full(n, 26))
        if up:
            pov['pers1'][i:] = 1
        if late is not None:
            pov['cmdTime'] = t - late
        self.start, self.end = np.array(start or [14.0, -4.0, -1.0]), np.array(end)
        d = types.SimpleNamespace(pov=pov, rails=[dict(t=int(t[i]), shooter=1, start=self.start, end=self.end)], obits=[dict(t=int(t[i]), attacker=1, target=e, mod='railgun') for e in dead], steam_at=lambda c, x: 'a')
        q = np.tile([500.0, 0.0, 0.0], (n, 1)) if q is None else q
        s = types.SimpleNamespace(**dict(dict(d=d, n=n, t=t, pos={1: q * 0, 2: q}, foe=lambda a, b: np.ones(n, bool), same=lambda e, a, b: True), **k))
        s.proof = triggers.Proof(d)
        s.proof.pings = {'a': (ping,)} if ping else {}
        return s

    def hit(self, s, i=50):
        """Whom, or -1 for nobody, or why nobody is named."""
        x = triggers.struck(s, i, 1, np.zeros(3), self.end)
        return x.enemy if x.enemy is not None else -1 if x.by == 'missed' else x.by

    def test_the_line_belongs_to_the_same_life(self):
        s = self.demo()
        self.assertEqual(self.hit(s), 2)
        s.same = lambda e, a, b: a >= 49                                # somebody else has the slot since a moment ago
        s.pos[2][49:, 1] = 400.0
        self.assertEqual(self.hit(s), -1)

    def test_the_server_counts(self):
        """The hit counter of the player whom the demo shows is right, whatever the line looks like."""
        near = np.tile([500.0, 18.0, 0.0], (100, 1))
        hit = triggers.struck(self.demo(up=True), 50, 1, np.zeros(3), np.array([1000.0, 0, 0]))
        self.assertEqual((hit.by, hit.sure, hit.proven, hit.hit), ('counted', False, True, True))      # the counter says that it hit, not whom
        hit = triggers.struck(self.demo(up=False), 50, 1, np.zeros(3), np.array([1000.0, 0, 0]))
        self.assertEqual((hit.by, hit.sure, hit.proven, hit.hit), ('missed', False, True, False))
        self.assertEqual([self.hit(self.demo(up=x)) for x in (True, False)], [2, -1])
        self.assertEqual([self.hit(self.demo(up=x, q=near.copy())) for x in (True, False)], [2, -1])
        self.assertEqual(self.hit(self.demo(q=near.copy())), -1)        # 3 units beside, and nothing proves it
        self.assertEqual(self.hit(self.demo(up=True, q=near + (0, 30, 0))), 'counted')      # a hit, but on whom?
        self.assertEqual(self.hit(self.demo(up=True, q=near + (0, 60, 0))), 'unknown')      # nobody was anywhere near: something else of theirs hit in the same picture

    def two(self, **k):
        """Two enemies in one line, the second a little further back."""
        s = self.demo(**k)
        s.pos[3] = s.pos[2] + (100.0, 4.0, 0.0)
        return s

    def test_nobody_is_named_in_place_of_somebody_else(self):
        """The server says that 3 was killed, and only 2 can be found near the line."""
        self.assertEqual(self.hit(self.demo(dead=(3,))), 'killed')
        self.assertEqual([self.hit(self.two(dead=x)) for x in ((2,), (3,))], [2, 3])
        s = self.two(dead=(3,))
        s.pos[3][:] = np.nan
        self.assertEqual(self.hit(s), 'killed')
        self.assertFalse(triggers.struck(s, 50, 1, np.zeros(3), self.end).sure)

    def test_two_in_one_line(self):
        """The counter says that somebody was hit, not whom. With two in the line nobody is named, and the line alone names nobody either."""
        self.assertEqual([self.hit(self.two(up=x)) for x in (True, False, None)], ['counted', -1, 'line'])
        s = self.two(up=True)
        s.pos[3] += (0, 60.0, 0)
        self.assertEqual(self.hit(s), 2)

    def test_the_line_alone_is_no_proof(self):
        x = triggers.struck(self.demo(), 50, 1, np.zeros(3), np.array([1000.0, 0, 0]))
        self.assertEqual((x.enemy, x.by, x.sure, x.proven, x.hit), (2, 'line', False, False, True))

    def test_what_does_not_fit_together_is_unknown(self):
        self.assertEqual(self.hit(self.demo(up=False, dead=(2,))), 'unknown')      # killed somebody and hit nobody
        for k, x in (('end', [1000.0, 300.0, 0.0]), ('start', [14.0, -90.0, -1.0])):
            s = self.again(up=True, **{k: np.array(x)})
            self.assertEqual(self.hit(s), 'unknown', k)                # two different rails in one picture: the counter went up once
        self.assertEqual(self.hit(self.again(up=True)), 2)             # the same one twice is one

    def again(self, up=None, **k):
        """The same rail twice, the second time with something else about it."""
        s = self.demo(up=up)
        s.d.rails.append(dict(s.d.rails[0], **k))
        del s.d.rails_once
        s.proof = triggers.Proof(s.d)
        return s

    def test_a_counter_that_says_nothing(self):
        """a new count, a number that is none, a hole, and a view that only just came to this player. All that is not the same as no counter at all."""
        def broken(change):
            s = self.demo(up=True)
            change(s.d.pov)
            return s.proof.counted(50, 1), self.hit(s)

        def set_(k, i, x):
            def f(p):
                p[k] = p[k].astype(float) if k != 'client' else p[k]
                p[k][i] = x
            return f
        for name, f in dict(new=set_('pers1', slice(0, 50), 7), none=set_('pers1', 50, np.nan), before=set_('pers1', 49, np.nan), hole=set_('t', slice(0, 50), -500), other=set_('client', slice(0, 50), 3)).items():
            self.assertEqual(broken(f), (triggers.BROKEN, 'unknown'), name)
        self.assertIsNone(self.demo().proof.counted(50, 1))
        s = self.demo(up=True, dead=(2,))
        s.d.pov['pers1'][:50] = 7
        self.assertEqual(self.hit(s), 2)                                # but the kill message still says whom

    def test_somebody_who_is_gone_may_have_been_hit(self):
        """two in the line, and one of them is gone in the picture of the shot, not killed by it. The counter does not say that it was the other."""
        s = self.two(up=True)
        s.pos[3][50:] = np.nan
        self.assertEqual(self.hit(s), 'counted')
        s = self.two()
        s.pos[3][50:] = np.nan
        self.assertEqual(self.hit(s), 'line')
        s = self.two(up=True)
        s.pos[3][30:] = np.nan                                          # long gone
        self.assertEqual(self.hit(s), 2)

    def test_one_shot_that_kills_two(self):
        x = triggers.struck(self.two(dead=(2, 3), up=True), 50, 1, np.zeros(3), self.end)
        self.assertEqual((x.enemy, x.by, x.hit, x.sure), (None, 'killed', True, False))

    def test_height_where_they_were_aimed_at(self):
        """they run along a sloped line, so it is 4 units lower where they were 100 ms earlier."""
        q = np.zeros((100, 3))
        q[:, 0] = 500 + (np.arange(100) - 50) * 10
        s = self.demo(q=q)
        s.seg = lambda e: np.zeros(100, int)
        z = lambda *ms, low=None: integrity.height(s, 2, 50, (0, 0, -50.0), (1000, 0, 50.0), [triggers.then(s, 2, 50, x) for x in ms], low)
        self.assertAlmostEqual(z(100, 100, 100), -4.0)
        self.assertAlmostEqual(z(100, 110, 90), -4.0)
        self.assertIsNone(z(100, 115, 85))                              # 1.2 units between the earliest and the latest: not sure enough
        self.assertIsNone(z(100, 100, 100, low=lambda e, i: 32 if i != 47 else 16))
        self.assertIsNone(z(100, 100, 100, low=lambda e, i: None))      # nobody knows whether they stood
        self.assertIsNone(z(9999, 100, 100))

    def test_by_the_clock(self):
        """Pictures 50 ms apart: 50 ms ago is one picture ago, not two."""
        q = np.zeros((100, 3))
        q[:, 0] = np.arange(100)
        s = self.demo(q=q, steps=50)
        self.assertEqual([float(triggers.then(s, 2, 50, ms)[0]) for ms in (0, 50, 75, 100)], [50, 49, 48.5, 48])
        s = self.demo(q=q, steps=23)
        self.assertAlmostEqual(float(triggers.then(s, 2, 50, 47)[0]), 50 - 47 / 23, places=6)
        s.t = s.t + (np.arange(100) >= 49) * 60                        # 83 ms without a picture
        self.assertIsNone(triggers.then(s, 2, 50, 47))
        self.assertIsNotNone(triggers.then(s, 2, 50, 23))
        s = self.demo(q=q.copy())
        s.pos[2][49] = np.nan
        self.assertIsNone(triggers.then(s, 2, 50, 30))                 # one of the two pictures is missing
        for steps in (25, 50, 23):
            s = self.demo(q=q.copy(), steps=steps)
            s.seg = lambda e: np.zeros(100, int)
            seen = integrity.Seen(s, 47)
            for i in (20, 50):
                self.assertAlmostEqual(float(seen.pos[2][i][0]), float(triggers.then(s, 2, i, 47)[0]), places=6)

    def test_people_are_round(self):
        """Along a diagonal a square body would reach out to 21 units."""
        w = np.array([1.0, 1.0, 0.0]) / 2 ** .5
        for beside, want in ((14, 2), (18, -1), (20, -1)):
            q = np.tile(300 * w + beside * np.array([w[1], -w[0], 0]), (100, 1))
            right = np.array([w[1], -w[0], 0])
            self.assertEqual(self.hit(self.demo(q=q, start=list(14 * w + 4 * right - (0, 0, 1)), end=tuple(900 * w))), want)

    def test_how_far_the_server_goes_back(self):
        """Somebody running across at 400 units a second is 40 units further after 100 ms, so only the right moment fits."""
        def ran(ms):
            q = np.tile([500.0, 0.0, 0.0], (100, 1))
            q[:, 1] = (np.arange(100) - 50) * 10 + ms * .4                # in the line exactly ms before the shot
            return q
        for ping, want in ((3, 40), (13, 50), (38, 75), (63, 100), (150, 100)):
            self.assertEqual(self.hit(self.demo(ping=ping, q=ran(want))), 2, ping)
            self.assertEqual(self.hit(self.demo(ping=ping, q=ran(want - 50))), -1, ping)
        self.assertEqual(self.hit(self.demo(late=30, up=None, q=ran(40))), -1)      # the counter did not move
        s = self.demo(late=60)
        self.assertEqual((s.proof.lag(1, 50), s.proof.steady(1, 50), triggers.late_by(None)), (70.0, 60.0, 47))

    def test_crouching(self):
        s = self.demo(q=np.tile([500.0, 0.0, -25.0], (100, 1)))
        self.assertEqual(self.hit(s), 'unknown')                         # over their head if they crouched, and nobody knows
        s.d.mv = {2: [(1200, 0, 15 | 24 << 8 | (32 + 32) << 16)]}
        self.assertEqual(self.hit(s), 2)
        s.proof.ups = {}
        s.d.mv = {2: [(0, 0, 15 | 24 << 8 | (16 + 32) << 16)]}
        s.d.mv = {2: [(1250, 0, 15 | 24 << 8 | (16 + 32) << 16)]}
        self.assertEqual((s.proof.top(2, 50), s.proof.top(2, 60)), (16.0, None))      # long ago says nothing
        s.d.mv = {2: [(1200, 0, 15 | 24 << 8 | (16 + 32) << 16)]}
        s.proof.ups = {}
        self.assertEqual(self.hit(s), -1)

    def test_whoever_just_turned_up_near_the_line_may_have_been_hit(self):
        """Nobody knows where they were when the shot counted, so it was neither a hit nor a miss. Far from the line it was a miss all the same."""
        q = np.tile([500.0, 0.0, 0.0], (100, 1))
        q[:50] = np.nan
        far = q + [0.0, 300.0, 0.0]
        self.assertEqual([self.hit(self.demo(q=x)) for x in (q, far)], ['unknown', -1])
        self.assertEqual(self.hit(self.demo(q=q, up=True)), 'counted')

    def test_a_shot_that_kills_is_a_hit(self):
        """Whoever is killed is gone in the very picture of the shot. A quarter of all rail hits kill, and 0.26.0 lost every one of them. But whoever is gone for another reason was
        not hit: 0.27.0 counted them too."""
        i, n = 50, 100
        q = np.tile([500.0, 0.0, 0.0], (n, 1))
        q[i:] = np.nan
        q[80:] = [0.0, 900.0, 0.0]                                      # back somewhere else later
        life = np.array([1] * i + [2] * 30 + [3] * 20)
        same = lambda e, a, b: e == 1 or bool(life[a] == life[b])
        self.assertEqual([self.hit(self.demo(q=q, same=same, dead=x)) for x in ((2,), (), (3,))], [2, 'unknown', 'killed'])
        s = self.demo(q=q, same=same, dead=(2,))
        self.assertIsNone(triggers.then(s, 2, 82, 1000))                # but not for somebody who came back
        s.seg = lambda e: life
        seen = integrity.Seen(s, 50)
        self.assertEqual(seen.pos[2][i + 1].tolist(), [500.0, 0.0, 0.0])      # a ping later the shooter still sees them
        self.assertFalse(np.isfinite(seen.pos[2][81]).any())


class FiredTheInstant(unittest.TestCase):
    """triggers.rails: was the crosshair on them already 50 and 75 ms before the shot?"""
    def rows(self, times, onto, twice=0, at=2000):
        """onto: how long before the shot the aim came over, in ms. times: when the demo has a picture."""
        t = np.array(sorted(x for x in times if 0 <= x <= 2500))
        n, i = len(t), int(np.searchsorted(t, at))
        self.assertEqual(t[i], at)

        class V:
            def __init__(s, d, c): pass
            def ok(s, j): return True
            def eye(s, j): return np.zeros(3)
            def angles(s, j): return (0.0 if t[j] >= at - onto else 30.0), 0.0
        M = types.SimpleNamespace(CENTER_Z=4.0, HALF_W=15.0, HALF_H=28.0, angdiff_=lambda a, b: (a - b + 180) % 360 - 180, PovView=V, EntView=V)
        d = types.SimpleNamespace(rails=[dict(t=at, shooter=1, start=np.array([14.0, -4.0, -1.0]), end=np.array([900.0, 0.0, 0.0])) for _ in range(1 + twice)], pov_index={int(x): j for j, x in enumerate(t)}, full_aim=lambda i, c: True, owner=lambda c, x: '1')
        q = np.tile([500.0, 0.0, -4.0], (n, 1))
        s = types.SimpleNamespace(d=d, n=n, t=t, pos={1: q * 0, 2: q}, foe=lambda a, b: np.ones(n, bool), same=lambda e, a, b: 0 <= a)
        s.proof = triggers.Proof(d)
        x = next(iter(triggers.rails(s, M).values()), dict(k=0, n=0))
        return x['k'], x['n']

    def test_the_same_shot_twice_is_one(self):
        """with one record twice this counted 2 of 2."""
        self.assertEqual([self.rows(range(0, 2501, 25), 20, twice=k) for k in (0, 1, 3)], [(1, 1)] * 3)

    def test_the_same_play_at_any_pace(self):
        """by the clock, and not two and three pictures back. At 50 ms a picture there is none 75 ms before, so nothing is said."""
        uneven = [0, 25]
        while uneven[-1] < 2500:
            uneven += [uneven[-1] + 22, uneven[-1] + 50]
        uneven = [x - (min(uneven, key=lambda y: abs(y - 2000)) - 2000) for x in uneven]
        for name, times in dict(slow=range(0, 2501, 25), dense=range(0, 2501, 2), five=range(0, 2501, 5), uneven=uneven).items():
            self.assertEqual([self.rows(times, onto) for onto in (20, 40, 120)], [(1, 1), (1, 1), (0, 1)], name)
        self.assertEqual([self.rows(range(0, 2501, 50), onto) for onto in (20, 120)], [(0, 0)] * 2)

    def test_a_record_that_is_sent_again(self):
        r = lambda t, **k: dict(dict(t=t, shooter=1, start=(0, 0, 0), end=(900, 0, 0)), **k)
        once = lambda *x: [(int(y['t']), bool(y.get('torn'))) for y in integrity.rails_of(types.SimpleNamespace(rails=list(x)))]
        self.assertEqual(once(r(100), r(100), r(125), r(1700)), [(100, False), (1700, False)])
        self.assertEqual(once(r(100), r(100, end=(900, 50, 0)), r(100)), [(100, True)])
        self.assertEqual(once(r(100), r(100, start=(0, 50, 0))), [(100, True)])
        self.assertEqual(once(r(100), r(100, shooter=2)), [(100, False)] * 2)


class NewPC(unittest.TestCase):
    def test_opens_without_the_parts_it_installs_itself(self):
        """0.28 did not open on a PC that never had it: it wanted numpy, Pillow and ffmpeg before it could offer to get them. -S leaves out everything that was installed into this Python."""
        app = os.path.dirname(os.path.abspath(detect.__file__))
        ask = "import sys; sys.path.insert(0, sys.argv[1]); import studio, importlib.util as u; print([m for m in ('numpy', 'PIL', 'imageio_ffmpeg') if u.find_spec(m)], sorted(studio.missing_parts()), studio.VERSION)"
        with tempfile.TemporaryDirectory() as d:
            p = subprocess.run([sys.executable, '-S', '-E', '-c', ask, app], stdout=subprocess.PIPE, stderr=subprocess.PIPE, stdin=subprocess.DEVNULL, env=dict({k: v for k, v in os.environ.items() if k != 'PYTHONPATH'}, LOCALAPPDATA=d))
        self.assertEqual(p.returncode, 0, p.stderr.decode('utf-8', 'replace')[-800:])
        self.assertIn(b"[] ['imageio-ffmpeg', 'numpy', 'pillow']", p.stdout)


class Rockets(unittest.TestCase):
    """Too many people were said to fire rockets beside their aim."""
    def read(self, rows, cmds='', meta=''):
        import reader
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d, True)
        for n, x in (('cmds.txt', cmds), ('meta.txt', meta)):
            with open(os.path.join(d, n), 'w') as f:
                f.write(x)

        def write(a, **k):
            with open(a[2], 'w') as f:
                f.write('t,start,owner,weapon,x,y,z,dx,dy,dz\n' + ''.join('%d,%d,%d,%d,%s,2,3,%s,0,0\n' % r for r in rows) + 'end,whole,99\n')
        with unittest.mock.patch.object(reader.subprocess, 'run', write):
            return {k: [x[0] for x in v] for k, v in (reader.missiles('a', os.path.join(d, 'qla_extract'), d) or {}).items()}, reader.pauses(d)

    def test_a_rocket_in_the_air_while_the_match_is_paused(self):
        stop = '0\t2000\tcs 669 "1975"\n0\t2000\tcs 670 "0"\n0\t9000\tcs 670 "10000"\n0\t%d\tcs 669 ""\n'
        one = [(1950, 1900, 3, 5, '1', '1000')] + [(t, t - 75, 3, 5, '1', '1000') for t in range(2000, 10025, 25)]
        after = [(12000, 11950, 3, 5, '1', '1000'), (12800, 12750, 3, 5, '1', '1000')]      # the same spot and the same way as before, but fired again
        got, stops = self.read(one + after, stop % 10000)
        self.assertEqual((got, stops), ({3: [1900 + 50, 12000, 12800]}, [(2000, 10000)]))
        self.assertEqual(self.read(one + after)[0], {3: [1950, 12000, 12800]})      # also when the server says nothing about a pause
        self.assertEqual(self.read([(3000, 2950, 1, 5, str(n), '1000') for n in range(3)], stop % 10000)[0], {})
        self.assertEqual(self.read([(3000, 2950, 1, 5, '1', '1000')], stop % 1000000)[0], {})
        self.assertEqual(self.read([(500, 450, 1, 5, '1', '1000'), (3000, 2950, 1, 5, '1', '1000')], '0\t1000\tcs 669 ""\n', 'cs 669 100\n'), ({1: [3000]}, [(0, 1000)]))      # the recording begins in a pause
        self.assertEqual(self.read([(3000, 2950, 1, 5, '1', '1000')], '0\t1000\tcs 669 "0"\n', 'cs 669 \n'), ({1: [3000]}, []))
        self.assertEqual(self.read([(t, t - 50, 1, 8, '1', '2000') for t in range(1000, 2000, 100)])[0][1], list(range(1000, 2000, 100)))      # plasma ten times a second from one spot

    def test_where_nobody_knows_where_they_looked(self):
        n = 40
        same = lambda *a: True
        s = types.SimpleNamespace(n=n, t=np.arange(n) * 25, same=same)

        def off(yaw=None, x=None, way=(1, 0, 0), at=0.0):
            eye = np.zeros((n, 3))
            eye[:, 0] = np.arange(n) * 8.0 if x is None else x
            r = integrity.launches(s, 1, (np.zeros(n) if yaw is None else yaw, np.zeros(n), eye), {1: [(500, 5, eye[19] + np.array([0, at, 0]), 1000.0 * np.array(way, float) / np.linalg.norm(way))]})
            return [q[2] for q in r]
        beside = (np.cos(np.radians(10)), np.sin(np.radians(10)), 0)
        self.assertEqual(off(), [0.0])
        self.assertAlmostEqual(off(way=beside)[0], 10, delta=.1)      # a shot that leaves beside a quiet aim is found as before
        self.assertAlmostEqual(off(np.arange(n) * 1.0, way=(np.cos(np.radians(40)), np.sin(np.radians(40)), 0))[0], 17, delta=1)
        hung = np.where(np.arange(n) < 20, 100.0, 160.0)      # stands still, and is 60 units further in the next snapshot
        self.assertEqual(off(x=hung, way=beside), [])
        self.assertEqual(len(off(x=np.full(n, 5.0), way=beside)), 1)      # somebody who only stands still is judged
        self.assertEqual(off(x=np.arange(n) * 45.0, way=beside), [])      # nobody is that fast
        self.assertEqual(off(way=beside, at=40.0), [])      # it began in somebody else's hands
        flick = np.where(np.arange(n) < 20, 0.0, 80.0)
        self.assertEqual(off(flick, way=(np.cos(np.radians(-10)), np.sin(np.radians(-10)), 0)), [0.0])
        self.assertGreater(off(flick, way=(np.cos(np.radians(-40)), np.sin(np.radians(-40)), 0))[0], 30)

    def test_old_numbers_of_rockets_do_not_count(self):
        import moments
        import triggers
        r = dict(slug='a', sha1='1', seen_well={}, counts=[], names={}, events=[], players=[dict(key='steam:1', name='x', client=1)])
        v = dict(triggers.EMPTY, client=1, launch=[5146, 5141, 5140], astray=[[500, 2, 12.6, 1, False, 'RL']], ahead=[5000] * 5, aheads=[])
        for rule, own, want in ((15, True, [0, 0, 0]), (16, True, [5146, 5141, 5140]), (15, False, [5146, 5141, 5140])):
            q = moments.with_triggers([dict(r)], {'a': {'steam:1': dict(v)}}, {'a': dict(rule=rule, held=[])}, (), own)[0]
            self.assertEqual(any(e.get('type') == 'astray' for e in q['events']), bool(want[0]), (rule, own))


class Lightning(unittest.TestCase):
    def test_short_runs_are_no_long_run(self):
        self.assertIsNone(detect.zaps_look([dict(zaps=[0, 9, 0, 300, 0, 40, 0])]))
        self.assertEqual(person(zaps=[0, 9, 1, 300, 0, 40, 0]), {})
        self.assertTrue(person(zaps=[0, 9, 2, 300, 0, 40, 0]))


class Apart(unittest.TestCase):
    def test_two_in_one_fight_are_one(self):
        self.assertEqual([triggers.apart(x) for x in ([], [1000], [1000, 2500], [1000, 2500, 6100], [9000, 1000, 15000])], [0, 1, 1, 2, 3])


class Holes(unittest.TestCase):
    """Recordings with something missing."""
    def folder(self, times):
        d = tempfile.mkdtemp()
        with open(os.path.join(d, 'pov.csv'), 'w') as f:
            f.write('n,t,x\n' + ''.join('%d,%d,0\n' % (i, t) for i, t in enumerate(times)))
        return d

    def test_what_is_missing_is_counted(self):
        whole, hole = [25 * i for i in range(400)], [25 * i + (900 if i >= 200 else 0) for i in range(400)]
        for times, rate, lost in ((whole, 40, 0), (hole, 40, .08), (whole[:200] + whole[100:], 40, .002)):
            x = reader.times(self.folder(times))
            self.assertEqual(x[0], rate)
            self.assertAlmostEqual(x[4], lost, delta=.003)
        self.assertTrue(reader.judged(dict(rate=40, lost=.08)))
        self.assertFalse(reader.judged(dict(rate=40, lost=.01)))

    def test_nobody_is_the_same_after_a_hole(self):
        n = 100
        t = np.arange(n) * 25
        t[50:] += 900
        d = types.SimpleNamespace(pov=dict(t=t, client=np.ones(n, int)), n=n, ents={}, positions_at=lambda x: {1: (0.0, 0.0, 0.0), 2: (5.0, 0.0, 0.0)}, pinfo={}, owner=lambda e, x: 'a', steam_at=lambda e, x: 'a', name_at=lambda e, x: 'a')
        d.ents = {int(x): {2: 0} for x in t}
        s = triggers.Scene(d)
        self.assertTrue(s.same(2, 10, 49) and s.same(2, 50, 90))
        self.assertFalse(s.same(2, 49, 50))


class Support(unittest.TestCase):
    def fake(self, p, check):
        return lambda ms, mus: dict(p=p, part=dict(check=check))

    def test_a_weak_sign_supports_nothing(self):
        for p, want in ((.19, False), (.0101, False), (.009, True)):
            j = detect.joint(('a', self.fake(1e-6, 'quick'), 1), ('b', self.fake(p, 'steady'), 1))([dict(a=1, b=1)])
            parts = [j['part']] + j['more']
            self.assertTrue(all('p' in q for q in parts))
            self.assertEqual('steady' in {q['check'] for q in parts if q.get('p', 1) < moments.CLEAR}, want, p)


class Height(unittest.TestCase):
    def test_the_text_says_what_was_counted(self):
        for h, gun, low, wide, usual in (([[], [8] * 18], 'LG', 8, 2.0, detect.HEIGHT_USUAL[1][0]), ([[3, 4, 6, 8, 9] * 5, []], 'RG', 3, 6.0, detect.HEIGHT_USUAL[0][1])):
            q = detect.height_look([dict(height=h)])['part']
            self.assertEqual((q['at'], q['usual']), ((gun, low, wide), usual))
            self.assertIn('%d in 100' % round(100 * usual), q['say'])

    def test_the_clips_are_the_hits_that_were_counted(self):
        spot = dict(who=dict(key='p', player='p'), heights=[(z, 1000 * i, 5, 'RG', 1, False) for i, z in enumerate([3, 4, 6, 8, 9, 14, 20])] + [(4, 99, 5, 'LG', 1, False)], aheads=[])
        x = moments.spot_events(spot, [dict(check='height', at=('RG', 3, 6.0))])
        self.assertEqual([e['v'] for e in x], [3, 4, 6, 8, 9])
        self.assertEqual({e['weapon'] for e in x}, {'RG'})

    def test_the_same_delay_for_every_lead(self):
        spot = dict(who=dict(key='p', player='p'), heights=[], aheads=[([.2, 3, 3, 3], 1, 5, 'RL', 1, False), ([3, 3, .2, 3], 2, 5, 'RL', 1, False)])
        self.assertEqual([e['t'] for e in moments.spot_events(spot, [dict(check='ahead', at=2)])], [2])


class Modes(unittest.TestCase):
    def test_a_mode_nobody_measured_needs_more(self):
        a, b = (person(g, zaps=[0, 40, 0, 300, 3, 40, 3])['p@a']['whole']['p'] for g in ('Clan Arena', 'Duel'))
        self.assertGreater(b, 2 * a)


class Numbers(unittest.TestCase):
    def exact(self, k, n, a, b):
        from math import exp, lgamma
        ln = lambda j: lgamma(n + 1) - lgamma(j + 1) - lgamma(n - j + 1) + lgamma(j + a) + lgamma(n - j + b) - lgamma(n + a + b) + lgamma(a + b) - lgamma(a) - lgamma(b)
        return sum(exp(ln(j)) for j in range(k, n + 1))

    def test_the_order_changes_nothing(self):
        x = [(9, 11, a, 16 - a) for a in (1.2801, 1.2804, 1.28)]
        out = []
        for order in itertools.permutations(x):
            getattr(detect.bb_sf, 'cache_clear', lambda: None)()
            out.append({q: detect.bb_sf(*q) for q in order})
        self.assertTrue(all(o == out[0] for o in out))

    def test_against_the_formula(self):
        for k, n, a, b in ((3, 10, 1.0, 9.0), (9, 11, 1.28, 14.72), (40, 100, 6, 44), (200, 5000, 2.0, 60.0), (1, 1, .5, 3)):
            want = self.exact(k, n, a, b)
            self.assertLess(abs(detect.bb_sf(k, n, a, b) - want), 1e-6 + 1e-3 * want)


class TwoRecordings(unittest.TestCase):
    def test_somebody_only_the_checks_know_in_one_of_them(self):
        """Found by the rehearsal: the analyzer lists a player in one recording of a match and not in the other, where only the checks of this app met them. Comparing the two broke the whole list."""
        for a, b in (('a', 'b'), ('b', 'a')):
            row = lambda slug, well: moments._plain(dict(slug=slug, sha1=slug, map='x', host='h', level_start=5, span=(0, 100000), names={}, seen_well=well, counts=[], events=[]))
            rs = [row(a, {'steam:1': (3.5, 2, 1)}), row(b, {})]
            out = moments.with_triggers(rs, {b: {'steam:1': dict(triggers.EMPTY, client=1)}})
            match, skip = moments.views(out)
            self.assertEqual((match[a] == match[b], skip[a], skip[b]), (True, set(), {'steam:1'}))
            match, _ = moments.views([rs[0], dict(rs[1], span=None)])             # nor does one that does not say who was there when
            self.assertEqual(match[a], match[b])


class Input(unittest.TestCase):
    def test_only_the_rate_the_checks_were_made_for(self):
        self.assertEqual([bool(reader.judged(dict(rate=x))) for x in (0, 20, 30, 40, 50, 125, 500)], [True, True, True, False, True, True, True])

    def test_a_file_that_ends_in_the_middle_of_a_message(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, 'a.dm_91')
            with open(p, 'wb') as f:
                f.write(struct.pack('<ii', 1, 500) + b'x')
            try:
                x = reader.readable(p)
            except reader.Unreadable:
                return
            self.assertLess(x, 1.0)

    def test_a_map_nobody_can_vouch_for(self):
        wall = types.SimpleNamespace(blocked=lambda a, b: False)
        rail = lambda n: [dict(start=(0, 0, 0), end=(500, 0, 0), t=1500 * i, shooter=1) for i in range(n)]
        self.assertEqual([triggers.fits(types.SimpleNamespace(rails=rail(n)), wall) for n in (0, 3, 10)], ['unknown', 'unknown', 'fits'])
        self.assertEqual(triggers.fits(types.SimpleNamespace(rails=rail(10)), types.SimpleNamespace(blocked=lambda a, b: True)), 'other')


class Together(unittest.TestCase):
    def rows(self, names, far=2):
        return [dict(sha1='a', slug='a', bots=False, map='x', gametype='Clan Arena', counts=[(k, dict(zaps=[0, 0, 0, 0, far, 40, far])) for k in names])]

    def test_three_at_once_point_to_the_match(self):
        self.assertEqual(sorted(detect.review(self.rows('ab'))), ['a@a', 'b@a'])
        x = detect.review(self.rows('abc'))
        self.assertEqual(dict(x), {})
        self.assertEqual(x.crowded, {'a': 3})                           # it is said, not just dropped

    def test_the_order_of_demos_and_people_changes_nothing(self):
        """Twelve demos, twenty people, four of them with something to find, one demo in which three stand out at once."""
        g = np.random.default_rng(1)
        odd = {0: [0, 40, 0, 200, 2, 30, 3], 1: [4, 40, 0, 200, 0, 30, 0]}
        rows = []
        for i in range(12):
            who = g.permutation(20)[:8]
            counts = []
            for p in {*who.tolist(), *((0, 1) if i in (2, 5, 7) else ()), *((2, 3) if i == 9 else ())}:
                c = dict(zaps=[0, int(g.integers(5, 20)), 0, 200, 0, 30, 0], first=[int(g.integers(0, 2)), .3, 1, 1.0, 15])
                if p in odd and i in (2, 5, 7) or p == 2 and i == 9:
                    c['zaps'] = odd[p % 2]
                if i == 11 and p in who[:3]:
                    c['zaps'] = odd[0]
                counts.append(('steam:%02d' % p, c))
            rows.append(dict(sha1=str(i), slug='d%02d' % i, bots=False, map='x', gametype='Clan Arena', level_start=10 ** 9 + 86400 * i, counts=counts))

        def tell(x):
            clean = lambda q: {k: v for k, v in q.items() if k != 'say'}
            return {k: (v['matches'], [(s['demo'], s['span'], round(s['p'], 12), [clean(q) for q in s['parts']]) for s in v['spikes']], v['whole'] and (round(v['whole']['p'], 12), [clean(q) for q in v['whole']['parts']])) for k, v in x.items()}, dict(x.crowded)
        want = tell(detect.review(rows))
        self.assertTrue({'steam:00', 'steam:01'} <= set(want[0]))
        self.assertTrue(any(v[0] > 3 and v[2] for v in want[0].values()))      # over several matches
        self.assertTrue(any(v[1] for v in want[0].values()))                   # and in one of them
        self.assertEqual(want[1], {'d11': 3})
        for i in range(20):
            again = [dict(rows[j], counts=[rows[j]['counts'][k] for k in g.permutation(len(rows[j]['counts']))]) for j in g.permutation(len(rows))]
            self.assertEqual(tell(detect.review(again)), want)


class InView(unittest.TestCase):
    """How long an enemy had been in view when somebody fired."""
    def test_the_time_since_they_came_into_view(self):
        see = lambda from_, to=10 ** 6: lambda j: from_ <= j < to
        self.assertEqual(integrity.in_view(100, 400, see(93)), 188)
        self.assertEqual(integrity.in_view(100, 400, see(100)), 12)
        self.assertEqual(integrity.in_view(100, 400, see(0)), 1500)
        self.assertEqual(integrity.in_view(100, 400, see(104)), -88)
        self.assertIsNone(integrity.in_view(100, 400, see(200)))

    def test_unknown_stays_unknown(self):
        self.assertIsNone(integrity.in_view(100, 400, lambda j: None))
        self.assertIsNone(integrity.in_view(100, 400, lambda j: True if j >= 93 else None))
        self.assertIsNone(integrity.in_view(100, 400, lambda j: j >= 93 or j < 90))      # gone for a moment only: nobody new


class Names(unittest.TestCase):
    def test_no_name_is_used_twice(self):
        """A second limit with the name of another one silently replaces it: that made shots at hidden enemies count 40 of 100 more often while 0.28.0 was made."""
        import ast
        d = os.path.dirname(os.path.abspath(integrity.__file__))
        for f in sorted(x for x in os.listdir(d) if x.endswith('.py')):
            with open(os.path.join(d, f), encoding='utf-8') as h:
                body = ast.parse(h.read()).body
            names = [y.id for n in body if isinstance(n, ast.Assign) for x in n.targets for y in (x.elts if isinstance(x, ast.Tuple) else [x]) if isinstance(y, ast.Name)]
            names += [n.name for n in body if isinstance(n, (ast.FunctionDef, ast.ClassDef))]
            self.assertEqual(sorted({n for n in names if names.count(n) > 1}), [], f)


class Trial(unittest.TestCase):
    def tearDown(self):
        detect.use()

    def test_what_is_on_trial_puts_nobody_forward_and_ranks_nobody(self):
        odd = dict(first=[12, .3, 12, .8, 14], blind=[40, 60, 6.0], height=[[4.0 + i % 2 / 4 for i in range(40)], []])
        self.assertEqual(set(detect.TRIAL), set(odd))
        for k, v in odd.items():
            detect.use()
            self.assertEqual(person(**{k: v}), {}, k)
            ms = {'p': [dict(demo='a', group=CA, c={x: (0, 0) for x in detect.FAMILY}, **{k: v})]}
            self.assertEqual(detect.places(ms, {}, detect.by_map(ms)), {}, k)
            detect.use(trial=())
            self.assertTrue(person(**{k: v}), k)
            self.assertTrue(detect.places(ms, {}, detect.by_map(ms)), k)

    def test_a_check_that_is_left_out_is_out_everywhere(self):
        for what in detect.ALL_LONG:
            detect.use(trial=(), off=(what,))
            self.assertNotIn(what, detect.LONG)
            self.assertNotIn(what, [x[0] for x in detect.LOOKS])


class SoonAfterSeeing(unittest.TestCase):
    """Hits right after an enemy came into view."""
    def p(self, *first):
        return (detect.first_look([dict(first=list(f)) for f in first]) or dict(p=1))['p']

    def test_luck_is_allowed_for(self):
        self.assertEqual(self.p([2, .3, 3, .8, 12]), 1)                 # fewer than three
        self.assertGreater(self.p([3, 1.5, 5, 3.0, 40]), .1)
        self.assertLess(self.p([10, .3, 10, .8, 12]) * detect.TRIES, 1e-4)

    def test_always_quicker_than_others(self):
        many = [[1, .3, 5, 1.0, 20]] * 6                                # a little quick each time, over and over
        self.assertGreater(self.p(many[0]), .05)
        self.assertLess(self.p(*many) * detect.TRIES, .01)

    def test_the_further_away_the_rarer(self):
        for i in (0, 1):
            x = [detect.first_usual(a)[i] for a in (0, 5, 10, 40)]
            self.assertEqual(x, sorted(x, reverse=True))

    def test_against_poisson(self):
        import math
        want = 1 - sum(math.exp(-2.0) * 2.0 ** j / math.factorial(j) for j in range(5))
        self.assertAlmostEqual(detect.nb_sf(5, 2.0, 1e-7), want, places=5)

    def rows(self, shown, rails=(200,), n=400, steps=25, q=None, strike=lambda i, end: triggers.Hit(2, 'killed', 0), turned=0.0, up=0.0, **k):
        """shown: by snapshot, whether the enemy can be seen: True, False or None for not known."""
        q = np.tile([500.0, 0.0, 0.0], (n, 1)) if q is None else q
        s = types.SimpleNamespace(**dict(dict(n=n, t=np.arange(n) * steps, pos={1: q * 0, 2: q}, foe=lambda a, b: np.ones(n, bool), same=lambda e, a, b: True), **k))
        track = np.full(n, turned), np.full(n, up), np.zeros((n, 3)), np.zeros(n, bool), np.full(n, 7)
        track[2][:, 1] = np.arange(n) / 1000                            # the eye says which snapshot is asked about
        return integrity.firsts(s, types.SimpleNamespace(c=1), track, [(i, np.array([900.0, 0, 0])) for i in rails], lambda eye, p: shown[int(round(eye[1] * 1000))], strike, True)

    def test_every_first_hit_is_measured(self):
        since = lambda i, n=400: [j >= i for j in range(n)]
        x, = self.rows(since(196))
        self.assertEqual(x, (5000, 2, 125, 'RG', True, 0.0))            # hidden in the picture 125 ms before the shot, so at most that long
        self.assertEqual(self.rows([True] * 400), [])                   # in view all the time: not a first shot
        self.assertEqual(self.rows(since(196), strike=lambda i, end: triggers.Hit(by='missed')), [])      # nobody was hit
        self.assertEqual(self.rows(since(196), strike=lambda i, end: triggers.Hit(2, 'line', 0)), [(5000, 2, 125, 'RG', False, 0.0)])      # only the line says so, and that is said
        self.assertEqual(self.rows(since(196), strike=lambda i, end: triggers.Hit(by='counted')), [])      # a hit, but on whom?

    def test_one_time_in_view_counts_once(self):
        """One rail that is written three times, and a second shot at somebody who never left."""
        since = [j >= 190 for j in range(400)]
        self.assertEqual(len(self.rows(since, rails=(200, 200, 200, 230))), 1)

    def test_not_known_is_not_hidden(self):
        """all of these gave a hit after 12 ms."""
        self.assertEqual(self.rows([None] * 200 + [True] * 200), [])
        q = np.tile([500.0, 0.0, 0.0], (400, 1))
        q[:200] = np.nan                                                # missing from the recording until the shot
        self.assertEqual(self.rows([True] * 400, q=q), [])
        self.assertEqual(self.rows([j >= 200 for j in range(400)], same=lambda e, a, b: e == 1), [])      # another life
        self.assertEqual(len(self.rows([j >= 200 for j in range(400)])), 1)

    def test_hidden_in_another_life(self):
        """the last hidden picture belongs to the same life, the ones before do not."""
        since = [j >= 196 for j in range(400)]
        for born, want in ((195, 0), (184, 0), (183, 1), (100, 1)):
            self.assertEqual(len(self.rows(since, same=lambda e, a, b: e == 1 or a >= born)), want, born)
        foe = np.ones(400, bool)
        foe[:190] = False                                               # was on the same team until a moment ago
        self.assertEqual(self.rows(since, foe=lambda a, b: foe), [])

    def test_hidden_for_300_ms_by_the_clock(self):
        shown = lambda hidden: [not 190 - hidden <= j < 190 for j in range(400)]
        self.assertEqual([len(self.rows(shown(k), steps=23)) for k in (12, 13, 14, 15)], [0, 0, 0, 1])      # 14 pictures 23 ms apart are 299 ms
        self.assertEqual([len(self.rows(shown(k))) for k in (12, 13)], [0, 1])

    def test_off_the_screen(self):
        since = [j >= 190 for j in range(400)]
        self.assertEqual([len(self.rows(since, turned=a, up=b)) for a, b in ((45, 0), (55, 0), (0, 25), (0, 40))], [1, 0, 1, 0])


class BlindCheck(unittest.TestCase):
    """People who were put forward and others, watched without knowing which is which."""
    def data(self, put=2, n=12):
        m = lambda k, t, on, d='a': dict(id='%s%d' % (k, t), key='steam:%s' % k, origin='sus', suggested=on, demo=d, t=t, t0=t, t1=t, start=t, end=t, demo_clock='1:00', player='name of ' + k, follow=True, client=1, reasons=[dict(title='x')], drawn=[1], map='x')
        return dict(moments=[m('p%d' % i, 100000 * j, i < put) for i in range(n) for j in range(4)], people={'steam:p%d' % i: dict(matches=1 + i % 5, name='N%d' % i) for i in range(n)}, list=[dict(bots=False, people=['p%d' % i for i in range(n)])])

    def test_two_others_from_the_same_demos(self):
        import random
        d = self.data()
        x = blind_check.choose(d, 5, random.Random(1))
        self.assertEqual([k for k, _ in x], ['steam:p0', 'steam:p1'])
        s = blind_check.sets(x, d['moments'], lambda m: True)
        self.assertEqual((len(s), sum(q['listed'] for q in s), len({q['key'] for q in s})), (6, 2, 6))
        self.assertEqual([sum(q['set'] == i for q in s) for i in (0, 1)], [3, 3])
        self.assertEqual({len(q['clips']) for q in s}, {2})
        self.assertEqual({q['clips'][0]['end'] - q['clips'][0]['start'] for q in s for q in [dict(clips=q['clips'][1:])]}, {blind_check.BEFORE + blind_check.AFTER})
        self.assertEqual(blind_check.choose(self.data(0)), [])

    def test_nobody_from_other_demos(self):
        d = self.data(put=1, n=6)
        d['list'] = [dict(bots=False, people=['p0', 'p1']), dict(bots=False, people=['p2', 'p3', 'p4', 'p5'])]
        s = blind_check.sets(blind_check.choose(d), d['moments'], lambda m: True)
        self.assertEqual({q['key'] for q in s}, {'steam:p0', 'steam:p1'})
        d['list'][0]['people'] = ['p0']
        self.assertEqual(blind_check.sets(blind_check.choose(d), d['moments'], lambda m: True), [])

    def test_whoever_has_no_clips_is_replaced(self):
        d = self.data(put=1, n=8)
        x = blind_check.choose(d)
        gone = set(x[0][1][:3])
        s = blind_check.sets(x, d['moments'], lambda m: m['key'] not in gone)
        self.assertEqual(len(s), 3)
        self.assertFalse(gone & {q['key'] for q in s})

    def test_one_moment_in_two_recordings_is_shown_once(self):
        d = self.data()
        ms = [dict(d['moments'][0], date='x'), dict(d['moments'][0], date='x', demo='another recording'), dict(d['moments'][1], date='x')]
        self.assertEqual([m['t'] for m in blind_check.clips('steam:p0', ms, lambda m: True)], [0, 100000])

    def test_the_clips_say_nothing(self):
        d = self.data()
        c = blind_check.clips('steam:p0', d['moments'], lambda m: True)
        self.assertEqual([m['t'] for m in c], [0, 100000])
        p = blind_check.plain(c[0])
        self.assertNotIn('name of', str({k: v for k, v in p.items() if k != 'id'}))
        self.assertFalse(p['reasons'] or p.get('drawn') or p['kinds'])

    def whole(self, watchers=1, n=6):
        import random
        return blind_check.new([dict(key='steam:p%d' % i, listed=i % 3 == 0, set=i // 3, clips=[]) for i in range(3 * n)], '1', watchers, random.Random(2))

    def everything(self, b, say, **more):
        r, me = b['rounds'][blind_check.turn(b)], blind_check.begin(b, blind_check.turn(b))
        for i in range(len(b['items'])):
            self.assertIsNone(blind_check.result(b, str))
            blind_check.answer(b, i, dict({'look': say(b['items'][r['order'][i]]), 'seconds': 30, 'pass': me}, **more))

    def test_answers_are_sealed(self):
        b = self.whole()
        me = blind_check.begin(b, 0)
        say = lambda look: {'look': look, 'pass': me}
        with self.assertRaises(RuntimeError):
            blind_check.answer(b, 0, say('perhaps'))
        blind_check.answer(b, 0, say('yes'))
        with self.assertRaisesRegex(RuntimeError, 'cannot be changed'):
            blind_check.answer(b, 0, say('no'))
        for i in range(1, 18):
            blind_check.answer(b, i, say('no'))
        before = blind_check.result(b, str)
        with self.assertRaises(RuntimeError):
            blind_check.answer(b, 0, say('no'))
        self.assertEqual(blind_check.result(b, str), before)

    def test_nothing_is_said_before_everybody_is_done(self):
        b = self.whole(2)
        self.assertNotEqual(b['rounds'][0]['order'], b['rounds'][1]['order'])
        self.everything(b, lambda x: 'yes' if x['listed'] else 'no')
        self.assertIsNone(blind_check.result(b, str))
        self.assertEqual(blind_check.turn(b), 1)
        self.everything(b, lambda x: 'no')
        r = blind_check.result(b, str)
        self.assertIn('6 of 6 people the app put forward, and 0 of 12 others', r['text'][0][0])
        self.assertIn('about 0.2 of 100', r['text'][0][1])              # one in 3 to the 6th
        self.assertIn('no better than picking anybody', ' '.join(r['text'][1]))
        self.assertIn('the same answer for 12 of 18', r['text'][2][0])

    def test_too_few_say_nothing(self):
        b = self.whole(1, 4)
        self.everything(b, lambda x: 'yes' if x['listed'] else 'no')
        self.assertIn('too few to say', ' '.join(blind_check.result(b, str)['text'][0]))
        b = self.whole(1, 6)
        self.everything(b, lambda x: 'cannot' if x['listed'] and x['set'] < 2 else 'yes' if x['listed'] else 'no')
        t = ' '.join(blind_check.result(b, str)['text'][0])
        self.assertIn('Because it could not be judged: 2 and 0', t)
        self.assertIn('too few to say', t)

    def test_the_others_are_shown_in_the_same_demos(self):
        d = self.data(put=1, n=3)
        for m in d['moments']:
            m['file'] = 'a' if m['t'] < 200000 else 'b'
        d['list'] = [dict(file='a', bots=False, people=['p0', 'p1', 'p2']), dict(file='b', bots=False, people=['p1', 'p2'])]
        for m in d['moments']:
            if m['key'] == 'steam:p1' and m['file'] == 'a':
                m['t'] += 900000
        s = blind_check.sets(blind_check.choose(d), [m for m in d['moments'] if m['key'] != 'steam:p2' or m['file'] == 'b'], lambda m: True, d['list'])
        self.assertEqual({q['key'] for q in s}, {'steam:p0', 'steam:p1'})        # the third has only clips from a demo in which the first was not

    def test_several_checks_together(self):
        a, b = self.whole(2), self.whole(2)
        for i, x in enumerate(b['items']):
            x['key'] = x['key'] if i < 3 else x['key'] + 'b'             # one of them was put forward in both
        self.assertEqual(blind_check.together([a, b]), [])               # not finished
        for x in (a, b):
            self.everything(x, lambda q: 'yes' if q['listed'] else 'no')
            self.everything(x, lambda q: 'cannot' if q['set'] == 5 else 'yes' if q['listed'] else 'no')
        t = blind_check.together([a, b])
        self.assertIn('9 of the 20 sets', t[0])
        self.assertIn('chose 9 of 9', t[1])
        self.assertIn('less than 0.1 of 100', t[2])
        self.assertEqual([blind_check.luck_text(p) for p in (.0504, .0994, .101, .5)], ['5.1', '10', '11', '50'])

    def test_luck(self):
        self.assertAlmostEqual(blind_check.by_luck([(1, 3)] * 3, 3), 1 / 27)
        self.assertAlmostEqual(blind_check.by_luck([(1, 3)] * 3, 0), 1)
        self.assertEqual(blind_check.by_luck([(3, 3)] * 5, 5), 1)       # everybody was chosen: that says nothing about the list
        self.assertAlmostEqual(blind_check.by_luck([(1, 2), (0, 3)], 1), .5)


class TheMarksOnTheVideo(unittest.TestCase):
    """0.25 to 0.32 drew them 17 of 100 too close to the middle."""
    def test_a_mark_sits_where_the_game_draws_it(self):
        import hud
        import re
        import tempfile
        # an enemy 30 degrees to the right. At a field of view of 100 a 4:3 picture reaches 50 degrees to each side, and a 16:9 one is as high and 4/3 as wide
        want = 960 + 960 * math.tan(math.radians(30)) / (4 / 3 * math.tan(math.radians(50)))
        with tempfile.TemporaryDirectory() as d:
            self.assertTrue(hud.shots([[1000, round(1000 * math.tan(math.radians(30))), 0, 40, 30.0, None, None, None]], lambda t: (t - 1000) / 1000, 1.0, os.path.join(d, 'x.ass')))
            with open(os.path.join(d, 'x.ass'), encoding='utf-8') as f:
                x = [float(m) for m in re.findall(r'move\((\d+\.\d)', f.read())]
        self.assertTrue(x and all(abs(v - want) < 1.5 for v in x), (x, want))


class NotInThePicture(unittest.TestCase):
    """Somebody fires a rail in the very snapshot that does not show them. 65 Freeze Tag demos stopped the newer checks this way."""
    def test_a_shot_by_somebody_who_is_not_in_this_snapshot_is_passed_over(self):
        import tempfile
        from types import SimpleNamespace as N
        import numpy as np
        seen = {k: (np.array([0.0, 0.0, 0.0]), 0.0, 0.0) for k in range(40)}

        class View:
            def __init__(self, d, c): self.n, self.rows = 40, [None if k == gone else seen[k] for k in range(40)]
            def ok(self, i): return self.rows[i] is not None
            def eye(self, i): return self.rows[i][0] + np.array([0.0, 0.0, 26.0])
            def angles(self, i): return self.rows[i][1], self.rows[i][2]
        asked = []

        def struck(i, c, v, end):
            v.eye(i)
            asked.append(i)
            return N(hit=False, enemy=None, sure=False)
        for gone, n in ((20, 0), (None, 1)):
            d = N(rails=[dict(t=500, shooter=3, start=(0, 0, 26), end=np.array([900.0, 0.0, 26.0]))], pov_index={500: 20}, full_aim=lambda i, c: False, owner=lambda c, t: 's', consts={}, others={})
            s, asked[:] = N(d=d, pos={3: 1}, same=lambda c, a, b: True), []
            out = integrity.silent(s, N(EntView=View, PovView=View), tempfile.gettempdir() + '/not there', struck)
            self.assertEqual((len(asked), len(out)), (n, n))


class TheScore(unittest.TestCase):
    """Stats: what the server announced becomes matches, and matches become numbers about a person."""
    HEAD = 's\t0\t\\g_gameState\\%s\\mapname\\Overkill\\g_gametype\\%d\\g_levelStartTime\\%d\\sv_hostname\\Test'

    def text(self, state='PRE_GAME', kind=4, at=1000, extra=(), last=600000, people='ABCD'):
        who = ['s\t%d\tn\\^1%s\\t\\%d\\st\\%d' % (529 + i, n, 1 + i // 2, 100 + i) for i, n in enumerate(people)]
        return '\n'.join(['g\t0', self.HEAD % (state, kind, at), *who, 'p\t0\t0', *extra, 'end\twhole\t10\t%d' % last]) + '\n'

    def ca(self, red, blue, *rows):
        """client, team, kills, deaths, accuracy, damage"""
        return 'scores_ca %d %d %d ' % (len(rows), red, blue) + ' '.join('%d %d %d 0 9 %d %d %d 0 0 %d 1 0 0 0 0' % (c, t, d // 100, k, x, a, d) for c, t, k, x, a, d in rows)

    def go(self, state, at=1000, kind=4):
        return 'c\t%d\tcs 0 "' + (self.HEAD % (state, kind, at))[4:] + '"'

    def whole(self, red=10, blue=4, at=1000, swap=False):
        rows = [(0, 1, 20, 5, 40, 3000), (1, 1, 10, 10, 30, 2000), (2, 2, 10, 15, 35, 2500), (3, 2, 5, 15, 25, 1500)]
        return self.text(at=at, extra=['c\t5000\t' + self.ca(0, 0, (0, 1, 50, 0, 90, 9000)), self.go('IN_PROGRESS', at) % 10000, 'k\t20000\t0\t2\t10', 'k\t20100\t0\t2\t10', 'k\t25000\t0\t2\t11', 'k\t30000\t2\t0\t7',
                                       'k\t31000\t0\t1\t10', 'k\t40000\t3\t3\t7', 'c\t500000\tcs 14 "1"', 'c\t500100\t' + self.ca(red, blue, *rows)])

    def test_a_match(self):
        m, = stats.matches(self.whole())
        self.assertEqual((m['map'], m['kind'], m['at'], m['red'], m['blue'], m['over'], m['whole'], len(m['rows'])), ('overkill', 4, 1000, 10, 4, True, True, 4))
        a = next(r for r in m['rows'] if m['people'][r['p']][0] == 'steam:100')
        self.assertEqual((a['k'], a['d'], a['acc'], a['dmg'], m['people'][a['p']][1]), (20, 5, 40, 3000, 'A'))      # not the 50 kills of the warm-up
        kills = {(m['people'][a][1], m['people'][b][1], g): n for a, b, g, n in m['kills']}
        self.assertEqual(kills, {('A', 'C', 'RG'): 1, ('A', 'C', 'LG'): 1, ('C', 'A', 'RL'): 1})      # the same news twice, a friend and oneself do not count
        self.assertEqual([stats.result(m, r) for r in m['rows']], [1, 1, -1, -1])

    def test_a_match_with_the_next_warm_up_behind_it(self):
        t = self.whole().replace('end\twhole', self.go('PRE_GAME', 1600) % 510000 + '\nc\t510000\tcs 6 "0"\nc\t510000\tcs 7 "0"\nc\t512000\t' + self.ca(0, 0, (0, 1, 3, 3, 10, 500)) + '\nend\twhole')
        m, = stats.matches(t)
        self.assertEqual((m['at'], m['red'], m['blue'], len(m['rows']), m['over']), (1000, 10, 4, 4, True))

    def test_the_end_is_not_guessed(self):
        self.assertEqual(stats.matches(self.text(extra=['c\t5000\t' + self.ca(0, 0, (0, 1, 50, 0, 90, 9000))])), [])      # only the warm-up
        old = self.text(extra=['s\t14\t1', self.go('IN_PROGRESS') % 10000, 'c\t90000\t' + self.ca(3, 1, (0, 1, 9, 4, 40, 900), (2, 2, 4, 9, 30, 800))])
        m, = stats.matches(old)
        self.assertEqual((m['over'], [stats.result(m, r) for r in m['rows']]), (False, [None, None]))      # the mark of the match before is not the end of this one
        gone = stats.matches(self.whole())[0]; gone['rows'][1]['mins'] = 4
        self.assertEqual([stats.result(gone, r) for r in gone['rows']], [1, None, -1, -1])      # there for less than half of it
        broken = self.text(state='IN_PROGRESS', extra=['c\t90000\t' + self.ca(3, 1, (0, 1, 9, 4, 40, 900)), self.go('PRE_GAME', 1600) % 95000])
        self.assertEqual(stats.matches(broken), [])      # broken off
        self.assertRaises(stats.Broken, stats.matches, self.whole().rsplit('end', 1)[0])
        self.assertRaises(stats.Broken, stats.matches, '')

    def test_another_layout_is_not_guessed(self):
        t = self.text(state='IN_PROGRESS', extra=['c\t90000\t' + self.ca(3, 1, (0, 1, 9, 4, 40, 900)) + ' 7'])
        self.assertEqual(stats.matches(t), [])

    def test_one_match_from_two_recordings_counts_once(self):
        a, b, c = stats.matches(self.whole()), stats.matches(self.whole()), stats.matches(self.whole(4, 10, at=2000))
        b[0]['secs'] -= 100; b[0]['rows'][0]['guns'] = dict(RG=[50])
        ms = stats.played({f: dict(file=f, matches=x) for f, x in dict(one=a, two=b, three=c).items()})
        self.assertEqual(([m['at'] for m in ms], ms[1]['file'], ms[1]['rows'][0]['guns']), ([2000, 1000], 'one', dict(RG=[50])))
        x = next(x for x in stats.board(ms) if x['key'] == 'steam:100')
        self.assertEqual((x['n'], x['w'], x['l'], x['t'], x['win'], x['k'], x['d'], x['kd'], x['mins'], x['acc'], x['rw'], x['rl'], x['names']), (2, 1, 1, 0, 50.0, 40, 10, 4.0, 18, 40.0, 14, 14, ['A']))
        p = stats.person(ms, 'steam:100')
        self.assertEqual(([(q['map'], q['n'], q['w'], q['l']) for q in p['maps']], [(g['gun'], g['k'], g['acc']) for g in p['guns']], [(f['name'], f['k'], f['d']) for f in p['foes']]), ([('overkill', 2, 1, 1)], [('RG', 2, 50.0), ('LG', 2, None)], [('C', 4, 2)]))
        self.assertEqual(([m['won'] for m in p['recent']], len(p['trend'])), ([-1, 1], 2))
        self.assertIsNone(stats.person(ms, 'steam:999'))
        self.assertEqual((len(stats.chosen(ms, {4, 9})), len(stats.chosen(ms, {5})), len(stats.chosen(ms, (), {'overkill', 'asylum'}, 1500)), stats.chosen(ms, (), {'asylum'}), len(stats.chosen(ms))), (2, 0, 1, [], 2))
        self.assertEqual(p['maps'][0]['guns'], {'RG': [50.0, 1]})

    def test_the_weapons_of_whoever_recorded_it(self):
        """The server tells the accuracy of each weapon only when few people play. For whoever recorded the demo it is counted: ammunition that is gone, and the game's own count of hits."""
        ammo = dict(LG=150, RG=25, RL=50, SG=25, GL=10, HMG=150)
        lines, t, hits = [], 10000, 5

        def line(state=0, who=0):
            lines.append('a\t%d\t%d\t%d\t%d\t%s' % (t, who, state, hits, '\t'.join(str(ammo.get(g, 0)) for g in stats.GUNS)))
        line()
        for n in range(100):                                             # 40 of 100
            t, ammo['LG'], hits = t + 50, ammo['LG'] - 1, hits + (n % 5 < 2)
            line()
        for n in range(20):                                              # 10 of 20. One of them goes through two people, which is one hit, as on the scoreboard
            t, ammo['RG'], hits = t + 1500, ammo['RG'] - 1, hits + (n % 2) * (2 if n == 5 else 1)
            line()
        for n in range(10):                                              # 6 of 10. They hit a while after they were fired, once two people at a time, and once while the next weapon is fired already
            t, ammo['RL'] = t + 900, ammo['RL'] - 1
            line()
            t, hits, ammo['LG'] = t + 400, hits + (n < 6) * (2 if n == 3 else 1), ammo['LG'] - (n == 9)
            line()
        t, ammo['SG'], hits = t + 5000, 24, hits + 11                    # pellets
        line()
        t, ammo['LG'] = t + 1000, 150                                    # picked up
        line()
        t, hits, ammo['LG'] = t + 100, hits + 7, 100                     # through somebody else's eyes, and then dead: none of it is theirs
        line(who=3)
        t, ammo['LG'] = t + 100, 97
        line(who=3)
        t, ammo['LG'] = t + 100, 94
        line(state=4)
        t, ammo['LG'] = t + 100, 91
        line()
        rows = [(i, 1 + i % 2, 5, 5, 40, 900) for i in range(4)]
        before = 'a\t4000\t0\t0\t0\t' + '\t'.join(['99'] * 14) + '\na\t4050\t0\t0\t1\t' + '\t'.join(['98'] * 14)
        text = self.text(extra=[before, self.go('IN_PROGRESS') % 5000, *lines, 'c\t500000\tcs 14 "1"', 'c\t500100\t' + self.ca(10, 4, *rows)])
        m, = stats.matches(text)
        self.assertEqual({m['people'][r['p']][1]: r['guns'] for r in m['rows']}, {'A': dict(LG=[40], RG=[50], RL=[60]), 'B': {}, 'C': {}, 'D': {}})
        told = text.replace('end\twhole', 'c\t500200\tcastats 0 3000 2000' + ' 0 0' * 5 + ' 33 4' + ' 0 0' * 8 + '\nend\twhole')
        m, = stats.matches(told)
        self.assertEqual(m['rows'][0]['guns'], dict(LG=[33, 4], RG=[50], RL=[60]))      # what the server tells goes first

    def test_accuracy_over_time(self):
        rows = [(i, 1, 1, 30, {'LG': 20 + i} if 2 <= i <= 14 else {}) for i in range(20)]
        out = stats.running(rows)
        self.assertEqual([('LG' in x[3]) for x in out], [2 <= i <= 14 for i in range(20)])
        self.assertEqual((out[2][3]['LG'], out[4][3]['LG'], out[14][3]['LG']), (22.0, 23.0, 29.5))      # the mean of what there is, at most of the last ten
        self.assertEqual(len(stats.running(rows * 100)), 200)

    def test_what_was_written(self):
        """Who wrote what and when, the names without colours, and a search in it that never takes one demo's line for another's."""
        import tempfile, json
        who = lambda c, n, s='0': 's\t%d\t"n\\%s\\t\\1\\st\\%s"' % (529 + c, n, s)
        head = 's\t0\t"\\mapname\\Asylum\\sv_hostname\\My ^1server\\g_levelStartTime\\%d"'
        lines = ['g\t0', head % 1000, who(1, '^1Ann^7', '76561190000000001'), who(2, 'Bo'), 'p\t5000\t0', 'h\t6000\tchat "01 ^1Ann^7\x19: ^2hi "Bo": you lag"', 'h\t7000\ttchat "02 \x19(Bo^7\x19) (Rocket Launcher^7)\x19: ^5ann is \\low"',
                 'c\t7500\tcs 530 "n\\Zed\\t\\2\\st\\76561190000000002"', 'h\t8000\tchat "01 Zed^7\x19: ^2^3LAG?"', 'h\t8100\tchat "01 Zed^7\x19: ^2 "', 'h\t8200\tnothing of the kind', 'end\twhole\t9\t9000', '']
        c = stats.chat('\n'.join(lines))
        self.assertEqual((c['map'], c['host'], c['at'], c['people']), ('asylum', 'My server', 1000, [['steam:76561190000000001', 'Ann'], ['name:bo', 'Bo'], ['steam:76561190000000002', 'Zed']]))
        self.assertEqual(c['says'], [[6000, 1000, 0, 0, 'hi "Bo": you lag'], [7000, 2000, 1, 1, 'ann is \\low'], [8000, 3000, 2, 0, 'LAG?']])
        self.assertIsNone(stats.chat('g\t0\nend\twhole\t9\t9000\n'))
        d = tempfile.mkdtemp(); put = lambda f, x, size=5: open(os.path.join(d, stats.CHAT), 'a', encoding='utf-8').write(json.dumps(dict(x or {}, file=f, size=size, mtime=7), ensure_ascii=False) + '\n')
        files = {'a': [5, 7], 'b': [5, 7], 'c': [5, 7]}; find = lambda *a, **k: stats.search_chat(d, files, *a, **k); self.assertEqual(find('lag')['n'], 0)
        put('a', c); put('b', c); put('c', dict(c, at=2000)); put('gone', c)
        self.assertEqual([(r['name'], r['at']) for r in find('  LAG ')['rows']], [('Zed', 2000), ('Ann', 2000), ('Zed', 1000), ('Ann', 1000)])      # a and b are the same match
        self.assertEqual([find(x)['n'] for x in ('"bo"', '\\low', 'you  lag', 'lag you', '')], [2, 2, 2, 0, 6]); self.assertEqual(find('', team=False)['n'], 4); self.assertEqual(find('lag', since=1500)['n'], 2)
        self.assertEqual([find('', w)['n'] for w in ('an', 'steam:76561190000000001', '76561190000000001', 'name:bo', 'nobody')], [2, 2, 2, 2, 0])
        self.assertEqual([(find('', w, role='named')['n']) for w in ('Ann', 'steam:76561190000000001', 'an', 'name:bo')], [2, 2, 0, 2])      # a whole word, and never their own lines
        self.assertEqual([x['this'] for x in stats.around(d, files, 'a', 7000)], [False, True, False]); self.assertEqual(stats.around(d, files, 'nope', 1), [])
        put('a', None); put('b', c, 6); self.assertEqual(find('lag')['n'], 2)      # read again without a line, and one that is another file by now
        open(os.path.join(d, stats.CHAT), 'a').write('{"file":"c","si'); self.assertEqual(find('lag')['n'], 2)

    def test_chat_changes_nothing_in_the_numbers(self):
        t = self.whole(); a = stats.matches(t); self.assertEqual(stats.matches(t.replace('end\twhole', 'h\t9999999\tchat "01 A^7\x19: ^2gg"\nend\twhole')), a)

    def test_old_demos_without_a_date(self):
        """two matches of the same people with the same result were taken for one."""
        a, b, c = (stats.matches(self.whole(at=0)) for _ in range(3))
        b[0]['rows'][0]['k'] += 1
        ms = stats.played({f: dict(file=f, matches=x) for f, x in dict(one=a, two=b, three=c).items()})
        self.assertEqual(sorted(m['rows'][0]['k'] for m in ms), [20, 21])

    def test_what_is_still_to_read(self):
        have = stats.known({'a': dict(v=stats.VERSION, size=5, mtime=7), 'b': dict(v=stats.VERSION, size=5, mtime=7), 'c': dict(v=stats.VERSION - 1, size=5, mtime=7)})
        self.assertEqual(stats.todo(have, {'a': [5, 7], 'b': [6, 7], 'c': [5, 7], 'd': [1, 1]}), ['b', 'c', 'd'])

    def test_kept_apart_from_the_checks(self):
        for f in ('triggers', 'detect', 'integrity', 'moments', 'blind', 'cases', 'plays'):
            with open(os.path.join(os.path.dirname(stats.__file__), f + '.py'), encoding='utf-8') as h:
                self.assertNotRegex(h.read(), r'(?m)^\s*(import|from)[^\n]*\bstats\b|studio_stats')



class WithoutAWindow(unittest.TestCase):
    """Recording with a WolfcamQL that needs no window. No engine and no video tools are started here."""

    def setUp(self):
        import gameplay, media
        self.g, self.d = gameplay, tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.d, True)
        for name, to in (('ffmpeg', lambda: 'C:\\tools\\ffmpeg.exe'), ('card', lambda: 'h264_nvenc')):
            p = unittest.mock.patch.object(media, name, to)
            p.start()
            self.addCleanup(p.stop)
        self.exe = os.path.join(self.d, 'wolfcamql.exe')
        self.write('wolfcamql.exe', b'..cl_pipeEncoder..s_alLoopback..r_headless..')
        self.write(gameplay.OPENAL, b'x')

    def write(self, name, what):
        with open(os.path.join(self.d, name), 'wb') as f:
            f.write(what)

    def test_only_with_a_program_that_can(self):
        g = self.g
        self.assertEqual(g.modes(self.exe, True), [g.PIPE] + g.MODES)
        self.assertEqual(g.modes(self.exe, False), g.MODES)                 # somebody who wants to see the window gets one
        self.assertEqual(g.modes('', True), g.MODES)
        with unittest.mock.patch.object(g.media, 'ffmpeg', lambda: 'C:\\Ren\u00e9\\ffmpeg.exe'):
            self.assertFalse(g.can_pipe(self.exe))
        os.remove(os.path.join(self.d, g.OPENAL))                           # it would record without sound
        self.assertFalse(g.can_pipe(self.exe))
        self.write(g.OPENAL, b'x')
        self.write('wolfcamql.exe', b'the usual one, with r_useFbo')
        self.assertEqual(g.modes(self.exe, True), g.MODES)

    def test_what_the_engine_is_told(self):
        g = self.g
        a, b = g.look(g.PIPE), g.look(g.RAW)
        for x in ('r_headless "1"', 's_useopenal "1"', 's_alLoopback "1"', 'cl_ffmpegPath "C:/tools/ffmpeg.exe"', 'cl_pipeEncoder "h264_nvenc"', 'fs_searchWorkshops "0"'):
            self.assertIn('set %s\n' % x, a)
        self.assertNotIn('pipe', b.lower())
        self.assertIn('set s_useopenal "0"\n', b)                           # the engine remembers it from the last time
        self.assertIn('at 1000 video pipe name x\n', g.script(1000, 2000, 'x', False, None, kind='pipe'))
        self.assertIn('at 1000 video avi name x\n', g.script(1000, 2000, 'x', False, None))
        with unittest.mock.patch.object(g.media, 'card', lambda: ''):
            self.assertIn('cl_pipeEncoder "libx264"', g.look(g.PIPE))

    def test_half_made_files_do_not_count(self):
        g, v = self.g, os.path.join(self.d, 'videos')
        os.mkdir(v)
        for n in ('x.video.mp4', 'x.audio.wav', 'x.ffmpeg.log'):
            self.write(os.path.join('videos', n), b'1')
        self.assertEqual(g._done(self.d, 'x', g.PIPE), [])
        self.assertEqual(len(g._videos(self.d, 'x')), 3)                    # but all of it is cleaned up
        self.write(os.path.join('videos', 'x.mp4'), b'1')
        self.assertEqual(g._done(self.d, 'x', g.PIPE), [os.path.join(v, 'x.mp4')])

    def test_not_tried_again_after_two_failures(self):
        try:
            import studio
        except ImportError as ex:                                           # it needs what the app installs by itself
            self.skipTest(str(ex))
        g, s = self.g, studio.Studio.__new__(studio.Studio)
        s.home, s.dirs, m = self.d, dict(engine=self.d), dict(start=0, end=1000, t=500, t0=400, t1=500)
        first = lambda: s.best_first(g.modes(self.exe, True), m, False)[0]
        with unittest.mock.patch.object(g, 'raw_fits', lambda *a: True):
            s.learn(g.PIPE, m, False, {}, True)
            self.assertEqual(first(), g.PIPE)
            s.learn(g.PIPE, m, False, dict(film=1.0, fps=120))              # it worked, so the count starts anew
            s.learn(g.PIPE, m, False, {}, True)
            self.assertEqual(first(), g.PIPE)
            s.learn(g.PIPE, m, False, {}, True)
            self.assertEqual(first(), g.RAW)
        with unittest.mock.patch.object(g, 'raw_fits', lambda *a: False):   # a full disk is no reason against it, only against the big files
            os.remove(os.path.join(self.d, 'recording_speed.json'))
            self.assertEqual([x['name'] for x in s.best_first(g.modes(self.exe, True), m, False)][:2], [g.PIPE['name'], g.FULL['name']])


if __name__ == '__main__':
    unittest.main()
