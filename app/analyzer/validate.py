"""How well do the checks work on YOUR demos? Writes qla_reports\\validation.html.

1. False alarms: players you listed as trusted or cleared in qla_reports\\players.txt, and how many get flagged.
2. Simulated cheats: realistic, disguised cheats are injected into real exact-aim demos from your collection, and
   every check is run on them:
     humanized aimbot   reacts after 80-160 ms, moves smoothly onto the target, holds briefly, fires; active 60%
     instant triggerbot fires 0-8 ms after the crosshair touches an enemy (one game frame), on 90% of contacts
     delayed triggerbot fires 20-60 ms after contact (a "humanized" setting); later than that it would miss
     Both use the rail's 1.5 s reload, so a bot shot cancels any shot the player would have taken right after.
     toggled wallhack   drifts the crosshair toward hidden enemies, only in some 3-second windows
   The same demos unmodified are the control. Results are scored against the baselines from your full run.

Run run_analyzer.py first. Usage:
    py validate.py                       (40 demos)
    py validate.py --demos 80            (more demos: slower, more precise)
"""
import bisect, json, math, os, random, shutil, subprocess, sys, tempfile, time
from concurrent.futures import ProcessPoolExecutor, as_completed

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import qla_analyze as A   # noqa: E402
import qla_aim as M       # noqa: E402
import qla_weapons as W   # noqa: E402
import qla_sound as SN    # noqa: E402
import qla_sight as SG    # noqa: E402
import qla_grid as G      # noqa: E402
import run_analyzer as RA  # noqa: E402

VARIANTS = ['normal', 'aimbot', 'triggerbot', 'triggerbot_d', 'wallhack']
LABEL = {'normal': 'No cheat (control)', 'aimbot': 'Humanized aimbot', 'triggerbot': 'Instant triggerbot',
         'triggerbot_d': 'Delayed triggerbot', 'wallhack': 'Toggled wallhack'}
RAIL_RELOAD_MS = 1500
CHECKS = [  # key, label, counts from the per-demo results below
    ('edge', 'Fires at the leading edge on fast swipes'),
    ('cross', 'Fires when sweeping across an enemy'),
    ('acq', 'Locks onto enemies the instant they appear'),
    ('peek', 'Lands on-target shots instantly after a peek'),
    ('grid', 'Aim moves the mouse could not make'),
    ('wall', 'Follows enemies through walls'),
    ('wallq', 'Follows silent enemies through walls'),
    ('preaim', 'Pre-aims where hidden enemies reappear'),
    ('wallshot', 'Shoots at enemies hidden behind walls'),
    ('facing', 'Faces the hidden enemy in 1v1s'),
    ('aware', 'Rarely caught off guard in 1v1s'),
]


# ---------------------------------------------------------------------------------------------------------------
# cheat injection

def ease(x):
    return 1 - (1 - x) ** 3


def inject_aimbot(d, c, bsp, snd, shots, rng):
    p = d.pov
    extra = []
    for o in SG.onsets(d, c, bsp, snd, shots):
        if rng.random() > 0.6 or o['off'] < 3:
            continue
        i0 = d.pov_index[o['t']]
        react = int(rng.uniform(80, 160) / 25)
        move = max(2, int(rng.uniform(80, 140) / 25))
        start = i0 + react
        if start >= d.n:
            continue
        y0, p0 = p['yaw'][start], p['pitch'][start]
        end = min(d.n, start + move + 10)
        for j in range(start, end):
            if int(p['client'][j]) != c or not d.full_aim(j, c):
                break
            q = d.positions_at(int(p['t'][j])).get(o['enemy'])
            if q is None:
                break
            a = M.target_angles(d, j, q)
            f = ease(min(1.0, (j - start + 1) / move))
            p['yaw'][j] = y0 + A.angdiff(a[0], y0) * f + rng.normal(0, 0.15)
            p['pitch'][j] = p0 + (a[1] - p0) * f + rng.normal(0, 0.15)
            if j == start + move + 1:
                extra.append((j, c, 7))
    return sorted(shots + extra)


def fast_hit_edges(d, c):
    """[(time, edge fraction)] for the player's timed fast-swipe rail hits, as the main analysis measures them."""
    rs = [s for s in A.analyze_rails(d) if s['shooter'] % 64 == c % 64]
    M.analyze(d, rs)
    return [(s['t'], s['edge_frac']) for s in rs if s['full_aim'] and s['hit'] and s.get('edge_frac') is not None
            and s['speed'] == s['speed'] and s['speed'] >= A.FAST_SPEED]


def inject_triggerbot(d, c, rng, delay=(0, 8), share=0.9):
    """A triggerbot that fires `delay` ms after the crosshair touches an enemy, on `share` of contacts with the rail
    ready. The rail then reloads for 1.5 s, cancelling shots the player would have fired in that time.
    Returns (fire times for the crossing check, (edge_k, edge_n) for the leading-edge check)."""
    rg = d.consts.get('WP_RG', 7)
    human = M.rail_times(d, c)
    edges = dict(fast_hit_edges(d, c))
    bot = []
    for x in M.crossings(d, c, rg):
        if rng.random() < share:
            dl = rng.uniform(*delay)
            bot.append((x['t_entry'] + dl, dl, x))
    events = sorted([(t, 'h', None, None) for t in human] + [(t, 'b', dl, x) for t, dl, x in bot], key=lambda e: e[0])
    fires, last, ek, en = [], -1e12, 0, 0
    for t, who, dl, x in events:
        if t - last < RAIL_RELOAD_MS:
            continue
        last = t
        fires.append(int(t))
        if who == 'h':
            if t in edges:
                en += 1
                ek += int(edges[t] <= M.EDGE_FRAC)
        elif x['speed'] >= A.FAST_SPEED and dl < x['chord_ms']:   # still on the hitbox when it fired: a hit
            en += 1
            ek += int(dl / x['chord_ms'] <= M.EDGE_FRAC)
    return fires, (ek, en)


def inject_wallhack(d, c, bsp, rng):
    """An ESP wallhack only SHOWS enemies; the player still moves their own mouse, so moves stay on their grid."""
    import qla_style as S
    p = d.pov
    idx = [i for i in range(1, d.n) if int(p['client'][i]) == c and d.full_aim(i, c)]
    q = S.sens_quantum(np.array([p['yaw'][i] for i in idx])) if idx else None
    step = q[0] * 360.0 / 65536.0 if q and q[1] >= 0.5 else None
    for i in range(d.n):
        if int(p['client'][i]) != c or not d.full_aim(i, c):
            continue
        t = int(p['t'][i])
        if (t // 3000) % 5 not in (0, 2):   # on in 2 of every 5 three-second windows
            continue
        eye = np.array([p['ox'][i], p['oy'][i], p['oz'][i] + p['viewheight'][i]])
        best = None
        for e, q in d.positions_at(t).items():
            if e == c or not d.enemies(c, e, t) or np.linalg.norm(q - eye) > 2500:
                continue
            a = M.target_angles(d, i, q)
            off = math.hypot(*M.rel(d, i, a))
            if off < 40 and not M.visible(bsp, eye, q) and (best is None or off < best[0]):
                best = (off, a)
        if best and i > 0:
            a = best[1]
            # drift a third of the way each snapshot instead of snapping
            dyaw = A.angdiff(a[0], p['yaw'][i - 1]) * 0.35 + rng.normal(0, 0.3)
            if step:
                dyaw = round(dyaw / step) * step
            p['yaw'][i] = p['yaw'][i - 1] + dyaw
            p['pitch'][i] = p['pitch'][i - 1] + (a[1] - p['pitch'][i - 1]) * 0.35 + rng.normal(0, 0.3)


# ---------------------------------------------------------------------------------------------------------------
# Independent triggerbot test (v0.16): rail data only, so it can use many more demos than the full simulation.
#   * whole players are held out: each player is judged against a baseline built WITHOUT any of their demos
#   * a player's own demos are split into separate, non-overlapping groups of 1, 5, 10, 20 or 40
#   * confidence ranges come from resampling PLAYERS, so 40 demos of one player count as one player
#   * the triggerbot is varied: how often it fires (25-90% of contacts) and how late (0-8, 8-20, 20-60 ms)

TB_RATES = (0.25, 0.5, 0.75, 0.9)
TB_DELAYS = ((0, 8), (8, 20), (20, 60))
TB_SIZES = (1, 5, 10, 20, 40)
TB_PER_PLAYER = 80


def tb_variant(cr, human, edges, rng, delay, share):
    """One simulated triggerbot over a demo's rail crossings: returns (edge_k, edge_n, cross_k, cross_n).
    Crossings during a bot shot's 1.5 s reload drop out (the rail would not have been ready)."""
    bot = []
    for x in cr:
        if share >= 1 or rng.random() < share:
            dl = rng.uniform(*delay)
            bot.append((x['t_entry'] + dl, dl, x))
    events = sorted([(float(t), 'h', None, None) for t in human] + [(t, 'b', dl, x) for t, dl, x in bot],
                    key=lambda e: e[0])
    fires, bots, last, ek, en = [], [], -1e12, 0, 0
    for t, who, dl, x in events:
        if t - last < RAIL_RELOAD_MS:
            continue
        last = t
        fires.append(t)
        if who == 'h':
            if t in edges:
                en += 1
                ek += int(edges[t] <= M.EDGE_FRAC)
        else:
            bots.append(t)
            if x['speed'] >= A.FAST_SPEED and dl < x['chord_ms']:
                en += 1
                ek += int(dl / x['chord_ms'] <= M.EDGE_FRAC)
    fires.sort()
    ck = cn = 0
    for x in cr:
        te = x['t_entry']
        if any(b < te - 10 and te - b < RAIL_RELOAD_MS for b in bots):
            continue   # the bot had just fired: the rail was reloading here
        cn += 1
        k = bisect.bisect_left(fires, te - 10)
        ck += int(k < len(fires) and fires[k] <= te + M.FIRE_WINDOW_MS + 25)
    return ek, en, ck, cn


SW_VARIANTS = {'instant': dict(delay=(0, 0), share=0.9), 'delayed': dict(delay=(100, 150), share=0.9),
               'part-time': dict(delay=(0, 0), share=0.5), 'sticky': dict(delay=(0, 0), share=0.9, sticky=True),
               'smoothed': dict(delay=(0, 0), share=0.9, smooth=0.35),
               'realistic': dict(delay=(0, 60), share=0.9, smooth=0.5, offset_sd=0.5, jitter_sd=0.3, overshoot=0.25),
               'subtle': dict(delay=(30, 120), share=0.5, smooth=0.35, offset_sd=0.6, jitter_sd=0.4, overshoot=0.3)}
SENS = [('TRACK_MS', 150), ('TRACK_MS', 300), ('WINDOW_MS', 600), ('WINDOW_MS', 1000), ('HOLD_MS', 100),
        ('HOLD_MS', 250), ('POST_MS', 200), ('POST_MS', 400)]
SENS_DEMOS = 40      # sensitivity tests use only the first 40 demos (they rerun the analysis 8 times)
SW_LABEL = {'normal': 'No cheat (control)', 'neg': 'Negative control (enemies shifted 2 s in time)',
            'instant': 'Instant nearest-target switcher (90%)', 'delayed': 'Delayed switcher (100-150 ms, 90%)',
            'part-time': 'Part-time switcher (50%)', 'sticky': 'Sticky switcher (only when much closer)',
            'smoothed': 'Smoothed switcher (glides, lags a moving target)',
            'realistic': 'Realistic switcher (0-60 ms, off-center aim, wobble, overshoot)',
            'subtle': 'Subtle switcher (50%, 30-120 ms, off-center, wobble, overshoot)'}


def sw_demo_part(d, c, bsp, seed, sens=False):
    """Target-switching numbers for one exact-aim player: real, negative control, and every simulated switcher, under
    the current rules (v2) and the v0.17.0 rules (v1) for comparison. sens: also rerun with each timing changed."""
    import qla_switch as SWM
    v1 = dict(rules='v1')
    r = SWM.analyze(d, c, bsp)
    out = {'normal': SWM.summary(r), 'neg': SWM.summary(SWM.analyze(d, c, bsp, shift=80))}
    old = {'normal': SWM.summary(SWM.analyze(d, c, bsp, params=v1)),
           'neg': SWM.summary(SWM.analyze(d, c, bsp, shift=80, params=v1))}
    sens_out = {}
    Y, P = d.pov['yaw'].copy(), d.pov['pitch'].copy()
    if sens:
        for name, val in SENS:
            sens_out['%s=%d/normal' % (name, val)] = SWM.summary(SWM.analyze(d, c, bsp, params={name: val}))
    for k, kw in SW_VARIANTS.items():
        try:
            SWM.inject_switcher(d, c, r, np.random.default_rng([seed, c, len(k)]), **kw)
            out[k] = SWM.summary(SWM.analyze(d, c, bsp))
            old[k] = SWM.summary(SWM.analyze(d, c, bsp, params=v1))
            if sens and k == 'realistic':
                for name, val in SENS:
                    sens_out['%s=%d/realistic' % (name, val)] = SWM.summary(SWM.analyze(d, c, bsp, params={name: val}))
        finally:
            d.pov['yaw'][:], d.pov['pitch'][:] = Y, P
    out['_v1'] = old
    if sens:
        out['_sens'] = sens_out
    return out


def tb_demo(path, exe, seed, sources=(), out_dir=None, sens=False):
    """Rail data for every exact-aim player in one demo, unmodified and with every triggerbot variant."""
    tmp = tempfile.mkdtemp(prefix='qla_tb_')
    try:
        local = os.path.join(tmp, 'demo' + os.path.splitext(path)[1].lower())
        shutil.copyfile(path, local)
        subprocess.run([exe, local, tmp], capture_output=True, timeout=600)
        d = A.Demo(tmp, local)
        rg = d.consts.get('WP_RG', 7)
        bsp = RA.get_map(d.map, sources, out_dir) if out_dir else None
        out = []
        for c in sorted({int(x) for x in d.pov['client']}):
            idx = [i for i in range(d.n) if int(d.pov['client'][i]) == c and d.full_aim(i, c)]
            if len(idx) < 2400:
                continue
            t = int(d.pov['t'][idx[len(idx) // 2]])
            key = A.player_key(d.steam_at(c, t), d.name_at(c, t))
            edges = dict(fast_hit_edges(d, c))
            human = M.rail_times(d, c)
            cr = M.crossings(d, c, rg)
            normal = (sum(1 for e in edges.values() if e <= M.EDGE_FRAC), len(edges),
                      sum(1 for x in cr if x['fired']), len(cr))
            sims = {}
            for rate in TB_RATES:
                for dl in TB_DELAYS:
                    rng = np.random.default_rng([seed, c, int(rate * 100), dl[0]])
                    sims['%g/%d-%d' % (rate, dl[0], dl[1])] = tb_variant(cr, human, edges, rng, dl, rate)
            row = dict(file=os.path.basename(path), key=key, name=d.name_at(c, t), mode=d.mode, normal=normal, sims=sims)
            try:
                row['sw'] = sw_demo_part(d, c, bsp, seed, sens)
            except Exception:
                pass
            out.append(row)
        return out
    except Exception as ex:
        return [dict(error='%s: %s' % (type(ex).__name__, ex), file=os.path.basename(path))]
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def tb_pick(results, store, budget):
    """Demos for the triggerbot test: as many players as possible, with enough demos each for groups of 5-40."""
    by = {}
    for r in sorted(results, key=lambda r: r['slug']):
        if r.get('_dup') or not store.available(r):
            continue
        for pl in r['players']:
            if pl.get('full_aim_seconds', 0) >= 60 and pl['key'] not in (r.get('_skip_players') or ()):
                by.setdefault(pl['key'], []).append(r)
    order = sorted(by, key=lambda k: (-len(by[k]), k))
    pick, seen = [], set()
    # first pass: up to 10 demos for as many players as possible, then deeper for the best-covered players
    for cap in (10, TB_PER_PLAYER):
        for k in order:
            for r in by[k][:cap]:
                if len(pick) >= budget:
                    return pick
                if r['slug'] not in seen:
                    seen.add(r['slug'])
                    pick.append(r)
    return pick


def tb_score(k_e, n_e, k_c, n_c, fit_e, fit_c, m, D):
    """Overall level the dashboard would give from the two triggerbot checks (same rules as qla_dashboard)."""
    sigs = []
    nobase = False
    for key, k, n, f, mn in (('edge', k_e, n_e, fit_e, 8), ('cross', k_c, n_c, fit_c, 10)):
        if n >= mn and not f:
            nobase = True   # enough data, but no baseline without this player
        if n < mn or not f:
            continue
        a, b = f
        typ = a / (a + b)
        p = D.bb_sf(k, n, a, b)
        if k / n - typ < D.MIN_EFFECT * (1 - typ):
            p = max(p, 0.5)
        sigs.append(dict(key=key, p=p))
    if not sigs:
        return 'nobase' if nobase else None
    best = min(s_['p'] for s_ in sigs) * m
    combo = D.combined_family(sigs, m)
    if combo:
        best = min(best, combo['padj'])
    return D.tier(min(1.0, best))[0]


def tb_analyze(rows, players, labels, D):
    """Per player: hold them out, split their demos into disjoint groups, score each group. Returns tables."""
    by = {}
    for x in rows:
        if 'error' not in x:
            by.setdefault(x['key'], []).append(x)
    for v in by.values():
        v.sort(key=lambda x: x['file'])
    # baseline population, as the dashboard builds it (trusted players if there are enough)
    def pop(key, nk, kk, mn):
        ok = [P for P in players.values() if P[nk] >= mn and (D._status(P, labels) or {}).get('status') != 'cheater']
        tr = [P for P in ok if (D._status(P, labels) or {}).get('status') in D.BASE_STATUSES]
        return (tr if len(tr) >= D.MIN_TRUSTED else ok), kk, nk
    pe, pc = pop('edge', 'edge_n', 'edge_k', 8), pop('cross', 'cr_n', 'cr_f', 10)
    first = next((x for x in rows if 'sims' in x), None)
    variants = ['normal'] + sorted(first['sims']) if first else ['normal']
    units = {}   # (variant, size) -> list of (player key, flagged?)
    for key, demos in by.items():
        fe = D.fit([(round(P[pe[1]]), round(P[pe[2]])) for P in pe[0] if P['key'] != key])
        fc = D.fit([(round(P[pc[1]]), round(P[pc[2]])) for P in pc[0] if P['key'] != key])
        P = players.get(key)
        m = len((P or {}).get('score', {}).get('signals', [])) or 9
        for size in TB_SIZES:
            for g in range(len(demos) // size):
                grp = demos[g * size:(g + 1) * size]
                for var in variants:
                    tot = [0, 0, 0, 0]
                    for x in grp:
                        v = x['normal'] if var == 'normal' else x['sims'][var]
                        for i in range(4):
                            tot[i] += v[i]
                    t = tb_score(tot[0], tot[1], tot[2], tot[3], fe, fc, m, D)
                    t = t if t is not None else 'none'
                    units.setdefault((var, size), []).append((key, t in ('High', 'Elevated'), t))
    return units, by


def sw_analyze(rows, players, labels, D):
    """Target switching (experimental): held-out baselines, separate groups per player, every variant."""
    import qla_switch as SWM
    by = {}
    for x in rows:
        if 'sw' in x:
            by.setdefault(x['key'], []).append(x)
    for v in by.values():
        v.sort(key=lambda x: x['file'])
    tot = {k: D._switch_totals(P) for k, P in players.items()}
    keys = [k for k, _ in D.SWITCH_KEYS]
    units = {}
    variants = ['normal', 'neg'] + list(SW_VARIANTS)
    for key, demos in by.items():
        fits = {}
        for sk in keys:
            pop = [v[sk] for k, v in tot.items() if k != key and v[sk][1] >= D.SWITCH_MIN
                   and (D._status(players[k], labels) or {}).get('status') != 'cheater']
            fits[sk] = D.fit(pop)
        for size in TB_SIZES:
            for g in range(len(demos) // size):
                grp = demos[g * size:(g + 1) * size]
                for var in variants:
                    S_ = SWM.pool([x['sw'].get(var) for x in grp])
                    vals = {'swx': (S_['crossed_sw'], S_['crossed']), 'swt': (S_['tight'], S_['crossed']),
                            'swg': (S_['geo'], S_['crossed'])}
                    ps, nob = [], False
                    for sk in keys:
                        k, n = vals[sk]
                        if n < D.SWITCH_MIN:
                            continue
                        if not fits[sk]:
                            nob = True
                            continue
                        a, b = fits[sk]
                        typ = a / (a + b)
                        p = D.bb_sf(k, n, a, b)
                        if k / n - typ < D.MIN_EFFECT * (1 - typ):
                            p = max(p, 0.5)
                        ps.append(p)
                    if ps:
                        t = 'flag' if min(ps) * len(keys) < 0.01 else 'ok'
                    else:
                        t = 'nobase' if nob else 'none'
                    units.setdefault((var, size), []).append((key, t == 'flag', t))
    return units, by


def _rate(S_, k):
    n = S_['crossed']
    return (100.0 * S_[k] / n) if n else None


def sw_section(units, by, D, players=None, labels=None):
    import qla_switch as SWM
    esc = D.esc
    variants = ['normal', 'neg'] + list(SW_VARIANTS)
    b = ['<h2>Target switching <span class="pill watch">Experimental</span></h2><div class="note">Not used in flag levels '
         'yet. Simulated aimbots move the real aim onto the second enemy when it becomes the closer one, in seven ways, '
         'from an obvious instant switcher to a subtle one that aims off-center, wobbles, overshoots and only acts half '
         'the time. The <b>negative control</b> analyzes the same demos with every enemy shifted 2 seconds in time, so '
         'any real link between aim and enemies is broken: whatever it "finds" is coincidence. "Would be flagged" = one '
         'of the three switching numbers under 1 in 100 by chance after allowing for three of them, against a baseline '
         'without that player.</div>']
    if not by:
        return ''.join(b) + '<p class="dim">No exact-aim demos with switching data.</p>'
    rows_ = [x for v in by.values() for x in v]
    cr = sorted((x['sw'].get('normal') or {}).get('crossed', 0) for x in rows_)
    b.append('<p class="dim">%d recordings from %d players. Opportunities where the second enemy became the closer one: '
             '%.1f per demo on average (median %d).</p>' % (len(rows_), len(by), float(np.mean(cr)), int(np.median(cr))))
    # 1. current rules vs v0.17.0 rules, same demos
    b.append('<h3>Current rules vs v0.17.0 rules, same demos</h3><div class="tbl"><table><thead><tr><th></th>'
             '<th>Switched when it became closer<br><small>now | v0.17.0</small></th><th>Started at the crossover<br>'
             '<small>now | v0.17.0</small></th><th>Locked on tightly<br><small>now | v0.17.0</small></th><th>Moved with '
             'the new target<br><small>1 = exactly</small></th><th>Left out as ambiguous<br><small>now | v0.17.0</small>'
             '</th></tr></thead><tbody>')
    pooled = {}
    for var in variants:
        S2 = SWM.pool([x['sw'].get(var) for x in rows_])
        S1 = SWM.pool([(x['sw'].get('_v1') or {}).get(var) for x in rows_])
        pooled[var] = (S2, S1)

        def cell(k):
            a, c = _rate(S2, k), _rate(S1, k)
            return '%s | %s' % ('-' if a is None else '%.0f%%' % a, '-' if c is None else '%.0f%%' % c)
        fl = SWM.med(S2['follow'])
        b.append('<tr><td>%s</td><td>%s</td><td>%s</td><td>%s</td><td>%s</td><td>%d | %d</td></tr>' % (
            esc(SW_LABEL[var]), cell('crossed_sw'), cell('geo'), cell('tight'), '-' if fl is None else '%.2f' % fl,
            S2['amb'], S1['amb']))
    b.append('</tbody></table></div>')
    # separation summary
    hum = pooled['normal']
    lines = []
    for k, lab in (('crossed_sw', 'switch rate'), ('geo', 'starting at the crossover'), ('tight', 'locking on tightly')):
        for var in ('realistic', 'subtle'):
            d2 = (_rate(pooled[var][0], k) or 0) - (_rate(hum[0], k) or 0)
            d1 = (_rate(pooled[var][1], k) or 0) - (_rate(hum[1], k) or 0)
            lines.append('%s, %s: %+.0f points now, %+.0f with the v0.17.0 rules' % (lab, SW_LABEL[var].split(' (')[0].lower(), d2, d1))
    b.append('<p class="dim">Gap between simulated switchers and real players (bigger = easier to tell apart): %s. The '
             'realistic and subtle switchers matter most: the instant one is easy to catch with any rule.</p>'
             % esc('; '.join(lines)))
    # 2. would be flagged
    b.append('<h3>Would be flagged, per 100 groups of a player\'s own demos</h3><div class="tbl"><table>'
             '<thead><tr><th>Demos per group</th>%s</tr></thead><tbody>' % ''.join(
                 '<th>%s</th>' % esc(SW_LABEL[v]) for v in variants))
    for size in TB_SIZES:
        if not units.get(('normal', size)):
            continue
        b.append('<tr><td>%d</td>%s</tr>' % (size, ''.join('<td>%s</td>' % fmt_ci(cluster_ci(units.get((v, size), [])))
                                                          for v in variants)))
    b.append('</tbody></table></div>')
    # 3. sensitivity to the timing settings
    sens_rows = [x['sw']['_sens'] for x in rows_ if x['sw'].get('_sens')]
    if sens_rows:
        b.append('<h3>Does it depend on the timing settings?</h3><p class="dim">The first %d demos rerun with one '
                 'setting changed at a time (current settings: on the first enemy %d ms, watch %d ms, hold on the new '
                 'one %d ms, precision over %d ms). If the gap between real players and the realistic switcher stays '
                 'similar, the results do not hinge on those choices.</p><div class="tbl"><table><thead><tr><th>Setting'
                 '</th><th>Real players: switched | at crossover</th><th>Realistic switcher: switched | at crossover</th>'
                 '</tr></thead><tbody>' % (len(sens_rows), SWM.DEFAULTS['TRACK_MS'], SWM.DEFAULTS['WINDOW_MS'],
                                             SWM.DEFAULTS['HOLD_MS'], SWM.DEFAULTS['POST_MS']))
        base_h = SWM.pool([x['sw']['normal'] for x in rows_ if x['sw'].get('_sens')])
        base_r = SWM.pool([x['sw']['realistic'] for x in rows_ if x['sw'].get('_sens')])

        def pair(S_):
            a, g = _rate(S_, 'crossed_sw'), _rate(S_, 'geo')
            return '-' if a is None else '%.0f%% | %.0f%% <span class="dim">(%d)</span>' % (a, g, S_['crossed'])
        b.append('<tr><td><b>Current settings</b></td><td>%s</td><td>%s</td></tr>' % (pair(base_h), pair(base_r)))
        for name, val in SENS:
            h = SWM.pool([s_.get('%s=%d/normal' % (name, val)) for s_ in sens_rows])
            r = SWM.pool([s_.get('%s=%d/realistic' % (name, val)) for s_ in sens_rows])
            b.append('<tr><td>%s = %d ms</td><td>%s</td><td>%s</td></tr>' % (esc(name.replace('_MS', '').lower()), val,
                                                                         pair(h), pair(r)))
        b.append('</tbody></table></div>')
    # 4. outlier review: the real players who look most like switchers
    if players:
        b.append(sw_outliers(players, labels or {}, rows_, D))
    b.append('<p class="dim">"Locked on tightly" only separates bots that sit exactly on the target center; the realistic '
             'and subtle switchers (off-center aim, wobble) fall back to the real-player level, so that number alone '
             'should never be trusted. Switch rate and starting at the crossover are the ones that held up.</p>')
    return ''.join(b)


def _slug(P):
    import qla_report
    return qla_report.player_slug(P)


def sw_outliers(players, labels, rows_, D):
    """The real players with the highest switching numbers, next to how simulated switchers score per player."""
    import qla_switch as SWM
    esc = D.esc
    real = []
    for k, P in players.items():
        lst = P.get('switch_list') or []
        if not lst or (D._status(P, labels) or {}).get('status') == 'cheater':
            continue
        S_ = SWM.pool(lst)
        if S_['crossed'] < 20:
            continue
        real.append((P, S_))
    if not real:
        return ('<h3>Highest-scoring real players</h3><p class="dim">No player has 20+ switching opportunities yet '
                '(needed before their rate means much).</p>')
    # simulated switchers per player (same players, same demos), for comparison
    byk = {}
    for x in rows_:
        byk.setdefault(x['key'], []).append(x)
    sim = {}
    for var in ('realistic', 'subtle'):
        vals = []
        for k, xs in byk.items():
            S_ = SWM.pool([x['sw'].get(var) for x in xs])
            if S_['crossed'] >= 20:
                vals.append(100.0 * S_['crossed_sw'] / S_['crossed'])
        sim[var] = sorted(vals)
    lo_r = sim['realistic'][int(0.1 * (len(sim['realistic']) - 1))] if sim['realistic'] else None
    lo_s = sim['subtle'][int(0.1 * (len(sim['subtle']) - 1))] if sim['subtle'] else None
    real.sort(key=lambda x: -x[1]['crossed_sw'] / x[1]['crossed'])
    rates = sorted(100.0 * S_['crossed_sw'] / S_['crossed'] for _, S_ in real)
    b = ['<h3>Highest-scoring real players</h3><div class="note">The players most likely to be wrongly suspected by '
         'this check, so they deserve a look first. Compare their switch rate with how simulated switchers score per '
         'player on the same demos: %s. A real player inside the simulated range means switch rate alone cannot tell '
         'them apart from a bot.</div>' % esc('; '.join(
             '%s: lowest 10%% of players at %s' % (SW_LABEL[v].split(' (')[0], ('%.0f%%' % x) if x is not None else 'n/a')
             for v, x in (('realistic', lo_r), ('subtle', lo_s))))]
    b.append('<p class="dim">%d real players with 20+ opportunities; their switch rates: median %.0f%%, 90th percentile '
             '%.0f%%, highest %.0f%%.</p>' % (len(rates), rates[len(rates) // 2], rates[int(0.9 * (len(rates) - 1))],
                                              rates[-1]))
    b.append('<div class="tbl"><table><thead><tr><th>Player</th><th>Demos</th><th>Opportunities</th><th>Switched</th>'
             '<th>At the crossover</th><th>Locked on tightly</th><th>Precision after<br><small>median</small></th>'
             '<th>Moved with target<br><small>median</small></th><th>Inside simulated range?</th></tr></thead><tbody>')
    for P, S_ in real[:15]:
        sr = 100.0 * S_['crossed_sw'] / S_['crossed']
        inside = [SW_LABEL[v].split(' (')[0] for v, x in (('realistic', lo_r), ('subtle', lo_s)) if x is not None and sr >= x]
        er, fl = SWM.med(S_['err']), SWM.med(S_['follow'])
        b.append('<tr><td><a href="players/%s.html">%s</a></td><td>%d</td><td>%d</td><td>%.0f%% (%d)</td><td>%.0f%%</td>'
                 '<td>%.0f%%</td><td>%s</td><td>%s</td><td>%s</td></tr>' % (
                     esc(_slug(P)),
                     esc(P['name']), S_['demos'], S_['crossed'], sr, S_['crossed_sw'], 100.0 * S_['geo'] / S_['crossed'],
                     100.0 * S_['tight'] / S_['crossed'], '-' if er is None else '%.2f' % er,
                     '-' if fl is None else '%.2f' % fl,
                     ('<span class="warn">yes: %s</span>' % esc(', '.join(inside))) if inside else 'no'))
    b.append('</tbody></table></div>')
    return ''.join(b)


def cluster_ci(items, reps=1000, seed=5):
    """Rate of flagged groups with two 95% ranges: resampling PLAYERS (the honest one when one player has many
    groups) and resampling GROUPS as if every group were independent (narrower; shown for comparison).
    Groups that could not be judged against an independent baseline are left out and counted."""
    nob = sum(1 for x in items if x[2] == 'nobase')
    items = [x for x in items if x[2] != 'nobase']
    if not items:
        return (None, None, None, 0, 0, nob, None, None) if nob else None
    byp = {}
    for key, f, _ in items:
        byp.setdefault(key, []).append(f)
    keys = sorted(byp)
    rate = sum(f for _, f, _ in items) / len(items)
    rng = random.Random(seed)
    sims, simd = [], []
    flags = [f for _, f, _ in items]
    for _ in range(reps):
        ks = [rng.choice(keys) for _ in keys]
        n = sum(len(byp[k]) for k in ks)
        sims.append(sum(sum(byp[k]) for k in ks) / n if n else 0)
        simd.append(sum(rng.choice(flags) for _ in flags) / len(flags))
    sims.sort()
    simd.sort()
    lo, hi = int(0.025 * reps), int(0.975 * reps) - 1
    return rate, sims[lo], sims[hi], len(items), len(keys), nob, simd[lo], simd[hi]


def fmt_ci(c):
    if not c:
        return '<span class="dim">-</span>'
    rate, lo, hi, n, np_, nob, dlo, dhi = c
    extra = (', %d no baseline' % nob) if nob else ''
    if rate is None:
        return '<span class="dim">no baseline<br><small>%d group%s</small></span>' % (nob, '' if nob == 1 else 's')
    return ('<b>%d</b> <span class="dim">(players %d-%d)<br><small>groups %d-%d &middot; %d group%s, %d player%s%s</small>'
            '</span>' % (round(100 * rate), round(100 * lo), round(100 * hi), round(100 * dlo), round(100 * dhi), n,
                         '' if n == 1 else 's', np_, '' if np_ == 1 else 's', extra))


def tb_section(units, by, D):
    esc = D.esc
    b = ['<h2>Triggerbot: independent test</h2><div class="note">Uses rail data only, so many more demos can be '
         'checked than in the full simulation. Every player is judged against a baseline built <b>without any of their '
         'own demos</b>. Each player\'s demos are split into separate, non-overlapping groups (no demo is used twice in '
         'the same row). Numbers are <b>per 100 groups</b>, with a 95% range in brackets that comes from resampling '
         '<b>players</b>, so many demos from one player do not count as many players. "Caught" = Elevated or High '
         'overall. The simulated triggerbot fires on 25-90% of contacts, 0-8, 8-20 or 20-60 ms after contact, and '
         'obeys the rail reload.</div>']
    if not units:
        return ''.join(b) + '<p class="dim">No demos with exact aim could be used.</p>'
    nplay = len(by)
    ndemo = sum(len(v) for v in by.values())
    b.append('<p class="dim">%d recordings from %d players. Groups of a given size need a player with at least that '
             'many recordings.</p>' % (ndemo, nplay))
    # table 1: false alarms and instant triggerbot by activation rate
    cols = [('normal', 'False alarms (no cheat)')] + [('%g/0-8' % r, 'Fires on %d%% of contacts' % round(100 * r))
                                                       for r in TB_RATES]
    b.append('<h3>Instant triggerbot (0-8 ms), by how often it fires</h3><div class="tbl"><table><thead><tr>'
             '<th>Demos per group</th>%s</tr></thead><tbody>' % ''.join('<th>%s</th>' % esc(c[1]) for c in cols))
    for size in TB_SIZES:
        if not units.get(('normal', size)):
            continue
        b.append('<tr><td>%d</td>%s</tr>' % (size, ''.join('<td>%s</td>' % fmt_ci(cluster_ci(units.get((v, size), [])))
                                                          for v, _ in cols)))
    b.append('</tbody></table></div>')
    cols = [('0.9/%d-%d' % dl, '%d-%d ms after contact' % dl) for dl in TB_DELAYS]
    b.append('<h3>Triggerbot firing on 90%% of contacts, by delay</h3><div class="tbl"><table><thead><tr>'
             '<th>Demos per group</th>%s</tr></thead><tbody>' % ''.join('<th>%s</th>' % esc(c[1]) for c in cols))
    for size in TB_SIZES:
        if not units.get(('normal', size)):
            continue
        b.append('<tr><td>%d</td>%s</tr>' % (size, ''.join('<td>%s</td>' % fmt_ci(cluster_ci(units.get((v, size), [])))
                                                          for v, _ in cols)))
    b.append('</tbody></table></div>')
    sc = [x for x in units.get(('normal', 1), [])]
    b.append('<p class="dim">With one demo, a triggerbot check could score at all in %d of %d recordings (it needs 8 '
             'fast-swipe hits or 10 fast crossings, and other players with enough data to compare against). Delays of 20 ms or more mostly miss on fast swipes, so they show up '
             'through the crossing check instead of the leading-edge check.</p>' % (sum(1 for x in sc if x[2] not in ('none', 'nobase', None)), len(sc)))
    return ''.join(b)


# ---------------------------------------------------------------------------------------------------------------
# running every check on one demo

def measure(d, c, bsp, snd, shots, fires=None, edge=None):
    out = {}
    if edge is None:
        ef = fast_hit_edges(d, c)
        edge = (sum(1 for _, e in ef if e <= M.EDGE_FRAC), len(ef))
    out['edge'] = edge
    cr = M.crossings(d, c, d.consts.get('WP_RG', 7), fires)
    out['cross'] = (sum(1 for x in cr if x['fired']), len(cr))
    on = SG.onsets(d, c, bsp, snd, shots)
    s = SG.summary(on)
    out['acq'] = (s['react_k'], s['react_n'])
    out['peek'] = (s['peek_k'], s['peek_n'])
    out['preaim'] = (s['pre_q_k'] + s['pre_l_k'], s['pre_q_n'] + s['pre_l_n'])
    w = M.wall_tracking(d, c, bsp)
    out['wall'] = (sum(1 for x in w if x['tracked']), len(w))
    q = []
    for x in w:
        if snd.heard(c, x['enemy'], x['t'] - A.QUIET_BEFORE_MS, x['t_end']) is None:
            q.append(x)
    out['wallq'] = (sum(1 for x in q if x['tracked']), len(q))
    ws = SG.wallshot_summary(SG.wallshots(d, c, bsp, snd, shots))
    out['wallshot'] = (ws['ws_k'], ws['ws_n'])
    fl = M.flicks(d, c)
    g = G.analyze(d, c, landings=[d.pov_index[f['t']] for f in fl if f['t'] in d.pov_index])
    out['grid'] = g
    import qla_solo
    so = qla_solo.analyze(d, bsp, shots).get(c % 64) or {}
    out['facing'] = (so.get('face_k', 0), so.get('face_n', 0))
    out['aware'] = (so.get('aware_k', 0), so.get('aware_n', 0))
    return out


def _pkey(d, c):
    idx = [i for i in range(d.n) if int(d.pov['client'][i]) == c and d.full_aim(i, c)]
    t = int(d.pov['t'][idx[len(idx) // 2]]) if idx else d.t1
    return A.player_key(d.steam_at(c, t), d.name_at(c, t))


def run_demo(path, root, out_dir, exe, sources, seed):
    rng = np.random.default_rng(seed)
    tmp = tempfile.mkdtemp(prefix='qla_v_')
    try:
        local = os.path.join(tmp, 'demo' + os.path.splitext(path)[1].lower())
        shutil.copyfile(path, local)
        subprocess.run([exe, local, tmp], capture_output=True, timeout=600)
        d = A.Demo(tmp, local)
        bsp = RA.get_map(d.map, sources, out_dir)
        cs = [int(x) for x in d.pov['client']]
        c = max(set(cs), key=cs.count)
        if sum(1 for i in range(d.n) if int(d.pov['client'][i]) == c and d.full_aim(i, c)) < 2400:
            return None
        if bsp is None:
            # map not installed: only the rail checks can run (the triggerbot section uses these demos too)
            ef = fast_hit_edges(d, c)
            cr = M.crossings(d, c, d.consts.get('WP_RG', 7))
            res = {'normal': dict(edge=(sum(1 for _, e in ef if e <= M.EDGE_FRAC), len(ef)),
                                  cross=(sum(1 for x in cr if x['fired']), len(cr)))}
            for var, dl in (('triggerbot', (0, 8)), ('triggerbot_d', (20, 60))):
                fires, edge = inject_triggerbot(d, c, rng, dl)
                cr2 = M.crossings(d, c, d.consts.get('WP_RG', 7), fires)
                res[var] = dict(res['normal'], cross=(sum(1 for x in cr2 if x['fired']), len(cr2)), edge=edge)
            return dict(file=os.path.basename(path), player=d.name_at(c, d.t1), key=_pkey(d, c), res=res, rail_only=True)
        snd = SN.Sounds(d)
        shots = W.pov_shots(d)
        Y, P = d.pov['yaw'].copy(), d.pov['pitch'].copy()
        res = {'normal': measure(d, c, bsp, snd, shots)}
        sh2 = inject_aimbot(d, c, bsp, snd, shots, rng)
        res['aimbot'] = measure(d, c, bsp, snd, sh2)
        d.pov['yaw'][:], d.pov['pitch'][:] = Y, P
        # a triggerbot changes only when the rail fires: every other check is the same as the control
        for var, dl in (('triggerbot', (0, 8)), ('triggerbot_d', (20, 60))):
            fires, edge = inject_triggerbot(d, c, rng, dl)
            cr = M.crossings(d, c, d.consts.get('WP_RG', 7), fires)
            res[var] = dict(res['normal'], cross=(sum(1 for x in cr if x['fired']), len(cr)), edge=edge)
        inject_wallhack(d, c, bsp, rng)
        res['wallhack'] = measure(d, c, bsp, snd, shots)
        return dict(file=os.path.basename(path), player=d.name_at(c, d.t1), key=_pkey(d, c), res=res)
    except Exception as ex:
        return dict(error='%s: %s' % (type(ex).__name__, ex))
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


# ---------------------------------------------------------------------------------------------------------------
# scoring a simulated player against the baselines of the full run

def score_sim(counts, fits, D):
    """counts: key -> (k, n) or grid dict. Returns {key: (p, rate, typical)} and the overall tier."""
    out = {}
    for key, _lab in CHECKS:
        v = counts.get(key)
        if key == 'grid':
            if not v:
                continue
            r = G.combined(*G.pool(v))
            if r['n'] >= 10:
                out[key] = (r['p'], r['k'] / r['n'], r['e'] / r['n'], r['n'])
            continue
        if not v or not fits.get(key):
            continue
        k, n = v
        mn = next(x[3] for x in D.SIGNALS if x[0] == key)
        if n < mn:
            continue
        a, b = fits[key]
        typ = a / (a + b)
        p = D.bb_sf(k, n, a, b)
        if k / n - typ < D.MIN_EFFECT * (1 - typ):
            p = max(p, 0.5)
        out[key] = (p, k / n, typ, n)
    m = max(1, len(out))
    best = min([v[0] for v in out.values()] or [1.0]) * m
    combo = D.combined_family([dict(key=k, p=v[0]) for k, v in out.items()], m)
    if combo:
        best = min(best, combo['padj'])
    return out, D.tier(min(1.0, best))[0], m


def pool(items):
    tot = {}
    for it in items:
        for key, v in it.items():
            if key == 'grid':
                if v:
                    tot.setdefault('grid', []).append(v)
            else:
                k, n = tot.get(key, (0, 0))
                tot[key] = (k + v[0], n + v[1])
    return tot


def main():
    args = [a for a in sys.argv[1:] if not a.startswith('--')]
    n_demos = 40
    tb_budget = 300
    if '--tb-demos' in sys.argv:
        try:
            tb_budget = int(sys.argv[sys.argv.index('--tb-demos') + 1])
            args = [a for a in args if a != str(tb_budget)]
        except (IndexError, ValueError):
            pass
    if '--demos' in sys.argv:
        try:
            n_demos = int(sys.argv[sys.argv.index('--demos') + 1])
            args = [a for a in args if a != str(n_demos)]
        except (IndexError, ValueError):
            pass
    if '--workers' in sys.argv:        # the value after --workers is not a folder
        i = sys.argv.index('--workers') + 1
        if i < len(sys.argv):
            args = [a for a in args if a != sys.argv[i]]
    root = os.path.abspath(args[0]) if args else os.path.join(RA.desktop(), 'demos')
    out_dir = os.path.abspath(args[1]) if len(args) > 1 else os.path.join(RA.desktop(), 'qla_reports')
    import qla_report as R
    import qla_dashboard as D
    import qla_players
    data_dir = os.path.join(out_dir, 'data')
    if not os.path.isdir(data_dir):
        sys.exit('Run run_analyzer.py first (no results found in %s).' % data_dir)
    results = []
    for f in os.listdir(data_dir):
        try:
            with open(os.path.join(data_dir, f), encoding='utf-8') as fh:
                results.append(RA.restore(json.load(fh)))
        except (OSError, ValueError):
            pass
    import qla_store as ST
    store = ST.DemoStore(root, out_dir)
    ST.mark_duplicates(results)
    results = [r for r in results if not r['_dup']]
    labels, _ = qla_players.load(out_dir)
    players = R.aggregate(results)
    _, fits = D.score(players, labels)
    # ---- false alarms on trusted / cleared players
    trusted = [P for P in players.values() if P.get('status') in ('trusted', 'cleared') and 'score' in P]
    # ---- simulated cheats
    exe = RA.extractor()
    sources = RA.map_sources()
    trusted_ids = {P['steam'] for P in trusted}
    cand = [r for r in results if r.get('full_aim_players') and store.available(r)]
    # prefer demos recorded by or following trusted players, then spread across different players
    random.seed(7)
    random.shuffle(cand)
    cand.sort(key=lambda r: (not r.get('walls'), not any(pl.get('steam') in trusted_ids and pl.get('full_aim_seconds', 0) > 60
                                                           for pl in r['players'])))
    seen, pick = {}, []
    for r in cand:
        who = tuple(r.get('full_aim_players') or [])
        if seen.get(who, 0) >= max(2, n_demos // 10):
            continue
        seen[who] = seen.get(who, 0) + 1
        pick.append(r)
        if len(pick) >= n_demos:
            break
    print('Simulating cheats on %d demos (each is checked 4 times; this takes a while)...' % len(pick))
    t0 = time.time()
    done = []
    import run_analyzer as RA_
    import qla_pool
    workers, wsrc = RA_.worker_count(out_dir, sys.argv[1:])     # v0.18.14: the remembered --workers setting
    qla_pool.WORKERS = workers
    print('Workers: %d (%s)' % (workers, wsrc))
    cnt = dict(k=0)

    def got(k_, f):
        x = f.result()
        if x and 'res' in x:
            done.append(x)
        cnt['k'] += 1
        el = time.time() - t0
        print('  [%d/%d] ~%d min left' % (cnt['k'], len(pick), round(el / cnt['k'] * (len(pick) - cnt['k']) / 60)))
    try:
        qla_pool.run_pool(run_demo, [(k, (store.path(r), root, out_dir, exe, sources, k)) for k, r in enumerate(pick)],
                          workers, got)
    except qla_pool.ScanInterrupted:
        store.cleanup()
        sys.exit('Validation stopped by Ctrl+C (nothing is saved from an unfinished validation run).')
    done.sort(key=lambda x: x['file'])   # same order every run, whatever order the demos finished in
    # hold out the simulated players: they must not help set the baseline they are judged against
    sim_keys = {x.get('key') for x in done}
    held = {k: v for k, v in R.aggregate(results).items() if k not in sim_keys}
    _, fits_held = D.score(held, labels)
    D.score(players, labels)   # restore the full scoring for the rest of the page
    # independent triggerbot test (rail data only)
    tb_rows, units, tb_by, sw_units, sw_by = [], {}, {}, {}, {}
    if '--no-tb' not in sys.argv:
        tb = tb_pick(results, store, tb_budget)
        print('Triggerbot and target-switching tests on %d demos (quicker per demo than the full simulation)...' % len(tb))
        t1 = time.time()
        cnt2 = dict(k=0)

        def got_tb(k_, f):
            tb_rows.extend(f.result() or [])
            cnt2['k'] += 1
            k = cnt2['k']
            if k % 25 == 0 or k == len(tb):
                el = time.time() - t1
                print('  [%d/%d] ~%d min left' % (k, len(tb), round(el / k * (len(tb) - k) / 60)))
        try:
            qla_pool.run_pool(tb_demo, [(k, (store.path(r), exe, k, sources, out_dir, k < SENS_DEMOS))
                                        for k, r in enumerate(tb)], workers, got_tb)
        except qla_pool.ScanInterrupted:
            store.cleanup()
            sys.exit('Validation stopped by Ctrl+C (nothing is saved from an unfinished validation run).')
        tb_rows.sort(key=lambda x: (x.get('file', ''), x.get('key', '')))
        units, tb_by = tb_analyze(tb_rows, players, labels, D)
        sw_units, sw_by = sw_analyze(tb_rows, players, labels, D)
    try:
        with open(os.path.join(out_dir, 'validation_data.json'), 'w', encoding='utf-8') as f:
            json.dump(dict(done=done, fits=fits, fits_held=fits_held, tb_rows=tb_rows), f,
                      default=lambda o: o.item() if hasattr(o, 'item') else str(o))
    except (OSError, TypeError, ValueError):
        pass
    html_ = page(done, trusted, players, fits_held, D, R, labels, units, tb_by, sw_units, sw_by)
    store.cleanup()
    path = os.path.join(out_dir, 'validation.html')
    with open(path, 'w', encoding='utf-8') as f:
        f.write(html_)
    print('\nDone. Open this file in your browser:\n  ' + path)


def page(done, trusted, players, fits, D, R, labels, units=None, tb_by=None, sw_units=None, sw_by=None):
    esc = D.esc
    b = ['<p class="sub"><a href="index.html">&larr; Dashboard</a></p><h1>How well the checks work on your demos</h1>']
    b.append('<div class="note">Three questions. <b>False alarms:</b> how often are clean players flagged? '
             '<b>Catch rate:</b> when a realistic, disguised cheat is added to real demos from your collection, how '
             'often is it flagged? <b>Demos needed:</b> how both change with 1, 5, 10, 20 or 40 demos of a player. '
             'Simulated cheats are an approximation of real ones; real cheats may be subtler or cruder. Every simulated '
             'player is held out: none of their demos help set the baseline they are judged against. Results are the '
             'same on every run with the same demos.</div>')
    b.append(summary_section(sorted(done, key=lambda x: x['file']), units or {}, fits, D))
    # false alarms
    b.append('<h2>Flags on players you listed as trusted or cleared</h2><p class="dim">That they are clean is your word, not a finding. A flag here is a false alarm only if you are right.</p>')
    if not trusted:
        b.append('<p class="dim">No trusted or cleared players with enough data yet. List them in '
                 'qla_reports\\players.txt (one Steam ID and the word trusted per line) and run this again.</p>')
    else:
        rows = []
        for key, lab in [(x[0], x[5]) for x in D.SIGNALS] + [('grid', D.GRID[2])] + [(k, v[2]) for k, v in D.TRACKS.items()]:
            sc = [s for P in trusted for s in P['score']['signals'] if s['key'] == key]
            if not sc:
                continue
            fl = [s for s in sc if s['tier'] != 'Normal']
            rows.append('<tr><td>%s</td><td>%d</td><td>%d</td><td>%s</td></tr>' % (
                esc(lab), len(sc), len(fl), ', '.join('%s %s' % (s['tier'], '') for s in fl) or '-'))
        flagged = [P for P in trusted if P['score']['tier'] != 'Normal']
        b.append('<p>%d trusted or cleared players scored; <b>%d flagged</b> at Watch or above (with this many players, '
                 'about %.1f would be expected by luck alone).</p>' % (len(trusted), len(flagged), 0.05 * len(trusted)))
        b.append('<div class="tbl"><table><thead><tr><th>Check</th><th>Trusted players scored</th><th>Flagged</th>'
                 '<th>Levels</th></tr></thead><tbody>%s</tbody></table></div>' % ''.join(rows))
        if flagged:
            b.append('<p class="dim">Flagged trusted players: %s</p>' % ', '.join(
                '<a href="players/%s.html">%s</a> (%s: %s)' % (esc(R.player_slug(P)), esc(P['name']), P['score']['tier'],
                                                               esc(P['score']['top']['label'])) for P in flagged))
    b.append(D.coverage_html(players, labels))
    # simulated cheats
    b.append('<h2>Simulated cheats</h2>')
    if not done:
        b.append('<p class="dim">No demos with exact aim and a known map could be used.</p>')
        return R.page('Validation', ''.join(b), D.DASH_CSS)
    full = [x for x in done if not x.get('rail_only')]
    b.append('<p class="dim">%d demos with exact aim and a known map, from %d different players. Each demo is checked '
             'unmodified and with each cheat added. %d more demos whose map is not installed are used for the '
             'triggerbot section only.</p>' % (len(full), len({x['player'] for x in full}), len(done) - len(full)))
    all_done, done = done, full
    for var, desc in [('aimbot', 'reacts after 80-160 ms, moves smoothly onto the target, holds briefly and fires; '
                                 'active for 60% of enemies'),
                      ('triggerbot', 'fires within one game frame (0-8 ms) of the crosshair touching an enemy, on 90% '
                                     'of rail contacts; the 1.5 s reload cancels the player\'s own shots right after'),
                      ('triggerbot_d', 'the same, but waits 20-60 ms before firing (a "humanized" setting)'),
                      ('wallhack', 'drifts the crosshair toward hidden enemies, on in 2 of every 5 three-second '
                                   'windows'),
                      ('normal', 'the same demos with nothing added: anything flagged here is a false alarm')]:
        single = [score_sim(pool([x['res'][var]]), fits, D) for x in done]
        groups = [done[i:i + 5] for i in range(0, len(done) - 4, 5)]
        multi = [score_sim(pool([x['res'][var] for x in g]), fits, D) for g in groups]

        def caught(lst):
            return sum(1 for _, t, _ in lst if t in ('High', 'Elevated'))
        b.append('<h3>%s</h3><p class="dim">%s</p>' % (LABEL[var], esc(desc)))
        b.append('<p>Flagged Elevated or High from <b>one demo: %d of %d</b>; pooling <b>5 demos: %d of %d</b>.</p>' % (
            caught(single), len(single), caught(multi), len(multi)))
        rows = []
        for key, lab in CHECKS:
            vals1 = [s[key] for s, _, _ in single if key in s]
            valsm = [s[key] for s, _, _ in multi if key in s]
            if not vals1 and not valsm:
                continue

            def frac(vals):
                if not vals:
                    return '-'
                k = sum(1 for v in vals if v[0] * 4 < 0.01)
                return '%d of %d' % (k, len(vals))
            src = vals1 or valsm
            rate_txt = '%.0f%% <span class="dim">vs %.0f%% typical</span>' % (
                100 * np.mean([v[1] for v in src]), 100 * np.mean([v[2] for v in src]))
            rows.append('<tr><td>%s</td><td>%s</td><td>%s</td><td>%s</td></tr>' % (
                esc(lab), rate_txt, frac(vals1), frac(valsm)))
        b.append('<div class="tbl"><table><thead><tr><th>Check</th><th>Average rate</th><th>Clearly unusual, one demo'
                 '</th><th>Clearly unusual, 5 demos</th></tr></thead><tbody>%s</tbody></table></div>' % ''.join(rows))
    b.append(tb_section(units or {}, tb_by or {}, D))
    if sw_by:
        b.append(sw_section(sw_units or {}, sw_by, D, players, labels))
    b.append(trigger_section(all_done, fits, D))
    b.append('<p class="dim">The aimbot sets the view angle directly (as memory-reading aimbots do), so it also leaves '
             'the mouse grid. The wallhack only shows enemies; the player still moves their own mouse, so its moves '
             'stay on the grid. "Clearly unusual" = a chance under 1 in 100 after allowing for the number of checks. '
             'The triggerbot only affects the two rail checks (leading edge and crossings) and the wallhack mainly the wall, pre-aim and '
             'wall-shot checks, so other rows staying normal is expected.</p>')
    return R.page('Validation', ''.join(b), D.DASH_CSS)


POOL_SIZES = (1, 5, 10, 20)


def full_units(done, var, size, fits, D):
    """Same-player, non-overlapping groups from the full simulation, scored as the dashboard would."""
    by = {}
    for x in done:
        if var in x['res']:
            by.setdefault(x.get('key') or x['player'], []).append(x)
    out = []
    for key in sorted(by):
        lst = sorted(by[key], key=lambda x: x['file'])
        for g in range(len(lst) // size):
            sc, t, _ = score_sim(pool([y['res'][var] for y in lst[g * size:(g + 1) * size]]), fits, D)
            out.append((key, t in ('High', 'Elevated'), 'scored' if sc else None))
    return out


def summary_section(done, units, fits, D):
    """The three questions: clean players flagged, cheaters caught, and how both change with more demos."""
    esc = D.esc
    full = [x for x in done if not x.get('rail_only')]
    rows = [('No cheat: clean players flagged', 'normal', 'normal'),
            ('Instant triggerbot, fires on 90% of contacts', '0.9/0-8', None),
            ('Instant triggerbot, fires on 50% of contacts', '0.5/0-8', None),
            ('Delayed triggerbot (20-60 ms), 90% of contacts', '0.9/20-60', None),
            ('Humanized aimbot', None, 'aimbot'),
            ('Toggled wallhack', None, 'wallhack')]
    sizes = (1, 5, 10, 20, 40)
    b = ['<h2>Summary: out of 100 players</h2><div class="note">How many clean players get flagged by mistake, and how '
         'many simulated cheaters get caught (Elevated or High overall), depending on how many demos of that player '
         'you have. 95%% ranges in brackets come from resampling players. Triggerbot rows use the independent rail '
         'test below; aimbot and wallhack rows use the full simulation, so they have fewer players. A dash means not '
         'enough players with that many demos. These are simulated cheats: real ones can be subtler or cruder.</div>'
         '<div class="tbl"><table><thead><tr><th></th>%s</tr></thead><tbody>' % ''.join(
             '<th>%d demo%s</th>' % (n, '' if n == 1 else 's') for n in sizes)]
    for label, tb_var, full_var in rows:
        cells = []
        for n in sizes:
            items = []
            if tb_var and units:
                items = units.get((tb_var, n), [])
            if not items and full_var:
                items = full_units(full, full_var, n, fits, D)
            cells.append(fmt_ci(cluster_ci(items)) if items else '<span class="dim">-</span>')
        b.append('<tr><td>%s</td>%s</tr>' % (esc(label), ''.join('<td>%s</td>' % c for c in cells)))
    b.append('</tbody></table></div><p class="dim">Each cell: how many per 100 and its 95% range across <b>players</b> '
             '(the one to trust: it treats all of one player\'s demos as one piece of evidence); underneath, the narrower '
             'range you would get by wrongly treating every group as independent, then how many groups and players it '
             'rests on. "No baseline" = no other players with enough data to compare against '
             'once this player is held out; those groups are left out rather than counted as not caught. Treat cells '
             'resting on fewer than 10 players as rough.</p>')
    return ''.join(b)


def trigger_section(done, fits, D):
    """Triggerbot checks in detail: opportunities, rates, and catch / false-alarm rates by number of demos."""
    esc = D.esc
    b = ['<h2>Triggerbot, older method (kept for comparison)</h2>',
         '<div class="note">A triggerbot fires for the player when the crosshair touches an enemy. Two checks look for it. '
         '<b>Leading edge:</b> on fast-swipe rail hits, did the shot leave in the first quarter of the enemy\'s width? Human '
         'click timing lands there about 1 time in 4; a triggerbot lands there most of the time. <b>Crossings:</b> when '
         'the crosshair swept across an enemy with the rail loaded, did it fire? People fire on most of these too '
         '(they are usually deliberate flicks), so this check is weaker. Below: how many chances each demo gives, the '
         'rates, and how often a simulated triggerbot is flagged as more demos are pooled.</div>']
    if not done:
        return ''.join(b)
    rng = random.Random(3)

    def tot(var, key):
        k = sum(x['res'][var][key][0] for x in done)
        n = sum(x['res'][var][key][1] for x in done)
        return k, n
    # opportunities per demo
    rows = []
    for key, lab in (('edge', 'Fast-swipe rail hits (leading-edge check)'), ('cross', 'Fast rail crossings')):
        ns = sorted(x['res']['normal'][key][1] for x in done)
        mn = next(x[3] for x in D.SIGNALS if x[0] == key)
        rows.append('<tr><td>%s</td><td>%.1f</td><td>%d</td><td>%d%%</td><td>%d%%</td><td>%d</td></tr>' % (
            esc(lab), float(np.mean(ns)), int(np.median(ns)), round(100 * sum(1 for n in ns if n == 0) / len(ns)),
            round(100 * sum(1 for n in ns if n >= 5) / len(ns)), mn))
    b.append('<h3>Chances per demo</h3><div class="tbl"><table><thead><tr><th>Event</th><th>Average per demo</th>'
             '<th>Median</th><th>Demos with none</th><th>Demos with 5+</th><th>Needed before a player is scored</th>'
             '</tr></thead><tbody>%s</tbody></table></div>' % ''.join(rows))
    # rates
    rows = []
    for var in ('normal', 'triggerbot', 'triggerbot_d'):
        cells = []
        for key in ('edge', 'cross'):
            k, n = tot(var, key)
            cells.append('%s <span class="dim">(%d of %d)</span>' % ('%.0f%%' % (100.0 * k / n) if n else '-', k, n))
        rows.append('<tr><td>%s</td><td>%s</td><td>%s</td></tr>' % (esc(LABEL[var]), cells[0], cells[1]))
    b.append('<h3>Rates, all simulated demos together</h3><div class="tbl"><table><thead><tr><th></th><th>Leading-edge '
             'share of fast-swipe hits</th><th>Crossings fired on</th></tr></thead><tbody>%s</tbody></table></div>'
             % ''.join(rows))
    # catch and false-alarm rates by pool size
    rows = []
    for size in POOL_SIZES:
        if size > len(done):
            continue
        groups = [rng.sample(done, size) for _ in range(min(200, max(20, len(done) * 4)))] if size > 1 else [[x] for x in done]
        cells = []
        for var in ('normal', 'triggerbot', 'triggerbot_d'):
            sc = [score_sim(pool([x['res'][var] for x in g]), fits, D) for g in groups]
            flagged = sum(1 for _, t, _ in sc if t in ('High', 'Elevated'))
            scored = sum(1 for s, _, _ in sc if 'edge' in s or 'cross' in s)
            cells.append('%d%% <span class="dim">(%d of %d)</span>' % (round(100 * flagged / len(sc)), flagged, len(sc)))
            if var == 'normal':
                cells.append('%d%%' % round(100 * scored / len(sc)))
        rows.append('<tr><td>%d</td><td>%s</td></tr>' % (size, '</td><td>'.join(cells)))
    b.append('<h3>Flagged Elevated or High, by number of demos pooled</h3><div class="tbl"><table><thead><tr>'
             '<th>Demos per player</th><th>False alarms (no cheat)</th><th>Triggerbot checks able to score</th>'
             '<th>Instant triggerbot caught</th><th>Delayed triggerbot caught</th></tr></thead><tbody>%s</tbody></table>'
             '</div><p class="dim">Older method: groups mix demos from different players and overlap (the same demo can appear '
             'in many groups), so these rates are less independent than the test above. '
             'Each group is scored as one player, with the same allowance for testing many checks as the dashboard '
             'uses. "Able to score" = the group had enough fast-swipe hits or crossings for a triggerbot check to be '
             'judged at all.</p>' % ''.join(rows))
    return ''.join(b)


if __name__ == '__main__':
    main()
