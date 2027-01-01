"""Compact, evidence-labelled machining process animation records.

This package consumes the planner/checker records without changing tool choice
or cutting-time estimates. It deliberately refuses to invent cutter paths when
the checker did not retain the required stock height fields.
"""
from .build import build_process, write_process

__all__ = ["build_process", "write_process"]
