"""
QuantumTrade Strategy Library.

Available strategies:
    NoTradeStrategy     — Defensive cash-holder, always produces zero intents
    SMACrossoverStrategy — Golden/death cross on two SMA lines

Usage:
    from modules.strategies import SMACrossoverStrategy, NoTradeStrategy
"""

from modules.strategies.no_trade import NoTradeStrategy
from modules.strategies.sma_crossover import SMACrossoverStrategy

__all__ = [
    "NoTradeStrategy",
    "SMACrossoverStrategy",
]
