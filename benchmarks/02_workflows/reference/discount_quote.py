# Reference snippet: host tools are injected by the benchmark worker.
# manifest-digest: ebb8d1a3
def f0(sku: str, qty: int, pct: int) -> int:
    total = price(sku) * qty
    return discount(total, pct=pct)
