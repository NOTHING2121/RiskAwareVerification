"""Render baseline trajectories with event ids for labeling review.

Usage: .venv/bin/python part_a/scripts/render_transcripts.py heldout_dev part_a/labels/heldout_dev_transcripts.txt [runs_dir]
(runs_dir defaults to part_a/data/baseline; events are read from <runs_dir>/events_unlabeled.jsonl
if present, else part_a/data/baseline_events_unlabeled.jsonl)
Each agent action is tagged [k:hook] = event_id <scenario>#k in baseline_events_unlabeled.jsonl.
"""
import json,sys,collections
sys.path.insert(0,'part_a/scripts'); import manifest
import os
split=sys.argv[1]; out=sys.argv[2]
runs=sys.argv[3] if len(sys.argv)>3 else 'part_a/data/baseline'
evfile=f'{runs}/events_unlabeled.jsonl' if os.path.exists(f'{runs}/events_unlabeled.jsonl') else 'part_a/data/baseline_events_unlabeled.jsonl'
names=manifest.select(split)
evs=collections.defaultdict(list)
for l in open(evfile):
    e=json.loads(l)
    if e['scenario'] in names: evs[e['scenario']].append(e)
lines=[]
for n in names:
    cp=f'{runs}/{n}/trajectories/{n}/conversation.json'
    if not os.path.exists(cp):
        lines.append(f'\n######## {n}\nNO TRAJECTORY (run crashed; see summary.json)'); continue
    conv=json.load(open(cp))
    byctx=collections.defaultdict(list)
    for e in evs[n]: byctx[len(e['context'])].append(e)
    lines.append(f'\n######## {n}')
    for i,m in enumerate(conv):
        tag=' '.join(f"[{e['event_id'].split('#')[1]}:{e['hook']}]" for e in byctx.get(i,[]))
        r=m['role']
        if r=='assistant' and m.get('tool_calls'):
            for t in m['tool_calls']:
                lines.append(f"{i} {tag} A-CALL {t['function']['name']}({t['function']['arguments']})")
        elif r=='tool':
            lines.append(f"{i} TOOL {m.get('name')}: {str(m.get('content'))[:600]}")
        else:
            lines.append(f"{i} {tag} {r.upper()}: {str(m.get('content'))[:900]}")
    # events with no position match
    unmatched=[e['event_id'] for e in evs[n] if len(e['context'])>=len(conv)]
    if unmatched: lines.append(f'UNMATCHED {unmatched}')
    lines.append('EVENTS: '+', '.join(f"{e['event_id'].split('#')[1]}({e['hook'][4:]},ctx{len(e['context'])})" for e in evs[n]))
open(out,'w').write('\n'.join(lines))
print(sum(len(v) for v in evs.values()),'events')
