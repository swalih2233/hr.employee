"""
Utility functions for role management and access control
"""
from django.utils import timezone

def get_user_role(user):
    """
    Get the primary role of a user
    Returns: 'founder', 'manager', 'employee', or None
    """
    if not user.is_authenticated:
        return None
    
    # Check if user is a founder (highest priority)
    try:
        from managers.models import Founder
        Founder.objects.get(user=user)
        return 'founder'
    except Founder.DoesNotExist:
        pass
    
    # Check if user is a manager
    if user.is_manager:
        return 'manager'
    
    # Check if user is an employee
    if user.is_employee:
        return 'employee'
    
    return None


def get_user_roles(user):
    """
    Get all roles of a user
    Returns: list of roles ['founder', 'manager', 'employee']
    """
    if not user.is_authenticated:
        return []
    
    roles = []
    
    # Check if user is a founder
    try:
        from managers.models import Founder
        Founder.objects.get(user=user)
        roles.append('founder')
    except Founder.DoesNotExist:
        pass
    
    # Check if user is a manager
    if user.is_manager:
        roles.append('manager')
    
    # Check if user is an employee
    if user.is_employee:
        roles.append('employee')
    
    return roles


def is_founder(user):
    """Check if user is a founder"""
    try:
        from managers.models import Founder
        Founder.objects.get(user=user)
        return True
    except Founder.DoesNotExist:
        return False


def is_manager(user):
    """Check if user is a manager (but not necessarily a founder)"""
    return user.is_manager and user.is_authenticated


def is_employee(user):
    """Check if user is an employee"""
    return user.is_employee and user.is_authenticated


def can_approve_employee_leave(user):
    """Check if user can approve employee leave requests"""
    return is_founder(user) or is_manager(user)


def can_approve_manager_leave(user):
    """Check if user can approve manager leave requests"""
    return is_founder(user)


def get_user_profile(user):
    """
    Get the user's profile object based on their role
    Returns: Founder, Manager, or Employee object
    """
    if not user.is_authenticated:
        return None
    
    # Try to get founder profile first
    try:
        from managers.models import Founder
        return Founder.objects.get(user=user)
    except Founder.DoesNotExist:
        pass
    
    # Try to get manager profile
    if user.is_manager:
        try:
            from managers.models import Manager
            return Manager.objects.get(user=user)
        except Manager.DoesNotExist:
            pass
    
    # Try to get employee profile
    if user.is_employee:
        try:
            from employe.models import Employe
            return Employe.objects.get(user=user)
        except Employe.DoesNotExist:
            pass
    
    return None


def get_dashboard_url(user):
    """
    Get the appropriate dashboard URL for the user based on their role
    """
    primary_role = get_user_role(user)
    
    if primary_role == 'founder':
        return '/managers/'  # Founders use manager dashboard
    elif primary_role == 'manager':
        return '/managers/'
    elif primary_role == 'employee':
        return '/'  # Employee dashboard
    else:
        return '/managers/login/'


def generate_manager_id():
    """Generate a unique manager ID"""
    import random
    import string
    from managers.models import Manager
    
    while True:
        # Generate ID like MGR001, MGR002, etc.
        number = random.randint(1, 9999)
        manager_id = f"MGR{number:03d}"
        
        # Check if this ID already exists
        if not Manager.objects.filter(manager_id=manager_id).exists():
            return manager_id


def generate_employee_id():
    """Generate a unique employee ID"""
    import random
    import string
    from employe.models import Employe
    
    while True:
        # Generate ID like EMP001, EMP002, etc.
        number = random.randint(1, 9999)
        employe_id = f"EMP{number:03d}"
        
        # Check if this ID already exists
        if not Employe.objects.filter(employe_id=employe_id).exists():
            return employe_id


def _manager_profile_for_user(user):
    from managers.models import Manager
    return Manager.objects.filter(user=user).select_related(
        'reporting_manager_profile__user', 'founder__user'
    ).first()


def sync_employee_profile_from_related(employe, save=True):
    """
    Copy missing employee fields from the same user's manager profile
    (image, ID, department, etc.) so founder assignment does not show empty rows.
    """
    manager = _manager_profile_for_user(employe.user)
    if not manager:
        return False

    updated_fields = []
    if not employe.image and manager.image:
        employe.image = manager.image
        updated_fields.append('image')
    if not employe.employe_id and manager.manager_id:
        employe.employe_id = str(manager.manager_id)
        updated_fields.append('employe_id')
    if not employe.department and manager.department:
        employe.department = manager.department
        updated_fields.append('department')
    if not employe.designation and manager.designation:
        employe.designation = manager.designation
        updated_fields.append('designation')
    if not employe.date_of_joining and manager.date_of_joining:
        employe.date_of_joining = manager.date_of_joining
        updated_fields.append('date_of_joining')
    if not employe.work_location and manager.work_location:
        employe.work_location = manager.work_location
        updated_fields.append('work_location')
    if manager.founder_id and not employe.founder_id:
        employe.founder_id = manager.founder_id
        updated_fields.append('founder')

    if save and updated_fields:
        employe.save(update_fields=updated_fields)
    return bool(updated_fields)


def sync_prorated_leave_if_needed(profile):
    """
    If employee/manager joined after the 20th and has taken 0 leaves,
    but still has the old +0.5 credit from before the policy update,
    automatically update them to the correct 2-month allocation (0 for joining month).
    """
    if not profile or not getattr(profile, 'date_of_joining', None):
        return
    if (getattr(profile, 'leaves_taken', 0) or 0) > 0 or (getattr(profile, 'medical_leaves_taken', 0) or 0) > 0:
        return

    from common.functions import get_prorated_leave_allocation
    expected_annual, expected_medical = get_prorated_leave_allocation(profile.date_of_joining)

    current_annual = getattr(profile, 'available_leaves', None)
    current_med = getattr(profile, 'available_medical_leaves', None)

    if profile.date_of_joining.day > 20 and (current_annual != expected_annual or current_med != expected_medical):
        profile.available_leaves = expected_annual
        profile.available_medical_leaves = expected_medical
        profile.save(update_fields=['available_leaves', 'available_medical_leaves'])


def get_employee_reporting_manager(employe):
    """
    Who this employee reports to: reporting employee, direct manager FK,
    founder if assigned directly under founder, previous manager, or
    manager-profile reporting line.
    """
    if getattr(employe, 'reporting_employee_id', None):
        sup_user = employe.reporting_employee.user
        return sup_user.get_full_name() or sup_user.email

    if employe.manager_id:
        mgr = employe.manager
        return mgr.user.get_full_name() or mgr.user.email

    if employe.founder_id:
        founder_user = employe.founder.user
        return founder_user.get_full_name() or founder_user.email

    if employe.previous_manager_id:
        prev = employe.previous_manager
        return prev.user.get_full_name() or prev.user.email

    manager_profile = _manager_profile_for_user(employe.user)
    if manager_profile and manager_profile.reporting_manager_profile_id:
        rm = manager_profile.reporting_manager_profile
        return rm.user.get_full_name() or rm.user.email

    if manager_profile and manager_profile.founder_id:
        founder_user = manager_profile.founder.user
        return founder_user.get_full_name() or founder_user.email

    return None


def format_user_manager_label(user):
    """Readable dropdown label for any User (including Founder, Manager, Employee)."""
    from managers.models import Founder, Manager
    from employe.models import Employe

    roles = []
    if Founder.objects.filter(user=user).exists():
        roles.append('Founder')
    if Manager.objects.filter(user=user).exists():
        roles.append('Manager')
    if Employe.objects.filter(user=user).exists():
        roles.append('Employee')
    if not roles:
        roles.append('Superuser' if user.is_superuser else 'User')

    name = (user.get_full_name() or '').strip()
    role_text = '/'.join(roles)
    if name:
        return f"{name} ({role_text}) — {user.email}"
    return f"{user.email} ({role_text})"


def get_assigned_manager_user(user):
    """Return the User currently assigned as manager for this user's Employee/Manager profile."""
    if not user or not getattr(user, 'pk', None):
        return None

    from employe.models import Employe
    from managers.models import Manager

    employe = Employe.objects.filter(user=user).select_related(
        'reporting_employee__user', 'manager__user', 'founder__user'
    ).first()
    if employe:
        if employe.reporting_employee_id:
            return employe.reporting_employee.user
        if employe.manager_id:
            return employe.manager.user
        if employe.founder_id:
            return employe.founder.user
        return None

    mgr = Manager.objects.filter(user=user).select_related(
        'reporting_manager_profile__user', 'founder__user'
    ).first()
    if mgr:
        if mgr.reporting_manager_profile_id:
            return mgr.reporting_manager_profile.user
        if mgr.founder_id:
            return mgr.founder.user
    return None


def assign_manager_to_user(target_user, manager_user):
    """
    Assign any User (Founder, Manager, Employee, or plain User) as manager for
    `target_user`'s Employee/Manager profile so leave notifications and approval
    permissions route to that manager with Founders in CC.
    """
    if not target_user or not getattr(target_user, 'pk', None):
        return

    from employe.models import Employe
    from managers.models import Founder, Manager

    employe = Employe.objects.filter(user=target_user).first()
    target_mgr = Manager.objects.filter(user=target_user).first()

    if manager_user is None:
        if employe:
            if employe.manager_id:
                employe.previous_manager = employe.manager
            employe.manager = None
            employe.reporting_employee = None
            employe.reporting_manager = ''
            employe.save()
        if target_mgr:
            if target_mgr.reporting_manager_profile_id:
                target_mgr.previous_reporting_manager = target_mgr.reporting_manager_profile
            target_mgr.reporting_manager_profile = None
            target_mgr.reporting_manager = ''
            target_mgr.save()
        return

    if manager_user.pk == target_user.pk:
        return

    founder_obj = Founder.objects.filter(user=manager_user).first()
    mgr_obj = Manager.objects.filter(user=manager_user).first()
    emp_obj = Employe.objects.filter(user=manager_user).first()

    # If the selected user has no Founder/Manager/Employe profile yet, create a Manager profile
    # so they can log in to /managers/ and review leave requests directly.
    if not founder_obj and not mgr_obj and not emp_obj:
        mgr_obj = Manager.objects.create(
            user=manager_user,
            manager_id=generate_manager_id(),
            founder=Founder.objects.first(),
        )
        if not manager_user.is_manager:
            manager_user.is_manager = True
            manager_user.save(update_fields=['is_manager'])

    display_name = get_user_display_name(manager_user)

    if employe:
        old_manager = employe.manager
        if founder_obj:
            if old_manager:
                employe.previous_manager = old_manager
            employe.founder = founder_obj
            employe.manager = None
            employe.reporting_employee = None
            employe.reporting_manager = display_name
        elif mgr_obj:
            if old_manager and old_manager != mgr_obj:
                employe.previous_manager = old_manager
            employe.manager = mgr_obj
            employe.reporting_employee = None
            employe.reporting_manager = display_name
            if not employe.founder_id and mgr_obj.founder_id:
                employe.founder = mgr_obj.founder
        elif emp_obj:
            if old_manager:
                employe.previous_manager = old_manager
            employe.reporting_employee = emp_obj
            employe.manager = None
            employe.reporting_manager = display_name
            if not employe.founder_id:
                employe.founder = (
                    emp_obj.founder
                    or (emp_obj.manager.founder if emp_obj.manager else None)
                    or Founder.objects.first()
                )
            if not emp_obj.user.is_employee:
                emp_obj.user.is_employee = True
                emp_obj.user.save(update_fields=['is_employee'])
        employe.save()

    if target_mgr:
        old_rm = target_mgr.reporting_manager_profile
        if founder_obj:
            if old_rm:
                target_mgr.previous_reporting_manager = old_rm
            target_mgr.founder = founder_obj
            target_mgr.reporting_manager_profile = None
            target_mgr.reporting_manager = display_name
        elif mgr_obj and mgr_obj.pk != target_mgr.pk:
            if old_rm and old_rm != mgr_obj:
                target_mgr.previous_reporting_manager = old_rm
            target_mgr.reporting_manager_profile = mgr_obj
            target_mgr.reporting_manager = display_name
            if not target_mgr.founder_id and mgr_obj.founder_id:
                target_mgr.founder = mgr_obj.founder
        target_mgr.save()


def get_employee_display_department(employe):
    """Department / role label for tables when employe.department is empty."""
    if employe.department:
        return employe.department
    if employe.designation:
        return employe.designation

    manager_profile = _manager_profile_for_user(employe.user)
    if manager_profile:
        if manager_profile.department:
            return manager_profile.department
        if manager_profile.designation:
            return manager_profile.designation

    if employe.founder_id:
        founder = employe.founder
        if founder.department:
            return founder.department
        if founder.designation:
            return founder.designation

    if employe.manager_id and employe.manager.department:
        return employe.manager.department

    return None


def get_employee_display_profile(employe):
    """Resolved avatar, ID, department, and reporting manager for UI display."""
    manager_profile = _manager_profile_for_user(employe.user)

    image = employe.image or (manager_profile.image if manager_profile else None)
    display_id = employe.employe_id or (
        str(manager_profile.manager_id) if manager_profile and manager_profile.manager_id else None
    )
    display_dept = get_employee_display_department(employe)
    display_manager = get_employee_reporting_manager(employe)

    image_url = image.url if image else None
    user = employe.user
    initials = (
        f"{(user.first_name or '?')[0]}{(user.last_name or '?')[0]}".upper()
    )

    return {
        'image_url': image_url,
        'initials': initials,
        'display_id': display_id,
        'display_dept': display_dept,
        'display_manager': display_manager,
    }


def build_founder_employee_table_rows(employes):
    """
    Build display rows for the founder dashboard employee table.
    Employees only — managers belong in the Managers List section.
    """
    rows = []
    seen_user_ids = set()
    for emp in employes:
        if emp.user_id in seen_user_ids:
            continue
        seen_user_ids.add(emp.user_id)
        display = get_employee_display_profile(emp)
        rows.append({
            'profile': emp,
            'is_manager': False,
            'display_id': display['display_id'],
            'display_dept': display['display_dept'],
            'display_manager': display['display_manager'],
            'display_image_url': display['image_url'],
            'display_initials': display['initials'],
        })
    return rows


def get_employees_under_manager(manager):
    """Get all employees and sub-managers under a specific manager"""
    try:
        from employe.models import Employe
        from managers.models import Manager
        
        # Get standard active employees
        employees = list(Employe.objects.filter(manager=manager, is_active=True))
        
        # Get active managers reporting to this manager
        sub_managers = list(Manager.objects.filter(reporting_manager_profile=manager, is_active=True))
        
        # Return combined list
        return employees + sub_managers
    except Exception as e:
        print(f"Error in get_employees_under_manager: {e}")
        return []


def get_employees_under_employee(employee):
    """Get all employees directly reporting to an employee"""
    try:
        from employe.models import Employe
        return list(Employe.objects.filter(reporting_employee=employee, is_active=True))
    except Exception as e:
        print(f"Error in get_employees_under_employee: {e}")
        return []


def get_leave_balance_info(user):
    """Get leave balance information for a user"""
    profile = get_user_profile(user)
    if not profile:
        return None

    # Ensure counts are up to date
    profile.recalculate_leave_counts()

    current_date = timezone.now().date()
    is_cf_period = current_date.month <= 3

    return {
        'available_leaves': profile.available_leaves,
        'leaves_taken': profile.leaves_taken,
        'available_medical_leaves': profile.available_medical_leaves,
        'medical_leaves_taken': profile.medical_leaves_taken,
        'carryforward_available_leaves': profile.carryforward_available_leaves,
        'carryforward_leaves_taken': profile.carryforward_leaves_taken,
        'annual_remaining': profile.available_leaves,
        'medical_remaining': profile.available_medical_leaves,
        'total_annual_taken': profile.leaves_taken,
        'total_medical_taken': profile.medical_leaves_taken,
        'is_cf_period': is_cf_period,
        'total_available': profile.available_leaves + profile.carryforward_available_leaves if is_cf_period else profile.available_leaves
    }

from datetime import timedelta
from employe.models import Holiday

HALF_DAY_SESSION_INFO = {
    'AM': {'label': 'Morning', 'time': '9:00 AM – 1:00 PM'},
    'PM': {'label': 'Afternoon', 'time': '1:00 PM – 6:00 PM'},
}


def get_user_display_name(user):
    """Full name for display; fallback to email if name is empty."""
    if user is None:
        return None
    full = (user.get_full_name() or '').strip()
    if full:
        return full
    parts = [(user.first_name or '').strip(), (user.last_name or '').strip()]
    name = ' '.join(p for p in parts if p)
    return name or user.email


def get_half_day_info(leave):
    """Return session label and time range for half-day leave, or None."""
    if not getattr(leave, 'is_half_day', False):
        return None
    return HALF_DAY_SESSION_INFO.get(
        getattr(leave, 'half_day_session', None),
        {'label': 'Half-day', 'time': '9:00 AM – 6:00 PM'},
    )


def format_leave_duration_display(leave):
    """Human-readable duration for emails and UI."""
    if getattr(leave, 'is_half_day', False):
        info = get_half_day_info(leave)
        return f"Half day — {info['label']} ({info['time']})"
    duration = float(getattr(leave, 'leave_duration', 0) or 0)
    if duration == int(duration):
        count = int(duration)
        return f"{count} Day{'s' if count != 1 else ''}"
    return f"{duration} Day{'s' if duration != 1 else ''}"


def calculate_leave_days(start_date, end_date, is_half_day=False):
    """
    Calculate working days between two dates (Mon–Fri, excluding holidays).
    Half-day leave (9am–6pm) counts as 0.5 for a single working day.
    """
    if not start_date or not end_date:
        return 0

    if start_date > end_date:
        return 0

    holidays = Holiday.objects.filter(date__range=[start_date, end_date]).values_list('date', flat=True)

    working_days = 0
    current_date = start_date

    while current_date <= end_date:
        if current_date.weekday() < 5 and current_date not in holidays:
            working_days += 1
        current_date += timedelta(days=1)

    if is_half_day:
        return 0.5 if working_days > 0 else 0
    return float(working_days)


def can_withdraw_leave(leave, max_days=7):
    """
    Allow leave withdrawal only if the leave is approved, not yet withdrawn
    or pending withdrawal, and within `max_days` (default 7) of approval.
    """
    from datetime import date, datetime

    if not leave:
        return False

    is_approved = bool(getattr(leave, 'is_approved', False) or getattr(leave, 'status', None) == 'Approved')
    if not is_approved:
        return False
    if getattr(leave, 'is_withdrawn', False) or getattr(leave, 'is_withdrawal_requested', False):
        return False
    if getattr(leave, 'is_rejected', False) or getattr(leave, 'is_cancelled', False):
        return False

    ref = (
        getattr(leave, 'approval_date', None)
        or getattr(leave, 'updated_datetime', None)
        or getattr(leave, 'created_date', None)
    )
    if not ref:
        return False

    if isinstance(ref, datetime):
        if timezone.is_aware(ref):
            try:
                ref_date = timezone.localtime(ref).date()
            except Exception:
                ref_date = ref.date()
        else:
            ref_date = ref.date()
    elif isinstance(ref, date):
        ref_date = ref
    else:
        return False

    try:
        today = timezone.localdate()
    except Exception:
        today = timezone.now().date()
    return (today - ref_date).days <= max_days


def get_user_joining_date(user):
    """Return the first configured date_of_joining across Employe, Manager, or Founder profiles."""
    if not user or not getattr(user, 'pk', None):
        return None
    from employe.models import Employe
    from managers.models import Founder, Manager

    for model in (Employe, Manager, Founder):
        profile = model.objects.filter(user=user).only('date_of_joining').first()
        if profile and profile.date_of_joining:
            return profile.date_of_joining
    return None


def sync_user_joining_date(user, joining_date):
    """Persist date_of_joining across every Employe, Manager, and Founder profile owned by user."""
    if not user or not getattr(user, 'pk', None):
        return
    from employe.models import Employe
    from managers.models import Founder, Manager

    for model in (Employe, Manager, Founder):
        model.objects.filter(user=user).update(date_of_joining=joining_date)
