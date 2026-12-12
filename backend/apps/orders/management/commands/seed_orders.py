"""
Sample orders for سفارش و تولید, at every point of the road.

Built from the paper forms the department sent (۱۶ آذر ۱۴۰۵ and its
neighbours), with the real people, products and customers of this database,
and pushed forward through the same `workflow` the screens use — so every
signature on a sample row is a real event, signed by the person whose job
it is.

    python manage.py seed_orders            # adds the samples
    python manage.py seed_orders --clear    # removes the samples only (real orders stay)
    python manage.py seed_orders --reset    # deletes ALL orders first — local use only

Every sample sheet's note starts with «[نمونه]», so they are easy to spot.
"""
from datetime import timedelta

from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from apps.core.models import Notification
from apps.crm.models import Customer, Product
from apps.orders import roles, workflow
from apps.orders.models import (
    Counter, Dispatch, LineEvent, OrderLine, OrderSheet, ProductionJob, Stage,
)
from apps.production.models import DimMachine

User = get_user_model()
TAG = "[نمونه]"


def find_user(*names):
    for n in names:
        u = User.objects.filter(username=n, is_active=True).first()
        if u:
            return u
    return None


def find_customer(word):
    return Customer.objects.filter(dataset="real", name_fa__contains=word).first()


def find_product(width, length, printed=False):
    """The catalogue row of exactly this size (plain or printed), if there is one."""
    from apps.orders.views import _parse_size

    best = None
    for p in Product.objects.filter(dataset="real", is_active=True).order_by("id"):
        if "لیبل" in p.name_fa or _parse_size(p.name_fa) != (width, length):
            continue
        is_printed = "چاپ" in p.name_fa
        if is_printed == printed:
            return p
        best = best or p
    return best


class Command(BaseCommand):
    help = "Add sample سفارش و تولید data at every stage (uses real users, products and customers)."

    def add_arguments(self, parser):
        parser.add_argument("--clear", action="store_true", help="Remove the sample sheets only, and add nothing.")
        parser.add_argument("--reset", action="store_true", help="Delete every order, job and dispatch first (local use only).")

    @transaction.atomic
    def handle(self, *args, **opts):
        if opts["clear"]:
            ids = list(OrderSheet.objects.filter(Q(note__startswith=TAG) | Q(is_demo=True)).values_list("id", flat=True))
            Notification.objects.filter(target_label="orders.OrderSheet", target_id__in=[str(i) for i in ids]).delete()
            OrderSheet.objects.filter(id__in=ids).delete()
            Counter.objects.filter(prefix__endswith="-DEMO").delete()
            self.stdout.write(f"removed {len(ids)} sample/demo sheets")
            return
        if opts["reset"]:
            ids = list(OrderSheet.objects.values_list("id", flat=True))
            Notification.objects.filter(target_label="orders.OrderSheet").delete()
            OrderSheet.objects.all().delete()
            Counter.objects.all().delete()
            self.stdout.write(f"deleted {len(ids)} sheets")

        self.team_rep = find_user("parsa", "m.mahdavi")
        self.team_rep2 = find_user("m.ghanbari", "m.momeni") or self.team_rep
        self.team_mgr = find_user("shahan")
        self.bank_rep = find_user("n.komijani")
        self.bank_mgr = find_user("monazah")
        self.b2b_mgr = find_user("b2b_mgr")
        self.support = (roles.support_users() or [None])[0]
        self.ceo = find_user("ceo") or (roles.ceo_users() or [None])[0]
        self.factory = (roles.factory_users() or [None])[0]
        if not all([self.team_rep, self.team_mgr, self.support, self.ceo, self.factory]):
            raise CommandError("کاربران لازم (کارشناس فروش، مدیر فروش، پشتیبانی، مدیرعامل، کارخانه) پیدا نشدند.")
        self.machines = list(DimMachine.objects.filter(is_active=True).order_by("sort_order"))
        self.today = timezone.localdate()

        made = []
        # 1 — bank sheet, waiting on the bank sales manager
        made.append(self.sheet(self.bank_rep or self.team_rep, "organizational", [
            self.row(79, 240, 55, "چاپی", "بانک صادرات فارس", "صادرات", 500, marketer=self.bank_rep, settle="۶۰ روزه"),
            self.row(79, 240, 55, "ساده", "بانک صادرات اردبیل", "صادرات", 50, marketer=self.bank_rep),
            self.row(79, 40, 55, "ساده", "بانک صادرات اردبیل", "صادرات", 150, marketer=self.bank_rep),
            self.row(79, 240, 55, "بلک", "بانک سپه شعبه مرکزی", "سپه", 20, marketer=self.bank_rep),
            self.row(79, 240, 55, "چاپی", "بانک رفاه شیراز", "رفاه", 2500, marketer=self.bank_rep,
                     print_text="بانک رفاه", prio="urgent"),
        ], until=Stage.SALES, late_days=3))

        # 2 — team sheet the sales manager signed; with پشتیبانی now
        made.append(self.sheet(self.team_rep, "team", [
            self.row(57, 12, 48, "ساده", "امیری اهواز", "امیری", 240, per_carton=120, cartons=2, settle="نقد"),
            self.row(79, 26, 48, "ساده", "خلیلی اصفهان", "خلیلی", 5600, per_carton=70, cartons=80, settle="نقد"),
        ], until=Stage.SUPPORT))

        # 3 — split by پشتیبانی, waiting on the CEO
        made.append(self.sheet(self.team_rep2, "team", [
            self.row(57, 16, 48, "ساده", "دهقان کرج", "دهقان", 1400, per_carton=140, cartons=10, settle="چک ۳۰ روزه"),
            self.row(57, 16, 48, "ساده", "دهقان کرج", "دهقان", 1200, per_carton=120, cartons=10, settle="چک ۳۰ روزه"),
        ], until=Stage.CEO, alloc=[(1400, 0, 0), (0, 600, 600)]))

        # 4 — signed by all; job waiting in the factory queue, stock ready
        made.append(self.sheet(self.team_rep, "team", [
            self.row(79, 240, 55, "ساده", "عاشوری کرج", "عاشوری", 240, per_carton=60, cartons=4, settle="۶۰ روزه"),
            self.row(79, 240, 55, "ساده", "واعظی قم", "واعظی", 3000, per_carton=60, cartons=50,
                     settle="۶۰ روزه", prio="critical", due=5),
        ], until=Stage.EXECUTION, alloc=[(240, 0, 0), (0, 1000, 2000)]))

        d = Dispatch.objects.filter(line__sheet=made[-1], status=Dispatch.Status.READY).order_by("id").first()
        if d:
            workflow.plan_dispatch(d, self.support, self.today + timedelta(days=2), "با بار تهران")

        # 5 — in production: scheduled and partly made
        s5 = self.sheet(self.team_mgr, "team", [
            self.row(80, 50, 55, "چاپی", "واعظی قم", "واعظی", 4000, per_carton=50, cartons=80,
                     print_text="فروشگاه زنجیره‌ای", due=10),
        ], until=Stage.EXECUTION, alloc=[(0, 0, 4000)])
        made.append(s5)
        self.produce(s5, schedule_in=0, outputs=[1500], machine=0)

        # 6 — made, part shipped
        s6 = self.sheet(self.team_rep2, "team", [
            self.row(57, 25, 48, "ساده", "امیری اهواز", "امیری", 3600, per_carton=120, cartons=30),
        ], until=Stage.EXECUTION, alloc=[(1600, 0, 2000)])
        made.append(s6)
        self.produce(s6, schedule_in=-2, outputs=[1200, 800], machine=1, finish=True)
        self.ship(s6, parts=[(1600, "بارنامه ۴۵۱۲ · آقای رضایی")])

        # 7 — delivered, closed
        s7 = self.sheet(self.b2b_mgr or self.team_mgr, "b2b" if self.b2b_mgr else "team", [
            self.row(79, 80, 55, "ساده", "خلیلی اصفهان", "خلیلی", 1000, per_carton=50, cartons=20),
        ], until=Stage.EXECUTION, alloc=[(0, 1000, 0)])
        made.append(s7)
        self.ship(s7, parts=[(1000, "پیک تهران")], deliver=True)

        # 8 — one row back for correction, one rejected
        s8 = self.sheet(self.team_rep, "team", [
            self.row(57, 40, 48, "ساده", "دهقان کرج", "دهقان", 600, per_carton=100, cartons=6),
            self.row(110, 16, 55, "ساده", "عاشوری کرج", "عاشوری", 50),
        ], until=Stage.SALES)
        lines = list(s8.lines.order_by("row"))
        workflow.decide(lines[0], self.team_mgr, "revision", "تعداد در کارتن باید ۱۲۰ باشد.")
        workflow.decide(lines[1], self.team_mgr, "reject", "این سایز را تولید نمی‌کنیم؛ با مشتری هماهنگ شد.")
        made.append(s8)

        # 9 — a draft nobody has sent yet
        made.append(self.sheet(self.team_rep, "team", [
            self.row(79, 240, 55, "ساده", "واعظی قم", "واعظی", 600, per_carton=60, cartons=10),
        ], until=Stage.DRAFT))

        self.stdout.write(self.style.SUCCESS(
            f"{len(made)} sample sheets: " + ", ".join(s.number or f"draft#{s.pk}" for s in made)))

    # -- builders -----------------------------------------------------------
    def row(self, width, length, grammage, print_type, customer_label, customer_word, rolls,
            per_carton=None, cartons=None, marketer=None, settle="", print_text="", prio="normal", due=None):
        product = find_product(width, length, printed=print_type == "چاپی")
        customer = find_customer(customer_word)
        return dict(
            product=product, product_label=product.name_fa if product else f"{width} - {length} - {print_type}",
            width_mm=width, length_m=length, grammage=grammage, paper_type="حرارتی",
            print_type=print_type, print_text=print_text, carton_type="سفید عمومی",
            per_carton=per_carton, cartons=cartons,
            rolls=rolls if not (per_carton and cartons) else per_carton * cartons,
            customer=customer, customer_name=customer_label, note="" if customer else "",
            marketer=marketer, marketer_name=str(marketer or ""), settlement=settle, priority=prio,
            due_date=self.today + timedelta(days=due) if due else None,
        )

    def sheet(self, by, channel, rows, until, alloc=None, late_days=0):
        s = OrderSheet.objects.create(channel=channel, created_by=by, note=f"{TAG} برگه‌ی آزمایشی", is_demo=True)
        for i, r in enumerate(rows, start=1):
            r = dict(r)
            if not r["marketer"]:
                r["marketer"], r["marketer_name"] = by, str(by)
            line = OrderLine.objects.create(sheet=s, row=i, stage=Stage.DRAFT, stage_since=timezone.now(), **r)
            workflow.log(line, LineEvent.Action.CREATED, by, "ثبت‌کننده")
        if until == Stage.DRAFT:
            return s
        workflow.submit(s, by)
        order = [Stage.SALES, Stage.SUPPORT, Stage.CEO, Stage.EXECUTION]
        for idx, line in enumerate(s.lines.order_by("row")):
            while order.index(line.stage) < order.index(until):
                signer = {Stage.SALES: s.sales_manager, Stage.SUPPORT: self.support, Stage.CEO: self.ceo}[line.stage]
                a = None
                if line.stage == Stage.SUPPORT:
                    f, t, p = alloc[idx] if alloc else (0, 0, line.rolls)
                    a = {"factory": f, "tehran": t, "produce": p}
                line = workflow.decide(line, signer, "approve", allocation=a)
            if late_days:
                OrderLine.objects.filter(pk=line.pk).update(
                    stage_since=timezone.now() - timedelta(days=late_days))
        s.refresh_from_db()
        return s

    def produce(self, sheet, schedule_in, outputs, machine=0, finish=False):
        m = self.machines[machine % len(self.machines)] if self.machines else None
        for job in ProductionJob.objects.filter(line__sheet=sheet):
            workflow.schedule(job, self.factory, m, self.today + timedelta(days=schedule_in), 1)
            for k, q in enumerate(outputs):
                workflow.add_output(job, self.factory, q, self.today + timedelta(days=schedule_in + k),
                                    shift="صبح" if k % 2 == 0 else "عصر")
            if finish:
                workflow.finish(job, self.factory)

    def ship(self, sheet, parts, deliver=False):
        for qty, carrier in parts:
            d = Dispatch.objects.filter(line__sheet=sheet, status=Dispatch.Status.READY).order_by("id").first()
            if not d:
                return
            d = workflow.ship(d, self.support, self.today - timedelta(days=1), qty=min(qty, d.qty), carrier=carrier)
            if deliver:
                workflow.deliver(d, self.support, self.today)
