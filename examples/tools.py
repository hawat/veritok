# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: 2026 Piotr Kostrzewa
"""Manifest factory for the examples.

A host decides exactly which Python callables a VeriTok program may reach, and
with which effect contract. Point the CLI at this factory:

    python3 veritok.py run examples/02_error_propagation.vt \\
        --args '[16.0]' --manifest examples.tools:bridge

Without --manifest the manifest is EMPTY, so a program calling anything
external is rejected instead of silently granted access to the host.
"""

from __future__ import annotations

import math

from veritok import PyBridge


def bridge() -> PyBridge:
    """Grant exactly two pure-but-fallible math functions."""
    tools = PyBridge()
    # `effects` is always explicit: nothing about a Python object can imply it.
    tools.register(math.sqrt, param_types=["F"], effects="!e")
    tools.register(math.floor, param_types=["F"], effects="!e")
    return tools
