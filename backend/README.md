# Django backend

The local database is SQLite at `backend\db.sqlite3`. Apply migrations and
start Django from CMD:

```cmd
cd backend
call env--\Scripts\activate.bat
```

Set Razorpay credentials in the same CMD window before starting Django:

```cmd
set "RAZORPAY_KEY_ID=your_test_key_id"
set "RAZORPAY_KEY_SECRET=your_test_key_secret"
set "RAZORPAY_WEBHOOK_SECRET=your_test_webhook_secret"
```

Then migrate and run Django:

```cmd
python manage.py migrate
python manage.py runserver 127.0.0.1:8000
```

The key secret is only used by Django. The public key ID is returned to the
frontend for Razorpay Standard Checkout. Never put the key secret or webhook
secret in frontend code or commit them.

Configure Razorpay webhooks to call
`https://<your-public-host>/api/webhooks/razorpay/` and subscribe to
`payment.captured` and `payment.failed`. A local `localhost` URL is not
reachable by Razorpay; end-to-end webhook testing requires a publicly reachable
HTTPS development or staging URL.

Subscription routes include:

- `POST /api/subscriptions/plans/` and `GET /api/creators/<id>/plan/`
- `POST /api/subscriptions/checkout/` and `POST /api/payments/verify/`
- `GET /api/subscriptions/me/`
- `POST /api/subscriptions/<id>/cancel/` and `POST /api/subscriptions/<id>/renew/`
- `GET /api/creators/<id>/subscribers/`
- `POST /api/webhooks/razorpay/`

Run the backend tests from this directory with:

```cmd
python manage.py test accounts follows notifications posts subscriptions
```
