from django.http import HttpResponse
from django.urls import path

from apps.accounts.permissions import permission_required


@permission_required("catalog.manage")
def manage_catalog(request):
    return HttpResponse("managed")


urlpatterns = [
    path("manage/", manage_catalog, name="test-manage"),
]
