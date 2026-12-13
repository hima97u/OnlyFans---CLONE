import { useEffect, useState } from 'react'
import { postRequest } from './feedApi'

let razorpayScriptPromise

function loadRazorpay() {
  if (window.Razorpay) return Promise.resolve()
  if (razorpayScriptPromise) return razorpayScriptPromise
  razorpayScriptPromise = new Promise((resolve, reject) => {
    const script = document.createElement('script')
    script.src = 'https://checkout.razorpay.com/v1/checkout.js'
    script.onload = resolve
    script.onerror = () => {
      razorpayScriptPromise = null
      reject(new Error('Unable to load Razorpay Checkout.'))
    }
    document.body.appendChild(script)
  })
  return razorpayScriptPromise
}

async function openCheckout(order, onVerified, onFailure, onDismiss) {
  await loadRazorpay()
  const checkout = new window.Razorpay({
    key: order.key_id,
    amount: order.amount,
    currency: order.currency,
    name: 'OnlyFans',
    description: `30-day subscription to ${order.creator.display_name}`,
    order_id: order.order_id,
    handler: onVerified,
    modal: { ondismiss: onDismiss },
    theme: { color: '#00a2e8' },
  })
  checkout.on('payment.failed', (event) => {
    onFailure(event.error?.description || 'Payment was not completed.')
  })
  checkout.open()
}

async function verifyPayment(paymentResponse) {
  return postRequest('/payments/verify/', {
    method: 'POST',
    body: JSON.stringify(paymentResponse),
  })
}

function formatPrice(price, currency = 'INR') {
  return new Intl.NumberFormat('en-IN', {
    style: 'currency',
    currency,
    maximumFractionDigits: 2,
  }).format(Number(price))
}

function fetchCenterData(tab, userId) {
  if (tab === 'mine') {
    return postRequest('/subscriptions/me/').then((data) => ({ tab, data }))
  }
  return Promise.all([
    postRequest('/subscriptions/plans/'),
    postRequest(`/creators/${userId}/subscribers/`),
  ]).then(([planData, subscriberData]) => ({
    tab,
    planData,
    subscriberData,
  }))
}

export function CreatorSubscribeButton({ creator }) {
  const [plan, setPlan] = useState(null)
  const [loadingPlan, setLoadingPlan] = useState(true)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [message, setMessage] = useState('')

  useEffect(() => {
    let cancelled = false
    async function loadPlan() {
      setLoadingPlan(true)
      try {
        const data = await postRequest(`/creators/${creator.id}/plan/`)
        if (!cancelled) {
          setPlan(data.plan)
          setError('')
        }
      } catch (loadError) {
        if (!cancelled) {
          setPlan(null)
          setError(loadError.message)
        }
      } finally {
        if (!cancelled) setLoadingPlan(false)
      }
    }
    loadPlan()
    return () => { cancelled = true }
  }, [creator.id])

  async function subscribe() {
    setBusy(true)
    setError('')
    setMessage('')
    try {
      const order = await postRequest('/subscriptions/checkout/', {
        method: 'POST',
        body: JSON.stringify({ creator_id: creator.id }),
      })
      await openCheckout(
        order,
        async (paymentResponse) => {
          try {
            await verifyPayment(paymentResponse)
            setMessage('Subscription active for 30 days.')
          } catch (verificationError) {
            setError(verificationError.message)
          } finally {
            setBusy(false)
          }
        },
        (paymentError) => {
          setError(paymentError)
          setBusy(false)
        },
        () => setBusy(false),
      )
    } catch (checkoutError) {
      setError(checkoutError.message)
      setBusy(false)
    }
  }

  if (loadingPlan) return <span className="subscription-plan-loading">Checking plan...</span>
  if (!plan && !error) return null
  if (!plan) return <small className="form-error" role="alert">{error}</small>
  return (
    <div className="creator-subscribe-action">
      <span>{formatPrice(plan.monthly_price, plan.currency)} / 30 days</span>
      <button type="button" className="subscription-button" disabled={busy || !plan.enabled} onClick={subscribe}>
        {busy ? 'PLEASE WAIT...' : 'SUBSCRIBE'}
      </button>
      {error && <small className="form-error" role="alert">{error}</small>}
      {message && <small className="success-message" role="status">{message}</small>}
    </div>
  )
}

export function SubscriptionCenter({ user, initialTab = 'mine', onBack }) {
  const [tab, setTab] = useState(initialTab)
  const [subscriptions, setSubscriptions] = useState([])
  const [payments, setPayments] = useState([])
  const [plan, setPlan] = useState(null)
  const [subscribers, setSubscribers] = useState([])
  const [activeCount, setActiveCount] = useState(0)
  const [price, setPrice] = useState('')
  const [enabled, setEnabled] = useState(true)
  const [loading, setLoading] = useState(true)
  const [refreshIndex, setRefreshIndex] = useState(0)
  const [savingPlan, setSavingPlan] = useState(false)
  const [busySubscriptionId, setBusySubscriptionId] = useState(null)
  const [error, setError] = useState('')
  const [message, setMessage] = useState('')

  useEffect(() => {
    let cancelled = false
    fetchCenterData(tab, user.id)
      .then(({ data, planData, subscriberData }) => {
        if (cancelled) return
        if (data) {
          setSubscriptions(data.subscriptions)
          setPayments(data.payments)
        } else {
          setPlan(planData.plan)
          setPrice(planData.plan?.monthly_price || '')
          setEnabled(planData.plan?.enabled ?? true)
          setSubscribers(subscriberData.subscribers)
          setActiveCount(subscriberData.active_count)
        }
        setError('')
      })
      .catch((loadError) => {
        if (!cancelled) setError(loadError.message)
      })
      .finally(() => {
        if (!cancelled) setLoading(false)
      })
    return () => { cancelled = true }
  }, [tab, user.id, refreshIndex])

  async function savePlan(event) {
    event.preventDefault()
    setSavingPlan(true)
    setError('')
    setMessage('')
    try {
      const saved = await postRequest('/subscriptions/plans/', {
        method: 'POST',
        body: JSON.stringify({
          monthly_price: price,
          currency: 'INR',
          enabled,
        }),
      })
      setPlan(saved)
      setMessage('Subscription plan saved.')
    } catch (saveError) {
      setError(saveError.message)
    } finally {
      setSavingPlan(false)
    }
  }

  async function cancelSubscription(subscription) {
    setBusySubscriptionId(subscription.id)
    setError('')
    setMessage('')
    try {
      await postRequest(`/subscriptions/${subscription.id}/cancel/`, { method: 'POST' })
      setMessage('Cancellation saved. Access continues until the expiry date.')
      setLoading(true)
      setRefreshIndex((current) => current + 1)
    } catch (cancelError) {
      setError(cancelError.message)
    } finally {
      setBusySubscriptionId(null)
    }
  }

  async function renewSubscription(subscription) {
    setBusySubscriptionId(subscription.id)
    setError('')
    setMessage('')
    try {
      const order = await postRequest(`/subscriptions/${subscription.id}/renew/`, { method: 'POST' })
      await openCheckout(
        order,
        async (paymentResponse) => {
          try {
            await verifyPayment(paymentResponse)
            setMessage('Subscription renewed for 30 days.')
            setLoading(true)
            setRefreshIndex((current) => current + 1)
          } catch (verificationError) {
            setError(verificationError.message)
          } finally {
            setBusySubscriptionId(null)
          }
        },
        (paymentError) => {
          setError(paymentError)
          setBusySubscriptionId(null)
        },
        () => setBusySubscriptionId(null),
      )
    } catch (renewError) {
      setError(renewError.message)
      setBusySubscriptionId(null)
    }
  }

  return (
    <section className="subscription-center">
      <header className="subscription-center-header">
        <button type="button" onClick={onBack} aria-label="Back">←</button>
        <div>
          <span className="subscription-eyebrow">ACCOUNT</span>
          <h1>Subscriptions</h1>
        </div>
      </header>
      <nav className="subscription-tabs" aria-label="Subscription sections">
        <button type="button" className={tab === 'mine' ? 'subscription-tab subscription-tab--active' : 'subscription-tab'} onClick={() => {
          setLoading(true)
          setTab('mine')
        }}>My subscriptions</button>
        <button type="button" className={tab === 'creator' ? 'subscription-tab subscription-tab--active' : 'subscription-tab'} onClick={() => {
          setLoading(true)
          setTab('creator')
        }}>Creator dashboard</button>
      </nav>
      {error && <p className="form-error" role="alert">{error}</p>}
      {message && <p className="success-message" role="status">{message}</p>}
      {loading && <p className="feed-state">Loading subscriptions...</p>}
      {!loading && tab === 'mine' && (
        <div className="subscription-section">
          <h2>Subscription history</h2>
          {!subscriptions.length && <p className="feed-state">You have no subscriptions yet.</p>}
          {subscriptions.map((subscription) => (
            <article className="subscription-card" key={subscription.id}>
              <div>
                <strong>{subscription.creator.display_name}</strong>
                <span>@{subscription.creator.username}</span>
                <small>
                  {subscription.status === 'active' ? 'Active' : 'Expired'}
                  {subscription.cancel_at_period_end ? ' · Cancels at expiry' : ''}
                  {' · Expires '}
                  {new Date(subscription.expires_at).toLocaleDateString()}
                </small>
              </div>
              {subscription.status === 'active' && !subscription.cancel_at_period_end
                ? <button type="button" className="subscription-button subscription-button--secondary" disabled={busySubscriptionId === subscription.id} onClick={() => cancelSubscription(subscription)}>CANCEL</button>
                : subscription.status === 'expired'
                  ? <button type="button" className="subscription-button" disabled={busySubscriptionId === subscription.id} onClick={() => renewSubscription(subscription)}>{busySubscriptionId === subscription.id ? 'PLEASE WAIT...' : 'RENEW'}</button>
                  : null}
            </article>
          ))}
          <h2>Payment history</h2>
          {!payments.length && <p className="feed-state">No payments yet.</p>}
          {payments.map((payment) => (
            <article className="subscription-payment" key={payment.id}>
              <span>{payment.creator.display_name} · {formatPrice(payment.amount, payment.currency)}</span>
              <small>{payment.status} · {new Date(payment.created_at).toLocaleDateString()}</small>
            </article>
          ))}
        </div>
      )}
      {!loading && tab === 'creator' && (
        <div className="subscription-section">
          <h2>Your subscription plan</h2>
          <form className="subscription-plan-form" onSubmit={savePlan}>
            <label>
              Monthly price (INR)
              <input
                type="number"
                min="1"
                step="0.01"
                required
                value={price}
                onChange={(event) => setPrice(event.target.value)}
              />
            </label>
            <label className="subscription-enabled-toggle">
              <input type="checkbox" checked={enabled} onChange={(event) => setEnabled(event.target.checked)} />
              Accept new subscriptions
            </label>
            <button type="submit" className="subscription-button" disabled={savingPlan}>
              {savingPlan ? 'SAVING...' : plan ? 'UPDATE PLAN' : 'CREATE PLAN'}
            </button>
          </form>
          <h2>Subscribers <span className="subscription-count">{activeCount} active</span></h2>
          {!subscribers.length && <p className="feed-state">You have no subscribers yet.</p>}
          {subscribers.map((subscriber) => (
            <article className="subscription-card" key={subscriber.id}>
              <div>
                <strong>{subscriber.display_name}</strong>
                <span>@{subscriber.username}</span>
                <small>{subscriber.status} · Expires {new Date(subscriber.expires_at).toLocaleDateString()}</small>
              </div>
            </article>
          ))}
        </div>
      )}
    </section>
  )
}
