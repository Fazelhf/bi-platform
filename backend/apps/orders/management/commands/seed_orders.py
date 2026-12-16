"""
Sample orders for سفارش و تولید, at every point of the road.

Built from the paper forms the department sent (۱۶ آذر ۱۴۰۵ and its
neighbours), with the real people, products and customers of this database,
and pushed forward through the same `workflow` the screens use — so every
signature on a sample row is a real event, signed by the person whose job
it is.

    python manage.py seed_orders            # adds the samples, as «دمو» sheets
    python manage.py seed_orders --real     # as ordinary sheets: real numbers, کارتابل, notices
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
from apps.orders import planning, roles, workflow
from apps.orders.models import (
    Counter, Dispatch, LineEvent, OrderLine, OrderSheet, ProductionJob, Stage, tidy_counter,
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
        parser.add_argument("--real", action="store_true", help="Ordinary sheets instead of «دمو» ones.")
        parser.add_argument("--reset", action="store_true", help="Delete every order, job and dispatch first (local use only).")

    @transaction.atomic
    def handle(self, *args, **opts):
        if opts["clear"]:
            ids = list(OrderSheet.objects.filter(Q(note__startswith=TAG) | Q(is_demo=True)).values_list("id", flat=True))
            numbers = [*OrderSheet.objects.filter(id__in=ids, is_demo=False).values_list("number", flat=True),
                       *ProductionJob.objects.filter(line__sheet__in=ids, line__sheet__is_demo=False)
                       .values_list("number", flat=True)]
            Notification.objects.filter(target_label="orders.OrderSheet", target_id__in=[str(i) for i in ids]).delete()
            OrderSheet.objects.filter(id__in=ids).delete()
            Counter.objects.filter(prefix__endswith="-DEMO").delete()
            for n in numbers:
                tidy_counter(n)
            self.stdout.write(f"removed {len(ids)} sample/demo sheets")
            return
        if opts["reset"]:
            ids = list(OrderSheet.objects.values_list("id", flat=True))
            Notification.objects.filter(target_label="orders.OrderSheet").delete()
            OrderSheet.objects.all().delete()
            Counter.objects.all().delete()
            self.stdout.write(f"deleted {len(ids)} sheets")

        self.demo = not opts["real"]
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
        self.machines = list(DimMachine.objects.filter(
            is_active=True, kind=DimMachine.Kind.CUTTING).order_by("sort_order"))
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
            d = workflow.release(d, made[-1].sales_manager, True)
            workflow.plan_dispatch(d, self.factory, self.today + timedelta(days=2), "با بار تهران")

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

        # more of the ordinary: a full morning for the CEO to sign in one go,
        # and the same for مدیر فروش, پشتیبانی and the factory
        made.append(self.sheet(self.team_rep, "team", [
            self.row(79, 240, 55, "ساده", "واعظی قم", "واعظی", 1800, per_carton=60, cartons=30, settle="چک ۶۰ روزه", due=6),
            self.row(57, 25, 48, "ساده", "امیری اهواز", "امیری", 2400, per_carton=120, cartons=20, settle="نقد"),
            self.row(79, 80, 55, "ساده", "خلیلی اصفهان", "خلیلی", 750, per_carton=50, cartons=15, settle="چک ۳۰ روزه", prio="urgent", due=3),
        ], until=Stage.CEO, alloc=[(0, 800, 1000), (0, 0, 2400), (0, 750, 0)]))
        made.append(self.sheet(self.bank_rep or self.team_rep, "organizational", [
            self.row(79, 240, 55, "چاپی", "بانک رفاه شیراز", "رفاه", 3000, per_carton=60, cartons=50,
                     marketer=self.bank_rep, print_text="بانک رفاه", settle="۶۰ روزه", due=12),
            self.row(79, 40, 55, "بلک", "بانک سپه شعبه مرکزی", "سپه", 500, per_carton=100, cartons=5,
                     marketer=self.bank_rep, settle="۹۰ روزه"),
        ], until=Stage.CEO, alloc=[(0, 0, 3000), (0, 200, 300)]))
        made.append(self.sheet(self.team_rep2, "team", [
            self.row(80, 50, 55, "ساده", "عاشوری کرج", "عاشوری", 1000, per_carton=50, cartons=20, settle="نقد", due=8),
            self.row(57, 12, 48, "ساده", "دهقان کرج", "دهقان", 1200, per_carton=120, cartons=10, settle="نقد"),
        ], until=Stage.SUPPORT))
        made.append(self.sheet(self.team_rep2, "team", [
            self.row(79, 26, 48, "ساده", "خلیلی اصفهان", "خلیلی", 2100, per_carton=70, cartons=30, settle="چک ۶۰ روزه"),
            self.row(57, 16, 48, "ساده", "امیری اهواز", "امیری", 1400, per_carton=140, cartons=10, settle="نقد"),
        ], until=Stage.SALES))
        made.append(self.sheet(self.team_rep, "team", [
            self.row(79, 240, 55, "ساده", "دهقان کرج", "دهقان", 900, per_carton=60, cartons=15, settle="۶۰ روزه", due=7),
            self.row(79, 80, 55, "ساده", "واعظی قم", "واعظی", 1500, per_carton=50, cartons=30, settle="چک ۳۰ روزه", due=9),
        ], until=Stage.EXECUTION, alloc=[(0, 400, 500), (600, 0, 900)]))

        # «فرم لیبل»: labels and a ribbon on one sheet
        made.append(self.sheet(self.team_rep2, "team", [
            self.label("label", 57, 40, "حرارتی", "عاشوری کرج", "عاشوری", 60, 4, rows=1, count=750, settle="۲۰ روزه"),
            self.label("label", 35, 25, "کاغذی", "واعظی قم", "واعظی", 18, 3, rows=3, count=6000, settle="نقد"),
            self.label("ribbon", 110, 300, "وکس", "واعظی قم", "واعظی", 36, 1, settle="نقد"),
        ], until=Stage.SALES, form="label"))
        made.append(self.sheet(self.team_rep, "team", [
            self.label("label", 50, 40, "حرارتی", "دهقان کرج", "دهقان", 60, 10, rows=1, count=750, settle="نقد", due=4),
            self.label("label", 100, 80, "کاغذی", "خلیلی اصفهان", "خلیلی", 16, 5, rows=1, count=500, settle="چک ۳۰ روزه"),
        ], until=Stage.CEO, alloc=[(0, 120, 480), (0, 0, 80)], form="label"))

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

    def label(self, item, width, second, paper, customer_label, word, per_carton, cartons,
              rows=None, count=None, settle="", due=None):
        r = self.row(width, second, None, "ساده", customer_label, word, 0,
                     per_carton=per_carton, cartons=cartons, settle=settle, due=due)
        r.update(item=item, product=None, paper_type=paper, carton_type="", label_rows=rows, labels_per_roll=count,
                 product_label=f"{'ریبون' if item == 'ribbon' else 'لیبل'} {width}*{second} - {paper}")
        if item == "label":
            r.update(height_mm=second, length_m=None)
        else:
            r["print_type"] = ""
        return r

    def sheet(self, by, channel, rows, until, alloc=None, late_days=0, form="roll"):
        s = OrderSheet.objects.create(form=form, channel=channel, created_by=by, note=f"{TAG} برگه‌ی آزمایشی", is_demo=self.demo)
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
                    a = {"tehran": alloc[idx][1] if alloc else 0}
                line = workflow.decide(line, signer, "approve", allocation=a)
            if until == Stage.EXECUTION and alloc and alloc[idx][0]:
                # The factory answered: this many in its store, the rest made.
                f, _, p = alloc[idx]
                planning.supply(line, self.support if line.bought else self.factory, f, self.today + timedelta(days=4) if p else None)
            if late_days:
                OrderLine.objects.filter(pk=line.pk).update(
                    stage_since=timezone.now() - timedelta(days=late_days))
        s.refresh_from_db()
        return s

    def produce(self, sheet, schedule_in, outputs, machine=0, finish=False):
        m = self.machines[machine % len(self.machines)] if self.machines else None
        for job in ProductionJob.objects.filter(line__sheet=sheet):
            planning.add_run(job, self.factory, self.today + timedelta(days=schedule_in), m, sequence=1)
            for k, q in enumerate(outputs):
                planning.add_output(job, self.factory, q, self.today + timedelta(days=schedule_in + k),
                                    shift="صبح" if k % 2 == 0 else "عصر")
            if finish:
                planning.finish(job, self.factory)

    def ship(self, sheet, parts, deliver=False):
        for qty, carrier in parts:
            d = Dispatch.objects.filter(line__sheet=sheet, status=Dispatch.Status.READY).order_by("id").first()
            if not d:
                return
            d = workflow.release(d, sheet.sales_manager, True)
            by = self.support if d.source == "tehran" else self.factory
            d = workflow.ship(d, by, self.today - timedelta(days=1), qty=min(qty, d.qty), carrier=carrier)
            if deliver:
                workflow.deliver(d, by, self.today)
