import json
from pathlib import Path

def trace():
    path = Path('logs/session_physical_m4_calibrated_A_run4.jsonl')
    records = [json.loads(line) for line in path.open('r', encoding='utf-8')]
    frames = [r for r in records if r.get('type') == 'frame']
    tx, ty = 651, 768
    for f in frames:
        fid = f.get('frame_id')
        if 1855 <= fid <= 1875:
            cur = f.get('cursor_screen')
            dist = ((cur[0] - tx)**2 + (cur[1] - ty)**2)**0.5 if cur else 9999
            p = f.get('pinch', {})
            print(f"Frame {fid}: dist={dist:5.1f} | cur={cur} | raw={f.get('raw_screen')} | filt={f.get('filtered_screen')} | p_dist={p.get('distance')} | gest={f.get('gesture')}")

if __name__ == '__main__':
    trace()
