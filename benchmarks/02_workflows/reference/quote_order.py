# Reference snippet: host tools are injected by the benchmark worker.
# manifest-digest: ebb8d1a3
def f0(sku: str, qty: int) -> int:
    unit = price(sku)
    delivery = shipping(qty)
    return unit * qty + delivery
