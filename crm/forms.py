from django import forms

from .models import Activity, Stage


class ActivityForm(forms.Form):
    type = forms.ChoiceField(choices=[(t.value, t.label) for t in (Activity.Type.CALL, Activity.Type.WHATSAPP,
                                                                     Activity.Type.EMAIL, Activity.Type.MEETING, Activity.Type.NOTE)])
    outcome = forms.ChoiceField(required=False, choices=[("", "—")] + Activity.OUTCOMES)
    text = forms.CharField(widget=forms.Textarea(attrs={"rows": 3}), required=False)


class LeadUpdateForm(forms.Form):
    stage = forms.ChoiceField(choices=Stage.choices)
    value = forms.IntegerField(min_value=0)
    follow_up = forms.DateField(required=False, widget=forms.DateInput(attrs={"type": "date"}))
    lost_reason = forms.CharField(required=False, max_length=200)
