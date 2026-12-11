"""Unsorted-list alternative priority scheduler for DSA benchmarking and comparison."""
from scheduler_base import BaseScheduler, Task, ValidationError, PRIORITY_LABELS


class ListScheduler(BaseScheduler):
    label = "list"

    def _push(self, t):
        self._store.append((t.priority, t.arrival, t))  # O(1) amortized
        self.stats["append_calls"] += 1

    def _pop(self):
        self.stats["inspected"] += len(self._store)  # full scan for the minimum
        best = min(self._store, key=lambda e: e[:2])
        self._store.remove(best)  # O(n)
        self.stats["removals"] += 1
        return best[2]

    def peek(self):
        return min(self._store, key=lambda e: e[:2])[2] if self._store else None
