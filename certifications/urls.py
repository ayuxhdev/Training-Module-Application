from django.urls import path

from . import views


app_name = "certifications"

urlpatterns = [
    path("", views.certificate_list, name="certificate-list"),
    path("<int:pk>/", views.certificate_detail, name="certificate-detail"),
    path("<int:pk>/revoke/", views.revoke_certificate, name="certificate-revoke"),
    path("<int:pk>/print/", views.print_credential, name="certificate-print"),
    path("<int:pk>/pdf/", views.download_credential, name="certificate-pdf"),
    path("assignments/<int:assignment_pk>/claim/", views.claim_certificate, name="certificate-claim"),
    path("signatures/", views.certificate_signatories, name="certificate-signatories"),
    path("signatures/upload/", views.upload_certificate_design, name="certificate-signature-upload"),
    path("signatures/<int:pk>/activate/", views.set_certificate_design, name="certificate-design-activate"),
    path("signatures/deactivate/", views.set_certificate_design, name="certificate-design-deactivate"),
]