"""Customer account, self-service booking and own reservations.

Existing staff booking, payment management, and dashboard remain staff-only.
Customers never choose another member ID or see other members' bookings.
"""
from django.contrib import messages
from django.contrib.auth import login
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_http_methods, require_POST
from operations.booking import create_booking, change_booking_status
from operations.models import ClassSession, Member, Reservation
from .customer_forms import CustomerSignUpForm


def signup(request):
    if request.user.is_authenticated:
        return redirect('reservations' if request.user.is_staff else 'my_reservations')
    form = CustomerSignUpForm(request.POST or None)
    if request.method == 'POST' and form.is_valid():
        try:
            with transaction.atomic():
                user = form.save()
                Member.objects.create(
                    user=user,
                    first_name=user.first_name,
                    last_name=user.last_name,
                    email=user.email,
                )
        except IntegrityError:
            form.add_error('email', 'This email or username is already in use. Please try another.')
        else:
            login(request, user)
            messages.success(request, 'Welcome to Studio Flow! Your account was created.')
            return redirect('my_reservations')
    return render(request, 'registration/signup.html', {'form': form})


def _current_member(request):
    return Member.objects.filter(user=request.user).first()


@login_required(login_url='login')
def my_reservations(request):
    if request.user.is_staff:
        return redirect('reservations')
    member = _current_member(request)
    if member is None:
        messages.error(request, 'This login is not linked to a studio membership. Please contact staff.')
        return redirect('schedule')
    rows = (Reservation.objects.filter(member=member)
            .select_related('session__class_type', 'session__instructor', 'session__room')
            .order_by('-session__session_date', '-session__start_time'))
    return render(request, 'pages/my_reservations.html', {
        'reservations': rows, 'today': timezone.localdate(),
        'wallet_balance': member.wallet_balance,
    })


@login_required(login_url='login')
@require_http_methods(['GET', 'POST'])
def customer_book_class(request, session_id):
    if request.user.is_staff:
        return redirect(f'/reservations/new/?session={session_id}')
    member = _current_member(request)
    if member is None:
        messages.error(request, 'Please contact the studio to link your account to a member record.')
        return redirect('schedule')
    session = get_object_or_404(
        ClassSession.objects.select_related('class_type', 'instructor', 'room'),
        pk=session_id,
    )
    if session.session_date < timezone.localdate():
        messages.error(request, 'This class has already taken place.')
        return redirect('schedule')
    if request.method == 'POST':
        try:
            # Shared, atomic business rule: capacity + duplicates + reactivation.
            reservation, reactivated = create_booking(member=member, session=session)
        except ValidationError as exc:
            messages.error(request, exc.messages[0])
        else:
            messages.success(request, 'Booking reactivated and wallet charged!' if reactivated else 'Class booked! The class price was deducted from your demo wallet.')
            return redirect('my_reservations')
    return render(request, 'pages/customer_book_class.html', {
        'session': session, 'wallet_balance': member.wallet_balance,
    })


@login_required(login_url='login')
@require_POST
def my_reservation_cancel(request, pk):
    if request.user.is_staff:
        return redirect('reservations')
    member = _current_member(request)
    if member is None:
        messages.error(request, 'Please contact the studio about your membership.')
        return redirect('schedule')
    reservation = get_object_or_404(
        Reservation.objects.select_related('session'),
        pk=pk, member=member,
    )
    if reservation.booking_status != 'Booked':
        messages.error(request, 'Only booked reservations can be cancelled online.')
    elif reservation.session.session_date < timezone.localdate():
        messages.error(request, 'Past reservations cannot be cancelled online.')
    else:
        try:
            change_booking_status(reservation_id=reservation.pk, new_status='Cancelled')
        except ValidationError as exc:
            messages.error(request, exc.messages[0])
        else:
            messages.success(request, 'Your reservation was cancelled. Any Wallet payment was refunded to your demo credit.')
    return redirect('my_reservations')
