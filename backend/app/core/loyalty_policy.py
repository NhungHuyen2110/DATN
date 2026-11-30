"""Official loyalty policy. Money uses Decimal/integer arithmetic."""
from decimal import Decimal, ROUND_FLOOR, localcontext
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

EARN_VND_PER_POINT = Decimal(10000)
REDEEM_VND_PER_POINT = Decimal(100)
MAX_REDEEM_FRACTION = Decimal('0.20')
MIN_REDEEM_POINTS = 1
VIP_POINTS = 500
PRO_POINTS = 1500
BENEFIT_TIMEZONE = 'Asia/Ho_Chi_Minh'
MEMBER_BENEFITS = {'VIP05': ('vip', 5), 'PRO10': ('pro', 10)}


def tier(points):
    return 'pro' if points >= PRO_POINTS else 'vip' if points >= VIP_POINTS else 'member'


def benefit_day(now=None):
    return (now or datetime.now(timezone.utc)).astimezone(ZoneInfo(BENEFIT_TIMEZONE)).date()


def amounts(subtotal, coupon_discount, shipping, redeemed_points=0):
    with localcontext() as ctx:
        ctx.prec = 80
        net = subtotal - coupon_discount
        maximum = int((net * MAX_REDEEM_FRACTION / REDEEM_VND_PER_POINT).to_integral_value(rounding=ROUND_FLOOR))
        discount = Decimal(redeemed_points) * REDEEM_VND_PER_POINT
        earned = int(((net - discount) / EARN_VND_PER_POINT).to_integral_value(rounding=ROUND_FLOOR))
        return dict(net_merchandise_vnd=net, max_redeemable_points=maximum,
                    coupon_discount_vnd=coupon_discount, points_discount_vnd=discount,
                    redeemed_points=redeemed_points, earned_points=earned,
                    subtotal_vnd=subtotal, shipping_vnd=shipping, total_vnd=net-discount+shipping)
