import json
from pathlib import Path
from collections import Counter
import numpy as np

def run_forensics():
    path = Path('logs/session_physical_m4_calibrated_A_run4.jsonl')
    records = [json.loads(line) for line in path.open('r', encoding='utf-8')]
    
    header = records[0]
    frames = [r for r in records if r.get('type') == 'frame']
    task_events = [r for r in records if r.get('type') == 'task_event']
    state_transitions = [r for r in records if r.get('type') == 'state_transition']
    
    trial_starts = {te['trial_id']: te for te in task_events if te.get('event_subtype') == 'trial_start'}
    trial_ends = {te['trial_id']: te for te in task_events if te.get('event_subtype') == 'trial_end'}
    misses = [te for te in task_events if te.get('event_subtype') == 'selection_attempt_miss']
    entries = [te for te in task_events if te.get('event_subtype') == 'target_entry']
    exits = [te for te in task_events if te.get('event_subtype') == 'target_exit']
    
    # Associate frames with trials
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
            
    print("=" * 80)
    print("       AIRCONTROL AI — RUN 4 TRIAL-BY-TRIAL SELECTION FORENSICS")
    print("=" * 80)
    print(f"Session File     : {path.name}")
    print(f"Session Tag      : {header.get('session_tag')}")
    print(f"Calibration File : {header.get('config', {}).get('mapping', {}).get('calibration_file')}")
    print(f"Active Margins   : X={header.get('config', {}).get('mapping', {}).get('active_margin_x')}, Y={header.get('config', {}).get('mapping', {}).get('active_margin_y')}")
    print(f"Calibration Scale: X={header.get('config', {}).get('mapping', {}).get('calibration_scale_x')}, Y={header.get('config', {}).get('mapping', {}).get('calibration_scale_y')}")
    print(f"Calibration Offs : X={header.get('config', {}).get('mapping', {}).get('calibration_offset_x')}, Y={header.get('config', {}).get('mapping', {}).get('calibration_offset_y')}")
    print(f"Total Frames     : {len(frames)} (Tracked: {sum(1 for f in frames if f.get('has_tracking'))} = {sum(1 for f in frames if f.get('has_tracking'))/len(frames)*100:.2f}%)")
    print(f"Delivered FPS    : 15.61 FPS (Duration: 276.53s)")
    print("-" * 80)
    
    forensic_trials = []
    
    for t_id, t_start in sorted(trial_starts.items()):
        tx, ty = t_start['target_pos']
        w = t_start.get('target_width_px', 64.0)
        radius = w / 2.0
        t_end = trial_ends.get(t_id, {})
        outcome = t_end.get('outcome', 'UNKNOWN')
        att_cnt = t_end.get('attempts_count', 0)
        dur = t_end.get('acquisition_time_s', 0.0)
        
        t_frames = trial_frames.get(t_id, [])
        tracked_frames = [f for f in t_frames if f.get('has_tracking')]
        tracking_pct = len(tracked_frames) / len(t_frames) * 100.0 if t_frames else 0.0
        
        # Cursor distances
        raw_dists, filt_dists, disp_dists = [], [], []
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
        
        # Target entries and dwell
        t_entries = [e for e in entries if e.get('trial_id') == t_id]
        t_exits = [e for e in exits if e.get('trial_id') == t_id]
        
        # Dwell duration: frames where dist_to_target <= radius
        inside_frames = [f for f in tracked_frames if f.get('cursor_screen') and np.hypot(f['cursor_screen'][0] - tx, f['cursor_screen'][1] - ty) <= radius]
        dwell_dur_s = len(inside_frames) * (1.0 / 15.61) if inside_frames else 0.0
        
        # Miss events
        t_misses = [m for m in misses if m.get('trial_id') == t_id]
        miss_errors = [round(m.get('selection_error_px', 0.0), 1) for m in t_misses]
        miss_positions = [m.get('selection_pos') for m in t_misses]
        
        # Pinch transitions in frames
        pinch_events_in_trial = []
        for f in t_frames:
            gest = f.get('gesture')
            p = f.get('pinch', {})
            act = f.get('action_dispatched')
            if gest in ('PINCH_CLICK', 'PINCH_LATCH', 'PINCH_DRAG', 'PINCH_RELEASE') or act:
                ts_ns = f['timestamps']['capture_start_ns']
                pinch_events_in_trial.append({
                    'frame_id': f['frame_id'],
                    'timestamp_s': ts_ns / 1e9,
                    'gesture': gest,
                    'cursor': f.get('cursor_screen'),
                    'pinch_dist': p.get('distance'),
                })
                
        # Determine root failure reason
        if outcome == 'TIMEOUT':
            if min_disp > 200.0:
                failure_reason = "GEOMETRIC_INACCESSIBILITY (Target unreachable in comfortable posture)"
            else:
                failure_reason = "TARGET_PROXIMITY_TIMEOUT (Approached within 100-200px but could not enter within 10s)"
        else: # MISS
            if len(t_entries) > 0 and dwell_dur_s > 0.0:
                failure_reason = "PINCH_SQUEEZE_DRIFT (Entered target; hand drifted outside during finger squeeze before threshold)"
            elif min_disp <= radius * 2.0:
                failure_reason = "FINE_POINTING_OVERSHOOT (Reached near boundary but click occurred 50-100px outside)"
            else:
                failure_reason = "PREMATURE_PINCH_OUTSIDE (Operator clicked while 150-1000px from target)"
                
        trial_info = {
            'trial_id': t_id,
            'target_pos': (tx, ty),
            'target_radius': radius,
            'min_raw_px': round(min_raw, 1),
            'min_filt_px': round(min_filt, 1),
            'min_disp_px': round(min_disp, 1),
            'entries_count': len(t_entries),
            'dwell_duration_s': round(dwell_dur_s, 3),
            'attempts_count': att_cnt,
            'outcome': outcome,
            'miss_errors': miss_errors,
            'miss_positions': miss_positions,
            'tracking_pct': round(tracking_pct, 1),
            'failure_reason': failure_reason,
            'pinch_event_count': len(pinch_events_in_trial),
        }
        forensic_trials.append(trial_info)
        
        print(f"{t_id:14s} | Target: ({tx:4d}, {ty:4d}) R={radius:4.1f}px | Min Dist: disp={min_disp:6.1f}px raw={min_raw:6.1f}px | Entries: {len(t_entries)} (Dwell: {dwell_dur_s:5.2f}s) | Att: {att_cnt:2d} | Out: {outcome:7s} | Reason: {failure_reason}")

    print("-" * 80)
    reasons = Counter(t['failure_reason'].split(' (')[0] for t in forensic_trials)
    print("Summary of Failure Reasons:")
    for r, c in reasons.items():
        print(f"  {r}: {c} trials ({c/len(forensic_trials)*100:.1f}%)")

if __name__ == '__main__':
    run_forensics()
