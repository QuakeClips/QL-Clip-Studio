"""Review-priority dashboard: how unusual each player is, in plain language.

For each signal we fit how much players genuinely differ (a beta-binomial model across all players with enough data),
then ask: how often would a randomly chosen regular player, over this many shots, do at least this well?
That is the "chance" shown. It is NOT the chance someone is cheating; there are no confirmed cheaters to calibrate
against yet. It is a measure of how far outside normal play a result is, accounting for sample size and skill spread.
"""
import html, math

SIGNALS = [
    # key, hits field, tries field, min tries, kind, label, phrase, explanation
    ('edge', 'edge_k', 'edge_n', 8, 'Triggerbot pattern', 'Fires at the leading edge on fast swipes',
     'fires at the very edge of the target on fast-swipe rail hits',
     'Where inside the target the shot fired during a fast swipe. Random human click timing puts about 1 in 4 '
     'shots in the leading quarter; a triggerbot, which fires the moment the crosshair touches, lands there most '
     'of the time (one game frame of delay moves some shots further in).'),
    ('cross', 'cr_f', 'cr_n', 10, 'Triggerbot pattern', 'Fires when sweeping across an enemy',
     'fires when the crosshair sweeps across an enemy with the rail loaded',
     'Every time the crosshair swept onto an enemy at 150+ deg/s with the rail ready. People often hold fire; '
     'a triggerbot fires nearly every time.'),
    ('snap', 'fl_c', 'fl_n', 10, 'Aimbot pattern', 'Fast flicks that stop dead-center',
     'stops fast flicks dead-center on an enemy',
     'Flicks of 250+ deg/s that stop near an enemy. People land slightly off and correct; a snap aimbot lands '
     'in the center of the hitbox with no correction.'),
    ('wall', 'wall_k', 'wall_n', 8, 'Wallhack pattern', 'Follows enemies through walls',
     'keeps the crosshair on moving enemies while they are hidden behind walls',
     'Times a lone enemy stayed behind walls and moving near the crosshair for at least a second (ignoring the first '
     'half second after they disappeared), and how often the crosshair followed them for a full second without a '
     'break while they moved. Short coincidences do not count. Sound and map knowledge explain some of this; following them through '
     'changes of direction is much harder to explain.'),
    ('wallx', 'wallx_k', 'wallx_n', 8, 'Wallhack pattern', 'Follows enemies through walls (seen in others\' demos)',
     'keeps their aim on moving enemies hidden behind walls, as recorded in other players\' demos',
     'Same check as above, measured from other players\' demos, where this player\'s aim is recorded rounded to whole '
     'degrees. Uses a slightly looser on-target zone and has its own baseline. Available for almost every player.'),
    ('crosssg', 'crsg_f', 'crsg_n', 10, 'Triggerbot pattern', 'Shotgun fires when sweeping across an enemy',
     'fires the shotgun when the crosshair sweeps across an enemy',
     'Same test as the rail crossing check, for the shotgun: every time the crosshair swept onto an enemy at 150+ '
     'deg/s with the shotgun ready, did it fire within 75 ms?'),
    ('lead', 'lead_k', 'lead_n', 15, 'Aimbot pattern', 'Rockets and plasma aimed at the exact predicted spot',
     'aims rockets and plasma at the exact spot a moving enemy will be',
     'Rocket and plasma shots at an enemy moving sideways, where hitting needs a lead of at least 3 degrees. Counts '
     'shots aimed within 20% of the exact lead (and within 1 degree). People lead roughly; a prediction aimbot '
     'leads exactly. Experimental.'),
    ('wallq', 'wallq_k', 'wallq_n', 6, 'Wallhack pattern', 'Follows silent enemies through walls',
     'keeps the crosshair on hidden, moving enemies who made no sound they could hear',
     'Same as the through-wall check, but only counting enemies who made no sound within hearing range (about 1,330 '
     'units) from 2 seconds before. Rebuilt from every footstep, jump, landing, shot and pain sound in the demo. '
     'Removes the most common innocent explanation: hearing them.'),
    ('preaim', 'pre_k', 'pre_n', 15, 'Wallhack pattern', 'Pre-aims where hidden enemies reappear',
     'already has the crosshair where a hidden enemy is about to appear',
     'Enemies hidden for 1.5 s or more who then came into view: was the crosshair already on the spot where they '
     'appeared, just before they could be seen? Map knowledge explains some of this (the baseline covers it); '
     'a wallhacker does it far more often. In testing: real players 1-3%, simulated wallhack 35-40%.'),
    ('preaimq', 'preq_k', 'preq_n', 8, 'Wallhack pattern', 'Pre-aims silent enemies\' reappearance',
     'pre-aims where a hidden enemy will appear even when that enemy made no sound they could hear',
     'The pre-aim check limited to enemies who made no sound within hearing range for 2 seconds before appearing. '
     'People pre-aim better when they can hear someone coming; a wallhacker does not need the sound.'),
    ('wallshot', 'ws_k', 'ws_n', 10, 'Wallhack pattern', 'Shoots at enemies hidden behind walls',
     'fires with the aim on an enemy hidden behind a wall, with no visible enemy to explain the shot',
     'Shots fired while a hidden enemy was in front of the player and no visible enemy was near the crosshair '
     '(enemies seen in the last half second are left out: firing where someone just ducked is normal). How often '
     'was the aim on the hidden enemy? Pre-firing doors and corners is normal and covered by the baseline. In '
     'testing: real players 0-8%, simulated wallhack 65-90%.'),
    ('wallshotq', 'wsq_k', 'wsq_n', 6, 'Wallhack pattern', 'Shoots at silent enemies hidden behind walls',
     'fires at hidden enemies who made no sound they could hear',
     'The previous check limited to hidden enemies who made no sound within hearing range for 2 seconds.'),
    ('facing', 'face_k', 'face_n', 30, 'Wallhack pattern', 'Faces the hidden enemy in 1v1s',
     'keeps facing the lone enemy while that enemy is hidden behind walls, in 1v1 situations',
     'Duels, and Clan Arena or Arena Kings rounds once one player per side is left: every second the lone enemy '
     'is hidden behind walls, is the enemy within 30 degrees of where the player is looking? People wander, check '
     'items and get turned around; a wallhacker keeps turning toward the enemy. Works from any demo (rough aim is '
     'enough), compared with players in the same mode. Experimental.'),
    ('aware', 'aware_k', 'aware_n', 8, 'Wallhack pattern', 'Rarely caught off guard in 1v1s',
     'had the enemy in view when that enemy started an exchange, in 1v1 situations',
     'In 1v1 situations, each time the lone enemy landed the first hit of an exchange: was the enemy within the '
     'player\'s view (50 degrees either side) just before? Normal players are regularly caught from behind or the '
     'side; almost never being caught off guard over many 1v1s is hard to explain without knowing where the enemy is. '
     'Experimental.'),
    ('acq', 'acq_k', 'acq_n', 10, 'Aimbot pattern', 'Locks onto enemies the instant they appear',
     'lands the crosshair on enemies (and holds it there) within 150 ms of them coming into view',
     'Enemies who came into view 10+ degrees from the crosshair: how often the crosshair landed on them and held '
     'for 75 ms within 150 ms of first sight. People need to see, react and move, usually 250 ms or more. '
     'In testing: real players 0-8%, simulated aimbot 96%+.'),
    ('peek', 'peek_k', 'peek_n', 8, 'Aimbot pattern', 'Lands on-target shots instantly after a peek',
     'fires an on-target hitscan shot within 200 ms of an enemy coming into view 10+ degrees away',
     'Enemies who came into view 10+ degrees from the crosshair and were then shot on target (rail, LG, shotgun or '
     'machine gun): how often that shot came within 200 ms of first sight. Seeing, flicking 10+ degrees and firing '
     'on target that fast is beyond normal human speed. Network delay is not counted.'),
]
TRACKS = {
    'track': ('_tr', 'Aimbot pattern', 'Lightning gun follows targets instantly', 'follows targets with the lightning gun',
              'How quickly the crosshair follows a target\'s own sideways movement while firing the lightning gun. People '
              'trail by roughly 100-200 ms; an aimbot follows with almost no delay. Experimental.'),
    'trackmg': ('_trmg', 'Aimbot pattern', 'Machine guns follow targets instantly', 'follows targets with the MG or HMG',
                'Same test as the lightning gun one, while firing the machine gun or heavy machine gun. Experimental.'),
}
TRACK = ('track',) + TRACKS['track'][1:3] + TRACKS['track'][4:]
GRID = ('grid', 'Aimbot pattern', 'Aim moves the mouse could not make',
        'makes aim moves onto enemies that their mouse could not produce',
        'A mouse turns the view in whole steps (sensitivity x m_yaw per mouse count), so every move lands on the '
        'player\'s own grid. An aimbot that sets the view angle directly lands between grid lines. Each weapon\'s grid '
        'is learned from moves that are not on an enemy, and weapons whose grid is unclear (per-weapon or zoom '
        'sensitivity, mouse acceleration) are left out. Slow moves onto enemies are compared with the same player\'s '
        'other moves with the same weapon at the same speed, and only 3x their normal rate counts.')
GRID_MIN = 150
TRACK_MIN = 1000
MIN_EFFECT = 0.05
TIERS = [(0.001, 'High', 'bad'), (0.01, 'Elevated', 'warn'), (0.05, 'Watch', 'watch'), (1.01, 'Normal', 'good')]

DASH_CSS = """
.pill.warn{border-color:var(--warn);color:var(--warn)}.pill.watch{border-color:var(--link);color:var(--link)}
.prio{display:grid;gap:10px;margin:12px 0}
.pcard{background:var(--panel);border:1px solid var(--line);border-radius:8px;padding:12px 14px;display:grid;
grid-template-columns:34px 1fr;gap:4px 12px}
.pcard .rk{font-size:20px;font-weight:700;color:var(--muted);grid-row:span 3}
.pcard .nm{font-size:16px;font-weight:600}.pcard .hl{color:var(--text)}
.sigs{display:flex;flex-wrap:wrap;gap:6px;margin-top:4px}
.sig{background:var(--panel2);border:1px solid var(--line);border-radius:6px;padding:4px 8px;font-size:12px;min-width:170px}
.sig b{display:block;font-size:13px}.sig.bad{border-color:var(--bad)}.sig.warn{border-color:var(--warn)}.sig.watch{border-color:var(--link)}
.pbar{height:6px;background:var(--line);border-radius:3px;margin-top:4px;overflow:hidden}.pbar>i{display:block;height:100%;background:var(--accent)}
"""


def esc(x):
    return html.escape(str(x))


def lbeta(a, b):
    return math.lgamma(a) + math.lgamma(b) - math.lgamma(a + b)


def bb_sf(k, n, a, b):
    """P(X >= k) for X ~ BetaBinomial(n, a, b)."""
    if k <= 0:
        return 1.0
    if k > n:
        return 0.0
    base = math.lgamma(n + 1) - lbeta(a, b)
    total, peak = 0.0, 0.0
    for j in range(k, n + 1):
        lp = base - math.lgamma(j + 1) - math.lgamma(n - j + 1) + lbeta(j + a, n - j + b)
        t = math.exp(lp)
        total += t
        peak = max(peak, t)
        if t < peak * 1e-12 and j > k + 10:
            break
    return min(1.0, total)


def loo_fit(players, me, hk, nk, mn):
    pairs = [(round(P[hk]), round(P[nk])) for P in players.values() if P is not me and P[nk] >= 1]
    f = fit([x for x in pairs if x[1] >= mn])
    if f is None and sum(n for _, n in pairs) >= mn:
        m = min(max(sum(k for k, _ in pairs) / sum(n for _, n in pairs), 0.01), 0.99)
        f = (m * 50, (1 - m) * 50)
    return f


def fit(pairs):
    """Method-of-moments beta fit across players: mean rate and the real spread between players."""
    pairs = [(k, n) for k, n in pairs if n > 0]
    if len(pairs) < 5:
        return None
    N = sum(n for _, n in pairs)
    m = sum(k for k, _ in pairs) / N
    w = [n / N for _, n in pairs]
    var_obs = sum(wi * (k / n - m) ** 2 for wi, (k, n) in zip(w, pairs))
    var_noise = sum(wi * m * (1 - m) / n for wi, (k, n) in zip(w, pairs))
    s2 = max(var_obs - var_noise, 1e-5)
    ab = max(m * (1 - m) / s2 - 1, 2.0)
    return m * ab, (1 - m) * ab


def chance_text(p):
    if p >= 0.1:
        return '%.0f%%' % (100 * p)
    inv = 1 / max(p, 1e-12)
    for step in (1, 5, 10, 50, 100, 500, 1000, 5000, 10000, 100000, 1000000):
        if inv < step * 20:
            return '1 in %s' % format(int(round(inv / step) * step), ',')
    return 'under 1 in a million'


def _p_txt(p):
    return ('%.3f' % p) if p >= 0.001 else ('%.1e' % p)


def tier(padj):
    for thr, name, cls in TIERS:
        if padj < thr:
            return name, cls
    return 'Normal', 'good'


MIN_TRUSTED = 8          # trusted/cleared players with enough data before they become the baseline for a signal
MAP_SIGNALS = ('wall', 'wallq', 'wallx', 'preaim', 'preaimq', 'wallshot', 'wallshotq')
MAP_SHRINK = 50          # map/mode rates are pulled toward the overall rate until they have this many tries
BASE_STATUSES = ('trusted', 'cleared')
LOBBY_SIGNALS = ('wallx',)
# aim-speed checks: what is normal depends on skill, so players are compared with others of a similar QLStats rating
# (the rating only sets the expectation; it is never evidence by itself)
SKILL_SIGNALS = ('edge', 'cross', 'crosssg', 'snap', 'lead', 'acq', 'peek')


def rating_tier(P):
    r = (P.get('online') or {}).get('ratings') or {}
    if not r:
        return None
    k = max(r, key=lambda m: r[m][1])
    v = r[k][0]
    return 'under 1200' if v < 1200 else '1200-1500' if v < 1500 else '1500-1800' if v < 1800 else '1800+'


def _status(P, labels):
    lab = (labels or {}).get(P.get('steam', ''))
    return lab


def _baseline_pop(players, labels, nk, mn):
    """Players whose data sets the baseline for a signal: trusted/cleared ones when there are enough of them,
    otherwise everyone. Confirmed cheaters never count."""
    ok = [P for P in players.values() if P[nk] >= mn and (_status(P, labels) or {}).get('status') != 'cheater']
    tr = [P for P in ok if (_status(P, labels) or {}).get('status') in BASE_STATUSES]
    if len(tr) >= MIN_TRUSTED:
        return tr, 'trusted'
    return ok, 'all'


def _gkey(key, pd):
    """Comparison group of one demo: map and mode for map-dependent checks (wall, pre-aim, wall shots), otherwise
    the mode alone (Clan Arena, Arena Kings, Duel, Instagib CTF... play very differently)."""
    if key in MAP_SIGNALS:
        return (pd.get('map'), pd.get('gt'), pd.get('lobby'))
    return (None, pd.get('gt'), pd.get('lobby') if key in LOBBY_SIGNALS else None,
            pd.get('tier') if key in SKILL_SIGNALS else None)


COVER_MIN_TRIES = 100   # trusted players need this many tries in a comparison group (mode, map...) ...
COVER_MIN_PLAYERS = 3   # ... from at least this many of them, or that group falls back to all players in it


def _map_rates(pop, key):
    """comparison group -> [hits, tries, players] from the baseline population's demos."""
    out = {}
    who = {}
    for P in pop:
        for pd in P.get('per_demo', []):
            k, n = pd.get(key, (0, 0))
            if n:
                gk = _gkey(key, pd)
                r = out.setdefault(gk, [0, 0, 0])
                r[0] += k
                r[1] += n
                who.setdefault(gk, set()).add(P['key'])
    for gk, s in who.items():
        out[gk][2] = len(s)
    return out


def _map_mean(P, key, rates, g, me_in_pop, fb=None):
    """Expected rate for this player given the maps and modes they played (their own demos left out of the rates).
    fb = (all-player rates, their overall rate, player in that population): used for any comparison group where the
    trusted players have too little data. Never borrows from a different mode. Returns (rate, fallback info)."""
    num = den = 0.0
    fb_n, fb_groups = 0, set()
    for pd in P.get('per_demo', []):
        k, n = pd.get(key, (0, 0))
        if not n:
            continue
        gk = _gkey(key, pd)
        K, N, NP = (rates.get(gk) or [0, 0, 0])[:3]
        mine = me_in_pop
        if me_in_pop:
            K, N, NP = K - k, N - n, NP - 1
        gg = g
        if fb is not None and (N < COVER_MIN_TRIES or NP < COVER_MIN_PLAYERS):
            frates, gg, me_in_fb = fb
            K, N = (frates.get(gk) or [0, 0, 0])[:2]
            if me_in_fb:
                K, N = K - k, N - n
            fb_n += n
            fb_groups.add(pd.get('gt') or '?')
        num += n * (K + MAP_SHRINK * gg) / (N + MAP_SHRINK)
        den += n
    return (num / den if den else g), dict(share=fb_n / den if den else 0.0, modes=sorted(fb_groups))


_LABELS = {}


FAMILIES = {'Triggerbot pattern': ('edge', 'cross')}   # independent measurements of the same cheat
FAMILY_MAX_P = 0.05    # each must be at least mildly unusual before they are combined


def combined_family(sigs, m):
    """Fisher-combined chance for checks that measure the same cheat in different ways, when all of them are at
    least mildly unusual. Doubled as a margin, because the checks can share shots and are not fully independent."""
    by = {s_['key']: s_ for s_ in sigs}
    best = None
    for kind, keys in FAMILIES.items():
        ps = [by[k]['p'] for k in keys if k in by]
        if len(ps) != len(keys) or max(ps) > FAMILY_MAX_P:
            continue
        x = 1.0
        for v in ps:
            x *= max(v, 1e-300)
        # Fisher's method; for two p-values the combined chance is x * (1 - ln x)
        pf = x * (1 - math.log(x)) if len(ps) == 2 else x
        pc = min(1.0, 2 * pf)
        c = dict(kind=kind, keys=keys, p=pc, padj=min(1.0, pc * m))
        if best is None or c['padj'] < best['padj']:
            best = c
    return best


def score(players, labels=None):
    """Adds P['score'] to every player with enough data. labels: steam id -> {'status', 'note'} from players.txt."""
    if labels is None:
        labels = _LABELS
    else:
        _LABELS.clear()
        _LABELS.update(labels)
    for P in players.values():
        tier_ = rating_tier(P)
        for pd in P.get('per_demo', []):
            pd['tier'] = tier_
        lab = _status(P, labels)
        P['status'] = lab['status'] if lab else None
        P['status_note'] = lab.get('note', '') if lab else ''
    fits, base = {}, {}
    for key, hk, nk, mn, *_ in SIGNALS:
        pop, mode = _baseline_pop(players, labels, nk, mn)
        base[key] = (pop, mode)
        pairs = [(round(P[hk]), round(P[nk])) for P in pop]
        fits[key] = fit(pairs)
        allp = [(round(P[hk]), round(P[nk])) for P in players.values() if P[nk] >= 1]
        if fits[key] is None and sum(n for _, n in allp) >= mn:
            m = sum(k for k, _ in allp) / sum(n for _, n in allp)   # too few players: pooled rate, mild spread
            m = min(max(m, 0.01), 0.99)
            fits[key] = (m * 50, (1 - m) * 50)
    map_rates = {key: _map_rates(base[key][0], key) for key in fits if fits[key]}
    # where the baseline is trusted players: all players' rates per group, for groups the trusted players don't cover
    fallback = {}
    for key, hk, nk, mn, *_ in SIGNALS:
        if fits[key] and base[key][1] == 'trusted':
            allpop = [P for P in players.values() if P[nk] >= mn and (_status(P, labels) or {}).get('status') != 'cheater']
            K = sum(round(P[hk]) for P in allpop)
            N = sum(round(P[nk]) for P in allpop)
            fallback[key] = (_map_rates(allpop, key), K / N if N else 0.0, allpop)
    # percentiles of shrunk rates
    ranks = {}
    for key, hk, nk, mn, *_ in SIGNALS:
        if not fits[key]:
            continue
        a, b = fits[key]
        vals = sorted((a + P[hk]) / (a + b + P[nk]) for P in players.values() if P[nk] >= mn)
        ranks[key] = vals or [0.0]
    # tracking: continuous "instant follow" index, compared with the baseline players
    tstats = {}
    for tk in TRACKS:
        allt = {k: P[tk] for k, P in players.items() if P.get(tk) and P[tk]['n'] >= TRACK_MIN
                and (_status(P, labels) or {}).get('status') != 'cheater'}
        trt = {k: v for k, v in allt.items() if (_status(players[k], labels) or {}).get('status') in BASE_STATUSES}
        tr = trt if len(trt) >= MIN_TRUSTED else allt
        tvals = sorted(t['instant'] for t in tr.values()) or [0.0]
        t_mean = sum(tvals) / len(tvals)
        t_sd = max(0.05, (sum((x - t_mean) ** 2 for x in tvals) / max(1, len(tvals) - 1)) ** 0.5) if len(tvals) > 2 else 0.12
        tstats[tk] = (tr, tvals, t_mean, t_sd, 'trusted' if tr is trt else 'all')
    t_means = {tk: v[2] for tk, v in tstats.items()}
    scored = 0
    for P in players.values():
        sigs = []
        for key, hk, nk, mn, kind, label, phrase, expl in SIGNALS:
            if P[nk] < mn or not fits[key]:
                continue
            k, n = round(P[hk]), round(P[nk])
            pop, mode = base[key]
            in_pop = any(x is P for x in pop)
            # compare against the baseline without this player, so an extreme player can't shape their own baseline
            if in_pop:
                a, b = fit([(round(x[hk]), round(x[nk])) for x in pop if x is not P]) or fits[key]
            else:
                a, b = fits[key]
            fbinfo = None
            if key in map_rates:
                g = a / (a + b)
                fb = None
                if key in fallback:
                    frates, fg, fpop = fallback[key]
                    fb = (frates, fg, any(x is P for x in fpop))
                m_p, fbinfo = _map_mean(P, key, map_rates[key], g, in_pop, fb)
                m_p = min(max(m_p, 1e-4), 0.999)
                a, b = m_p * (a + b), (1 - m_p) * (a + b)
            p = bb_sf(k, n, a, b)
            typ = a / (a + b)
            small = False
            # with very large samples, tiny differences become "unlikely"; a signal must also be a meaningful step
            # from typical toward "every time". Smaller but very consistent differences are listed separately.
            if k / n - typ < MIN_EFFECT * (1 - typ):
                small = p * 4 < 0.01
                p_raw, p = p, max(p, 0.5)
            else:
                p_raw = p
            a0, b0 = fits[key]
            shrunk = (a0 + k) / (a0 + b0 + n)
            vals = ranks[key]
            pct = 100.0 * sum(1 for v in vals if v < shrunk) / len(vals)
            sigs.append(dict(key=key, kind=kind, label=label, phrase=phrase, k=k, n=n, rate=k / n, typical=typ,
                             p=p, p_raw=p_raw, small=small, pct=pct, top_rank=shrunk >= vals[-1], n_players=len(vals),
                             expl=expl, by_map=key in MAP_SIGNALS,
                             base=('trusted+all' if mode == 'trusted' and fbinfo and fbinfo['share'] > 0 else mode),
                             base_note=_base_note(mode, fbinfo)))
        for tk, (_f, tkind, tlabel, tphrase, texpl) in TRACKS.items():
            t = P.get(tk)
            if not (t and t['n'] >= TRACK_MIN):
                continue
            tr, tvals, t_mean, t_sd, tmode = tstats[tk]
            others = [v['instant'] for k2, v in tr.items() if k2 != P['key']]
            if len(others) > 2:
                om = sum(others) / len(others)
                osd = max(0.05, (sum((x - om) ** 2 for x in others) / (len(others) - 1)) ** 0.5)
            else:
                om, osd = t_mean, t_sd
            z = (t['instant'] - om) / osd
            pz = 0.5 * math.erfc(z / math.sqrt(2))
            sigs.append(dict(key=tk, kind=tkind, label=tlabel, phrase=tphrase, small=False, p_raw=pz,
                             k=None, n=t['n'], rate=None, typical=None, lag=t['lag_ms'], instant=t['instant'], z=z,
                             p=pz, pct=100.0 * sum(1 for v in tvals if v < t['instant']) / len(tvals),
                             top_rank=t['instant'] >= tvals[-1], n_players=len(tvals), expl=texpl, base=tmode))
        g = P.get('grid')
        if g and g['n'] >= (10 if g['kind'] == 'snaps' else GRID_MIN):
            ratios = sorted(x['grid']['k'] / max(x['grid']['e'], 0.5) for x in players.values()
                            if x.get('grid') and x['grid']['n'] >= 10)
            me = g['k'] / max(g['e'], 0.5)
            sigs.append(dict(key='grid', kind=GRID[1], label=GRID[2] + (' (snaps)' if g['kind'] == 'snaps' else ''),
                             phrase=GRID[3], k=g['k'], n=g['n'], rate=g['k'] / g['n'], typical=g['e'] / g['n'], p=g['p'],
                             p_raw=g['p'], small=False, ratio=me,
                             pct=100.0 * sum(1 for v in ratios if v < me) / max(1, len(ratios)),
                             top_rank=bool(ratios) and me >= ratios[-1], n_players=len(ratios), expl=GRID[4],
                             own=True, step=g.get('step'), base='own'))
        if not sigs:
            continue
        scored += 1
        m = len(sigs)
        for s_ in sigs:
            s_['padj'] = min(1.0, s_['p'] * m)
            s_['tier'], s_['cls'] = tier(s_['padj'])
            s_['padj_raw'] = min(1.0, s_['p_raw'] * m)
        top = min(sigs, key=lambda s_: s_['padj'])
        name, cls = tier(top['padj'])
        combo = combined_family(sigs, m)
        padj_all = top['padj']
        if combo and combo['padj'] < top['padj']:
            padj_all = combo['padj']
            name, cls = tier(padj_all)
        ch = chance_text(top['p'])
        if top['key'] in TRACKS:
            what = ('%s after about %.0f ms, with an instant-follow score of %+.2f (players average %+.2f, over %s '
                    'samples).' % (top['phrase'][0].upper() + top['phrase'][1:], top['lag'], top['instant'],
                                   t_means[top['key']], format(top['n'], ',')))
        elif top['key'] == 'grid':
            what = ('%s: %.0f%% of their aim moves onto enemies were off their mouse grid, against %.0f%% for their own '
                    'other moves at the same speed (%s of %s).' % (
                        top['phrase'][0].upper() + top['phrase'][1:], 100 * top['rate'], 100 * top['typical'],
                        format(top['k'], ','), format(top['n'], ',')))
        else:
            what = '%s %.0f%% of the time (typical player %.0f%%, %s of %s).' % (
                top['phrase'][0].upper() + top['phrase'][1:], 100 * top['rate'], 100 * top['typical'],
                format(top['k'], ','), format(top['n'], ','))
        head = what + (' Model-estimated frequency for a typical player (this check alone, before adjusting for the '
                       'number of checks): <b>%s</b>; adjusted p-value %s.' % (ch, _p_txt(top['padj'])) if top['p'] < 0.1 else
                       ' A typical player shows at least this much <b>%s</b> of the time (model-estimated).' % ch)
        if combo and padj_all == combo['padj']:
            head += (' Both triggerbot checks point the same way; together a typical player would show this only '
                     '<b>%s</b> times.' % chance_text(combo['p']))
        for sg in sigs:
            sg['consistency'] = consistency(P, sg, t_means.get(sg['key'], 0.0))
        P['score'] = dict(signals=sigs, padj=padj_all, tier=name, cls=cls, headline=head, top=top, combo=combo,
                          has_trigger=any(s_['kind'] == 'Triggerbot pattern' for s_ in sigs), t_mean=t_means['track'],
                          t_means=t_means, small=[s_ for s_ in sigs if s_.get('small') and s_['padj_raw'] < 0.01])
        P['score']['strength'], P['score']['strength_cls'] = strength(sigs)
    switch_baselines(players, labels)
    BASES.clear()
    BASES.update({k: v[1] for k, v in base.items()})
    BASES.update({k: v[4] for k, v in tstats.items()})
    return scored, fits


BASES = {}


def coverage_html(players, labels):
    """Which checks and modes your trusted players cover, and where comparisons fall back to all players."""
    rows = []
    any_tr = False
    for key, hk, nk, mn, kind, label, *_ in SIGNALS:
        pop, mode = _baseline_pop(players, labels, nk, mn)
        trp = [P for P in pop if mode == 'trusted']
        allp = [P for P in players.values() if P[nk] >= mn and (_status(P, labels) or {}).get('status') != 'cheater']
        tr_rates = _map_rates(trp, key) if trp else {}
        all_rates = _map_rates(allp, key)
        modes = {}
        for gk, (K, N, NP) in all_rates.items():
            gt = gk[1] or '?'
            mo = modes.setdefault(gt, [0, 0, set(), 0])
            mo[1] += N
        for gk, (K, N, NP) in tr_rates.items():
            gt = gk[1] or '?'
            mo = modes.setdefault(gt, [0, 0, set(), 0])
            mo[0] += N
            mo[3] = max(mo[3], NP)
        if mode == 'trusted':
            any_tr = True
        cells = []
        for gt, (tn, an, _, tp) in sorted(modes.items(), key=lambda kv: -kv[1][1])[:6]:
            ok = mode == 'trusted' and tn >= COVER_MIN_TRIES and tp >= COVER_MIN_PLAYERS
            cells.append('%s: %s' % (esc(gt), ('trusted (%s events)' % format(tn, ',')) if ok else
                                     ('<span class="warn">all players, not verified clean</span> (%s trusted events)'
                                      % format(tn, ','))))
        ntr = sum(1 for P in players.values() if P[nk] >= mn and (_status(P, labels) or {}).get('status') in BASE_STATUSES)
        rows.append('<tr><td>%s</td><td>%d of %d needed</td><td>%s</td></tr>' % (
            esc(label), ntr, MIN_TRUSTED, '<br>'.join(cells) or '-'))
    head = ('<h2>Trusted baseline coverage</h2><div class="note">For each check: how many of your trusted or cleared '
            'players have enough data (%d are needed before trusted players become the baseline), and for each game '
            'mode whether the comparison uses trusted players or falls back to all players in that mode. A mode needs '
            '%d+ events from %d+ trusted players; otherwise all players in the same mode are used and labeled "not '
            'verified clean". Modes are never mixed to fill gaps.</div>' % (MIN_TRUSTED, COVER_MIN_TRIES, COVER_MIN_PLAYERS))
    if not any_tr:
        head += ('<p class="dim">No check uses trusted players yet: list them in qla_reports\\players.txt. Until then '
                 'every comparison is against all players.</p>')
    return head + ('<div class="tbl"><table><thead><tr><th>Check</th><th>Trusted players with data</th><th>Per mode'
                   '</th></tr></thead><tbody>%s</tbody></table></div>' % ''.join(rows))


SWITCH_FITS = {}
SWITCH_KEYS = (('swx', 'Moved to the second enemy when it became the closer one'),
               ('swt', 'Locked on tightly after switching (within 0.3 hitbox half-sizes for 300 ms)'),
               ('swg', 'Started moving at the exact moment the second enemy became closer'))
SWITCH_MIN = 10


def _switch_totals(P):
    out = {}
    for key, _ in SWITCH_KEYS:
        k = n = 0
        for pd in P.get('per_demo', []):
            a, b = pd.get(key, (0, 0))
            k, n = k + a, n + b
        out[key] = (k, n)
    return out


def switch_baselines(players, labels=None):
    """Baselines for the experimental target-switching numbers (other players, same rules as the checks)."""
    SWITCH_FITS.clear()
    labels = labels if labels is not None else _LABELS
    tot = {k: _switch_totals(P) for k, P in players.items()}
    for key, _ in SWITCH_KEYS:
        pop = [(k, v[key]) for k, v in tot.items() if v[key][1] >= SWITCH_MIN
               and (_status(players[k], labels) or {}).get('status') != 'cheater']
        tr = [(k, x) for k, x in pop if (_status(players[k], labels) or {}).get('status') in BASE_STATUSES]
        SWITCH_FITS[key] = (tr if len(tr) >= MIN_TRUSTED else pop, 'trusted' if len(tr) >= MIN_TRUSTED else 'all')


def switch_html(P):
    """Experimental section on the player page."""
    import qla_switch as SW
    lst = P.get('switch_list') or []
    if not lst:
        return ''
    S = SW.pool(lst)
    tot = _switch_totals(P)
    b = ['<h2>Target switching <span class="pill watch">Experimental</span></h2><div class="note">While this player '
         'was tracking one enemy, another visible enemy came close to the crosshair. A "nearest target" aimbot jumps to '
         'whichever enemy is closest, at the moment it becomes closest, and then sits exactly on it. People switch less '
         'often, at more varied moments, and less tightly. <b>Not used in the flag level</b> until validation shows it '
         'is reliable. Exact-aim demos only.</div>']
    b.append('<p class="dim">%d opportunities in %d demos (%d more left out as ambiguous: targets overlapping, a target '
             'dying or disappearing); the second enemy became the closer one in %d of them.%s</p>' % (
                 S['n'], S['demos'], S['amb'], S['crossed'],
                 '' if S['vis'] == S['demos'] else ' Visibility was checked in %d of %d demos (map installed).' % (S['vis'], S['demos'])))
    rows = []
    for key, label in SWITCH_KEYS:
        k, n = tot[key]
        pop, mode = SWITCH_FITS.get(key, ([], 'all'))
        others = [x for kk, x in pop if kk != P['key']]
        f = fit(others) if len(others) >= 5 else None
        if n and f:
            a_, b_ = f
            typ = a_ / (a_ + b_)
            p = bb_sf(k, n, a_, b_)
            ch = chance_text(p)
            val = '%.0f%% <span class="dim">vs %.0f%% typical</span>' % (100.0 * k / n, 100 * typ)
        else:
            ch, val = '-', ('%.0f%%' % (100.0 * k / n)) if n else '-'
        rows.append('<tr><td>%s</td><td>%s</td><td>%d of %d</td><td>%s</td></tr>' % (esc(label), val, k, n, ch))
    b.append('<div class="tbl"><table><thead><tr><th>Measure</th><th>Player vs typical</th><th>Count</th><th>Chance '
             '(experimental)</th></tr></thead><tbody>%s</tbody></table></div>' % ''.join(rows))
    sx, er, rv = SW.med(S['sx']), SW.med(S['err']), SW.med(S['rev'])
    fl, rvv = SW.med(S.get('follow') or []), SW.med(S.get('rev_v') or [])
    b.append('<p class="dim">When they did switch: started moving a median of %s the second enemy became closer (sampled '
             'every 25 ms, so +-25 ms); stayed a median of %s hitbox half-sizes from its center for the next 300 ms; '
             'moved with it %s; followed its next sideways change of direction after a median of %s%s.</p>' % (
                 ('%+.0f ms from the moment' % sx) if sx is not None else '- (no timed switches)',
                 ('%.2f' % er) if er is not None else '-',
                 ('%.0f%% as much as it moved' % (100 * fl)) if fl is not None else '(it barely moved)',
                 ('%.0f ms' % rv) if rv is not None else '-',
                 (', and an up-or-down change after %.0f ms' % rvv) if rvv is not None else ''))
    b.append('<p class="dim">In testing, "locked on tightly" only separates bots that aim exactly at the center; bots that '
             'aim off-center or wobble look like real players on it. Switch rate and starting at the crossover held up. '
             'A switch only counts if the aim clearly set off toward the second enemy or then moved with it.</p>')
    exs = sorted(P.get('switch_ex') or [], key=lambda x: abs((x.get('start_vs_x') if x.get('start_vs_x') is not None else 999) - 25))[:8]
    if exs:
        b.append('<p>Switches to look at (slow-motion replays on the demo pages):</p><ul>')
        for x in exs:
            b.append('<li><a href="../demos/%s.html#rpl=%s">%s at %s</a>: from %s to %s, started %s, then within %s '
                     'hitbox half-sizes%s</li>' % (
                         esc(x['slug']), esc(x['key']), esc(x['file'][:50]), esc(x['clock']), esc(x['a']), esc(x['b']),
                         ('%+d ms from the crossover' % x['start_vs_x']) if x.get('start_vs_x') is not None else 'at an untimed moment',
                         ('%.2f' % x['err']) if x.get('err') is not None else '?',
                         (', second enemy in view %.1f s before' % (x['seen_ms'] / 1000.0)) if x.get('seen_ms') else ''))
        b.append('</ul>')
    return ''.join(b)


def BASES_ANY_TRUSTED():
    """Only worth explaining baselines once some check actually uses trusted players."""
    return any(v == 'trusted' for v in BASES.values())


def _base_note(mode, fbinfo):
    """Plain words on what this check was compared against."""
    if mode != 'trusted':
        return 'Compared with all players (not verified clean): fewer than %d trusted players have data for this check.' % MIN_TRUSTED
    if fbinfo and fbinfo['share'] > 0:
        return ('Compared with trusted players, except %d%% of these events (%s), where trusted players had too little '
                'data: those parts were compared with all players in the same mode (not verified clean).' % (
                    round(100 * fbinfo['share']), ', '.join(fbinfo['modes'])))
    return 'Compared with the players you listed as trusted (your word, not a finding).'


def large(s_):
    """A clearly large effect, not just a statistically unlikely one."""
    if s_.get('own'):
        return s_.get('ratio', 0) >= 5
    if s_['key'] in TRACKS:
        return s_.get('z', 0) >= 3.5
    t = s_['typical']
    return s_['rate'] - t >= 0.25 * (1 - t)


def consistency(P, sg, t_mean):
    """In how many of the player's demos (with enough data) is this signal above typical?"""
    above = total = 0
    for pd in P.get('per_demo', []):
        if sg['key'] in TRACKS:
            t = pd.get(sg['key'])
            if t:
                total += 1
                above += t['instant'] > t_mean
        else:
            k, n = pd.get(sg['key'], (0, 0))
            if n >= 3:
                total += 1
                above += (k / n) > sg['typical']
    return above, total


def strength(sigs):
    flagged = [s for s in sigs if s['tier'] != 'Normal']
    strong = [s for s in flagged if s['tier'] in ('High', 'Elevated')]
    kinds = {s['kind'] for s in flagged}
    big = any(large(s) for s in strong)

    def steady(s):
        a, t = s['consistency']
        return t >= 4 and a / t >= 0.6
    # Strong needs agreement (several signals, or one High that repeats across demos) AND at least one large effect,
    # so several weak flags can never add up to a strong case
    if big and ((len(flagged) >= 2 and strong) or any(s['tier'] == 'High' and steady(s) for s in flagged)
                or (len(kinds) >= 2 and strong)):
        return 'Strong', 'bad'
    if strong or len(flagged) >= 2:
        return 'Moderate', 'warn'
    if flagged:
        return 'Weak', 'watch'
    return 'None', 'good'


def no_trigger_text(P):
    if P['fa_n'] >= 50:
        return ('Aim-behavior checks not scored yet: this player has some exact-aim data, but not enough fast swipes, '
                'flicks or lightning gun tracking to judge.')
    return ('No exact-aim data for this player yet, so the aim-behavior checks cannot run. A few spectator demos '
            'following this player would enable them.')


def rank_text(s):
    if s['top_rank']:
        return 'highest of %d player%s' % (s['n_players'], '' if s['n_players'] == 1 else 's')
    return 'higher than %.0f%% of players' % min(s['pct'], 99)


def sig_value(s):
    if s['key'] in TRACKS:
        return '%+.2f <span class="dim">follow score, lag %.0f ms</span>' % (s['instant'], s['lag'])
    if s.get('own'):
        return '%.0f%% <span class="dim">vs %.0f%% their own normal</span>' % (100 * s['rate'], 100 * s['typical'])
    return '%.0f%% <span class="dim">vs %.0f%% typical</span>' % (100 * s['rate'], 100 * s['typical'])


def sig_sample(s):
    if s['key'] in TRACKS:
        return '%s samples' % format(s['n'], ',')
    return '%s of %s' % (format(s['k'], ','), format(s['n'], ','))


def sig_chip(s):
    return ('<div class="sig %s" title="%s"><span class="dim">%s</span><b>%s</b>'
            '%s &middot; chance %s<div class="pbar"><i style="width:%.0f%%"></i></div>'
            '<span class="dim">%s</span></div>' % (
                s['cls'] if s['tier'] != 'Normal' else '', esc(s['expl']), esc(s['label']), sig_value(s),
                sig_sample(s), chance_text(s['p']), s['pct'], rank_text(s)))


RANK = {'Normal': 0, 'Watch': 1, 'Elevated': 2, 'High': 3}


def change_badge(P, prev):
    if not prev:
        return ''
    old = (prev.get('levels') or {}).get(P['key'])
    now = P['score']['tier']
    if old is None:
        return ' <span class="pill bad">NEW</span>' if now != 'Normal' else ''
    if RANK.get(now, 0) > RANK.get(old['tier'], 0):
        return ' <span class="pill warn">&uarr; was %s</span>' % esc(old['tier'])
    if RANK.get(now, 0) < RANK.get(old['tier'], 0):
        return ' <span class="pill good">&darr; was %s</span>' % esc(old['tier'])
    return ''


def dashboard_html(players, slug_of, n_demos, prev=None):
    scored, fits = score(players)
    ranked = sorted((P for P in players.values() if 'score' in P), key=lambda P: P['score']['padj'])
    counts = {t[1]: sum(1 for P in ranked if P['score']['tier'] == t[1]) for t in TIERS}
    n_trig = sum(1 for P in ranked if P['score']['has_trigger'])
    b = ['<h2>Review priority</h2>']
    b.append('<div class="tiles">')
    for k, v in [('Players with enough aim data', scored),
                 ('High', '%d <span class="dim" style="font-size:13px">(~%.1f by luck)</span>' % (counts['High'], scored * 0.001)),
                 ('Elevated', '%d <span class="dim" style="font-size:13px">(~%.0f by luck)</span>' % (counts['Elevated'], scored * 0.009)),
                 ('Watch', '%d <span class="dim" style="font-size:13px">(~%.0f by luck)</span>' % (counts['Watch'], scored * 0.04))]:
        b.append('<div class="tile"><div class="k">%s</div><div class="v">%s</div></div>' % (esc(k), v))
    b.append('</div>')
    b.append('<div class="note"><b>What "chance" means.</b> For each player and each signal: how often would a typical '
             'regular player, given the same number of shots, do at least this well? It accounts for players genuinely '
             'differing in skill. It is <b>not</b> the chance that someone is cheating; there are no confirmed cheaters '
             'to calibrate against yet. Because %d players are checked, a few will look unusual by luck alone (the '
             'counts in grey above), so one moderate result means little. Results that repeat across several signals '
             'and many demos mean much more.<br><br>Only <b>aim behavior</b> is ranked here, never accuracy: being '
             'very accurate is what good players do. <b>About the numbers:</b> the "chance" shown is model-estimated for '
             'one check on its own, before adjusting for the number of checks; the flag level uses the adjusted p-value. '
             'The scored checks are calibrated on simulated data only so far (validation.html); they have not been '
             'validated against independent legitimate-player recordings or controlled assisted recordings. '
             'Players are identified by Steam ID; a name used by more than one account is marked on the Players page. '
             '<a href="players.html">All players, searchable &rarr;</a>  Most signals need exact aim data (the player who recorded a demo, '
             'or whoever a spectator demo follows). The wall check also works from other players\' demos, so it covers '
             'almost everyone on maps found in your Quake Live install. Hover a signal for what it measures.</div>' % scored)
    if prev:
        lv = prev.get('levels') or {}
        new = [P for P in ranked if P['score']['tier'] != 'Normal' and P['key'] not in lv]
        up = [P for P in ranked if P['key'] in lv and RANK.get(P['score']['tier'], 0) > RANK.get(lv[P['key']]['tier'], 0)]
        down = [P for P in ranked if P['key'] in lv and RANK.get(P['score']['tier'], 0) < RANK.get(lv[P['key']]['tier'], 0)]
        b.append('<div class="note"><b>Since the last run</b> (%s, %d demos): %d new flagged player%s, %d moved up, %d moved '
                 'down.%s</div>' % (esc(prev.get('generated', '?')), prev.get('demos', 0), len(new), '' if len(new) == 1 else 's',
                                    len(up), len(down), (' Moved up: ' + ', '.join(esc(P['name']) for P in up[:8]) + '.') if up else ''))
    nb = sum(1 for v in BASES.values() if v == 'trusted')
    b.append('<p class="dim">%s</p>' % (
        'Baselines ("typical player") come from the players you listed as trusted or cleared for %d of %d checks. Nobody has proven that they are clean.' % (nb, len(BASES))
        if nb else 'Baselines ("typical player") come from all players. List trusted players in qla_reports\\players.txt '
        'and, once 8 or more have data for a check, they become its baseline instead.'))
    done = [P for P in ranked if P.get('status') in ('cleared', 'trusted') and P['score']['tier'] != 'Normal']
    b.append('<div class="prio">')
    shown = [P for P in ranked if P['score']['tier'] != 'Normal' and P.get('status') not in ('cleared', 'trusted')][:30] \
        or ranked[:10]
    for i, P in enumerate(shown, 1):
        sc = P['score']
        alias = sorted(P['names'] - {P['name']})
        sigs = sorted(sc['signals'], key=lambda s: s['padj'])
        need = ''
        b.append('<div class="pcard"><div class="rk">%d</div><div class="nm"><a href="players/%s.html">%s</a> '
                 '<span class="pill %s">%s</span> <span class="pill">%s</span> <span class="pill %s">Case: %s</span>%s '
                 '<a href="players/%s.html" style="font-size:13px;font-weight:400">Open investigation &rarr;</a></div>'
                 '<div class="hl">%s <span class="dim">%d demo%s, %s exact-aim rail shots.%s</span>%s</div>'
                 '<div class="sigs">%s</div></div>' % (
                     i, esc(slug_of(P)), esc(P['name']), sc['cls'], sc['tier'], esc(sc['top']['kind']),
                     sc['strength_cls'], sc['strength'] + '</span>' + change_badge(P, prev) + status_pill(P) + '<span>',
                     (' <span class="dim">aka %s</span>' % esc(', '.join(alias[:4]))) if alias else '', esc(slug_of(P)),
                     sc['headline'], P['demos'], '' if P['demos'] == 1 else 's', format(P['fa_n'], ','),
                     (' QLStats: %s.' % esc(rating_text(P))) if rating_text(P) else '', need,
                     ''.join(sig_chip(s) for s in sigs)))
    b.append('</div>')
    if done:
        b.append('<details><summary>Cleared or trusted players who are still flagged (%d)</summary><p class="dim">'
                 'Listed in qla_reports\\players.txt as trusted or cleared, so they are left off the review list. '
                 'That is somebody\'s word and no proof, so a flag here can be a false alarm or not.</p><ul>%s</ul>'
                 '</details>' % (len(done), ''.join('<li><a href="players/%s.html">%s</a> %s, %s</li>' % (
                     esc(slug_of(P)), esc(P['name']), status_pill(P), esc(P['score']['top']['label']))
                     for P in done)))
    small = [(P, s_) for P in ranked for s_ in P['score'].get('small', []) if P.get('status') not in ('cleared', 'trusted')]
    if small:
        small.sort(key=lambda x: x[1]['p_raw'])
        b.append('<h2>Small but consistent differences</h2><p class="dim">Differences too small to count toward a flag '
                 '(less than 5%% of the way from typical to "every time"), but steady enough over a large sample that '
                 'chance alone rarely produces them. Usually a strong player or a measurement quirk; listed so nothing '
                 'is hidden for anyone. Weak on their own.</p><div class="tbl"><table><thead><tr><th>Player</th>'
                 '<th>Check</th><th>Player vs typical</th><th>Sample</th><th>Chance</th></tr></thead><tbody>%s'
                 '</tbody></table></div>' % ''.join(
                     '<tr><td><a href="players/%s.html">%s</a></td><td style="text-align:left">%s</td><td>%.1f%% vs '
                     '%.1f%%</td><td>%s of %s</td><td>%s</td></tr>' % (
                         esc(slug_of(P)), esc(P['name']), esc(s_['label']), 100 * s_['rate'], 100 * s_['typical'],
                         format(s_['k'], ','), format(s_['n'], ','), chance_text(s_['p_raw'])) for P, s_ in small[:40]))
    return '\n'.join(b)


def status_pill(P):
    st = P.get('status')
    if not st:
        return ''
    lab, cls = {'trusted': ('Trusted', 'good'), 'cleared': ('Cleared', 'good'), 'review': ('Under review', 'warn'),
                'cheater': ('Confirmed cheater', 'bad')}[st]
    return ' <span class="pill %s" title="%s">%s</span>' % (cls, esc(P.get('status_note') or ''), lab)


INV_CSS = """
.case{background:var(--panel);border:1px solid var(--line);border-radius:8px;padding:14px 16px;margin:12px 0}
.case p{margin:6px 0}.why li{margin:6px 0}
.ev{display:grid;grid-template-columns:repeat(auto-fit,minmax(340px,1fr));gap:12px;margin:10px 0}
.evc{background:var(--panel);border:1px solid var(--line);border-left:3px solid var(--bad);border-radius:6px;padding:10px 12px}
.evc video{width:100%;border-radius:6px;margin-top:8px;background:#000}
.mini{display:inline-block;height:8px;background:var(--accent);border-radius:4px;vertical-align:middle}
.mini.lo{background:var(--muted)}
.idg{display:grid;grid-template-columns:repeat(auto-fit,minmax(300px,1fr));gap:12px;margin:10px 0}
.idc{background:var(--panel);border:1px solid var(--line);border-radius:8px;padding:10px 14px}
.idc h3{margin:2px 0 8px;font-size:14px}.idc table{width:100%;table-layout:auto}
.idc .kv td{white-space:normal!important;text-align:left!important;word-break:break-word;vertical-align:top}
.idc .kv td:first-child{color:var(--muted);width:40%}
.names{max-height:260px;overflow:auto;font-size:13px;line-height:1.7}
.names span{display:inline-block;background:var(--bg);border:1px solid var(--line);border-radius:4px;padding:0 6px;margin:2px}
.lk{border-left:3px solid var(--line);padding:6px 10px;margin:6px 0;background:var(--panel);border-radius:4px}
.lk.alt{border-left-color:var(--bad)}.lk.unk{border-left-color:#d9a400}.lk.diff{border-left-color:var(--muted)}
"""

SIG_UNIT = {'edge': 'fast-swipe hits', 'cross': 'fast crossings', 'snap': 'fast flicks', 'track': 'LG samples',
            'trackmg': 'MG/HMG samples', 'crosssg': 'shotgun crossings', 'lead': 'rocket/plasma lead shots',
            'grid': 'aim moves onto enemies (needs a clear mouse grid)',
            'wallq': 'silent hidden-enemy episodes', 'preaim': 'enemy reappearances', 'preaimq': 'silent reappearances',
            'acq': 'enemies appearing 10+ deg away', 'peek': 'peek shots',
            'wallshot': 'shots with a hidden enemy in front', 'wallshotq': 'shots at silent hidden enemies',
            'facing': 'seconds with a hidden lone enemy (1v1)', 'aware': '1v1 exchanges started by the enemy',
            'wall': 'hidden-enemy episodes', 'wallx': 'hidden-enemy episodes (from others\' demos)'}


def summary_text(P, sc):
    flagged = [s for s in sc['signals'] if s['tier'] != 'Normal']
    name = esc(P['name'])
    if not flagged:
        return '<p>%s shows no unusual aim behavior in the data so far.</p>' % name
    parts = []
    top = min(flagged, key=lambda s: s['padj'])
    a, t = top['consistency']
    parts.append('<p><b>%s</b> is flagged for a <b>%s</b>: %s</p>' % (name, esc(top['kind'].lower()), sc['headline']))
    if t:
        parts.append('<p>Across demos, this signal is above typical in <b>%d of %d</b> demos with enough data. %s</p>' % (
            a, t, 'That consistency points to a habit or a tool rather than one good night.' if t >= 4 and a / t >= 0.6
            else 'It is not consistent across demos yet, so a few games may be driving it.' if t >= 4
            else 'There are too few demos to judge consistency yet.'))
    others = [s for s in flagged if s is not top]
    normal = [s for s in sc['signals'] if s['tier'] == 'Normal']
    if others:
        parts.append('<p>Also unusual: %s.</p>' % '; '.join('%s (%s, chance %s)' % (
            esc(s['label'].lower()), s['tier'], chance_text(s['p'])) for s in others))
    if normal:
        parts.append('<p class="dim">Normal: %s.</p>' % ', '.join(esc(s['label'].lower()) for s in normal))
    parts.append('<p>Case strength: <span class="pill %s">%s</span> %s</p>' % (
        sc['strength_cls'], sc['strength'], {
            'Strong': 'Several independent signals, or one very strong and consistent one. Worth a formal review.',
            'Moderate': 'One clear signal, or several mild ones. Watch the evidence clips and gather more demos.',
            'Weak': 'One mild signal. Easily luck at this sample size; keep collecting data.',
            'None': ''}[sc['strength']]))
    return ''.join(parts)


def next_steps(P, sc):
    tips = []
    for s in sc['signals']:
        if s['tier'] != 'Normal' and s['n'] is not None and s['key'] not in TRACKS and s['n'] < 60:
            tips.append('Only %d %s so far for "%s". Around 60+ would make this clear either way.' % (
                s['n'], SIG_UNIT[s['key']], esc(s['label'])))
    have = {s['key'] for s in sc['signals']}
    missing = [SIG_UNIT[k] for k in ('edge', 'cross', 'crosssg', 'snap', 'lead', 'track', 'trackmg', 'grid', 'acq', 'peek',
                                     'wall', 'wallq', 'wallx', 'preaim', 'preaimq', 'wallshot', 'wallshotq', 'facing',
                                     'aware')
               if k not in have]
    if missing:
        tips.append('Not enough data yet for: %s. More demos where this player has exact aim would fill these in.' %
                    ', '.join(missing))
    tips.append('Spectator demos following this player (recorded by the hosts) are the best evidence: they give exact '
                'aim data without relying on the player to submit anything.')
    tips.append('Watch the strongest moments on this page in slow motion and in Quake Live. A triggerbot looks mechanical: '
                'the shot goes off the instant the crosshair touches the target, swipe after swipe.')
    tips.append('Compare against players the community trusts at a similar skill level.')
    return '<ul class="why">%s</ul>' % ''.join('<li>%s</li>' % t for t in tips)


def per_demo_table(P, sg):
    rows = []
    for pd in sorted(P.get('per_demo', []), key=lambda x: x.get('date') or ''):
        if sg['key'] in TRACKS:
            t = pd.get(sg['key'])
            if not t:
                continue
            val, n, above = t['instant'], t['n'], t['instant'] > P['score']['t_means'][sg['key']]
            vtxt = '%+.2f' % val
            w = max(2, min(100, 50 + val * 150))
        else:
            k, n = pd.get(sg['key'], (0, 0))
            if n < 3:
                continue
            val = k / n
            above = val > sg['typical']
            vtxt = '%.0f%% <span class="dim">(%d of %d)</span>' % (100 * val, k, n)
            w = max(2, 100 * val)
        rows.append('<tr><td>%s</td><td><a href="../demos/%s.html">%s</a></td><td>%s</td>'
                    '<td style="text-align:left"><span class="mini%s" style="width:%.0fpx"></span></td></tr>' % (
                        esc((pd.get('date') or '')[:10]), esc(pd['slug']), esc(pd['file']), vtxt,
                        '' if above else ' lo', w * 1.2))
    if not rows:
        return '<p class="dim">No single demo has enough data for this signal.</p>'
    return ('<div class="tbl"><table><thead><tr><th>Date</th><th>Demo</th><th>Value</th><th style="text-align:left">'
            'Above typical in orange</th></tr></thead><tbody>%s</tbody></table></div>' % ''.join(rows))


def monthly_table(P, sg):
    if sg['key'] in TRACKS:
        return ''
    by = {}
    for pd in P.get('per_demo', []):
        m = (pd.get('date') or '')[:7]
        if not m:
            continue
        k, n = pd.get(sg['key'], (0, 0))
        a = by.setdefault(m, [0, 0])
        a[0] += k
        a[1] += n
    rows = [(m, k, n) for m, (k, n) in sorted(by.items()) if n]
    if len(rows) < 2:
        return ''
    out = ''.join('<tr><td>%s</td><td>%.0f%%</td><td>%d</td><td style="text-align:left"><span class="mini%s" '
                  'style="width:%.0fpx"></span></td></tr>' % (m, 100 * k / n, n, '' if k / n > sg['typical'] else ' lo',
                                                              max(2, 120 * k / n)) for m, k, n in rows)
    return ('<h3>Month by month</h3><div class="tbl"><table><thead><tr><th>Month</th><th>Rate</th><th>Tries</th>'
            '<th style="text-align:left"></th></tr></thead><tbody>%s</tbody></table></div>' % out)


def wall_board_html(players, slug_of, n_wall_demos, n_demos):
    rows = [P for P in players.values() if P.get('wall_n', 0) >= 5 or P.get('wallx_n', 0) >= 5]
    b = ['<h2>Through-wall tracking</h2>']
    b.append('<div class="note">How often each player kept their aim on an enemy who was <b>behind walls and '
             'moving</b>, using the real map geometry. The first half second after an enemy disappears is ignored, '
             'because everyone holds their aim there. Only stretches of 1 second or longer count, and a follow needs a '
             'full second on the enemy without a break while they move. <b>Exact aim</b> comes from a player\'s own demo or one '
             'following them. <b>Others\' demos</b> uses how every other demo recorded that player (aim rounded to whole '
             'degrees), so it covers almost everyone. In testing, normal players followed 0-1%% of these episodes; '
             'a simulated wallhack switched on part of the time followed about 57%%. Wall checks ran on %d of %d demos (the rest are on maps not found '
             'in your Quake Live install). During demo playback in Quake Live, <code>r_shownormals 1</code> shows '
             'players through walls.</div>' % (n_wall_demos, n_demos))
    if not rows:
        b.append('<p class="dim">Not enough data yet.</p>')
        return ''.join(b)

    def sig(P, key):
        return next((x for x in (P.get('score') or {}).get('signals', []) if x['key'] == key), None)

    def best_p(P):
        ps = [x['p'] for x in (sig(P, 'wall'), sig(P, 'wallx')) if x]
        return min(ps) if ps else 1.0
    rows.sort(key=lambda P: (best_p(P), -(P.get('wallx_k', 0) + P.get('wall_k', 0))))
    b.append('<div class="tbl"><table><thead><tr><th>Player</th><th>Exact aim: followed</th>'
             '<th>Others\' demos: followed</th><th>Through a direction change</th><th>Longest unbroken track</th>'
             '<th>Chance for a typical player</th></tr></thead><tbody>')
    for P in rows[:40]:
        p = best_p(P)
        name, cls = tier(p)

        def cellx(k, n):
            if n < 1:
                return '<td data-v="-1">-</td>'
            return '<td data-v="%.4f">%d of %d <span class="dim">(%.0f%%)</span></td>' % (k / n, k, n, 100.0 * k / n)
        longest = max(P.get('wall_longest', 0), P.get('wallx_longest', 0))
        b.append('<tr><td><a href="players/%s.html">%s</a></td>%s%s<td>%d</td><td data-v="%d">%.1f s</td>'
                 '<td data-v="%.3g"%s>%s</td></tr>' % (
                     esc(slug_of(P)), esc(P['name']), cellx(P.get('wall_k', 0), P.get('wall_n', 0)),
                     cellx(P.get('wallx_k', 0), P.get('wallx_n', 0)), P.get('wall_rev', 0) + P.get('wallx_rev', 0),
                     longest, longest / 1000.0, p, ' class="hi"' if name in ('High', 'Elevated') else '', chance_text(p)))
    b.append('</tbody></table></div><p class="dim">Top 40 shown, most unusual first. Click a column header to sort.</p>')
    return ''.join(b)


COPY_JS = r"""
(function(){const b=document.getElementById('copyBtn');if(!b)return;b.onclick=async()=>{const t=document.getElementById('sumTxt');
let ok=false;try{await navigator.clipboard.writeText(t.value);ok=true}catch(e){try{t.closest('details').open=true;t.select();ok=document.execCommand('copy')}catch(e2){}}
document.getElementById('copyMsg').textContent=ok?'Copied.':'Select the text below and press Ctrl+C.';}})();
"""


def plain_summary(P, sc, evidence):
    """Plain-text case summary for pasting into Discord or a forum."""
    alias = sorted(P['names'] - {P['name']})
    L = ['**Investigation: %s**' % P['name']]
    if alias:
        L.append('Also played as: %s' % ', '.join(alias[:8]))
    if P.get('steam'):
        L.append('Steam: https://steamcommunity.com/profiles/%s' % P['steam'])
        st = (P.get('online') or {}).get('steam') or {}
        bits = [x for x in [rating_text(P) and 'QLStats ' + rating_text(P),
                            st.get('member_since') and 'account created ' + st['member_since'],
                            st.get('vac_banned') and 'VAC ban on record',
                            st.get('limited') and 'limited Steam account'] if x]
        if bits:
            L.append('Account: ' + ', '.join(bits))
        alts = [x for x in P.get('links') or [] if x['cls'] == 'alt']
        for x in P.get('style_leads') or []:
            L.append('Plays like another account (%s lead): %s (%s)' % (x['level'], ', '.join(x['names'][:2]), x['steam']))
        if alts:
            L.append('Possible second account%s (never seen together, same setup): %s' % (
                '' if len(alts) == 1 else 's', '; '.join('%s (%s)' % (', '.join(x['names'][:2]), x['steam']) for x in alts[:4])))
    L.append('Level: %s | Case strength: %s | %d demo%s' % (sc['tier'], sc['strength'], P['demos'],
                                                            '' if P['demos'] == 1 else 's'))
    L.append('')
    L.append('Signals (chance = how often a typical player shows at least this much):')
    for s_ in sorted(sc['signals'], key=lambda x: x['padj']):
        a, t = s_['consistency']
        if s_['key'] in TRACKS:
            val = 'follow score %+.2f, lag %.0f ms' % (s_['instant'], s_['lag'])
        else:
            val = '%.0f%% vs %.0f%% %s (%d of %d)' % (100 * s_['rate'], 100 * s_['typical'],
                                                      'their own normal' if s_.get('own') else 'typical', s_['k'], s_['n'])
        L.append('- %s: %s, chance %s [%s]%s' % (s_['label'], val, chance_text(s_['p']), s_['tier'],
                                                (', above typical in %d of %d demos' % (a, t)) if t else ''))
    if evidence:
        L.append('')
        L.append('Strongest moments:')
        for ev in evidence[:6]:
            L.append('- %s: %s at %s (target %s)' % (ev['title'], ev['file'], ev['demo_clock'], ev['target']))
    L.append('')
    L.append('Review aid only: these numbers flag unusual aim behavior for a human to check; they are not proof.')
    return '\n'.join(L)


MODE_NAMES = {'ca': 'Clan Arena', 'duel': 'Duel', 'ctf': 'CTF', 'ffa': 'FFA', 'tdm': 'TDM', 'ft': 'Freeze Tag',
              'ad': 'Attack & Defend'}


def rating_text(P):
    """Main QLStats rating, e.g. 'CA 1673 (2,383 games)', or ''."""
    r = (P.get('online') or {}).get('ratings') or {}
    if not r:
        return ''
    k = max(r, key=lambda m: r[m][1])
    return '%s %d (%s games)' % (k.upper(), r[k][0], format(r[k][1], ','))


def identity_html(P, page_of_steam, alts=None, names_of=None):
    sid = P.get('steam', '')
    if not sid.isdigit():
        return ''
    on = P.get('online') or {}
    b = ['<h2>Identity and history</h2><p class="dim">The Steam ID is the only reliable identity in Quake Live: anyone can '
         'type any name. Online data comes from QLStats and Steam and is shown for context only; it never affects '
         'the suspicion level.</p><div class="idg">']
    st = on.get('steam')
    rows = ['<tr><td>Steam ID</td><td>%s</td></tr>' % esc(sid)]
    if st:
        rows.append('<tr><td>Current Steam name</td><td>%s</td></tr>' % esc(st.get('name') or '?'))
        if st.get('member_since'):
            rows.append('<tr><td>Account created</td><td>%s%s</td></tr>' % (
                esc(st['member_since']), (' (%.0f years)' % st['years']) if st.get('years') else ''))
        rows.append('<tr><td>VAC ban on record</td><td>%s</td></tr>' % ('<b>Yes</b>' if st.get('vac_banned') else 'No'))
        if st.get('limited'):
            rows.append('<tr><td>Limited account</td><td><b>Yes</b> (has never spent money on Steam; common for new or '
                        'throwaway accounts)</td></tr>')
        if st.get('private'):
            rows.append('<tr><td>Profile</td><td>Private</td></tr>')
    elif 'steam' in on:
        rows.append('<tr><td>Steam profile</td><td class="dim">Not available</td></tr>')
    g = P.get('grid')
    if g and g.get('step'):
        deg = g['step'] * 360.0 / 65536.0
        rows.append('<tr><td>Mouse step</td><td>%.4f&deg; per count (about %.2f sens at default m_yaw), from %d demo%s'
                    ' with exact aim%s</td></tr>' % (deg, deg / 0.022, g['demos'], '' if g['demos'] == 1 else 's',
                                                     '; moves are bursty, which usually means mouse acceleration'
                                                     if g.get('disp', 1) >= 2.5 else ''))
    su = P.get('setup')
    if su:
        rows.append('<tr><td>In-game setup</td><td>%s</td></tr>' % esc(', '.join(
            '%s %s' % (k, v) for k, v in su.items() if v)))
    rows.append('<tr><td>Links</td><td><a href="https://steamcommunity.com/profiles/%s" target="_blank" rel="noopener">'
                'Steam</a> &middot; <a href="https://qlstats.net/aliases/%s" target="_blank" rel="noopener">QLStats names</a>'
                ' &middot; <a href="https://qlstats.net/player/%s" target="_blank" rel="noopener">QLStats profile</a></td></tr>'
                % (esc(sid), esc(sid), esc(sid)))
    b.append('<div class="idc"><h3>Account</h3><table class="kv">%s</table></div>' % ''.join(rows))
    rat = on.get('ratings') or {}
    if rat:
        rr = ''.join('<tr><td>%s</td><td>%d</td><td>%s</td></tr>' % (esc(MODE_NAMES.get(k, k.upper())), v[0], format(v[1], ','))
                     for k, v in sorted(rat.items(), key=lambda kv: -kv[1][1]) if v[1] > 0)
        b.append('<div class="idc"><h3>QLStats ratings</h3><table><thead><tr><th>Mode</th><th>Rating</th><th>Games</th>'
                 '</tr></thead><tbody>%s</tbody></table></div>' % rr)
    al = on.get('aliases') or []
    seen = set(P['names'])
    if al or seen:
        demo_only = sorted(n for n in seen if n not in {a for a, _ in al})
        chips = ''.join('<span title="first used %s">%s <span class="dim">%s</span></span>' % (esc(d), esc(n), esc(d[:7]))
                        for n, d in al)
        chips += ''.join('<span title="seen in your demos">%s <span class="dim">demos</span></span>' % esc(n) for n in demo_only)
        b.append('<div class="idc"><h3>Names used (%d)</h3><div class="names">%s</div>%s</div>' % (
            len(al) + len(demo_only), chips,
            '<p class="dim" style="margin:6px 0 0">Dates are when QLStats first saw each name.</p>' if al else ''))
    b.append('</div>')
    links = P.get('links') or []
    if links:
        b.append('<h3>Other accounts that used these names</h3><p class="dim">Anyone can use any name, so a shared name '
                 'alone means nothing. Accounts that played in the same match at the same time are different people. A '
                 '"possible second account" has never been seen in a match with this player and uses the same in-game '
                 'setup. That is a lead to check, not proof.</p>')
        for L in links[:15]:
            pg = page_of_steam.get(L['steam'])
            b.append('<div class="lk %s"><b>%s</b>: %s &middot; shared name%s: %s<br><span class="dim">%s. Seen in %d of '
                     'your demos (%d with this player).</span> %s</div>' % (
                         L['cls'], esc(L['verdict']), ('<a href="%s">%s</a>' % (esc(pg), esc(', '.join(L['names'][:3]))))
                         if pg else esc(', '.join(L['names'][:3])), '' if len(L['shared']) == 1 else 's',
                         esc(', '.join(L['shared'][:5])), esc(L['why']), L['demos'], L['both'],
                         '<a href="https://steamcommunity.com/profiles/%s" target="_blank" rel="noopener">Steam</a> &middot; '
                         '<a href="https://qlstats.net/aliases/%s" target="_blank" rel="noopener">QLStats names</a>'
                         % (esc(L['steam']), esc(L['steam']))))
        if len(links) > 15:
            b.append('<p class="dim">...and %d more accounts, all sharing names only.</p>' % (len(links) - 15))
    if alts and names_of:
        b.append(plays_like_html(P, alts, names_of, page_of_steam))
    b.append(change_html(P))
    return ''.join(b)


def change_html(P):
    import qla_change as CH
    c = P.get('change')
    if not c:
        return ''
    b = ['<h3>Changes over time</h3>']
    if c['level']:
        b.append('<div class="note"><b>%s.</b> %s</div>' % (esc(c['level']), esc(CH.describe(c))))
        later = (c['best'].get('later') or [])[:8]
        if later:
            b.append('<p class="dim">Start with the later demos: %s</p>' % ', '.join(
                '<a href="../demos/%s.html">%s</a>' % (esc(s_), esc(s_[:40])) for s_ in later))
    else:
        b.append('<p class="dim">No clear jump in any check across %d dated %s demos (%d comparisons).</p>' % (
            c['demos'], esc(c['mode'] or ''), c['tests']))
    b.append('<p class="dim">Every split between earlier and later demos is tried, and the result allows for that. '
             'Opponents and maps change too, so a change is a reason to look closer, not evidence by itself. Not '
             'used in the flag level.</p>')
    return ''.join(b)


def change_board_html(players, slug_of):
    import qla_change as CH
    rows = [P for P in players.values() if (P.get('change') or {}).get('level')]
    if not rows:
        return ''
    rows.sort(key=lambda P: P['change']['best']['padj'])
    b = ['<h2>Sudden changes</h2><div class="note">Players whose numbers in one check jumped at some point and stayed '
         'higher, compared with their own earlier demos in the same mode. Context for review, not part of the flag '
         'level: a new mouse, new opponents or simply improving can also cause this.</div><div class="tbl"><table>'
         '<thead><tr><th>Player</th><th>Level</th><th>What changed</th></tr></thead><tbody>']
    for P in rows[:25]:
        b.append('<tr><td><a href="players/%s.html">%s</a></td><td>%s</td><td>%s</td></tr>' % (
            esc(slug_of(P)), esc(P['name']), esc(P['change']['level']), esc(CH.describe(P['change']))))
    b.append('</tbody></table></div>')
    return ''.join(b)


def player_page(P, results_by_slug, page_fn, watch_link, evidence=(), page_of_steam=None, alts=None, names_of=None):
    sc = P.get('score')
    b = ['<p class="sub"><a href="../index.html">&larr; Dashboard</a></p>']
    alias = sorted(P['names'] - {P['name']})
    b.append('<h1>Investigation: %s</h1><div class="sub">%s%d demo%s &middot; %s rail shots &middot; %s exact-aim shots%s</div>' % (
        esc(P['name']), ('aka %s &middot; ' % esc(', '.join(alias))) if alias else '', P['demos'],
        '' if P['demos'] == 1 else 's', format(int(P['rail_shots']), ','), format(P['fa_n'], ','),
        (' &middot; <a href="https://steamcommunity.com/profiles/%s" target="_blank" rel="noopener">Steam profile</a>'
         % esc(P['steam'])) if P.get('steam') and P['steam'].isdigit() else ''))
    b.append('<p><b>Steam ID %s</b>%s</p>' % (esc(P.get('steam') or 'not in demo'), (
        ' &middot; <span style="color:var(--warn)">Name%s also used by a different Steam account: %s. Findings here belong to '
        'this Steam ID only.</span>' % ('s' if len(P['shared_names']) > 1 else '', esc(', '.join(P['shared_names']))))
        if P.get('shared_names') else ''))
    if P.get('steam', '').isdigit():
        b.append('<details><summary>%s</summary><p class="dim">To label this player, add one of these lines to '
                 'qla_reports\\players.txt and run the analyzer again (it only takes a moment):</p><pre style="'
                 'background:var(--panel);border:1px solid var(--line);border-radius:6px;padding:8px">%s</pre></details>' % (
                     ('Status: %s%s' % (status_pill(P).strip(), (' (%s)' % esc(P['status_note'])) if P.get('status_note')
                                        else '')) if P.get('status') else 'Mark as reviewed, cleared or trusted',
                     '\n'.join('%s  %s  %s' % (esc(P['steam']), st, nt) for st, nt in
                               (('cleared', 'reviewed, nothing found'), ('review', 'under review'),
                                ('trusted', 'vouched for'), ('cheater', 'confirmed')))))
    if sc:
        b.append('<p><span class="pill %s">%s</span> <span class="pill %s">Case: %s</span></p>' % (
            sc['cls'], sc['tier'], sc['strength_cls'], sc['strength']))
        if sc.get('small'):
            b.append('<div class="note">Small but consistent: %s. These differences are too small to count toward a '
                     'flag, but steady over a large sample. Weak on their own.</div>' % '; '.join(
                         '%s %.1f%% vs %.1f%% typical (%s of %s, chance %s)' % (
                             esc(s_['label'].lower()), 100 * s_['rate'], 100 * s_['typical'], format(s_['k'], ','),
                             format(s_['n'], ','), chance_text(s_['p_raw'])) for s_ in sc['small']))
        b.append('<h2>Case summary</h2><div class="case">%s</div>' % summary_text(P, sc))
        txt = plain_summary(P, sc, evidence)
        b.append('<p><button class="toggle" style="float:none" id="copyBtn">Copy summary for Discord</button> '
                 '<span class="dim" id="copyMsg"></span></p><details><summary>Show the text</summary>'
                 '<textarea id="sumTxt" readonly style="width:100%%;height:220px;background:var(--panel);color:var(--text);'
                 'border:1px solid var(--line);border-radius:6px;padding:8px;font:13px/1.4 ui-monospace,monospace">%s</textarea>'
                 '</details>' % esc(txt))
        b.append('<h2>All aim signals</h2><div class="tbl"><table><thead><tr><th>Signal</th><th>Type</th>'
                 '<th>Player vs typical</th><th>Sample</th><th>Rank</th><th>Chance</th><th>Consistent across demos</th>'
                 '<th>Level</th></tr></thead><tbody>')
        for s in sorted(sc['signals'], key=lambda s: s['padj']):
            a, t = s['consistency']
            note = s.get('base_note') if s.get('base') != 'trusted' or BASES_ANY_TRUSTED() else ''
            b.append('<tr><td>%s<br><span class="dim" style="white-space:normal">%s%s</span></td><td>%s</td><td>%s</td>'
                     '<td>%s</td><td>%s</td><td>%s</td><td>%s</td><td><span class="pill %s">%s</span></td></tr>' % (
                         esc(s['label']), esc(s['expl']),
                         ('<br><i>%s</i>' % esc(note)) if note and BASES_ANY_TRUSTED() else '',
                         esc(s['kind']), sig_value(s), sig_sample(s), rank_text(s),
                         chance_text(s['p']), ('above typical in %d of %d' % (a, t)) if t else '-', s['cls'], s['tier']))
        b.append('</tbody></table></div>')
        if evidence:
            b.append('<h2>Strongest moments</h2><p class="dim">The clearest individual examples of the flagged '
                     'patterns, chosen automatically. Each has a slow-motion replay video and a 7-second clip that '
                     'opens in Quake Live. Hitbox positions are reconstructed and can be off by about 1&deg;. For wall and pre-aim '
                     'moments, "what they could know" lists when the enemy was last in sight and the last sound they '
                     'made within hearing range (sounds are not muffled by walls in this game).</p>'
                     '<div class="ev">')
            for ev in evidence:
                link = watch_link(dict(clip=ev.get('clip'), video=ev.get('video'), gameplay=ev.get('gameplay')))
                b.append('<div class="evc"><b>%s</b><br><span class="dim">%s at %s, target %s%s</span><br>%s%s%s</div>' % (
                    esc(ev['title']), esc(ev['file']), esc(ev['demo_clock']), esc(ev['target']), link, esc(ev['why']),
                    ('<br><span class="dim">What they could know: %s</span>' % esc(ev['cue'])) if ev.get('cue') else '',
                    ('<video controls preload="metadata" src="../%s"></video>' % esc(
                        ('clips/' + ev['gameplay']) if ev.get('gameplay') else ('videos/' + ev['video'])))
                    if ev.get('video') or ev.get('gameplay') else ''))
            b.append('</div>')
        flagged = [s for s in sc['signals'] if s['tier'] != 'Normal'] or sorted(sc['signals'], key=lambda s: s['padj'])[:1]
        b.append('<h2>Consistency across demos</h2>')
        for s in flagged:
            b.append('<h3>%s</h3>' % esc(s['label']) + per_demo_table(P, s) + monthly_table(P, s))
        b.append('<h2>What would strengthen or weaken this case</h2>' + next_steps(P, sc))
    else:
        b.append('<div class="note">%s</div>' % no_trigger_text(P))
    flags = [(r, f) for slug in P['files'] for r in [results_by_slug[slug]] for f in r['flags'] if f['key'] == P['key']]
    b.append('<h2>Flagged moments</h2>')
    if not flags:
        b.append('<p class="dim">None.</p>')
    for r, f in flags:
        b.append('<div class="flag"><b>%s</b> &middot; <a href="../demos/%s.html">%s</a> at %s%s<br>%s</div>' % (
            esc(f['kind']), esc(r['slug']), esc(r['file']), esc(f['demo_clock']), watch_link(f), esc(f['why'])))
    b.append(identity_html(P, page_of_steam or {}, alts, names_of))
    b.append(switch_html(P))
    b.append('<h2>Context: accuracy (not used for ranking)</h2><div class="tbl"><table><thead><tr><th>Measure</th>'
             '<th>Value</th><th>Sample</th></tr></thead><tbody>')
    for label, h, n in [('Rail hit %', P['rail_hits'], P['rail_shots']),
                        ('Long-range rail hit % (1000+)', P['long_h'], P['long_n']),
                        ('Rail hit % during fast swipes', P['fast_h'], P['fast_n']),
                        ('Lightning gun hit %', P['lg_hits'], P['lg_shots'])]:
        b.append('<tr><td>%s</td><td>%s</td><td>%s</td></tr>' % (
            label, ('%.0f%%' % (100.0 * h / n)) if n else '-', format(int(round(n)), ',') if n else '-'))
    b.append('</tbody></table></div>')
    b.append('<h2>Demos</h2><div class="tbl"><table><thead><tr><th>Demo</th><th>Mode</th><th>Map</th><th>Date</th>'
             '<th>Rail shots</th><th>Hit %</th><th>Exact aim</th></tr></thead><tbody>')
    for slug in P['files']:
        r = results_by_slug[slug]
        p = next((x for x in r['players'] if x['key'] == P['key']), None)
        if not p:
            continue
        s = p['rail']
        b.append('<tr><td><a href="../demos/%s.html">%s</a></td><td>%s</td><td>%s</td><td>%s</td><td>%d</td><td>%s</td>'
                 '<td>%s</td></tr>' % (esc(slug), esc(r['file']), esc(r['gametype']), esc(r['map']), esc(r.get('date', '')),
                                      s['shots'], ('%.0f%%' % (100 * s['hits'] / s['shots'])) if s['shots'] else '-',
                                      ('%d:%02d' % (p['full_aim_seconds'] // 60, p['full_aim_seconds'] % 60))
                                      if p['full_aim_seconds'] else '-'))
    b.append('</tbody></table></div>')
    return page_fn('Investigation: ' + P['name'], ''.join(b), DASH_CSS + INV_CSS, COPY_JS)


# ---------------------------------------------------------------------------------------------------------------
# Possible second accounts (v0.9)

def sens_text(s):
    if not s:
        return '<span class="dim">unknown</span>'
    deg = s['q'] * 360.0 / 65536.0
    return '%.4f&deg;/count <span class="dim">(about %.2f sens at default m_yaw; %d demo%s%s)</span>' % (
        deg, deg / 0.022, s['demos'], '' if s['demos'] == 1 else 's', ', varies' if s.get('mixed') else '')


def _acct(sid, names_of, page_of_steam, prefix=''):
    nm = ', '.join(names_of(sid)[:3]) or sid
    pg = page_of_steam.get(sid)
    return ('<a href="%s%s">%s</a>' % (prefix, esc(pg), esc(nm)) if pg else esc(nm)) + \
        '<br><span class="dim">%s</span>' % esc(sid)


def _style_text(x):
    if x['pct'] is None:
        return '-'
    return 'closer than %.1f%% of pairs known to be different people' % (100 * (1 - x['pct']))


def _ping_text(x):
    """Ping of both accounts on the servers both played on (by server name; demos do not identify the physical
    server). Context only: never changes the lead level."""
    p = x.get('ping')
    if not p:
        return '<span class="dim">no shared server with ping data (ping is read from Clan Arena scoreboards only so far)</span>'
    def one(s):
        return '%d ms (%d-%d, %d match%s%s)' % (s['med'], s['lo'], s['hi'], s['n'], '' if s['n'] == 1 else 'es',
                                               (', ' + s['first'] + (' to ' + s['last'] if s['last'] != s['first'] else ''))
                                               if s['first'] else '')
    rows = '<br>'.join('%s: %s vs %s%s' % (esc(h[:28]), one(a), one(b),
                                          (' <i>(%d months apart)</i>' % g) if g and g > 3 else '')
                       for h, a, b, g in p['servers'])
    note = {'different': '<b>Different</b> on the same server name (suggests different locations, unless a VPN or a move)',
            'similar': 'Similar (fits the same location; many players share a region, so not proof)',
            'different, but few matches or months apart': 'Different, but from few matches or months apart (weak)',
            'mixed': 'Mixed', 'too little data': 'Too little data'}.get(p['verdict'], '')
    return note + '<br><span class="dim">' + rows + '<br>Same server name; the demo does not identify the physical server.</span>'


def alts_body(X, names_of, page_of_steam):
    st = X['selftest']
    b = ['<p class="sub"><a href="index.html">&larr; Dashboard</a></p><h1>Possible second accounts</h1>',
         '<div class="note">Pairs of Steam accounts that <b>were never in a match together</b> and play alike. Leads to '
         'check, not proof, and never used in the suspicion score.<br><br><b>Mouse sensitivity</b> is read from exact '
         'view angles (the player who recorded a demo, or whoever a spectator demo follows), so it is only known for '
         'some accounts. A matching, uncommon sensitivity is the strongest evidence here. A different, stable '
         'sensitivity rules a pair out.<br><b>Playstyle</b> combines movement (speed, time in the air), weapon choice, '
         'and fighting distance. "Closer than X%" compares the pair with accounts known to be different people '
         'because they played in the same match at the same time.</div>']
    b.append('<h2>How well this works on your demos</h2><div class="tiles">')
    for k, v in [('Accounts with enough data', X['n_accounts']),
                 ('Known-different pairs', format(X['null_n'], ',')),
                 ('Accounts with a known sensitivity', X['n_sens']),
                 ('Self-test: found own other half first', '%d of %d' % (st['top1'], st['tested']) if st['tested'] else 'not enough data'),
                 ('Self-test: in top 5', '%d of %d' % (st['top5'], st['tested']) if st['tested'] else '-')]:
        b.append('<div class="tile"><div class="k">%s</div><div class="v">%s</div></div>' % (esc(k), v))
    b.append('</div>')
    if X['ctx']['style_ok']:
        b.append('<p class="dim">The self-test passed (players with 4+ demos were split in half, and most halves found '
                 'their own other half first), so playstyle alone can produce a "Possible" lead when the match survives '
                 'a correction for the %d accounts compared.</p>' % X['ctx']['n_cmp'])
    else:
        b.append('<p class="dim">The self-test does not have enough players with 4+ demos yet, or did not pass, so '
                 'playstyle alone does not produce leads. Leads below need a matching mouse sensitivity. This improves '
                 'as you add demos.</p>')
    if X.get('sens_false') is not None:
        b.append('<p class="dim">Among known-different pairs where both sensitivities are known, %.0f%% happen to match. '
                 'That is the rate of coincidental sensitivity matches.</p>' % (100 * X['sens_false']))
    seen, rows = set(), []
    for a, L in X['leads'].items():
        for x in L:
            if not x['level']:
                continue
            pair = tuple(sorted((a, x['steam'])))
            if pair in seen:
                continue
            seen.add(pair)
            rows.append((0 if x['level'] == 'Strong' else 1, x['pct'] or 1, a, x))
    rows.sort(key=lambda r: (r[0], r[1]))
    b.append('<h2>Leads</h2>')
    if not rows:
        b.append('<p class="dim">No leads yet.</p>')
    else:
        b.append('<div class="tbl"><table><thead><tr><th>Account</th><th>Possible second account</th><th>Level</th>'
                 '<th>Mouse sensitivity</th><th>Playstyle</th><th>Ping on shared servers</th><th>Demos</th></tr></thead><tbody>')
        for _, _, a, x in rows:
            sens = ('<b>Same</b>: ' + sens_text(x['sens_a'])) if x['sens'] else \
                (sens_text(x['sens_a']) + '<br>' + sens_text(x['sens_b']))
            if x['sens'] and x.get('sens_share') is not None:
                sens += '<br><span class="dim">%.0f%% of other accounts share it</span>' % (100 * x['sens_share'])
            b.append('<tr><td style="text-align:left">%s</td><td style="text-align:left">%s</td><td><span class="pill %s">'
                     '%s</span></td><td style="text-align:left;white-space:normal">%s</td><td style="white-space:normal">'
                     '%s</td><td style="text-align:left;white-space:normal">%s</td><td>%d / %d</td></tr>' % (
                         _acct(a, names_of, page_of_steam, 'players/'), _acct(x['steam'], names_of, page_of_steam, 'players/'),
                         'bad' if x['level'] == 'Strong' else 'warn', x['level'], sens, _style_text(x), _ping_text(x),
                         X['n_demos'].get(a, 0), x['demos']))
        b.append('</tbody></table></div>')
    return ''.join(b)


def plays_like_html(P, X, names_of, page_of_steam):
    sid = P.get('steam', '')
    if not X or sid not in X['leads']:
        return ''
    L = X['leads'][sid][:3]
    if not L:
        return ''
    b = ['<h3>Plays most like</h3><p class="dim">The accounts with the closest playstyle that were never in a match with '
         'this player. Mouse sensitivity: %s. <a href="../alts.html">How this works</a></p>' % sens_text(X['sens'].get(sid))]
    for x in L:
        cls = 'alt' if x['level'] == 'Strong' else ('unk' if x['level'] else 'diff')
        b.append('<div class="lk %s"><b>%s</b>%s<br><span class="dim">Playstyle %s. Sensitivity: %s.</span></div>' % (
            cls, _acct(x['steam'], names_of, page_of_steam).split('<br>')[0],
            (' <span class="pill %s">%s lead</span>' % ('bad' if x['level'] == 'Strong' else 'warn', x['level']))
            if x['level'] else '', _style_text(x),
            'same' if x['sens'] else ('different' if x['sens'] is False else 'not known for both')))
    return ''.join(b)
