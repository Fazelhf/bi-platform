<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref } from "vue";
import { RouterView, useRoute, useRouter } from "vue-router";
import { canWorkLedger } from "@/router";
import { useAuthStore } from "@/stores/auth";
import { useUiStore } from "@/stores/ui";
import { usePresence } from "@/composables/usePresence";
import { useClickOutside } from "@/composables/useClickOutside";
import { usePwa } from "@/composables/usePwa";
import { socialApi } from "@/api/social";
import { inboxApi } from "@/api/platform";
import { ordersApi, type Me } from "@/api/orders";
import NavIcon from "@/components/NavIcon.vue";
import UserAvatar from "@/components/UserAvatar.vue";
import NotificationBell from "@/components/NotificationBell.vue";
import RefreshButton from "@/components/RefreshButton.vue";
import ThemePicker from "@/components/ThemePicker.vue";
import TourButton from "@/components/tour/TourButton.vue";
import WhatsNew from "@/components/tour/WhatsNew.vue";
import DrillDrawer from "@/components/crm/DrillDrawer.vue";
import IosTabBar from "@/components/ios/IosTabBar.vue";
import { useIosNavbar } from "@/composables/useIosNavbar";

const auth = useAuthStore();
const ui = useUiStore(); // the live version, shown in the footer
const route = useRoute();
const router = useRouter();

usePresence(); // keep me online
// «نصب برنامه» in the sidebar footer, shown only when the browser offers it.
const { canInstall, install } = usePwa();

const collapsed = ref(false);
const mobileOpen = ref(false); // drawer state on phones
const inboxCount = ref(0);
const ordersCount = ref(0);
const ordersMe = ref<Me | null>(null);
const chatCount = ref(0);
// The avatar menu closes on any click elsewhere or Escape — mouseleave used
// to close it, which snapped it shut whenever the pointer merely drifted off.
const userMenu = ref(false);
const userMenuRoot = ref<HTMLElement | null>(null);
useClickOutside(userMenuRoot, () => (userMenu.value = false));
const search = ref("");

interface Item {
  name: string;
  label: string;
  icon: string;
  badge?: () => number;
  /**
   * A group rather than a link. The CEO oversees every channel, so their
   * sidebar had one row per dashboard and grew a little longer with each
   * section added; folding related destinations under one heading keeps the
   * top level to the handful of things they actually choose between.
   *
   * A group's `name` is a key, not a route — clicking it opens the group.
   */
  children?: Item[];
  /** Shown inside an empty group instead of a blank panel. */
  emptyHint?: string;
  /**
   * Named now, built later. Rendered muted with a «به‌زودی» tag and does not
   * navigate — a menu row that 404s is worse than one that says it is not
   * ready yet.
   */
  placeholder?: boolean;
}


/**
 * بازرگانی داخلی. The same list serves the CEO (who reads it) and صدف جمالی
 * (who keys it) — the section is read-only for the CEO by permission, not by
 * a different menu, so there is one place to change when a page is added.
 */
// نمونه‌ها is deliberately absent: it is reached from درخواست و استعلام, where
// asking a supplier for one actually happens.
const commercialItems: Item[] = [
  { name: "commercial-dashboard", label: "داشبورد", icon: "grid" },
  { name: "commercial-materials", label: "کالاها", icon: "box" },
  { name: "commercial-suppliers", label: "تامین‌کنندگان", icon: "team" },
  { name: "commercial-requests", label: "درخواست و استعلام", icon: "target" },
  { name: "commercial-samples", label: "نمونه‌ها", icon: "box" },
  { name: "commercial-orders", label: "سفارش‌های خرید", icon: "notes" },
];

/*
 * A note on the icons in this file: no glyph is used twice in one menu.
 *
 * They were repeating — four rows shared the line chart, three shared the
 * box — and a repeated icon is worse than no icon at all: the eye learns
 * «box means بازرگانی», then meets box on تولید and stops trusting the
 * column, so every row has to be read as text. Since بازرگانی داخلی and
 * خارجی appear side by side for صدف, their children must differ across
 * both lists too, not just within one.
 */

/**
 * بازرگانی خارجی. Its own group rather than more rows under one «بازرگانی»
 * heading: together the two halves are thirteen destinations, which is a
 * scroll rather than a menu, and the two are genuinely different jobs — one
 * is about price, the other about time.
 */
const foreignItems: Item[] = [
  { name: "foreign-dashboard", label: "داشبورد", icon: "activity" },
  { name: "foreign-workbench", label: "میز کار", icon: "clipboard" },
  { name: "foreign-orders", label: "پرونده‌ها", icon: "folder" },
  { name: "foreign-shipments", label: "بار و گمرک", icon: "ship" },
  { name: "foreign-payments", label: "پرداخت‌ها", icon: "banknote" },
  { name: "foreign-history", label: "تاریخچه", icon: "history" },
];

/**
 * Detail pages keep their list row highlighted — landing on «پرونده کالا» from
 * a link would otherwise show a collapsed menu with nothing selected, and you
 * could not tell where you were.
 */
const CHILD_PARENT: Record<string, string> = {
  "commercial-material": "commercial-materials",
  "commercial-supplier": "commercial-suppliers",
  "commercial-request": "commercial-requests",
  // نمونه‌ها has no row of its own — it is reached from درخواست و استعلام,
  // which stays highlighted while you are in it.
  "foreign-order": "foreign-orders",
  "orders-sheet": "orders-home",
  "orders-new": "orders-home",
  "orders-report": "orders-home",
  "orders-edit": "orders-home",
};

function childActive(name: string): boolean {
  const current = String(route.name ?? "");
  return current === name || CHILD_PARENT[current] === name;
}

/**
 * Who sees the section at all. Mirrors `CRM_DEPARTMENTS` and `CrmAccess` on
 * the server: the three sales departments work it, the CEO reads it. What
 * each of them then *sees inside it* is a separate question the API answers —
 * a کارشناس gets their own book and nobody else's.
 */
const CRM_DEPARTMENTS = ["sales_team", "sales_b2b", "sales_org"];
const showCrm = computed(
  () => auth.me?.modules
    ? auth.hasModule("crm")
    : auth.isExecutive || CRM_DEPARTMENTS.includes(auth.department) || !!auth.me?.is_superuser,
);


/** The CEO oversees every section, so «تیم من» would be the wrong word. */
const rosterLabel = computed(() => (auth.isExecutive ? "تیم فروش" : "تیم من"));

/** The module a route belongs to (its `meta.module`), if any. */
function moduleOf(name: string): string | undefined {
  try {
    return router.resolve({ name }).meta.module as string | undefined;
  } catch {
    return undefined; // a group key, not a route
  }
}

/** Drop the rows whose module is closed; a group left empty goes too. */
function onlyOpen(list: Item[]): Item[] {
  const out: Item[] = [];
  for (const it of list) {
    if (it.children) {
      const kids = onlyOpen(it.children);
      if (kids.length) out.push({ ...it, children: kids });
    } else {
      const m = moduleOf(it.name);
      if (!m || auth.hasModule(m)) out.push(it);
    }
  }
  return out;
}

/**
 * Where a module opened beyond someone's usual menu takes them. The menus
 * above are written per role; a module the CEO opened for a salesperson has
 * no row there, so it is listed under «بخش‌های دیگر».
 */
const MODULE_ENTRY: Record<string, Item> = {
  overview: { name: "overview", label: "نمای کلی", icon: "grid" },
  insights: { name: "insights", label: "تحلیل هوشمند", icon: "sparkles" },
  sales_team: { name: "sales-dashboard", label: "فروش همکار", icon: "store" },
  sales_org: { name: "sales-org-dashboard", label: "فروش بانکی", icon: "bank" },
  sales_b2b: { name: "sales-b2b-dashboard", label: "فروش B2B", icon: "building" },
  production: { name: "production-dashboard", label: "تولید", icon: "factory" },
  hr: { name: "hr-chart", label: "منابع انسانی", icon: "team" },
  commercial: { name: "commercial-dashboard", label: "بازرگانی داخلی", icon: "truck" },
  foreign: { name: "foreign-dashboard", label: "بازرگانی خارجی", icon: "globe" },
  finance_cash: { name: "finance-cash-report", label: "نقدینگی", icon: "banknote" },
  finance_budget: { name: "finance-budget", label: "بودجه", icon: "chart" },
  teamyar: { name: "teamyar", label: "استقرار تیمیار", icon: "clipboard" },
  commission: { name: "finance-commission", label: "پورسانت", icon: "formula" },
  sales_receipts: { name: "finance-sales-receipts", label: "تأیید دریافت‌های فروش", icon: "check" },
};

const primary = computed<Item[]>(() => {
  const items = onlyOpen(menuByRole.value);
  const present = new Set<string>();
  const walk = (list: Item[]) => list.forEach((it) => {
    if (it.children) walk(it.children);
    else {
      const m = moduleOf(it.name);
      if (m) present.add(m);
    }
  });
  walk(items);
  const extra = (auth.me?.modules_granted ?? [])
    .filter((k) => MODULE_ENTRY[k] && !present.has(k))
    .map((k) => MODULE_ENTRY[k]);
  if (extra.length) {
    items.push({ name: "group-granted", label: "بخش‌های دیگر", icon: "grid", children: extra });
  }
  return items;
});

/** The orders rows, for whoever has the module. */
function orderItems(): Item[] {
  // Two modules now: «سفارش‌ها» and «برنامه تولید», each opened or closed
  // on its own in دسترسی‌ها.
  const out: Item[] = [];
  if (auth.hasModule("orders")) {
    out.push({ name: "orders-home", label: "سفارش‌ها", icon: "stamp", badge: () => ordersCount.value });
  }
  if (auth.hasModule("production_plan")) {
    out.push({ name: "orders-production", label: "برنامه تولید", icon: "calendar" });
  }
  return out;
}

/**
 * Put the orders rows inside the «تولید» group: turn a lone «تولید» row
 * into a group, add to an existing one, or — for sales, who have no
 * production row — open a «تولید» group holding only the orders.
 */
function foldOrders(items: Item[]) {
  const extra = orderItems();
  if (!extra.length) return;
  // Their own section: the orders first, the factory's pages after.
  if (auth.department === "support" && !auth.isExecutive) {
    items.splice(0, items.length, {
      name: "group-production", label: "پشتیبانی", icon: "stamp", badge: () => ordersCount.value, children: [...extra, ...items],
    });
    return;
  }
  const prodNames = ["production-dashboard", "production-entry"];
  const at = items.findIndex((it) => prodNames.includes(it.name));
  if (at >= 0) {
    const prod = items.filter((it) => prodNames.includes(it.name))
      .map((it) => (it.name === "production-dashboard" ? { ...it, label: "داشبورد تولید", icon: "chart" } : it));
    const group: Item = {
      name: "group-production", label: "تولید", icon: "factory",
      badge: () => ordersCount.value, children: [...prod, ...extra],
    };
    const rest = items.filter((it) => !prodNames.includes(it.name));
    rest.splice(at, 0, group);
    items.splice(0, items.length, ...rest);
  } else {
    items.push({ name: "group-production", label: "تولید", icon: "factory", badge: () => ordersCount.value, children: extra });
  }
}

const menuByRole = computed<Item[]>(() => {
  const items: Item[] = [];
  if (auth.isExecutive) {
    items.push(
      { name: "overview", label: "نمای کلی", icon: "grid" },
      { name: "insights", label: "تحلیل هوشمند", icon: "sparkles" },
      {
        // The three channels are one decision — "which part of sales?" — so
        // they live under one heading instead of three top-level rows.
        //
        // تارگت and تیم فروش sit here too rather than at the top level. Both
        // are about sales and nothing else: a target is set per salesperson
        // per channel, and the roster is the list those targets are set on.
        // As top-level rows they read as company-wide sections alongside
        // تولید and مالی, which is what made the CEO's menu look like eight
        // unrelated things instead of five areas of the business.
        name: "group-sales",
        label: "فروش",
        icon: "chart",
        children: [
          // A channel each: the shop counter, the bank, the business.
          { name: "sales-dashboard", label: "فروش همکار", icon: "store" },
          { name: "sales-org-dashboard", label: "فروش بانکی", icon: "bank" },
          { name: "sales-b2b-dashboard", label: "فروش B2B", icon: "building" },
          { name: "targets", label: "تارگت", icon: "target" },
          { name: "roster", label: "تیم فروش", icon: "team" },
        ],
      },
      { name: "production-dashboard", label: "تولید", icon: "factory" },
      // Management only: the chart every other list of people is read from.
      {
        name: "group-hr",
        label: "منابع انسانی",
        icon: "team",
        children: [
          { name: "hr-chart", label: "چارت سازمانی", icon: "building" },
          { name: "hr-people", label: "افراد و بایگانی", icon: "team" },
        ],
      },
      // Three destinations, no working screens: the CEO reads this section
      // but files no ثبت سفارش and chases no container.
      {
        name: "group-commercial",
        label: "بازرگانی",
        icon: "box",
        children: [
          { name: "commercial-dashboard", label: "بازرگانی داخلی", icon: "truck" },
          { name: "foreign-dashboard", label: "بازرگانی خارجی", icon: "globe" },
          { name: "commercial-full-report", label: "گزارش کامل", icon: "file" },
        ],
      },
      {
        name: "group-finance",
        label: "مالی",
        icon: "wallet",
        // Read-only, like every other section the CEO oversees: entry belongs
        // to the department that owns the numbers. تسهیلات و قرض are not their
        // own row either — they are read on the نقدینگی page itself.
        children: [
          { name: "finance-cash-report", label: "نقدینگی", icon: "banknote" },
          // Read-only for the CEO too: the dashboard and the variance grid.
          // Setting the figures is the finance department's job.
          { name: "finance-budget", label: "بودجه", icon: "chart" },
          { name: "finance-budget-variance", label: "انحراف بودجه", icon: "file" },
          // Defining the budget is the CEO's; finance reports against it.
          { name: "finance-budget-plan", label: "تعریف بودجه", icon: "file" },
          // پورسانت and the receipts check: «محرمانه» modules, shown when
          // their switch is open (onlyOpen below drops them otherwise).
          { name: "finance-commission", label: "پورسانت", icon: "formula" },
          { name: "finance-sales-receipts", label: "تأیید دریافت‌های فروش", icon: "check" },
          // Working مطالبات: only when this login may (the system admin).
          ...(canWorkLedger(auth) ? [{ name: "finance-receivables", label: "مطالبات", icon: "wallet" }] : []),
        ],
      },
    );
  } else if (auth.department === "production") {
    items.push(
      { name: "production-entry", label: "ورود تولید", icon: "factory" },
      { name: "production-dashboard", label: "داشبورد تولید", icon: "chart" },
    );
  } else if (auth.department === "support") {
    items.push({ name: "production-dashboard", label: "داشبورد تولید", icon: "chart" });
  } else if (auth.department === "sales_org") {
    items.push(
      { name: "sales-org-entry", label: "ورود فروش بانکی", icon: "bank" },
      { name: "sales-org-dashboard", label: "داشبورد فروش بانکی", icon: "chart" },
    );
  } else if (auth.department === "sales_team") {
    items.push(
      { name: "sales-entry", label: "ورود فروش همکار", icon: "store" },
      { name: "sales-dashboard", label: "داشبورد فروش همکار", icon: "chart" },
    );
  } else if (auth.department === "sales_b2b") {
    items.push(
      { name: "sales-b2b-entry", label: "ورود فروش B2B", icon: "building" },
      { name: "sales-b2b-dashboard", label: "داشبورد فروش B2B", icon: "chart" },
    );
  } else if (auth.department === "finance") {
    // Two working areas of their own, grouped — six flat rows read as six
    // unrelated things — and, for the manager, the rest of the company to
    // read: the budget and the cash are made of sales, production and
    // بازرگانی (auth.readsCompany; the API enforces the same, read-only).
    if (auth.readsCompany) {
      items.push({ name: "overview", label: "نمای کلی", icon: "grid" });
    }
    items.push(
      {
        name: "group-cash",
        label: "نقدینگی",
        icon: "banknote",
        children: [
          { name: "finance-cash-entry", label: "ورود نقدینگی", icon: "banknote" },
          { name: "finance-cash-report", label: "گزارش نقدینگی", icon: "chart" },
          // The treasury averages: this manager's own tool, and not on the
          // page the CEO opens to read the company's position.
          { name: "finance-treasury", label: "تحلیل خزانه", icon: "wallet" },
        ],
      },
      {
        name: "group-budget",
        label: "بودجه",
        icon: "chart",
        children: [
          { name: "finance-budget", label: "داشبورد بودجه", icon: "chart" },
          { name: "finance-budget-actuals", label: "ورود ارقام واقعی", icon: "banknote" },
          { name: "finance-budget-variance", label: "انحراف بودجه", icon: "file" },
          // Defined by the CEO; finance reads it here and brings actuals in
          // from the same Excel sheet.
          { name: "finance-budget-plan", label: "تعریف بودجه", icon: "file" },
        ],
      },
    );
    if (canWorkLedger(auth)) {
      items.push({ name: "finance-receivables", label: "مطالبات", icon: "wallet" });
    }
    if (auth.readsCompany) {
      items.push(
        {
          name: "group-sales",
          label: "فروش",
          icon: "store",
          children: [
            { name: "sales-dashboard", label: "فروش همکار", icon: "store" },
            { name: "sales-org-dashboard", label: "فروش بانکی", icon: "bank" },
            { name: "sales-b2b-dashboard", label: "فروش B2B", icon: "building" },
          ],
        },
        { name: "production-dashboard", label: "تولید", icon: "factory" },
        {
          name: "group-commercial",
          label: "بازرگانی",
          icon: "box",
          children: [
            { name: "commercial-dashboard", label: "بازرگانی داخلی", icon: "truck" },
            { name: "foreign-dashboard", label: "بازرگانی خارجی", icon: "globe" },
          ],
        },
      );
    }
  } else if (auth.department === "commercial") {
    // Both halves, grouped: eleven rows at the top level would push پیام‌ها
    // and یادداشت‌ها off the first screen.
    //
    // No report rows here. This manager works the section rather than reading
    // it, and the داشبورد is already clickable — every figure on it opens the
    // rows it was counted from, which is what a separate report page was
    // being used for. The composed cross-section report belongs to the CEO.
    items.push(
      {
        name: "group-commercial",
        label: "بازرگانی داخلی",
        icon: "truck",
        children: [...commercialItems],
      },
      {
        name: "group-commercial-foreign",
        label: "بازرگانی خارجی",
        icon: "globe",
        children: [...foreignItems],
      },
    );
  }
  // سفارش و تولید lives under «تولید»: its own access switch («سفارش و
  // تولید» in دسترسی‌ها), so a salesperson gets the orders without the
  // production dashboard. Two rows at most: the orders, and — for پشتیبانی
  // and the factory only — the production plan.
  foldOrders(items);
  // The system admin works مطالبات with finance; finance has it in its own list.
  if (auth.department !== "finance" && !auth.isExecutive && canWorkLedger(auth)) {
    items.push({ name: "finance-receivables", label: "مطالبات (مالی)", icon: "wallet" });
  }
  if (auth.isExecutive || auth.isAdminPanelUser) {
    items.push({ name: "teamyar", label: "استقرار تیمیار", icon: "clipboard" });
  }
  // The CEO has it at the top of the menu; a department manager gets it here,
  // reading only their own section.
  if (!auth.isExecutive && ["admin", "manager"].includes(auth.me?.role ?? "")) {
    items.push({ name: "insights", label: "تحلیل هوشمند", icon: "sparkles" });
  }
  if (auth.me?.can_approve || auth.me?.is_superuser) {
    items.push({ name: "inbox", label: "کارتابل", icon: "inbox", badge: () => inboxCount.value });
  }
  // Each department manager keeps their own list of کارشناسان. The CEO sees
  // all of them, but reaches the list from inside the فروش group rather than
  // from a row of its own — see the group above.
  // Managers only: a کارشناس does not choose who is on the team.
  if (
    !auth.isExecutive &&
    auth.me?.role !== "operator" &&
    ["sales_team", "sales_org", "sales_b2b"].includes(auth.department)
  ) {
    items.push({ name: "roster", label: rosterLabel.value, icon: "team" });
  }
  // No «ارتباطات» group any more. Once مکاتبات، وظایف، پروژه‌ها، گفتگو and
  // یادداشت‌ها moved into the اتوماسیون اداری workspace it held only
  // «همکاران» — a group of one, which is a heading with nothing to head.
  // The colleague directory went in with the rest: looking someone up is
  // what you do just before writing to them.
  return items;
});


/**
 * Which sidebar groups are unfolded.
 *
 * A group holding the current page is always open — otherwise landing on
 * «فروش بانکی» from a link would show a collapsed menu with nothing
 * highlighted, and you could not tell where you were.
 */
const openGroups = ref<Set<string>>(new Set());

function groupHasActive(item: Item): boolean {
  return (item.children ?? []).some((c) => childActive(c.name));
}

function isGroupOpen(item: Item): boolean {
  return openGroups.value.has(item.name) || groupHasActive(item);
}

function toggleGroup(item: Item) {
  // On the icon-only rail there is nowhere to show children, so opening a
  // group widens the sidebar first rather than doing nothing visible.
  if (collapsed.value) {
    collapsed.value = false;
    openGroups.value = new Set([...openGroups.value, item.name]);
    return;
  }
  const next = new Set(openGroups.value);
  next.has(item.name) ? next.delete(item.name) : next.add(item.name);
  openGroups.value = next;
}

const pageTitle = computed(() => {
  const map: Record<string, string> = {
    overview: "نمای کلی", "sales-dashboard": "داشبورد فروش همکار",
    "sales-org-dashboard": "داشبورد فروش بانکی", "production-dashboard": "داشبورد تولید",
    "sales-b2b-dashboard": "داشبورد فروش B2B",
    inbox: "کارتابل تایید", "orders-home": "سفارش‌ها",
    "orders-new": "برگه سفارش جدید", "orders-sheet": "برگه سفارش", "orders-edit": "اصلاح برگه سفارش",
    "orders-production": "برنامه‌ریزی تولید",
    "office-letters": "مکاتبات", "office-letter": "نامه",
    "office-tasks": "وظایف", "office-projects": "پروژه‌ها", "office-project": "پروژه", teamyar: "استقرار تیمیار", chat: "پیام‌ها", notes: "یادداشت‌ها", team: "همکاران",
    "crm-dashboard": "داشبورد CRM", "crm-pipeline": "مراحل فروش",
    "crm-deals": "فرصت‌های فروش", "crm-deal": "پرونده فرصت فروش",
    "crm-customers": "مشتریان", "crm-customer": "پرونده مشتری",
    "crm-activities": "فعالیت‌ها و کارها", "crm-reports": "گزارش‌های CRM",
    "sales-entry": "ورود اطلاعات فروش همکار", "sales-org-entry": "ورود فروش بانکی",
    "sales-b2b-entry": "ورود فروش B2B",
    "finance-cash-report": "نقدینگی", "finance-cash-entry": "ورود اطلاعات نقدینگی",
    "finance-budget": "داشبورد بودجه", "finance-budget-plan": "تعریف بودجه",
    "finance-commission": "پورسانت",
    "finance-receivables": "مطالبات",
    "finance-sales-receipts": "تأیید دریافت‌های فروش",
    "finance-budget-variance": "انحراف بودجه",
    "finance-budget-actuals": "ورود ارقام واقعی بودجه",
    "production-entry": "ورود اطلاعات تولید", profile: "پروفایل",
    targets: "تعیین تارگت", settings: "تنظیمات سایت",
    "hr-chart": "چارت سازمانی", "hr-people": "افراد و بایگانی",
    "commercial-dashboard": "داشبورد بازرگانی داخلی",
    "commercial-materials": "کالاهای مصرفی", "commercial-material": "پرونده کالا",
    "commercial-suppliers": "تامین‌کنندگان", "commercial-supplier": "پرونده تامین‌کننده",
    "commercial-requests": "درخواست خرید و استعلام",
    "commercial-request": "مقایسه استعلام‌ها",
    "commercial-samples": "نمونه‌ها",
    "commercial-orders": "سفارش‌های خرید",
    "commercial-full-report": "گزارش کامل بازرگانی",
    "foreign-dashboard": "داشبورد بازرگانی خارجی",
    "foreign-workbench": "میز کار بازرگانی خارجی",
    "foreign-orders": "پرونده‌های واردات", "foreign-order": "پرونده واردات",
    "foreign-shipments": "بار و گمرک",
    "foreign-payments": "پرداخت‌ها و سود دیرکرد",
    "foreign-history": "تاریخچه واردات",
  };
  if (route.name === "roster") return rosterLabel.value;
  return map[route.name as string] ?? "شرکت کاغذ حساس نمابر مهر";
});

const today = new Intl.DateTimeFormat("fa-IR-u-ca-persian", {
  day: "numeric", month: "long", year: "numeric",
}).format(new Date());

async function refreshBadges() {
let inboxBase = 0;
  try {
    if (auth.me?.can_approve || auth.me?.is_superuser) {
      // The badge counts exactly what this person's کارتابل lists: sales as
      // sheets (scoped by the server), production only for whoever decides
      // on it, cash only for مالی. It used to add production's queue for
      // every manager, so one submission lit up everyone's کارتابل.
      const dept = auth.department;
      const [s, p, c] = await Promise.all([
        inboxApi.salesSheets(),
        auth.isExecutive || dept === "production" ? inboxApi.pendingProduction() : [],
        auth.isExecutive || dept === "finance" ? inboxApi.cashSheets() : [],
      ]);
      // Production: one item per day and person, as کارتابل lists it.
      const days = new Set((p as any[]).map((r) => `${r.period}-${r.submitted_by ?? ""}`)).size;
      inboxBase = s.length + days + c.length;
      inboxCount.value = inboxBase + ordersCount.value;
    }
    chatCount.value = (await socialApi.unreadMessages()).total;
  } catch { /* ignore */ }
  try {
    if (auth.hasModule("orders")) {
      ordersMe.value ??= await ordersApi.me();
      ordersCount.value = (await ordersApi.inbox()).review_count;
    }
      // کارتابل lists the orders waiting on my signature too.
      if (auth.me?.can_approve || auth.me?.is_superuser) inboxCount.value = inboxBase + ordersCount.value;
  } catch { /* ignore */ }
}

function go(name: string) { router.push({ name }); mobileOpen.value = false; }

// iOS skin: the navigation bar's scroll state, and every destination the
// menu offers (group children included), which the tab bar picks from.
const { scrolled } = useIosNavbar();
const tabItems = computed(() => {
  const out: Item[] = [];
  const walk = (list: Item[]) => {
    for (const it of list) {
      if (it.children) walk(it.children);
      else if (!it.placeholder) out.push(it);
    }
  };
  walk(primary.value);
  // The workspaces behind their own doors can be pinned too.
  if (auth.hasModule("office")) out.push({ name: "office-home", label: "اتوماسیون اداری", icon: "briefcase" });
  if (showCrm.value) out.push({ name: "crm-dashboard", label: "CRM", icon: "contact" });
  // One entry per destination even when two groups share it.
  return out.filter((it, i) => out.findIndex((o) => o.name === it.name) === i);
});

function logout() { auth.logout(); router.push({ name: "login" }); }

// The shell is not the whole app: CRM and the admin panel are their own
// layouts, so this component unmounts and remounts every time someone moves
// between them. The timer was never cleared, so each trip left another one
// running — after a morning of switching, the badge poll was firing a dozen
// times per tick and the browser was spending its network on nothing.
let badgeTimer = 0;
onMounted(() => {
  refreshBadges();
  badgeTimer = window.setInterval(refreshBadges, 30_000);
});
onBeforeUnmount(() => window.clearInterval(badgeTimer));
</script>

<template>
  <div class="min-h-screen md:flex md:gap-4 md:p-4" dir="rtl">
    <!-- Mobile backdrop -->
    <div
      v-if="mobileOpen"
      class="fixed inset-0 bg-black/40 z-[99] md:hidden"
      @click="mobileOpen = false"
    ></div>

    <!-- ============ Sidebar (right in RTL) ============ -->
    <aside
      data-tour="sidebar"
      class="app-sidebar bg-surface shadow-soft flex flex-col shrink-0 transition-transform duration-200
             fixed inset-y-0 right-0 z-[100] w-72 max-w-[85vw] md:max-w-none pb-[env(safe-area-inset-bottom)] md:pb-0 rounded-none h-screen
             md:sticky md:top-4 md:z-auto md:rounded-card md:h-[calc(100vh-2rem)]"
      :class="[
        collapsed ? 'md:w-[76px]' : 'md:w-64',
        mobileOpen ? 'translate-x-0' : 'translate-x-full md:translate-x-0',
      ]"
    >
      <!-- Logo + collapse -->
      <div class="flex items-center gap-3 p-4" :class="collapsed ? 'justify-center' : ''">
        <img src="/apple-touch-icon.png" alt="لوگوی شرکت" class="w-10 h-10 rounded-2xl shrink-0" />
        <span v-if="!collapsed" class="font-bold text-ink flex-1">کاغذ حساس نمابر مهر</span>
        <button
          v-if="!collapsed"
          class="text-slate-400 hover:text-ink"
          @click="collapsed = true"
        ><NavIcon name="chevron" :size="18" /></button>
      </div>
      <button
        v-if="collapsed"
        class="mx-auto mb-2 text-slate-400 hover:text-ink rotate-180"
        @click="collapsed = false"
      ><NavIcon name="chevron" :size="18" /></button>

      <!-- Nav -->
      <nav class="flex-1 overflow-y-auto px-3 space-y-1">
        <template v-for="it in primary" :key="it.name">
          <!-- ===== Group: a heading that folds its destinations away ===== -->
          <template v-if="it.children">
            <button
              class="w-full flex items-center gap-3 rounded-2xl px-3 py-2.5 text-sm transition"
              :class="[
                groupHasActive(it) && !isGroupOpen(it)
                  ? 'bg-slate-100 text-ink'
                  : 'text-slate-500 hover:bg-slate-100',
                collapsed ? 'justify-center' : '',
              ]"
              :title="collapsed ? it.label : ''"
              :aria-expanded="isGroupOpen(it)"
              @click="toggleGroup(it)"
            >
              <NavIcon :name="it.icon" :size="20" />
              <template v-if="!collapsed">
                <span class="flex-1 text-right">{{ it.label }}</span>
                <NavIcon
                  name="chevron"
                  :size="15"
                  class="shrink-0 text-slate-300 transition-transform"
                  :class="isGroupOpen(it) ? '-rotate-90' : ''"
                />
              </template>
            </button>

            <div v-if="!collapsed && isGroupOpen(it)" class="mr-3 pr-3 border-r border-slate-100 space-y-1">
              <button
                v-for="child in it.children"
                :key="child.name"
                class="w-full flex items-center gap-3 rounded-2xl px-3 py-2 text-sm transition"
                :class="child.placeholder
                  ? 'text-slate-300 cursor-default'
                  : childActive(child.name)
                    ? 'bg-panel text-white'
                    : 'text-slate-500 hover:bg-slate-100'"
                :disabled="child.placeholder"
                :title="child.placeholder ? 'هنوز ساخته نشده است' : ''"
                @click="child.placeholder || go(child.name)"
              >
                <NavIcon :name="child.icon" :size="17" />
                <span class="flex-1 text-right">{{ child.label }}</span>
                <!-- These rows name a section that is agreed but not built.
                     Navigating would hit an undefined route, so they are inert
                     and say so rather than failing silently. -->
                <span
                  v-if="child.placeholder"
                  class="text-[10px] rounded-full bg-slate-100 text-slate-400 px-1.5 py-0.5 shrink-0"
                >به‌زودی</span>
              </button>
              <p v-if="!it.children.length" class="text-[11px] text-slate-300 px-3 py-2">
                {{ it.emptyHint }}
              </p>
            </div>
          </template>

          <!-- ===== Plain destination ===== -->
          <button
            v-else
            class="w-full flex items-center gap-3 rounded-2xl px-3 py-2.5 text-sm transition group relative"
            :class="[
              route.name === it.name ? 'bg-panel text-white' : 'text-slate-500 hover:bg-slate-100',
              collapsed ? 'justify-center' : '',
            ]"
            :title="collapsed ? it.label : ''"
            @click="go(it.name)"
          >
            <NavIcon :name="it.icon" :size="20" />
            <span v-if="!collapsed" class="flex-1 text-right">{{ it.label }}</span>
            <span
              v-if="it.badge && it.badge()"
              class="text-[11px] font-bold rounded-full min-w-[20px] h-5 px-1.5 leading-5 text-center"
              :class="route.name === it.name ? 'bg-white/20' : 'bg-slate-200 text-slate-600'"
            >{{ it.badge() }}</span>
          </button>
        </template>

        <!-- Two workspaces of their own, each one door rather than a group
             of rows: their shells take over from there. -->
        <button
          v-if="auth.hasModule('office')"
          class="w-full flex items-center gap-3 rounded-2xl px-3 py-2.5 text-sm transition mt-2 text-slate-500 hover:bg-slate-100"
          :class="collapsed ? 'justify-center' : ''"
          title="اتوماسیون اداری — نامه، کار و گفتگو"
          @click="router.push({ name: 'office-home' })"
        >
          <!-- Not the tray: کارتابل already owns that, and two trays one above
               the other were the pair people misclicked most. -->
          <NavIcon name="briefcase" :size="20" />
          <template v-if="!collapsed">
            <span class="flex-1 text-right">اتوماسیون اداری</span>
            <span
              v-if="chatCount"
              class="bg-accent-500 text-white text-[10px] rounded-full min-w-[18px] px-1 leading-[18px] text-center shrink-0 ltr-nums"
            >{{ chatCount }}</span>
          </template>
        </button>

        <button
          v-if="showCrm"
          class="w-full flex items-center gap-3 rounded-2xl px-3 py-2.5 text-sm transition mt-2 text-slate-500 hover:bg-slate-100"
          :class="collapsed ? 'justify-center' : ''"
          title="CRM — مشتریان و فروش"
          @click="router.push({ name: 'crm-dashboard' })"
        >
          <!-- A contact card, not the group of people «تیم فروش» wears. -->
          <NavIcon name="contact" :size="20" />
          <template v-if="!collapsed">
            <span class="flex-1 text-right">CRM</span>
            <svg class="w-3.5 h-3.5 opacity-40 shrink-0" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
              <path d="M15 3h6v6M10 14 21 3M18 13v6a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V8a2 2 0 0 1 2-2h6" />
            </svg>
          </template>
        </button>

        <!-- فروش ۲: a third workspace of its own, administrators only until
             it is merged into the sales section (apps.sales2.permissions). -->
        <button
          v-if="auth.me?.modules ? auth.hasModule('sales2') : auth.isAdminPanelUser"
          class="w-full flex items-center gap-3 rounded-2xl px-3 py-2.5 text-sm transition mt-2 text-slate-500 hover:bg-slate-100"
          :class="collapsed ? 'justify-center' : ''"
          title="فروش ۲ — پیش‌فاکتور، فاکتور، حواله و دریافت"
          @click="router.push({ name: 'sales2-dashboard' })"
        >
          <NavIcon name="workflow" :size="20" />
          <template v-if="!collapsed">
            <span class="flex-1 text-right">فروش ۲</span>
            <svg class="w-3.5 h-3.5 opacity-40 shrink-0" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
              <path d="M15 3h6v6M10 14 21 3M18 13v6a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V8a2 2 0 0 1 2-2h6" />
            </svg>
          </template>
        </button>

      </nav>

      <!-- Bottom: profile, settings (admin+CEO only), logout -->
      <div class="p-3 border-t border-slate-100 space-y-1">
        <!-- Only when the browser has actually offered the prompt: already
             installed, or a browser that cannot, and this row is not here at
             all. Nobody is told about a button that would do nothing. -->
        <button
          v-if="canInstall"
          class="w-full flex items-center gap-3 rounded-2xl px-3 py-2.5 text-sm
                 text-brand-600 hover:bg-brand-50 transition"
          :class="collapsed ? 'justify-center' : ''"
          :title="collapsed ? 'نصب برنامه' : ''"
          @click="install"
        >
          <NavIcon name="download" :size="20" />
          <span v-if="!collapsed" class="text-right flex-1">نصب برنامه</span>
        </button>
        <button
          class="w-full flex items-center gap-3 rounded-2xl px-3 py-2.5 text-sm text-slate-500 hover:bg-slate-100"
          :class="collapsed ? 'justify-center' : ''"
          @click="go('profile-me')"
        >
          <!-- One person: this row is you, not a group. -->
          <NavIcon name="users" :size="20" />
          <span v-if="!collapsed" class="text-right flex-1">پروفایل من</span>
        </button>
        <button
          v-if="auth.isExecutive || auth.me?.can_manage_modules"
          class="w-full flex items-center gap-3 rounded-2xl px-3 py-2.5 text-sm transition"
          :class="[
            route.name === 'settings' ? 'bg-panel text-white' : 'text-slate-500 hover:bg-slate-100',
            collapsed ? 'justify-center' : '',
          ]"
          :title="collapsed ? 'تنظیمات سایت' : ''"
          @click="go('settings')"
        >
          <NavIcon name="settings" :size="20" />
          <span v-if="!collapsed" class="text-right flex-1">تنظیمات سایت</span>
        </button>
        <!-- Administrators only — a separate application area. -->
        <button
          v-if="auth.isAdminPanelUser"
          class="w-full flex items-center gap-3 rounded-2xl px-3 py-2.5 text-sm text-slate-500 hover:bg-slate-100 transition"
          :class="collapsed ? 'justify-center' : ''"
          :title="collapsed ? 'پنل مدیریت' : ''"
          @click="go('admin-dashboard')"
        >
          <NavIcon name="shield" :size="20" />
          <span v-if="!collapsed" class="text-right flex-1">پنل مدیریت</span>
        </button>
        <button
          class="w-full flex items-center gap-3 rounded-2xl px-3 py-2.5 text-sm text-red-500 hover:bg-red-50"
          :class="collapsed ? 'justify-center' : ''"
          @click="logout"
        >
          <NavIcon name="logout" :size="20" />
          <span v-if="!collapsed" class="text-right flex-1">خروج</span>
        </button>
      </div>
    </aside>

    <!-- ============ Main ============ -->
    <div class="flex-1 min-w-0 flex flex-col gap-4 p-3 md:p-0">
      <!-- Topbar -->
      <header
        class="app-navbar bg-surface rounded-card shadow-soft px-4 md:px-5 py-3 flex items-center justify-between gap-2"
        :class="{ 'is-scrolled': scrolled }"
      >
        <!-- Title (right) + hamburger -->
        <div class="flex items-center gap-2 min-w-0">
          <button
            class="md:hidden text-slate-500 hover:text-ink shrink-0 -mr-1 p-1"
            aria-label="منو"
            @click="mobileOpen = true"
          ><NavIcon name="grid" :size="22" /></button>
          <h1 data-tour="page-title" class="font-bold text-ink truncate">{{ pageTitle }}</h1>
          <span class="text-slate-300 hidden sm:inline">|</span>
          <span class="text-xs text-slate-400 hidden sm:inline">{{ today }}</span>
        </div>

        <!-- iOS skin, desktop: the tab bar sits here, between title and toolbar. -->
        <div v-if="ui.skin === 'ios'" class="ios-tabslot"></div>

        <!-- Actions (left) -->
        <div class="flex items-center gap-2 md:gap-3 shrink-0">
          <div data-tour="search" class="hidden lg:flex items-center gap-2 bg-slate-100 rounded-full px-3 py-1.5 text-sm text-slate-500">
            <NavIcon name="search" :size="16" />
            <input v-model="search" placeholder="جستجو" class="bg-transparent outline-none w-32 text-ink" />
          </div>
          <!-- One control for the whole look: skin + light/dark live together
               inside the palette, so there is no second sun/moon button. -->
          <TourButton :page-title="pageTitle" />
          <ThemePicker />
          <RefreshButton />
          <NotificationBell />
          <div ref="userMenuRoot" data-tour="profile" class="relative">
            <button class="flex items-center gap-2" @click="userMenu = !userMenu">
              <UserAvatar
                :name="auth.me?.display_name_fa"
                :initials="auth.me?.initials"
                :color="auth.me?.avatar_color"
                :image="auth.me?.avatar_image"
                :online="true"
                :size="38"
              />
            </button>
            <div
              v-if="userMenu"
              class="absolute left-0 mt-2 w-48 bg-surface rounded-2xl shadow-pop border border-slate-100 p-2 z-50 animate-pop"
            >
              <div class="px-3 py-2">
                <p class="text-sm font-semibold text-ink">{{ auth.username }}</p>
                <p class="text-xs text-slate-400">{{ auth.me?.job_title_fa }}</p>
              </div>
              <div class="h-px bg-slate-100 my-1"></div>
              <button class="w-full text-right text-sm px-3 py-2 rounded-lg hover:bg-slate-100" @click="go('profile-me'); userMenu = false">پروفایل من</button>
              <button class="w-full text-right text-sm px-3 py-2 rounded-lg text-red-500 hover:bg-red-50" @click="logout">خروج</button>
            </div>
          </div>
        </div>
      </header>

      <!-- Page content -->
      <main class="app-main flex-1 min-w-0">
        <RouterView />
      </main>

      <IosTabBar
        v-if="ui.skin === 'ios'"
        scope="main"
        :items="tabItems"
        :is-active="(n) => route.name === n"
        @go="go"
        @more="mobileOpen = true"
      />

      <!-- The robot's «what's new» after an update, once per person -->
      <WhatsNew />

      <!-- CRM drill-down panel — mounted once, opened from any CRM page -->
      <DrillDrawer v-if="showCrm" />

      <!-- Footer -->
      <footer class="text-center text-xs text-slate-400 py-3">
        شرکت کاغذ حساس نمابر مهر · طراحی و توسعه: <span class="font-medium text-slate-500">فاضل حافظی</span>
        <template v-if="ui.version"> · <span class="ltr-nums" title="نسخه‌ی در حال اجرا روی سرور">نسخه {{ ui.version }}</span></template>
      </footer>
    </div>
  </div>
</template>