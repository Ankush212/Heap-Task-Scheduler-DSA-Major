"""Terminal interface for TaskFlow (uses the same scheduler module as Flask)."""
import random
from scheduler import HeapScheduler, ListScheduler, ValidationError, InstrumentedHeap, ascii_tree
import benchmark

BANNER = """==========================================
       TASKFLOW - TASK SCHEDULER
       HEAP-BASED PRIORITY QUEUE
=========================================="""
MENU = """
1. Add Task
2. View Pending Tasks
3. Extract Next Task
4. View Completed Tasks
5. Display Heap Structure
6. Compare Algorithms
7. View Operation Statistics
8. Run Benchmark
9. Exit
"""
s = HeapScheduler()


def show(t):
    print(f"Task ID: {t.task_id}\nTask Name: {t.name}\nPriority: {t.priority}\nArrival Order: {t.arrival}")


def add():
    try:
        t = s.add(input("Task ID: "), input("Task Name: "), input("Priority (1-5, 1=Critical): "), input("Description: "))
    except ValidationError as e:
        return print(f"Error: {e}")
    print("\nTask added successfully!\n"); show(t); print("\nInsertion Complexity: O(log n)")


def pending():
    ts = s.pending_sorted()
    if not ts: return print("No pending tasks.")
    for i, t in enumerate(ts, 1):
        print(f"{i:>3}. {t.task_id:<8} P{t.priority}  #{t.arrival:<4} {t.name}")


def extract():
    t = s.extract()
    if not t: return print("Queue is empty. Nothing to extract.")
    print("\nNEXT TASK EXECUTED\n"); show(t); print("\nExtraction Complexity: O(log n)")


def completed():
    if not s.completed: return print("No completed tasks.")
    for t in s.completed:
        print(f"{t.task_id:<8} P{t.priority} #{t.arrival:<4} {t.name}")


def heap():
    a = s.heap_array()
    if not a: return print("Heap is empty.")
    print("Heap array (priority, arrival):", [(t.priority, t.arrival) for t in a])
    print("Parent=(i-1)//2  Left=2i+1  Right=2i+2\nInvariant holds:", s.check_invariant(), "\n")
    print(ascii_tree(a))


def compare():
    n = 2000
    data = benchmark.dataset(n)
    print(f"Quick comparison on n={n} identical tasks (seed {benchmark.SEED}):")
    res = {}
    for cls in (HeapScheduler, ListScheduler):
        ti, te, st = benchmark.timed(cls, data)
        res[cls.label] = (ti, te, st)
        print(f"  {cls.label:<5} insert={ti*1000:8.2f} ms  extract={te*1000:9.2f} ms  inspected={st['inspected']}")
    h = InstrumentedHeap()
    for tid, _, p in data: h.push((p, int(tid[1:])))
    while h.a: h.pop()
    print(f"  Instrumented heap key comparisons (educational): {h.comparisons}")
    print("\nComplexity: heap insert O(log n), extract O(log n), peek O(1) | list insert O(1) amortized, extract O(n), peek O(n)")
    print("Recommendation: heap suits interleaved/extraction-heavy workloads; a list can win for insert-only or very small queues.")


def stats():
    for k, v in s.stats.items():
        print(f"  {k}: {v:.6f}" if isinstance(v, float) else f"  {k}: {v}")
    print(f"  pending: {len(s)}  completed: {len(s.completed)}")
    if s.stats["inserts"]: print(f"  avg insert: {s.stats['insert_time']/s.stats['inserts']*1e6:.2f} us")
    if s.stats["extracts"]: print(f"  avg extract: {s.stats['extract_time']/s.stats['extracts']*1e6:.2f} us")


def bench():
    full = input("Full benchmark (100-10000, 5 reps; list scheduler is slow at 10k)? [y/N]: ").lower() == "y"
    r = benchmark.main(benchmark.SIZES if full else [100, 500, 1000])
    print(r["environment"])
    for x in r["summary"]:
        print(f"{x['algorithm']:<5} n={x['n']:<6} ins={x['insert_s_median']*1000:9.3f} ms ext={x['extract_s_median']*1000:10.3f} ms correct={x['correct']}")
    print("CSV and PNG files written to results/")


ACTIONS = {"1": add, "2": pending, "3": extract, "4": completed, "5": heap, "6": compare, "7": stats, "8": bench}

if __name__ == "__main__":
    print(BANNER)
    while True:
        print(MENU)
        c = input("Enter your choice: ").strip()
        if c == "9": print("Goodbye!"); break
        (ACTIONS.get(c) or (lambda: print("Invalid choice. Enter 1-9.")))()
