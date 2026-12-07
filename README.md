# My Store

## Run it
1. Install Python 3.9 or newer.
2. In this folder:

       pip install -r requirements.txt
       python app.py

3. The **first run prints the admin password** in the terminal. Save it.
4. Open:
   - Customer shop: http://127.0.0.1:5000/
   - Admin panel:   http://127.0.0.1:5000/admin/login  (username `admin`)

Both can be open in the same browser to watch orders arrive.

## Try it
Admin: add a product. Customer: register, add it to the cart, press Buy now.
The admin dashboard refreshes within a few seconds and stock goes down.

## Data
Everything is in `data/shop.db`. Back up the `data` folder. If you lose the
admin password, delete the `admins` row (or the whole database, which erases
all data) and restart.

## Tests
    python test_app.py

## Before putting it on the internet
This runs on your own computer only. For public use you need a production
server (e.g. gunicorn or waitress), HTTPS, the SESSION_COOKIE_SECURE setting,
login rate limiting, and a payment gateway. "Buy now" records the order but
takes no payment.

Currency symbol and the low-stock level are at the top of `app.py`.
