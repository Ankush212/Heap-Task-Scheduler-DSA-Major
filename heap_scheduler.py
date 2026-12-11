"""Binary min-heap priority scheduler using Python's heapq module.
Orders tasks by (priority, arrival); lower priority number runs first."""
import heapq
from scheduler_base import BaseScheduler, Task, ValidationError, PRIORITY_LABELS


class HeapScheduler(BaseScheduler):
    label = "heap"

    def _push(self, t):
        heapq.heappush(self._store, (t.priority, t.arrival, t))  # O(log n)

    def _pop(self):
        t = heapq.heappop(self._store)[2]  # O(log n)
        return t

    def peek(self):
        return self._store[0][2] if self._store else None  # O(1)

    def heap_array(self):
        return [e[2] for e in self._store]

    def check_invariant(self):
        a = self._store
        return all(a[(i - 1) // 2][:2] <= a[i][:2] for i in range(1, len(a)))

    def load_state(self, pending_tasks, completed_tasks=None, counter=0, existing_ids=None, stats=None):
        """Reconstruct in-memory min-heap state from persisted user records."""
        self.reset()
        self._store = [(t.priority, t.arrival, t) for t in pending_tasks]
        heapq.heapify(self._store)  # O(n) heap construction
        self.completed = list(completed_tasks) if completed_tasks else []
        self.counter = int(counter)
        if existing_ids is not None:
            self.ids = set(existing_ids)
        else:
            self.ids = {t.task_id for t in pending_tasks} | {t.task_id for t in self.completed}
        if stats:
            self.stats.update(stats)


class InstrumentedHeap:
    """Educational binary min-heap that counts key comparisons
    (heapq does not expose comparison counts)."""

    def __init__(self):
        self.a, self.comparisons = [], 0

    def _less(self, x, y):
        self.comparisons += 1
        return x < y

    def push(self, key):
        a = self.a
        a.append(key)
        i = len(a) - 1
        while i > 0 and self._less(a[i], a[(i - 1) // 2]):
            p = (i - 1) // 2
            a[i], a[p] = a[p], a[i]
            i = p

    def pop(self):
        a = self.a
        top, last = a[0], a.pop()
        if a:
            a[0], i = last, 0
            while True:
                l, r, m = 2 * i + 1, 2 * i + 2, i
                if l < len(a) and self._less(a[l], a[m]):
                    m = l
                if r < len(a) and self._less(a[r], a[m]):
                    m = r
                if m == i:
                    break
                a[i], a[m] = a[m], a[i]
                i = m
        return top


def ascii_tree(a, i=0, prefix="", is_left=True):
    """ASCII rendering of the heap array a (list of Task)."""
    if i >= len(a):
        return ""
    t = a[i]
    out = prefix + ("|-- " if i else "") + f"[{t.task_id} p{t.priority} #{t.arrival}]\n"
    child_prefix = prefix + ("|   " if i else "")
    for c in (2 * i + 1, 2 * i + 2):
        out += ascii_tree(a, c, child_prefix)
    return out
