"""Part of the older analyzer. QL Clip Studio does not need it and never writes a label.

Your own labels for players: qla_reports\\players.txt, one Steam ID per line:

    <Steam ID>         trusted    vouched for by the admins
    <Steam ID>         cleared    reviewed 2026-10-29, nothing found
    <Steam ID>         review     under review
    <Steam ID>         cheater    confirmed by the admins

trusted / cleared  Somebody's word, and no proof: such a player can cheat all the same. Once there are enough of them the
                   older analyzer compares everybody with them ("typical player") and counts their flags apart on the
                   validation page. They drop off the review list, and QL Clip Studio does not suggest them on its own.
review             Shown with an "Under review" tag.
cheater            Somebody's word as well: never part of the baseline, and used to see how many of them are flagged.
"""
import os

STATUSES = {'trusted': 'trusted', 'clean': 'trusted', 'cleared': 'cleared', 'review': 'review',
            'reviewing': 'review', 'cheater': 'cheater', 'banned': 'cheater', 'confirmed': 'cheater'}
TEMPLATE = """# Player labels for the QL Demo Analyzer. One player per line: Steam ID, status, optional note.
# Statuses: trusted, cleared, review, cheater
# A label is somebody's word, never proof that a player is clean or cheats. Without labels nobody is taken for clean.
#   trusted / cleared  become the baseline for "typical player" once 8+ have data, and drop off the review list
#   review             shown as "Under review"
#   cheater            never part of the baseline; used to see how many of them are flagged
# Example:
# <Steam ID>         trusted   vouched for by admins
"""


def load(out_dir):
    path = os.path.join(out_dir, 'players.txt')
    if not os.path.exists(path):
        try:
            with open(path, 'w', encoding='utf-8') as f:
                f.write(TEMPLATE)
        except OSError:
            pass
        return {}, path
    out = {}
    with open(path, encoding='utf-8', errors='replace') as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith('#'):
                continue
            parts = line.split(None, 2)
            if len(parts) < 2 or not parts[0].isdigit():
                continue
            st = STATUSES.get(parts[1].lower())
            if st:
                out[parts[0]] = dict(status=st, note=parts[2] if len(parts) > 2 else '')
    return out, path
