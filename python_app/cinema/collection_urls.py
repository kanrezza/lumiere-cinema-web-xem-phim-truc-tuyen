from django.urls import path

from .views.collections import collection_detail, collections

urlpatterns = [
    path('', collections, name='collections'),
    path('<slug:slug>/', collection_detail, name='collection'),
]
