# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 Piotr Kostrzewa
"""Task set for the VeriTok vs Python comparison.

Every task is:

- expressible in both languages with the same amount of work,
- pure and self-contained, so neither arm needs a granted capability,
- deterministic, with hidden test cases the model never sees.

The tasks deliberately look like the work VeriTok is aimed at: filtering and
aggregating records, numbers that must not silently become floats, optional
fields, string assembly.

Note on what this does NOT measure: because no task needs an external call,
the API-hallucination mechanism (the signature hash) is out of scope here. It
cannot fail by construction -- a program citing a function that is not in the
manifest does not run -- so there is nothing to measure.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True)
class Task:
    name: str
    prompt: str
    """What the model is asked for, identically in both arms."""
    signature: str
    """The required entry signature, stated in both arms' own notation."""
    py_signature: str
    cases: tuple[tuple[list[Any], Any], ...]
    """(args, expected) pairs. Hidden from the model."""
    tags: tuple[str, ...] = field(default=())


TASKS: tuple[Task, ...] = (
    Task(
        name="sum_positive",
        prompt="Return the sum of the strictly positive numbers in nums.",
        signature="f0 (nums:[I]) -> I !p",
        py_signature="def f0(nums: list[int]) -> int",
        cases=(([[3, -1, 4, 0, -7]], 7), ([[]], 0), ([[-5]], 0)),
        tags=("filter", "aggregate"),
    ),
    Task(
        name="count_in_range",
        prompt="Return how many numbers in nums are greater than lo and less than hi.",
        signature="f0 (nums:[I], lo:I, hi:I) -> I !p",
        py_signature="def f0(nums: list[int], lo: int, hi: int) -> int",
        cases=(
            ([[1, 5, 10, 50], 0, 20], 3),
            ([[1, 5, 10, 50], 5, 10], 0),
            ([[], 0, 1], 0),
        ),
        tags=("filter", "logic"),
    ),
    Task(
        name="max_minus_min",
        prompt="Return the largest value in nums minus the smallest value in nums.",
        signature="f0 (nums:[I]) -> I !p",
        py_signature="def f0(nums: list[int]) -> int",
        cases=(([[4, -2, 9]], 11), ([[7]], 0)),
        tags=("aggregate",),
    ),
    Task(
        name="average_floor",
        prompt=(
            "Return the integer average of nums, rounded down (floor division). "
            "If nums is empty, return 0."
        ),
        signature="f0 (nums:[I]) -> I !p",
        py_signature="def f0(nums: list[int]) -> int",
        cases=(([[1, 2, 3, 4]], 2), ([[10]], 10), ([[]], 0)),
        tags=("aggregate", "division", "edge-case"),
    ),
    Task(
        name="scale_to_float",
        prompt=(
            "Return the sum of nums multiplied by rate, as a floating point number."
        ),
        signature="f0 (nums:[I], rate:F) -> F !p",
        py_signature="def f0(nums: list[int], rate: float) -> float",
        cases=(([[2, 3], 1.5], 7.5), ([[], 2.0], 0.0)),
        tags=("conversion",),
    ),
    Task(
        name="doubled_evens",
        prompt="Return a list with every even number in nums doubled, odd numbers dropped.",
        signature="f0 (nums:[I]) -> [I] !p",
        py_signature="def f0(nums: list[int]) -> list[int]",
        cases=(([[1, 2, 3, 4]], [4, 8]), ([[1, 3]], []), ([[0]], [0])),
        tags=("filter", "map", "modulo"),
    ),
    Task(
        name="sorted_descending",
        prompt="Return nums sorted from largest to smallest.",
        signature="f0 (nums:[I]) -> [I] !p",
        py_signature="def f0(nums: list[int]) -> list[int]",
        cases=(([[3, 1, 2]], [3, 2, 1]), ([[]], []), ([[5, 5]], [5, 5])),
        tags=("sort",),
    ),
    Task(
        name="longest_word",
        prompt="Return the longest string in words. If words is empty, return the empty string.",
        signature="f0 (words:[S]) -> S !p",
        py_signature="def f0(words: list[str]) -> str",
        cases=((
            [["a", "ccc", "bb"]], "ccc"), ([[]], ""), ([["x"]], "x"),
        ),
        tags=("strings", "edge-case"),
    ),
    Task(
        name="join_upper",
        prompt="Return the strings in words uppercased and joined with a comma and no space.",
        signature="f0 (words:[S]) -> S !p",
        py_signature="def f0(words: list[str]) -> str",
        cases=(([["ab", "cd"]], "AB,CD"), ([[]], ""), ([["x"]], "X")),
        tags=("strings",),
    ),
    Task(
        name="trim_and_drop_empty",
        prompt=(
            "Split text on commas, strip whitespace from each part, drop the parts "
            "that are empty, and return the remaining parts as a list."
        ),
        signature="f0 (text:S) -> [S] !p",
        py_signature="def f0(text: str) -> list[str]",
        cases=((["a , ,b "], ["a", "b"]), ([""], []), (["x"], ["x"])),
        tags=("strings", "filter"),
    ),
    Task(
        name="config_with_default",
        prompt=(
            'Return the value of the "retries" key in cfg. If the key is missing, '
            "return 3."
        ),
        signature="f0 (cfg:{S:I}) -> I !p",
        py_signature="def f0(cfg: dict[str, int]) -> int",
        cases=(([{"retries": 7}], 7), ([{}], 3), ([{"other": 1}], 3)),
        tags=("optional", "dict"),
    ),
    Task(
        name="sum_dict_values",
        prompt="Return the sum of all values in cfg.",
        signature="f0 (cfg:{S:I}) -> I !p",
        py_signature="def f0(cfg: dict[str, int]) -> int",
        cases=(([{"a": 1, "b": 2}], 3), ([{}], 0)),
        tags=("dict", "aggregate"),
    ),
    Task(
        name="keys_sorted",
        prompt="Return the keys of cfg sorted alphabetically.",
        signature="f0 (cfg:{S:I}) -> [S] !p",
        py_signature="def f0(cfg: dict[str, int]) -> list[str]",
        cases=(([{"b": 1, "a": 2}], ["a", "b"]), ([{}], [])),
        tags=("dict", "sort"),
    ),
    Task(
        name="qty_total",
        prompt=(
            'Each row in rows is a record. Return the total of the "qty" values, '
            'counting only the rows that have a "qty" key with a value above zero.'
        ),
        signature="f0 (rows:[{S:I}]) -> I !p",
        py_signature="def f0(rows: list[dict[str, int]]) -> int",
        cases=(
            ([[{"qty": 3}, {"note": 1}, {"qty": 0}, {"qty": 5}]], 8),
            ([[]], 0),
            ([[{"note": 1}]], 0),
        ),
        tags=("records", "guard", "aggregate"),
    ),
    Task(
        name="rows_summary",
        prompt=(
            'Return a summary string "<N> rows, <T> units" where N is how many rows '
            'have a "qty" key and T is the total of those qty values.'
        ),
        signature="f0 (rows:[{S:I}]) -> S !p",
        py_signature="def f0(rows: list[dict[str, int]]) -> str",
        cases=(
            ([[{"qty": 2}, {"x": 9}, {"qty": 5}]], "2 rows, 7 units"),
            ([[]], "0 rows, 0 units"),
        ),
        tags=("records", "strings", "conversion"),
    ),
    Task(
        name="pairwise_sum",
        prompt=(
            "a and b have the same length. Return a list where each element is the "
            "sum of the elements at the same position in a and b."
        ),
        signature="f0 (a:[I], b:[I]) -> [I] !p",
        py_signature="def f0(a: list[int], b: list[int]) -> list[int]",
        cases=(([[1, 2, 3], [10, 20, 30]], [11, 22, 33]), ([[], []], [])),
        tags=("index", "map"),
    ),
    Task(
        name="running_total_last",
        prompt=(
            "Return the sum of nums, but stop adding as soon as the running total "
            "would exceed limit; return the total reached."
        ),
        signature="f0 (nums:[I], limit:I) -> I !p",
        py_signature="def f0(nums: list[int], limit: int) -> int",
        cases=(
            ([[5, 5, 5], 12], 10),
            ([[100], 10], 0),
            ([[1, 2], 100], 3),
        ),
        tags=("fold", "conditional"),
    ),
    Task(
        name="percent_of_total",
        prompt=(
            "Return what percentage of the sum of nums the largest element is, as a "
            "floating point number. If the sum is zero, return 0.0."
        ),
        signature="f0 (nums:[I]) -> F !p",
        py_signature="def f0(nums: list[int]) -> float",
        cases=(([[1, 1, 2]], 50.0), ([[]], 0.0), ([[0, 0]], 0.0)),
        tags=("conversion", "division", "edge-case"),
    ),
    Task(
        name="contains_word",
        prompt=(
            "Return true if any string in words contains needle as a substring, "
            "false otherwise."
        ),
        signature="f0 (words:[S], needle:S) -> B !p",
        py_signature="def f0(words: list[str], needle: str) -> bool",
        cases=(
            ([["alpha", "beta"], "pha"], True),
            ([["alpha"], "zz"], False),
            ([[], "a"], False),
        ),
        tags=("strings", "logic"),
    ),
    Task(
        name="label_and_count",
        prompt=(
            "Return the string label uppercased, then a colon and a space, then how "
            'many numbers in nums are above zero. Example: "ORDERS: 2".'
        ),
        signature="f0 (nums:[I], label:S) -> S !p",
        py_signature="def f0(nums: list[int], label: str) -> str",
        cases=(
            ([[1, -1, 5], "orders"], "ORDERS: 2"),
            ([[], "x"], "X: 0"),
        ),
        tags=("strings", "conversion", "filter"),
    ),
)


def by_name(name: str) -> Task:
    for task in TASKS:
        if task.name == name:
            return task
    raise KeyError(name)
