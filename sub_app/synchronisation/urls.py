from django.urls import path
from .views import receive, status, configure

urlpatterns = [path('', receive, name='synchronisation-receive'),
               path('statut/', status, name='synchronisation-status'),
               path('connexion/', configure, name='synchronisation-configure')]
