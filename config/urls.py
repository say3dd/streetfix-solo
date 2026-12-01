"""URL configuration for config project.

The `urlpatterns` list routes URLs to views. For more information please see:
    https://docs.djangoproject.com/en/6.1/topics/http/urls/

Examples:
Function views
    1. Add an import:  from my_app import views
    2. Add a URL to urlpatterns:  path('', views.home, name='home')
Class-based views
    1. Add an import:  from other_app.views import Home
    2. Add a URL to urlpatterns:  path('', Home.as_view(), name='home')
Including another URLconf
    1. Import the include() function: from django.urls import include, path
    2. Add a URL to urlpatterns:  path('blog/', include('blog.urls'))
"""

from django.conf import settings
from django.conf.urls.static import static
from django.contrib import admin
from django.contrib.auth.views import LogoutView
from django.urls import include, path

from employees.views import SignInView

urlpatterns = [
    path("", include("user_reports.urls", namespace="user_reports")),
    path("employees/", include("employees.urls", namespace="employees")),
    path("login/", SignInView.as_view(), name="login"),
    path("logout/", LogoutView.as_view(), name="logout"),
    path("auth/", include("allauth.urls")),
    path("site-admin/", admin.site.urls),
]

# Serve uploaded photos while developing; production needs real file storage.
urlpatterns += static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)


handler400 = "config.error_handlers.handler400"
handler403 = "config.error_handlers.handler403"
handler404 = "config.error_handlers.handler404"
handler500 = "config.error_handlers.handler500"
