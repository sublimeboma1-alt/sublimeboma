from django.urls import path
from .views import receive, status

urlpatterns = [path('', receive, name='synchronisation-receive'),
               path('statut/', status, name='synchronisation-status')]
