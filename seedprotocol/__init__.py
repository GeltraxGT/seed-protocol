"""Seed Protocol: tiny seed grows whole app, deterministically."""

from .core import Growth, Seed, diff_seeds, grow, mutate

__all__ = ["Seed", "Growth", "grow", "mutate", "diff_seeds"]
__version__ = "1.0.0"
