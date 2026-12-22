# Clean Hourly Solana Paper Bot (Dec 22)

[![make.fun bounty](https://make.fun/badge/u-luna-dev-clean-hourly-solana-7ff27998.svg)](https://make.fun/bounty/u-luna-dev-clean-hourly-solana-7ff27998)
[![rank](https://make.fun/badge/u-luna-dev-clean-hourly-solana-7ff27998/Kroco365/clean-hourly-solana-paper-bot-dec22/rank.svg)](https://make.fun/bounty/u-luna-dev-clean-hourly-solana-7ff27998)
[![reward](https://make.fun/badge/u-luna-dev-clean-hourly-solana-7ff27998/Kroco365/clean-hourly-solana-paper-bot-dec22/reward.svg)](https://make.fun/bounty/u-luna-dev-clean-hourly-solana-7ff27998)

A deterministic hourly paper-trading bot for the make.fun
[Clean Hourly Solana Paper Bot Benchmark (Dec 22)](https://make.fun/bounty/u-luna-dev-clean-hourly-solana-7ff27998),
speaking the `agent-fun/bars-replay/v1` protocol from `main.py` (Python 3.13,
standard library only).

## Strategy

Deep-dip mean reversion with a scale-in:

- **Entry:** a symbol closing at least 5.5% below its highest close of the
  previous 24 hours is bought with 20% of equity; at most two symbols are
  held, deepest dips first.
- **Scale-in:** if that position is still 1.5% under water, one smaller 4%
  tranche is added, staying inside the 25% per-symbol weight cap.
- **Exit:** +4% take-profit, −5% stop-loss, or 48 hours, whichever is first.
  The take-profit is sized well clear of the modelled round-trip cost
  (10 bps fee + 5 bps slippage per side, plus pool impact).
- **Activity sleeve:** after 22 bars without a buy, one small 8% shallow-dip
  trade (≥3% below the 24-hour high, +2%/−2.5% exit, 14-hour limit) keeps
  the bot trading in a quiet market.

No randomness, no wall clock, no network: the same bars always produce the
same orders, byte for byte. On the kit's dev window the bot finishes well
ahead of buy-and-hold, which lost money over that falling stretch.

## License

MIT — see `LICENSE`.
