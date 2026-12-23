from django.shortcuts import render,  reverse, get_object_or_404
from django.shortcuts import HttpResponse

from django.http.response import HttpResponseRedirect
from django.contrib.auth import authenticate, login as auth_login, logout as auth_logout
from django.contrib.auth.decorators import login_required

from common.decorators import allow_employee, role_required
from common.utils import (
    get_user_profile, get_leave_balance_info, sync_prorated_leave_if_needed,
    can_withdraw_leave, sync_employee_profile_from_related, get_employee_display_profile,
    get_employee_reporting_manager, get_user_display_name,
)
from employe.models import *
from employe.models import LeaveRequest
from managers.models import *
from users.models import *
from datetime import datetime
from managers.views import send_leave_notification


from django.contrib.auth.models import User
from django.contrib.auth.hashers import make_password
from django.core.mail import send_mail, EmailMessage
from django.template.loader import render_to_string
from django.contrib import messages
from django.shortcuts import render, redirect
from django.utils import timezone
from datetime import timedelta
import random
from django.core.exceptions import ValidationError
from django.contrib.auth.password_validation import validate_password
from django.contrib.auth import get_user_model
from django.conf import settings
import smtplib
import ssl

from django.core.mail import send_mail
from django.core.validators import validate_email
from django.core.exceptions import ValidationError
import secrets
from django.contrib.auth.hashers import make_password

from users.models import OTP


@login_required(login_url='/login')
@allow_employee
def details(request):
    from common.birthday_service import trigger_daily_birthday_check_async
    trigger_daily_birthday_check_async()
    user = request.user
    employe = get_object_or_404(Employe, user=user)
    sync_employee_profile_from_related(employe)
    sync_prorated_leave_if_needed(employe)
    contact, _ = EmergencyContact.objects.get_or_create(employe=employe)
    address, _ = Address.objects.get_or_create(employe=employe)
    background, _ = Background.objects.get_or_create(employe=employe)
    benefits, _ = Benefits.objects.get_or_create(employe=employe)
    identification, _ = Identification.objects.get_or_create(employe=employe)
    schedule, _ = WorkSchedule.objects.get_or_create(employe=employe)
    holidays = Holiday.objects.all()
    leave_history = LeaveRequest.objects.filter(employee=employe).order_by('-created_date')
    for leave in leave_history:
        leave.leave_duration = leave.calculate_working_days()
    leave_balance_info = get_leave_balance_info(request.user)

    subordinates = Employe.objects.filter(reporting_employee=employe, is_active=True)
    subordinate_leaves = LeaveRequest.objects.filter(employee__in=subordinates).order_by('-created_date')
    for sub_leave in subordinate_leaves:
        sub_leave.calculated_duration = sub_leave.calculate_working_days()
        sub_leave.leave_duration = sub_leave.calculated_duration
    pending_sub_count = subordinate_leaves.filter(status='Pending', is_cancelled=False).count() + subordinate_leaves.filter(
        is_withdrawal_requested=True, is_withdrawn=False, withdrawal_rejected=False
    ).count()

    context ={
        'employe': employe,
        'user': user,
        'contact': contact,
        'address': address,
        'background': background,
        'benefits': benefits,
        'identification': identification,
        'schedule': schedule,
        'holidays':holidays,
        'leave_history': leave_history,
        'leave_balance_info': leave_balance_info,
        'subordinates': subordinates,
        'subordinate_leaves': subordinate_leaves,
        'pending_sub_count': pending_sub_count,
        'manager_display': get_employee_reporting_manager(employe),
    }

    return render(request, "employe/details.html", context=context)


@login_required(login_url='/login')
@allow_employee
def employee_dashboard(request):
    """Dashboard specifically for employees"""
    try:
        employee = Employe.objects.get(user=request.user)
    except Employe.DoesNotExist:
        messages.error(request, "Employee profile not found.")
        return redirect(reverse('employe:login'))

    leave_requests = LeaveRequest.objects.filter(
        employee=employee
    ).order_by('-created_date')[:5]

    pending_requests = LeaveRequest.objects.filter(
        employee=employee,
        status='Pending'
    ).count()

    for leave_request in leave_requests:
        leave_request.calculated_duration = leave_request.calculate_working_days()

    leave_balance_info = get_leave_balance_info(request.user)

    subordinates = Employe.objects.filter(reporting_employee=employee, is_active=True)
    sub_pending = LeaveRequest.objects.filter(employee__in=subordinates, status='Pending', is_cancelled=False).count()

    context = {
        'employee': employee,
        'leave_requests': leave_requests,
        'pending_requests': pending_requests,
        'manager': employee.manager,
        'leave_balance_info': leave_balance_info,
        'subordinates': subordinates,
        'sub_pending': sub_pending,
    }

    return render(request, 'employe/employee_dashboard.html', context)


@login_required(login_url='/login')
@allow_employee
def apply_leave(request):
    user = request.user
    try:
        employe = Employe.objects.get(user=user)
    except Employe.DoesNotExist:
        messages.error(request, "Employee profile not found.")
        return redirect('employe:login')

    if request.method == 'POST':
        subject = request.POST.get('subject')
        start_date_str = request.POST.get('start_date')
        end_date_str = request.POST.get('end_date')
        leave_type = request.POST.get('leave_type')
        description = request.POST.get('description')
        file = request.FILES.get('file')
        is_half_day = request.POST.get('is_half_day') == 'on'
        half_day_session = request.POST.get('half_day_session')

        if not all([subject, start_date_str, end_date_str, leave_type, description]):
            messages.error(request, "❌ All fields except file are required.")
            return render(request, "employe/leaveform.html", {
                'employe': employe,
                'leave_balance_info': get_leave_balance_info(request.user)
            })

        try:
            start_date = datetime.strptime(start_date_str, "%Y-%m-%d").date()
            end_date = datetime.strptime(end_date_str, "%Y-%m-%d").date()
            
            if start_date > end_date:
                messages.error(request, "❌ Start date cannot be after end date.")
                return render(request, "employe/leaveform.html", {
                    'employe': employe,
                    'leave_balance_info': get_leave_balance_info(request.user)
                })

            if is_half_day and start_date != end_date:
                messages.error(request, "❌ Half-day leave must be for a single date (same start and end date).")
                return render(request, "employe/leaveform.html", {
                    'employe': employe,
                    'leave_balance_info': get_leave_balance_info(request.user)
                })

            if is_half_day and half_day_session not in ('AM', 'PM'):
                messages.error(request, "❌ Please select Morning or Afternoon for half-day leave.")
                return render(request, "employe/leaveform.html", {
                    'employe': employe,
                    'leave_balance_info': get_leave_balance_info(request.user)
                })

            leave_request = LeaveRequest.objects.create(
                subject=subject,
                leave_type=leave_type,
                description=description,
                file=file,
                employee=employe,
                start_date=start_date,
                end_date=end_date,
                is_half_day=is_half_day,
                half_day_session=half_day_session if is_half_day else None,
                status='Pending'
            )

            try:
                if employe.reporting_employee and employe.reporting_employee.user.email:
                    supervisor_user = employe.reporting_employee.user
                    send_leave_notification(
                        request, leave_request, 'new_request',
                        supervisor_user.email,
                        manager_name=supervisor_user.get_full_name(),
                        cc_founder=True
                    )
                elif employe.manager and employe.manager.user.email:
                    send_leave_notification(request, leave_request, 'new_request', employe.manager.user.email, manager_name=employe.manager.user.get_full_name(), cc_founder=True)
                elif employe.founder and employe.founder.user.email:
                    send_leave_notification(
                        request, leave_request, 'new_request',
                        employe.founder.user.email,
                        manager_name=get_user_display_name(employe.founder.user),
                        cc_founder=True,
                    )
                else:
                    # If no manager or reporting employee, notify founder directly
                    send_leave_notification(request, leave_request, 'new_request', None, cc_founder=True)
                
                send_leave_notification(request, leave_request, 'submission_confirmation', user.email)
                
                messages.success(request, "✅ Leave request submitted successfully. Notifications have been sent.")
            except Exception as e:
                messages.error(request, f"⚠️ Leave request saved, but failed to send email notifications. Error: {str(e)}")

            return HttpResponseRedirect(reverse("employe:leavelist"))

        except ValueError as e:
            messages.error(request, f"❌ Invalid date format: {e}")
            return render(request, "employe/leaveform.html", {'employe': employe})
        except Exception as e:
            messages.error(request, f"❌ Error creating leave request: {e}")
            return render(request, "employe/leaveform.html", {
                'employe': employe,
                'leave_balance_info': get_leave_balance_info(request.user)
            })

    return render(request, "employe/leaveform.html", {
        'employe': employe,
        'leave_balance_info': get_leave_balance_info(request.user)
    })

@login_required(login_url='/login')
@allow_employee
def leaveform(request):
    return apply_leave(request)


def logout(request):
    auth_logout(request)
    return HttpResponseRedirect(reverse("employe:login"))


from common.utils import is_employee
from .models import Employe

def login(request):
    # Consume all existing messages so they don't appear on the login page
    storage = messages.get_messages(request)
    for _ in storage:
        pass

    if request.method == "GET":
        return render(request, "employe/login.html", {"title": "Login", "messages": []})

    if request.method == 'POST':
        employe_id = request.POST.get("employe_id")
        email = request.POST.get("email")
        password = request.POST.get("password")

        if email and password and employe_id:
            user = authenticate(request, email=email, password=password)
            if user is not None:
                try:
                    employee_profile = Employe.objects.get(user=user)
                    if employee_profile.employe_id != employe_id:
                        messages.error(request, "Invalid Employee ID for this account.")
                        return render(request, "employe/login.html", {"title": "Login", "messages": messages.get_messages(request)})
                    
                    auth_login(request, user)
                    return HttpResponseRedirect(reverse("employe:details"))
                except Employe.DoesNotExist:
                    messages.error(request, "Employee profile not found.")
                    return render(request, "employe/login.html", {"title": "Login", "messages": messages.get_messages(request)})
            else:
                messages.error(request, "Invalid credentials, please check your email and password.")
                return render(request, "employe/login.html", {"title": "Login", "messages": messages.get_messages(request)})
        
        messages.error(request, "Employee ID, Email and password are required.")
        return render(request, "employe/login.html", {"title": "Login", "messages": messages.get_messages(request)})
    
    return render(request, "employe/login.html", {"title": "Login", "messages": messages.get_messages(request)})


@login_required(login_url='/login')
@allow_employee
def leavelist(request):
    try:
        employee = Employe.objects.get(user=request.user)
    except Employe.DoesNotExist:
        messages.error(request, "Employee profile not found.")
        return redirect(reverse('employe:login'))

    instances = LeaveRequest.objects.filter(employee=employee).order_by('-created_date')

    for instance in instances:
        instance.leave_duration = instance.calculate_working_days()

    # Add employe to context
    return render(request, "employe/leavelist.html", {
        'instances': instances,
        'employe': employee  # Added this line
    })


@login_required(login_url='/login')
@allow_employee
def viewlist(request, id):
    try:
        current_employee = Employe.objects.get(user=request.user)
    except Employe.DoesNotExist:
        messages.error(request, "Employee profile not found.")
        return redirect(reverse('employe:leavelist'))

    try:
        leave_request = LeaveRequest.objects.get(id=id, employee=current_employee)
    except LeaveRequest.DoesNotExist:
        messages.error(request, "Leave request not found or access denied.")
        return redirect(reverse('employe:leavelist'))

    try:
        employee = leave_request.employee
        user = employee.user
    except Employe.DoesNotExist:
        messages.error(request, "Employee profile not found for this leave request.")
        return redirect(reverse('employe:leavelist'))

    return render(request, 'employe/viewlist.html', {
        'user': user,
        'employe': employee,
        'leave_request': leave_request,
    })


@login_required(login_url='/login')
@allow_employee
def withdraw_leave(request, id):
    try:
        current_employee = Employe.objects.get(user=request.user)
    except Employe.DoesNotExist:
        messages.error(request, "Employee profile not found.")
        return redirect(reverse('employe:leavelist'))

    leave_request = get_object_or_404(LeaveRequest, id=id, employee=current_employee)

    # Allow withdrawal for approved leaves only within 7 days of approval
    if leave_request.status != 'Approved':
        messages.error(request, "Only approved leaves can be withdrawn.")
        return redirect(reverse('employe:leavelist'))
    if not can_withdraw_leave(leave_request):
        messages.error(request, "Leave can only be withdrawn within 7 days of approval.")
        return redirect(reverse('employe:leavelist'))

    if request.method == 'POST':
        subject = request.POST.get('subject')
        reason = request.POST.get('reason')
        
        leave_request.is_withdrawal_requested = True
        leave_request.withdrawal_subject = subject
        leave_request.withdrawal_reason = reason
        leave_request.withdrawal_requested_date = timezone.now()
        leave_request.save()

        # Notification logic
        try:
            if current_employee.reporting_employee:
                supervisor_user = current_employee.reporting_employee.user
                send_leave_notification(
                    request, leave_request, 'withdrawal_requested',
                    supervisor_user.email,
                    manager_name=get_user_display_name(supervisor_user),
                    cc_founder=True,
                )
            elif current_employee.manager:
                manager_user = current_employee.manager.user
                send_leave_notification(
                    request, leave_request, 'withdrawal_requested',
                    manager_user.email,
                    manager_name=get_user_display_name(manager_user),
                    cc_founder=True,
                )
            elif current_employee.founder:
                founder_user = current_employee.founder.user
                send_leave_notification(
                    request, leave_request, 'withdrawal_requested',
                    founder_user.email,
                    manager_name=get_user_display_name(founder_user),
                    cc_founder=True,
                )
            else:
                send_leave_notification(request, leave_request, 'withdrawal_requested', None, cc_founder=True)

            messages.success(request, "Withdrawal request submitted successfully.")
        except Exception as e:
            messages.warning(request, f"Withdrawal requested but notification failed: {str(e)}")

        return redirect(reverse('employe:leavelist'))

    return render(request, 'employe/withdraw_leave.html', {
        'leave_request': leave_request,
        'employe': current_employee
    })


@login_required(login_url='/login')
@allow_employee
def cancel_leave(request, id):
    try:
        current_employee = Employe.objects.get(user=request.user)
    except Employe.DoesNotExist:
        messages.error(request, "Employee profile not found.")
        return redirect(reverse('employe:leavelist'))

    try:
        leave_request = LeaveRequest.objects.get(id=id, employee=current_employee)
    except LeaveRequest.DoesNotExist:
        messages.error(request, "Leave request not found or access denied.")
        return redirect(reverse('employe:leavelist'))

    if leave_request.status != 'Pending':
        messages.error(request, f"Cannot cancel a leave request that is already {leave_request.status}.")
        return redirect(reverse('employe:leavelist'))

    leave_request.status = 'Cancelled'
    leave_request.is_cancelled = True
    leave_request.cancellation_date = timezone.now().date()
    leave_request.save()

    # Send notifications
    try:
        from managers.views import send_leave_notification
        # Notify reporting employee or manager
        if current_employee.reporting_employee:
            supervisor_email = current_employee.reporting_employee.user.email
            supervisor_name = current_employee.reporting_employee.user.get_full_name()
            send_leave_notification(request, leave_request, 'cancelled', supervisor_email, manager_name=supervisor_name, cc_founder=True)
        elif current_employee.manager:
            manager_email = current_employee.manager.user.email
            manager_name = current_employee.manager.user.get_full_name()
            send_leave_notification(request, leave_request, 'cancelled', manager_email, manager_name=manager_name, cc_founder=True)
        elif current_employee.founder:
            founder_user = current_employee.founder.user
            send_leave_notification(
                request, leave_request, 'cancelled',
                founder_user.email,
                manager_name=get_user_display_name(founder_user),
                cc_founder=True,
            )
        else:
            # If no manager or supervisor, notify founder directly
            send_leave_notification(request, leave_request, 'cancelled', None, cc_founder=True)
            
        messages.success(request, "Leave request cancelled successfully!")
    except Exception as e:
        messages.warning(request, f"Leave cancelled, but failed to send notifications: {str(e)}")

    return redirect(reverse('employe:leavelist'))

def get_int_or_none(value):
    try:
        return int(value) if value and str(value).strip() else None
    except (ValueError, TypeError, AttributeError):
        return None

def get_float_or_none(value):
    try:
        return float(value) if value and str(value).strip() else 0
    except (ValueError, TypeError, AttributeError):
        return 0

def get_time_or_none(value):
    try:
        return datetime.strptime(str(value).strip(), "%H:%M").time() if value and str(value).strip() else None
    except (ValueError, TypeError, AttributeError):
        return None

@login_required(login_url='/login')
@allow_employee
def edit_employe(request, id):
    employe = get_object_or_404(Employe, id=id)
    user = employe.user
    contact, _ = EmergencyContact.objects.get_or_create(employe=employe)
    address, _ = Address.objects.get_or_create(employe=employe)
    background, _ = Background.objects.get_or_create(employe=employe)
    benefits, _ = Benefits.objects.get_or_create(employe=employe)
    identification, _ = Identification.objects.get_or_create(employe=employe)
    schedule, _ = WorkSchedule.objects.get_or_create(employe=employe)

    if request.method == 'POST':
        # User details
        new_email = (request.POST.get('email') or '').strip()
        if new_email and new_email != user.email:
            if User.objects.filter(email__iexact=new_email).exclude(pk=user.pk).exists():
                messages.error(request, "This email address is already in use by another account.")
                return render(request, "employe/edit_employe.html", context={
                    'employe': employe, 'user': user, 'contact': contact, 'address': address,
                    'background': background, 'benefits': benefits, 'identification': identification,
                    'schedule': schedule,
                })
            user.email = new_email
            user.username = new_email
        user.first_name = request.POST.get('first_name')
        user.last_name = request.POST.get('last_name')
        user.phone_number = request.POST.get('phone_number')
        date_of_birth = request.POST.get('date_of_birth', '').strip()
        if date_of_birth:
            try:
                user.date_of_birth = datetime.strptime(date_of_birth, "%Y-%m-%d").date()
            except (ValueError, TypeError):
                pass
        else:
            user.date_of_birth = None
        user.gender = request.POST.get('gender')
        user.save()

        # Emergency Contact
        contact.contact_name = request.POST.get('contact_name', contact.contact_name or '') or ''
        contact.contact_number = request.POST.get('contact_number', contact.contact_number)
        contact.relationship = request.POST.get('relationship', contact.relationship)
        contact.country = request.POST.get('emergency_country', contact.country)
        contact.city = request.POST.get('emergency_city', contact.city)
        contact.pincode = request.POST.get('emergency_pincode', contact.pincode)
        contact.save()

        # Employee details
        employe.department = request.POST.get('department')
        employe.designation = request.POST.get('designation')
        # Don't allow employees to change their own ID
        date_of_joining = request.POST.get('date_of_joining', '').strip()
        if date_of_joining:
            try:
                employe.date_of_joining = datetime.strptime(date_of_joining, "%Y-%m-%d").date()
            except (ValueError, TypeError):
                pass
        else:
            employe.date_of_joining = None
        employe.employment_Type = request.POST.get('employment_Type')
        employe.reporting_manager = request.POST.get('reporting_manager')
        employe.work_location = request.POST.get('work_location')
        employe.employe_status = request.POST.get('employe_status')
        uploaded_image = request.FILES.get('image')
        if uploaded_image:
            employe.image = uploaded_image
        employe.save()

        if uploaded_image:
            from managers.models import Manager
            for linked_mgr in Manager.objects.filter(user=user):
                linked_mgr.image = employe.image
                linked_mgr.save(update_fields=['image'])

        # Address
        address.permanent_address = request.POST.get('permanent_address')
        address.country = request.POST.get('country')
        address.city = request.POST.get('city')
        address.pincode = request.POST.get('pincode')
        address.save()

        # Benefits
        benefits.salary_details = request.POST.get('salary_details')
        if 'bank_name' in request.POST:
            benefits.bank_name = request.POST.get('bank_name')
        if 'account_number' in request.POST:
            benefits.account_number = get_int_or_none(request.POST.get('account_number'))
        if 'branch_name' in request.POST:
            benefits.branch_name = request.POST.get('branch_name')
        if 'ifsc_code' in request.POST:
            benefits.ifsc_code = request.POST.get('ifsc_code')
        benefits.pancard = request.POST.get('pancard', benefits.pancard)
        pf_val = get_float_or_none(request.POST.get('pf_fund'))
        benefits.pf_fund = pf_val if pf_val is not None else (benefits.pf_fund if benefits.pf_fund is not None else 0.0)
        benefits.state_insurance_number = request.POST.get('state_insurance_number', benefits.state_insurance_number)
        benefits.save()

        # Background
        background.educational_qualifications = request.POST.get('educational_qualifications')
        background.previous_details = request.POST.get('previous_details')
        background.save()

        # Identification
        if 'identification_type' in request.POST:
            identification.employe_type = request.POST.get('identification_type') or None
        identification.work_authorization = request.POST.get('work_authorization')
        identification.save()

        # Work Schedule
        schedule.start_time = get_time_or_none(request.POST.get('start_time'))
        schedule.end_time = get_time_or_none(request.POST.get('end_time'))
        schedule.save()

        messages.success(request, "Details updated successfully!")
        return HttpResponseRedirect(reverse("employe:details"))

    context = {
        'employe': employe,
        'user': user,
        'contact': contact,
        'address': address,
        'background': background,
        'benefits': benefits,
        'identification': identification,
        'schedule': schedule,
    }

    return render(request, "employe/edit_employe.html", context=context)

User = get_user_model()


def forget_password(request):
    if request.method == "POST":
        email = request.POST.get("email")
        
        if User.objects.filter(email=email).exists():
            user = User.objects.get(email=email)
            
            # Rate limiting: Max 3 OTPs per hour
            one_hour_ago = timezone.now() - timedelta(hours=1)
            otp_count = OTP.objects.filter(user=user, created_at__gte=one_hour_ago).count()
            
            if otp_count >= 3:
                context = {
                    "title": "Forget Password",
                    "message": "Maximum OTP limit reached (3 per hour). Please try again later.",
                }
                return render(request, "employe/forget_password.html", context)
            
            otp = secrets.randbelow(899999) + 100000
            expires_at = timezone.now() + timedelta(minutes=5)
            
            OTP.objects.create(user=user, otp=otp, expires_at=expires_at)
            
            request.session['reset_user_email'] = email
            
            try:
                send_mail(
                    'Reset Password OTP',
                    f'Your OTP for resetting the password is {otp}. This OTP is valid for 5 minutes.',
                    settings.EMAIL_HOST_USER,
                    [email],
                    fail_silently=False,
                )
                return HttpResponseRedirect(reverse('employe:reset_password'))
            except Exception as e:
                context = {
                    "title": "Forget Password",
                    "message": f"Failed to send OTP. Error: {str(e)}",
                }
                return render(request, "employe/forget_password.html", context)
        
        else:
            context = {
                "title": "Forget Password",
                "message": "Invalid email address",
            }
            return render(request, "employe/forget_password.html", context)
    
    context = {"title": "Forget Password"}
    return render(request, "employe/forget_password.html", context)


def resend_otp(request):
    email = request.session.get('reset_user_email')
    if not email:
        messages.error(request, "Session expired. Please restart the password reset process.")
        return redirect('employe:forget_password')
    
    try:
        user = User.objects.get(email=email)
        
        # Rate limiting: Max 3 OTPs per hour
        one_hour_ago = timezone.now() - timedelta(hours=1)
        otp_count = OTP.objects.filter(user=user, created_at__gte=one_hour_ago).count()
        
        if otp_count >= 3:
            messages.error(request, "Maximum OTP limit reached (3 per hour). Please try again later.")
            return redirect('employe:reset_password')

        otp = secrets.randbelow(899999) + 100000
        expires_at = timezone.now() + timedelta(minutes=5)
        
        OTP.objects.create(user=user, otp=otp, expires_at=expires_at)
        
        try:
            send_mail(
                'Reset Password OTP',
                f'Your OTP for resetting the password is {otp}. This OTP is valid for 5 minutes.',
                settings.EMAIL_HOST_USER,
                [email],
                fail_silently=False,
            )
            messages.success(request, "OTP resent to your email!")
        except Exception as e:
            messages.error(request, f"Failed to send OTP. You may have reached your daily limit. Error: {str(e)}")
            
    except Exception as e:
        messages.error(request, f"Failed to resend OTP: {str(e)}")
        
    return redirect('employe:reset_password')


def reset_password(request):
    context = {"title": "Reset Password"}
    
    if request.method == "POST":
        otp = request.POST.get("otp")
        new_password = request.POST.get("new_password")
        confirm_password = request.POST.get("confirm_password")
        
        email = request.session.get("reset_user_email")
        if not email:
            messages.error(request, "Session expired. Please restart the password reset process.")
            return redirect("employe:forget_password")
        
        try:
            user = User.objects.get(email=email)
            
            otp_obj = OTP.objects.filter(user=user, otp=otp).first()
            if not otp_obj:
                messages.error(request, "Invalid OTP.")
                return render(request, "employe/reset_password.html", context)

            if otp_obj.is_expired():
                messages.error(request, "OTP has expired.")
                return render(request, "employe/reset_password.html", context)
            
            if new_password != confirm_password:
                messages.error(request, "Passwords do not match.")
                return render(request, "employe/reset_password.html", context)
            
            try:
                validate_password(new_password, user)
            except ValidationError as e:
                messages.error(request, " ".join(e.messages))
                return render(request, "employe/reset_password.html", context)
            
            user.set_password(new_password)
            user.save()
            
            otp_obj.delete()
            
            messages.success(request, "Password reset successfully. Please login.")
            return redirect("employe:login")
        
        except User.DoesNotExist:
            messages.error(request, "User not found.")
            return redirect("employe:forget_password")
            
    return render(request, "employe/reset_password.html", context)


from managers.forms import AddUserForm, AddEmployeModelForm
from common.utils import calculate_leave_days


@login_required(login_url="/login")
@allow_employee
def add_employe(request):
    """Allow an employee to create a subordinate employee under their profile"""
    current_employee = get_object_or_404(Employe, user=request.user)

    if request.method == "POST":
        email = request.POST.get("email", "").strip()
        if email and email.lower() == current_employee.user.email.lower():
            messages.error(request, "You cannot add yourself as a team employee.")
            return redirect("employe:add_employe")
        existing_user = User.objects.filter(email=email).first()

        if existing_user:
            try:
                sub_employe = Employe.objects.get(user=existing_user)
                sub_employe.reporting_employee = current_employee
                if current_employee.founder:
                    sub_employe.founder = current_employee.founder
                if current_employee.manager:
                    sub_employe.manager = current_employee.manager
                sub_employe.reporting_manager = current_employee.user.get_full_name()
                sub_employe.department = request.POST.get("department", sub_employe.department)
                sub_employe.designation = request.POST.get("designation", sub_employe.designation)
                sub_employe.work_location = request.POST.get("work_location", sub_employe.work_location)
                if not sub_employe.created_by:
                    sub_employe.created_by = request.user
                sub_employe.save()
                messages.success(request, f"✅ Employee {existing_user.get_full_name()} is now assigned under you!")
                return redirect("employe:details")
            except Employe.DoesNotExist:
                user_form = AddUserForm(request.POST)
                employe_form = AddEmployeModelForm(request.POST, request.FILES)
                if employe_form.is_valid():
                    sub_employe = employe_form.save(commit=False)
                    sub_employe.user = existing_user
                    sub_employe.reporting_employee = current_employee
                    if current_employee.founder:
                        sub_employe.founder = current_employee.founder
                    if current_employee.manager:
                        sub_employe.manager = current_employee.manager
                    sub_employe.reporting_manager = current_employee.user.get_full_name()
                    sub_employe.created_by = request.user
                    sub_employe.save()
                    messages.success(request, f"✅ Employee profile created for {existing_user.get_full_name()} under you!")
                    return redirect("employe:details")
                else:
                    messages.error(request, "Please correct the form errors.")
                    return render(request, "employe/add_employe.html", {
                        "employe": current_employee,
                        "employe_form": employe_form,
                        "user_form": user_form
                    })

        user_form = AddUserForm(request.POST)
        employe_form = AddEmployeModelForm(request.POST, request.FILES)

        if user_form.is_valid() and employe_form.is_valid():
            try:
                user = user_form.save(commit=False)
                user.set_password(user_form.cleaned_data["password"])
                user.is_employee = True
                user.username = user_form.cleaned_data["email"]
                user.save()

                sub_employe = employe_form.save(commit=False)
                sub_employe.user = user
                sub_employe.reporting_employee = current_employee
                if current_employee.founder:
                    sub_employe.founder = current_employee.founder
                if current_employee.manager:
                    sub_employe.manager = current_employee.manager
                sub_employe.reporting_manager = current_employee.user.get_full_name()
                sub_employe.created_by = request.user
                if not sub_employe.employe_status:
                    sub_employe.employe_status = "AT"
                sub_employe.save()

                current_date = timezone.now().date()
                if current_date.month <= 3:
                    sub_employe.carryforward_available_leaves = sub_employe.carryforward_granted
                    sub_employe.save()

                messages.success(request, f"✅ Employee {user.get_full_name()} created successfully under your supervision!")
                return redirect("employe:details")
            except Exception as e:
                messages.error(request, f"Error creating employee: {str(e)}")
        else:
            messages.error(request, "Please correct the form errors.")
            return render(request, "employe/add_employe.html", {
                "employe": current_employee,
                "user_form": user_form,
                "employe_form": employe_form
            })

    user_form = AddUserForm()
    employe_form = AddEmployeModelForm()
    return render(request, "employe/add_employe.html", {
        "employe": current_employee,
        "user_form": user_form,
        "employe_form": employe_form
    })


@login_required(login_url="/login")
@allow_employee
def subordinate_leave_requests(request):
    """View leave requests from subordinate employees"""
    current_employee = get_object_or_404(Employe, user=request.user)
    subordinates = Employe.objects.filter(reporting_employee=current_employee, is_active=True)

    pending_leaves = LeaveRequest.objects.filter(
        employee__in=subordinates,
        status="Pending",
        is_cancelled=False
    ).order_by("-created_date")

    withdrawal_leaves = LeaveRequest.objects.filter(
        employee__in=subordinates,
        is_withdrawal_requested=True,
        is_withdrawn=False,
        withdrawal_rejected=False
    ).order_by("-created_date")

    all_leaves = LeaveRequest.objects.filter(
        employee__in=subordinates
    ).order_by("-created_date")

    for l in pending_leaves:
        l.calculated_duration = l.calculate_working_days()
    for l in all_leaves:
        l.calculated_duration = l.calculate_working_days()

    context = {
        "employe": current_employee,
        "subordinates": subordinates,
        "pending_leaves": pending_leaves,
        "withdrawal_leaves": withdrawal_leaves,
        "all_leaves": all_leaves,
        "notification_count": pending_leaves.count() + withdrawal_leaves.count(),
    }
    return render(request, "employe/subordinate_leave_requests.html", context)


@login_required(login_url="/login")
@allow_employee
def approve_subordinate_leave(request, leave_id):
    """Approve a leave request submitted by a subordinate employee"""
    leave_request = get_object_or_404(LeaveRequest, id=leave_id)
    employee_profile = leave_request.employee
    current_employee = get_object_or_404(Employe, user=request.user)

    if employee_profile.reporting_employee != current_employee and not request.user.is_superuser:
        messages.error(request, "You do not have permission to approve leaves for this employee.")
        return redirect("employe:details")

    if request.method == "POST":
        leave_days = calculate_leave_days(
            leave_request.start_date, leave_request.end_date, leave_request.is_half_day
        )

        if leave_request.leave_type == "ML":
            employee_profile.medical_leaves_taken += leave_days
            employee_profile.available_medical_leaves -= leave_days
        elif leave_request.leave_type == "AL":
            cf_eligible_days = 0
            from employe.models import Holiday
            holidays = Holiday.objects.filter(date__range=[leave_request.start_date, leave_request.end_date]).values_list("date", flat=True)
            if leave_request.is_half_day:
                curr = leave_request.start_date
                if curr.weekday() < 5 and curr not in holidays and curr.month <= 3:
                    cf_eligible_days = 0.5
            else:
                curr = leave_request.start_date
                while curr <= leave_request.end_date:
                    if curr.weekday() < 5 and curr not in holidays:
                        if curr.month <= 3:
                            cf_eligible_days += 1
                    curr += timedelta(days=1)

            from django.db.models import Sum
            other_cf_used = LeaveRequest.objects.filter(
                employee=employee_profile,
                status="Approved",
                is_withdrawn=False,
            ).exclude(id=leave_request.id).aggregate(total=Sum("carryforward_used"))["total"] or 0

            cf_available_from_grant = max(0, employee_profile.carryforward_granted - other_cf_used)
            cf_to_use = min(cf_eligible_days, cf_available_from_grant)
            leave_request.carryforward_used = cf_to_use

        employee_profile.save()

        leave_request.status = "Approved"
        leave_request.is_approved = True
        leave_request.approved_by = request.user
        leave_request.approval_date = timezone.now()
        leave_request.leave_duration = leave_days
        leave_request.save()

        employee_profile.recalculate_leave_counts()

        from common.leave_excel import sync_approved_leaves_excel
        sync_approved_leaves_excel()

        send_leave_notification(request, leave_request, "approved", employee_profile.user.email, cc_founder=True)
        messages.success(request, f"Leave request for {employee_profile.user.get_full_name()} approved.")

    return redirect("employe:subordinate_leave_requests")


@login_required(login_url="/login")
@allow_employee
def reject_subordinate_leave(request, leave_id):
    """Reject a leave request submitted by a subordinate employee"""
    leave_request = get_object_or_404(LeaveRequest, id=leave_id)
    employee_profile = leave_request.employee
    current_employee = get_object_or_404(Employe, user=request.user)

    if employee_profile.reporting_employee != current_employee and not request.user.is_superuser:
        messages.error(request, "You do not have permission to reject leaves for this employee.")
        return redirect("employe:details")

    if request.method == "POST":
        leave_request.status = "Rejected"
        leave_request.is_rejected = True
        leave_request.rejection_date = timezone.now()
        leave_request.save()

        send_leave_notification(request, leave_request, "rejected", employee_profile.user.email, cc_founder=True)
        messages.success(request, f"Leave request for {employee_profile.user.get_full_name()} rejected.")

    return redirect("employe:subordinate_leave_requests")


def _ensure_subordinate_leave(request, leave_id):
    leave_request = get_object_or_404(LeaveRequest, id=leave_id)
    current_employee = get_object_or_404(Employe, user=request.user)
    if leave_request.employee.reporting_employee != current_employee and not request.user.is_superuser:
        messages.error(request, "You do not have permission to action leaves for this employee.")
        return None, None
    return leave_request, current_employee


@login_required(login_url="/login")
@allow_employee
def approve_subordinate_withdrawal(request, leave_id):
    leave_request, current_employee = _ensure_subordinate_leave(request, leave_id)
    if not leave_request:
        return redirect("employe:details")

    if request.method == "POST":
        if not leave_request.is_withdrawn:
            leave_request.is_withdrawn = True
            leave_request.is_withdrawal_requested = False
            leave_request.withdrawal_rejected = False
            leave_request.carryforward_used = 0
            leave_request.save()
            leave_request.employee.recalculate_leave_counts()
            from common.leave_excel import sync_approved_leaves_excel
            sync_approved_leaves_excel()
            send_leave_notification(request, leave_request, "withdrawal_approved", leave_request.employee.user.email, cc_founder=True)
            messages.success(request, "Withdrawal request approved.")

    return redirect("employe:subordinate_leave_requests")


@login_required(login_url="/login")
@allow_employee
def reject_subordinate_withdrawal(request, leave_id):
    leave_request, current_employee = _ensure_subordinate_leave(request, leave_id)
    if not leave_request:
        return redirect("employe:details")

    if request.method == "POST":
        leave_request.is_withdrawal_requested = False
        leave_request.withdrawal_rejected = True
        leave_request.save()
        send_leave_notification(request, leave_request, "withdrawal_rejected", leave_request.employee.user.email, cc_founder=True)
        messages.success(request, "Withdrawal request rejected.")

    return redirect("employe:subordinate_leave_requests")


def _get_subordinate_member_and_count(request, employee_id):
    current_employee = get_object_or_404(Employe, user=request.user)
    employe = get_object_or_404(Employe, id=employee_id)
    if employe.reporting_employee != current_employee and not request.user.is_superuser:
        messages.error(request, "You do not have permission to view this employee's details.")
        return None, None, 0

    subordinates = Employe.objects.filter(reporting_employee=current_employee, is_active=True)
    sub_pending = LeaveRequest.objects.filter(
        employee__in=subordinates, status="Pending", is_cancelled=False
    ).count()
    sub_withdrawals = LeaveRequest.objects.filter(
        employee__in=subordinates,
        is_withdrawal_requested=True,
        is_withdrawn=False,
        withdrawal_rejected=False,
    ).count()
    return current_employee, employe, sub_pending + sub_withdrawals


@login_required(login_url="/login")
@allow_employee
def team_member_leave_detail(request, employee_id):
    """Allow an employee to view a reporting team member's profile, available leaves, and leave history."""
    current_employee, employe, notification_count = _get_subordinate_member_and_count(request, employee_id)
    if not employe:
        return redirect("employe:details")

    sync_prorated_leave_if_needed(employe)
    employe.recalculate_leave_counts()

    leave_history = LeaveRequest.objects.filter(employee=employe).order_by("-created_date")
    for leave in leave_history:
        leave.leave_duration = leave.calculate_working_days()

    return render(request, "managers/employee_leave_detail.html", {
        "employe": employe,
        "manager": None,
        "profile": current_employee,
        "leave_history": leave_history,
        "notification_count": notification_count,
        "is_employee_supervisor_view": True,
    })


@login_required(login_url="/login")
@allow_employee
def team_member_profile(request, employee_id):
    """Allow an employee to view full profile details for a reporting team member using the manager details template."""
    current_employee, employe, notification_count = _get_subordinate_member_and_count(request, employee_id)
    if not employe:
        return redirect("employe:details")

    sync_employee_profile_from_related(employe)

    address = Address.objects.filter(employe=employe).first()
    contact = EmergencyContact.objects.filter(employe=employe).first()
    benefits = Benefits.objects.filter(employe=employe).first()
    workschedule = WorkSchedule.objects.filter(employe=employe).first()

    return render(request, "managers/details.html", {
        "manager": employe,
        "user": employe.user,
        "address": address,
        "contact": contact,
        "benefits": benefits,
        "workschedule": workschedule,
        "profile": current_employee,
        "is_employee_view": True,
        "is_employee_supervisor_view": True,
        "profile_display": get_employee_display_profile(employe),
        "notification_count": notification_count,
        "back_url": reverse("employe:team_member_leave_detail", args=[employe.id]),
    })
