from django.urls import include, path
from rest_framework.routers import DefaultRouter

from apps.core import views, views_push

router = DefaultRouter()
router.register("formulas", views.FormulaViewSet)
router.register("audit-logs", views.AuditLogViewSet)
router.register("notifications", views.NotificationViewSet, basename="notification")

urlpatterns = [
    path("site-settings/", views.SiteSettingView.as_view(), name="site-settings"),
    path("site-settings/music/<str:theme>/", views.SeasonalMusicView.as_view(), name="seasonal-music"),
    path("site-settings/image/<str:theme>/", views.SeasonalImageView.as_view(), name="seasonal-image"),
    path("overview/", views.ExecutiveOverviewView.as_view(), name="executive-overview"),
    path("trend/", views.ExecutiveTrendView.as_view(), name="executive-trend"),
    path("export/", views.DashboardExportView.as_view(), name="dashboard-export"),
    path("export/chart/", views.ChartExportView.as_view(), name="chart-export"),
    path("push/", views_push.PushView.as_view(), name="push"),
    path("push/test/", views_push.PushTestView.as_view(), name="push-test"),
    path("", include(router.urls)),
]
