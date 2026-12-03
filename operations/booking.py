"""Studio Flow booking rules: capacity, wallet credit and recorded payments.

Wallets use fictional course-project credits, NOT real currency. All writes
occur together in PostgreSQL, including booking/payment/refund operations.
"""
from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import F
from django.utils import timezone

from .models import ClassSession, Member, Payment, Reservation


def _locked_session_and_member(session_id, member_id):
    # Always lock in the same order to reduce deadlock risk.
    session = (ClassSession.objects.select_related('class_type')
               .select_for_update().get(pk=session_id))
    member = Member.objects.select_for_update().get(pk=member_id)
    return session, member


@transaction.atomic
def create_booking(*, member, session, create_pending_payment=False):
    """Create or reactivate a reservation, and charge demo wallet credit.

    The session row is locked before counting Booked rows to avoid overbooking.
    The member row is locked before deducting credit to prevent double spending.
    A Wallet/Paid payment is created (or reused after a refund) in this SAME
    transaction. Any failure rolls back reservation, wallet, and payment.
    """
    if create_pending_payment:
        raise ValidationError(
            'Wallet payments are recorded automatically. Please leave the Pending payment option unchecked.'
        )

    session, member = _locked_session_and_member(session.pk, member.pk)
    if session.session_date < timezone.localdate():
        raise ValidationError('This class has already taken place.')

    prior = (Reservation.objects.select_for_update()
             .filter(member=member, session=session).first())
    if prior and prior.booking_status != 'Cancelled':
        raise ValidationError('This member already has a reservation for this class.')

    payment = (Payment.objects.select_for_update()
               .filter(reservation=prior).first()) if prior else None
    if payment and not (
        payment.payment_method == 'Wallet' and payment.payment_status == 'Refunded'
    ):
        raise ValidationError(
            'This cancelled reservation has a previous payment record. '
            'Please contact studio staff before rebooking it.'
        )

    taken = Reservation.objects.filter(
        session=session, booking_status='Booked'
    ).count()
    if taken >= session.capacity:
        raise ValidationError('This class is full. Please choose another session.')

    price = session.class_type.price
    if price < 0:
        raise ValidationError('Invalid class price; please contact studio staff.')
    # Defensive conditional update as well as the row lock.
    if not Member.objects.filter(
        pk=member.pk, wallet_balance__gte=price
    ).update(wallet_balance=F('wallet_balance') - price):
        raise ValidationError(
            f'Insufficient wallet credit. This class costs ${price:.2f}. '
            f'Your available balance is ${member.wallet_balance:.2f}.'
        )

    if prior:
        prior.booking_status = 'Booked'
        prior.booking_date = timezone.localdate()
        prior.save(update_fields=['booking_status', 'booking_date'])
        reservation, reactivated = prior, True
    else:
        reservation = Reservation.objects.create(
            member=member,
            session=session,
            booking_date=timezone.localdate(),
            booking_status='Booked',
        )
        reactivated = False

    if payment:
        # One row per reservation: re-use a refunded Wallet payment.
        payment.amount = price
        payment.payment_status = 'Paid'
        payment.payment_date = timezone.localdate()
        payment.save(update_fields=['amount', 'payment_status', 'payment_date'])
    else:
        Payment.objects.create(
            reservation=reservation,
            amount=price,
            payment_status='Paid',
            payment_method='Wallet',
            payment_date=timezone.localdate(),
        )

    return reservation, reactivated


@transaction.atomic
def change_booking_status(*, reservation_id, new_status):
    """Move a booking through its lifecycle; refund Wallet on cancellation."""
    if new_status not in {'Booked', 'Cancelled', 'Attended'}:
        raise ValidationError('Please choose a valid reservation status.')

    if new_status == 'Booked':
        # All new/re-activated Booked statuses must pass wallet and capacity checks.
        current = Reservation.objects.select_related('member', 'session').get(pk=reservation_id)
        if current.booking_status == 'Booked':
            return current
        if current.booking_status != 'Cancelled':
            raise ValidationError('Only cancelled bookings can be reactivated.')
        reservation, _ = create_booking(member=current.member, session=current.session)
        return reservation

    lookup = (Reservation.objects.only('session_id', 'member_id')
              .get(pk=reservation_id))
    session, member = _locked_session_and_member(lookup.session_id, lookup.member_id)
    reservation = Reservation.objects.select_for_update().get(pk=reservation_id)

    if reservation.booking_status == new_status:
        return reservation
    if reservation.booking_status == 'Cancelled':
        raise ValidationError('A cancelled booking must be reactivated before its status can change.')
    if reservation.booking_status == 'Attended':
        raise ValidationError('An attended class cannot be cancelled or changed.')

    if new_status == 'Cancelled':
        payment = (Payment.objects.select_for_update()
                   .filter(reservation=reservation).first())
        if payment and payment.payment_method == 'Wallet':
            if payment.payment_status != 'Paid':
                raise ValidationError('Wallet payment status is inconsistent. Please contact staff.')
            Member.objects.filter(pk=member.pk).update(
                wallet_balance=F('wallet_balance') + payment.amount
            )
            payment.payment_status = 'Refunded'
            payment.save(update_fields=['payment_status'])

    reservation.booking_status = new_status
    reservation.save(update_fields=['booking_status'])
    return reservation


@transaction.atomic
def delete_unpaid_booking(*, reservation_id):
    """Delete only reservations without payment records; retain payment history."""
    original = (Reservation.objects.only('session_id', 'member_id')
                .get(pk=reservation_id))
    _locked_session_and_member(original.session_id, original.member_id)
    reservation = Reservation.objects.select_for_update().get(pk=reservation_id)
    if Payment.objects.filter(reservation=reservation).exists():
        raise ValidationError(
            'This reservation has a payment record. Cancel it instead of deleting it.'
        )
    reservation.delete()
