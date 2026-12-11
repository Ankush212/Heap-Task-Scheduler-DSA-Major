"""Reproducible benchmark: heap vs list scheduler. No hardcoded results."""
import csv, os, platform, random, statistics as st, time, tracemalloc, sys
from scheduler import HeapScheduler, ListScheduler

SIZES = [100, 500, 1000, 5000, 10000]
REPS = 5
SEED = 55
HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, "results")


def dataset(n, seed=SEED):
    rng = random.Random(seed + n)
    return [(f"T{i}", f"Task {i}", rng.randint(1, 5)) for i in range(n)]


def environment():
    return dict(python=sys.version.split()[0], platform=platform.platform(),
                processor=platform.processor() or "UNKNOWN (fill in)",
                machine=platform.machine())


def fill(s, data):
    for tid, nm, p in data:
        s.add(tid, nm, p)


def drain(s):
    out = []
    while len(s):
        out.append(s.extract().task_id)
    return out


def timed(cls, data):
    s = cls()
    t0 = time.perf_counter(); fill(s, data); ti = time.perf_counter() - t0
    t0 = time.perf_counter()
    while len(s): s.extract()
    te = time.perf_counter() - t0
    return ti, te, s.stats


def peak_mem(cls, data):
    tracemalloc.start()
    s = cls(); fill(s, data)
    peak = tracemalloc.get_traced_memory()[1]
    tracemalloc.stop()
    return peak / 1024


def run_benchmark(sizes=SIZES, reps=REPS, progress=print):
    rows = []
    for n in sizes:
        data = dataset(n)
        expected = [tid for _, _, tid in sorted((p, i, tid) for i, (tid, _, p) in enumerate(data))]
        h, l = HeapScheduler(), ListScheduler(); fill(h, data); fill(l, data)
        ok = (drain(h) == expected) and (drain(l) == expected)
        for cls in (HeapScheduler, ListScheduler):
            mem = peak_mem(cls, data)
            for r in range(1, reps + 1):
                ti, te, stt = timed(cls, data)
                rows.append(dict(algorithm=cls.label, n=n, rep=r, insert_s=ti, extract_s=te,
                                 total_s=ti + te, peak_kb=mem, insert_ops=stt["inserts"],
                                 extract_ops=stt["extracts"], elements_inspected=stt["inspected"],
                                 correct=ok))
            progress(f"n={n} {cls.label} done")
    return rows


def summarize(rows):
    out = []
    for alg in ("heap", "list"):
        for n in sorted({r["n"] for r in rows}):
            g = [r for r in rows if r["algorithm"] == alg and r["n"] == n]
            d = dict(algorithm=alg, n=n, reps=len(g), correct=all(r["correct"] for r in g),
                     peak_kb=g[0]["peak_kb"], elements_inspected=g[0]["elements_inspected"])
            for k in ("insert_s", "extract_s", "total_s"):
                v = [r[k] for r in g]
                d[k + "_median"], d[k + "_mean"] = st.median(v), st.mean(v)
            out.append(d)
    return out


def write_csv(path, rows):
    with open(path, "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0])); w.writeheader(); w.writerows(rows)


def plots(summary, outdir=OUT):
    import matplotlib; matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    def one(key, title, ylabel, fname, scale=1.0, log=True):
        plt.figure(figsize=(7, 4.5))
        for alg in ("heap", "list"):
            pts = [(r["n"], r[key] * scale) for r in summary if r["algorithm"] == alg]
            plt.plot(*zip(*pts), marker="o", label=alg.capitalize() + " scheduler")
        plt.title(title); plt.xlabel("Number of tasks (n)"); plt.ylabel(ylabel)
        plt.xscale("log")
        if log: plt.yscale("log")
        plt.grid(True, alpha=.3); plt.legend(); plt.tight_layout()
        plt.savefig(os.path.join(outdir, fname), dpi=130); plt.close()
    one("insert_s_median", "Insertion Time (median)", "Time (ms, log)", "insertion_comparison.png", 1000)
    one("extract_s_median", "Extraction Time (median)", "Time (ms, log)", "extraction_comparison.png", 1000)
    one("total_s_median", "Total Time (median)", "Time (ms, log)", "benchmark_comparison.png", 1000)
    one("peak_kb", "Peak Traced Memory (insertion phase)", "Memory (KiB)", "memory_comparison.png", 1, False)


def main(sizes=SIZES, reps=REPS, progress=print):
    os.makedirs(OUT, exist_ok=True)
    rows = run_benchmark(sizes, reps, progress)
    summ = summarize(rows)
    write_csv(os.path.join(OUT, "benchmark_results.csv"), rows)
    write_csv(os.path.join(OUT, "benchmark_summary.csv"), summ)
    plots(summ)
    return dict(environment=environment(), seed=SEED, summary=summ)


if __name__ == "__main__":
    r = main()
    print(r["environment"])
    for s in r["summary"]:
        print(s["algorithm"], s["n"], f"ins={s['insert_s_median']*1000:.2f}ms ext={s['extract_s_median']*1000:.2f}ms ok={s['correct']}")
