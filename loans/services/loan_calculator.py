from decimal import Decimal, ROUND_HALF_UP, InvalidOperation
from django.utils import timezone
from loans.models import InterestRateCategory, InterestRateConfig


class LoanCalculator:
    """
    Service class for calculating loan details based on configured interest rates.
    """

    @staticmethod
    def calculate(amount, duration_weeks, as_of_date=None):
        """
        Calculate loan details using configured interest rates.

        Args:
            amount (float or Decimal): The loan amount
            duration_weeks (int): Duration in weeks
            as_of_date (date, optional): Date for rate lookup (defaults to today)

        Returns:
            dict: Calculation results or error message
        """
        try:
            # Convert to Decimal for precision and normalize input types
            amount = Decimal(str(amount))
            duration_weeks = int(duration_weeks)

            if amount <= 0 or duration_weeks <= 0:
                return {
                    'success': False,
                    'error': 'Invalid amount or duration. Amount must be positive and duration must be at least 1 week.'
                }

            # Ensure we have a date for rate lookup
            if as_of_date is None:
                as_of_date = timezone.now().date()

            # Determine the category using the amount. Use the helper on InterestRateConfig
            # which iterates active categories and checks their ranges. Pass a Decimal
            # to avoid mixed-type comparison failures.
            category = InterestRateConfig.get_category_for_amount(amount)
            if not category:
                return {
                    'success': False,
                    'error': f'No loan category found for amount MWK {amount}. Please contact support.'
                }

            # Get the interest rate for the found category and requested duration
            rate = InterestRateConfig.get_rate(category, duration_weeks, as_of_date)
            if rate is None:
                return {
                    'success': False,
                    'error': f'No interest rate found for {category.label} category and {duration_weeks} weeks duration. Please contact support.'
                }

            # Keep rate as Decimal for calculations
            rate = Decimal(str(rate))

            # total_interest is calculated as a flat percentage of the principal
            # based on the configured rate for the category and the rate's duration.
            # Avoid rounding to prevent money loss - keep full precision
            total_interest = amount * rate / Decimal('100')
            total_amount = amount + total_interest
            # Use the duration corresponding to the rate we actually used when
            # splitting the repayment into weekly payments.
            # Avoid rounding weekly payment to prevent money loss
            weekly_payment = total_amount / Decimal(duration_weeks)

            return {
                'success': True,
                'category_name': category.label,
                'requested_duration_weeks': duration_weeks,
                'used_duration_weeks': duration_weeks,
                'used_exact_duration': True,
                'category_key': getattr(category, 'key', None),
                'category_id': getattr(category, 'id', None),
                'interest_rate': float(rate),
                'principal_amount': float(amount),
                'total_interest': float(total_interest.quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)),  # Round only for display
                'total_repayment': float(total_amount.quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)),  # Round only for display
                'weekly_payment': float(weekly_payment.quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)),  # Round only for display
                # Keep full precision values for internal calculations
                'total_interest_full_precision': total_interest,
                'total_repayment_full_precision': total_amount,
                'weekly_payment_full_precision': weekly_payment,
            }

        except (ValueError, TypeError, InvalidOperation) as e:
            return {
                'success': False,
                'error': f'Calculation error: {str(e)}. Please check your input values.'
            }
        except Exception as e:
            return {
                'success': False,
                'error': f'An unexpected error occurred: {str(e)}. Please try again or contact support.'
            }