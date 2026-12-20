import requests

url = "https://api.kraken.com/0/public/OHLC"

params = {
    "pair": "XBTUSD",
    "interval": 60
}

response = requests.get(url, params=params, timeout=15)
response.raise_for_status()

data = response.json()

if data["error"]:
    print(data["error"])
else:
    result = data["result"]

    for key in result:
        if key != "last":
            candles = result[key]
            price = float(candles[-1][4])

            print(f"Bitcoin: {price:,.2f} USD")