from django import forms
from django.contrib.admin.widgets import AdminDateWidget
from users.models import User
from employe.models import Employe, EMPLOYE_CHOICES
from .models import Manager, Founder, UnifiedLeaveRequest

class ManagerAdminForm(forms.ModelForm):
    email = forms.EmailField()
    password = forms.CharField(widget=forms.PasswordInput, required=False)
    first_name = forms.CharField(max_length=30)
    last_name = forms.CharField(max_length=30)
    date_of_birth = forms.DateField(required=False, widget=AdminDateWidget(), label="Date of Birth")
    total_annual_allocated = forms.FloatField(
        required=False,
        label="Total Annual Leaves Allocated",
        help_text="Adjust total allocated annual leaves. Changing this automatically recalculates available leaves."
    )
    total_medical_allocated = forms.FloatField(
        required=False,
        label="Total Medical Leaves Allocated",
        help_text="Adjust total allocated medical leaves. Changing this automatically recalculates available medical leaves."
    )

    class Meta:
        model = Manager
        fields = [
            'department', 'designation', 'manager_id', 'founder', 'date_of_joining', 'employment_Type', 
            'reporting_manager', 'work_location', 'image', 
            'available_leaves', 'leaves_taken', 
            'available_medical_leaves', 'medical_leaves_taken', 
            'carryforward_available_leaves', 'carryforward_leaves_taken', 'carryforward_granted'
        ]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if self.instance and self.instance.pk:
            if getattr(self.instance, 'user', None):
                self.fields['email'].initial = self.instance.user.email
                self.fields['first_name'].initial = self.instance.user.first_name
                self.fields['last_name'].initial = self.instance.user.last_name
                self.fields['date_of_birth'].initial = self.instance.user.date_of_birth
            self.fields['total_annual_allocated'].initial = self.instance.total_annual_leaves
            self.fields['total_medical_allocated'].initial = self.instance.total_medical_leaves

    def clean(self):
        cleaned_data = super().clean()
        total_annual = cleaned_data.get('total_annual_allocated')
        taken_annual = cleaned_data.get('leaves_taken') or 0.0

        if total_annual is not None:
            initial_total = self.fields['total_annual_allocated'].initial
            if initial_total is None or abs(float(total_annual) - float(initial_total)) > 0.001:
                cleaned_data['available_leaves'] = max(0.0, float(total_annual) - float(taken_annual))

        total_med = cleaned_data.get('total_medical_allocated')
        taken_med = cleaned_data.get('medical_leaves_taken') or 0.0

        if total_med is not None:
            initial_med_total = self.fields['total_medical_allocated'].initial
            if initial_med_total is None or abs(float(total_med) - float(initial_med_total)) > 0.001:
                cleaned_data['available_medical_leaves'] = max(0.0, float(total_med) - float(taken_med))

        return cleaned_data

class FounderAdminForm(forms.ModelForm):
    email = forms.EmailField()
    password = forms.CharField(widget=forms.PasswordInput, required=False)
    first_name = forms.CharField(max_length=30)
    last_name = forms.CharField(max_length=30)
    date_of_birth = forms.DateField(required=False, widget=AdminDateWidget(), label="Date of Birth")

    class Meta:
        model = Founder
        fields = ['department', 'designation', 'date_of_joining', 'work_location', 'employment_Type', 'image']

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if self.instance and self.instance.pk:
            self.fields['email'].initial = self.instance.user.email
            self.fields['first_name'].initial = self.instance.user.first_name
            self.fields['last_name'].initial = self.instance.user.last_name
            self.fields['date_of_birth'].initial = self.instance.user.date_of_birth

class AddUserForm(forms.ModelForm):
    password = forms.CharField(widget=forms.PasswordInput())
    class Meta:
        model = User
        fields = ['first_name', 'last_name', 'email', 'password', 'phone_number', 'gender']

class AddEmployeModelForm(forms.ModelForm):
    class Meta:
        model = Employe
        fields = ['employe_id', 'department', 'designation', 'date_of_joining', 'employment_Type', 'work_location', 'image', 'carryforward_granted']
        widgets = {
            'date_of_joining': forms.DateInput(attrs={'type': 'date'}),
        }

class UnifiedLeaveRequestForm(forms.ModelForm):
    class Meta:
        model = UnifiedLeaveRequest
        fields = ['subject', 'start_date', 'end_date', 'leave_type', 'description', 'file', 'is_half_day', 'half_day_session']
        widgets = {
            'start_date': forms.DateInput(attrs={'type': 'date', 'class': 'half-day-start mt-1 block w-full border border-gray-300 rounded-md shadow-sm p-2 focus:ring-indigo-500 focus:border-indigo-500'}),
            'end_date': forms.DateInput(attrs={'type': 'date', 'class': 'half-day-end mt-1 block w-full border border-gray-300 rounded-md shadow-sm p-2 focus:ring-indigo-500 focus:border-indigo-500'}),
            'description': forms.Textarea(attrs={'rows': 4}),
            'is_half_day': forms.CheckboxInput(attrs={'class': 'half-day-toggle rounded border-gray-300'}),
            'half_day_session': forms.HiddenInput(),
        }

    def clean(self):
        cleaned_data = super().clean()
        is_half_day = cleaned_data.get('is_half_day')
        if is_half_day:
            if cleaned_data.get('start_date') != cleaned_data.get('end_date'):
                raise forms.ValidationError('Half-day leave must be for a single date (same start and end date).')
            if cleaned_data.get('half_day_session') not in ('AM', 'PM'):
                raise forms.ValidationError('Please select Morning or Afternoon for half-day leave.')
        else:
            cleaned_data['half_day_session'] = None
        return cleaned_data

class ManagerProfileForm(forms.ModelForm):
    first_name = forms.CharField(max_length=30, required=True)
    last_name = forms.CharField(max_length=30, required=True)
    email = forms.EmailField(required=True)
    phone_number = forms.CharField(max_length=15, required=False)
    gender = forms.ChoiceField(choices=User.GENDER_CHOICES, required=False)
    date_of_birth = forms.DateField(required=False, widget=forms.DateInput(attrs={'type': 'date'}))
    date_of_joining = forms.DateField(required=False, widget=forms.DateInput(attrs={'type': 'date'}), label="Date of Joining")
    
    # Address fields
    address_permanent_address = forms.CharField(max_length=255, required=False, label="Permanent Address")
    address_city = forms.CharField(max_length=100, required=False, label="City")
    address_country = forms.CharField(max_length=100, required=False, label="Country")
    address_pincode = forms.CharField(max_length=20, required=False, label="Pincode")

    # Emergency Contact fields
    contact_permanent_address = forms.CharField(max_length=255, required=False, label="Emergency Contact Address")
    contact_country = forms.CharField(max_length=100, required=False, label="Emergency Contact Country")
    contact_city = forms.CharField(max_length=100, required=False, label="Emergency Contact City")
    contact_pincode = forms.CharField(max_length=20, required=False, label="Emergency Contact Pincode")

    # Work Schedule fields
    work_start_time = forms.TimeField(required=False, widget=forms.TimeInput(attrs={'type': 'time'}), label="Start Time")
    work_end_time = forms.TimeField(required=False, widget=forms.TimeInput(attrs={'type': 'time'}), label="End Time")

    # Bank fields
    bank_name = forms.CharField(max_length=100, required=False)
    bank_account_number = forms.IntegerField(required=False, label="Account Number")
    bank_branch_name = forms.CharField(max_length=100, required=False)
    bank_ifsc_code = forms.CharField(max_length=20, required=False)

    class Meta:
        model = Manager
        fields = ['manager_id', 'department', 'designation', 'work_location', 'image', 'date_of_joining']

    def clean_email(self):
        email = (self.cleaned_data.get('email') or '').strip()
        if email and self.instance and self.instance.user_id:
            if User.objects.filter(email__iexact=email).exclude(pk=self.instance.user_id).exists():
                raise forms.ValidationError("This email address is already in use by another account.")
        return email

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if self.instance and self.instance.user:
            self.fields['first_name'].initial = self.instance.user.first_name
            self.fields['last_name'].initial = self.instance.user.last_name
            self.fields['email'].initial = self.instance.user.email
            self.fields['phone_number'].initial = self.instance.user.phone_number
            self.fields['gender'].initial = self.instance.user.gender
            self.fields['date_of_birth'].initial = self.instance.user.date_of_birth
            
            # Load related model data
            from .models import AddressManager, EmergencyContactManager, BenefitsManager, WorkScheduleManager
            
            address = AddressManager.objects.filter(manager=self.instance).first()
            if address:
                self.fields['address_permanent_address'].initial = address.Permanent_address
                self.fields['address_city'].initial = address.city
                self.fields['address_country'].initial = address.country
                self.fields['address_pincode'].initial = address.pincode

            contact = EmergencyContactManager.objects.filter(manager=self.instance).first()
            if contact:
                self.fields['contact_permanent_address'].initial = contact.Permanent_address
                self.fields['contact_country'].initial = contact.country
                self.fields['contact_city'].initial = contact.city
                self.fields['contact_pincode'].initial = contact.pincode

            benefits = BenefitsManager.objects.filter(manager=self.instance).first()
            if benefits:
                self.fields['bank_name'].initial = benefits.bank_name
                self.fields['bank_account_number'].initial = benefits.account_number
                self.fields['bank_branch_name'].initial = benefits.branch_name
                self.fields['bank_ifsc_code'].initial = benefits.ifsc_code

            work = WorkScheduleManager.objects.filter(manager=self.instance).first()
            if work:
                self.fields['work_start_time'].initial = work.start_time
                self.fields['work_end_time'].initial = work.end_time
