"""
Commission Service Module

Handles commission creation and awarding for loan approvals and repayments.
"""

import logging
from decimal import Decimal
from django.utils import timezone
from django.core.mail import send_mail
from django.template.loader import render_to_string
from django.utils.html import strip_tags
from django.conf import settings

logger = logging.getLogger(__name__)


class CommissionService:
    """Service class for managing loan commissions."""
    
    @staticmethod
    def create_commission_on_approval(loan):
        """
        Create a LoanCommission record when a loan is approved.
        Uses the active commission configuration at the time of approval.
        
        Args:
            loan: The Loan instance that was approved
            
        Returns:
            LoanCommission instance or None if creation failed
        """
        from loans.models import LoanCommission, CommissionConfiguration
        
        try:
            # Ensure loan has an admin assigned
            if not loan.admin:
                logger.warning(f"Cannot create commission for loan {loan.id} - no admin assigned")
                return None
            
            # Check if commission already exists for this loan
            existing_commission = LoanCommission.objects.filter(loan=loan, admin=loan.admin).first()
            if existing_commission:
                logger.warning(f"Commission already exists for loan {loan.id}")
                return existing_commission
            
            # Get active commission percentage
            percentage = CommissionConfiguration.get_active_percentage(as_of_date=loan.approved_at.date() if loan.approved_at else None)
            
            if percentage == Decimal('0.00'):
                logger.warning(f"No active commission configuration found for loan {loan.id} approval date")
                return None
            
            # Calculate commission amount: loan_amount × (percentage / 100)
            commission_amount = loan.amount * (percentage / Decimal('100'))
            
            # Create the commission record
            commission = LoanCommission.objects.create(
                loan=loan,
                admin=loan.admin,
                amount=commission_amount,
                percentage_used=percentage,
                calculated_at=timezone.now(),
                awarded=False,
                notes=f"Commission calculated at loan approval for {loan.amount} at {percentage}%"
            )
            
            logger.info(f"✓ Commission created for Loan #{loan.id}")
            logger.info(f"   Amount: MWK {commission_amount:,.2f}")
            logger.info(f"   Percentage: {percentage}%")
            logger.info(f"   Admin: {loan.admin.email}")
            
            return commission
            
        except Exception as e:
            logger.error(f"✗ Error creating commission for loan {loan.id}: {str(e)}")
            import traceback
            logger.error(f"Traceback: {traceback.format_exc()}")
            return None
    
    @staticmethod
    def award_commission_on_repayment(loan):
        """
        Award the commission for a loan that has been fully repaid.
        Sets awarded=True and awarded_at on the LoanCommission record.
        
        Args:
            loan: The Loan instance that was marked as paid
            
        Returns:
            bool: True if commission was awarded, False otherwise
        """
        from loans.models import LoanCommission
        
        try:
            # Find the commission record for this loan
            commission = LoanCommission.objects.filter(
                loan=loan,
                awarded=False  # Only award if not already awarded
            ).first()
            
            if not commission:
                logger.warning(f"No pending commission found for loan {loan.id}")
                return False
            
            # Award the commission
            commission.awarded = True
            commission.awarded_at = timezone.now()
            commission.save(update_fields=['awarded', 'awarded_at'])
            
            logger.info(f"✓ Commission awarded for Loan #{loan.id}")
            logger.info(f"   Amount: MWK {commission.amount:,.2f}")
            logger.info(f"   Admin: {commission.admin.email}")
            logger.info(f"   Awarded at: {commission.awarded_at}")
            
            # Send notification email (the signal will handle this, but we can log success here)
            return True
            
        except Exception as e:
            logger.error(f"✗ Error awarding commission for loan {loan.id}: {str(e)}")
            import traceback
            logger.error(f"Traceback: {traceback.format_exc()}")
            return False
