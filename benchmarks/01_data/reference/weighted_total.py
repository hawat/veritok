# Reference snippet: host tools are injected by the benchmark worker.
# manifest-digest: ebb8d1a3
def f0(nums: list[int], weights: list[int]) -> int:
    return sum(n * w for n, w in zip(nums, weights))
