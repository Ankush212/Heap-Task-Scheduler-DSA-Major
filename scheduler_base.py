"""Shared base classes and validation for TaskFlow priority schedulers."""
from dataclasses import dataclass, asdict
import time


PRIORITY_LABELS = {
    1: "Critical",
    2: "High",
    3: "Medium",
    4: "Low",
    5: "Very Low",
}


class ValidationError(ValueError):
    """Raised when task input fails validation rules."""
    pass


@dataclass
class Task:
    task_id: str
    name: str
    priority: int
    arrival: int
    description: str = ""

    @property
    def key(self):
        return (self.priority, self.arrival)

    def to_dict(self):
        return asdict(self)


class BaseScheduler:
    label = "base"

    def __init__(self):
        self.reset()

    def reset(self):
        self._store, self.ids, self.counter, self.completed = [], set(), 0, []
        self.stats = dict(
            inserts=0,
            extracts=0,
            insert_time=0.0,
            extract_time=0.0,
            append_calls=0,
            inspected=0,
            removals=0,
        )

    def __len__(self):
        return len(self._store)

    def add(self, task_id, name, priority, description=""):
        task_id = str(task_id).strip()
        if not task_id:
            raise ValidationError("Task ID cannot be empty.")
        if len(task_id) > 64:
            raise ValidationError("Task ID must be 64 characters or fewer.")
        if task_id in self.ids:
            raise ValidationError(f"Task ID '{task_id}' already exists.")
        name_clean = str(name).strip()
        if not name_clean:
            raise ValidationError("Task name cannot be empty.")
        if len(name_clean) > 160:
            raise ValidationError("Task name must be 160 characters or fewer.")
        if isinstance(priority, bool) or not isinstance(priority, int):
            try:
                priority = int(str(priority).strip())
            except ValueError:
                raise ValidationError("Priority must be an integer from 1 to 5.")
        if not 1 <= priority <= 5:
            raise ValidationError("Priority must be between 1 and 5.")
        self.counter += 1  # arrival order is always system assigned
        t = Task(task_id, name_clean, priority, self.counter, str(description or "").strip())
        t0 = time.perf_counter()
        self._push(t)
        self.stats["insert_time"] += time.perf_counter() - t0
        self.stats["inserts"] += 1
        self.ids.add(task_id)
        return t

    def extract(self):
        """Return next Task or None when the queue is empty."""
        if not self._store:
            return None
        t0 = time.perf_counter()
        t = self._pop()
        self.stats["extract_time"] += time.perf_counter() - t0
        self.stats["extracts"] += 1
        self.completed.append(t)
        return t

    def clear(self):
        n = len(self._store)
        keep = self.completed
        self.reset()
        self.completed = keep
        return n

    def pending_sorted(self):
        return sorted((e[2] for e in self._store), key=lambda t: t.key)
