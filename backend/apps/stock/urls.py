from django.urls import path

from . import views as v

urlpatterns = [
    path("", v.HomeView.as_view()),
    path("switch/", v.SwitchView.as_view()),
    path("options/", v.OptionsView.as_view()),
    path("check/", v.CheckView.as_view()),
    path("receive/", v.ReceiveView.as_view()),
    path("moves/", v.MovesView.as_view()),
    path("attention/", v.AttentionView.as_view()),
    path("items/<int:pk>/", v.ItemView.as_view()),
    path("lots/<int:pk>/<str:action>/", v.LotView.as_view()),
    path("loads/<int:pk>/", v.LoadView.as_view()),
    path("loads/<int:pk>/<str:action>/", v.LoadView.as_view()),
    path("stores/<str:store>/live/", v.LiveView.as_view()),
]
