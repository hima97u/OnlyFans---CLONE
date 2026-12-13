import base64
import hashlib
import hmac
import json
import re
from decimal import Decimal
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from django.conf import settings


RAZORPAY_API_URL = 'https://api.razorpay.com/v1'


class PaymentProviderError(Exception):
    pass


def _credentials():
    key_id = settings.RAZORPAY_KEY_ID
    key_secret = settings.RAZORPAY_KEY_SECRET
    if not key_id or not key_secret:
        raise PaymentProviderError('Razorpay credentials are not configured.')
    return key_id, key_secret


def _razorpay_request(method, path, payload=None):
    key_id, key_secret = _credentials()
    auth = base64.b64encode(f'{key_id}:{key_secret}'.encode()).decode()
    data = json.dumps(payload).encode() if payload is not None else None
    request = Request(
        f'{RAZORPAY_API_URL}{path}',
        data=data,
        headers={
            'Authorization': f'Basic {auth}',
            'Accept': 'application/json',
            'Content-Type': 'application/json',
        },
        method=method,
    )
    try:
        with urlopen(request, timeout=15) as response:
            result = json.loads(response.read().decode())
    except (HTTPError, URLError, TimeoutError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise PaymentProviderError('Razorpay request failed.') from exc
    if not isinstance(result, dict):
        raise PaymentProviderError('Razorpay returned an invalid response.')
    return result


def create_order(payment, receipt):
    amount_paise = int(payment.amount * Decimal('100'))
    result = _razorpay_request(
        'POST',
        '/orders',
        {
            'amount': amount_paise,
            'currency': payment.currency,
            'receipt': receipt,
            'notes': {'payment_record_id': str(payment.pk)},
        },
    )
    order_id = result.get('id')
    if (
        not isinstance(order_id, str)
        or not re.fullmatch(r'[A-Za-z0-9_]{1,100}', order_id)
        or result.get('amount') != amount_paise
        or result.get('currency') != payment.currency
    ):
        raise PaymentProviderError('Razorpay returned an invalid order response.')
    return result


def fetch_payment(payment_id):
    if not isinstance(payment_id, str) or not re.fullmatch(r'[A-Za-z0-9_]{1,100}', payment_id):
        raise PaymentProviderError('A Razorpay payment ID is required.')
    return _razorpay_request('GET', f'/payments/{payment_id}')


def capture_payment(payment_id, amount_paise, currency):
    if not isinstance(payment_id, str) or not re.fullmatch(r'[A-Za-z0-9_]{1,100}', payment_id):
        raise PaymentProviderError('A Razorpay payment ID is required.')
    return _razorpay_request(
        'POST',
        f'/payments/{payment_id}/capture',
        {'amount': amount_paise, 'currency': currency},
    )


def verify_checkout_signature(order_id, payment_id, signature):
    _, key_secret = _credentials()
    message = f'{order_id}|{payment_id}'.encode()
    expected = hmac.new(key_secret.encode(), message, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, signature)


def verify_webhook_signature(body, signature):
    secret = settings.RAZORPAY_WEBHOOK_SECRET
    if not secret or not signature:
        return False
    expected = hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, signature)
