import random, pytest
from scheduler import HeapScheduler, ListScheduler, ValidationError, InstrumentedHeap

BOTH = [HeapScheduler, ListScheduler]


def drain(s):
    out = []
    while len(s): out.append(s.extract().task_id)
    return out


@pytest.mark.parametrize("cls", BOTH)
def test_empty_and_single(cls):
    s = cls(); assert s.extract() is None
    s.add("A", "a", 3); assert s.extract().task_id == "A" and s.extract() is None


@pytest.mark.parametrize("cls", BOTH)
def test_priority_and_fifo(cls):
    s = cls()
    for i, p in enumerate([3, 1, 3, 1, 2]): s.add(f"T{i}", "x", p)
    assert drain(s) == ["T1", "T3", "T4", "T0", "T2"]


@pytest.mark.parametrize("cls", BOTH)
@pytest.mark.parametrize("bad", [0, -1, 6, "abc", ""])
def test_invalid_priority(cls, bad):
    with pytest.raises(ValidationError): cls().add("A", "a", bad)


@pytest.mark.parametrize("cls", BOTH)
def test_duplicate_id_and_empty_name(cls):
    s = cls(); s.add("A", "a", 1)
    with pytest.raises(ValidationError): s.add("A", "b", 2)
    with pytest.raises(ValidationError): s.add("B", "  ", 2)
    assert len(s) == 1


@pytest.mark.parametrize("cls", BOTH)
def test_clear_and_same_description(cls):
    s = cls()
    for i in range(3): s.add(f"T{i}", "n", 2, "same description")
    assert s.clear() == 3 and s.extract() is None


@pytest.mark.parametrize("seed", range(20))
def test_oracle_and_equivalence(seed):
    rng = random.Random(seed); n = rng.randint(1, 200)
    pr = [rng.randint(1, 5) for _ in range(n)]
    h, l = HeapScheduler(), ListScheduler()
    for i, p in enumerate(pr): h.add(f"T{i}", "x", p); l.add(f"T{i}", "x", p)
    assert h.check_invariant()
    expected = [f"T{i}" for _, i in sorted((p, i) for i, p in enumerate(pr))]
    h2, l2 = HeapScheduler(), ListScheduler()
    for i, p in enumerate(pr): h2.add(f"T{i}", "x", p); l2.add(f"T{i}", "x", p)
    assert drain(h2) == expected and drain(l2) == expected


@pytest.mark.parametrize("seed", range(10))
def test_mixed_ops_match_each_other(seed):
    rng = random.Random(seed); h, l = HeapScheduler(), ListScheduler(); c = 0; oh, ol = [], []
    for _ in range(300):
        if rng.random() < .6:
            p = rng.randint(1, 5); h.add(f"T{c}", "x", p); l.add(f"T{c}", "x", p); c += 1
        else:
            a, b = h.extract(), l.extract()
            assert (a and a.task_id) == (b and b.task_id)
        assert h.check_invariant()


def test_every_task_extracted_exactly_once():
    s = HeapScheduler()
    for i in range(500): s.add(f"T{i}", "x", i % 5 + 1)
    out = drain(s); assert len(out) == len(set(out)) == 500


def test_large_input():
    s = HeapScheduler()
    for i in range(10000): s.add(f"T{i}", "x", random.Random(i).randint(1, 5))
    assert s.check_invariant() and len(s) == 10000


def test_instrumented_heap_sorts_and_counts():
    h = InstrumentedHeap(); keys = [(3, 1), (1, 2), (2, 3), (1, 4)]
    for k in keys: h.push(k)
    assert [h.pop() for _ in keys] == sorted(keys) and h.comparisons > 0
