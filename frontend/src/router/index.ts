import { createRouter, createWebHistory } from "vue-router";
import { useAuthStore } from "@/stores/auth";

/** Where a user lands after login, by department (CEO → overview). */
/**
 * The departments whose people work in CRM. Mirrors
 * `apps.crm.views.CRM_DEPARTMENTS`; the API is the enforcement and this is
 * only so a URL does not land someone on an error page.
 */
const CRM_DEPARTMENTS = new Set(["sales_team", "sales_b2b", "sales_org"]);

/** Supervises rather than sells — see `apps.crm.views.is_crm_manager`. */
function isCrmManager(auth: { me: { role?: string; is_superuser?: boolean } | null }): boolean {
  return !!(
    auth.me?.is_superuser
    || (auth.me?.role && ["executive", "manager"].includes(auth.me.role))
  );
}

/** مدیر سیستم — see `apps.crm.views.is_system_admin`. */
function isSystemAdmin(auth: { me: { role?: string; is_superuser?: boolean } | null }): boolean {
  return !!(auth.me?.is_superuser || auth.me?.role === "admin");
}

/** Who works مطالبات (apps.sales2.permissions.can_manage_ledger). */
export function canWorkLedger(auth: { me: { role?: string; is_superuser?: boolean; department?: string } | null }): boolean {
  return isSystemAdmin(auth) || (auth.me?.department === "finance" && auth.me?.role !== "viewer");
}

export function homeRouteFor(department: string): string {
  switch (department) {
    case "production":
      return "production-entry";
    case "support":
      return "orders-home";
    case "sales_org":
      return "sales-org-dashboard";
    case "sales_team":
      return "sales-dashboard";
    case "sales_b2b":
      return "sales-b2b-dashboard";
    case "finance":
      return "finance-cash-entry";
    case "commercial":
      return "commercial-dashboard";
    default:
      return "overview"; // CEO / admin
  }
}

/**
 * Every section's manager-composed board.
 *
 * One component, one route per section — rather than a single `/reports/:id` —
 * so each page keeps the exact guard its section already has. The report of a
 * section must not be reachable by anyone the section itself is not.
 */
const BOARD_SECTIONS: { path: string; section: string; meta: Record<string, unknown> }[] = [
  { path: "reports/overview", section: "overview", meta: { module: "overview", executive: true } },
  { path: "reports/sales", section: "sales_team", meta: { module: "sales_team", salesChannel: "team" } },
  { path: "reports/sales-org", section: "sales_org", meta: { module: "sales_org", salesChannel: "organizational" } },
  { path: "reports/sales-b2b", section: "sales_b2b", meta: { module: "sales_b2b", salesChannel: "b2b" } },
  { path: "reports/production", section: "production", meta: { module: "production" } },
  { path: "reports/finance", section: "finance", meta: { module: "finance_cash", finance: true } },
  { path: "reports/commercial", section: "commercial", meta: { module: "commercial", commercial: true } },
  { path: "reports/commercial-foreign", section: "commercial_foreign", meta: { module: "foreign", commercial: true } },
  { path: "reports/crm", section: "crm", meta: { module: "crm", crm: true } },
];

/** `sales_team` → `board-sales-team`, the name the sidebar links to. */
export function boardRouteFor(section: string): string {
  return `board-${section.replace(/_/g, "-")}`;
}

const boardRoutes = BOARD_SECTIONS.map((b) => ({
  path: b.path,
  name: boardRouteFor(b.section),
  component: () => import("@/views/BoardView.vue"),
  props: { section: b.section },
  meta: b.meta,
}));

const router = createRouter({
  history: createWebHistory(),
  routes: [
    { path: "/login", name: "login", component: () => import("@/views/LoginView.vue") },
    // Two ways in that don't need the password — both end in a signed-in
    // session, so the guard below treats them exactly like /login.
    {
      path: "/login-otp",
      name: "login-otp",
      component: () => import("@/views/OtpLoginView.vue"),
    },
    {
      path: "/forgot-password",
      name: "forgot-password",
      component: () => import("@/views/ForgotPasswordView.vue"),
    },
    // A printed document has no sidebar: it is the page that goes to the
    // customer, so it sits outside the app shell.
    {
      path: "/sales2/print/:id",
      name: "sales2-print",
      component: () => import("@/views/sales2/DocumentPrintView.vue"),
      meta: { requiresAuth: true, adminPanel: true },
    },
    {
      path: "/orders/print/:id",
      name: "orders-print",
      component: () => import("@/views/orders/OrderPrintView.vue"),
      meta: { requiresAuth: true, module: "orders" },
    },
    {
      path: "/orders/production/print",
      name: "orders-plan-print",
      component: () => import("@/views/orders/PlanPrintView.vue"),
      meta: { requiresAuth: true, module: "production_plan" },
    },
    // فروش ۲ — its own workspace, like CRM: its shell replaces AppShell's
    // sidebar with a rail of its own pages. `adminPanel` is the guard, the
    // same rule the API applies (apps.sales2.permissions).
    {
      path: "/sales2",
      component: () => import("@/components/sales2/Sales2Shell.vue"),
      meta: { requiresAuth: true, adminPanel: true, module: "sales2" },
      children: [
        {
          path: "",
          name: "sales2-dashboard",
          component: () => import("@/views/sales2/Sales2DashboardView.vue"),
        },
        {
          path: "proformas",
          name: "sales2-proformas",
          component: () => import("@/views/sales2/DocumentsView.vue"),
          props: { kind: "proforma" },
        },
        {
          path: "invoices",
          name: "sales2-invoices",
          component: () => import("@/views/sales2/DocumentsView.vue"),
          props: { kind: "invoice" },
        },
        {
          path: "returns",
          name: "sales2-returns",
          component: () => import("@/views/sales2/DocumentsView.vue"),
          props: { kind: "return" },
        },
        {
          path: "documents/new/:kind",
          name: "sales2-document-new",
          component: () => import("@/views/sales2/DocumentEditorView.vue"),
        },
        {
          path: "documents/:id",
          name: "sales2-document",
          component: () => import("@/views/sales2/DocumentEditorView.vue"),
        },
        {
          path: "deliveries",
          name: "sales2-deliveries",
          component: () => import("@/views/sales2/DeliveriesView.vue"),
        },
        {
          path: "receipts",
          name: "sales2-receipts",
          component: () => import("@/views/sales2/ReceiptsView.vue"),
        },
        {
          path: "receivables",
          name: "sales2-receivables",
          component: () => import("@/views/sales2/ReceivablesView.vue"),
        },
        {
          path: "grades",
          name: "sales2-grades",
          component: () => import("@/views/sales2/GradesView.vue"),
        },
        {
          path: "commission",
          name: "sales2-commission",
          component: () => import("@/views/sales2/CommissionView.vue"),
        },
        {
          path: "price-list",
          name: "sales2-price-list",
          component: () => import("@/views/sales2/PriceListView.vue"),
        },
        // «فی حسابداری» lives on the کالاها page now; old links still land.
        { path: "accounting-costs", redirect: { name: "sales2-products" } },
        {
          path: "customers",
          name: "sales2-customers",
          component: () => import("@/views/sales2/CustomersView.vue"),
        },
        {
          path: "customers/:id",
          name: "sales2-customer",
          component: () => import("@/views/sales2/CustomerDetailView.vue"),
        },
        {
          path: "products",
          name: "sales2-products",
          component: () => import("@/views/sales2/ProductsView.vue"),
        },
        {
          path: "sales-list",
          name: "sales2-sales-list",
          component: () => import("@/views/sales2/SalesListView.vue"),
        },
        {
          path: "settings",
          name: "sales2-settings",
          component: () => import("@/views/sales2/SettingsView.vue"),
        },
      ],
    },
    {
      path: "/",
      component: () => import("@/components/AppShell.vue"),
      meta: { requiresAuth: true },
      children: [
        {
          // Dynamic home: CEO -> overview, each manager -> their entry page.
          path: "",
          name: "home",
          redirect: () => ({ name: homeRouteFor(useAuthStore().department) }),
        },

        // --- CEO dashboards (read-only) ---
        {
          path: "overview",
          name: "overview",
          component: () => import("@/views/OverviewView.vue"),
          meta: { module: "overview", executive: true }, // company-wide view — CEO/admin only
        },
        {
          // تحلیل هوشمند — the CEO and department managers; each reads only the
          // sections they already may (the API scopes it the same way).
          path: "insights",
          name: "insights",
          component: () => import("@/views/InsightsView.vue"),
          meta: { module: "insights", analyst: true },
        },
        {
          path: "sales",
          name: "sales-dashboard",
          component: () => import("@/views/SalesDashboardView.vue"),
          meta: { module: "sales_team", salesChannel: "team" },
          props: { channel: "team", title: "داشبورد فروش همکار" },
        },
        {
          path: "sales-org",
          name: "sales-org-dashboard",
          component: () => import("@/views/SalesDashboardView.vue"),
          meta: { module: "sales_org", salesChannel: "organizational" },
          props: { channel: "organizational", title: "داشبورد فروش بانکی" },
        },
        {
          path: "sales-b2b",
          name: "sales-b2b-dashboard",
          component: () => import("@/views/SalesDashboardView.vue"),
          meta: { module: "sales_b2b", salesChannel: "b2b" },
          props: { channel: "b2b", title: "داشبورد فروش B2B" },
        },
        {
          path: "production",
          name: "production-dashboard", meta: { module: "production" },
          component: () => import("@/views/ProductionDashboardView.vue"),
        },
        {
          // Targets are the CEO's to set; managers only ever read them.
          path: "targets",
          name: "targets",
          component: () => import("@/views/TargetsView.vue"),
          meta: { module: "targets", executive: true },
        },

        // استقرار تیمیار — management's dossier on the rollout. The API
        // (apps.teamyar.views.TeamyarAccess) applies the same rule.
        {
          path: "teamyar",
          name: "teamyar",
          component: () => import("@/views/TeamyarView.vue"),
          meta: { module: "teamyar", teamyar: true },
        },

        // --- Manager-composed reports, one per section ---
        ...boardRoutes,

        // --- CRM (فروش همکار) — locked demo ---
        // --- Department manager entry (department-guarded) ---
        {
          path: "sales/entry",
          name: "sales-entry",
          component: () => import("@/views/SalesInputView.vue"),
          props: { channel: "team", title: "ورود اطلاعات فروش همکار" },
          meta: { module: "sales_team", department: "sales_team" },
        },
        {
          path: "sales-org/entry",
          name: "sales-org-entry",
          component: () => import("@/views/SalesInputView.vue"),
          props: { channel: "organizational", title: "ورود اطلاعات فروش بانکی" },
          meta: { module: "sales_org", department: "sales_org" },
        },
        {
          path: "sales-b2b/entry",
          name: "sales-b2b-entry",
          component: () => import("@/views/SalesInputView.vue"),
          props: { channel: "b2b", title: "ورود اطلاعات فروش B2B" },
          meta: { module: "sales_b2b", department: "sales_b2b" },
        },
        {
          path: "production/entry",
          name: "production-entry",
          component: () => import("@/views/ProductionInputView.vue"),
          meta: { module: "production_entry", department: "production" },
        },

        // --- مالی: cash in / cash out, and the credit behind some of it ---
        {
          path: "finance/cash",
          name: "finance-cash-report",
          component: () => import("@/views/finance/CashReportView.vue"),
          meta: { module: "finance_cash", finance: true },
        },
        {
          // The averages, which are a treasury tool rather than a company
          // figure — see the note on TreasuryView.
          path: "finance/treasury",
          name: "finance-treasury",
          component: () => import("@/views/finance/TreasuryView.vue"),
          meta: { module: "finance_cash", finance: true },
        },
        {
          path: "finance/entry",
          name: "finance-cash-entry",
          component: () => import("@/views/finance/CashEntryView.vue"),
          meta: { module: "finance_cash", finance: true },
        },
        {
          // مطالبات, finance's working page: آرپا's books, finance's corrections
          // (اصلاح حسابدار), the ignore list and undo. فروش ۲ has the same
          // figures as charts, to read.
          path: "finance/receivables",
          name: "finance-receivables",
          component: () => import("@/views/finance/ReceivablesWorkView.vue"),
          meta: { ledger: true },
        },
        // --- بودجه: expected against actual, actuals read from the cash ledger ---
        {
          path: "finance/budget",
          name: "finance-budget",
          component: () => import("@/views/finance/BudgetDashboardView.vue"),
          meta: { module: "finance_budget", finance: true },
        },
        {
          path: "finance/budget/plan",
          name: "finance-budget-plan",
          component: () => import("@/views/finance/BudgetPlanView.vue"),
          // The CEO's: finance reports against the plan, it does not set it.
          meta: { module: "finance_budget", finance: true, executive: true },
        },
        {
          path: "finance/budget/variance",
          name: "finance-budget-variance",
          component: () => import("@/views/finance/BudgetVarianceView.vue"),
          meta: { module: "finance_budget", finance: true },
        },
        {
          // Receipts sales recorded, waiting for finance to confirm the money
          // arrived. Admins only for now, like پورسانت: hidden from the
          // finance department until فروش ۲ is opened to it.
          path: "finance/sales-receipts",
          name: "finance-sales-receipts",
          component: () => import("@/views/finance/SalesReceiptsReviewView.vue"),
          meta: { adminPanel: true, module: "sales_receipts" },
        },
        {
          // پورسانت, finance's side of it. The same page as in فروش ۲, and
          // admins only until it is opened to the finance department.
          path: "finance/commission",
          name: "finance-commission",
          component: () => import("@/views/sales2/CommissionView.vue"),
          meta: { adminPanel: true, module: "commission" },
        },
        {
          path: "finance/budget/actuals",
          name: "finance-budget-actuals",
          component: () => import("@/views/finance/BudgetActualsView.vue"),
          meta: { module: "finance_budget", finance: true },
        },

        // --- بازرگانی داخلی: buying the factory's consumables ---
        {
          path: "commercial",
          name: "commercial-dashboard",
          component: () => import("@/views/commercial/CommercialDashboardView.vue"),
          meta: { module: "commercial", commercial: true },
        },
        {
          // Both halves in tables, for review rather than for reacting.
          path: "commercial/report",
          name: "commercial-full-report",
          component: () => import("@/views/commercial/CommercialFullReportView.vue"),
          meta: { module: "commercial", commercial: true },
        },
        {
          path: "commercial/materials",
          name: "commercial-materials",
          component: () => import("@/views/commercial/MaterialsView.vue"),
          meta: { module: "commercial", commercial: true, commercialOnly: true },
        },
        {
          path: "commercial/materials/:id",
          name: "commercial-material",
          component: () => import("@/views/commercial/MaterialDetailView.vue"),
          meta: { module: "commercial", commercial: true, commercialOnly: true },
        },
        {
          path: "commercial/suppliers",
          name: "commercial-suppliers",
          component: () => import("@/views/commercial/SuppliersView.vue"),
          meta: { module: "commercial", commercial: true, commercialOnly: true },
        },
        {
          path: "commercial/suppliers/:id",
          name: "commercial-supplier",
          component: () => import("@/views/commercial/SupplierDetailView.vue"),
          meta: { module: "commercial", commercial: true, commercialOnly: true },
        },
        {
          path: "commercial/requests",
          name: "commercial-requests",
          component: () => import("@/views/commercial/RequestsView.vue"),
          meta: { module: "commercial", commercial: true, commercialOnly: true },
        },
        {
          path: "commercial/requests/:id",
          name: "commercial-request",
          component: () => import("@/views/commercial/RequestDetailView.vue"),
          meta: { module: "commercial", commercial: true, commercialOnly: true },
        },
        {
          path: "commercial/samples",
          name: "commercial-samples",
          component: () => import("@/views/commercial/SamplesView.vue"),
          meta: { module: "commercial", commercial: true, commercialOnly: true },
        },
        {
          path: "commercial/orders",
          name: "commercial-orders",
          component: () => import("@/views/commercial/OrdersView.vue"),
          meta: { module: "commercial", commercial: true, commercialOnly: true },
        },

        // --- بازرگانی خارجی: the import pipeline and the waiting in it ---
        // Organised by what a file needs, not by which stage table it sits in.
        {
          path: "commercial/foreign",
          name: "foreign-dashboard",
          component: () => import("@/views/commercial/ForeignDashboardView.vue"),
          meta: { module: "foreign", foreign: true },
        },
        {
          path: "commercial/foreign/workbench",
          name: "foreign-workbench",
          component: () => import("@/views/commercial/WorkbenchView.vue"),
          meta: { module: "foreign", foreign: true, foreignOnly: true },
        },
        {
          path: "commercial/foreign/orders",
          name: "foreign-orders",
          component: () => import("@/views/commercial/ForeignOrdersView.vue"),
          meta: { module: "foreign", foreign: true, foreignOnly: true },
        },
        {
          path: "commercial/foreign/orders/:id",
          name: "foreign-order",
          component: () => import("@/views/commercial/ForeignOrderDetailView.vue"),
          meta: { module: "foreign", foreign: true, foreignOnly: true },
        },
        {
          path: "commercial/foreign/cargo",
          name: "foreign-shipments",
          component: () => import("@/views/commercial/ShipmentsView.vue"),
          meta: { module: "foreign", foreign: true, foreignOnly: true },
        },
        {
          path: "commercial/foreign/payments",
          name: "foreign-payments",
          component: () => import("@/views/commercial/PaymentsView.vue"),
          meta: { module: "foreign", foreign: true, foreignOnly: true },
        },
        {
          path: "commercial/foreign/history",
          name: "foreign-history",
          component: () => import("@/views/commercial/ForeignHistoryView.vue"),
          meta: { module: "foreign", foreign: true, foreignOnly: true },
        },

        // --- a department's team, read from منابع انسانی ---
        {
          path: "roster",
          name: "roster",
          component: () => import("@/views/RosterView.vue"),
          meta: { module: "roster", roster: true },
        },

        // --- منابع انسانی: the chart everything else reads; management only ---
        {
          path: "hr",
          name: "hr-chart",
          component: () => import("@/views/hr/HrChartView.vue"),
          meta: { module: "hr", hr: true },
        },
        {
          path: "hr/people",
          name: "hr-people",
          component: () => import("@/views/hr/HrPeopleView.vue"),
          meta: { module: "hr", hr: true },
        },

        // --- Approval inbox (کارتابل) — anyone who can approve ---
        {
          path: "inbox",
          name: "inbox",
          component: () => import("@/views/InboxView.vue"),
          meta: { module: "inbox", approver: true },
        },

        // --- سفارش و تولید: the order form, its signatures, the factory, dispatch ---
        { path: "orders", name: "orders-home", component: () => import("@/views/orders/OrdersHomeView.vue"), meta: { module: "orders" } },
        { path: "orders/new", name: "orders-new", component: () => import("@/views/orders/OrderFormView.vue"), meta: { module: "orders" } },
        { path: "orders/report", name: "orders-report", component: () => import("@/views/orders/OrdersReportView.vue"), meta: { module: "orders" } },
        { path: "orders/sheets/:id", name: "orders-sheet", component: () => import("@/views/orders/OrderSheetView.vue"), meta: { module: "orders" } },
        { path: "orders/sheets/:id/edit", name: "orders-edit", component: () => import("@/views/orders/OrderFormView.vue"), meta: { module: "orders" } },
        { path: "stock", name: "stock", component: () => import("@/views/stock/StockView.vue"), meta: { module: "stock" } },
        { path: "orders/production", name: "orders-production", component: () => import("@/views/orders/ProductionPlanView.vue"), meta: { module: "production_plan" } },

        // --- Collaboration: chat, notes, team, profiles ---
        { path: "profile", name: "profile-me", component: () => import("@/views/ProfileView.vue") },
        // Everyone's own account security (two-step login) — not the admin panel.
        { path: "security", name: "security", component: () => import("@/views/SecurityView.vue") },
        { path: "profile/:id", name: "profile", component: () => import("@/views/ProfileView.vue") },
        // A tapped system notification: marks it read and opens its page.
        { path: "notification/:id(\\d+)", name: "notification", props: true, component: () => import("@/views/NotificationView.vue") },

        // --- Site settings (appearance + KPI formulas) — CEO's own controls.
        // User/role/data administration lives in the Admin Panel instead.
        {
          path: "settings",
          name: "settings",
          component: () => import("@/views/admin/SettingsView.vue"),
          meta: { executive: true },
        },
      ],
    },

    // ================= Admin Panel =================
    // A separate application area with its own shell, reachable only by
    // administrators. The CEO and ordinary users are redirected home.
    // ===== CRM — its own workspace =====
    // Mounted outside AppShell on purpose: a salesperson lives in here and
    // never opens تولید or نقدینگی, and CRM is six places you switch between
    // rather than one of twenty sections you pick. Its shell gives the page
    // the full width and puts the way out in a fixed corner.
    {
      path: "/crm",
      component: () => import("@/components/crm/CrmShell.vue"),
      meta: { requiresAuth: true, crm: true, module: "crm" },
      children: [
        {
          path: "today",
          name: "crm-today",
          component: () => import("@/views/crm/TodayView.vue"),
        },
        {
          // The dashboard is the landing page. A separate «میز کار» was tried
          // and removed: this dataset is a sixteen-month history, so every
          // outstanding follow-up in it is a year old, and a to-do list where
          // all four hundred rows are equally late is not a to-do list.
          // «کارتابل امروز» (crm-today) came back on request with that fixed:
          // tasks older than `CrmTodayView.BACKLOG_DAYS` are one counted line,
          // not rows. It is still not the landing page.
          path: "",
          name: "crm-dashboard",
          component: () => import("@/views/crm/CrmDashboardView.vue"),
        },
        {
          path: "pipeline",
          name: "crm-pipeline",
          component: () => import("@/views/crm/PipelineView.vue"),
        },
        {
          path: "deals",
          name: "crm-deals",
          component: () => import("@/views/crm/DealsView.vue"),
        },
        {
          path: "deals/:id",
          name: "crm-deal",
          component: () => import("@/views/crm/DealDetailView.vue"),
        },
        {
          path: "customers",
          name: "crm-customers",
          component: () => import("@/views/crm/CustomersView.vue"),
        },
        {
          path: "customers/:id",
          name: "crm-customer",
          component: () => import("@/views/crm/CustomerDetailView.vue"),
        },
        {
          path: "activities",
          name: "crm-activities",
          component: () => import("@/views/crm/ActivitiesView.vue"),
        },
        {
          path: "reports",
          name: "crm-reports",
          component: () => import("@/views/crm/CrmReportsView.vue"),
        },
        {
          path: "geo",
          name: "crm-geo",
          component: () => import("@/views/crm/GeoSalesView.vue"),
        },
        {
          // مدیریت فروش: customer groups and province responsibilities.
          path: "manage",
          name: "crm-manage",
          component: () => import("@/views/crm/CrmManageView.vue"),
        },
        {
          // تنظیمات CRM: the imports, کنترل داده, بازبینی تطبیق and پاک‌سازی —
          // one page for the system admin, the section in `?section=`.
          path: "settings",
          name: "crm-settings",
          meta: { crmAdmin: true },
          component: () => import("@/views/crm/CrmSettingsView.vue"),
        },
        // The pages that used to stand alone now open their tab there.
        { path: "arpa-import", name: "crm-arpa-import", meta: { crmAdmin: true }, redirect: (to) => ({ name: "crm-settings", query: { ...to.query, section: "arpa" } }) },
        { path: "didar-import", name: "crm-didar-import", meta: { crmAdmin: true }, redirect: { name: "crm-settings", query: { section: "didar" } } },
        { path: "data-reset", name: "crm-data-reset", meta: { crmAdmin: true }, redirect: { name: "crm-settings", query: { section: "reset" } } },
        { path: "match-review", name: "crm-match-review", meta: { crmAdmin: true }, redirect: { name: "crm-settings", query: { section: "match" } } },
      ],
    },

    // ===== اتوماسیون اداری — its own workspace =====
    // Five sections earn a rail. While it was one page a single sidebar row
    // was right; five rows competed with تولید and مالی for the same space
    // and made the main menu a list of everything instead of a list of areas.
    //
    // No meta guard: correspondence is addressed to a person and a task is
    // assigned to one, so being an employee is the permission. The API
    // enforces the same rule.
    {
      path: "/office",
      component: () => import("@/components/office/OfficeShell.vue"),
      meta: { requiresAuth: true },
      children: [
        { path: "", name: "office-home", meta: { module: "office" }, component: () => import("@/views/office/WorkbenchView.vue") },
        { path: "letters", name: "office-letters", meta: { module: "office" }, component: () => import("@/views/office/LettersView.vue") },
        { path: "letters/:id", name: "office-letter", meta: { module: "office" }, component: () => import("@/views/office/LetterDetailView.vue") },
        { path: "tasks", name: "office-tasks", meta: { module: "office" }, component: () => import("@/views/office/TasksView.vue") },
        { path: "projects", name: "office-projects", meta: { module: "office" }, component: () => import("@/views/office/ProjectsView.vue") },
        { path: "calendar", name: "office-calendar", meta: { module: "office" }, component: () => import("@/views/office/CalendarView.vue") },
        { path: "projects/:id", name: "office-project", meta: { module: "office" }, component: () => import("@/views/office/ProjectDetailView.vue") },
        // Same URLs as before, so links people already have keep working.
        { path: "/chat", name: "chat", component: () => import("@/views/ChatView.vue") },
        { path: "/notes", name: "notes", component: () => import("@/views/NotesView.vue") },
        { path: "/team", name: "team", component: () => import("@/views/TeamView.vue") },
      ],
    },

    {
      path: "/admin",
      component: () => import("@/components/admin/AdminShell.vue"),
      meta: { requiresAuth: true, adminPanel: true, module: "admin" },
      children: [
        { path: "", redirect: { name: "admin-dashboard" } },
        { path: "dashboard", name: "admin-dashboard", component: () => import("@/views/adminpanel/DashboardView.vue") },
        { path: "users", name: "admin-users", component: () => import("@/views/adminpanel/UsersView.vue") },
        { path: "roles", name: "admin-roles", component: () => import("@/views/adminpanel/RolesView.vue") },
        { path: "teams", name: "admin-teams", component: () => import("@/views/adminpanel/TeamsView.vue") },
        { path: "data", name: "admin-data", component: () => import("@/views/adminpanel/DataView.vue") },
        { path: "system", name: "admin-system", component: () => import("@/views/adminpanel/SystemView.vue") },
        { path: "audit", name: "admin-audit", component: () => import("@/views/adminpanel/AuditView.vue") },
        { path: "security", name: "admin-security", component: () => import("@/views/adminpanel/SecurityView.vue") },
        { path: "notifications", name: "admin-notifications", component: () => import("@/views/adminpanel/NotificationsView.vue") },
        { path: "files", name: "admin-files", component: () => import("@/views/adminpanel/FilesView.vue") },
        { path: "reports", name: "admin-reports", component: () => import("@/views/adminpanel/ReportsView.vue") },
        { path: "database", name: "admin-database", component: () => import("@/views/adminpanel/DatabaseView.vue") },
        { path: "workflow", name: "admin-workflow", component: () => import("@/views/adminpanel/WorkflowView.vue") },
        { path: "monitoring", name: "admin-monitoring", component: () => import("@/views/adminpanel/MonitoringView.vue") },
        { path: "content", name: "admin-content", component: () => import("@/views/adminpanel/ContentView.vue") },
      ],
    },
  ],
});

/**
 * Where to send someone a guard has just turned away.
 *
 * Normally that is their own home page. But `homeRouteFor` answers `overview`
 * for anyone without a department, and `overview` is executive-only: a viewer
 * or a newly-created account with no section set was sent home, refused,
 * sent home again — and vue-router, finding the same target on every hop,
 * gave up and rendered nothing. A white screen, for the one kind of account
 * an administrator creates most often. When home is the page that just
 * refused, fall back to a page every signed-in account may open.
 */
function sentHome(to: { name?: unknown }) {
  const auth = useAuthStore();
  const home = homeRouteFor(auth.department);
  const mod = router.resolve({ name: home }).meta.module as string | undefined;
  // Production whose entry form is closed (مدیر پشتیبانی) lands on the dashboard.
  if (home === "production-entry" && mod && !auth.hasModule(mod) && auth.hasModule("production")
      && to.name !== "production-dashboard") return { name: "production-dashboard" };
  if (home === to.name || (mod && !auth.hasModule(mod))) return { name: "profile-me" };
  return { name: home };
}

router.beforeEach(async (to) => {
  const auth = useAuthStore();
  if (to.meta.requiresAuth && !auth.isAuthenticated) return { name: "login" };

  // Every check below reads `auth.me` — role, department, approver, panel
  // access. `me` is fetched at login and then cached, so a session that
  // arrives without it (a cleared cache, a deep link, a second device) ran
  // every one of those checks against null: department came back "", which
  // sends the user to `overview`, which is executive-only, which sends them
  // to `overview` again. The router aborted the loop and rendered nothing.
  if (auth.isAuthenticated && !auth.me) {
    try {
      await auth.fetchMe();
    } catch {
      // The token is no longer good for anything — sign out rather than
      // loop, and let the login screen say so.
      auth.logout();
      return { name: "login" };
    }
  }
  const signedOutOnly = ["login", "login-otp", "forgot-password"];
  if (signedOutOnly.includes(String(to.name)) && auth.isAuthenticated) {
    return sentHome(to);
  }
  // ماژول‌ها (تنظیمات › دسترسی‌ها): closed is closed whatever the role, and
  // a module opened on purpose skips the role rules below — the API applies
  // the same switch (apps.accounts.modules).
  const mod = to.meta.module as string | undefined;
  if (mod) {
    if (!auth.hasModule(mod)) return sentHome(to);
    if (auth.me?.modules_granted?.includes(mod)) return;
  }
  // Site settings: also whoever sets the access switches.
  if (to.name === "settings" && auth.me?.can_manage_modules) return;
  // Entry pages are department-scoped; keep others out.
  const dept = to.meta.department as string | undefined;
  if (dept && !auth.me?.is_superuser && auth.department !== dept) {
    return sentHome(to);
  }
  // Site settings: executives/superusers only.
  // The overview is company-wide reading, so the finance manager opens it
  // too (auth.readsCompany); site settings stay with the CEO.
  const overviewPage = to.name === "overview" || to.path.endsWith("/reports/overview");
  if (to.meta.executive && !auth.isExecutive && !(overviewPage && auth.readsCompany)) {
    return sentHome(to);
  }
  // استقرار تیمیار: the CEO and administrators.
  if (to.meta.teamyar && !auth.isExecutive && !auth.isAdminPanelUser) {
    return sentHome(to);
  }
  // تحلیل هوشمند: CEO, administrators and managers — see apps.dashboards.insights.can_use.
  if (to.meta.analyst && !auth.isExecutive
      && !["admin", "manager"].includes(auth.me?.role ?? "")) {
    return sentHome(to);
  }
  // Admin Panel: administrators only. The CEO has their own dashboards and
  // is kept out unless someone granted them access explicitly.
  if (to.meta.adminPanel && !auth.isAdminPanelUser) {
    return sentHome(to);
  }
  // Inbox: approvers only.
  if (to.meta.approver && !auth.me?.can_approve && !auth.me?.is_superuser) {
    return sentHome(to);
  }
  // A sales channel belongs to the department that owns it. The sidebar
  // already only offered your own, but the URL was still reachable — and the
  // API now refuses, so without this the page would just show an error.
  const salesChannel = to.meta.salesChannel as string | undefined;
  if (salesChannel && !auth.readsCompany) {
    const owner = { team: "sales_team", organizational: "sales_org", b2b: "sales_b2b" }[salesChannel];
    if (auth.department !== owner) return sentHome(to);
  }
  // Finance: cash position is the most sensitive figure in the platform, so
  // it is the finance department, the CEO and admins — nobody else. The API
  // enforces the same rule; this only keeps the URL from showing an error page.
  // مطالبات to work: finance's own people and the system admin — the API's
  // can_manage_ledger.
  if (to.meta.ledger && !canWorkLedger(auth)) return sentHome(to);
  if (to.meta.finance) {
    const canFinance =
      auth.isExecutive || !!auth.me?.is_superuser || auth.department === "finance";
    if (!canFinance) return sentHome(to);
  }
  // CRM holds the company's real customer file — names, numbers, what each
  // account is worth. The three sales departments work it and the CEO reads
  // it. The API enforces the same rule (apps.crm.views.CrmAccess) and scopes
  // a کارشناس to their own records on top of it; this only keeps the URL from
  // landing someone on an error page.
  if (to.meta.crm) {
    const canCrm =
      auth.isExecutive
      || !!auth.me?.is_superuser
      || CRM_DEPARTMENTS.has(auth.department)
      // The system admin reaches CRM only for its import pages.
      || (!!to.meta.crmAdmin && isSystemAdmin(auth));
    if (!canCrm) return sentHome(to);
    // بازبینی تطبیق compares every account with every other, so there is no
    // per-rep version of it and the API answers 403.
    if (to.meta.crmManager && !isCrmManager(auth)) {
      return { name: "crm-dashboard" };
    }
    // ورود از آرپا / دیدار write the company's sales record; only the system
    // admin runs them.
    if (to.meta.crmAdmin && !isSystemAdmin(auth)) {
      return { name: "crm-dashboard" };
    }
  }
  // بازرگانی: what the company pays its suppliers is commercially sensitive,
  // so the same rule as finance — that department, the CEO and admins only.
  // بازرگانی has two halves and one department. Each half has a dashboard the
  // CEO reads and working pages only بازرگانی opens — a BI dashboard answers
  // «چطور پیش می‌رود», and screens of rows answer a question the CEO is not
  // asking.
  const worksCommercial =
    !!auth.me?.is_superuser || auth.department === "commercial";
  if (to.meta.commercial) {
    if (!worksCommercial && !auth.readsCompany) {
      return sentHome(to);
    }
    if (to.meta.commercialOnly && !worksCommercial) {
      return { name: "commercial-dashboard" };
    }
  }
  if (to.meta.foreign) {
    if (!worksCommercial && !auth.readsCompany) {
      return sentHome(to);
    }
    if (to.meta.foreignOnly && !worksCommercial) {
      return { name: "foreign-dashboard" };
    }
  }
  // منابع انسانی decides who works where, so only management opens it. The
  // API enforces the same (apps.hr.permissions.HrAccess).
  if (to.meta.hr && !(auth.isExecutive || auth.me?.is_superuser)) {
    return sentHome(to);
  }
  // Roster: department managers (their own section) and the CEO.
  if (to.meta.roster) {
    const canRoster =
      auth.isExecutive ||
      !!auth.me?.is_superuser ||
      ["sales_team", "sales_org", "sales_b2b"].includes(auth.department);
    if (!canRoster) return sentHome(to);
  }
});

export default router;
