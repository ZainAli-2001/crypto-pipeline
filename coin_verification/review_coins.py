import os
import json
import time
import requests
import pandas as pd
from pathlib import Path

# ==========================================
# 1. CONFIGURATION
# ==========================================
INPUT_CSV = "crypto_sector_classification_302.csv"
CACHE_DIR = "cg_cache"
OUTPUT_CSV = "coingecko_cross_verification.csv"
OUTPUT_XLSX = "coingecko_cross_verification.xlsx"

def load_dotenv_file(env_path: Path) -> None:
    if not env_path.exists():
        return
    for raw_line in env_path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        if line.startswith("export "):
            line = line[7:].strip()
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        if key:
            os.environ.setdefault(key, value)


# Root folder (.env is one level above coin_verification/)
ROOT_DIR = Path(__file__).resolve().parents[1]
load_dotenv_file(ROOT_DIR / ".env")

API_KEY = os.getenv("COINGECKO_API_KEY", "").strip()

BASE_URL = "https://api.coingecko.com/api/v3/coins/{coin_id}"
HEADERS = {
    "accept": "application/json",
    "x-cg-demo-api-key": API_KEY,
}

# Pause between requests to stay friendly with free Demo rate limits
REQUEST_SLEEP_SEC = 2.2
MAX_RETRIES = 4


def fetch_coin_metadata(coin_id: str) -> tuple[dict | None, str]:
    """Fetch /coins/{id} from CoinGecko Demo API with local JSON caching & retry."""
    os.makedirs(CACHE_DIR, exist_ok=True)
    cache_path = os.path.join(CACHE_DIR, f"{coin_id}.json")

    if os.path.exists(cache_path):
        with open(cache_path, "r", encoding="utf-8") as f:
            return json.load(f), "Cached (CoinGecko API)"

    params = {
        "localization": "false",
        "tickers": "false",
        "market_data": "false",
        "sparkline": "false",
    }

    url = BASE_URL.format(coin_id=coin_id)
    backoff = REQUEST_SLEEP_SEC

    for attempt in range(1, MAX_RETRIES + 1):
        try:
            resp = requests.get(url, headers=HEADERS, params=params, timeout=20)

            if resp.status_code == 200:
                data = resp.json()
                with open(cache_path, "w", encoding="utf-8") as f:
                    json.dump(data, f, ensure_ascii=False, indent=2)
                return data, "Verified (Live CoinGecko API)"

            if resp.status_code == 429:
                retry_after = int(resp.headers.get("Retry-After", 60))
                print(f"[429 Rate Limit] {coin_id} -> sleeping {retry_after}s (attempt {attempt}/{MAX_RETRIES})")
                time.sleep(retry_after)
                continue

            if resp.status_code == 404:
                return None, "Not Found (404 on CoinGecko)"

            if resp.status_code in (401, 403):
                return None, f"Auth Error ({resp.status_code}) - Check CG_DEMO_API_KEY"

            print(f"[{resp.status_code}] {coin_id} -> retrying in {backoff:.1f}s")
            time.sleep(backoff)
            backoff *= 2

        except requests.RequestException as exc:
            print(f"[Network Error] {coin_id}: {exc} -> retrying in {backoff:.1f}s")
            time.sleep(backoff)
            backoff *= 2

    return None, f"Failed after {MAX_RETRIES} retries"


def summarize_ecosystem(data: dict) -> str:
    """Derive a clean ecosystem summary from CoinGecko's platforms & asset_platform_id."""
    platforms = data.get("platforms") or {}
    active_platforms = [k for k, v in platforms.items() if k and (v not in (None, ""))]

    if len(active_platforms) > 1:
        return f"Multi-chain ({', '.join(active_platforms[:4])}{'...' if len(active_platforms) > 4 else ''})"
    if len(active_platforms) == 1:
        return active_platforms[0]

    asset_plat = data.get("asset_platform_id")
    if asset_plat:
        return str(asset_plat)

    return "Native / Standalone"


def flag_category_overlap(csv_primary: str, csv_secondary: str, live_cats: list[str]) -> tuple[str, str]:
    """Compare your analytical categories against CoinGecko's live categories list."""
    if not live_cats:
        return "No Live Categories", "CoinGecko returned empty categories list"

    live_lower = " | ".join(c.lower() for c in live_cats)
    checks = {
        "Stablecoins": ["stablecoin", "usd stablecoin", "eur stablecoin", "jpy stablecoin"],
        "RWA": ["real world assets", "rwa", "tokenized treasuries", "tokenized money market", "tokenized assets"],
        "Tokenized Stocks & Commodities": ["tokenized stock", "tokenized etf", "tokenized gold", "tokenized silver", "tokenized commodities"],
        "AI": ["artificial intelligence", "ai agents", "ai framework"],
        "DePIN": ["depin", "storage", "distributed computing"],
        "Layer 1": ["layer 1", "smart contract platform", "proof of work"],
        "Layer 2": ["layer 2", "rollup"],
        "DeFi": ["decentralized finance", "defi", "lending", "dex", "derivatives", "liquid staking"],
        "Oracles & Data": ["oracle", "oracles", "data availability", "analytics", "indexing"],
        "Privacy": ["privacy", "zero knowledge"],
        "Meme Coins": ["meme"],
        "Gaming & Metaverse": ["gaming", "metaverse", "nft", "gamefi"],
        "Exchange & Wallet Tokens": ["exchange", "wallet"],
    }

    p_keywords = checks.get(csv_primary, [])
    primary_match = any(k in live_lower for k in p_keywords)

    s_keywords = checks.get(str(csv_secondary), [])
    secondary_match = bool(s_keywords) and any(k in live_lower for k in s_keywords)

    if primary_match and (not s_keywords or secondary_match):
        return "Aligned", "Primary (and secondary if set) matches live CoinGecko categories"
    if primary_match:
        return "Partial Match (Check Secondary)", "Primary matches live CoinGecko categories; review Secondary Category"
    return "Review Needed", "Primary keyword not directly found in live CoinGecko categories"


def main():
    if not API_KEY:
        raise ValueError("COINGECKO_API_KEY is not set in your environment.")

    df = pd.read_csv(INPUT_CSV)
    total = len(df)
    print(f"Loaded {total} rows from {INPUT_CSV}. Starting verification...")

    rows = []
    for idx, r in df.iterrows():
        cid = str(r["CoinGecko ID"]).strip()
        data, status = fetch_coin_metadata(cid)

        if data is not None:
            live_cats = data.get("categories") or []
            live_name = data.get("name") or ""
            live_symbol = (data.get("symbol") or "").lower()
            live_eco = summarize_ecosystem(data)
            homepage = ((data.get("links") or {}).get("homepage") or [""])[0] or ""
            en_desc = ((data.get("description") or {}).get("en") or "").strip()
            first_sentence = en_desc.split(".")[0].strip() if en_desc else ""

            name_match = (live_name.strip().lower() == str(r["Original Coin Name"]).strip().lower())
            symbol_match = (live_symbol == str(r["Symbol"]).strip().lower())
            match_status, match_note = flag_category_overlap(
                r.get("Primary Category", ""),
                r.get("Secondary Category", ""),
                live_cats,
            )
        else:
            live_cats = []
            live_name = ""
            live_symbol = ""
            live_eco = ""
            homepage = ""
            first_sentence = ""
            name_match = False
            symbol_match = False
            match_status = "Unverified"
            match_note = status

        rows.append({
            "Row ID": r.get("Row ID", idx + 1),
            "CoinGecko ID": cid,
            "Original Coin Name": r["Original Coin Name"],
            "Live CG Name": live_name,
            "Name Exact Match": name_match,
            "CSV Symbol": r["Symbol"],
            "Live CG Symbol": live_symbol,
            "Symbol Match": symbol_match,
            "CSV Primary Category": r.get("Primary Category", ""),
            "CSV Secondary Category": r.get("Secondary Category", ""),
            "Alignment Status": match_status,
            "Alignment Note": match_note,
            "CSV CoinGecko Category": r.get("CoinGecko Category", ""),
            "Live CG Categories": ", ".join(live_cats),
            "CSV Blockchain Ecosystem": r.get("Blockchain Ecosystem", ""),
            "Live CG Ecosystem": live_eco,
            "Live CG Homepage": homepage,
            "Live CG Summary": first_sentence,
            "API Verification Status": status,
        })

        if (idx + 1) % 25 == 0 or (idx + 1) == total:
            print(f"Processed {idx + 1}/{total} coins...")

        if status == "Verified (Live CoinGecko API)":
            time.sleep(REQUEST_SLEEP_SEC)

    out_df = pd.DataFrame(rows)
    out_df.to_csv(OUTPUT_CSV, index=False)

    with pd.ExcelWriter(OUTPUT_XLSX, engine="openpyxl") as writer:
        out_df.to_excel(writer, sheet_name="Cross_Verification", index=False)
        summary = (
            out_df.groupby(["Alignment Status", "API Verification Status"], as_index=False)
            .size()
            .rename(columns={"size": "Coin_Count"})
        )
        summary.to_excel(writer, sheet_name="Audit_Summary", index=False)
        reviews = out_df[out_df["Alignment Status"] != "Aligned"]
        reviews.to_excel(writer, sheet_name="Needs_Review", index=False)

    print(f"\nDone! Saved:\n - {OUTPUT_CSV}\n - {OUTPUT_XLSX}\n - Raw JSON cache in ./{CACHE_DIR}/")


if __name__ == "__main__":
    main()