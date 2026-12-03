# Step 1: free data check

Checks that the two free data sources in the build plan work, before any real code is written.
Read-only: it places no orders.

## Accounts to create (both free)

1. **Alpaca**: sign up at alpaca.markets and use the **Paper Trading** account (no money, no funding).
   In the paper dashboard, generate an API key. You get a Key ID and a Secret Key (the secret is shown once).
2. **ThetaData**: create a free account at thetadata.net. The free tier needs no card.
   Download the **Theta Terminal** from their site and start it with your ThetaData login.
   (It is a Java program, so Java may need installing first; their download page says which version.)

## Keys, safely

Never paste keys into chat. Create a file named `.env` in this folder on your computer:

```
ALPACA_KEY_ID=your key id
ALPACA_SECRET_KEY=your secret key
```

ThetaData needs no key in this folder: the Theta Terminal handles your login locally.

## Run

```
python data_check.py alpaca
python data_check.py theta      # with the Theta Terminal running
```

Each line prints PASS or FAIL. Raw responses are saved in `output/` for comparison.
