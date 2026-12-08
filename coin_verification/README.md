# coin_verification

`review_coins.py` compares a draft sector classification (302 coins, drafted
with an LLM) against CoinGecko's live category data and writes a comparison
file. Inputs, outputs and the API cache are not committed (they contain
CoinGecko content). The resulting classification is in
`sql/view_coin_asset_metadata.sql`.