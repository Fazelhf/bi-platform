"""
انبار — what is on the shelf in تهران and in کارخانه.

Three layers, narrow to wide:

* `StockItem` (شناسنامه کالا): what makes two rolls the same thing — width,
  length, grammage, paper, colour or design, the machine it fits, core. See
  `spec.py` for how a name, an order row and a hand-typed form all reach it.
* `StockLot` (پارت): the same item in one store, in one kind of carton, of so
  many per carton, from one origin.
* `StockMove` (گردش): every roll in or out, signed. Never edited or deleted;
  a mistake is put right by another move with its reason.

No quantity is stored: on hand is the sum of the moves, and free is that less
what the orders hold (`StockHold`). Orders, production and loads write here by
themselves (`sync.py`); by hand there is only the first count, a receipt, a
return, a transfer, a count and a withdrawal.

The whole module has one switch (`StockSwitch`), off until someone turns it
on. While it is off nothing here reads or writes, and no page outside shows it.

A store keeps books only from its «شروع» (`StockStore.live_at`), once its
first count is in. Before that nothing an order does touches it.
"""
from __future__ import annotations

from django.conf import settings
from django.db import models
from django.db.models import Q

from apps.core.models import TimeStampedModel
from apps.orders.models import Dispatch, Item, JobOutput, OrderLine, Source


class StockSwitch(models.Model):
    """One row, pk 1. No row is off."""

    on = models.BooleanField(default=False)
    by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True,
                           on_delete=models.SET_NULL, related_name="+")
    at = models.DateTimeField(auto_now=True)

    def __str__(self) -> str:
        return "کلید انبار"


class StockStore(models.Model):
    code = models.CharField(max_length=10, choices=Source.choices, primary_key=True)
    live_at = models.DateTimeField(null=True, blank=True)
    live_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True,
                                on_delete=models.SET_NULL, related_name="+")

    def __str__(self) -> str:
        return self.get_code_display()


class StockItem(TimeStampedModel):
    kind = models.CharField(max_length=8, choices=Item.choices, default=Item.ROLL)
    width_mm = models.PositiveSmallIntegerField(null=True, blank=True)
    length_m = models.PositiveSmallIntegerField(null=True, blank=True)
    height_mm = models.PositiveSmallIntegerField(null=True, blank=True)
    label_rows = models.PositiveSmallIntegerField(null=True, blank=True)
    labels_per_roll = models.PositiveIntegerField(null=True, blank=True)
    grammage = models.PositiveSmallIntegerField(null=True, blank=True)
    #: برند و کد کاغذ («کانارکس 04n»); of a label or a ribbon, its material.
    paper = models.CharField(max_length=60, blank=True)
    #: رنگ یا طرح چاپ. Empty is ساده.
    design = models.CharField(max_length=150, blank=True)
    #: The cash machine it is made for («وینکور»), and the core it is wound on.
    model = models.CharField(max_length=40, blank=True)
    core_mm = models.PositiveSmallIntegerField(null=True, blank=True)
    #: Only for what has no size to go by.
    name = models.CharField(max_length=150, blank=True)
    #: All of the above, folded: the one place that says «same item».
    key = models.CharField(max_length=300, unique=True, editable=False)
    min_tehran = models.PositiveIntegerField(null=True, blank=True)
    min_factory = models.PositiveIntegerField(null=True, blank=True)
    note = models.CharField(max_length=300, blank=True)

    class Meta:
        ordering = ("kind", "width_mm", "grammage", "length_m", "height_mm", "id")
        verbose_name = "کالای انبار"

    def __str__(self) -> str:
        from apps.stock.spec import title

        return title(self)


class StockLot(TimeStampedModel):
    item = models.ForeignKey(StockItem, on_delete=models.PROTECT, related_name="lots")
    store = models.CharField(max_length=10, choices=Source.choices)
    carton_type = models.CharField(max_length=60, blank=True)
    per_carton = models.PositiveIntegerField(null=True, blank=True)
    #: «دریافت از حکیم»
    origin = models.CharField(max_length=80, blank=True)
    #: The above, folded, so one shelf is not split by a space in its name.
    key = models.CharField(max_length=200, editable=False)

    class Meta:
        ordering = ("store", "id")
        verbose_name = "پارت"
        constraints = [models.UniqueConstraint(fields=["item", "store", "key"], name="stock_lot_once")]

    def __str__(self) -> str:
        return f"{self.item} · {self.get_store_display()}"


class StockMove(models.Model):
    class Kind(models.TextChoices):
        OPENING = "opening", "موجودی اولیه"
        RECEIPT = "receipt", "رسید"
        PRODUCTION = "production", "تولید"
        RETURN = "return", "برگشتی"
        TRANSFER = "transfer", "انتقال"
        SHIP = "ship", "ارسال سفارش"
        UNDO = "undo", "برگشت ثبت"
        OUT = "out", "خروج"
        COUNT = "count", "اصلاح شمارش"

    lot = models.ForeignKey(StockLot, on_delete=models.PROTECT, related_name="moves")
    kind = models.CharField(max_length=12, choices=Kind.choices)
    qty = models.IntegerField()
    date = models.DateField()
    note = models.CharField(max_length=300, blank=True)
    dispatch = models.ForeignKey(Dispatch, null=True, blank=True, on_delete=models.SET_NULL, related_name="stock_moves")
    output = models.ForeignKey(JobOutput, null=True, blank=True, on_delete=models.SET_NULL, related_name="stock_moves")
    #: The order it went out on, or was made for; says whose, after the load is gone.
    line = models.ForeignKey(OrderLine, null=True, blank=True, on_delete=models.SET_NULL, related_name="stock_moves")
    #: Sent by the form, so a double click records once.
    client_key = models.UUIDField(null=True, blank=True, unique=True)
    by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True,
                           on_delete=models.SET_NULL, related_name="+")
    at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("-id",)
        constraints = [models.CheckConstraint(name="stock_move_not_zero", condition=~Q(qty=0))]


class StockHold(models.Model):
    """رزرو — rolls of a lot kept for an order's load. `dispatch` is empty
    between پشتیبانی's answer and the CEO's signature."""

    lot = models.ForeignKey(StockLot, on_delete=models.PROTECT, related_name="holds")
    line = models.ForeignKey(OrderLine, on_delete=models.CASCADE, related_name="stock_holds")
    dispatch = models.ForeignKey(Dispatch, null=True, blank=True, on_delete=models.CASCADE, related_name="stock_holds")
    qty = models.PositiveIntegerField()
    #: Picked by the storekeeper, so it stays even if the spec does not match.
    manual = models.BooleanField(default=False)
    at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("id",)


class StockLoad(models.Model):
    """A shipped load the store has answered for. `short` is what left with no
    lot to take it from; it waits in «نیاز به رسیدگی» until someone says which."""

    dispatch = models.OneToOneField(Dispatch, on_delete=models.CASCADE, related_name="stock_load")
    short = models.PositiveIntegerField(default=0)
    settled_note = models.CharField(max_length=300, blank=True)
    settled_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True,
                                   on_delete=models.SET_NULL, related_name="+")
