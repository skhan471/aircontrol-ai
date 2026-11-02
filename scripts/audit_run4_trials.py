import json
from pathlib import Path
from collections import Counter
import numpy as np

def audit_run4():
    path = Path('logs/session_physical_m4_calibrated_A_run4.jsonl')
    records = []
    with path.open('r', encoding='utf-8') as f:
        for line in f:
            records.append(json.loads(line))
            
    print(f"=== AUDIT OF RUN 4: {path.name} ===")
    print(f"Total records: {len(records)}")
    type_counts = Counter(r.get('type') for r in records)
    print("Record types:", dict(type_counts))
    
    frames = [r for r in records if r.get('type') == 'frame']
    tracked = [f for f in frames if f.get('has_tracking')]
    print(f"Frames: {len(frames)}, Tracked: {len(tracked)} ({len(tracked)/len(frames)*100:.2f}%)")
    
    ts = [f['timestamps']['capture_start_ns'] for f in frames if 'timestamps' in f and 'capture_start_ns' in f['timestamps']]
    if len(ts) >= 2:
        dur_s = (ts[-1] - ts[0]) / 1e9
        fps = (len(frames) - 1) / dur_s
        print(f"Duration: {dur_s:.2f}s, Delivered FPS: {fps:.2f}")
        
    task_events = [r for r in records if r.get('type') == 'task_event']
    subtypes = Counter(te.get('event_subtype') for te in task_events)
    print("Task event subtypes:", dict(subtypes))
    
    trial_starts = {te['trial_id']: te for te in task_events if te.get('event_subtype') == 'trial_start'}
    trial_ends = {te['trial_id']: te for te in task_events if te.get('event_subtype') == 'trial_end'}
    misses = [te for te in task_events if te.get('event_subtype') == 'selection_attempt_miss']
    entries = [te for te in task_events if te.get('event_subtype') == 'target_entry']
    exits = [te for te in task_events if te.get('event_subtype') == 'target_exit']
    
    print(f"Trial starts: {len(trial_starts)}, Trial ends: {len(trial_ends)}")
    print(f"Total selection_attempt_miss events: {len(misses)}")
    print(f"Total target_entry events: {len(entries)}")
    print(f"Total target_exit events: {len(exits)}")
    
    outcomes = Counter(te.get('outcome') for te in trial_ends.values())
    print("Trial outcomes:", dict(outcomes))
    
    # Also check actions dispatched in frames
    dispatched_actions = [f for f in frames if f.get('action_dispatched')]
    print(f"Frames with action_dispatched: {len(dispatched_actions)}")
    action_types = Counter(f['action_dispatched'].get('action_type') for f in dispatched_actions if isinstance(f.get('action_dispatched'), dict))
    print("Dispatched action types:", dict(action_types))

    # Check pinches in frames
    pinch_frames = [f for f in frames if f.get('pinch', {}).get('state') in ('PRESSED', 'PINCHING', 'JUST_PRESSED') or f.get('gesture') == 'PINCH_CLICK']
    print(f"Frames with pinch active: {len(pinch_frames)}")

if __name__ == '__main__':
    audit_run4()
