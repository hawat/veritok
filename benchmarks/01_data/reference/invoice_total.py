# Reference snippet: host tools are injected by the benchmark worker.
# manifest-digest: ebb8d1a3
def f0(rows: list[dict[str, int]]) -> int:
    return sum(r["qty"] * r["price"] for r in rows if "qty" in r and "price" in r and r["qty"] > 0 and r["price"] >= 0)
