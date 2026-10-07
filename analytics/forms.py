import calendar
from datetime import timedelta

from django import forms
from django.utils import timezone
from printing.models import Shop


class AnalyticsFilterForm(forms.Form):
    period = forms.ChoiceField(choices=[('7d', 'Last 7 days'), ('today', 'Today'), ('30d', 'Last 30 days'), ('90d', 'Last 90 days'), ('custom', 'Custom dates')])
    start = forms.DateField(required=False, widget=forms.DateInput(attrs={'type': 'date'}))
    end = forms.DateField(required=False, widget=forms.DateInput(attrs={'type': 'date'}))
    shop = forms.ModelChoiceField(queryset=Shop.objects.all().order_by('name'), required=False, empty_label='All shops')
    audience = forms.ChoiceField(choices=[('website', 'Public & customer pages'), ('shopkeeper', 'Shopkeeper workspace')])
    mode = forms.ChoiceField(choices=[('all', 'All upload modes'), ('direct', 'Direct uploads'), ('resumable', 'Resumable uploads')])
    order = forms.ChoiceField(choices=[('files', 'Most files'), ('submissions', 'Most submissions'), ('completed', 'Most completed'), ('preparation_ms', 'Slowest preparation'), ('turnaround_ms', 'Slowest turnaround'), ('name', 'Shop name')])

    def clean(self):
        cleaned = super().clean()
        today = timezone.localdate()
        if cleaned.get('period') == 'custom':
            start, end = cleaned.get('start'), cleaned.get('end')
            if start is None or end is None:
                raise forms.ValidationError('Choose both dates for a custom period.')
        else:
            end = today
            days = {'today': 1, '7d': 7, '30d': 30, '90d': 90}.get(cleaned.get('period'), 7)
            start = end - timedelta(days=days - 1)
        month = today.year * 12 + today.month - 1 - 13
        minimum = today.replace(year=month // 12, month=month % 12 + 1, day=min(today.day, calendar.monthrange(month // 12, month % 12 + 1)[1]))
        if start > end:
            raise forms.ValidationError('The start date must be before the end date.')
        if end > today or start < minimum:
            raise forms.ValidationError('Choose a period within the last 13 months, ending today or earlier.')
        cleaned['start'], cleaned['end'] = start, end
        return cleaned
