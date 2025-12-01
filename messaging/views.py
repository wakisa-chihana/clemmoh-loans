from django.shortcuts import render
from django.http import JsonResponse
from .models import LoanRejectionReason
from django.contrib.auth.decorators import login_required

# Create your views here.

@login_required
def api_loan_rejection_reasons(request):
    """
    API endpoint to fetch active loan rejection reasons.
    """
    reasons = LoanRejectionReason.objects.filter(is_active=True).values('id', 'title', 'message_template')
    return JsonResponse(list(reasons), safe=False)
