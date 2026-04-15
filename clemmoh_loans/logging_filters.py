"""
Custom logging filters to suppress or enhance logging of specific events.
"""
import logging


class IgnoreBrokenPipeFilter(logging.Filter):
    """
    Filter that ignores BrokenPipeError and ConnectionError exceptions
    to prevent noisy error logs when clients disconnect abruptly.
    """

    def filter(self, record):
        # Suppress logs related to broken pipes and connection errors
        if record.exc_info:
            exc_type, exc_value, exc_tb = record.exc_info
            if exc_type and (
                issubclass(exc_type, BrokenPipeError) or
                issubclass(exc_type, ConnectionError)
            ):
                return False
        
        # Check message for broken pipe references
        if 'Broken pipe' in str(record.getMessage()):
            return False
        if 'ConnectionError' in str(record.getMessage()):
            return False
        
        return True
