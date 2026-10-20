"""Benchmark comparing Windows OpenCV VideoCapture backends: DirectShow (DSHOW) vs Media Foundation (MSMF)."""

import time
import cv2
import numpy as np


def benchmark_backend(backend_name: str, backend_id: int, runs: int = 60) -> dict:
    print(f"\n==================================================")
    print(f" Testing Backend: {backend_name}")
    print(f"==================================================")

    # 1. Measure initialization time
    t0 = time.perf_counter()
    cap = cv2.VideoCapture(0, backend_id)
    t_open = (time.perf_counter() - t0) * 1000

    if not cap.isOpened():
        return {
            "backend": backend_name,
            "opened": False,
            "open_time_ms": round(t_open, 2),
            "error": "Failed to open device",
        }

    # 2. Configure properties
    fourcc_set = cap.set(cv2.CAP_PROP_FOURCC, cv2.VideoWriter_fourcc(*"MJPG"))
    w_set = cap.set(cv2.CAP_PROP_FRAME_WIDTH, 640)
    h_set = cap.set(cv2.CAP_PROP_FRAME_HEIGHT, 480)
    fps_set = cap.set(cv2.CAP_PROP_FPS, 30)
    auto_exp_set = cap.set(cv2.CAP_PROP_AUTO_EXPOSURE, 0.75)

    actual_w = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH))
    actual_h = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
    actual_fps = cap.get(cv2.CAP_PROP_FPS)
    actual_fourcc_val = int(cap.get(cv2.CAP_PROP_FOURCC))
    actual_fourcc = (
        "".join([chr((actual_fourcc_val >> 8 * i) & 0xFF) for i in range(4)])
        if actual_fourcc_val > 0
        else "UNKNOWN"
    )
    actual_exp = cap.get(cv2.CAP_PROP_EXPOSURE)
    actual_auto_exp = cap.get(cv2.CAP_PROP_AUTO_EXPOSURE)

    # 3. Read first frame (negotiation / warmup)
    t_f0 = time.perf_counter()
    ret_first, frame_first = cap.read()
    t_first_frame = (time.perf_counter() - t_f0) * 1000

    # 4. Stream benchmark
    read_times = []
    success_count = 1 if ret_first else 0
    fail_count = 0 if ret_first else 1
    brightnesses = [float(np.mean(frame_first))] if ret_first else []

    t_stream_start = time.perf_counter()
    for _ in range(runs):
        t_r0 = time.perf_counter()
        ret, frame = cap.read()
        t_r1 = time.perf_counter()
        if ret and frame is not None:
            read_times.append((t_r1 - t_r0) * 1000)
            brightnesses.append(float(np.mean(frame)))
            success_count += 1
        else:
            fail_count += 1

    t_stream_end = time.perf_counter()
    total_stream_time = t_stream_end - t_stream_start
    sustained_fps = (len(read_times) / total_stream_time) if total_stream_time > 0 else 0.0

    # 5. Teardown time
    t_c0 = time.perf_counter()
    cap.release()
    t_close = (time.perf_counter() - t_c0) * 1000

    res = {
        "backend": backend_name,
        "opened": True,
        "open_time_ms": round(t_open, 2),
        "first_frame_ms": round(t_first_frame, 2),
        "close_time_ms": round(t_close, 2),
        "resolution_negotiated": f"{actual_w}x{actual_h}",
        "fps_negotiated": actual_fps,
        "fourcc_negotiated": actual_fourcc,
        "exposure_negotiated": actual_exp,
        "auto_exposure_negotiated": actual_auto_exp,
        "frames_attempted": runs + 1,
        "frames_successful": success_count,
        "frames_failed": fail_count,
        "sustained_fps": round(sustained_fps, 2),
        "frame_read_ms_median": round(float(np.median(read_times)), 2) if read_times else 0.0,
        "frame_read_ms_p95": round(float(np.percentile(read_times, 95)), 2) if read_times else 0.0,
        "mean_frame_brightness": round(float(np.mean(brightnesses)), 2) if brightnesses else 0.0,
    }
    for k, v in res.items():
        print(f"  {k}: {v}")
    return res


if __name__ == "__main__":
    print("AirControl AI: Windows Camera Backend Comparison (DSHOW vs MSMF)")
    r_dshow = benchmark_backend("DSHOW", cv2.CAP_DSHOW, runs=60)
    time.sleep(1.0)
    r_msmf = benchmark_backend("MSMF", cv2.CAP_MSMF, runs=60)
