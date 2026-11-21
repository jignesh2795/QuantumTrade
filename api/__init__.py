"""
api — v1.6 REST + WebSocket access layer (plan: POST_V1_5_1_V1_6_IMPLEMENTATION_PLAN.md).

Sits on top of TradingEngineService only. Never mutates wallet/position/order
state directly; order entry is exclusively service.submit_intent().
"""

__all__ = ["__version__"]