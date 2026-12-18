from django.urls import path
from . import views

urlpatterns = [
    path("api_service/", views.api_service_list, name="api_service_list"),
    path("tv/add/", views.add_tv, name="add_tv"),
    path("tv/<int:pk>/schedule/", views.schedule, name="schedule"),
    path("tv/<int:pk>/edit/", views.add_tv, name="edit_tv"),
    path("tv/<int:pk>/send/", views.send, name="send"),
    path("transfer/<int:pk>/resolve/", views.resolve, name="resolve"),
    path("tv/", views.tv_list, name="tv_list"),
    path("tv/<int:pk>/catalog/", views.catalog_action, name="catalog_action"),
    path("photos/", views.downloaded_photos, name="downloaded_photos"),
    path("photos/<int:pk>/image/", views.image, name="image"),
]
