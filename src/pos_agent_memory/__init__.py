# Copyright 2026 Jerzy Skiba
# SPDX-License-Identifier: Apache-2.0

"""PoS Agent Memory: durable operational memory for AI agents behind an authorization gate.

LAB software. The Proof-of-Silence engine is not included; the memory talks to a
gate through the small Gate interface (pos_agent_memory.gate.Gate).
"""

from .errors import Blocked
from .gate import Decision, Gate, ReferenceGate, Verdict
from .host import call, open_native
from .keys import KeyRegistry, Role, Signer
from .legacy import LegacyMemory
from .memory import AgentMemory, AnchoredMemory, NativeMemory
from .native import dispatch
from .witness import WitnessClient, WitnessError

__version__ = "0.3.4"

__all__ = [
    "AgentMemory",
    "AnchoredMemory",
    "Blocked",
    "Decision",
    "Gate",
    "KeyRegistry",
    "LegacyMemory",
    "NativeMemory",
    "ReferenceGate",
    "Role",
    "Signer",
    "Verdict",
    "WitnessClient",
    "WitnessError",
    "__version__",
    "call",
    "dispatch",
    "open_native",
]
