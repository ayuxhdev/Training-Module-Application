"""
URL configuration for config project.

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
from django.contrib import admin
from django.urls import include, path
from .health import live, ReadinessView

urlpatterns = [
    path('health/live/', live, name='health-live'),
    path('health/ready/', ReadinessView.as_view(), name='health-ready'),
    path('admin/', admin.site.urls),
    path('audit/', include('audit.urls')),
    path('', include('reports.urls')),
    path('accounts/', include('accounts.urls')),
    path('', include('organization.urls')),
    path('development/competencies/', include('organization.competency_urls')),
    path('development/', include('organization.development_urls')),
    path('training-operations/', include('training.delivery_urls')),
    path('', include('training.urls')),
    path('', include('assessments.urls')),
    path('notifications/', include('notifications.urls')),
    path('certificates/', include('certifications.urls')),
    path('api/', include('api.urls')),
]
