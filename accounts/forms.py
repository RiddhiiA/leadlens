from django import forms
from django.contrib.auth.forms import UserCreationForm

from .models import Organization, User


class SignupForm(UserCreationForm):
    company = forms.CharField(max_length=150, label="Company name")
    first_name = forms.CharField(max_length=150, label="Your first name")
    last_name = forms.CharField(max_length=150, required=False, label="Last name")
    email = forms.EmailField()

    class Meta:
        model = User
        fields = ("company", "first_name", "last_name", "username", "email")

    def save(self, commit=True):
        org = Organization.objects.create(name=self.cleaned_data["company"])
        user = super().save(commit=False)
        user.organization = org
        user.role = User.Role.ADMIN
        user.email = self.cleaned_data["email"]
        if commit:
            user.save()
        return user


class AddMemberForm(forms.Form):
    first_name = forms.CharField(max_length=150)
    last_name = forms.CharField(max_length=150, required=False)
    username = forms.CharField(max_length=150)
    email = forms.EmailField()
    role = forms.ChoiceField(choices=User.Role.choices, initial=User.Role.EXECUTIVE)
    password = forms.CharField(widget=forms.PasswordInput, min_length=8, help_text="Share this with them; they can change it later.")

    def clean_username(self):
        u = self.cleaned_data["username"]
        if User.objects.filter(username__iexact=u).exists():
            raise forms.ValidationError("That username is taken.")
        return u
