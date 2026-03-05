# 🌙 NIGHT Token Trading Bot


This project extends the Midnight Network with additional developer tooling.

A terminal-based price monitor and auto-trader for the **$NIGHT** token on **BNB Smart Chain**, using **PancakeSwap V2** for execution and **CoinGecko** as the price feed. Built with Python, Web3.py, and Rich.

> ⚠️ **Use at your own risk.** This bot interacts with real funds on a live blockchain. Always test with small amounts first. Nothing here is financial advice.

---

## Features

- 📈 Live price + 24h volume polling via CoinGecko
- 🟢 **Auto-buy** when price drops below your threshold
- 🔴 **Auto-sell** when price rises above your threshold
- 🔐 Token approval handled automatically before sells
- 🛡️ Volume safety filter — skips buys on low-liquidity markets
- ⚙️ All settings configurable via `.env` or prompted at runtime
- 📋 Structured trade logging to `trades.log`
- 💅 Rich terminal UI with live dashboard table

---

## Requirements

- Python 3.11+
- A BSC wallet with BNB for gas and trades
- Internet access to the BSC RPC and CoinGecko API

---

## Installation

```bash
git clone https://github.com/YOUR_USERNAME/night-bot.git
cd night-bot

python -m venv .venv
source .venv/bin/activate       # Windows: .venv\Scripts\activate

pip install -r requirements.txt

cp .env.example .env
# Edit .env with your settings (see Configuration below)
```

---

## Configuration

All settings live in `.env`. Copy `.env.example` and fill in your values:

| Variable         | Default                                | Description                                              |
|------------------|----------------------------------------|----------------------------------------------------------|
| `BSC_RPC`        | `https://bsc-dataseed.binance.org/`    | BSC JSON-RPC endpoint. Use a private node for reliability.|
| `PRIVATE_KEY`    | *(prompted at runtime)*                | Your wallet private key. Keep this secret.               |
| `MIN_VOLUME_USD` | `100000`                               | Minimum 24h volume (USD) required before a buy is placed.|
| `POLL_INTERVAL`  | `30`                                   | Seconds between each price check.                        |
| `GAS_LIMIT`      | `300000`                               | Gas limit per swap transaction.                          |
| `GAS_PRICE_GWEI` | `5`                                    | Gas price in Gwei.                                       |

> If `PRIVATE_KEY` is left blank in `.env`, the bot will prompt you to enter it securely at startup.

---

## Usage

```bash
python night_bot.py
```

On launch you will be prompted for:

1. **Buy threshold** — price (USD) below which to trigger a buy
2. **Sell threshold** — price (USD) above which to trigger a sell (`0` to disable)
3. **BNB amount to buy with**
4. **NIGHT amount to sell**
5. **Slippage tolerance** (default: 1%)

Once running, the bot prints a live dashboard and asks for confirmation before each trade.

---

## How It Works

```
Poll CoinGecko every N seconds
    │
    ├─ price < buy_threshold AND volume ≥ MIN_VOLUME_USD AND BNB balance sufficient
    │       └─ Prompt → swapExactETHForTokens on PancakeSwap V2
    │
    └─ price > sell_threshold AND NIGHT balance sufficient
            └─ Ensure token allowance → swapExactTokensForETH on PancakeSwap V2
```

All executed trades are appended to `trades.log` with timestamps and transaction hashes.

---

## Security Notes

- **Never commit your `.env` file or private key.** `.gitignore` is pre-configured to exclude it.
- Consider using a dedicated hot wallet with only the funds you intend to trade — never your main wallet.
- For production use, replace the public BSC RPC with a private node (e.g. [QuickNode](https://www.quicknode.com/), [Alchemy](https://www.alchemy.com/)) to avoid rate limits.

---

## Project Structure

```
night-bot/
├── night_bot.py        # Main bot
├── requirements.txt    # Python dependencies
├── .env.example        # Environment variable template
├── .gitignore
└── README.md
```

---

## Disclaimer

This software is provided as-is for educational purposes. The authors are not responsible for any financial losses incurred through its use. Crypto trading carries significant risk. Always do your own research.
