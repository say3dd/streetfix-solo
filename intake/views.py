"""The public home page, a placeholder until reporting is rebuilt."""

from django.utils.decorators import method_decorator
from django.views.generic import TemplateView
from global_login_required import login_not_required


@method_decorator(login_not_required, name="dispatch")
class HomeView(TemplateView):
    """Point visitors at the staff sign-in while public reporting is offline."""

    template_name = "intake/home.html"
