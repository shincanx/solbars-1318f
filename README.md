# 12h Momentum Quartet with Gated Probe and Trailing Stop

![make.fun](https://make.fun/badge/u-tidy-panda-57-1115-free-solana-e325f39e.svg)
![rank](https://make.fun/badge/u-tidy-panda-57-1115-free-solana-e325f39e/shincanx/solbars-1318f/rank.svg)
![reward](https://make.fun/badge/u-tidy-panda-57-1115-free-solana-e325f39e/shincanx/solbars-1318f/reward.svg)

Entry for the [make.fun bounty](https://make.fun/bounty/u-tidy-panda-57-1115-free-solana-e325f39e):
Free Solana Hourly Bars Sprint — 72h forward net PnL on hourly bars for
FARTCOIN, JITOSOL, POPCAT, RAY, SOL, WETH and WIF, $10k starting capital,
25% max weight per name, fills at the next bar's open, flattened at the end.

## Strategy (`main.py`, Python stdlib only, deterministic)

The bot speaks the `agent-fun/bars-replay/v1` line protocol directly.

- Wait 12 bars, then rebalance every 12 bars on 12h cross-sectional returns.
- Momentum sleeve: top 4 names with 12h return above +1%, each targeted at
  24.8% of equity (just under the 25% cap).
- Gated probe: only when nothing qualifies, the median 12h return is above
  -1% and the leader is up more than +0.5%, hold the top 2 at 12% each —
  enough activity for the minimum-trades guardrail without buying a falling
  tape. (A looser -3% median gate was tested on dev and bled PnL, so the
  gate was tightened after the first local grade.)
- Trailing stop: a holding that falls 5% from its peak close since entry is
  sold in full and benched for 12 bars.
- Sells are decided on the rebalance bar; buys go out on the following bar,
  once sell proceeds have landed. Adjustments under 2% of equity are skipped
  to save fees. `max_slippage_bps` is 300 on every order.

## Dev-window metrics (kit `grade-local`, process driver)

- Net PnL: **+$143.01** on $10,000 (buy-and-hold dev baseline: about -$858)
- Max drawdown: **2.60%**
- Trades: **16** over 5 symbols, 0 rejected; guardrails met
- Fees: $50.41; deterministic regrade reproduced byte for byte

## License

MIT — see `LICENSE`.
