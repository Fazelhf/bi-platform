from django.urls import include, path
from rest_framework.routers import DefaultRouter

from apps.sales2 import views, views_export, views_grades, views_ledger, views_pricing

router = DefaultRouter()
router.register("warehouses", views.WarehouseViewSet, basename="sales2-warehouse")
router.register("products", views.ProductViewSet, basename="sales2-product")
router.register("customers", views.CustomerViewSet, basename="sales2-customer")
router.register("documents", views.DocumentViewSet, basename="sales2-document")
router.register("deliveries", views.DeliveryViewSet, basename="sales2-delivery")
router.register("receipts", views.ReceiptViewSet, basename="sales2-receipt")
router.register("price-sheets", views_pricing.PriceSheetViewSet, basename="sales2-price-sheet")

urlpatterns = [
    path("settings/", views.SettingView.as_view(), name="sales2-settings"),
    path("options/", views.OptionsView.as_view(), name="sales2-options"),
    path("finance/receipts/", views.FinanceReceiptsView.as_view(), name="sales2-finance-receipts"),
    path("finance/receipts/<int:pk>/review/", views.FinanceReviewView.as_view(), name="sales2-finance-review"),
    path("price-sheets/month/", views_pricing.PriceMonthView.as_view(), name="sales2-price-month"),
    path("price-sheets/import/", views_pricing.PriceImportView.as_view(), name="sales2-price-import"),
    path("price-sheets/export/", views_pricing.PriceExportView.as_view(), name="sales2-price-export"),
    path("price-items/", views_pricing.PriceItemView.as_view(), name="sales2-price-items"),
    path("quote/", views_pricing.QuoteView.as_view(), name="sales2-quote"),
    path("accounting-costs/", views_pricing.AccountingCostView.as_view(), name="sales2-accounting-costs"),
    path("accounting-costs/import/", views_pricing.AccountingCostImportView.as_view(),
         name="sales2-accounting-costs-import"),
    path("commission/", views_pricing.CommissionView.as_view(), name="sales2-commission"),
    path("commission/approve/", views_pricing.CommissionApproveView.as_view(), name="sales2-commission-approve"),
    path("commission/override/", views_pricing.CommissionOverrideView.as_view(), name="sales2-commission-override"),
    path("commission/tiers/", views_pricing.CommissionTiersView.as_view(), name="sales2-commission-tiers"),
    path("commission/fill-workbook/", views_pricing.CommissionFillView.as_view(), name="sales2-commission-fill"),
    path("commission/export/", views_pricing.CommissionExportView.as_view(), name="sales2-commission-export"),
    path("summary/", views.SummaryView.as_view(), name="sales2-summary"),
    path("kpis/", views_grades.KpiView.as_view(), name="sales2-kpis"),
    path("analytics/", views_grades.AnalyticsView.as_view(), name="sales2-analytics"),
    path("analytics/invoices/", views_grades.AnalyticsView.as_view(list_mode=True),
         name="sales2-analytics-invoices"),
    path("analytics/detail/", views_grades.AnalyticsView.as_view(list_mode="detail"),
         name="sales2-analytics-detail"),
    path("grades/", views_grades.GradesView.as_view(), name="sales2-grades"),
    path("grades/<int:customer_id>/", views_grades.GradeSetView.as_view(), name="sales2-grade-set"),
    path("receivables/", views.ReceivablesView.as_view(), name="sales2-receivables"),
    path("receivables/wipe/", views.ReceivablesWipeView.as_view(), name="sales2-receivables-wipe"),
    path("receivables/sources/", views.ReceivablesSourcesView.as_view(), name="sales2-receivables-sources"),
    path("ledger/receivables/", views_ledger.LedgerReceivablesView.as_view(), name="sales2-ledger-receivables"),
    path("ledger/receivables/export/", views_ledger.LedgerReceivablesExportView.as_view(),
         name="sales2-ledger-receivables-export"),
    path("ledger/book-import/", views_ledger.LedgerBookImportView.as_view(), name="sales2-ledger-book-import"),
    path("ledger/accounts/ignore/", views_ledger.LedgerIgnoreView.as_view(), name="sales2-ledger-ignore"),
    path("ledger/changes/", views_ledger.LedgerChangesView.as_view(), name="sales2-ledger-changes"),
    path("ledger/changes/<int:pk>/undo/", views_ledger.LedgerUndoView.as_view(), name="sales2-ledger-undo"),
    path("ledger/preview/", views_ledger.LedgerPreviewView.as_view(), name="sales2-ledger-preview"),
    path("ledger/import/", views_ledger.LedgerImportView.as_view(), name="sales2-ledger-import"),
    path("ledger/collections-import/", views_ledger.LedgerCollectionsImportView.as_view(),
         name="sales2-ledger-collections-import"),
    path("ledger/accounts/<int:pk>/", views_ledger.LedgerAccountView.as_view(), name="sales2-ledger-account"),
    path("ledger/accounts/<int:pk>/adjustments/", views_ledger.LedgerAdjustmentsView.as_view(),
         name="sales2-ledger-adjustments"),
    path("ledger/adjustments/<int:pk>/", views_ledger.LedgerAdjustmentView.as_view(),
         name="sales2-ledger-adjustment"),
    path("ledger/customers/<int:pk>/export/", views_ledger.LedgerCustomerExportView.as_view(),
         name="sales2-ledger-customer-export"),
    path("export/<str:what>/", views_export.ExportView.as_view(), name="sales2-export"),
    path("sales-list/", views.SalesListView.as_view(), name="sales2-sales-list"),
    path("sales-list/export/", views.SalesListExportView.as_view(), name="sales2-sales-list-export"),
    path("", include(router.urls)),
]
