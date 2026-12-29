"""HTML reports for the Quake Live demo analyzer."""
import html, json, math, os, re
import qla_dashboard as D
import qla_aim
import qla_grid
from replay_js import REPLAY_CSS, REPLAY_HTML, REPLAY_JS
from datetime import datetime, timezone

CSS = """
:root{--bg:#0f1115;--panel:#171a21;--panel2:#1e222b;--line:#2a2f3a;--text:#e6e8ec;--muted:#9aa3b2;
--accent:#e8a33d;--good:#5cc28a;--warn:#e8a33d;--bad:#e5615b;--link:#7fb2ff}
:root[data-theme=light]{--bg:#f5f6f8;--panel:#fff;--panel2:#f0f2f5;--line:#dde1e7;--text:#16191f;--muted:#5d6675;
--accent:#b8731a;--good:#1f8a52;--warn:#b8731a;--bad:#c23b35;--link:#1f5fbf}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--text);
font:14px/1.5 system-ui,-apple-system,Segoe UI,Roboto,sans-serif}
a{color:var(--link);text-decoration:none}a:hover{text-decoration:underline}
.wrap{max-width:1200px;margin:0 auto;padding:24px 16px 64px}
h1{font-size:22px;margin:0 0 4px}h2{font-size:16px;margin:32px 0 10px;color:var(--accent);
text-transform:uppercase;letter-spacing:.06em}h3{font-size:15px;margin:20px 0 8px}
.sub{color:var(--muted)}.tiles{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:10px;margin:16px 0}
.tile{background:var(--panel);border:1px solid var(--line);border-radius:8px;padding:10px 12px}
.tile .k{color:var(--muted);font-size:12px}.tile .v{font-size:20px;font-weight:600;font-variant-numeric:tabular-nums}
.note{background:var(--panel);border-left:3px solid var(--accent);padding:10px 14px;border-radius:4px;margin:12px 0;color:var(--muted)}
.tbl{overflow-x:auto;border:1px solid var(--line);border-radius:8px;background:var(--panel)}
table{border-collapse:collapse;width:100%;font-variant-numeric:tabular-nums}
th,td{padding:7px 10px;border-bottom:1px solid var(--line);text-align:right;white-space:nowrap}
th{background:var(--panel2);color:var(--muted);font-weight:600;font-size:12px;cursor:pointer;user-select:none;position:sticky;top:0}
td:first-child,th:first-child{text-align:left}tr:last-child td{border-bottom:0}
.hi{color:var(--bad);font-weight:700}.ok{color:var(--good)}.dim{color:var(--muted)}
.pill{display:inline-block;padding:1px 8px;border-radius:10px;font-size:12px;background:var(--panel2);border:1px solid var(--line)}
.pill.bad{border-color:var(--bad);color:var(--bad)}.pill.good{border-color:var(--good);color:var(--good)}
details{margin:10px 0}summary{cursor:pointer;color:var(--link)}
.flag{background:var(--panel);border:1px solid var(--line);border-left:3px solid var(--bad);border-radius:6px;padding:10px 14px;margin:8px 0}
.bar{height:8px;background:var(--panel2);border-radius:4px;overflow:hidden;min-width:80px}
.bar>i{display:block;height:100%;background:var(--accent)}
.grid2{display:grid;grid-template-columns:repeat(auto-fit,minmax(320px,1fr));gap:16px}
.toggle{float:right;background:var(--panel);color:var(--text);border:1px solid var(--line);border-radius:6px;padding:4px 10px;cursor:pointer}
@media (max-width:600px){.wrap{padding:16px}h1{font-size:19px}}
"""

JS = """
function sortTable(th){const t=th.closest('table'),i=[...th.parentNode.children].indexOf(th),
asc=th.dataset.asc!=='1';th.dataset.asc=asc?'1':'0';const rows=[...t.tBodies[0].rows];
rows.sort((a,b)=>{const x=a.cells[i].dataset.v??a.cells[i].innerText,y=b.cells[i].dataset.v??b.cells[i].innerText;
const nx=parseFloat(x),ny=parseFloat(y);const c=(!isNaN(nx)&&!isNaN(ny))?nx-ny:x.localeCompare(y);return asc?c:-c});
rows.forEach(r=>t.tBodies[0].appendChild(r))}
document.querySelectorAll('th').forEach(th=>th.onclick=()=>sortTable(th));
(function(){const k='qla-theme';let s=null;try{s=localStorage.getItem(k)}catch(e){}
if(s)document.documentElement.dataset.theme=s;const b=document.getElementById('themeBtn');
if(b)b.onclick=()=>{const n=document.documentElement.dataset.theme==='light'?'dark':'light';
document.documentElement.dataset.theme=n;try{localStorage.setItem(k,n)}catch(e){}}})();

(function(){
const css=`.vmodal{position:fixed;inset:0;background:rgba(0,0,0,.78);display:none;align-items:center;justify-content:center;z-index:99;padding:16px}
.vmodal.on{display:flex}.vbox{background:var(--panel,#1b1e24);border:1px solid var(--line,#333);border-radius:10px;padding:12px;max-width:min(1100px,100%);width:100%}
.vbox video{width:100%;max-height:75vh;background:#000;border-radius:6px}.vbar{display:flex;gap:12px;align-items:center;flex-wrap:wrap;margin-top:8px;font-size:13px}
.vbar .sp{flex:1}.vmsg{color:#e8a33d;margin-top:8px;font-size:13px;display:none}.vbar button{cursor:pointer}
.vpath{margin-top:8px;font-size:12px;color:var(--muted,#9aa);user-select:all;word-break:break-all}.dl{font-size:12px}
.vtip{margin-top:6px;font-size:12px;color:var(--muted,#9aa)}`;
const st=document.createElement('style');st.textContent=css;document.head.appendChild(st);
const m=document.createElement('div');m.className='vmodal';m.innerHTML='<div class="vbox"><video controls autoplay playsinline></video>'+
'<div class="vmsg"></div><div class="vpath"></div><div class="vbar"><b class="vt"></b><span class="sp"></span>'+
'<button class="vc">Copy file path</button><button class="reveal vr">Show in folder</button><a class="vd" target="_blank" download>Open the file</a>'+
'<button class="vx">Close (Esc)</button></div><div class="vtip">To share in Discord: Copy file path, click + and Upload a File, '+
'paste into the File name box and press Enter. To save a copy: Open the file, then the video menu (three dots) and Download, '+
'or right-click the video and Save video as.</div></div>';
document.body.appendChild(m);
const v=m.querySelector('video'),msg=m.querySelector('.vmsg'),vt=m.querySelector('.vt'),
vd=m.querySelector('.vd'),vp=m.querySelector('.vpath');
let path='';
function close(){v.pause();v.removeAttribute('src');v.load();m.classList.remove('on')}
m.querySelector('.vx').onclick=close;m.onclick=e=>{if(e.target===m)close()};
document.addEventListener('keydown',e=>{if(e.key==='Escape')close()});
m.querySelector('.vc').onclick=e=>{const b=e.target;const done=()=>{b.textContent='Copied';setTimeout(()=>b.textContent='Copy file path',1500)};
try{navigator.clipboard.writeText(path).then(done,()=>{fallback();done()})}catch(err){fallback();done()}};
function fallback(){const t=document.createElement('textarea');t.value=path;document.body.appendChild(t);t.select();
try{document.execCommand('copy')}catch(e){}t.remove()}
v.onerror=()=>{msg.style.display='block';msg.textContent='This video could not be played. It may not have been made yet (runs with --no-videos skip MP4s; '+
'the next normal run makes them), or it was deleted. File: '+path};
document.addEventListener('click',e=>{const a=e.target.closest('a.mp4');if(!a)return;e.preventDefault();
msg.style.display='none';path=a.dataset.path||a.getAttribute('href');vt.textContent=a.dataset.title||'';
vd.href=a.getAttribute('href');vd.setAttribute('download',path.split(/[\\\\/]/).pop());
vp.textContent='File: '+path;const vr=m.querySelector('.vr');vr.dataset.f=a.dataset.f||'';vr.dataset.n=a.dataset.n||'';
vr.dataset.path=path;v.src=a.getAttribute('href');m.classList.add('on');v.play().catch(()=>{})});
})();

// v0.18.12 Show in folder. Works when the reports were opened with Open Reports.cmd (a helper on this PC only);
// otherwise it copies the file path. It never downloads or copies the video itself.
(function(){
const st=document.createElement('style');st.textContent='button.reveal{font-size:12px;cursor:pointer;margin-left:4px}'+
'.qtoast{position:fixed;left:50%;bottom:24px;transform:translateX(-50%);background:var(--panel,#1b1e24);color:var(--fg,#ddd);'+
'border:1px solid var(--line,#444);border-radius:8px;padding:10px 14px;z-index:200;max-width:min(680px,92vw);font-size:13px;display:none}';
document.head.appendChild(st);
const t=document.createElement('div');t.className='qtoast';document.body.appendChild(t);let th=null;
function toast(x,ms){t.textContent=x;t.style.display='block';clearTimeout(th);th=setTimeout(()=>t.style.display='none',ms||5000)}
function copy(p){try{navigator.clipboard.writeText(p)}catch(e){const a=document.createElement('textarea');a.value=p;
document.body.appendChild(a);a.select();try{document.execCommand('copy')}catch(e2){}a.remove()}}
let tok=null;
async function token(){if(tok)return tok;const r=await fetch('/__qla/session',{cache:'no-store'});if(!r.ok)throw 0;
tok=(await r.json()).token;return tok}
document.addEventListener('click',async e=>{const b=e.target.closest('button.reveal');if(!b)return;e.preventDefault();
const f=b.dataset.f,n=b.dataset.n,p=b.dataset.path||'';if(!f||!n){toast('No video file for this one.');return}
if(!/^https?:$/.test(location.protocol)){copy(p);toast('Show in folder works when the reports are opened with "Open Reports" in '+
'the analyzer folder. The file path was copied instead: '+p,9000);return}
try{const k=await token();const r=await fetch('/__qla/reveal',{method:'POST',headers:{'Content-Type':'application/json',
'X-QLA-Token':k},body:JSON.stringify({folder:f,name:n})});const j=await r.json().catch(()=>({}));
toast(r.ok?'Opened File Explorer with '+n+' selected.':(j.message||'Could not show the file.'),r.ok?3000:9000)}
catch(err){copy(p);toast('The Open Reports helper is not running (it closes with its window). Path copied instead: '+p,9000)}});
})();
"""


def esc(x):
    return html.escape(str(x))


def num(x, fmt='%.0f', dash='-'):
    if x is None or (isinstance(x, float) and math.isnan(x)):
        return dash
    return fmt % x


def pct(h, n):
    return num(100.0 * h / n, '%.0f%%') if n else '-'


def cell(x, fmt='%.0f', cls=''):
    v = '' if x is None or (isinstance(x, float) and math.isnan(x)) else x
    c = ' class="%s"' % cls if cls else ''
    return '<td data-v="%s"%s>%s</td>' % (esc(v if v != '' else -1), c, num(x, fmt))


def page(title, body, extra_css='', extra_js=''):
    return ('<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" '
            'content="width=device-width,initial-scale=1"><title>%s</title><style>%s%s</style></head><body>'
            '<div class="wrap"><button class="toggle" id="themeBtn">Light / dark</button>%s</div><script>%s%s</script>'
            '</body></html>') % (esc(title), CSS, extra_css, body, JS, extra_js)


def js_data(name, obj):
    return 'const %s=%s;' % (name, json.dumps(obj, separators=(',', ':')).replace('</', '<\\/'))


def ms(x):
    return '-' if x is None else '%.0f ms' % x


def binom_z(h, n, p0):
    if not n or p0 <= 0 or p0 >= 1:
        return 0.0
    return (h / n - p0) / math.sqrt(p0 * (1 - p0) / n)


REPORT_DIR = ''   # set by run_analyzer: the full path of qla_reports, so pages can show each video's real location


def video_path(folder, name):
    return os.path.join(REPORT_DIR, folder, name) if REPORT_DIR else 'qla_reports\\%s\\%s' % (folder, name)


def mp4_link(prefix, folder, name, label, title=''):
    """Plays the MP4 in a player on the page, plus a Download link to the file itself."""
    from urllib.parse import quote
    href = '%s%s/%s' % (prefix, folder, quote(name))
    return ('<a class="mp4" href="%s" data-path="%s" data-title="%s" data-f="%s" data-n="%s">%s</a> <a class="dl" href="%s" '
            'target="_blank" download="%s" title="Opens the MP4 file itself: save it with the video menu or right-click, '
            'Save video as">(file)</a> %s' % (href, esc(video_path(folder, name)), esc(title), folder, esc(name), label,
                                             href, esc(name), reveal_button(folder, name, video_path(folder, name))))


def reveal_button(folder, name, path):
    """v0.18.12 Show in folder: opens File Explorer with this exact MP4 selected (needs the reports opened with
    Open Reports.cmd, which runs the local helper qla_view.py; otherwise it copies the path)."""
    return ('<button class="reveal" data-f="%s" data-n="%s" data-path="%s" title="Open File Explorer with this MP4 '
            'selected (for sharing it as is)">Show in folder</button>' % (folder, esc(name), esc(path)))


def watch_link(f, prefix='../'):
    if not f.get('clip'):
        return ''
    name = os.path.splitext(f['clip'])[0]
    out = ' &middot; <a href="steam://run/282440//+demo %s">Watch in Quake Live</a>' % esc(name)
    title = '%s: %s' % (f.get('player') or '', f.get('kind') or f.get('title') or '')
    if f.get('gameplay'):
        out += ' &middot; ' + mp4_link(prefix, 'clips', f['gameplay'], '<b>Gameplay MP4</b>', title)
    if f.get('video'):
        out += ' &middot; ' + mp4_link(prefix, 'videos', f['video'], 'MP4 replay', title)
    return out


def videos_page(results, players, evidence):
    """Every MP4 in one place: flagged moments and investigation evidence, grouped by player, playable in place."""
    import qla_media as MD
    rank = {'High': 0, 'Elevated': 1, 'Watch': 2, 'Normal': 3}
    rows = {}
    for key, items in (evidence or {}).items():
        P = (players or {}).get(key) or {}
        for it in items:
            if it.get('video') or it.get('gameplay'):
                ids = it.get('ids') or {}
                rows.setdefault(key, []).append(dict(src='Investigation', title=it.get('title', ''), target=it.get('target', ''),
                                                     tid=MD.id_text(ids.get('target_id'), ids.get('target_ambiguous')) if ids else '',
                                                     file=it.get('file', ''), slug=it.get('slug', ''), clock=it.get('demo_clock', ''),
                                                     video=it.get('video'), gameplay=it.get('gameplay'), clip=it.get('clip'),
                                                     name=P.get('name', '?')))
    for r in results:
        for f in r['flags']:
            if f.get('video') or f.get('gameplay'):
                ids = MD.flag_ids(r, f)
                rows.setdefault(f.get('key') or f['player'], []).append(dict(
                    src='Flagged moment', title=f['kind'], target=f.get('target', ''), file=r['file'], slug=r['slug'],
                    tid=MD.id_text(ids['target_id'], ids['target_ambiguous']),
                    clock=f['demo_clock'], video=f.get('video'), gameplay=f.get('gameplay'), clip=f.get('clip'),
                    name=f['player']))
    total = sum(len(v) for v in rows.values())
    b = ['<p class="sub"><a href="index.html">&larr; Dashboard</a></p><h1>All videos</h1>',
         '<div class="note">Every MP4 the analyzer made, grouped by player (most serious flag level first). Click '
         '<b>MP4 replay</b> to play it right here (with Copy file path for sharing), or <b>(file)</b> to open the MP4 '
         'file itself and save it. The last column is each file\'s full location: click it once to select it, then '
         'copy; pasting it into Discord\'s upload window uploads the video. '
         '"Watch in Quake Live" opens the game at the moment. Use your browser\'s Find (Ctrl+F) to jump to a player. '
         'Players are grouped by Steam ID, not by name, and every video shows both players\' Steam IDs, so a copied '
         'or shared name cannot put a video under the wrong person.</div>']
    if not total:
        b.append('<p class="dim">No videos yet. Videos are made during a normal run (not with --no-videos) for flagged '
                 'moments and for the strongest moments of flagged players.</p>')
    order = sorted(rows, key=lambda k: (rank.get((((players or {}).get(k) or {}).get('score') or {}).get('tier'), 4),
                                        rows[k][0]['name'].lower()))
    for k in order:
        P = (players or {}).get(k) or {}
        tier = (P.get('score') or {}).get('tier', '')
        link = ('<a href="players/%s.html">%s</a>' % (esc(player_slug(P)), esc(P.get('name') or rows[k][0]['name']))
                if P else esc(rows[k][0]['name']))
        b.append('<h2>%s <span class="dim" style="font-size:14px">Steam ID %s &middot; %s &middot; %d video%s</span></h2>' % (
            link, esc(MD.steam_of_key(k) or 'none'), esc(tier), len(rows[k]), '' if len(rows[k]) == 1 else 's'))
        b.append('<div class="tbl"><table><thead><tr><th>What</th><th>Target (Steam ID)</th><th>Demo</th><th>Demo time</th>'
                 '<th>Watch</th><th>File (to share)</th></tr></thead><tbody>')
        for x in sorted(rows[k], key=lambda x: (x['src'], x['file'], x['clock'])):
            fpath = video_path('videos', x['video']) if x.get('video') else video_path('clips', x['gameplay'])
            b.append('<tr><td>%s<br><span class="dim">%s</span></td><td>%s</td><td><a href="demos/%s.html">%s</a></td>'
                     '<td>%s</td><td>%s</td><td><span class="dim" style="user-select:all;word-break:break-all;font-size:12px">'
                     '%s</span></td></tr>' % (
                         esc(x['title']), esc(x['src']), esc(x['target']) + (
                             '<br><span class="dim">%s</span>' % esc(x['tid']) if x.get('tid') else ''),
                         esc(x['slug']), esc(x['file'][:60]),
                         esc(x['clock']), watch_link(dict(clip=x['clip'], video=x['video'], gameplay=x['gameplay'],
                                                          player=x['name'], kind=x['title']), '').lstrip(' &middot;'),
                         esc(fpath)))
        b.append('</tbody></table></div>')
    return page('All videos', ''.join(b))


PLAY_HELP = ('"Watch in Quake Live" opens the game straight into a short clip of the moment (your browser may ask '
             'to open Steam first). The same clips have double-click shortcuts in the qla_reports\\clips folder.')


def _replay_weapons(r):
    """v0.18.15: validated weapon metadata for this demo's replays (presentation only; {} when unavailable)."""
    if not REPORT_DIR:
        return {}
    try:
        import qla_replaymeta as RM
        return RM.load(REPORT_DIR, r)
    except Exception:
        return {}


def demo_page(r):
    """r is the JSON-able result for one demo."""
    b = []
    b.append('<p class="sub"><a href="../index.html">&larr; All demos and players</a></p>')
    b.append('<h1>%s on %s</h1>' % (esc(r['gametype']), esc(r['map'])))
    b.append('<div class="sub">%s%s</div>' % (esc(r['file']), (' &middot; ' + esc(r['date'])) if r.get('date') else ''))
    if r.get('_others'):
        b.append('<div class="note">The same match was also recorded in: %s. Each player\'s statistics come from '
                 'whichever demo saw them best, so this match counts once for everyone.</div>' % ', '.join(
                     '<a href="%s.html">%s</a>' % (esc(o), esc(o)) for o in r['_others']))
    if r.get('_missing'):
        b.append('<p class="dim">The original demo file is no longer in your demo folder or archive. These results '
                 'are kept, but new checks and new evidence clips can\'t be made from it.</p>')
    v = r.get('validation')
    b.append('<div class="tiles">')
    for k, val in [('Demo length', '%d:%02d' % (r['duration_s'] // 60, r['duration_s'] % 60)),
                   ('Rail shots seen', len(r['shots'])),
                   ('Full-aim players', len(r['full_aim_players'])),
                   ('Flagged moments', len(r['flags'])),
                   ('Hit check agreement', ('%.0f%%' % v['pct']) if v else '-')]:
        b.append('<div class="tile"><div class="k">%s</div><div class="v">%s</div></div>' % (esc(k), esc(val)))
    b.append('</div>')
    b.append('<div class="note"><b>How to read this.</b> Full-aim players (%s) have exact crosshair data: their hits '
             'come from the server and their aim speed is measured. For everyone else, rail hits are worked out from '
             'the rail trail and enemy positions%s. Nothing here is proof of cheating; flagged moments are prompts to '
             'watch the clip.</div>' % (
                 esc(', '.join(r['full_aim_players']) or 'none'),
                 (', which matched the server %.0f%% of the time on shots we could check' % v['pct']) if v else ''))

    b.append('<h2>Flagged moments</h2>')
    if not r['flags']:
        b.append('<p class="dim">None in this demo.</p>')
    replays = r.get('replays') or {}
    import qla_media as MD
    for f in r['flags']:
        k_ = str(f.get('shot_idx'))
        if k_ in replays:
            MD.ensure_mark(replays[k_], r.get('version'), f.get('why', ''), 'wall' if k_[:1] in 'wx' else None)
        ids = MD.flag_ids(r, f)
        f['_ids'] = ids
        clip = watch_link(f)
        rl = (' &middot; <a class="rpl" data-k="%s">Watch slow-motion replay</a>' % f['shot_idx']) if str(
            f.get('shot_idx')) in replays else ''
        vsrc = ('../clips/' + f['gameplay']) if f.get('gameplay') else (('../videos/' + f['video']) if f.get('video') else '')
        vid = ('<video controls preload="metadata" src="%s" style="width:100%%;max-width:720px;margin-top:8px;'
               'border-radius:6px"></video>' % esc(vsrc)) if vsrc else ''
        b.append('<div class="flag"><b>%s</b> <span class="dim">%s</span> &middot; %s%s<br><span class="dim">Demo time %s, '
                 'match clock %s, target %s (%s)%s%s</span><br>%s%s</div>' % (
                     esc(f['player']), esc(MD.id_text(ids['shooter_id'])), esc(f['kind']), rl, esc(f['demo_clock']),
                     esc(f['clock']), esc(f['target']), esc(MD.id_text(ids['target_id'], ids['target_ambiguous'])),
                     ' (kill)' if f['kill'] else '', clip, esc(f['why']), vid))
    if r['flags']:
        b.append('<p class="dim">%s</p>' % PLAY_HELP)

    # slow-motion replay player
    rpm = {}
    flag_idx = {str(f.get('shot_idx')): f for f in r['flags']}
    sw_idx = {x['key']: (p, x) for p in r['players'] for x in (p.get('switch_ex') or [])}
    for k in replays:
        if k in sw_idx:  # target switch (experimental)
            p, x = sw_idx[k]
            sid_b, a_b = MD.target_steam(r, x['b'])
            rpm[k] = dict(title='%s → %s (switched from %s)' % (p['name'], x['b'], x['a']),
                          ids='Shooter %s [%s] \u00b7 Target %s [%s]' % (p['name'], MD.id_text(MD.steam_of_key(p.get('key'))),
                                                                       x['b'], MD.id_text(sid_b, a_b)),
                          sub='Demo time %s · Target switch (experimental) · started %s · orange box: %s, white boxes: other enemies, including %s' % (
                              x['clock'], ('%+d ms from the crossover' % x['start_vs_x']) if x.get('start_vs_x') is not None
                              else 'untimed', x['b'], x['a']))
            continue
        if not k.isdigit():  # through-wall tracking replay
            f = flag_idx.get(k, {})
            ids = f.get('_ids') or {}
            rpm[k] = dict(title='%s \u2192 %s' % (f.get('player', '?'), f.get('target', '?')),
                          ids='Shooter %s [%s] \u00b7 Target %s [%s]' % (
                              f.get('player', '?'), MD.id_text(ids.get('shooter_id')), f.get('target', '?'),
                              MD.id_text(ids.get('target_id'), ids.get('target_ambiguous'))),
                          sub='Demo time %s \u00b7 FLAGGED: %s \u00b7 %s' % (f.get('demo_clock', ''), f.get('kind', ''),
                                                                           f.get('why', '')))
            continue
        sh = r['shots'][int(k)]
        fk = flag_idx.get(k)
        if fk is not None:
            ids = fk.get('_ids') or {}
            ids_txt = 'Shooter %s [%s] \u00b7 Target %s [%s]' % (
                sh['name'], MD.id_text(ids.get('shooter_id')), sh['target_name'] or '?',
                MD.id_text(ids.get('target_id'), ids.get('target_ambiguous')))
        else:
            sid_s, a_s = MD.target_steam(r, sh['name'], sh['t'])
            sid_t, a_t = MD.target_steam(r, sh['target_name'], sh['t'])
            ids_txt = 'Shooter %s [%s] \u00b7 Target %s [%s]' % (sh['name'], MD.id_text(sid_s, a_s),
                                                                sh['target_name'] or '?', MD.id_text(sid_t, a_t))
        rpm[k] = dict(title='%s \u2192 %s' % (sh['name'], sh['target_name'] or '?'), ids=ids_txt,
                      sub='Demo time %s \u00b7 %s \u00b7 %.0f deg/s \u00b7 %s units \u00b7 %s%s' % (
                          sh['demo_clock'], 'hit' if sh['hit'] else 'miss', sh['speed'] or 0,
                          num(sh['dist']), ('on target %s before the shot' % ms(sh['on_target_ms']))
                          if sh.get('on_target_ms') is not None else 'on-target time not measurable',
                          (' \u00b7 FLAGGED: ' + flag_idx[k]['kind']) if k in flag_idx else ''))
    import qla_video as V
    for k in replays:
        if k in rpm:
            rpm[k]['notes'] = [t for t, _ in V.notes(replays[k])]
    order = sorted(replays, key=lambda k: (k not in flag_idx, not k.isdigit(), int(k) if k.isdigit() else 0, k))
    replays = {k: replays[k] for k in order}
    if replays:
        b.append('<h2>Slow-motion aim replay</h2>')
        b.append(REPLAY_HTML)
        b.append('<details><summary>%d fast-swipe rail shots with replays</summary><div class="tbl"><table><thead><tr>'
                 '<th>Demo time</th><th>Shooter</th><th>Target</th><th>Aim speed</th><th>Distance</th><th>Result</th>'
                 '<th>On target before shot</th><th></th></tr></thead><tbody>' % len([k for k in replays if k.isdigit()]))
        for k in order:
            if not k.isdigit():
                continue
            sh = r['shots'][int(k)]
            b.append('<tr><td data-v="%d">%s</td><td>%s</td><td>%s</td>%s%s<td>%s</td>%s<td><a class="rpl" data-k="%s">'
                     'Replay</a></td></tr>' % (sh['t'], esc(sh['demo_clock']), esc(sh['name']), esc(sh['target_name']),
                                              cell(sh['speed']), cell(sh['dist']), 'hit' if sh['hit'] else 'miss',
                                              cell(sh.get('on_target_ms'), '%.0f ms'), k))
        b.append('</tbody></table></div></details>')

    b.append('<h2>Railgun, all players</h2><div class="tbl"><table><thead><tr><th>Player</th><th>Shots</th><th>Hits</th>'
             '<th>Accuracy</th><th>Kills</th><th>Avg hit dist</th><th>Longest hit</th><th>Hits 1000+</th>'
             '<th>Hit source</th></tr></thead><tbody>')
    for p in sorted(r['players'], key=lambda p: -p['rail']['shots']):
        s = p['rail']
        if not s['shots']:
            continue
        src = 'server' if p['full_aim_seconds'] > 0 and s['full_aim_shots'] == s['shots'] else (
            'mixed' if s['full_aim_shots'] else 'inferred')
        b.append('<tr><td>%s</td>%s%s<td data-v="%s">%s</td>%s%s%s%s<td>%s</td></tr>' % (
            esc(p['name']), cell(s['shots']), cell(s['hits']), num(s['acc'], '%.1f', -1), num(s['acc'], '%.0f%%'),
            cell(s['kills']), cell(s['avg_hit_dist']), cell(s['max_hit_dist']), cell(s['long_hits']), src))
    b.append('</tbody></table></div>')

    fa = [p for p in r['players'] if p['full_aim_seconds'] >= 10]
    if fa:
        b.append('<h2>Full-aim players: rail and lightning gun detail</h2>')
    for p in sorted(fa, key=lambda p: -p['full_aim_seconds']):
        s, lg = p['rail'], p['lg']
        b.append('<h3>%s <span class="dim">(%d:%02d of exact aim data)</span></h3><div class="grid2">' % (
            esc(p['name']), p['full_aim_seconds'] // 60, p['full_aim_seconds'] % 60))
        b.append('<div><div class="dim">Rail accuracy by crosshair speed (deg/s)</div><div class="tbl"><table>'
                 '<thead><tr><th>Speed</th><th>Shots</th><th>Hit %</th></tr></thead><tbody>')
        for name, (n, h) in s['by_speed'].items():
            b.append('<tr><td>%s</td>%s<td>%s</td></tr>' % (esc(name), cell(n), pct(h, n)))
        b.append('</tbody></table></div></div>')
        b.append('<div><div class="dim">Rail accuracy by distance (units)</div><div class="tbl"><table>'
                 '<thead><tr><th>Distance</th><th>Shots</th><th>Hit %</th></tr></thead><tbody>')
        for name, (n, h) in s['by_dist'].items():
            b.append('<tr><td>%s</td>%s<td>%s</td></tr>' % (esc(name), cell(n), pct(h, n)))
        b.append('</tbody></table></div></div>')
        if lg and lg['shots'] >= 10:
            b.append('<div><div class="dim">Lightning gun (%.0f s firing, about %d shots)</div><div class="tbl"><table>'
                     '<thead><tr><th>Range</th><th>Shots</th><th>Hit %%</th></tr></thead><tbody>'
                     '<tr><td><b>Overall</b></td>%s<td><b>%s</b></td></tr>' % (
                         lg['fire_seconds'], lg['shots'], cell(lg['shots']), num(lg['acc'], '%.0f%%')))
            for name in ('Close (<300)', 'Mid (300-550)', 'Edge (550+)'):
                n, h = lg['by_range'].get(name, (0, 0))
                b.append('<tr><td>%s</td>%s<td>%s</td></tr>' % (esc(name), cell(n), pct(h, n)))
            b.append('</tbody></table></div></div>')
        cr = p.get('crossings') or {'n': 0, 'fired': 0}
        b.append('<div><div class="dim">Triggerbot checks</div><div class="tbl"><table><thead><tr><th>Check</th>'
                 '<th>Count</th><th>Result</th></tr></thead><tbody>')
        b.append('<tr><td>Fast crossings over an enemy, rail ready</td>%s<td>%s fired</td></tr>' % (
            cell(cr['n']), pct(cr['fired'], cr['n'])))
        b.append('<tr><td>Median time on target before a hit</td>%s<td>%s</td></tr>' % (
            cell(s.get('timed_hits', 0)), ms(s.get('median_on_target'))))
        b.append('<tr><td>Fast-swipe hits fired within 5 ms of contact</td>%s<td>%s</td></tr>' % (
            cell(s.get('fast_timed', 0)), pct(s.get('fast_first_contact', 0), s.get('fast_timed', 0))))
        b.append('</tbody></table></div></div>')
        b.append('</div>')

    sws = [(p, x) for p in r['players'] for x in (p.get('switch_ex') or [])]
    if sws:
        b.append('<h2>Target switches <span class="pill watch">Experimental</span></h2><p class="dim">Moments where the '
                 'player left one enemy for another that came close to the crosshair. The replay draws both; the second '
                 'enemy is the target box. Not used in flag levels.</p>')
        for p, x in sws:
            rl = (' &middot; <a class="rpl" data-k="%s">Watch slow-motion replay</a>' % esc(x['key'])) if x['key'] in replays else ''
            b.append('<div class="flag" id="%s"><b>%s</b> &middot; from %s to %s%s<br><span class="dim">Demo time %s; '
                     'started %s; then within %s hitbox half-sizes of the new target%s</span></div>' % (
                         esc(x['key']), esc(p['name']), esc(x['a']), esc(x['b']), rl, esc(x['clock']),
                         ('%+d ms from the moment it became the closer enemy' % x['start_vs_x'])
                         if x.get('start_vs_x') is not None else 'at an untimed moment',
                         ('%.2f' % x['err']) if x.get('err') is not None else '?',
                         ('; reversed with it after %d ms' % x['rev']) if x.get('rev') is not None else ''))
    b.append('<h2>Every rail shot</h2><details><summary>Show %d shots</summary><div class="tbl"><table><thead><tr>'
             '<th>Demo time</th><th>Match clock</th><th>Shooter</th><th>Target</th><th>Distance</th><th>Hit</th>'
             '<th>Kill</th><th>Aim speed</th><th>On target before shot</th><th>Source</th><th></th></tr></thead><tbody>'
             % len(r['shots']))
    for k, s in enumerate(r['shots']):
        b.append('<tr><td data-v="%d">%s</td><td>%s</td><td>%s</td><td>%s</td>%s<td>%s</td><td>%s</td>%s%s<td>%s</td>'
                 '<td>%s</td></tr>' % (
            s['t'], esc(s['demo_clock']), esc(s['clock']), esc(s['name']), esc(s['target_name']), cell(s['dist']),
            '<span class="ok">hit</span>' if s['hit'] else '<span class="dim">miss</span>', 'kill' if s['kill'] else '',
            cell(s['speed']), cell(s.get('on_target_ms'), '%.0f ms'), 'server' if s['full_aim'] else 'inferred',
            ('<a class="rpl" data-k="%d">Replay</a>' % k) if str(k) in replays else ''))
    b.append('</tbody></table></div></details>')
    return page('%s %s' % (r['gametype'], r['map']), ''.join(b), REPLAY_CSS,
                js_data('RP', replays) + js_data('RPM', rpm) + js_data('RPO', list(replays)) +
                js_data('RPW', _replay_weapons(r)) + REPLAY_JS)


def player_slug(P):
    return re.sub(r'[^A-Za-z0-9_-]+', '_', P['key'])[:80]


def player_pages(results, players=None, evidence=None, alts=None, names_of=None):
    if players is None:
        players = aggregate(results)
        D.score(players)
    by_slug = {r['slug']: r for r in results}
    evidence = evidence or {}
    pos = {P['steam']: player_slug(P) + '.html' for P in players.values() if P.get('steam', '').isdigit()}
    return {player_slug(P): D.player_page(P, by_slug, page, watch_link, evidence.get(P['key'], []), pos, alts, names_of)
            for P in players.values()}


def alts_page(alts, players, names_of):
    pos = {P['steam']: player_slug(P) + '.html' for P in players.values() if P.get('steam', '').isdigit()}
    return page('Possible second accounts', D.alts_body(alts, names_of, pos), D.DASH_CSS)


def lobby_of(r):
    """Lobby size group: '1v1', 'small' (up to 4 a side) or 'large'. Crowded servers produce more coincidences
    for the wall checks, so players are compared with others in similar lobbies."""
    if r.get('_lobby'):
        return r['_lobby']
    n = sum(1 for R in (r.get('roster') or {}).values() if R.get('spans'))
    if not n:
        n = len(r.get('players') or [])
    r['_lobby'] = '1v1' if n <= 2 else ('small' if n <= 8 else 'large')
    return r['_lobby']


def _grid_pair(g):
    if not g or not g.get('step'):
        return (0, 0)
    r = qla_grid.combined(*qla_grid.pool([g]))
    return (r['k'], r['n'])


def aggregate(results):
    players = {}
    for r in results:
        if r.get('_dup'):
            continue
        skip = r.get('_skip_players') or ()
        for p in r['players']:
            if p['key'] in skip:
                continue    # counted from another demo of the same match
            P = players.setdefault(p['key'], dict(key=p['key'], steam=p.get('steam', ''), name=p['name'], names=set(), demos=0, rail_shots=0, rail_hits=0,
                                                  kills=0, long_n=0, long_h=0, hit_d=[], fa_n=0, fa_h=0, fast_n=0,
                                                  fast_h=0, lg_shots=0.0, lg_hits=0, flags=0, fa_secs=0, files=[],
                                                  cr_n=0, cr_f=0, ft_n=0, ft_fc=0, ot=[], edge_k=0, edge_n=0,
                                                  fl_n=0, fl_c=0, fl_corr=0, _tr=None, per_demo=[], events=[],
                                                  wall_k=0, wall_n=0, wall_rev=0, wall_longest=0, wall_demos=0,
                                                  wallx_k=0, wallx_n=0, wallx_rev=0, wallx_longest=0, wallx_demos=0,
                                                  crsg_n=0, crsg_f=0, lead_k=0, lead_n=0, _trmg=None, wshots={},
                                                  _grid=[], wallq_k=0, wallq_n=0, preq_k=0, preq_n=0, prel_k=0,
                                                  prel_n=0, pre_k=0, pre_n=0, acq_k=0, acq_n=0, peek_k=0, peek_n=0,
                                                  acq_ms=[], peek_ms=[], ws_k=0, ws_n=0, wsq_k=0, wsq_n=0,
                                                  face_k=0, face_n=0, aware_k=0, aware_n=0))
            P['names'].add(p['name'])
            P.setdefault('_name_n', {})
            P['_name_n'][p['name']] = P['_name_n'].get(p['name'], 0) + 1
            P['demos'] += 1
            P['files'].append(r['slug'])
            s = p['rail']
            P['rail_shots'] += s['shots']
            P['rail_hits'] += s['hits']
            P['kills'] += s['kills']
            for name, (n, h) in s['by_dist'].items():
                if name.startswith('Long') or name.startswith('Very long'):
                    P['long_n'] += n
                    P['long_h'] += h
            if s['hits'] and not math.isnan(s['avg_hit_dist']):
                P['hit_d'].append((s['avg_hit_dist'], s['hits']))
            P['fa_n'] += s['full_aim_shots']
            P['fa_h'] += sum(h for n, h in s['by_speed'].values())
            P['fast_n'] += s['fast_shots']
            P['fast_h'] += s['fast_hits']
            P['fa_secs'] += p['full_aim_seconds']
            cr = p.get('crossings') or {}
            P['cr_n'] += cr.get('n', 0)
            P['cr_f'] += cr.get('fired', 0)
            P['ft_n'] += s.get('fast_timed', 0)
            P['ft_fc'] += s.get('fast_first_contact', 0)
            P['ot'] += p.get('on_target') or []
            P['edge_k'] += s.get('edge_k', 0)
            P['edge_n'] += s.get('edge_n', 0)
            if p.get('grid') and p['grid'].get('step'):
                P['_grid'].append(p['grid'])
            so = p.get('solo') or {}
            for kk in ('face_k', 'face_n', 'aware_k', 'aware_n'):
                P[kk] += so.get(kk, 0)
            wsd = p.get('wallshot') or {}
            for kk in ('ws_k', 'ws_n', 'wsq_k', 'wsq_n'):
                P[kk] += wsd.get(kk, 0)
            sg_ = p.get('sight') or {}
            P['preq_k'] += sg_.get('pre_q_k', 0)
            P['preq_n'] += sg_.get('pre_q_n', 0)
            P['prel_k'] += sg_.get('pre_l_k', 0)
            P['prel_n'] += sg_.get('pre_l_n', 0)
            P['pre_k'] = P['preq_k'] + P['prel_k']
            P['pre_n'] = P['preq_n'] + P['prel_n']
            P['acq_k'] += sg_.get('react_k', 0)
            P['acq_n'] += sg_.get('react_n', 0)
            P['peek_k'] += sg_.get('peek_k', 0)
            P['peek_n'] += sg_.get('peek_n', 0)
            P['acq_ms'] += sg_.get('react_ms') or []
            P['peek_ms'] += sg_.get('peek_ms') or []
            sgc = p.get('sg_crossings') or {}
            P['crsg_n'] += sgc.get('n', 0)
            P['crsg_f'] += sgc.get('fired', 0)
            ld = p.get('lead') or {}
            P['lead_n'] += ld.get('n', 0)
            P['lead_k'] += ld.get('exact', 0)
            st = (r.get('styles') or {}).get(p.get('steam', ''))
            if st:
                for wn, cnt in (st.get('wmix') or {}).items():
                    P['wshots'][wn] = P['wshots'].get(wn, 0) + cnt
            fl = p.get('flicks') or {}
            P['fl_n'] += fl.get('n', 0)
            P['fl_c'] += fl.get('center', 0)
            P['fl_corr'] += fl.get('corrected', 0)
            t = p.get('tracking')
            w = p.get('walls')
            if w:
                P['wallq_k'] += w.get('silent_tracked', 0)
                P['wallq_n'] += w.get('silent_n', 0)
                P['wall_k'] += w['tracked']
                P['wall_n'] += w['n']
                P['wall_rev'] += w['reversals']
                P['wall_longest'] = max(P['wall_longest'], w['longest_ms'])
                P['wall_demos'] += 1
            wx = p.get('walls_ent')
            if wx:
                P['wallx_k'] += wx['tracked']
                P['wallx_n'] += wx['n']
                P['wallx_rev'] += wx['reversals']
                P['wallx_longest'] = max(P['wallx_longest'], wx['longest_ms'])
                P['wallx_demos'] += 1
            if p['full_aim_seconds'] > 0 or wx:
                P['per_demo'].append(dict(slug=r['slug'], file=r['file'], date=r.get('date', ''), map=r.get('map'),
                                          gt=r.get('gametype'), lobby=lobby_of(r),
                                          edge=(s.get('edge_k', 0), s.get('edge_n', 0)),
                                          cross=(cr.get('fired', 0), cr.get('n', 0)),
                                          snap=(fl.get('center', 0), fl.get('n', 0)),
                                          wall=(w['tracked'], w['n']) if w else (0, 0),
                                          wallx=(wx['tracked'], wx['n']) if wx else (0, 0),
                                          crosssg=(sgc.get('fired', 0), sgc.get('n', 0)),
                                          lead=(ld.get('exact', 0), ld.get('n', 0)),
                                          grid=_grid_pair(p.get('grid')),
                                          wallq=(w.get('silent_tracked', 0), w.get('silent_n', 0)) if w else (0, 0),
                                          preaim=(sg_.get('pre_q_k', 0) + sg_.get('pre_l_k', 0),
                                                  sg_.get('pre_q_n', 0) + sg_.get('pre_l_n', 0)),
                                          preaimq=(sg_.get('pre_q_k', 0), sg_.get('pre_q_n', 0)),
                                          acq=(sg_.get('react_k', 0), sg_.get('react_n', 0)),
                                          peek=(sg_.get('peek_k', 0), sg_.get('peek_n', 0)),
                                          wallshot=(wsd.get('ws_k', 0), wsd.get('ws_n', 0)),
                                          facing=(so.get('face_k', 0), so.get('face_n', 0)),
                                          aware=(so.get('aware_k', 0), so.get('aware_n', 0)),
                                          wallshotq=(wsd.get('wsq_k', 0), wsd.get('wsq_n', 0)),
                                          swx=((p.get('switch') or {}).get('crossed_sw', 0), (p.get('switch') or {}).get('crossed', 0)),
                                          swt=((p.get('switch') or {}).get('tight', 0), (p.get('switch') or {}).get('crossed', 0)),
                                          swg=((p.get('switch') or {}).get('geo', 0), (p.get('switch') or {}).get('crossed', 0)),
                                          track=qla_aim.track_summary(t) if t else None,
                                          trackmg=qla_aim.track_summary(p.get('tracking_mg')) if p.get('tracking_mg') else None))
            for e in p.get('events') or []:
                P['events'].append(dict(e, slug=r['slug'], client=p.get('client')))
            if p.get('switch'):
                P.setdefault('switch_list', []).append(p['switch'])
                P.setdefault('switch_ex', []).extend(dict(x, slug=r['slug'], file=r['file']) for x in p.get('switch_ex') or [])
            if t and t.get('n'):
                if P['_tr'] is None:
                    P['_tr'] = dict(num=[0.0] * len(t['num']), db=0.0, dc=0.0, n=0)
                P['_tr']['num'] = [x + y for x, y in zip(P['_tr']['num'], t['num'])]
                P['_tr']['db'] += t['db']
                P['_tr']['dc'] += t['dc']
                P['_tr']['n'] += t['n']
            tm = p.get('tracking_mg')
            if tm and tm.get('n'):
                if P['_trmg'] is None:
                    P['_trmg'] = dict(num=[0.0] * len(tm['num']), db=0.0, dc=0.0, n=0)
                P['_trmg']['num'] = [x + y for x, y in zip(P['_trmg']['num'], tm['num'])]
                P['_trmg']['db'] += tm['db']
                P['_trmg']['dc'] += tm['dc']
                P['_trmg']['n'] += tm['n']
            if p['lg']:
                P['lg_shots'] += p['lg']['shots']
                P['lg_hits'] += p['lg']['hits']
        for f in r['flags']:
            if f['key'] in players and f['key'] not in skip:
                players[f['key']]['flags'] += 1
    # v0.18.15: shown under the name this Steam ID used most (ties: the first seen); names used by more than one
    # Steam ID are listed in P['shared_names'] so pages can mark them (display only)
    users = {}
    for P in players.values():
        nn = P.pop('_name_n', {}) or {}
        if nn:
            best = max(nn.values())
            if nn.get(P['name'], 0) < best:
                P['name'] = next(n for n, c in nn.items() if c == best)
        for n in P['names']:
            users.setdefault(n.lower(), set()).add(P['key'])
    for P in players.values():
        P['shared_names'] = sorted(n for n in P['names'] if len(users.get(n.lower(), ())) > 1)
    for P in players.values():
        P['track'] = qla_aim.track_summary(P['_tr'])
        P['trackmg'] = qla_aim.track_summary(P['_trmg'])
        P['grid'] = qla_grid.combined(*qla_grid.pool(P['_grid'])) if P['_grid'] else None
        if P['grid']:
            steps = sorted(g['step'] for g in P['_grid'])
            P['grid']['step'] = steps[len(steps) // 2]
            P['grid']['demos'] = len(steps)
    return players


def index_page(results, generated, players=None, prev=None):
    pool_fast_n = pool_fast_h = pool_long_n = pool_long_h = pool_n = pool_h = 0
    if players is None:
        players = aggregate(results)
    for P in players.values():
        pool_n += P['fa_n']
        pool_h += P['fa_h']
        pool_fast_n += P['fast_n']
        pool_fast_h += P['fast_h']
        pool_long_n += P['long_n']
        pool_long_h += P['long_h']
    p_fast = pool_fast_h / pool_fast_n if pool_fast_n else float('nan')
    cr_n = sum(P['cr_n'] for P in players.values())
    cr_f = sum(P['cr_f'] for P in players.values())
    ft_n = sum(P['ft_n'] for P in players.values())
    ft_fc = sum(P['ft_fc'] for P in players.values())
    p_cross = cr_f / cr_n if cr_n else float('nan')
    p_first = ft_fc / ft_n if ft_n else float('nan')
    p_long = pool_long_h / pool_long_n if pool_long_n else float('nan')

    b = ['<h1>Quake Live demo analysis</h1><div class="sub">%d demos &middot; %d players &middot; generated %s</div>' % (
        len(results), len(players), esc(generated))]
    b.append('<div class="tiles">')
    n_matches = len({r.get('_match', r['slug']) for r in results})
    for k, val in [('Demos', len(results) if n_matches == len(results) else
                    '%d (%d matches)' % (len(results), n_matches)),
                   ('Players', len(players)),
                   ('Rail shots measured', sum(len(r['shots']) for r in results)),
                   ('Pooled fast-swipe hit %', num(100 * p_fast, '%.0f%%')),
                   ('Pooled long-range hit %', num(100 * p_long, '%.0f%%')),
                   ('Pooled fire rate on fast crossings', num(100 * p_cross, '%.0f%%')),
                   ('Pooled first-contact fast hits', num(100 * p_first, '%.0f%%')),
                   ('Flagged moments', sum(len(r['flags']) for r in results))]:
        b.append('<div class="tile"><div class="k">%s</div><div class="v">%s</div></div>' % (esc(k), esc(val)))
    b.append('</div>')
    from collections import Counter
    modes = Counter(r.get('gametype', '?') for r in results)
    b.append('<p class="dim">Modes: %s. Every check compares players within the same mode (and, for the wall and '
             'pre-aim checks, the same map).</p>' % ', '.join('%s %d' % (esc(m), n) for m, n in modes.most_common()))
    nomap = Counter(r.get('map', '?') for r in results if not r.get('walls'))
    if nomap:
        b.append('<details><summary>Maps not found: %d demos ran without the wall and sight checks</summary><p class="dim">'
                 'Subscribe to these on the Quake Live Steam Workshop (or put the .bsp in the ql_maps folder on your '
                 'Desktop). The next run re-checks those demos automatically.</p><p>%s</p></details>' % (
                     sum(nomap.values()), ', '.join('%s (%d)' % (esc(m), n) for m, n in nomap.most_common())))
    b.append('<div class="note" style="display:none"><b>Uncalibrated.</b> "Pooled" numbers are averages across every demo in this run, not '
             'a verified baseline of clean players. A value in <span class="hi">red</span> is statistically well above '
             'the pool for its sample size (at least 15 shots); treat it as a reason to watch that player\'s demos, '
             'not as a verdict. Players are matched across demos by Steam ID, so renamed players stay together.</div>')
    b.append('<p><a href="players.html"><b>Players &rarr;</b></a> <span class="dim">every account in one searchable '
             'list (name, past names or Steam ID), ordered by review priority, with a game-mode filter</span></p>')
    b.append('<p><a href="videos.html"><b>All videos &rarr;</b></a> <span class="dim">every MP4 replay in one place, '
             'grouped by player, playable right on the page</span></p>')
    b.append('<p><a href="alts.html">Possible second accounts &rarr;</a> <span class="dim">accounts that play alike and '
             'were never in a match together</span><br><a href="validation.html">How well the checks work on your demos '
             '&rarr;</a> <span class="dim">flags on players you listed as trusted, and catch rates for simulated cheats (create '
             'or refresh it with: py validate.py)</span></p>')
    b.append(D.dashboard_html(players, player_slug, len(results), prev))
    b.append(D.wall_board_html(players, player_slug, sum(1 for r in results if r.get('walls')), len(results)))
    b.append(D.change_board_html(players, player_slug))
    b.append('<h2>All players</h2><div class="tbl"><table><thead><tr><th>Player</th><th>QLStats rating</th><th>Demos</th><th>Rail shots</th>'
             '<th>Rail hit %</th><th>Rail kills</th><th>Avg hit dist</th><th>Long-range shots</th><th>Long-range hit %</th>'
             '<th>Exact-aim shots</th><th>Fast-swipe shots</th><th>Fast-swipe hit %</th><th>Fast crossings</th>'
             '<th>Fired on crossing %</th><th>Median on-target</th><th>First-contact fast hits</th><th>LG hit %</th>'
             '<th>Flags</th></tr></thead><tbody>')
    for key, P in sorted(players.items(), key=lambda kv: -kv[1]['rail_shots']):
        if P['rail_shots'] == 0 and P['lg_shots'] < 20:
            continue
        hd = sum(d * h for d, h in P['hit_d']) / sum(h for d, h in P['hit_d']) if P['hit_d'] else float('nan')
        zl = binom_z(P['long_h'], P['long_n'], p_long) if P['long_n'] >= 15 else 0
        zf = binom_z(P['fast_h'], P['fast_n'], p_fast) if P['fast_n'] >= 15 else 0
        zc = binom_z(P['cr_f'], P['cr_n'], p_cross) if P['cr_n'] >= 15 else 0
        z1 = binom_z(P['ft_fc'], P['ft_n'], p_first) if P['ft_n'] >= 10 else 0
        mot = sorted(P['ot'])[len(P['ot']) // 2] if P['ot'] else None
        other = sorted(P['names'] - {P['name']})
        nm = '<a href="players/%s.html">%s</a>' % (esc(player_slug(P)), esc(P['name'])) + (
            (' <span class="dim">aka %s</span>' % esc(', '.join(other))) if other else '')
        rt = D.rating_text(P)
        rv = int(rt.split()[1]) if rt else -1
        b.append('<tr><td>%s</td><td data-v="%s">%s</td>%s%s<td data-v="%s">%s</td>%s%s%s<td data-v="%s"%s>%s</td>%s%s<td data-v="%s"%s>%s</td>'
                 '<td data-v="%s">%s</td>%s</tr>' % (
                     nm, rv, esc(rt) or '-', cell(P['demos']), cell(P['rail_shots']),
                     P['rail_hits'] / P['rail_shots'] if P['rail_shots'] else -1, pct(P['rail_hits'], P['rail_shots']),
                     cell(P['kills']), cell(hd), cell(P['long_n']),
                     P['long_h'] / P['long_n'] if P['long_n'] else -1, ' class="hi"' if zl > 2.5 else '',
                     pct(P['long_h'], P['long_n']), cell(P['fa_n']), cell(P['fast_n']),
                     P['fast_h'] / P['fast_n'] if P['fast_n'] else -1, ' class="hi"' if zf > 2.5 else '',
                     pct(P['fast_h'], P['fast_n']) + '</td>' + cell(P['cr_n']) + '<td data-v="%s"%s>%s' % (
                         P['cr_f'] / P['cr_n'] if P['cr_n'] else -1, ' class="hi"' if zc > 2.5 else '',
                         pct(P['cr_f'], P['cr_n'])) + '</td>' + cell(mot, '%.0f ms') + '<td data-v="%s"%s>%s' % (
                         P['ft_fc'] / P['ft_n'] if P['ft_n'] else -1, ' class="hi"' if z1 > 2.5 else '',
                         ('%d of %d' % (P['ft_fc'], P['ft_n'])) if P['ft_n'] else '-'),
                     P['lg_hits'] / P['lg_shots'] if P['lg_shots'] >= 20 else -1,
                     pct(P['lg_hits'], P['lg_shots']) if P['lg_shots'] >= 20 else '-',
                     cell(P['flags'], cls='hi' if P['flags'] else '')))
    b.append('</tbody></table></div>')
    b.append('<p class="dim">Fast-swipe = rail shot with the crosshair moving at least 150 deg/s (about the top 10%% of '
             'shots). Fast crossings = the crosshair sweeping onto an enemy at 150+ deg/s while the rail was loaded; '
             'a triggerbot fires on nearly all of them. Median on-target = how long the crosshair was on the target '
             'before a rail hit. First-contact fast hits = fast-swipe hits fired within 5 ms of reaching the target, '
             'the clearest triggerbot pattern. These need exact aim data. Long range = 1000+ units. '
             'Click any column header to sort.</p>')

    flags = [(r, f) for r in results for f in r['flags']]
    b.append('<h2>All flagged moments</h2>')
    if not flags:
        b.append('<p class="dim">None.</p>')
    for r, f in flags:
        b.append('<div class="flag"><b>%s</b> &middot; %s &middot; <a href="demos/%s.html">%s</a><br>'
                 '<span class="dim">Demo time %s%s</span><br>%s</div>' % (
                     esc(f['player']), esc(f['kind']), esc(r['slug']), esc(r['file']), esc(f['demo_clock']),
                     watch_link(f, ""), esc(f['why'])))
    if flags:
        b.append('<p class="dim">%s</p>' % PLAY_HELP)

    b.append('<h2>Demos</h2><div class="tbl"><table><thead><tr><th>Demo</th><th>Mode</th><th>Map</th><th>Date</th>'
             '<th>Length</th><th>Rail shots</th><th>Full-aim players</th><th>Flags</th></tr></thead><tbody>')
    for r in sorted(results, key=lambda r: r['file'].lower()):
        b.append('<tr><td><a href="demos/%s.html">%s</a></td><td>%s</td><td>%s</td><td>%s</td>%s%s<td>%s</td>%s</tr>' % (
            esc(r['slug']), esc(r['file']), esc(r['gametype']), esc(r['map']), esc(r.get('date', '')),
            '<td data-v="%d">%d:%02d</td>' % (r['duration_s'], r['duration_s'] // 60, r['duration_s'] % 60),
            cell(len(r['shots'])), esc(', '.join(r['full_aim_players'])),
            cell(len(r['flags']), cls='hi' if r['flags'] else '')))
    b.append('</tbody></table></div>')
    return page('Quake Live demo analysis', ''.join(b), D.DASH_CSS)


# ---------------------------------------------------------------- v0.18.15 Players page (display only)
def _fmt_p(p):
    if p is None:
        return ''
    if p >= 0.001:
        return '%.3f' % p
    return '%.1e' % p


def player_directory(results, players):
    """Rows for the Players page: one per Steam ID (or name key when a demo has no Steam ID). Display only: every
    number comes from the existing overall scoring; nothing is recalculated."""
    import qla_online as ON
    by_mode = {}
    for r in results:
        if r.get('_dup'):
            continue
        skip = r.get('_skip_players') or ()
        mode = r.get('gametype') or r.get('base_gametype') or '?'
        for p in r['players']:
            if p['key'] in skip:
                continue
            m = by_mode.setdefault(p['key'], {})
            x = m.setdefault(mode, [0, 0.0])
            x[0] += 1
            x[1] += p.get('full_aim_seconds', 0) / 60.0
    name_users = {}
    for P in players.values():
        for n in P['names']:
            name_users.setdefault(n.lower(), set()).add(P['key'])
    rows = []
    for P in players.values():
        sc = P.get('score')
        top = (sc or {}).get('top') or {}
        combo = (sc or {}).get('combo')
        used_combo = bool(sc and combo and sc['padj'] == combo.get('padj') and combo['padj'] < top.get('padj', 1))
        leads = P.get('style_leads') or []
        shared = sorted(n for n in P['names'] if len(name_users.get(n.lower(), ())) > 1)
        rows.append(dict(
            k=P['key'], u=player_slug(P), n=P['name'], s=P.get('steam', ''),
            o=sorted(P['names'] - {P['name']}), sh=shared,
            ok=bool(sc), lvl=(sc or {}).get('tier', 'Not enough data'), c=(sc or {}).get('cls', ''), pa=(sc or {}).get('padj'),
            paf=_fmt_p((sc or {}).get('padj')),
            top=('Both triggerbot checks combined' if used_combo else top.get('label', '')) if sc else '',
            fr=(D.chance_text(top['p']) if sc and top.get('p') is not None else ''),
            k_=top.get('k'), n_=top.get('n'),
            m={k: [v[0], round(v[1], 1)] for k, v in (by_mode.get(P['key']) or {}).items()},
            d=P['demos'], fa=round(P.get('fa_secs', 0) / 60.0, 1),
            ls=sum(1 for x in leads if x['level'] == 'Strong'), lp=sum(1 for x in leads if x['level'] == 'Possible'),
            st=P.get('status', '') or ''))
    return rows


PLAYERS_CSS = """
.ctl{display:flex;flex-wrap:wrap;gap:10px;align-items:center;margin:12px 0}
.ctl input[type=search]{min-width:260px;flex:1;padding:7px 10px;border-radius:6px;border:1px solid var(--line);
background:var(--panel);color:inherit}
.ctl select,.ctl button{padding:6px 8px;border-radius:6px;border:1px solid var(--line);background:var(--panel);color:inherit}
.scope{background:var(--panel);border:1px solid var(--line);border-left:3px solid var(--accent,#6aa0ff);border-radius:6px;
padding:8px 12px;margin:8px 0;font-size:13px}
.badge{display:inline-block;font-size:11px;border-radius:4px;padding:0 5px;margin-left:4px;border:1px solid var(--line)}
.badge.sh{border-color:#d9a400;color:#d9a400}
.sid{font-size:12px;color:var(--muted,#9aa)}.sid button{font-size:11px;margin-left:4px;cursor:pointer}
.pg{display:flex;gap:8px;align-items:center;margin:8px 0;font-size:13px}
#tbl td,#tbl2 td,#tbl th,#tbl2 th{text-align:left;vertical-align:top;font-size:13px}
#tbl td.num,#tbl2 td.num,#tbl th.num,#tbl2 th.num{text-align:right;white-space:nowrap}
#tbl th[data-k],#tbl2 th[data-k]{cursor:pointer;text-decoration:underline dotted}
#tbl td:first-child,#tbl2 td:first-child{max-width:210px;word-break:break-word}
#tbl td:nth-child(3),#tbl2 td:nth-child(3){max-width:200px}#tbl td:nth-child(7),#tbl2 td:nth-child(7){max-width:140px}
.pill.warn{border-color:var(--warn,#e8a33d);color:var(--warn,#e8a33d)}.pill.watch{border-color:var(--link,#6aa0ff);color:var(--link,#6aa0ff)}
"""

PLAYERS_JS = r"""
(function(){
const LV={'High':0,'Elevated':1,'Watch':2,'Normal':3};
let mode='', q='', dir=1, col='prio', page=0; const PER=100;
const $=s=>document.querySelector(s);
const esc=s=>String(s).replace(/[&<>"]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));
function inMode(r){return !mode || (r.m[mode]&&r.m[mode][0]>0)}
function match(r){ if(!q) return true; const t=q.toLowerCase();
  if(r.s && r.s.includes(t)) return true;
  return r.n.toLowerCase().includes(t) || r.o.some(x=>x.toLowerCase().includes(t)); }
function md(r){return mode ? (r.m[mode]||[0,0]) : null}
function key(r){ switch(col){
  case 'name': return r.n.toLowerCase();
  case 'demos': return mode ? md(r)[0] : r.d;
  case 'fa': return mode ? md(r)[1] : r.fa;
  case 'leads': return r.ls*1000+r.lp;
  default: return r.pa==null?2:r.pa; } }
function row(r){
  const m=md(r), sh=r.sh.length?'<span class="badge sh" title="This name was also used by a different Steam account: '+
    'check the Steam ID">name shared: '+esc(r.sh.join(', '))+'</span>':'';
  const sid=r.s?'<span class="sid">'+esc(r.s)+'<button data-c="'+esc(r.s)+'" title="Copy Steam ID">copy</button></span>':
    '<span class="sid">no Steam ID</span>';
  const other=r.o.length?'<br><span class="dim" style="font-size:12px">also: '+esc(r.o.slice(0,6).join(', '))+(r.o.length>6?' ...':'')+'</span>':'';
  const lv=r.ok?'<span class="pill '+esc(r.c)+'">'+esc(r.lvl)+'</span>':
    '<span class="dim">Not enough data</span>';
  const top=r.ok?esc(r.top)+'<br><span class="dim" style="font-size:12px">'+(r.n_?esc(r.k_+' of '+r.n_):'')+'</span>':'';
  const fr=r.ok?'<span title="Per-check model-estimated frequency under the comparison baseline, before adjustment for '+
    'multiple checks">'+esc(r.fr)+'</span><br><span class="dim" style="font-size:12px" title="Adjusted p-value (used for '+
    'the flag level)">adj. p '+esc(r.paf)+'</span>':'';
  const dm=m?(m[0]+' <span class="dim">/ '+r.d+'</span>'):r.d, fa=m?(m[1]+' <span class="dim">/ '+r.fa+'</span>'):r.fa;
  const ld=(r.ls||r.lp)?(r.ls?r.ls+' strong':'')+(r.ls&&r.lp?', ':'')+(r.lp?r.lp+' possible':''):'';
  return '<tr><td><a href="players/'+esc(r.u)+'.html"><b>'+esc(r.n)+'</b></a>'+sh+'<br>'+sid+other+'</td><td>'+lv+
    '</td><td>'+top+'</td><td class="num">'+fr+'</td><td class="num">'+dm+'</td><td class="num">'+fa+'</td><td>'+
    esc(Object.keys(r.m).join(', '))+'</td><td>'+ld+'</td></tr>'; }
function head(){ const s=mode?esc(mode)+' / all modes':'all modes';
  return '<thead><tr><th data-k="name">Player</th><th data-k="prio">Level</th><th>Strongest finding</th><th data-k="prio" class="num">'+
  'Model-est. frequency</th><th data-k="demos" class="num">Demos<br><span class="dim" style="font-size:11px">'+s+'</span></th>'+
  '<th data-k="fa" class="num">Exact-aim min.<br><span class="dim" style="font-size:11px">'+s+'</span></th><th>Modes with evidence</th>'+
  '<th data-k="leads">Second-account leads</th></tr></thead>'; }
function render(){
  const all=PL.filter(r=>inMode(r)&&match(r));
  const ok=all.filter(r=>r.ok), no=all.filter(r=>!r.ok);
  ok.sort((a,b)=>{const x=key(a),y=key(b); const c=(x<y?-1:x>y?1:0)*(col=='prio'?dir:-dir);
    return c|| (a.d<b.d?1:-1)});
  no.sort((a,b)=>b.d-a.d||a.n.localeCompare(b.n));
  const pages=Math.max(1,Math.ceil(ok.length/PER)); page=Math.min(page,pages-1);
  $('#scope').innerHTML='<b>'+(dir==1?'Highest':'Lowest')+' measured review priority</b> across <b>all analyzed modes</b> (overall '+
    'statistics).'+(mode?' Showing accounts with evidence recorded in <b>'+esc(mode)+'</b>; their level and p-values are '+
    'still the overall ones, and both sample sizes are shown.':'')+(q?' Search: <b>'+esc(q)+'</b>.':'')+
    ' <span class="dim">'+ok.length+' accounts with enough data, '+no.length+' without.</span>';
  $('#tbl').innerHTML=head()+'<tbody>'+ok.slice(page*PER,(page+1)*PER).map(row).join('')+'</tbody>';
  $('#pinfo').textContent='Page '+(page+1)+' of '+pages;
  $('#tbl2').innerHTML=head()+'<tbody>'+no.slice(0,500).map(row).join('')+'</tbody>';
  $('#nomore').textContent=no.length>500?'Showing the first 500 of '+no.length+' (use the search box to find others).':'';
  document.querySelectorAll('#tbl th[data-k]').forEach(th=>th.onclick=()=>{const k=th.dataset.k;
    if(col==k) dir=-dir; else {col=k; dir=1;} page=0; render();});
}
document.addEventListener('click',e=>{const b=e.target.closest('button[data-c]'); if(!b) return;
  const t=b.dataset.c; try{navigator.clipboard.writeText(t)}catch(x){} b.textContent='copied';
  setTimeout(()=>b.textContent='copy',1200);});
$('#q').oninput=e=>{q=e.target.value.trim(); page=0; render()};
$('#mode').onchange=e=>{mode=e.target.value; page=0; render()};
$('#dir').onchange=e=>{dir=+e.target.value; col='prio'; page=0; render()};
$('#prev').onclick=()=>{page=Math.max(0,page-1); render()};
$('#next').onclick=()=>{page++; render()};
$('#reset').onclick=()=>{q='';mode='';dir=1;col='prio';page=0;$('#q').value='';$('#mode').value='';$('#dir').value='1';render()};
render();
})();
"""


def players_page(results, players, generated=''):
    rows = player_directory(results, players)
    modes = sorted({m for r in rows for m in r['m']}, key=lambda m: -sum((r['m'].get(m) or [0])[0] for r in rows))
    scored = sum(1 for r in rows if r['ok'])
    b = ['<p><a href="index.html">&larr; Main page</a></p><h1>Players</h1>',
         '<div class="note"><b>How to read this list.</b> It orders accounts by the existing <b>overall review priority</b> '
         '(the adjusted p-value of their strongest finding across all checks), the same order as the main page. It is '
         'a list of what to look at first, <b>not</b> a list of cheaters, and the bottom of the list does <b>not</b> '
         'mean an account is clean or trustworthy: it means the checks found nothing unusual in the data analyzed. '
         'Because %d accounts are checked, a few will look unusual by luck alone (about %.1f at High, %.0f at Elevated '
         'and %.0f at Watch, for the full population; a mode filter does not change these numbers or the statistics). '
         'The frequency shown is <b>model-estimated</b> under the comparison baseline, for the strongest single check '
         '<b>before</b> adjusting for the number of checks; the adjusted p-value under it is what sets the level. The '
         'scored checks are calibrated only on <b>simulated</b> data so far (see validation.html); they have not been '
         'validated against independent legitimate-player or controlled assisted recordings. Accounts are identified '
         'by Steam ID: names are only labels, and a name used by more than one account is marked.</div>'
         % (scored, scored * 0.001, scored * 0.009, scored * 0.04),
         '<div class="ctl"><input type="search" id="q" placeholder="Search a name, any past name, or a Steam ID">'
         '<select id="mode"><option value="">All modes</option>%s</select>'
         '<select id="dir"><option value="1">Highest review priority first</option>'
         '<option value="-1">Lowest measured review priority first</option></select>'
         '<button id="reset">Reset</button></div>' % ''.join(
             '<option value="%s">%s</option>' % (esc(m), esc(m)) for m in modes),
         '<div class="scope" id="scope"></div>',
         '<div class="tbl"><table id="tbl"></table></div>',
         '<div class="pg"><button id="prev">&larr; Previous</button><span id="pinfo"></span>'
         '<button id="next">Next &rarr;</button></div>',
         '<h2>Not enough data</h2><p class="dim">No check has enough eligible measurements for these accounts yet '
         '(in the selected mode or overall). They are never ranked, in either direction.</p>',
         '<div class="tbl"><table id="tbl2"></table></div><p class="dim" id="nomore"></p>',
         '<p class="dim">Generated %s. Display only: every value comes from the main analysis.</p>' % esc(generated)]
    return page('Players', ''.join(b), PLAYERS_CSS, js_data('PL', rows) + PLAYERS_JS)
