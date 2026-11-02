import json
from pathlib import Path

def trace_trial_11():
    path = Path('logs/session_physical_m4_calibrated_A_run4.jsonl')
    records = [json.loads(line) for line in path.open('r', encoding='utf-8')]
    
    in_trial_11 = False
    trial_records = []
    
    for r in records:
        if r.get('type') == 'task_event':
            st = r.get('event_subtype')
            tid = r.get('trial_id')
            if st == 'trial_start' and tid == 'TARGET_ACQ_11':
                in_trial_11 = True
                print(">>> TRIAL 11 START:", r)
            elif st == 'trial_end' and tid == 'TARGET_ACQ_11':
                in_trial_11 = False
                print(">>> TRIAL 11 END:", r)
            elif in_trial_11:
                print(">>> TRIAL 11 EVENT:", r)
        elif in_trial_11 and r.get('type') == 'frame':
            trial_records.append(r)
            
    print(f"\nTotal frames in Trial 11: {len(trial_records)}")
    
    # Target is (651, 768), radius = 48.0
    tx, ty = 651, 768
    
    for f in trial_records:
        fid = f.get('frame_id')
        has_t = f.get('has_tracking')
        raw = f.get('raw_screen')
        filt = f.get('filtered_screen')
        cur = f.get('cursor_screen')
        p = f.get('pinch', {})
        p_dist = p.get('distance')
        p_state = p.get('state')
        gest = f.get('gesture')
        act = f.get('action_dispatched')
        
        # Check if pinch or action or near target
        dist = ((cur[0] - tx)**2 + (cur[1] - ty)**2)**0.5 if cur else 9999
        
        if dist < 100 or p_state in ('PRESSED', 'JUST_PRESSED') or gest == 'PINCH_CLICK' or act:
            print(f"Frame {fid:4d}: dist={dist:5.1f}px | cur={cur} | raw={raw} | filt={filt} | pinch_dist={p_dist} | pinch_state={p_state} | gest={gest} | act={act}")

if __name__ == '__main__':
    trace_trial_11()
