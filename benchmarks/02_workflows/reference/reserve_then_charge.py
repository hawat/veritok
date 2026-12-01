# Reference snippet: host tools are injected by the benchmark worker.
# manifest-digest: ebb8d1a3
def f0(sku: str, qty: int, total: int) -> str:
    reservation = reserve(sku, qty)
    payment = charge(total)
    return reservation + "|" + payment
