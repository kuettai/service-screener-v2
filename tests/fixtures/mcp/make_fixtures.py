"""Trim one AWS Emulator scan (s3, iam, guardduty) into MCP test fixtures.

Keeps the first N resources per region of each service, in both __fork/<svc>.json
and api-full.json, so the two fixtures describe the same rows.
"""
import json
import os
import shutil
import sys

SRC = sys.argv[1]   # folder with api-full.json and fork/ (a copy of __fork/)
DST = sys.argv[2]   # tests/fixtures/mcp
KEEP = {'s3': 6, 'iam': 4, 'guardduty': 4}

os.makedirs(os.path.join(DST, 'fork'), exist_ok=True)
kept = {}
for svc, n in KEEP.items():
    with open(os.path.join(SRC, 'fork', svc + '.json')) as f:
        fork = json.load(f)
    out = {}
    for region, resources in fork.items():
        names = list(resources)[:n]
        # IAM's account row holds statuses other than -1/0/1 (counts); keep it.
        if 'Account::Config' in resources and 'Account::Config' not in names:
            names.append('Account::Config')
        out[region] = {r: resources[r] for r in names}
        kept.setdefault(svc, {})[region] = set(names)
    with open(os.path.join(DST, 'fork', svc + '.json'), 'w') as f:
        json.dump(out, f, indent=1, sort_keys=True)
    # A real stat file too: the reader must skip it.
    shutil.copy(os.path.join(SRC, 'fork', svc + '.stat.json'), os.path.join(DST, 'fork', svc + '.stat.json'))

with open(os.path.join(SRC, 'api-full.json')) as f:
    api = json.load(f)
sl = {'__metadata': api['__metadata']}
for svc in KEEP:
    s = api[svc]
    detail = {}
    for region, resources in s['detail'].items():
        keep = kept[svc].get(region, set())
        rows = {r: v for r, v in resources.items() if r in keep}
        if rows:
            detail[region] = rows
    left = {r for reg in detail.values() for r in reg}
    summary = {}
    for rule, card in s['summary'].items():
        card = dict(card)
        for key in ('__affectedResources', '__remediationByResource'):
            if isinstance(card.get(key), dict):
                card[key] = {reg: (
                    [x for x in v if x in left] if isinstance(v, list)
                    else {x: y for x, y in v.items() if x in left} if isinstance(v, dict) else v)
                    for reg, v in card[key].items()}
        if any(rule in rules for reg in detail.values() for rules in reg.values()):
            summary[rule] = card
    sl[svc] = {'summary': summary, 'detail': detail, 'stats': s['stats']}
with open(os.path.join(DST, 'api-full.json'), 'w') as f:
    json.dump(sl, f, indent=1, sort_keys=True)

for svc in KEEP:
    fork = json.load(open(os.path.join(DST, 'fork', svc + '.json')))
    fails = sum(1 for reg in fork.values() for rules in reg.values() for row in rules.values() if row[0] == -1)
    det = sum(len(rules) for reg in sl[svc]['detail'].values() for rules in reg.values())
    print(svc, 'fork fails', fails, 'api detail rows', det)
