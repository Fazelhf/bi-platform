from django.urls import path

from apps.orders import views as v

urlpatterns = [
    path("me/", v.MeView.as_view()),
    path("options/", v.OptionsView.as_view()),
    path("products/", v.ProductsView.as_view()),
    path("customers/", v.CustomersView.as_view()),
    path("summary/", v.SummaryView.as_view()),
    path("report/", v.ReportView.as_view()),
    path("report/excel/", v.ReportView.as_view(excel=True)),
    path("inbox/", v.InboxView.as_view()),
    path("sheets/", v.SheetListView.as_view()),
    path("sheets/<int:pk>/", v.SheetDetailView.as_view()),
    path("sheets/<int:pk>/submit/", v.SubmitView.as_view()),
    path("decide/", v.DecideView.as_view()),
    path("lines/", v.LineListView.as_view()),
    path("lines/<int:pk>/cancel/", v.LineCancelView.as_view()),
    path("lines/<int:pk>/supply/", v.LineSupplyView.as_view()),
    path("lines/<int:pk>/produced/", v.LineProducedView.as_view()),
    path("jobs/", v.JobListView.as_view()),
    path("jobs/<int:pk>/<str:action>/", v.JobActionView.as_view()),
    path("dispatches/", v.DispatchListView.as_view()),
    path("dispatches/<int:pk>/<str:action>/", v.DispatchActionView.as_view()),
]
