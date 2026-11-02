import json
from pathlib import Path
from collections import Counter
import numpy as np

def audit_session(path: Path):
    records = []
    with path.open('r', encoding='utf-8') as f:
        for line in f:
            records.append(json.loads(line))
            
    header = records[0] if records else {}
    print(f"=== Session Audit: {path.name} ===")
    print(f"Total records: {len(records)}")
    type_counts = Counter(r.get('type') for r in records)
    print("Record types:", dict(type_counts))
    
    frames = [r for r in records if r.get('type') == 'frame']
    tracked = [f for f in frames if f.get('has_tracking')]
    tracking_cov = len(tracked) / len(frames) * 100.0 if frames else 0.0
    print(f"Frames: {len(frames)}, Tracked: {len(tracked)} ({tracking_cov:.2f}%)")
    
    ts = [f['timestamps']['capture_start_ns'] for f in frames if 'timestamps' in f and 'capture_start_ns' in f['timestamps']]
    if len(ts) >= 2:
        dur_s = (ts[-1] - ts[0]) / 1e9
        fps = (len(frames) - 1) / dur_s
        print(f"Duration: {dur_s:.2f}s, Delivered FPS: {fps:.2f}")
    
    task_events = [r for r in records if r.get('type') == 'task_event']
    subtypes = Counter(te.get('event_subtype') for te in task_events)
    print("Task event subtypes:", dict(subtypes))
    
    trial_starts = [te for te in task_events if te.get('event_subtype') == 'trial_start']
    trial_ends = [te for te in task_events if te.get('event_subtype') == 'trial_end']
    print(f"Trial starts: {len(trial_starts)}, Trial ends: {len(trial_ends)}")
    
    # Check trial IDs
    expected_ids = [
        f"HOLD_STILL_{i:02d}" for i in range(1, 6)
    ] + [
        f"TARGET_ACQ_{i:02d}" for i in range(1, 25)
    ] + [
        f"FALSE_ACT_{i:02d}" for i in range(1, 11)
    ]
    
    start_ids = [te.get('trial_id') for te in trial_starts]
    end_ids = [te.get('trial_id') for te in trial_ends]
    print(f"Unique start IDs: {len(set(start_ids))}, Unique end IDs: {len(set(end_ids))}")
    print(f"Missing start IDs: {set(expected_ids) - set(start_ids)}")
    print(f"Missing end IDs: {set(expected_ids) - set(end_ids)}")
    
    outcomes = Counter(te.get('outcome') for te in trial_ends)
    print("Trial end outcomes:", dict(outcomes))
    
    target_ends = [te for te in trial_ends if te.get('task_name') == 'TARGET_ACQUISITION']
    print(f"\n--- Target Acquisition Trials (N={len(target_ends)}) ---")
    
    target_outcomes = Counter(te.get('outcome') for te in target_ends)
    print("Target outcomes:", dict(target_outcomes))
    
    attempts = [te.get('attempts_count', 0) for te in target_ends]
    entries = [te.get('target_entries_count', 0) for te in target_ends]
    first_succ = sum(1 for te in target_ends if te.get('first_attempt_outcome') == 'SUCCESS')
    eventual_succ = sum(1 for te in target_ends if te.get('eventual_success') or te.get('outcome') == 'SUCCESS')
    
    print(f"Total attempts: {sum(attempts)}")
    print(f"Mean attempts across all {len(target_ends)} trials: {np.mean(attempts):.4f}")
    non_zero_attempts = [a for a in attempts if a > 0]
    if non_zero_attempts:
        print(f"Mean attempts across {len(non_zero_attempts)} attempted trials: {np.mean(non_zero_attempts):.4f}")
    print(f"Trials with 0 attempts: {sum(1 for a in attempts if a == 0)}")
    print(f"First-attempt successes: {first_succ} / {len(target_ends)} ({first_succ/len(target_ends)*100:.2f}%)")
    print(f"Eventual successes: {eventual_succ} / {len(target_ends)} ({eventual_succ/len(target_ends)*100:.2f}%)")
    
    # Detailed trial breakdown
    print("\nTrial-by-trial summary:")
    for te in target_ends:
        t_id = te.get('trial_id')
        out = te.get('outcome')
        att = te.get('attempts_count', 0)
        ent = te.get('target_entries_count', 0)
        err = te.get('selection_error_px')
        f_err = te.get('first_attempt_error_px')
        dur = te.get('acquisition_time_s')
        t_pos = te.get('target_pos')
        print(f"  {t_id}: outcome={out}, att={att}, entries={ent}, dur={dur:.2f}s, target_pos={t_pos}, sel_err={err}, first_err={f_err}")

    # Check HOLD_STILL and FALSE_ACT
    hold_ends = [te for te in trial_ends if te.get('task_name') == 'HOLD_STILL']
    false_ends = [te for te in trial_ends if te.get('task_name') == 'FALSE_ACTIVATION_RESISTANCE']
    print(f"\nHOLD_STILL: N={len(hold_ends)}, outcomes={dict(Counter(te.get('outcome') for te in hold_ends))}")
    print(f"FALSE_ACT: N={len(false_ends)}, outcomes={dict(Counter(te.get('outcome') for te in false_ends))}")

if __name__ == '__main__':
    audit_session(Path('logs/session_physical_m4_calibrated_A_run2.jsonl'))
