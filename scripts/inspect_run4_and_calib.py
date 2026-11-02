import json
from pathlib import Path

def inspect():
    calib = json.loads(Path('configs/reachability_calibration_run3.json').read_text(encoding='utf-8'))
    print("=== CALIBRATION POINTS IN configs/reachability_calibration_run3.json ===")
    for p in calib.get('point_results', []):
        name = p.get('name')
        sp = p.get('screen_pos')
        cp = p.get('confirmed_screen_pos')
        ca = p.get('confirmed_camera_anchor')
        meth = p.get('confirmation_method')
        min_d = p.get('min_dist_px')
        t = p.get('time_to_confirm_s')
        print(f"{name:15s}: target={sp}, confirmed={cp}, dist={min_d}px, anchor={ca}, method={meth}, time={t}s")

    print("\nCalibration Envelope:")
    print("  Cursor envelope X:", calib.get('cursor_envelope_x'))
    print("  Cursor envelope Y:", calib.get('cursor_envelope_y'))
    print("  Camera envelope X:", calib.get('camera_envelope_x'))
    print("  Camera envelope Y:", calib.get('camera_envelope_y'))
    print("  Recommended active margins: X =", calib.get('recommended_active_margin_x'), "Y =", calib.get('recommended_active_margin_y'))
    print("  Recommended scale: X =", calib.get('recommended_scale_x'), "Y =", calib.get('recommended_scale_y'))
    print("  Recommended offset: X =", calib.get('recommended_offset_x'), "Y =", calib.get('recommended_offset_y'))

if __name__ == '__main__':
    inspect()
