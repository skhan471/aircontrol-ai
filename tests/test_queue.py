"""Unit tests for thread-safe DropOldestQueue."""

import threading
import time
import pytest
from aircontrol.core.queue import DropOldestQueue


def test_queue_initialization():
    q = DropOldestQueue(maxsize=2)
    assert q.maxsize == 2
    assert q.qsize() == 0
    assert q.empty() is True
    assert q.full() is False
    assert q.dropped_count == 0
    assert q.pushed_count == 0
    assert q.popped_count == 0

    with pytest.raises(ValueError):
        DropOldestQueue(maxsize=0)


def test_queue_put_and_get():
    q = DropOldestQueue(maxsize=2)
    dropped = q.put("A")
    assert dropped is False
    assert q.qsize() == 1
    assert q.empty() is False

    dropped = q.put("B")
    assert dropped is False
    assert q.qsize() == 2
    assert q.full() is True

    item = q.get(timeout=0.1)
    assert item == "A"
    assert q.qsize() == 1

    item = q.get(timeout=0.1)
    assert item == "B"
    assert q.empty() is True


def test_queue_drop_oldest():
    q = DropOldestQueue(maxsize=1)
    d1 = q.put("Frame1")
    assert d1 is False
    assert q.dropped_count == 0

    # Putting to full queue drops the oldest item ("Frame1")
    d2 = q.put("Frame2")
    assert d2 is True
    assert q.dropped_count == 1
    assert q.pushed_count == 2

    # The consumer gets Frame2 directly, without seeing Frame1
    item = q.get(timeout=0.1)
    assert item == "Frame2"
    assert q.empty() is True

    # Multi-item drop check
    q2 = DropOldestQueue(maxsize=2)
    q2.put(1)
    q2.put(2)
    assert q2.put(3) is True  # Drops 1, contains [2, 3]
    assert q2.put(4) is True  # Drops 2, contains [3, 4]
    assert q2.dropped_count == 2
    assert q2.get() == 3
    assert q2.get() == 4


def test_queue_timeouts():
    q = DropOldestQueue(maxsize=2)
    with pytest.raises(TimeoutError):
        q.get(timeout=0.05)

    assert q.get_nowait() is None


def test_queue_multithreaded_producer_consumer():
    q = DropOldestQueue(maxsize=1)
    num_frames = 100
    received = []
    stop_event = threading.Event()

    def producer():
        for i in range(num_frames):
            q.put(i)
            time.sleep(0.001)

    def consumer():
        while not stop_event.is_set():
            try:
                val = q.get(timeout=0.05)
                received.append(val)
            except TimeoutError:
                if len(received) > 0 and q.empty():
                    break

    p_thread = threading.Thread(target=producer)
    c_thread = threading.Thread(target=consumer)

    c_thread.start()
    p_thread.start()

    p_thread.join()
    time.sleep(0.05)
    stop_event.set()
    c_thread.join()

    # Consumer must have received items in strictly ascending order
    assert len(received) > 0
    for i in range(len(received) - 1):
        assert received[i] < received[i + 1]
    # Total pushed items must be num_frames
    assert q.pushed_count == num_frames
    assert q.popped_count + q.qsize() + q.dropped_count == num_frames
