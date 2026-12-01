# Reference snippet: host tools are injected by the benchmark worker.
# manifest-digest: ebb8d1a3
def f0(text: str) -> list[str]:
    return sorted(s.strip().lower() for s in text.split(",") if s.strip())
