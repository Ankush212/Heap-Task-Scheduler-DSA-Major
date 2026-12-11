# Algorithm Design – Heap-Based Task Scheduler
**Task:** (task_id, name, description, priority 1–5, arrival). **Key:** (priority, arrival); arrival is unique and system assigned, so keys are totally ordered.

**Heap insert:** append at end; sift up while key < parent key. Parent=(i-1)//2, children 2i+1, 2i+2. O(log n).
**Heap extract:** swap root with last, remove last, sift down choosing the smaller child. O(log n). Peek O(1).
**List insert:** append, O(1) amortized. **List extract:** scan for minimum key, remove it, O(n).

**Invariants:** root is minimum key; each parent ≤ children; equal priorities leave in arrival order; IDs unique; each inserted task is extracted exactly once unless cleared; empty extraction returns None. Verified by tests against a sorted-list oracle with seeded random data.

**Space:** both O(n) storage, O(1) auxiliary per operation.
