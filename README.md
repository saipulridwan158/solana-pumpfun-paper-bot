# solana-pumpfun-paper-bot

Entry untuk make.fun pumpfun-replay/v2 (u-eager-stork-76 sprint). Bot paper-trading
pump.fun: momentum entry scalper — masuk pada koin baru (<120 slot) dengan ≥0.3 SOL
buy volume dalam ≥6 trades, keluar via take-profit +10%, stop-loss −15%, atau time
stop 240 slot. Deterministik: hanya baca event/marks/state, tidak ada jam dinding.

Hasil grade-local: net PnL −0.625 SOL (return −6.2%), 447 round trip, win rate 36%,
max drawdown 6.9% — guardrails met (429 RT ≥0.01 SOL).
