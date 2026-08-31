import os
from datetime import datetime, timezone

import stripe
from flask import Flask, jsonify, request, send_from_directory
from supabase import create_client, Client


app = Flask(__name__, static_folder='.')


SUPABASE_URL = os.environ.get('SUPABASE_URL')
SUPABASE_SERVICE_ROLE_KEY = os.environ.get('SUPABASE_SERVICE_ROLE_KEY')
STRIPE_SECRET_KEY = os.environ.get('STRIPE_SECRET_KEY')
STRIPE_WEBHOOK_SECRET = os.environ.get('STRIPE_WEBHOOK_SECRET')
STRIPE_PRICE_ID = os.environ.get('STRIPE_PRICE_ID')

PUBLIC_BASE_URL = os.environ.get(
    'PUBLIC_BASE_URL',
    'http://localhost:5500'
).rstrip('/')


if STRIPE_SECRET_KEY:
    stripe.api_key = STRIPE_SECRET_KEY


supabase_admin: Client = create_client(
    SUPABASE_URL,
    SUPABASE_SERVICE_ROLE_KEY
)


def get_user_from_request():
    auth = request.headers.get('Authorization', '')

    if not auth.startswith('Bearer '):
        return None

    token = auth[7:].strip()

    if not token:
        return None

    try:
        result = supabase_admin.auth.get_user(token)
        return result.user
    except Exception:
        return None


def set_premium(
    user_id,
    is_premium,
    subscription_id=None,
    customer_id=None,
    premium_until=None
):
    values = {'is_premium': is_premium}

    if subscription_id is not None:
        values['stripe_subscription_id'] = subscription_id

    if customer_id is not None:
        values['stripe_customer_id'] = customer_id

    if premium_until is not None:
        values['premium_until'] = premium_until

    supabase_admin.table('profiles').update(values).eq('id', user_id).execute()


@app.get('/')
def index():
    return send_from_directory('.', 'index.html')


# ============================================================
# WHEREAT REWARDS
# ============================================================

@app.get('/api/rewards')
def get_rewards():
    user = get_user_from_request()

    if not user:
        return jsonify(error='Not authenticated.'), 401

    try:
        rewards_result = (
            supabase_admin
            .table('user_rewards')
            .select('user_id,xp,current_streak,longest_streak,last_activity_date,created_at,updated_at')
            .eq('user_id', user.id)
            .maybe_single()
            .execute()
        )

        rewards = rewards_result.data or {
            'user_id': user.id,
            'xp': 0,
            'current_streak': 0,
            'longest_streak': 0,
            'last_activity_date': None
        }

        badges_result = (
            supabase_admin
            .table('user_badges')
            .select('badge_id,earned_at')
            .eq('user_id', user.id)
            .order('earned_at', desc=True)
            .execute()
        )

        leaderboard_result = (
            supabase_admin
            .table('user_rewards')
            .select('user_id,xp')
            .order('xp', desc=True)
            .limit(10)
            .execute()
        )

        leaderboard_rows = leaderboard_result.data or []
        user_ids = [row['user_id'] for row in leaderboard_rows]

        # Include the current user when they are outside the top 10.
        if user.id not in user_ids:
            user_ids.append(user.id)

        profiles = []
        if user_ids:
            profiles_result = (
                supabase_admin
                .table('profiles')
                .select('id,username')
                .in_('id', user_ids)
                .execute()
            )
            profiles = profiles_result.data or []

        profile_map = {p['id']: p.get('username') for p in profiles}

        leaderboard = []
        for row in leaderboard_rows:
            leaderboard.append({
                'id': row['user_id'],
                'username': profile_map.get(row['user_id']) or 'user',
                'xp': row.get('xp', 0)
            })

        # Calculate the current user's rank from the sorted XP list.
        # This is intentionally server-side so the browser cannot fake its rank.
        all_rewards_result = (
            supabase_admin
            .table('user_rewards')
            .select('user_id,xp')
            .order('xp', desc=True)
            .execute()
        )

        my_rank = None
        for index, row in enumerate(all_rewards_result.data or [], start=1):
            if row['user_id'] == user.id:
                my_rank = index
                break

        return jsonify(
            rewards=rewards,
            badges=badges_result.data or [],
            leaderboard=leaderboard,
            my_rank=my_rank
        )

    except Exception as exc:
        app.logger.exception('Rewards error')
        return jsonify(error='Could not load rewards.', detail=str(exc)), 500


@app.post('/api/rewards/activity')
def record_rewards_activity():
    user = get_user_from_request()

    if not user:
        return jsonify(error='Not authenticated.'), 401

    try:
        result = (
            supabase_admin
            .rpc('record_daily_activity', {
                'p_user_id': user.id
            })
            .execute()
        )

        return jsonify(
            success=True,
            result=result.data
        )

    except Exception as exc:
        app.logger.exception('Activity reward error')
        return jsonify(error='Could not record activity.', detail=str(exc)), 500


@app.post('/api/create-checkout-session')
def create_checkout_session():
    user = get_user_from_request()

    if not user:
        return jsonify(error='Not authenticated.'), 401

    profile_result = (
        supabase_admin
        .table('profiles')
        .select('stripe_customer_id,is_premium')
        .eq('id', user.id)
        .single()
        .execute()
    )

    profile = profile_result.data or {}

    if profile.get('is_premium'):
        return jsonify(error='You already have Premium.'), 400

    customer_id = profile.get('stripe_customer_id')

    if not customer_id:
        customer = stripe.Customer.create(
            email=user.email,
            metadata={'supabase_user_id': user.id}
        )

        customer_id = customer.id

        (
            supabase_admin
            .table('profiles')
            .update({'stripe_customer_id': customer_id})
            .eq('id', user.id)
            .execute()
        )

    session = stripe.checkout.Session.create(
        mode='subscription',
        customer=customer_id,
        line_items=[
            {
                'price': STRIPE_PRICE_ID,
                'quantity': 1
            }
        ],
        success_url=f'{PUBLIC_BASE_URL}/?premium=success',
        cancel_url=f'{PUBLIC_BASE_URL}/?premium=cancelled',
        allow_promotion_codes=True,
        metadata={'supabase_user_id': user.id},
        subscription_data={
            'metadata': {
                'supabase_user_id': user.id
            }
        },
    )

    return jsonify(url=session.url)


@app.post('/api/create-portal-session')
def create_portal_session():
    user = get_user_from_request()

    if not user:
        return jsonify(error='Not authenticated.'), 401

    result = (
        supabase_admin
        .table('profiles')
        .select('stripe_customer_id')
        .eq('id', user.id)
        .single()
        .execute()
    )

    customer_id = (result.data or {}).get('stripe_customer_id')

    if not customer_id:
        return jsonify(error='No Stripe customer found.'), 400

    session = stripe.billing_portal.Session.create(
        customer=customer_id,
        return_url=f'{PUBLIC_BASE_URL}/'
    )

    return jsonify(url=session.url)


@app.post('/api/stripe-webhook')
def stripe_webhook():
    payload = request.get_data()
    signature = request.headers.get('Stripe-Signature', '')

    try:
        event = stripe.Webhook.construct_event(
            payload,
            signature,
            STRIPE_WEBHOOK_SECRET
        )
    except ValueError:
        return 'Invalid payload', 400
    except stripe.error.SignatureVerificationError:
        return 'Invalid signature', 400

    event_type = event['type']
    obj = event['data']['object']

    if event_type == 'checkout.session.completed':
        user_id = obj.get('metadata', {}).get('supabase_user_id')
        customer_id = obj.get('customer')
        subscription_id = obj.get('subscription')

        if user_id:
            set_premium(
                user_id,
                True,
                subscription_id=subscription_id,
                customer_id=customer_id
            )

    elif event_type in (
        'customer.subscription.created',
        'customer.subscription.updated',
        'customer.subscription.deleted'
    ):
        metadata = obj.get('metadata', {})
        user_id = metadata.get('supabase_user_id')

        if not user_id:
            customer_id = obj.get('customer')

            result = (
                supabase_admin
                .table('profiles')
                .select('id')
                .eq('stripe_customer_id', customer_id)
                .maybe_single()
                .execute()
            )

            user_id = (result.data or {}).get('id')

        if user_id:
            status = obj.get('status')
            active = status in ('active', 'trialing')
            period_end = obj.get('current_period_end')

            premium_until = (
                datetime.fromtimestamp(
                    period_end,
                    tz=timezone.utc
                ).isoformat()
                if period_end
                else None
            )

            set_premium(
                user_id,
                active,
                subscription_id=obj.get('id'),
                customer_id=obj.get('customer'),
                premium_until=premium_until
            )

    return jsonify(received=True)


if __name__ == '__main__':
    app.run(
        host='127.0.0.1',
        port=int(os.environ.get('PORT', '5500')),
        debug=True
    )
