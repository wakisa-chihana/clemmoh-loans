from django import template

register = template.Library()

@register.simple_tag
def clear_penalty_results():
    """
    Template tag to clear penalty processing results from session.
    This should be called after displaying the results.
    """
    # This will be handled in the view, but we need the tag for the template
    pass