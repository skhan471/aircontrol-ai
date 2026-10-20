"""Thread-safe bounded queue with drop-oldest semantics for zero-lag pipeline operation."""

from __future__ import annotations

import collections
import threading
from typing import Generic, Optional, TypeVar

T = TypeVar("T")


class DropOldestQueue(Generic[T]):
    """Thread-safe bounded queue where pushing to a full queue drops the oldest item.

    This ensures consumers (e.g. MediaPipe detector or UI preview) never suffer from
    latency buildup caused by backlog accumulation.
    """

    def __init__(self, maxsize: int = 1) -> None:
        if maxsize < 1:
            raise ValueError(f"maxsize must be >= 1, got {maxsize}")
        self._maxsize: int = maxsize
        self._deque: collections.deque[T] = collections.deque(maxlen=maxsize)
        self._lock = threading.Lock()
        self._not_empty = threading.Condition(self._lock)
        self._dropped_count: int = 0
        self._pushed_count: int = 0
        self._popped_count: int = 0

    @property
    def maxsize(self) -> int:
        return self._maxsize

    @property
    def dropped_count(self) -> int:
        """Total number of items dropped due to buffer overflow."""
        with self._lock:
            return self._dropped_count

    @property
    def pushed_count(self) -> int:
        """Total number of items successfully pushed."""
        with self._lock:
            return self._pushed_count

    @property
    def popped_count(self) -> int:
        """Total number of items successfully popped."""
        with self._lock:
            return self._popped_count

    def put(self, item: T) -> bool:
        """Put an item into the queue.

        If the queue is at capacity, the oldest item is discarded immediately
        to ensure the queue never blocks the producer and the newest data is preserved.

        Returns:
            bool: True if an older item was dropped, False if inserted without drop.
        """
        dropped = False
        with self._lock:
            if len(self._deque) == self._maxsize:
                self._deque.popleft()
                self._dropped_count += 1
                dropped = True
            self._deque.append(item)
            self._pushed_count += 1
            self._not_empty.notify()
        return dropped

    def get(self, timeout: Optional[float] = None) -> T:
        """Get the oldest item from the queue, blocking until one is available.

        Args:
            timeout: Maximum seconds to wait. None means block indefinitely.

        Raises:
            TimeoutError: If timeout expires before an item is available.
        """
        with self._not_empty:
            if not self._deque:
                if not self._not_empty.wait(timeout=timeout):
                    raise TimeoutError("Queue get timed out")
            if not self._deque:
                raise TimeoutError("Queue get timed out after wakeup")
            item = self._deque.popleft()
            self._popped_count += 1
            return item

    def get_nowait(self) -> Optional[T]:
        """Get the oldest item without blocking, or return None if empty."""
        with self._lock:
            if self._deque:
                self._popped_count += 1
                return self._deque.popleft()
            return None

    def qsize(self) -> int:
        """Return the current number of items in the queue."""
        with self._lock:
            return len(self._deque)

    def empty(self) -> bool:
        """Return True if the queue is empty."""
        with self._lock:
            return len(self._deque) == 0

    def full(self) -> bool:
        """Return True if the queue is full."""
        with self._lock:
            return len(self._deque) >= self._maxsize

    def clear(self) -> int:
        """Clear all items in the queue and return the number of items removed."""
        with self._lock:
            count = len(self._deque)
            self._deque.clear()
            return count
