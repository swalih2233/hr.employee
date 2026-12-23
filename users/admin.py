from django import forms
from django.contrib import admin
from django.contrib.admin.widgets import AdminDateWidget

from common.utils import (
    assign_manager_to_user,
    format_user_manager_label,
    get_assigned_manager_user,
    get_user_joining_date,
    sync_user_joining_date,
)
from .models import User, OTP


class UserManagerChoiceField(forms.ModelChoiceField):
    """Display every User with their role (Founder / Manager / Employee / User)."""

    def label_from_instance(self, obj):
        return format_user_manager_label(obj)


class UserAdminForm(forms.ModelForm):
    assigned_manager = UserManagerChoiceField(
        queryset=User.objects.none(),
        required=False,
        label="Manager",
        help_text="Select any user (including a Founder, Manager, or Employee) as this person's manager. Leave requests & actions go to them with Founders in CC.",
    )
    date_of_joining = forms.DateField(
        required=False,
        widget=AdminDateWidget(),
        label="Joining Date",
        help_text="Set or update the Joining Date across this user's Employee, Manager, and Founder profiles.",
    )

    class Meta:
        model = User
        fields = [
            'password', 'last_login', 'is_superuser', 'groups', 'user_permissions',
            'first_name', 'last_name', 'is_staff', 'is_active', 'date_joined',
            'username', 'email', 'gender', 'phone_number', 'date_of_birth',
            'date_of_joining', 'is_manager', 'is_employee', 'assigned_manager', 'employee',
        ]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        qs = User.objects.filter(is_active=True).order_by('email')
        if self.instance and self.instance.pk:
            qs = qs.exclude(pk=self.instance.pk)
            self.fields['assigned_manager'].initial = get_assigned_manager_user(self.instance)
            self.fields['date_of_joining'].initial = get_user_joining_date(self.instance)
        self.fields['assigned_manager'].queryset = qs


class CustomUserAdmin(admin.ModelAdmin):
    form = UserAdminForm
    list_display = (
        'email', 'first_name', 'last_name', 'get_manager_display',
        'get_joining_date_display', 'is_manager', 'is_employee', 'is_active',
    )
    search_fields = ('email', 'username', 'first_name', 'last_name')
    list_filter = ('is_manager', 'is_employee', 'is_active', 'is_superuser')

    def get_joining_date_display(self, obj):
        doj = get_user_joining_date(obj)
        return doj.strftime('%d %b %Y') if doj else "—"
    get_joining_date_display.short_description = "Joined"

    def get_manager_display(self, obj):
        mgr_user = get_assigned_manager_user(obj)
        if mgr_user:
            return format_user_manager_label(mgr_user)
        return "—"
    get_manager_display.short_description = "Manager"

    def save_model(self, request, obj, form, change):
        super().save_model(request, obj, form, change)
        if 'assigned_manager' in form.changed_data:
            assign_manager_to_user(obj, form.cleaned_data.get('assigned_manager'))
        if 'date_of_joining' in form.changed_data:
            sync_user_joining_date(obj, form.cleaned_data.get('date_of_joining'))


admin.site.register(User, CustomUserAdmin)
