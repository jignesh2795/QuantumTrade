"""
RiskEngine - Stateless risk validation for trade intents.

This module implements risk checks before orders are placed.

Classes:
    RiskDecision: Result of risk evaluation
    RiskConfig: Risk parameters
    RiskEngine: Stateless risk validator

Architectural rationale:
    - Stateless (all state passed in)
    - Pure validation (no side effects)
    - No execution logic
    - Configurable risk parameters
"""

from dataclasses import dataclass
from decimal import Decimal

from core.contracts.trade_intent import TradeIntent
from core.position.position import Position
from core.wallet.wallet import Wallet


@dataclass(frozen=True)
class RiskDecision:
    """
    Result of risk evaluation.

    Attributes:
        approved: True if intent passes all risk checks
        reason: Explanation if rejected (empty if approved)
    """

    approved: bool
    reason: str = ""

    @classmethod
    def approve(cls) -> "RiskDecision":
        """Create approved decision."""
        return cls(approved=True, reason="")

    @classmethod
    def reject(cls, reason: str) -> "RiskDecision":
        """Create rejected decision with reason."""
        return cls(approved=False, reason=reason)


@dataclass(frozen=True)
class RiskConfig:
    """
    Risk engine configuration parameters.

    Attributes:
        max_position_size_pct: Max position value as % of balance (e.g., 0.25 = 25%)
        max_trades_per_day: Maximum number of trades allowed per day
        require_sufficient_balance: If True, enforce balance checks
        min_notional: Minimum order value in USDT (Binance requires $5+)
        max_consecutive_losses: Max losses in a row before cooldown
    """

    max_position_size_pct: Decimal = Decimal("0.5")
    max_trades_per_day: int = 10
    require_sufficient_balance: bool = True
    min_notional: Decimal = Decimal("0")           # Set to 5.50 for live Binance trading
    max_consecutive_losses: int = 2


class RiskEngine:
    """
    Stateless risk validation engine.

    Evaluates trade intents against risk rules without side effects.

    Example:
        >>> config = RiskConfig(
        ...     max_position_size_pct=Decimal("0.5"),
        ...     max_trades_per_day=10,
        ... )
        >>> engine = RiskEngine(config)
        >>>
        >>> decision = engine.evaluate(
        ...     intent=intent,
        ...     wallet=wallet,
        ...     positions={},
        ...     trades_today=5,
        ... )
        >>> if decision.approved:
        ...     # Proceed with order
    """

    def __init__(self, config: RiskConfig) -> None:
        """
        Initialize risk engine with configuration.

        Args:
            config: Risk parameters
        """
        self.config = config

    def evaluate(
        self,
        intent: TradeIntent,
        wallet: Wallet,
        positions: dict[str, Position],
        trades_today: int = 0,
        current_market_price: Decimal | None = None,
    ) -> RiskDecision:
        """
        Evaluate trade intent against risk rules.

        Args:
            intent: TradeIntent to validate
            wallet: Current wallet state
            positions: Current positions by symbol
            trades_today: Number of trades executed today
            current_market_price: Required for MARKET orders to estimate cost

        Returns:
            RiskDecision (approved or rejected with reason)

        Risk checks performed (in order):
            1. Trades per day limit
            2. Min notional value ($5.50 Binance minimum)
            3. Sufficient available balance
            4. Position size limit
        """
        # Check 1: Trades per day limit
        decision = self._check_trades_per_day(trades_today)
        if not decision.approved:
            return decision

        # Resolve effective price for cost calculations
        effective_price = self._resolve_price(intent, current_market_price)
        if effective_price is None and intent.side == "BUY":
            return RiskDecision.reject(
                "Cannot validate MARKET buy order: no price available. "
                "Pass current_market_price for MARKET orders."
            )

        # Check 2: Min notional value
        if effective_price is not None:
            decision = self._check_min_notional(intent, effective_price)
            if not decision.approved:
                return decision

        # Check 3: Sufficient balance
        if self.config.require_sufficient_balance and effective_price is not None:
            decision = self._check_sufficient_balance(intent, wallet, effective_price)
            if not decision.approved:
                return decision

        # Check 4: Position size limit
        decision = self._check_position_size_limit(intent, wallet, positions, effective_price)
        if not decision.approved:
            return decision

        return RiskDecision.approve()

    def _resolve_price(
        self,
        intent: TradeIntent,
        current_market_price: Decimal | None,
    ) -> Decimal | None:
        """Get the best available price for calculations."""
        if intent.price is not None:
            return intent.price
        return current_market_price

    def _check_trades_per_day(self, trades_today: int) -> RiskDecision:
        """Check if trades per day limit is exceeded."""
        if trades_today >= self.config.max_trades_per_day:
            return RiskDecision.reject(
                f"Daily trade limit exceeded. "
                f"Trades today: {trades_today}, Limit: {self.config.max_trades_per_day}"
            )
        return RiskDecision.approve()

    def _check_min_notional(
        self, intent: TradeIntent, effective_price: Decimal
    ) -> RiskDecision:
        """
        Check order value meets Binance minimum notional ($5.50).

        Binance rejects orders below $5 USDT with FILTER_FAILURE: MIN_NOTIONAL.
        We use $5.50 to include a small fee buffer.
        """
        notional = intent.quantity * effective_price
        if notional < self.config.min_notional:
            return RiskDecision.reject(
                f"Order value ${notional:.2f} is below the minimum "
                f"${self.config.min_notional} (Binance MIN_NOTIONAL filter). "
                f"Increase quantity or price."
            )
        return RiskDecision.approve()

    def _check_sufficient_balance(
        self, intent: TradeIntent, wallet: Wallet, effective_price: Decimal
    ) -> RiskDecision:
        """Check if sufficient capital is available."""
        if intent.side == "SELL":
            return RiskDecision.approve()

        required = intent.quantity * effective_price
        if required > wallet.available:
            return RiskDecision.reject(
                f"Insufficient available balance. "
                f"Required: {required:.4f}, Available: {wallet.available:.4f}"
            )
        return RiskDecision.approve()

    def _check_position_size_limit(
        self,
        intent: TradeIntent,
        wallet: Wallet,
        positions: dict[str, Position],
        effective_price: Decimal | None,
    ) -> RiskDecision:
        """Check if resulting position would exceed size limit."""
        # SELL orders reduce risk — no position size cap needed
        if intent.side == "SELL":
            return RiskDecision.approve()
        if effective_price is None:
            return RiskDecision.approve()   # Can't check without price — defer to exchange

        current_position = positions.get(intent.symbol)

        if current_position is None or current_position.is_closed:
            new_quantity = intent.quantity if intent.side == "BUY" else -intent.quantity
        else:
            if intent.side == "BUY":
                new_quantity = current_position.quantity + intent.quantity
            else:
                new_quantity = current_position.quantity - intent.quantity

        position_value = abs(new_quantity) * effective_price
        max_position_value = wallet.balance * self.config.max_position_size_pct

        if position_value > max_position_value:
            return RiskDecision.reject(
                f"Position size limit exceeded. "
                f"Position value: {position_value:.4f}, "
                f"Max allowed: {max_position_value:.4f} "
                f"({self.config.max_position_size_pct * 100:.0f}% of balance)"
            )
        return RiskDecision.approve()
