import json
from pathlib import Path
from collections import Counter
import numpy as np

def analyze_misses(path: Path):
    records = []
    with path.open('r', encoding='utf-8') as f:
        for line in f:
            records.append(json.loads(line))
            
    frames = [r for r in records if r.get('type') == 'frame']
    task_events = [r for r in records if r.get('type') == 'task_event']
    trial_starts = {te['trial_id']: te for te in task_events if te.get('event_subtype') == 'trial_start'}
    trial_ends = {te['trial_id']: te for te in task_events if te.get('event_subtype') == 'trial_end'}
    misses = [te for te in task_events if te.get('event_subtype') == 'selection_attempt_miss']
    
    print(f"Total selection_attempt_miss events: {len(misses)}")
    
    trial_frames = {t_id: [] for t_id in trial_starts.keys()}
    current_trial = None
    for r in records:
        if r.get('type') == 'task_event':
            st = r.get('event_subtype')
            if st == 'trial_start':
                current_trial = r.get('trial_id')
            elif st == 'trial_end':
                current_trial = None
        elif r.get('type') == 'frame' and current_trial:
            trial_frames[current_trial].append(r)
            
    trial_min_dists = {}
    print("\n--- Trial Analysis (Distances & Attempts) ---")
    for t_id, t_start in sorted(trial_starts.items()):
        tx, ty = t_start['target_pos']
        w = t_start.get('target_width_px', 64.0)
        radius = w / 2.0
        t_end = trial_ends.get(t_id, {})
        outcome = t_end.get('outcome', 'UNKNOWN')
        att_cnt = t_end.get('attempts_count', 0)
        entries = t_end.get('target_entries_count', 0)
        
        dists = []
        for f in trial_frames[t_id]:
            if f.get('has_tracking') and f.get('cursor_screen'):
                cx, cy = f['cursor_screen']
                dists.append(np.hypot(cx - tx, cy - ty))
        
        min_d = min(dists) if dists else float('inf')
        trial_min_dists[t_id] = min_d
        entered = min_d <= radius
        
        trial_misses = [m for m in misses if m.get('trial_id') == t_id]
        miss_errors = [round(m.get('selection_error_px', 0.0), 1) for m in trial_misses]
        
        print(f"  {t_id}: target=({tx}, {ty}), outcome={outcome}, att={att_cnt}, entries={entries}, min_d={min_d:.1f}px, r={radius}px, entered={entered}, errors={miss_errors}")

    tax_counts = Counter()
    for m in misses:
        t_id = m.get('trial_id')
        err = m.get('selection_error_px', 0.0)
        t_start = trial_starts.get(t_id, {})
        radius = t_start.get('target_width_px', 64.0) / 2.0
        min_trial_d = trial_min_dists.get(t_id, float('inf'))
        
        # Taxonomy classification:
        # 1. Pinch displacement / boundary shift: cursor was inside or close to target boundary (err <= radius * 1.5)
        # 2. Geometric inaccessibility: Target was never reachable within comfortable range (min_trial_d > 200px and err > 300px)
        # 3. Filter lag / dynamic overshoot: min_trial_d <= radius * 2.0, but pinch occurred with moderate overshoot (radius * 1.5 < err <= 250px)
        # 4. Premature pinch: Operator pinched during approach movement before reaching proximity (err > 250px, but min_trial_d <= 200px)
        if err <= radius * 1.5:
            tax_counts['pinch_boundary_displacement'] += 1
        elif min_trial_d > 200.0 and err > 300.0:
            tax_counts['geometric_inaccessibility'] += 1
        elif min_trial_d <= radius * 2.0:
            tax_counts['filter_lag_overshoot'] += 1
        else:
            tax_counts['premature_pinch_during_approach'] += 1
            
    print("\n--- Detailed Miss Taxonomy (N=107) ---")
    for k, v in sorted(tax_counts.items()):
        print(f"  {k}: {v} ({v/len(misses)*100:.2f}%)")

if __name__ == '__main__':
    analyze_misses(Path('logs/session_physical_m4_calibrated_A_run2.jsonl'))
