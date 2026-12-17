"""Shared booking advance-payment and BeyondTour commission helpers."""

COMMISSION_RATE = 0.10  # 10% BeyondTour commission on overall payment
MIN_ADVANCE_RUPEES = 500
MAX_ADVANCE_RATIO = 0.50


def compute_payment_breakdown(total_amount: int, requested_advance: int | None = None) -> dict:
    """Calculate advance bounds (min ₹500, max 50%), 10% commission, and net payout."""
    total = max(0, int(total_amount or 0))
    min_adv = min(MIN_ADVANCE_RUPEES, total)
    max_adv = max(min_adv, int(total * MAX_ADVANCE_RATIO))

    if requested_advance is None:
        advance = min_adv
    else:
        advance = int(requested_advance)

    valid = (min_adv <= advance <= max_adv)
    commission = int(round(total * COMMISSION_RATE))
    net_payout = max(0, total - commission)
    remaining = max(0, total - advance)

    return {
        'total_amount': total,
        'min_advance': min_adv,
        'max_advance': max_adv,
        'advance_amount': advance,
        'remaining_amount': remaining,
        'commission_amount': commission,
        'net_payout': net_payout,
        'is_valid_advance': valid,
    }
