class RiskManager:
    def __init__(
        self,
        trade_size_usd: float = 100.0,
        take_profit_pct: float = 2.0,
        stop_loss_pct: float = 1.0,
        leverage: float = 4.0,
        max_open_positions: int = 1,
    ):
        self.trade_size_usd = trade_size_usd
        self.take_profit_pct = take_profit_pct
        self.stop_loss_pct = stop_loss_pct
        self.leverage = leverage
        self.max_open_positions = max_open_positions

    def notional_value(self) -> float:
        return self.trade_size_usd * self.leverage

    def position_size(self, price: float) -> float:
        """Base currency units to buy/sell."""
        return self.notional_value() / price

    def take_profit_price(self, entry: float, side: str) -> float:
        if side.upper() == "BUY":
            return entry * (1 + self.take_profit_pct / 100)
        return entry * (1 - self.take_profit_pct / 100)

    def stop_loss_price(self, entry: float, side: str) -> float:
        if side.upper() == "BUY":
            return entry * (1 - self.stop_loss_pct / 100)
        return entry * (1 + self.stop_loss_pct / 100)

    def risk_reward_ratio(self) -> float:
        return self.take_profit_pct / self.stop_loss_pct

    def max_loss_usd(self) -> float:
        return self.notional_value() * (self.stop_loss_pct / 100)

    def max_gain_usd(self) -> float:
        return self.notional_value() * (self.take_profit_pct / 100)

    def update(self, **kwargs):
        for k, v in kwargs.items():
            if hasattr(self, k):
                setattr(self, k, v)
