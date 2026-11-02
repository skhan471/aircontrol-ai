import json
from pathlib import Path
import numpy as np

def analyze_run4_trials():
    path = Path('logs/session_physical_m4_calibrated_A_run4.jsonl')
    records = [json.loads(line) for line in path.open('r', encoding='utf-8')]
    
    frames = [r for r in records if r.get('type') == 'frame']
    task_events = [r for r in records if r.get('type') == 'task_event']
    
    trial_starts = {te['trial_id']: te for te in task_events if te.get('event_subtype') == 'trial_start'}
    trial_ends = {te['trial_id']: te for te in task_events if te.get('event_subtype') == 'trial_end'}
    misses = [te for te in task_events if te.get('event_subtype') == 'selection_attempt_miss']
    entries = [te for te in task_events if te.get('event_subtype') == 'target_entry']
    exits = [te for te in task_events if te.get('event_subtype') == 'target_exit']
    
    # Map frames to trials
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
            
    print(f"=== TRIAL BY TRIAL AUDIT FOR RUN 4 (N={len(trial_starts)}) ===")
    for t_id, t_start in sorted(trial_starts.items()):
        tx, ty = t_start['target_pos']
        w = t_start.get('target_width_px', 64.0)
        radius = w / 2.0
        t_end = trial_ends.get(t_id, {})
        outcome = t_end.get('outcome', 'UNKNOWN')
        att_cnt = t_end.get('attempts_count', 0)
        dur = t_end.get('acquisition_time_s', 0.0)
        
        # Distances
        raw_dists = []
        filt_dists = []
        disp_dists = []
        
        t_frames = trial_frames.get(t_id, [])
        tracked_frames = [f for f in t_frames if f.get('has_tracking')]
        
        for f in tracked_frames:
            if f.get('raw_screen'):
                raw_dists.append(np.hypot(f['raw_screen'][0] - tx, f['raw_screen'][1] - ty))
            if f.get('filtered_screen'):
                filt_dists.append(np.hypot(f['filtered_screen'][0] - tx, f['filtered_screen'][1] - ty))
            if f.get('cursor_screen'):
                disp_dists.append(np.hypot(f['cursor_screen'][0] - tx, f['cursor_screen'][1] - ty))
                
        min_raw = min(raw_dists) if raw_dists else float('inf')
        min_filt = min(filt_dists) if filt_dists else float('inf')
        min_disp = min(disp_dists) if disp_dists else float('inf')
        
        t_misses = [m for m in misses if m.get('trial_id') == t_id]
        miss_errors = [round(m.get('selection_error_px', 0.0), 1) for m in t_misses]
        
        t_entries = [e for e in entries if e.get('trial_id') == t_id]
        
        print(f"{t_id}: target=({tx:4d}, {ty:4d}), r={radius:4.1f}px | min_disp={min_disp:6.1f}px, min_raw={min_raw:6.1f}px | entries={len(t_entries)}, att={att_cnt} | out={outcome:7s} | miss_errs={miss_errors}")

if __name__ == '__main__':
    analyze_run4_trials()
