"""
NIGHT Token Trading Bot
Monitors $NIGHT price on BSC and auto-executes buys/sells via PancakeSwap V2.
"""

import os
import sys
import time
import logging
from decimal import Decimal
from datetime import datetime

import requests
from dotenv import load_dotenv
from web3 import Web3
from web3.middleware import geth_poa_middleware
from web3.exceptions import ContractLogicError, TransactionNotFound
from rich.console import Console
from rich.table import Table
from rich.live import Live
from rich.progress import Progress, SpinnerColumn, TextColumn
from rich.prompt import Prompt, FloatPrompt
from rich.panel import Panel
from rich.text import Text
from rich.align import Align

load_dotenv()

# ─── Logging ────────────────────────────────────────────────────────────────
logging.basicConfig(
    filename="trades.log",
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
)
logger = logging.getLogger(__name__)

# ─── Constants ───────────────────────────────────────────────────────────────
BSC_RPC          = os.getenv("BSC_RPC", "https://bsc-dataseed.binance.org/")
NIGHT_CONTRACT   = Web3.to_checksum_address("0xfe930c2d63aed9b82fc4dbc801920dd2c1a3224f")
WBNB_CONTRACT    = Web3.to_checksum_address("0xbb4CdB9CBd36B01bD1cBaEBF2De08d9173bc095c")
PANCAKE_ROUTER   = Web3.to_checksum_address("0x10ED43C718714eb63d5aA57B78B54704E256024E")
COINGECKO_ID     = "midnight"
MIN_VOLUME_USD   = int(os.getenv("MIN_VOLUME_USD", 100_000))
POLL_INTERVAL    = int(os.getenv("POLL_INTERVAL", 30))        # seconds
GAS_LIMIT        = int(os.getenv("GAS_LIMIT", 300_000))
GAS_PRICE_GWEI   = int(os.getenv("GAS_PRICE_GWEI", 5))

ROUTER_ABI = [
    {
        "inputs": [
            {"name": "amountOutMin", "type": "uint256"},
            {"name": "path",         "type": "address[]"},
            {"name": "to",           "type": "address"},
            {"name": "deadline",     "type": "uint256"},
        ],
        "name": "swapExactETHForTokens",
        "outputs": [{"name": "amounts", "type": "uint256[]"}],
        "stateMutability": "payable",
        "type": "function",
    },
    {
        "inputs": [
            {"name": "amountIn",     "type": "uint256"},
            {"name": "amountOutMin", "type": "uint256"},
            {"name": "path",         "type": "address[]"},
            {"name": "to",           "type": "address"},
            {"name": "deadline",     "type": "uint256"},
        ],
        "name": "swapExactTokensForETH",
        "outputs": [{"name": "amounts", "type": "uint256[]"}],
        "stateMutability": "nonpayable",
        "type": "function",
    },
    {
        "inputs": [
            {"name": "amountIn", "type": "uint256"},
            {"name": "path",     "type": "address[]"},
        ],
        "name": "getAmountsOut",
        "outputs": [{"name": "amounts", "type": "uint256[]"}],
        "stateMutability": "view",
        "type": "function",
    },
]

ERC20_ABI = [
    {
        "constant": True,
        "inputs":  [{"name": "_owner",   "type": "address"}],
        "outputs": [{"name": "balance",  "type": "uint256"}],
        "name": "balanceOf",
        "type": "function",
    },
    {
        "constant": False,
        "inputs":  [{"name": "_spender", "type": "address"}, {"name": "_value", "type": "uint256"}],
        "outputs": [{"name": "",         "type": "bool"}],
        "name": "approve",
        "type": "function",
    },
    {
        "constant": True,
        "inputs":  [{"name": "_owner", "type": "address"}, {"name": "_spender", "type": "address"}],
        "outputs": [{"name": "",       "type": "uint256"}],
        "name": "allowance",
        "type": "function",
    },
]

console = Console()


# ─── Web3 setup ──────────────────────────────────────────────────────────────

def build_web3() -> Web3:
    w3 = Web3(Web3.HTTPProvider(BSC_RPC, request_kwargs={"timeout": 20}))
    w3.middleware_onion.inject(geth_poa_middleware, layer=0)
    if not w3.is_connected():
        console.print("[bold red]ERROR:[/] Cannot connect to BSC RPC. Check your connection.")
        sys.exit(1)
    return w3


# ─── Price feed ──────────────────────────────────────────────────────────────

def get_price_and_volume() -> tuple[float | None, float | None]:
    """Fetch $NIGHT USD price and 24h volume from CoinGecko."""
    url = f"https://api.coingecko.com/api/v3/coins/{COINGECKO_ID}"
    try:
        resp = requests.get(url, timeout=10)
        resp.raise_for_status()
        data = resp.json()
        price  = data["market_data"]["current_price"]["usd"]
        volume = data["market_data"]["total_volume"]["usd"]
        return float(price), float(volume)
    except (requests.RequestException, KeyError) as exc:
        logger.warning("Price fetch failed: %s", exc)
        return None, None


# ─── Balances ────────────────────────────────────────────────────────────────

def get_balances(w3: Web3, night_token, account: str) -> tuple[Decimal, Decimal]:
    bnb_wei   = w3.eth.get_balance(account)
    night_wei = night_token.functions.balanceOf(account).call()
    return (
        Decimal(str(w3.from_wei(bnb_wei,   "ether"))),
        Decimal(str(w3.from_wei(night_wei, "ether"))),
    )


# ─── Token approval ──────────────────────────────────────────────────────────

def ensure_allowance(w3: Web3, night_token, account: str, private_key: str, amount_wei: int) -> bool:
    """Approve the PancakeSwap router to spend NIGHT tokens if needed."""
    allowance = night_token.functions.allowance(account, PANCAKE_ROUTER).call()
    if allowance >= amount_wei:
        return True

    console.print("[yellow]Approving NIGHT spend...[/]")
    try:
        tx = night_token.functions.approve(PANCAKE_ROUTER, 2**256 - 1).build_transaction({
            "from":     account,
            "gas":      100_000,
            "gasPrice": w3.to_wei(GAS_PRICE_GWEI, "gwei"),
            "nonce":    w3.eth.get_transaction_count(account),
        })
        signed = w3.eth.account.sign_transaction(tx, private_key)
        tx_hash = w3.eth.send_raw_transaction(signed.raw_transaction)
        receipt = w3.eth.wait_for_transaction_receipt(tx_hash, timeout=120)
        if receipt.status == 1:
            console.print(f"[green]Approval confirmed: {tx_hash.hex()}[/]")
            logger.info("Approval confirmed: %s", tx_hash.hex())
            return True
        else:
            console.print("[red]Approval transaction failed.[/]")
            logger.error("Approval failed for tx: %s", tx_hash.hex())
            return False
    except Exception as exc:
        console.print(f"[red]Approval error: {exc}[/]")
        logger.exception("Approval error")
        return False


# ─── Trade execution ─────────────────────────────────────────────────────────

def buy_night(w3: Web3, router, account: str, private_key: str,
              amount_bnb: float, slippage: float) -> bool:
    path = [WBNB_CONTRACT, NIGHT_CONTRACT]
    amount_in_wei = w3.to_wei(amount_bnb, "ether")
    try:
        amounts_out  = router.functions.getAmountsOut(amount_in_wei, path).call()
        amount_out_min = int(amounts_out[-1] * (1 - slippage / 100))
        tx = router.functions.swapExactETHForTokens(
            amount_out_min, path, account, int(time.time()) + 600
        ).build_transaction({
            "from":     account,
            "value":    amount_in_wei,
            "gas":      GAS_LIMIT,
            "gasPrice": w3.to_wei(GAS_PRICE_GWEI, "gwei"),
            "nonce":    w3.eth.get_transaction_count(account),
        })
        signed  = w3.eth.account.sign_transaction(tx, private_key)
        tx_hash = w3.eth.send_raw_transaction(signed.raw_transaction)
        receipt = w3.eth.wait_for_transaction_receipt(tx_hash, timeout=120)
        if receipt.status == 1:
            console.print(f"[bold green]✓ Buy confirmed! Hash: {tx_hash.hex()}[/]")
            logger.info("BUY confirmed | hash=%s | bnb=%.4f | slippage=%.1f%%",
                        tx_hash.hex(), amount_bnb, slippage)
            print("\a")
            return True
        else:
            console.print("[red]Buy transaction reverted.[/]")
            logger.error("BUY reverted | hash=%s", tx_hash.hex())
            return False
    except ContractLogicError as exc:
        console.print(f"[red]Buy contract error: {exc}[/]")
        logger.exception("Buy ContractLogicError")
    except Exception as exc:
        console.print(f"[red]Buy error: {exc}[/]")
        logger.exception("Buy exception")
    return False


def sell_night(w3: Web3, router, night_token, account: str, private_key: str,
               amount_night: float, slippage: float) -> bool:
    path = [NIGHT_CONTRACT, WBNB_CONTRACT]
    amount_in_wei = w3.to_wei(amount_night, "ether")

    if not ensure_allowance(w3, night_token, account, private_key, amount_in_wei):
        console.print("[red]Cannot sell: token approval failed.[/]")
        return False

    try:
        amounts_out    = router.functions.getAmountsOut(amount_in_wei, path).call()
        amount_out_min = int(amounts_out[-1] * (1 - slippage / 100))
        tx = router.functions.swapExactTokensForETH(
            amount_in_wei, amount_out_min, path, account, int(time.time()) + 600
        ).build_transaction({
            "from":     account,
            "gas":      GAS_LIMIT,
            "gasPrice": w3.to_wei(GAS_PRICE_GWEI, "gwei"),
            "nonce":    w3.eth.get_transaction_count(account),
        })
        signed  = w3.eth.account.sign_transaction(tx, private_key)
        tx_hash = w3.eth.send_raw_transaction(signed.raw_transaction)
        receipt = w3.eth.wait_for_transaction_receipt(tx_hash, timeout=120)
        if receipt.status == 1:
            console.print(f"[bold red]✓ Sell confirmed! Hash: {tx_hash.hex()}[/]")
            logger.info("SELL confirmed | hash=%s | night=%.4f | slippage=%.1f%%",
                        tx_hash.hex(), amount_night, slippage)
            print("\a")
            return True
        else:
            console.print("[red]Sell transaction reverted.[/]")
            logger.error("SELL reverted | hash=%s", tx_hash.hex())
            return False
    except ContractLogicError as exc:
        console.print(f"[red]Sell contract error: {exc}[/]")
        logger.exception("Sell ContractLogicError")
    except Exception as exc:
        console.print(f"[red]Sell error: {exc}[/]")
        logger.exception("Sell exception")
    return False


# ─── Dashboard ───────────────────────────────────────────────────────────────

def build_table(price: float, volume: float, bnb_bal: Decimal, night_bal: Decimal,
                buy_threshold: float, sell_threshold: float) -> Table:
    table = Table(
        title=f"$NIGHT  |  Price: [bold cyan]${price:.6f}[/]  |  "
              f"24h Volume: [bold cyan]${volume:,.0f}[/]  |  "
              f"{datetime.now().strftime('%H:%M:%S')}",
        show_header=True,
        header_style="bold magenta",
    )
    table.add_column("Metric", style="dim", width=20)
    table.add_column("Value",  justify="right")

    table.add_row("Buy Threshold",  f"[green]${buy_threshold:.6f}[/]")
    table.add_row(
        "Sell Threshold",
        f"[red]${sell_threshold:.6f}[/]" if sell_threshold > 0 else "[dim]Disabled[/]",
    )
    table.add_row("BNB Balance",    f"{bnb_bal:.6f} BNB")
    table.add_row("NIGHT Balance",  f"{night_bal:.4f} NIGHT")
    table.add_row("Min Volume",     f"${MIN_VOLUME_USD:,}")
    return table


# ─── Main ────────────────────────────────────────────────────────────────────

def main() -> None:
    # ── Splash header ─────────────────────────────────────────────────────────
    title = Text()
    title.append("🌙  ", style="bold white")
    title.append("N", style="bold magenta")
    title.append("I", style="bold cyan")
    title.append("G", style="bold blue")
    title.append("H", style="bold magenta")
    title.append("T", style="bold cyan")
    title.append("  B", style="bold white")
    title.append("O", style="bold yellow")
    title.append("T", style="bold green")
    title.append("  🌙", style="bold white")

    subtitle = Text("PancakeSwap V2  ·  BSC  ·  CoinGecko", style="dim white", justify="center")

    byline = Text(justify="center")
    byline.append("built by ", style="dim white")
    byline.append(".87🌵", style="bold green")
    byline.append("   ·   ", style="dim white")
    byline.append("follow ", style="dim white")
    byline.append("@ofalamin", style="bold cyan")
    byline.append(" on my ", style="dim white")
    byline.append("𝕏", style="bold white")

    header_content = Align.center(title) + "\n" + Align.center(subtitle) + "\n" + Align.center(byline)

    console.print(Panel(
        f"[bold magenta]🌙  [/][bold magenta]N[/][bold cyan]I[/][bold blue]G[/][bold magenta]H[/][bold cyan]T[/]"
        f"[bold white]  B[/][bold yellow]O[/][bold green]T[/][bold white]  🌙[/]\n\n"
        f"[dim]PancakeSwap V2  ·  BSC  ·  CoinGecko[/]\n\n"
        f"[dim white]built by [/][bold green].87🌵[/]   [dim white]·   follow [/][bold cyan]@ofalamin[/][dim white] on my [/][bold white]𝕏[/]",
        border_style="magenta",
        padding=(1, 6),
        expand=False,
    ))

    # Load private key from env or prompt
    private_key = os.getenv("PRIVATE_KEY") or Prompt.ask(
        "Enter your BSC private key", password=True
    )
    if not private_key:
        console.print("[red]No private key provided. Exiting.[/]")
        sys.exit(1)

    w3 = build_web3()
    try:
        account = w3.eth.account.from_key(private_key).address
    except Exception:
        console.print("[red]Invalid private key. Exiting.[/]")
        sys.exit(1)

    console.print(f"[dim]Wallet:[/] [bold]{account}[/]")

    router      = w3.eth.contract(address=PANCAKE_ROUTER, abi=ROUTER_ABI)
    night_token = w3.eth.contract(address=NIGHT_CONTRACT, abi=ERC20_ABI)

    buy_threshold      = FloatPrompt.ask("Buy threshold (USD price)")
    sell_threshold     = FloatPrompt.ask("Sell threshold (USD price; 0 = disabled)", default=0.0)
    amount_bnb_to_buy  = FloatPrompt.ask("BNB amount to buy with")
    amount_night_to_sell = FloatPrompt.ask("NIGHT amount to sell")
    slippage           = FloatPrompt.ask("Slippage tolerance (%)", default=1.0)

    console.print(f"\n[bold]Monitoring every {POLL_INTERVAL}s. Press Ctrl+C to quit.[/]\n")

    error_streak = 0

    while True:
        price, volume = get_price_and_volume()
        if price is None:
            error_streak += 1
            wait = min(10 * error_streak, 120)
            console.print(f"[yellow]API error (attempt {error_streak}), retrying in {wait}s...[/]")
            time.sleep(wait)
            continue

        error_streak = 0

        try:
            bnb_bal, night_bal = get_balances(w3, night_token, account)
        except Exception as exc:
            console.print(f"[yellow]Balance fetch error: {exc}[/]")
            time.sleep(POLL_INTERVAL)
            continue

        console.print(build_table(price, volume, bnb_bal, night_bal, buy_threshold, sell_threshold))

        # ── Buy logic ──────────────────────────────────────────────────────
        if price < buy_threshold:
            if volume < MIN_VOLUME_USD:
                console.print(f"[yellow]Price below threshold but volume too low "
                              f"(${volume:,.0f} < ${MIN_VOLUME_USD:,}). Skipping.[/]")
            elif float(bnb_bal) < amount_bnb_to_buy:
                console.print(f"[yellow]Insufficient BNB balance "
                              f"({bnb_bal:.4f} < {amount_bnb_to_buy}). Skipping.[/]")
            else:
                confirm = Prompt.ask(
                    f"[bold green]Price ${price:.6f} < threshold ${buy_threshold:.6f}! Buy?[/] (y/n)",
                    default="y",
                )
                if confirm.lower() == "y":
                    buy_night(w3, router, account, private_key, amount_bnb_to_buy, slippage)

        # ── Sell logic ─────────────────────────────────────────────────────
        if sell_threshold > 0 and price > sell_threshold:
            if float(night_bal) < amount_night_to_sell:
                console.print(f"[yellow]Insufficient NIGHT balance "
                              f"({night_bal:.4f} < {amount_night_to_sell}). Skipping.[/]")
            else:
                confirm = Prompt.ask(
                    f"[bold red]Price ${price:.6f} > threshold ${sell_threshold:.6f}! Sell?[/] (y/n)",
                    default="y",
                )
                if confirm.lower() == "y":
                    sell_night(w3, router, night_token, account, private_key, amount_night_to_sell, slippage)

        time.sleep(POLL_INTERVAL)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        console.print("\n[bold blue]Shutting down gracefully. Goodbye.[/]")
        sys.exit(0)
