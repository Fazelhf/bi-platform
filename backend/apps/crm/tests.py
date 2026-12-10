"""
CRM tests, centred on the thing that actually went wrong in production.

The company's real customer file and a fabricated showroom live in the same
tables, told apart by one column. Two failure modes matter, and only one of
them is visible on screen:

* **A leak.** The showroom shows a real customer, or the real file shows an
  invented one. Loud, and someone reports it.
* **A silent skip.** The importer decides the real data is already loaded when
  it is not, and never runs. Nothing errors, the pages fill with the demo set
  wearing the «واقعی» label, and it reads as working. This is what happened on
  the server: migration 0004 defaults `dataset` to "real", so the generated
  demo set that predated the column arrived labelled real, and a guard that
  asked «are there real rows?» answered yes.

So the guard is tested by its real question — «did *this command* write
anything?» — and the answer keys on the «didar-» codes only the importer
mints.
"""
import re
from collections import defaultdict
from datetime import timedelta
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.db import transaction
from django.db.models import Sum
from django.db.utils import IntegrityError
from django.utils import timezone
from rest_framework.test import APITestCase

from apps.crm import matching, merge as crm_merge, reports as rpt
from apps.crm.arpa_import import dec as inv_dec, invoice_code
from apps.crm.matching import CustomerIndex, Method
from apps.crm.didar_import import Importer as DidarImporter, fit
from apps.crm.people import RepMatcher
from apps.crm.models import (
    Activity, Customer, CustomerExternalRef, CustomerMatchCandidate, Dataset,
    Deal, DealItem, ExternalSource, PipelineStage, Product, SalesInvoice,
    SalesInvoiceItem, Task,
    DismissedParty,
)
from apps.sales.models import DimEmployee, EmployeeChannel, SalesChannel


def _user(username, role, department="", dataset="real"):
    User = get_user_model()
    return User.objects.create_user(
        username=username, password="pw12345!", role=role,
        department=department, crm_dataset=dataset,
    )


class DatasetTestCase(APITestCase):
    """One customer and one deal on each side, deliberately alike."""

    def setUp(self):
        now = timezone.now()
        self.real_customer = Customer.objects.create(
            code="didar-pe-1759", name_fa="بانک ملی خراسان رضوی",
            dataset=Dataset.REAL, first_contact_at=now - timedelta(days=90),
        )
        self.demo_customer = Customer.objects.create(
            code="cust-2082", name_fa="مشتری نمایشی",
            dataset=Dataset.DEMO, first_contact_at=now - timedelta(days=90),
        )
        for customer, ds, code in (
            (self.real_customer, Dataset.REAL, "didar-d-125"),
            (self.demo_customer, Dataset.DEMO, "deal-9001"),
        ):
            Deal.objects.create(
                code=code, title=f"معامله {code}", customer=customer,
                dataset=ds, opened_at=now - timedelta(days=30),
            )

        self.ceo = _user("ceo", "executive")
        self.rep = _user("rep", "manager", "sales_team")


class DatasetIsolationTests(DatasetTestCase):
    """
    The demo showroom was removed. Old databases still hold `dataset` values
    and old accounts still hold a `crm_dataset` preference; neither may bring
    a fabricated row back onto a screen.
    """

    def test_an_old_demo_preference_still_reads_the_real_file(self):
        self.ceo.crm_dataset = "demo"
        self.ceo.save(update_fields=["crm_dataset"])
        self.client.force_authenticate(self.ceo)

        names = [r["name_fa"] for r in self.client.get("/api/crm/customers/").data["results"]]
        self.assertEqual(names, ["بانک ملی خراسان رضوی"])

    def test_new_rows_are_always_real(self):
        self.rep.crm_dataset = "demo"
        self.rep.save(update_fields=["crm_dataset"])
        self.client.force_authenticate(self.rep)

        res = self.client.post("/api/crm/customers/", {"name_fa": "مشتری تازه"})
        self.assertEqual(res.status_code, 201, res.data)
        self.assertEqual(
            Customer.objects.get(name_fa="مشتری تازه").dataset, Dataset.REAL
        )

    def test_the_switch_endpoint_is_gone(self):
        # Checked by URL resolution rather than by requesting it: an unmatched
        # URL renders Django's debug 404 page, whose template-context copy
        # breaks under Python 3.14 on this Django version — an unrelated error
        # that would mask what this test is about.
        from django.urls import Resolver404, resolve
        with self.assertRaises(Resolver404):
            resolve("/api/crm/dataset/")

        self.client.force_authenticate(self.rep)
        self.assertNotIn("dataset", self.client.get("/api/crm/me/").data)

    def test_funnel_stages_do_not_mix_the_two_vocabularies(self):
        """
        Both datasets name their stages «ارتباط مشتری». Unfiltered, the funnel
        drew every stage twice — the duplicate rows reported from the CRM.
        """
        for ds in (Dataset.REAL, Dataset.DEMO):
            PipelineStage.objects.create(
                code=f"st-contact-{ds}", name_fa="ارتباط مشتری",
                order=1, dataset=ds,
            )
        rows = rpt.report_funnel(rpt.Filters.from_query({}, "real"))["rows"]
        self.assertEqual([r["label"] for r in rows], ["ارتباط مشتری"])



class ColumnWidthTests(APITestCase):
    """
    The class of bug that only production could see.

    SQLite ignores `VARCHAR(n)` completely, so an over-long value writes clean
    in development and the import looks correct. PostgreSQL does not, and the
    server stopped on «value too long for type character varying(40)» — after
    the import had already been declared working here.

    `fit` asks the model for the width instead of the call site guessing it,
    which is what these lock in: the two real offenders, and the property that
    a clamp is derived rather than typed.
    """

    def test_clamps_to_the_field_s_own_limit(self):
        long_phone = "02196052633 مدیریت اداره خرید و فروش اقلام عمده شرکت"
        self.assertGreater(len(long_phone), 40)
        self.assertEqual(len(fit(Customer, "phone", long_phone)), 40)

        from apps.crm.models import Activity
        self.assertEqual(len(fit(Activity, "note", "ن" * 900)), 500)

    def test_uses_the_model_rather_than_a_written_number(self):
        """`note` was hand-sliced to 2000 against a 500-wide column; the point
        of deriving the limit is that such a slice cannot drift again."""
        limit = Customer._meta.get_field("name_fa").max_length
        self.assertEqual(len(fit(Customer, "name_fa", "ا" * (limit + 50))), limit)

    def test_none_and_numbers_survive(self):
        self.assertEqual(fit(Customer, "phone", None), "")
        self.assertEqual(fit(Customer, "phone", 2196052633), "2196052633")


class IdentityLayerTests(DatasetTestCase):
    """
    A customer has to be reachable by *each* source system's own id.

    Until accounting arrived there was one source, and `Customer.code` could
    carry both the row's name and its origin («didar-co-46206»). A second
    source breaks that: آرپا's کد طرف حساب has nowhere to live, so the same
    company is imported again under a new code and every per-customer figure
    silently splits in two.
    """

    def test_the_importer_files_the_didar_id_where_a_second_source_can_look(self):
        """
        The id has to end up somewhere queryable — not only inside `code`.
        Same «pe-…» / «co-…» form migration 0006 backfilled onto the
        customers already in the production database.
        """
        DidarImporter()._link("pe-1759", self.real_customer, self.real_customer.name_fa)

        ref = self.real_customer.external_refs.get(source=ExternalSource.DIDAR)
        self.assertEqual(ref.external_id, "pe-1759")
        self.assertEqual(ref.external_name, self.real_customer.name_fa)

    def test_link_is_idempotent_and_survives_a_rename(self):
        """
        The importer runs again whenever a fresher export arrives. A second
        run must update the row it already wrote, not add a second id — and a
        company renamed in دیدار must keep its id rather than fork.
        """
        DidarImporter()._link("pe-1759", self.real_customer, self.real_customer.name_fa)
        self.real_customer.name_fa = "نام تازه"
        self.real_customer.save(update_fields=["name_fa", "updated_at"])
        DidarImporter()._link("pe-1759", self.real_customer, self.real_customer.name_fa)

        self.assertEqual(self.real_customer.external_refs.count(), 1)
        ref = self.real_customer.external_refs.get(source=ExternalSource.DIDAR)
        self.assertEqual(ref.external_name, "نام تازه")

    def test_one_source_id_cannot_name_two_customers(self):
        """
        The constraint that makes a merge decision final. Without it a later
        import pass could quietly attach آرپا's کد ۴۰۰۷۲۱ to a different
        customer than the reviewer chose, and nothing would complain.
        """
        other = Customer.objects.create(
            code="didar-co-duplicate", name_fa="شرکت دوم",
            first_contact_at=timezone.now(),
        )
        CustomerExternalRef.objects.create(
            source=ExternalSource.ARPA, external_id="400721",
            customer=self.real_customer,
        )
        with self.assertRaises(IntegrityError), transaction.atomic():
            CustomerExternalRef.objects.create(
                source=ExternalSource.ARPA, external_id="400721", customer=other,
            )

    def test_the_same_id_may_repeat_across_sources(self):
        """دیدار and آرپا number their parties independently; «۱۰۰» in one is
        unrelated to «۱۰۰» in the other, so the key is the pair."""
        CustomerExternalRef.objects.create(
            source=ExternalSource.ARPA, external_id="100",
            customer=self.real_customer,
        )
        CustomerExternalRef.objects.create(
            source=ExternalSource.DIDAR, external_id="100",
            customer=self.real_customer,
        )
        self.assertEqual(
            self.real_customer.external_refs.filter(external_id="100").count(), 2
        )


class InvoiceSeparationTests(DatasetTestCase):
    """
    Invoice money and deal money must not be the same number.

    `Deal.amount_rial` comes from دیدار and دیدار's own reports are built on
    it — the importer checks itself against those totals. An invoice is what
    accounting actually billed. Keeping them apart is what lets «چقدر از کاریز
    فاکتور شد» be a question with an answer instead of a tautology.
    """

    def setUp(self):
        super().setUp()
        self.customer = self.real_customer

    def _invoice(self, number, kind, amount):
        return SalesInvoice.objects.create(
            code=f"arpa-inv-{number}", number=number, kind=kind,
            customer=self.customer, issued_at=timezone.now().date(),
            amount_rial=amount,
        )

    def test_invoicing_a_customer_leaves_the_deal_untouched(self):
        deal = Deal.objects.filter(customer=self.customer).first()
        if deal is None:
            self.skipTest("fixture has no deal for this customer")
        before = deal.amount_rial

        self._invoice("1001", SalesInvoice.Kind.SALE, 5_000_000)

        deal.refresh_from_db()
        self.assertEqual(deal.amount_rial, before)

    def test_a_return_sums_against_the_sale_it_reverses(self):
        """
        آرپا writes مرجوعی with a negative مبلغ فروش. Storing the sign as
        given means a plain SUM over a period is already net of returns —
        the alternative is every report remembering to subtract, and one of
        them eventually not doing it.
        """
        self._invoice("1002", SalesInvoice.Kind.SALE, 10_000_000)
        self._invoice("1003", SalesInvoice.Kind.RETURN, -4_000_000)

        total = SalesInvoice.objects.filter(customer=self.customer).aggregate(
            t=Sum("amount_rial")
        )["t"]
        self.assertEqual(total, 6_000_000)

    def test_a_line_survives_a_product_the_catalogue_does_not_have(self):
        """
        The آرپا catalogue and the دیدار one only partly line up. A sale of an
        unmappable product is still revenue, so the line keeps the source's
        own code and name and refuses to be dropped.
        """
        invoice = self._invoice("1004", SalesInvoice.Kind.SALE, 3_000_000)
        item = SalesInvoiceItem.objects.create(
            invoice=invoice, product=None,
            product_code="51300", product_name="49 - 16 - ساده",
            quantity=7200, unit_price_rial=115_500, amount_rial=831_600_000,
        )
        self.assertIsNone(item.product)
        self.assertEqual(invoice.items.count(), 1)


class NormalisationTests(APITestCase):
    """
    The folding is what makes the exact-name tier work at all.

    آرپا writes legacy Persian — Arabic ي (U+064A) and ك (U+0643) — and دیدار
    writes ی and ک. Compared as typed, the same company name from the two
    systems is two different strings, and every tier below «exact name» would
    have to carry the whole customer file.
    """

    def test_the_two_systems_spell_the_same_name_identically_once_folded(self):
        arpa = "شرکت خدمات بهداشتي آواي سلامت پارس"   # ي, ك
        didar = "شرکت خدمات بهداشتی آوای سلامت پارس"   # ی, ک
        self.assertNotEqual(arpa, didar)
        self.assertEqual(matching.name_key(arpa), matching.name_key(didar))

    def test_descriptive_words_do_not_identify_a_company(self):
        self.assertEqual(
            matching.name_key("شرکت بازرگانی ایران ارقام سهامی خاص"),
            matching.name_key("ایران ارقام"),
        )
        self.assertEqual(matching.name_key("آقای انجوی"), matching.name_key("انجوی"))

    def test_zwnj_and_persian_digits_fold(self):
        self.assertEqual(matching.name_key("نمابر\u200cمهر"), "نمابر مهر")
        self.assertEqual(matching.phone_key("۰۲۱۴۴۶۴۱۳۳۰"), "44641330")

    def test_phone_key_sees_through_dialling_prefixes(self):
        for written in ("02144641330", "44641330", "021-4464-1330", "+982144641330"):
            self.assertEqual(matching.phone_key(written), "44641330", written)

    def test_a_short_number_is_not_a_key(self):
        """Four digits shared by hundreds of rows would match everything."""
        self.assertEqual(matching.phone_key("4464"), "")
        self.assertEqual(matching.id_key("123"), "")


class PlaceGuardTests(APITestCase):
    """
    The false positive that set the threshold policy.

    «بانک کشاورزی ایلام» and «بانک کشاورزی گیلان» are 86% alike by character
    overlap — above any fuzzy threshold worth having — and are branches in
    provinces 900km apart. A bank with a branch in every province makes string
    similarity actively dangerous, so a disagreement about *place* vetoes the
    similarity rather than being outweighed by it.
    """

    def test_two_provinces_are_not_one_customer(self):
        self.assertGreater(
            matching.similarity("بانک کشاورزی ایلام", "بانک کشاورزی گیلان"),
            matching.FUZZY_FLOOR,
        )
        self.assertTrue(
            matching.place_conflict("بانک کشاورزی ایلام", "بانک کشاورزی گیلان")
        )

    def test_silence_about_place_is_not_disagreement(self):
        """«بانک سینا» and «بانک سینا تهران» may well be one account."""
        self.assertFalse(matching.place_conflict("بانک سینا", "بانک سینا تهران"))

    def test_the_same_place_written_twice_is_agreement(self):
        self.assertFalse(
            matching.place_conflict("بانک کشاورزی البرز-کرج", "بانک کشاورزی البرز")
        )


class MatchLadderTests(APITestCase):
    """
    Which rung answers decides whether a customer is merged or merely
    suggested. A wrong merge fuses two companies' order history and nothing
    on screen looks wrong afterwards, so only the top rungs may write.
    """

    def setUp(self):
        self.index = CustomerIndex()
        self.index.add(1, name="ایران ارقام", nids=("10100905654",), phones=("02142719000",))
        self.index.add(2, name="بانک کشاورزی ایلام", phones=("08433330000",))
        self.index.add(3, name="پلی کلینیک سوم خرداد", phones=("06153500000",))
        self.index.add(4, name="شبکه بهداشت خرمشهر", phones=("06153500000",))

    def _find(self, **kw):
        kw.setdefault("source", "arpa")
        kw.setdefault("external_id", "9999")
        kw.setdefault("nids", ())
        kw.setdefault("phones", ())
        return self.index.find(**kw)

    def test_a_previous_run_s_link_wins_over_everything(self):
        """Re-running the import must land on the row the reviewer chose, not
        re-derive an answer that may have drifted."""
        self.index.add_ref("arpa", "400721", 2)
        match = self._find(external_id="400721", name="ایران ارقام")
        self.assertEqual(match.customer_id, 2)
        self.assertTrue(match.is_auto)

    def test_the_same_name_spelled_the_other_way_merges_unattended(self):
        match = self._find(name="شرکت ايران ارقام")
        self.assertEqual((match.method, match.customer_id), (Method.NAME, 1))
        self.assertTrue(match.is_auto)

    def test_a_shared_switchboard_is_only_a_suggestion(self):
        """
        The measured failure: a clinic and a health authority in خرمشهر answer
        one number. Phone finds a pair, and the pair must not be written.
        """
        match = self._find(name="درمانگاه تازه", phones=("06153500000",))
        self.assertEqual(match.method, Method.PHONE)
        self.assertTrue(match.found)
        self.assertFalse(match.is_auto)

    def test_a_sister_province_branch_is_not_matched_at_all(self):
        match = self._find(name="بانک کشاورزی گیلان")
        self.assertEqual(match.method, Method.NONE)
        self.assertIsNone(match.customer_id)

    def test_a_name_shared_by_two_customers_is_flagged_not_merged(self):
        """
        A duplicate already inside the CRM. Merging into either half would
        bury it; the reviewer has to settle that first.
        """
        self.index.add(5, name="ایران ارقام")
        match = self._find(name="ایران ارقام")
        self.assertEqual(match.method, Method.AMBIGUOUS)
        self.assertFalse(match.is_auto)

    def test_a_national_id_suggests_but_never_writes(self):
        """
        It names a legal entity, and the customers here are its branches —
        every one of them carrying the head office's number. Trusting it
        merged seventeen پست بانک branches into a single «دولتی پست بانک».
        دیدار carries no national id at all, so the tier could never link the
        two systems anyway: it can only join آرپا parties to each other, which
        is precisely the damage.
        """
        match = self._find(name="نام کاملا متفاوت", nids=("10100905654",))
        self.assertEqual((match.method, match.customer_id), (Method.NATIONAL_ID, 1))
        self.assertFalse(match.is_auto)

    def test_an_unknown_party_is_left_unmatched(self):
        match = self._find(name="شرکت تازه وارد", phones=("02100000000",))
        self.assertEqual(match.method, Method.NONE)


class BranchNationalIdTests(APITestCase):
    """
    The bug a second import run produced, and why the top rung is not enough.

    A شناسه ملی identifies a legal entity. The customers here are largely that
    entity's branches, and every branch of بانک صادرات carries the head
    office's number. Run one created the branches from آرپا with their ids;
    run two matched them to each other by id and merged «بانک صادرات
    کرمانشاه» into «بانک صادرات آذربایجان» — a wrong merge, arriving through
    the rung the ladder trusts most, and invisible on any screen afterwards.

    Two branches may well be one account. That is a decision about how the
    company sells, and an identifier cannot make it.
    """

    def setUp(self):
        self.index = CustomerIndex()
        self.SHARED = "10861904730"
        self.index.add(1, name="بانک صادرات آذربایجان", nids=(self.SHARED,))

    def _find(self, name, nids):
        return self.index.find(
            source="arpa", external_id="1", name=name, nids=nids, phones=(),
        )

    def test_a_second_branch_is_not_merged_into_the_first(self):
        match = self._find("بانک صادرات کرمانشاه", (self.SHARED,))
        self.assertEqual(match.method, Method.BRANCH)
        self.assertFalse(match.is_auto)
        self.assertTrue(match.found, "the pair is still worth showing a reviewer")

    def test_no_id_match_writes_itself_whatever_the_names_say(self):
        """
        The place guard narrowed this and did not close it: a head-office row
        names no place, so it never disagrees, and «پست بانک کرمان» merged
        into «دولتی پست بانک» through a rung that saw no conflict at all.
        """
        for name in ("صادرات آذربایجان", "بانک صادرات", "بانک صادرات کرمانشاه"):
            self.assertFalse(self._find(name, (self.SHARED,)).is_auto, name)

    def test_the_ladder_does_not_reach_the_id_when_a_link_exists(self):
        """A reviewer's decision outranks every heuristic, including this."""
        self.index.add(2, name="بانک صادرات کرمانشاه")
        self.index.add_ref("arpa", "77", 2)
        match = self.index.find(
            source="arpa", external_id="77", name="بانک صادرات کرمانشاه",
            nids=(self.SHARED,), phones=(),
        )
        self.assertEqual((match.method, match.customer_id), (Method.EXISTING, 2))


class InvoiceImportUnitTests(APITestCase):
    """
    The three shapes in the آرپا export that decide whether the totals are
    right, each of which reads as a plausible number when handled wrong.
    """

    def test_the_invoice_key_survives_a_year_rollover(self):
        """
        «شماره برگه» restarts each year and «شماره ثابت سند» is not unique
        either — 868 distinct values for 1,098 rows. Only (kind, number, date)
        is unique on all of them, so the code carries the date.
        """
        from datetime import date
        code_1404 = invoice_code("main", "sale", "241", date(2025, 6, 15))
        code_1405 = invoice_code("main", "sale", "241", date(2026, 6, 15))
        self.assertNotEqual(code_1404, code_1405)
        self.assertLessEqual(len(code_1404), 50)

    def test_a_totals_row_is_not_an_invoice(self):
        """
        Every file carries one row with no نوع برگه whose amount equals the
        sum of all the others. Counted, it doubles revenue exactly — which
        looks like a very good year rather than like a bug.
        """
        rows = [
            {"نوع برگه": "فاکتور فروش", "مبلغ فروش": 100},
            {"نوع برگه": "فاکتور فروش", "مبلغ فروش": 250},
            {"نوع برگه": None, "مبلغ فروش": 350},
        ]
        real = [r for r in rows if matching.fold(r.get("نوع برگه"))]
        self.assertEqual(len(real), 2)
        self.assertEqual(sum(inv_dec(r["مبلغ فروش"]) for r in real), 350)

    def test_a_return_keeps_the_sign_the_source_gave_it(self):
        self.assertEqual(inv_dec("-1,446,702,200"), Decimal("-1446702200"))
        self.assertEqual(inv_dec("948,000,000"), Decimal("948000000"))
        self.assertEqual(inv_dec(None), Decimal(0))
        self.assertEqual(inv_dec("چیزی نیست"), Decimal(0))


class InvoiceRepMappingTests(APITestCase):
    """
    The same colleague, spelled two ways in two systems. Left unmatched, a
    third of the invoices lose their owner; matched too eagerly, two people
    become one and both their numbers are wrong.
    """

    def setUp(self):
        self.cmd = RepMatcher([
            "هانیه منزه", "حامد بهشتی", "بهلول", "مهدیس مومنی",
            "سارا مسگرچیان", "پیام بوساک", "صبا موسوی",
        ])

    def test_an_extra_name_part_is_the_same_person(self):
        """«هانیه خواجه منزه» in آرپا is «هانیه منزه» in the CRM."""
        self.assertEqual(self.cmd.match("هانیه خواجه منزه"), "هانیه منزه")
        self.assertEqual(self.cmd.match("حامد بهشتی زواره"), "حامد بهشتی")

    def test_a_surname_only_colleague_still_matches(self):
        self.assertEqual(self.cmd.match("عاطفه بهلول"), "بهلول")

    def test_hamza_is_not_a_different_person(self):
        self.assertEqual(self.cmd.match("مهدیس موءمنی"), "مهدیس مومنی")

    def test_a_different_surname_is_never_inferred(self):
        """
        A rule loose enough to pair «سارا مسگرقمی» with «سارا مسگرچیان» would
        also fuse two colleagues who merely share a given name, and a fused
        colleague halves a real person's numbers wherever they are reported.
        So the rule refuses, and the invoice is left unowned — visibly.
        """
        self.assertIsNone(self.cmd.match("سارا مسگری"))
        self.assertIsNone(self.cmd.match("کاوه بهشتی"))
        self.assertEqual(set(self.cmd.unknown), {"سارا مسگری", "کاوه بهشتی"})

    def test_a_confirmed_pair_is_written_down_not_derived(self):
        """
        «محسن بوساک» is «پیام بوساک» and «سارا مسگرقمی» is «سارا مسگرچیان» —
        confirmed by the sales manager, and underivable, because it is the
        name that differs rather than its spelling. Listing them by hand is
        what keeps the general rule tight.
        """
        self.assertEqual(self.cmd.match("محسن بوساک"), "پیام بوساک")
        self.assertEqual(self.cmd.match("سارا مسگرقمی"), "سارا مسگرچیان")
        self.assertFalse(self.cmd.unknown)

    def test_the_placeholder_is_not_a_colleague(self):
        """425 of 1,098 invoices carry «بازاریاب بدون پورسانت»."""
        self.assertIsNone(self.cmd.match("بازاریاب بدون پورسانت"))
        self.assertNotIn("بازاریاب بدون پورسانت", self.cmd.unknown)

    def test_no_commission_is_the_no_marketer_column(self):
        """With the real roster it is the sheet's «فروش بدون بازاریاب» column."""
        from apps.crm.people import RepMatcher

        rep = RepMatcher().match("بازاریاب بدون پورسانت")
        self.assertEqual((rep.code, rep.full_name_fa), ("no-marketer", "فروش بدون بازاریاب"))


class MergeReviewTests(APITestCase):
    """
    What a reviewer's decision does.

    Both answers must end with the آرپا party carrying an external ref. An
    unresolved party is invisible to the invoice import — 260 invoices worth
    543bn Rial are waiting on this queue — so «reject» meaning «drop it»
    would quietly make that money unimportable for good.
    """

    def setUp(self):
        now = timezone.now()
        self.customer = Customer.objects.create(
            code="didar-co-500", name_fa="بانک سپه سبلان",
            dataset=Dataset.REAL, first_contact_at=now,
        )
        self.payload = {
            "کد": "400721", "نام": "بانک سپه شعبه سبلان شمالی",
            "شماره تلفن": "02188811961", "شهر": "تهران",
            "کد اقتصادی": "411431776417", "شناسه ملی": "10861904730",
            "نام گروه": "نمابر مهر بانکها", "نوع": "حقوقی",
            "شرایط تسویه پیش فرض": "30روزه",
        }
        self.candidate = CustomerMatchCandidate.objects.create(
            source=ExternalSource.ARPA, external_id="400721",
            external_name="بانک سپه شعبه سبلان شمالی",
            customer=self.customer, method="phone", score=Decimal("0.5"),
            payload=self.payload,
        )
        self.user = _user("reviewer", "manager", "sales_team")

    def test_accepting_links_the_party_and_writes_accounting_fields(self):
        customer = crm_merge.accept(self.candidate, self.user)

        self.assertEqual(customer.pk, self.customer.pk)
        self.assertTrue(customer.external_refs.filter(
            source=ExternalSource.ARPA, external_id="400721"
        ).exists())
        customer.refresh_from_db()
        self.assertEqual(customer.economic_code, "411431776417")
        self.assertEqual(customer.payment_terms, "30روزه")

    def test_accepting_does_not_rename_the_account(self):
        """
        The sales team knows customers by the name on their own screen. آرپا's
        legal name is kept on the ref, where the review screen shows it; a
        silent rename mid-quarter is not an update.
        """
        crm_merge.accept(self.candidate, self.user)
        self.customer.refresh_from_db()
        self.assertEqual(self.customer.name_fa, "بانک سپه سبلان")
        self.assertEqual(
            self.customer.external_refs.get(source=ExternalSource.ARPA).external_name,
            "بانک سپه شعبه سبلان شمالی",
        )

    def test_rejecting_creates_the_account_rather_than_dropping_it(self):
        created = crm_merge.reject(self.candidate, self.user)

        self.assertNotEqual(created.pk, self.customer.pk)
        self.assertEqual(created.name_fa, "بانک سپه شعبه سبلان شمالی")
        self.assertTrue(created.external_refs.filter(external_id="400721").exists())
        self.assertFalse(
            self.customer.external_refs.filter(source=ExternalSource.ARPA).exists()
        )

    def test_a_decision_cannot_be_taken_twice(self):
        crm_merge.accept(self.candidate, self.user)
        with self.assertRaises(crm_merge.MergeError):
            crm_merge.reject(self.candidate, self.user)

    def test_one_decision_settles_the_rival_suggestions(self):
        """
        An «ambig» party is suggested against every customer sharing its name.
        Ruling once answers the question; leaving the rivals pending invites a
        second reviewer to contradict the first.
        """
        other = Customer.objects.create(
            code="didar-co-501", name_fa="بانک سپه سبلان",
            dataset=Dataset.REAL, first_contact_at=timezone.now(),
        )
        rival = CustomerMatchCandidate.objects.create(
            source=ExternalSource.ARPA, external_id="400721",
            external_name="بانک سپه شعبه سبلان شمالی",
            customer=other, method="ambig", score=Decimal(1),
            payload=self.payload,
        )
        crm_merge.accept(self.candidate, self.user)

        rival.refresh_from_db()
        self.assertEqual(rival.state, CustomerMatchCandidate.State.REJECTED)

    def test_a_reviewer_may_choose_a_different_target(self):
        other = Customer.objects.create(
            code="didar-co-502", name_fa="بانک سپه مرکزی",
            dataset=Dataset.REAL, first_contact_at=timezone.now(),
        )
        customer = crm_merge.accept(self.candidate, self.user, other)

        self.assertEqual(customer.pk, other.pk)
        self.assertTrue(other.external_refs.filter(external_id="400721").exists())

    def test_a_code_already_claimed_is_refused_rather_than_moved(self):
        """Silently re-pointing it would undo an earlier reviewer's decision."""
        # A different customer, because the constraint already forbids two
        # suggestions pairing one party with one customer.
        other = Customer.objects.create(
            code="didar-co-503", name_fa="بانک سپه دیگر",
            dataset=Dataset.REAL, first_contact_at=timezone.now(),
        )
        second = CustomerMatchCandidate.objects.create(
            source=ExternalSource.ARPA, external_id="400721",
            external_name="بانک سپه شعبه سبلان شمالی",
            customer=other, method="fuzzy", score=Decimal("0.9"),
            payload=self.payload,
        )
        crm_merge.reject(self.candidate, self.user)
        second.refresh_from_db()
        second.state = CustomerMatchCandidate.State.PENDING
        second.save(update_fields=["state"])
        with self.assertRaises(crm_merge.MergeError):
            crm_merge.accept(second, self.user)


class MergeReviewApiTests(DatasetTestCase):
    """The queue over HTTP, including who is allowed to empty it."""

    def setUp(self):
        super().setUp()
        self.candidate = CustomerMatchCandidate.objects.create(
            source=ExternalSource.ARPA, external_id="400900",
            external_name="شرکت آزمایشی", customer=self.real_customer,
            method="phone", score=Decimal("0.5"),
            payload={"کد": "400900", "نام": "شرکت آزمایشی", "نوع": "حقوقی"},
        )
        # بازبینی تطبیق belongs to the system admin alone.
        self.reviewer = _user("reviewer", "admin")

    def test_the_ceo_and_managers_are_refused(self):
        for user in (self.ceo, self.rep):
            self.client.force_authenticate(user)
            self.assertEqual(self.client.get("/api/crm/match-candidates/").status_code, 403)

    def test_the_queue_lists_both_sides_in_one_request(self):
        self.client.force_authenticate(self.reviewer)
        res = self.client.get("/api/crm/match-candidates/")
        self.assertEqual(res.status_code, 200)
        row = res.data["results"][0]
        self.assertEqual(row["arpa"]["name_fa"], "شرکت آزمایشی")
        self.assertEqual(row["crm"]["name_fa"], self.real_customer.name_fa)
        # The weight behind the decision, not just the two names.
        self.assertIn("deals", row["crm"])

    def test_an_old_demo_preference_does_not_hide_the_queue(self):
        """The showroom is gone; an account that last looked at it must still
        see the real queue rather than an empty one."""
        self.client.force_authenticate(self.reviewer)
        self.reviewer.crm_dataset = "demo"
        self.reviewer.save(update_fields=["crm_dataset"])
        res = self.client.get("/api/crm/match-candidates/")
        self.assertEqual(res.data["count"], 1)

    def test_accepting_over_http_links_the_party(self):
        self.client.force_authenticate(self.reviewer)
        res = self.client.post(f"/api/crm/match-candidates/{self.candidate.pk}/accept/")
        self.assertEqual(res.status_code, 200, res.data)
        self.assertTrue(
            self.real_customer.external_refs.filter(external_id="400900").exists()
        )

    def test_a_second_decision_is_refused_not_silently_applied(self):
        self.client.force_authenticate(self.reviewer)
        self.client.post(f"/api/crm/match-candidates/{self.candidate.pk}/accept/")
        res = self.client.post(f"/api/crm/match-candidates/{self.candidate.pk}/reject/")
        self.assertEqual(res.status_code, 409)

    def test_summary_counts_what_is_still_open(self):
        self.client.force_authenticate(self.reviewer)
        res = self.client.get("/api/crm/match-candidates/summary/")
        self.assertEqual(res.data["pending"], 1)


class AbsorbTests(APITestCase):
    """
    Fusing two CRM rows that are one company.

    The duplicate is kept and flagged, never deleted. `Deal.customer` cascades,
    so deleting the loser would take its deals, their lines and their stage
    history with it — a tidier list bought with history, and unnoticed until
    someone asks why a customer's numbers dropped.
    """

    def setUp(self):
        now = timezone.now()
        self.primary = Customer.objects.create(
            code="didar-co-700", name_fa="ایران ارقام", dataset=Dataset.REAL,
            first_contact_at=now, phone="",
        )
        self.dupe = Customer.objects.create(
            code="arpa-700", name_fa="شرکت ایران ارقام", dataset=Dataset.REAL,
            first_contact_at=now - timedelta(days=400),
            phone="02142719000", national_id="10100905654",
        )
        self.deal = Deal.objects.create(
            code="didar-d-700", title="معامله", customer=self.dupe,
            dataset=Dataset.REAL, opened_at=now,
        )

    def test_the_survivor_takes_the_records(self):
        crm_merge.absorb(self.primary, self.dupe)

        self.deal.refresh_from_db()
        self.assertEqual(self.deal.customer_id, self.primary.pk)
        self.assertEqual(self.primary.deals.count(), 1)

    def test_the_duplicate_is_flagged_not_deleted(self):
        crm_merge.absorb(self.primary, self.dupe)

        self.dupe.refresh_from_db()
        self.assertEqual(self.dupe.merged_into_id, self.primary.pk)
        self.assertFalse(self.dupe.is_active)
        self.assertTrue(Customer.objects.filter(pk=self.dupe.pk).exists())

    def test_what_only_the_duplicate_knew_is_carried_over(self):
        """
        Two rows usually exist because each system learned something the other
        did not. Keeping only the survivor's blanks throws that away.
        """
        crm_merge.absorb(self.primary, self.dupe)

        self.primary.refresh_from_db()
        self.assertEqual(self.primary.phone, "02142719000")
        self.assertEqual(self.primary.national_id, "10100905654")

    def test_the_relationship_starts_at_the_earlier_of_the_two(self):
        crm_merge.absorb(self.primary, self.dupe)

        self.primary.refresh_from_db()
        self.assertEqual(self.primary.first_contact_at, self.dupe.first_contact_at)

    def test_a_merged_row_cannot_be_merged_again(self):
        crm_merge.absorb(self.primary, self.dupe)
        third = Customer.objects.create(
            code="arpa-701", name_fa="ایران ارقام ۳", dataset=Dataset.REAL,
            first_contact_at=timezone.now(),
        )
        with self.assertRaises(crm_merge.MergeError):
            crm_merge.absorb(third, self.dupe)

    def test_a_customer_cannot_absorb_itself(self):
        with self.assertRaises(crm_merge.MergeError):
            crm_merge.absorb(self.primary, self.primary)

    def test_a_merged_row_leaves_the_customer_list(self):
        crm_merge.absorb(self.primary, self.dupe)
        user = _user("lister", "manager", "sales_team")
        self.client.force_authenticate(user)

        names = [
            r["name_fa"]
            for r in self.client.get("/api/crm/customers/").data["results"]
        ]
        self.assertIn("ایران ارقام", names)
        self.assertNotIn("شرکت ایران ارقام", names)


class BulkReviewTests(APITestCase):
    """Sending customers from the list into the merge queue."""

    def setUp(self):
        now = timezone.now()
        self.a = Customer.objects.create(
            code="didar-co-800", name_fa="پارس رول", dataset=Dataset.REAL,
            first_contact_at=now, phone="02155551234",
        )
        self.b = Customer.objects.create(
            code="arpa-800", name_fa="شرکت پارس رول", dataset=Dataset.REAL,
            first_contact_at=now, phone="02155551234",
        )
        self.c = Customer.objects.create(
            code="arpa-801", name_fa="هیچ‌کس", dataset=Dataset.REAL,
            first_contact_at=now,
        )
        self.user = _user("bulk", "manager", "sales_team")
        self.client.force_authenticate(self.user)

    def test_two_selected_rows_are_queued_as_a_pair(self):
        res = self.client.post(
            "/api/crm/customers/bulk-review/", {"ids": [self.a.pk, self.b.pk]},
            format="json",
        )
        self.assertEqual(res.status_code, 200, res.data)
        self.assertEqual(res.data["queued"], 1)
        candidate = CustomerMatchCandidate.objects.get(source=ExternalSource.CRM)
        self.assertEqual(
            {candidate.customer_id, candidate.duplicate_id}, {self.a.pk, self.b.pk}
        )

    def test_the_same_pair_is_not_queued_twice(self):
        """
        Selecting the pair the other way round is the same question. Two rows
        would mean two reviewers ruling separately, and nothing stopping them
        from disagreeing.
        """
        for ids in ([self.a.pk, self.b.pk], [self.b.pk, self.a.pk]):
            self.client.post(
                "/api/crm/customers/bulk-review/", {"ids": ids}, format="json"
            )
        self.assertEqual(
            CustomerMatchCandidate.objects.filter(source=ExternalSource.CRM).count(), 1
        )

    def test_one_selected_row_makes_the_matcher_hunt_for_its_twin(self):
        res = self.client.post(
            "/api/crm/customers/bulk-review/", {"ids": [self.b.pk]}, format="json"
        )
        self.assertEqual(res.data["queued"], 1)
        candidate = CustomerMatchCandidate.objects.get(source=ExternalSource.CRM)
        self.assertEqual(
            {candidate.customer_id, candidate.duplicate_id}, {self.a.pk, self.b.pk}
        )

    def test_a_row_with_no_twin_is_reported_not_silently_dropped(self):
        res = self.client.post(
            "/api/crm/customers/bulk-review/",
            {"ids": [self.c.pk, self.a.pk, self.b.pk]}, format="json",
        )
        reasons = [s["reason"] for s in res.data["skipped"]]
        self.assertTrue(any("پیدا نشد" in r for r in reasons), res.data)

    def test_queueing_never_merges_on_its_own(self):
        """
        Even an exact name match only queues. Across two systems a repeated
        name means one company; inside one file it more often means someone
        typed it twice, and the person who pressed the button can say which.
        """
        self.client.post(
            "/api/crm/customers/bulk-review/", {"ids": [self.a.pk, self.b.pk]},
            format="json",
        )
        self.a.refresh_from_db()
        self.b.refresh_from_db()
        self.assertIsNone(self.a.merged_into_id)
        self.assertIsNone(self.b.merged_into_id)

    def test_accepting_a_crm_pair_fuses_the_two_rows(self):
        self.client.post(
            "/api/crm/customers/bulk-review/", {"ids": [self.a.pk, self.b.pk]},
            format="json",
        )
        candidate = CustomerMatchCandidate.objects.get(source=ExternalSource.CRM)
        # Queued by the manager; ruled on by the system admin.
        self.client.force_authenticate(_user("bulk-admin", "admin"))
        res = self.client.post(f"/api/crm/match-candidates/{candidate.pk}/accept/")
        self.assertEqual(res.status_code, 200, res.data)

        self.b.refresh_from_db()
        self.assertEqual(self.b.merged_into_id, self.a.pk)

    def test_rejecting_a_crm_pair_creates_nothing(self):
        """Both sides already exist, so «different customers» is just the
        answer — there is no party to file and no account to invent."""
        self.client.post(
            "/api/crm/customers/bulk-review/", {"ids": [self.a.pk, self.b.pk]},
            format="json",
        )
        before = Customer.objects.count()
        candidate = CustomerMatchCandidate.objects.get(source=ExternalSource.CRM)
        self.client.force_authenticate(_user("bulk-admin", "admin"))
        self.client.post(f"/api/crm/match-candidates/{candidate.pk}/reject/")

        self.assertEqual(Customer.objects.count(), before)
        self.b.refresh_from_db()
        self.assertIsNone(self.b.merged_into_id)


class DuplicateSweepFixTests(APITestCase):
    """
    What the selection scan, the place check and the fuzzy tier got wrong,
    and bulk-merging the definite pairs.
    """

    def setUp(self):
        self.now = timezone.now()

        def make(code, name, **kw):
            return Customer.objects.create(
                code=code, name_fa=name, dataset=Dataset.REAL,
                first_contact_at=self.now, **kw,
            )

        self.make = make
        # One customer typed three times; all share the phone.
        self.a = make("arpa-900", "آشپزخونه طهرون", phone="02122654910")
        self.b = make("teamyar-900", "آشپزخونه طهرون", mobile="22654910")
        self.c = make("didar-co-900", "آشپزخونه طهرون", phone="22654910")
        # Same name, different phones: a question, not a certainty.
        self.d = make("arpa-901", "آقای ابراهیمی", mobile="09114333020")
        self.e = make("arpa-902", "آقای ابراهیمی", mobile="09120453743")
        self.client.force_authenticate(_user("sweepfix", "manager", "sales_team"))
        # The review queue — and so its bulk merge — is the system admin's.
        self.admin = _user("sweepfix-admin", "admin")

    def pairs(self):
        return {
            frozenset((c.customer_id, c.duplicate_id))
            for c in CustomerMatchCandidate.objects.filter(source=ExternalSource.CRM)
        }

    def test_selected_rows_find_each_other(self):
        """Selecting both copies used to hide each from the other."""
        res = self.client.post(
            "/api/crm/customers/bulk-review/",
            {"ids": [self.a.pk, self.b.pk, self.c.pk, self.d.pk, self.e.pk]},
            format="json",
        )
        self.assertEqual(res.status_code, 200, res.data)
        for pair in ((self.a, self.b), (self.a, self.c), (self.b, self.c), (self.d, self.e)):
            self.assertIn(frozenset(x.pk for x in pair), self.pairs())

    def test_east_and_west_are_different_provinces(self):
        self.assertTrue(matching.place_conflict(
            "بانک سپه آذربایجان شرقی", "بانک سپه آذربایجان غربی"
        ))
        self.assertFalse(matching.place_conflict(
            "بانک کشاورزی البرز-کرج", "بانک کشاورزی البرز"
        ))

    def test_fuzzy_means_typo_not_lookalike(self):
        key = matching.name_key
        self.assertTrue(matching.typo_apart(key("آقای زارع شیراز"), key("آقای زارعی شیراز")))
        self.assertTrue(matching.typo_apart(key("موسسه اعتباری کوثر"), key("موسسه اعتباری کوثر قم")))
        self.assertFalse(matching.typo_apart(key("بانک رفاه سیستان"), key("بانک صادرات سیستان")))
        self.assertFalse(matching.typo_apart(key("JH-IRSA2101"), key("JH-IRSA2104")))
        self.assertFalse(matching.typo_apart(key("سفارش 1024H"), key("سفارش 1024F")))

    def test_lookalike_banks_are_not_suggested(self):
        x = self.make("arpa-910", "بانک رفاه سیستان")
        y = self.make("arpa-911", "بانک صادرات سیستان")
        pairs, _ = crm_merge.find_pairs(Dataset.REAL)
        self.assertNotIn(
            frozenset((x.pk, y.pk)),
            {frozenset((p["a"]["pk"], p["b"]["pk"])) for p in pairs},
        )

    def test_preview_counts_without_merging(self):
        self.client.force_authenticate(self.admin)
        self.client.post("/api/crm/match-candidates/scan/")
        res = self.client.get("/api/crm/match-candidates/accept-definite/")
        self.assertEqual(res.status_code, 200, res.data)
        self.assertEqual(res.data["definite"], 3)  # a–b, a–c, b–c
        self.assertEqual(res.data["merged"], 0)
        self.assertFalse(Customer.objects.filter(merged_into__isnull=False).exists())

    def test_bulk_merge_folds_the_group_and_leaves_suspects(self):
        self.client.force_authenticate(self.admin)
        self.client.post("/api/crm/match-candidates/scan/")
        res = self.client.post("/api/crm/match-candidates/accept-definite/")
        self.assertEqual(res.status_code, 200, res.data)
        self.assertEqual(res.data["failed"], [])
        rows = Customer.objects.filter(pk__in=[self.a.pk, self.b.pk, self.c.pk])
        self.assertEqual(rows.filter(merged_into__isnull=True).count(), 1)
        for row in (self.d, self.e):
            row.refresh_from_db()
            self.assertIsNone(row.merged_into_id)
        self.assertTrue(CustomerMatchCandidate.objects.filter(
            state=CustomerMatchCandidate.State.PENDING,
            customer__in=[self.d, self.e],
        ).exists())


class BulkDeleteTests(APITestCase):
    """
    Deleting from the list, and refusing to when it would cost history.

    `Deal.customer` cascades and `SalesInvoice.customer` is PROTECT, so a
    naive bulk delete either destroys deals silently or dies halfway with a
    database error naming no row. Both are worse than saying which customers
    could not go, and why.
    """

    def setUp(self):
        now = timezone.now()
        self.empty = Customer.objects.create(
            code="arpa-900", name_fa="بی‌سابقه", dataset=Dataset.REAL,
            first_contact_at=now,
        )
        self.with_deal = Customer.objects.create(
            code="arpa-901", name_fa="با معامله", dataset=Dataset.REAL,
            first_contact_at=now,
        )
        Deal.objects.create(
            code="d-901", title="م", customer=self.with_deal,
            dataset=Dataset.REAL, opened_at=now,
        )
        self.with_invoice = Customer.objects.create(
            code="arpa-902", name_fa="با فاکتور", dataset=Dataset.REAL,
            first_contact_at=now,
        )
        SalesInvoice.objects.create(
            code="arpa-inv-902", number="902", customer=self.with_invoice,
            issued_at=now.date(), amount_rial=1000, dataset=Dataset.REAL,
        )
        self.client.force_authenticate(_user("deleter", "manager", "sales_team"))

    def _delete(self, *rows):
        return self.client.post(
            "/api/crm/customers/bulk-delete/",
            {"ids": [r.pk for r in rows]}, format="json",
        )

    def test_an_empty_customer_is_deleted(self):
        res = self._delete(self.empty)
        self.assertEqual(res.data["deleted"], 1)
        self.assertFalse(Customer.objects.filter(pk=self.empty.pk).exists())

    def test_history_blocks_the_delete_and_says_what_held_it(self):
        res = self._delete(self.with_deal, self.with_invoice)

        self.assertEqual(res.data["deleted"], 0)
        self.assertTrue(Customer.objects.filter(pk=self.with_deal.pk).exists())
        self.assertTrue(Customer.objects.filter(pk=self.with_invoice.pk).exists())
        reasons = {b["name_fa"]: b["reason"] for b in res.data["blocked"]}
        self.assertIn("معامله", reasons["با معامله"])
        self.assertIn("فاکتور", reasons["با فاکتور"])

    def test_a_mixed_selection_deletes_what_it_can(self):
        """A refusal on one row must not strand the rest — a reviewer clearing
        1,600 dormant accounts cannot be made to retry them one at a time."""
        res = self._delete(self.empty, self.with_deal)

        self.assertEqual(res.data["deleted"], 1)
        self.assertEqual(len(res.data["blocked"]), 1)
        self.assertFalse(Customer.objects.filter(pk=self.empty.pk).exists())
        self.assertTrue(Customer.objects.filter(pk=self.with_deal.pk).exists())

    def test_an_empty_selection_is_refused(self):
        res = self.client.post(
            "/api/crm/customers/bulk-delete/", {"ids": []}, format="json"
        )
        self.assertEqual(res.status_code, 400)


# --------------------------------------------------------------------------
# Row-level scope
# --------------------------------------------------------------------------
class MergeFromExcelTests(APITestCase):
    """The customers export, marked in «ادغام» and uploaded back."""

    def setUp(self):
        now = timezone.now()

        def make(code, name, **kw):
            return Customer.objects.create(
                code=code, name_fa=name, dataset=Dataset.REAL, first_contact_at=now, **kw,
            )

        self.a = make("arpa-950", "شرکت الف")
        self.b = make("teamyar-950", "الف")
        self.c = make("didar-co-950", "شرکت ب")
        self.d = make("arpa-951", "شرکت ب تهران")
        self.e = make("arpa-952", "تنها")
        Deal.objects.create(code="d-950", title="d", customer=self.b, dataset=Dataset.REAL, opened_at=now)
        self.client.force_authenticate(_user("xlmerge", "manager", "sales_team"))

    def exported(self):
        from io import BytesIO
        from openpyxl import load_workbook

        res = self.client.get("/api/crm/export/drill/", {"export_kind": "customers"})
        self.assertEqual(res.status_code, 200)
        return load_workbook(BytesIO(res.content))

    def upload(self, wb, commit=False):
        from io import BytesIO
        from django.core.files.uploadedfile import SimpleUploadedFile

        buf = BytesIO()
        wb.save(buf)
        f = SimpleUploadedFile("m.xlsx", buf.getvalue())
        return self.client.post(
            "/api/crm/customers/merge-excel/", {"file": f, "commit": "1" if commit else "0"},
            format="multipart",
        )

    def mark(self, wb, marks):
        ws = wb.worksheets[0]
        header = next(r for r in range(1, 10) if ws.cell(r, 1).value == "ادغام")
        id_col = [c.value for c in ws[header]].index("شناسه") + 1
        for r in range(header + 1, ws.max_row + 1):
            pk = ws.cell(r, id_col).value
            if pk in marks:
                ws.cell(r, 1).value = marks[pk]

    def test_preview_then_merge_marked_groups(self):
        wb = self.exported()
        self.mark(wb, {self.a.pk: 1, self.b.pk: "۱", self.c.pk: "2", self.d.pk: "2*", self.e.pk: 3})

        res = self.upload(wb)
        self.assertEqual(res.status_code, 200, res.data)
        self.assertEqual(res.data["ready"], 2)
        self.assertEqual(Customer.objects.filter(merged_into__isnull=False).count(), 0)
        groups = {g["mark"]: g for g in res.data["groups"]}
        # The row with the deal survives; a star overrides.
        self.assertEqual(groups["1"]["keep"]["id"], self.b.pk)
        self.assertEqual(groups["2"]["keep"]["id"], self.d.pk)
        self.assertTrue(groups["3"]["error"])

        res = self.upload(wb, commit=True)
        self.assertEqual(res.data["merged"], 2)
        self.a.refresh_from_db()
        self.c.refresh_from_db()
        self.assertEqual(self.a.merged_into_id, self.b.pk)
        self.assertEqual(self.c.merged_into_id, self.d.pk)
        self.e.refresh_from_db()
        self.assertIsNone(self.e.merged_into_id)

    def test_a_file_without_the_columns_is_refused(self):
        from openpyxl import Workbook

        res = self.upload(Workbook())
        self.assertEqual(res.status_code, 400)


class ScopeTests(APITestCase):
    """
    Each کارشناس has their own login and their own book.

    This is the whole reason a rep can be given an account: the guarantee is
    not "the screen does not show a button for other people's customers", it
    is "the API does not answer for them". So every test here goes at the API,
    by-id routes included — a list that filters and a `retrieve` that does not
    is a leak you find by guessing an integer.
    """

    def setUp(self):
        now = timezone.now()
        self.mine = DimEmployee.objects.create(code="e-mine", full_name_fa="کارشناس من")
        self.theirs = DimEmployee.objects.create(code="e-theirs", full_name_fa="کارشناس دیگر")
        # Both on فروش همکار's roster: only roster members can be given records.
        for e in (self.mine, self.theirs):
            EmployeeChannel.objects.create(employee=e, channel=SalesChannel.TEAM)

        self.rep = _user("rep1", "operator", "sales_team")
        self.mine.user = self.rep
        self.mine.save(update_fields=["user"])

        self.other_rep = _user("rep2", "operator", "sales_team")
        self.theirs.user = self.other_rep
        self.theirs.save(update_fields=["user"])

        self.boss = _user("boss", "manager", "sales_team")
        # In a CRM department but never linked to a salesperson row.
        self.unlinked = _user("ghost", "operator", "sales_b2b")

        self.stage = PipelineStage.objects.create(
            code="s-open", name_fa="ارتباط مشتری", kind="open", order=1,
            probability_pct=10, dataset=Dataset.REAL,
        )
        self.product = Product.objects.create(
            code="p-1", name_fa="کالا", dataset=Dataset.REAL,
            list_price_rial=1000, unit_cost_rial=400,
        )

        self.my_customer = Customer.objects.create(
            code="c-mine", name_fa="مشتری من", owner=self.mine,
            dataset=Dataset.REAL, first_contact_at=now - timedelta(days=10),
        )
        self.their_customer = Customer.objects.create(
            code="c-theirs", name_fa="مشتری دیگری", owner=self.theirs,
            dataset=Dataset.REAL, first_contact_at=now - timedelta(days=10),
        )
        self.my_deal = Deal.objects.create(
            code="d-mine", title="معامله من", customer=self.my_customer,
            owner=self.mine, stage=self.stage, dataset=Dataset.REAL,
            opened_at=now - timedelta(days=5),
        )
        self.their_deal = Deal.objects.create(
            code="d-theirs", title="معامله دیگری", customer=self.their_customer,
            owner=self.theirs, stage=self.stage, dataset=Dataset.REAL,
            opened_at=now - timedelta(days=5),
        )
        self.their_item = DealItem.objects.create(
            deal=self.their_deal, product=self.product, quantity=1,
            unit_price_rial=1000, unit_cost_rial=400, dataset=Dataset.REAL,
        )
        for owner, customer in ((self.mine, self.my_customer),
                                (self.theirs, self.their_customer)):
            Activity.objects.create(
                kind="call_out", customer=customer, owner=owner,
                at=now - timedelta(days=1), dataset=Dataset.REAL,
            )

    # ---- reading ---------------------------------------------------------
    def test_rep_lists_only_their_own_customers(self):
        self.client.force_authenticate(self.rep)
        rows = self.client.get("/api/crm/customers/").data["results"]
        self.assertEqual([r["name_fa"] for r in rows], ["مشتری من"])

    def test_rep_lists_only_their_own_deals_and_activities(self):
        self.client.force_authenticate(self.rep)
        deals = self.client.get("/api/crm/deals/", {"status": "open"}).data["results"]
        self.assertEqual([d["title"] for d in deals], ["معامله من"])

        acts = self.client.get("/api/crm/activities/").data["results"]
        self.assertEqual([a["customer_name"] for a in acts], ["مشتری من"])

    def test_manager_lists_the_whole_team(self):
        self.client.force_authenticate(self.boss)
        names = {r["name_fa"] for r in self.client.get("/api/crm/customers/").data["results"]}
        self.assertEqual(names, {"مشتری من", "مشتری دیگری"})

    def test_rep_cannot_fetch_another_reps_record_by_id(self):
        """The half a filtered list does not cover."""
        self.client.force_authenticate(self.rep)
        self.assertEqual(
            self.client.get("/api/crm/deals/%d/" % self.their_deal.id).status_code, 404
        )
        self.assertEqual(
            self.client.get("/api/crm/customers/%d/" % self.their_customer.id).status_code, 404
        )
        self.assertEqual(
            self.client.get("/api/crm/deal-items/%d/" % self.their_item.id).status_code, 404
        )

    def test_rep_cannot_read_another_reps_deal_lines(self):
        self.client.force_authenticate(self.rep)
        rows = self.client.get(
            "/api/crm/deal-items/", {"deal": self.their_deal.id}
        ).data["results"]
        self.assertEqual(rows, [])

    def test_an_owner_param_cannot_widen_a_reps_view(self):
        """
        The scope comes from the account; the query string does not get a
        vote. Asking for someone else's book returns your own rather than
        theirs — the forced owner simply overwrites whatever was asked for,
        which is the property worth having.
        """
        self.client.force_authenticate(self.rep)
        rows = self.client.get(
            "/api/crm/customers/", {"owner": self.theirs.id}
        ).data["results"]
        self.assertEqual([r["name_fa"] for r in rows], ["مشتری من"])

    def test_an_account_with_no_employee_row_sees_nothing(self):
        """A half-finished setup must fail closed, not open."""
        self.client.force_authenticate(self.unlinked)
        self.assertEqual(self.client.get("/api/crm/customers/").data["results"], [])
        self.assertEqual(self.client.get("/api/crm/deals/").data["results"], [])
        me = self.client.get("/api/crm/me/").data
        self.assertFalse(me["sees_all"])
        self.assertTrue(me["unlinked"])

    def test_analytics_are_scoped_too(self):
        """A report is just another way to read the rows."""
        self.client.force_authenticate(self.rep)
        board = self.client.get("/api/crm/pipeline/").data["columns"]
        self.assertEqual([d["title"] for col in board for d in col["deals"]], ["معامله من"])

        self.client.force_authenticate(self.unlinked)
        board = self.client.get("/api/crm/pipeline/").data["columns"]
        self.assertEqual([d for col in board for d in col["deals"]], [])

    # ---- writing ---------------------------------------------------------
    def test_a_rep_owns_what_they_create_whatever_the_payload_says(self):
        self.client.force_authenticate(self.rep)
        res = self.client.post(
            "/api/crm/customers/",
            {"name_fa": "سرنخ تازه", "owner": self.theirs.id},
            format="json",
        )
        self.assertEqual(res.status_code, 201)
        self.assertEqual(Customer.objects.get(name_fa="سرنخ تازه").owner_id, self.mine.id)

    def test_a_rep_cannot_hand_a_record_to_someone_else(self):
        self.client.force_authenticate(self.rep)
        res = self.client.patch(
            "/api/crm/customers/%d/" % self.my_customer.id,
            {"owner": self.theirs.id}, format="json",
        )
        self.assertEqual(res.status_code, 200)
        self.my_customer.refresh_from_db()
        self.assertEqual(self.my_customer.owner_id, self.mine.id)

    def test_a_manager_may_enter_on_someone_elses_behalf(self):
        self.client.force_authenticate(self.boss)
        res = self.client.post(
            "/api/crm/customers/",
            {"name_fa": "ثبت مدیر", "owner": self.theirs.id},
            format="json",
        )
        self.assertEqual(res.status_code, 201)
        self.assertEqual(Customer.objects.get(name_fa="ثبت مدیر").owner_id, self.theirs.id)

    def test_merge_queue_is_for_the_system_admin_only(self):
        for user in (self.rep, self.boss):
            self.client.force_authenticate(user)
            self.assertEqual(self.client.get("/api/crm/match-candidates/").status_code, 403)
        self.client.force_authenticate(_user("scope-admin", "admin"))
        self.assertEqual(self.client.get("/api/crm/match-candidates/").status_code, 200)


class DepartmentAccessTests(APITestCase):
    """Which departments may open CRM at all."""

    def test_every_sales_department_is_in(self):
        for dept in ("sales_team", "sales_b2b", "sales_org"):
            self.client.force_authenticate(_user("in-" + dept, "manager", dept))
            self.assertEqual(self.client.get("/api/crm/me/").status_code, 200, dept)

    def test_the_other_departments_are_not(self):
        for dept in ("production", "finance", "commercial"):
            self.client.force_authenticate(_user("out-" + dept, "manager", dept))
            self.assertEqual(self.client.get("/api/crm/me/").status_code, 403, dept)


# --------------------------------------------------------------------------
# Separate books
# --------------------------------------------------------------------------
class ChannelTests(APITestCase):
    """
    Three sales departments, three customer files.

    فروش همکار, فروش بانکی and فروش B2B sell to different books through the
    same screens. The channel column already existed on Customer and Deal and
    on the sales facts these reports sit beside, so the question is only
    whether CRM honours it — everywhere, including the paths that build their
    queryset by hand rather than through `Filters`.
    """

    def setUp(self):
        now = timezone.now()
        self.team_mgr = _user("m-team", "manager", "sales_team")
        self.bank_mgr = _user("m-bank", "manager", "sales_org")
        self.b2b_mgr = _user("m-b2b", "manager", "sales_b2b")
        self.ceo = _user("ceo-all", "executive")

        self.stage = PipelineStage.objects.create(
            code="s-open", name_fa="ارتباط مشتری", kind="open", order=1,
            probability_pct=10, dataset=Dataset.REAL,
        )

        self.books = {}
        for key, channel, label in (
            ("team", SalesChannel.TEAM, "مشتری همکار"),
            ("bank", SalesChannel.ORGANIZATIONAL, "مشتری بانکی"),
            ("b2b", SalesChannel.B2B, "مشتری بی‌تو‌بی"),
        ):
            customer = Customer.objects.create(
                code="c-" + key, name_fa=label, channel=channel,
                dataset=Dataset.REAL, first_contact_at=now - timedelta(days=10),
            )
            Deal.objects.create(
                code="d-" + key, title="معامله " + label, customer=customer,
                channel=channel, stage=self.stage, dataset=Dataset.REAL,
                opened_at=now - timedelta(days=5),
            )
            Activity.objects.create(
                kind="call_out", customer=customer, at=now - timedelta(days=1),
                dataset=Dataset.REAL,
            )
            self.books[key] = customer

    def names(self, url, key="name_fa", **params):
        return [r[key] for r in self.client.get(url, params).data["results"]]

    # ---- reading ---------------------------------------------------------
    def test_each_department_sees_only_its_own_book(self):
        for user, expected in (
            (self.team_mgr, "مشتری همکار"),
            (self.bank_mgr, "مشتری بانکی"),
            (self.b2b_mgr, "مشتری بی‌تو‌بی"),
        ):
            self.client.force_authenticate(user)
            self.assertEqual(self.names("/api/crm/customers/"), [expected])
            self.assertEqual(
                self.names("/api/crm/deals/", "title", status="open"),
                ["معامله " + expected],
            )
            self.assertEqual(
                self.names("/api/crm/activities/", "customer_name"), [expected]
            )

    def test_the_ceo_reads_every_book(self):
        self.client.force_authenticate(self.ceo)
        self.assertEqual(
            set(self.names("/api/crm/customers/")),
            {"مشتری همکار", "مشتری بانکی", "مشتری بی‌تو‌بی"},
        )

    def test_a_channel_param_cannot_reach_another_book(self):
        """Same rule as `owner`: the query string may narrow, never widen."""
        self.client.force_authenticate(self.bank_mgr)
        self.assertEqual(
            self.names("/api/crm/customers/", channel="team"), ["مشتری بانکی"]
        )

    def test_the_ceo_may_narrow_to_one_book(self):
        self.client.force_authenticate(self.ceo)
        self.assertEqual(
            self.names("/api/crm/customers/", channel="b2b"), ["مشتری بی‌تو‌بی"]
        )

    def test_the_pipeline_board_is_per_book(self):
        """A hand-built queryset is exactly where a channel filter gets lost."""
        self.client.force_authenticate(self.b2b_mgr)
        board = self.client.get("/api/crm/pipeline/").data["columns"]
        titles = [d["title"] for col in board for d in col["deals"]]
        self.assertEqual(titles, ["معامله مشتری بی‌تو‌بی"])

    def test_a_deal_cannot_be_fetched_across_books_by_id(self):
        self.client.force_authenticate(self.team_mgr)
        theirs = Deal.objects.get(code="d-bank")
        self.assertEqual(
            self.client.get("/api/crm/deals/%d/" % theirs.id).status_code, 404
        )

    # ---- writing ---------------------------------------------------------
    def test_a_new_customer_joins_the_filing_departments_book(self):
        self.client.force_authenticate(self.bank_mgr)
        res = self.client.post(
            "/api/crm/customers/", {"name_fa": "مشتری تازه بانکی"}, format="json"
        )
        self.assertEqual(res.status_code, 201)
        self.assertEqual(
            Customer.objects.get(name_fa="مشتری تازه بانکی").channel,
            SalesChannel.ORGANIZATIONAL,
        )

    def test_a_deal_takes_its_channel_from_its_customer(self):
        """
        Even when the CEO — who is in every book and therefore pinned to none
        — is the one entering it. The model default is «همکار», so without
        this the deal would file itself into the wrong department.
        """
        self.client.force_authenticate(self.ceo)
        res = self.client.post("/api/crm/deals/", {
            "customer": self.books["b2b"].id,
            "title": "معامله جدید",
            "stage": self.stage.id,
            "next_action_title": "تماس پیگیری", "next_action_due": str(timezone.localdate()),
        }, format="json")
        self.assertEqual(res.status_code, 201, res.data)
        self.assertEqual(Deal.objects.get(title="معامله جدید").channel, SalesChannel.B2B)


class RosterScopeTests(APITestCase):
    """The کارشناس list a department is offered belongs to that department."""

    def setUp(self):
        now = timezone.now()
        self.mine = DimEmployee.objects.create(code="r-bank", full_name_fa="کارشناس بانکی")
        self.theirs = DimEmployee.objects.create(code="r-team", full_name_fa="کارشناس همکار")
        EmployeeChannel.objects.create(
            employee=self.mine, channel=SalesChannel.ORGANIZATIONAL, is_active=True
        )
        EmployeeChannel.objects.create(
            employee=self.theirs, channel=SalesChannel.TEAM, is_active=True
        )
        # Nobody's roster, but they already own a customer in the bank book —
        # the nine unrostered salespeople the real data actually has.
        self.legacy = DimEmployee.objects.create(code="r-old", full_name_fa="کارشناس قدیمی")
        Customer.objects.create(
            code="c-legacy", name_fa="مشتری قدیمی", owner=self.legacy,
            channel=SalesChannel.ORGANIZATIONAL, dataset=Dataset.REAL,
            first_contact_at=now - timedelta(days=400),
        )

    def options_names(self):
        return {e["name"] for e in self.client.get("/api/crm/options/").data["employees"]}

    def test_a_department_is_offered_its_own_roster(self):
        self.client.force_authenticate(_user("bank-mgr", "manager", "sales_org"))
        names = self.options_names()
        self.assertIn("کارشناس بانکی", names)
        self.assertNotIn("کارشناس همکار", names)

    def test_someone_who_already_owns_a_row_is_still_offered(self):
        """
        Otherwise opening an existing customer shows an owner picker that does
        not contain that customer's owner.
        """
        self.client.force_authenticate(_user("bank-mgr2", "manager", "sales_org"))
        self.assertIn("کارشناس قدیمی", self.options_names())

    def test_the_ceo_is_offered_everyone(self):
        self.client.force_authenticate(_user("ceo-roster", "executive"))
        names = self.options_names()
        self.assertIn("کارشناس بانکی", names)
        self.assertIn("کارشناس همکار", names)



class DeployDoesNotLoadDataTests(APITestCase):
    """
    Data reaches CRM through «ورود از آرپا» and «ورود از دیدار» and nothing
    else — never as a side effect of shipping code.
    """

    def test_the_old_loaders_are_gone(self):
        from django.core.management import get_commands

        for name in ("import_didar_crm", "import_arpa_invoices", "import_arpa_parties",
                     "link_invoices", "reset_crm"):
            self.assertNotIn(name, get_commands())

    def test_deploy_script_does_not_call_the_arpa_importers(self):
        from pathlib import Path
        from django.conf import settings

        script = Path(settings.BASE_DIR).parent / "deploy.sh"
        commands = [
            line for line in script.read_text(encoding="utf-8").splitlines()
            if not line.lstrip().startswith("#")
        ]
        self.assertFalse(
            any(re.search(r"manage\.py\s+(import_|reset_crm|link_invoices)", line) for line in commands),
            "deploy.sh loads data again — every release would undo deletes and "
            "hand edits made in the app since the last one.",
        )



class MergedSalesTests(APITestCase):
    """
    One sales figure: آرپا's invoices, attributed through دیدار.

    Replaces the side-by-side version. Showing won deals and invoices both
    as «فروش» meant every reader picked a number, and in 1404 the two were
    2x to 70x apart. The tests below pin the three things that make the one
    figure trustworthy: it reconciles to آرپا, it is attributed to a person
    wherever دیدار knows one, and it lands in the right department.
    """

    def setUp(self):
        from datetime import date
        self.ceo = _user("ceo-m", "executive")
        now = timezone.now()
        self.rep = DimEmployee.objects.create(code="e-m1", full_name_fa="کارشناس الف")
        self.deal_owner = DimEmployee.objects.create(code="e-m2", full_name_fa="کارشناس معامله")
        self.bank_rep = DimEmployee.objects.create(code="e-m3", full_name_fa="کارشناس بانکی")

        self.customer = Customer.objects.create(
            code="didar-co-m1", name_fa="مشتری فروش", dataset=Dataset.REAL,
            owner=self.rep, first_contact_at=now - timedelta(days=400),
        )
        self.bank = Customer.objects.create(
            code="arpa-m3", name_fa="بانک", dataset=Dataset.REAL,
            first_contact_at=now - timedelta(days=400),
            channel=SalesChannel.ORGANIZATIONAL,
        )
        self.start, self.end = date(2025, 9, 23), date(2025, 10, 22)  # مهر 1404
        self.day = date(2025, 10, 1)
        self.won = Deal.objects.create(
            code="d-m1", title="م", customer=self.customer, owner=self.deal_owner,
            dataset=Dataset.REAL, status="won", amount_rial=10_000_000,
            opened_at=now - timedelta(days=60),
            closed_at=timezone.make_aware(timezone.datetime(2025, 10, 5)),
        )
        self.unbilled = Deal.objects.create(
            code="d-m2", title="بی‌فاکتور", customer=self.bank, owner=self.bank_rep,
            dataset=Dataset.REAL, status="won", amount_rial=4_000_000,
            opened_at=now - timedelta(days=60),
            closed_at=timezone.make_aware(timezone.datetime(2025, 10, 6)),
        )

        def invoice(code, amount, **kw):
            kw.setdefault("customer", self.customer)
            kw.setdefault("channel", SalesChannel.TEAM)
            kw.setdefault("issued_at", self.day)
            return SalesInvoice.objects.create(
                code=f"arpa-inv-{code}", number=code, amount_rial=amount,
                unsettled_rial=amount, dataset=Dataset.REAL, **kw,
            )

        self.i_own = invoice("i1", 30_000_000, owner=self.rep)
        self.i_deal = invoice("i2", 5_000_000, deal=self.won)          # rep from deal
        self.i_customer = invoice("i3", 2_000_000)                     # rep from customer
        self.i_sister = invoice("i4", 900_000_000, is_intercompany=True)
        self.i_bank = invoice("i5", 7_000_000, customer=self.bank,
                              channel=SalesChannel.ORGANIZATIONAL, owner=self.bank_rep)
        # Arrived before its آرپا party was matched — still a sale.
        self.i_waiting = invoice("i6", 3_000_000, customer=None,
                                 party_code="777001", party_name="هنوز تطبیق‌نخورده")
        # The window's first day, which a datetime comparison drops.
        self.i_edge = invoice("i7", 1_000_000, owner=self.rep, issued_at=self.start)

    def _window(self):
        return {"date_from": self.start.isoformat(), "date_to": self.end.isoformat()}

    def _f(self, **extra):
        return rpt.Filters.from_query({**self._window(), **extra})

    SALES = 30_000_000 + 5_000_000 + 2_000_000 + 7_000_000 + 3_000_000 + 1_000_000

    # -- reconciliation -------------------------------------------------
    def test_sales_is_every_invoice_except_intercompany(self):
        total = self._f().invoices().aggregate(s=Sum("amount_rial"))["s"]
        self.assertEqual(total, self.SALES)

    def test_an_unmatched_invoice_is_still_a_sale(self):
        """
        An invoice whose party waits in the review queue used to be skipped,
        and that hid 24% of 1405 from every total.
        """
        self.assertTrue(self._f().invoices().filter(number="i6").exists())

    def test_won_deals_are_not_added_to_sales(self):
        f = self._f()
        rows = [r for r in rpt.report_sales(f, "time")["rows"] if r["amount"]]
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["amount"], self.SALES)
        self.assertNotIn("invoiced", rows[0])

    def test_every_breakdown_sums_to_the_same_total(self):
        for axis in ("user", "team", "province", "group", "source", "customer"):
            data = rpt.report_sales(self._f(), axis)
            self.assertEqual(data["totals"]["amount"], self.SALES, axis)

    def test_an_invoice_on_the_first_day_of_the_window_is_inside_it(self):
        self.assertTrue(self._f().invoices().filter(number="i7").exists())

    # -- attribution ----------------------------------------------------
    def test_the_rep_falls_back_to_the_deal_then_the_customer_owner(self):
        reps = dict(self._f().invoices().values_list("number", "rep_id"))
        self.assertEqual(reps["i1"], self.rep.pk)          # invoice's own بازاریاب
        self.assertEqual(reps["i2"], self.deal_owner.pk)   # the linked deal
        self.assertEqual(reps["i3"], self.rep.pk)          # the customer's owner
        self.assertIsNone(reps["i6"])                      # nothing to go on

    def test_by_salesperson_names_what_is_left_unattributed(self):
        rows = {r["label"]: r["amount"] for r in rpt.report_sales(self._f(), "user")["rows"]}
        self.assertEqual(rows["کارشناس الف"], 30_000_000 + 2_000_000 + 1_000_000)
        self.assertEqual(rows["کارشناس معامله"], 5_000_000)
        self.assertEqual(rows["بدون کارشناس"], 3_000_000)
        self.assertNotIn("—", rows)

    def test_the_customer_axis_shows_the_review_queue_as_what_it_is(self):
        labels = {r["label"] for r in rpt.report_sales(self._f(), "customer")["rows"]}
        self.assertIn("در انتظار تطبیق مشتری", labels)

    # -- the dashboard --------------------------------------------------
    def test_the_dashboard_has_one_sales_card_that_reconciles(self):
        self.client.force_authenticate(self.ceo)
        res = self.client.get("/api/crm/dashboard/", self._window())
        self.assertEqual(res.status_code, 200)
        cards = {c["key"]: c for c in res.data["cards"]}
        self.assertNotIn("won", cards)
        self.assertNotIn("invoiced", cards)
        sales = cards["sales"]
        self.assertEqual(sales["value"], self.SALES)
        self.assertEqual(sales["sub"]["intercompany"], 900_000_000)
        self.assertEqual(sales["sub"]["unmatched"], 3_000_000)
        self.assertEqual(sales["drill"]["kind"], "invoices")

    def test_won_but_unbilled_is_pipeline_and_drills_to_those_deals(self):
        self.client.force_authenticate(self.ceo)
        cards = {c["key"]: c for c in self.client.get(
            "/api/crm/dashboard/", self._window()).data["cards"]}
        unbilled = cards["unbilled"]
        self.assertEqual(unbilled["value"], 4_000_000)

        res = self.client.get("/api/crm/deals/", unbilled["drill"]["params"])
        self.assertEqual({d["code"] for d in res.data["results"]}, {"d-m2"})

    def test_profit_is_labelled_as_deal_profit(self):
        self.assertEqual(rpt.report_profit(self._f(), "user")["title"], "سود معاملات")

    # -- scope ----------------------------------------------------------
    def test_a_department_sees_its_own_sales_by_the_invoice_department(self):
        self.client.force_authenticate(_user("bank-mgr-m", "manager", "sales_org"))
        res = self.client.get("/api/crm/invoices/", self._window())
        self.assertEqual({r["number"] for r in res.data["results"]}, {"i5"})

    def test_a_salesperson_sees_the_sales_attributed_to_them(self):
        """Including those credited through their customer — without the
        fallback a rep would not see their own accounts being billed."""
        user = _user("rep-m", "operator", "sales_team")
        self.rep.user = user
        self.rep.save(update_fields=["user"])
        self.client.force_authenticate(user)

        res = self.client.get("/api/crm/invoices/", self._window())
        self.assertEqual({r["number"] for r in res.data["results"]}, {"i1", "i3", "i7"})

    def test_the_drawer_names_an_unmatched_invoice_by_its_party(self):
        self.client.force_authenticate(self.ceo)
        rows = {r["number"]: r for r in self.client.get(
            "/api/crm/invoices/", self._window()).data["results"]}
        self.assertEqual(rows["i6"]["customer_name"], "هنوز تطبیق‌نخورده")
        self.assertTrue(rows["i6"]["awaiting_match"])
        self.assertEqual(rows["i3"]["owner_name"], "کارشناس الف")


class InvoiceAttachesOnMatchTests(APITestCase):
    """An invoice imported before its party is matched gets its customer
    the moment the party is resolved — by any path."""

    def setUp(self):
        from datetime import date
        self.waiting = SalesInvoice.objects.create(
            code="arpa-inv-w1", number="w1", customer=None, party_code="888001",
            party_name="طرف منتظر", issued_at=date(2025, 10, 1),
            amount_rial=5_000_000, dataset=Dataset.REAL,
        )
        self.customer = Customer.objects.create(
            code="didar-co-w1", name_fa="مشتری دیدار", dataset=Dataset.REAL,
            first_contact_at=timezone.now(),
        )
        self.payload = {"کد": "888001", "نام": "طرف منتظر", "نوع": "حقوقی"}

    def _candidate(self):
        return CustomerMatchCandidate.objects.create(
            source=ExternalSource.ARPA, external_id="888001",
            external_name="طرف منتظر", customer=self.customer,
            method="phone", score=Decimal("0.5"), payload=self.payload,
        )

    def test_accepting_a_match_attaches_the_waiting_invoice(self):
        crm_merge.accept(self._candidate())
        self.waiting.refresh_from_db()
        self.assertEqual(self.waiting.customer_id, self.customer.pk)

    def test_rejecting_a_match_attaches_it_to_the_new_account(self):
        created = crm_merge.reject(self._candidate())
        self.waiting.refresh_from_db()
        self.assertEqual(self.waiting.customer_id, created.pk)

    def test_an_intercompany_customer_marks_its_waiting_invoices(self):
        self.customer.is_intercompany = True
        self.customer.save(update_fields=["is_intercompany"])
        crm_merge.accept(self._candidate())
        self.waiting.refresh_from_db()
        self.assertTrue(self.waiting.is_intercompany)


class ChannelResolverTests(APITestCase):
    """
    Department from evidence, strongest first. Every imported customer used
    to be «همکار», so the bank department's manager saw none of its sales.
    """

    def setUp(self):
        from apps.crm.channels import ChannelResolver
        self.team_rep = DimEmployee.objects.create(code="c-t", full_name_fa="همکار")
        self.b2b_rep = DimEmployee.objects.create(code="c-b", full_name_fa="بی‌تو‌بی")
        self.two = DimEmployee.objects.create(code="c-2", full_name_fa="دو کانال")
        EmployeeChannel.objects.create(employee=self.team_rep, channel=SalesChannel.TEAM, is_active=True)
        EmployeeChannel.objects.create(employee=self.b2b_rep, channel=SalesChannel.B2B, is_active=True)
        EmployeeChannel.objects.create(employee=self.two, channel=SalesChannel.ORGANIZATIONAL, is_active=True)
        EmployeeChannel.objects.create(employee=self.two, channel=SalesChannel.PSP, is_active=True)
        self.r = ChannelResolver()

    def test_arpa_organizational_label_is_the_b2b_book(self):
        """«گروه فروش سازمانی» was mapped to `organizational`; the one rep
        آرپا tags with it sits on the B2B roster."""
        self.assertEqual(self.r.invoice("گروه فروش سازمانی", None, ""), SalesChannel.B2B)
        self.assertEqual(self.r.invoice("گروه فروش بانکی", None, ""), SalesChannel.ORGANIZATIONAL)

    def test_the_invoice_label_beats_the_roster(self):
        self.assertEqual(
            self.r.invoice("گروه فروش همکار", self.b2b_rep.pk, ""), SalesChannel.TEAM
        )

    def test_a_single_roster_channel_decides(self):
        self.assertEqual(self.r.invoice("", self.b2b_rep.pk, "سایر طرف حسابها"), SalesChannel.B2B)

    def test_a_rep_in_two_channels_decides_nothing(self):
        self.assertEqual(
            self.r.invoice("", self.two.pk, "نمابر مهر بانکها"), SalesChannel.ORGANIZATIONAL
        )
        self.assertEqual(self.r.invoice("", self.two.pk, "سایر طرف حسابها"), SalesChannel.TEAM)

    def test_the_group_decides_when_nothing_else_does(self):
        self.assertEqual(self.r.customer(None, "نمابر مهر سازمانها"), SalesChannel.B2B)
        self.assertEqual(self.r.customer(None, "مشتریان مشترک"), SalesChannel.TEAM)

    def test_rederiving_moves_imported_customers_and_their_deals(self):
        from apps.crm.channels import rederive_customer_channels
        now = timezone.now()
        imported = Customer.objects.create(
            code="arpa-ch1", name_fa="وارد شده", dataset=Dataset.REAL,
            owner=self.b2b_rep, first_contact_at=now,
        )
        CustomerExternalRef.objects.create(
            customer=imported, source=ExternalSource.ARPA, external_id="ch1",
        )
        typed = Customer.objects.create(
            code="c-typed", name_fa="ساخته در برنامه", dataset=Dataset.REAL,
            owner=self.b2b_rep, first_contact_at=now, channel=SalesChannel.TEAM,
        )
        deal = Deal.objects.create(
            code="d-ch1", title="م", customer=imported, dataset=Dataset.REAL,
            opened_at=now,
        )

        rederive_customer_channels()

        imported.refresh_from_db(); typed.refresh_from_db(); deal.refresh_from_db()
        self.assertEqual(imported.channel, SalesChannel.B2B)
        self.assertEqual(deal.channel, SalesChannel.B2B)
        # A customer a department created in the app is left where they put it.
        self.assertEqual(typed.channel, SalesChannel.TEAM)


class WorkScreensTests(APITestCase):
    """
    The screens added on top of the lists — کارتابل امروز, global search, the
    Excel exports and the bulk actions — each answer from the same scope as
    the lists. None of them may become the side door a list closed: a rep's
    search, worklist or export holds their own book and nothing else.

    Reuses ScopeTests' fixture: two reps with a customer and a deal each, and
    a manager over both.
    """

    setUp = ScopeTests.setUp

    def _task(self, owner, customer, days_ago, title):
        from apps.crm.models import Task
        return Task.objects.create(
            title=title, customer=customer, owner=owner, dataset=Dataset.REAL,
            due_at=timezone.now() - timedelta(days=days_ago),
        )

    # ---- اقدام بعدی + تاریخ -------------------------------------------------
    def test_open_deal_without_next_action_is_flagged_until_it_has_one(self):
        from apps.crm.models import Task
        self.client.force_authenticate(self.rep)
        data = self.client.get("/api/crm/today/").data
        self.assertIn(self.my_deal.id, [d["id"] for d in data["no_next_action"]])
        row = next(d for d in self.client.get("/api/crm/deals/", {"status": "open"}).data["results"]
                   if d["id"] == self.my_deal.id)
        self.assertTrue(row["next_action"]["missing"])
        Task.objects.create(title="تماس", deal=self.my_deal, customer=self.my_customer,
                            owner=self.mine, dataset=Dataset.REAL,
                            due_at=timezone.now() + timedelta(days=1))
        data = self.client.get("/api/crm/today/").data
        self.assertNotIn(self.my_deal.id, [d["id"] for d in data["no_next_action"]])
        missing = self.client.get("/api/crm/deals/", {"status": "open", "next_action": "missing"}).data
        self.assertNotIn(self.my_deal.id, [d["id"] for d in missing["results"]])

    def test_new_open_deal_needs_a_next_action(self):
        self.client.force_authenticate(self.rep)
        body = {"customer": self.my_customer.id, "title": "تازه"}
        res = self.client.post("/api/crm/deals/", body, format="json")
        self.assertEqual(res.status_code, 400)
        self.assertIn("next_action_title", res.data)
        res = self.client.post("/api/crm/deals/", {
            **body, "next_action_title": "ارسال نمونه",
            "next_action_due": str(timezone.localdate() + timedelta(days=2)),
        }, format="json")
        self.assertEqual(res.status_code, 201, res.data)
        deal = Deal.objects.get(title="تازه")
        self.assertEqual(deal.tasks.get().title, "ارسال نمونه")

    # ---- کارتابل امروز ----------------------------------------------------
    def test_today_lists_only_the_reps_own_work(self):
        self._task(self.mine, self.my_customer, 2, "کار من")
        self._task(self.theirs, self.their_customer, 2, "کار دیگری")
        self.client.force_authenticate(self.rep)
        data = self.client.get("/api/crm/today/").data
        self.assertEqual([t["title"] for t in data["overdue"]], ["کار من"])

    def test_today_ignores_an_owner_param_from_a_rep(self):
        self._task(self.theirs, self.their_customer, 2, "کار دیگری")
        self.client.force_authenticate(self.rep)
        data = self.client.get("/api/crm/today/", {"owner": self.theirs.id}).data
        self.assertEqual(data["overdue"], [])

    def test_old_overdue_tasks_are_counted_not_listed(self):
        """Imported history must not bury today's work (see BACKLOG_DAYS)."""
        self._task(self.mine, self.my_customer, 2, "تازه")
        self._task(self.mine, self.my_customer, 200, "قدیمی")
        self.client.force_authenticate(self.rep)
        data = self.client.get("/api/crm/today/").data
        self.assertEqual([t["title"] for t in data["overdue"]], ["تازه"])
        self.assertEqual(data["counters"]["backlog"], 1)

    def test_unlinked_account_gets_an_empty_worklist(self):
        self._task(self.theirs, self.their_customer, 2, "کار دیگری")
        self.client.force_authenticate(self.unlinked)
        data = self.client.get("/api/crm/today/").data
        self.assertEqual(data["overdue"], [])
        self.assertEqual(data["counters"]["open_count"], 0)

    # ---- search -----------------------------------------------------------
    def test_search_finds_only_what_the_lists_would_show(self):
        self.client.force_authenticate(self.rep)
        data = self.client.get("/api/crm/search/", {"q": "معامله"}).data
        self.assertEqual([d["title"] for d in data["deals"]], ["معامله من"])
        data = self.client.get("/api/crm/search/", {"q": "مشتری"}).data
        self.assertEqual([c["name_fa"] for c in data["customers"]], ["مشتری من"])

    # ---- Excel ------------------------------------------------------------
    def _sheet_rows(self, res):
        from io import BytesIO
        from openpyxl import load_workbook
        self.assertEqual(res.status_code, 200, getattr(res, "data", None))
        ws = load_workbook(BytesIO(res.content)).worksheets[0]
        # Title block, blank line, header — data starts on row 5. The bold
        # «جمع کل» line under the data is a total, not a record.
        return [
            r for r in ws.iter_rows(min_row=5, values_only=True)
            if any(r) and r[0] != "جمع کل"
        ]

    def test_drill_export_holds_every_row_not_one_page(self):
        now = timezone.now()
        for i in range(40):
            Deal.objects.create(
                code=f"d-bulk-{i}", title=f"انبوه {i}", customer=self.my_customer,
                owner=self.mine, stage=self.stage, dataset=Dataset.REAL,
                opened_at=now - timedelta(days=2),
            )
        self.client.force_authenticate(self.rep)
        res = self.client.get("/api/crm/export/drill/", {"export_kind": "deals", "status": "open", "page_size": 25})
        titles = [r[1] for r in self._sheet_rows(res)]
        self.assertEqual(len(titles), 41)
        self.assertNotIn("معامله دیگری", titles)

    def test_drill_export_can_be_narrowed_to_ticked_rows(self):
        self.client.force_authenticate(self.boss)
        res = self.client.get("/api/crm/export/drill/", {
            "export_kind": "deals", "status": "open", "ids": str(self.their_deal.id),
        })
        self.assertEqual([r[1] for r in self._sheet_rows(res)], ["معامله دیگری"])

    def test_report_export_is_a_workbook(self):
        self.client.force_authenticate(self.boss)
        res = self.client.get("/api/crm/reports/incoming/export/", {"axis": "user"})
        self.assertEqual(res.status_code, 200)
        self.assertIn("spreadsheetml", res["Content-Type"])

    # ---- bulk actions -------------------------------------------------------
    def test_a_rep_cannot_reassign_in_bulk(self):
        self.client.force_authenticate(self.rep)
        res = self.client.post("/api/crm/deals/bulk-assign/", {
            "ids": [self.my_deal.id], "owner": self.theirs.id,
        }, format="json")
        self.assertEqual(res.status_code, 403)

    def test_bulk_move_cannot_reach_someone_elses_deal(self):
        other_stage = PipelineStage.objects.create(
            code="s-next", name_fa="مرحله بعد", kind="open", order=2,
            probability_pct=50, dataset=Dataset.REAL,
        )
        self.client.force_authenticate(self.rep)
        res = self.client.post("/api/crm/deals/bulk-move/", {
            "ids": [self.my_deal.id, self.their_deal.id], "stage": other_stage.id,
        }, format="json")
        self.assertEqual(res.data["moved"], 1)
        self.their_deal.refresh_from_db()
        self.assertEqual(self.their_deal.stage_id, self.stage.id)
        # And the one it did move left a stage event, like a drag would.
        self.assertTrue(self.my_deal.stage_events.filter(to_stage=other_stage).exists())

    # ---- lists --------------------------------------------------------------
    def test_lists_honour_the_page_size_they_ask_for(self):
        now = timezone.now()
        for i in range(12):
            Deal.objects.create(
                code=f"d-page-{i}", title=f"صفحه {i}", customer=self.my_customer,
                owner=self.mine, stage=self.stage, dataset=Dataset.REAL,
                opened_at=now - timedelta(days=2),
            )
        self.client.force_authenticate(self.rep)
        data = self.client.get("/api/crm/deals/", {"status": "open", "page_size": 5}).data
        self.assertEqual(len(data["results"]), 5)
        self.assertEqual(data["count"], 13)

    def test_unknown_ordering_is_ignored_not_obeyed(self):
        self.client.force_authenticate(self.boss)
        res = self.client.get("/api/crm/deals/", {"status": "open", "ordering": "owner__user__password"})
        self.assertEqual(res.status_code, 200)


class GeoAndComparisonTests(APITestCase):
    """
    فروش جغرافیایی and the dashboard's «نسبت به دوره قبل».

    The map places a sale by the customer's province, so the two failures
    worth guarding are a sale on the wrong province and a rep zooming into a
    province and seeing a colleague's customers there.
    """

    def setUp(self):
        from apps.crm.jalali import jalali_month_of, month_bounds
        from apps.sales.models import DimProvince

        self.tehran = DimProvince.objects.create(code="t-teh", name_fa="تهران")
        self.fars = DimProvince.objects.create(code="t-fars", name_fa="فارس")
        self.mine = DimEmployee.objects.create(code="g-mine", full_name_fa="کارشناس من")
        self.theirs = DimEmployee.objects.create(code="g-theirs", full_name_fa="کارشناس دیگر")
        self.rep = _user("geo-rep", "operator", "sales_team")
        self.mine.user = self.rep
        self.mine.save(update_fields=["user"])
        self.ceo = _user("geo-ceo", "executive")

        now = timezone.now()
        jy, jm = jalali_month_of(timezone.localdate())
        self.month_start, self.month_end = month_bounds(jy, jm)
        self.a = Customer.objects.create(
            code="g-a", name_fa="مشتری تهران من", province=self.tehran, city="تهران",
            owner=self.mine, dataset=Dataset.REAL, first_contact_at=now,
        )
        self.b = Customer.objects.create(
            code="g-b", name_fa="مشتری تهران دیگری", province=self.tehran,
            owner=self.theirs, dataset=Dataset.REAL, first_contact_at=now,
        )
        self.c = Customer.objects.create(
            code="g-c", name_fa="مشتری فارس", province=self.fars,
            owner=self.theirs, dataset=Dataset.REAL, first_contact_at=now,
        )
        self.idle = Customer.objects.create(
            code="g-idle", name_fa="مشتری بی‌خرید", province=self.tehran,
            owner=self.mine, dataset=Dataset.REAL, first_contact_at=now,
        )
        day = self.month_start
        for n, (cust, amount) in enumerate(((self.a, 300), (self.b, 500), (self.c, 200)), 1):
            inv = SalesInvoice.objects.create(
                code=f"g-inv-{n}", number=str(n), customer=cust, issued_at=day,
                amount_rial=amount, owner=cust.owner, dataset=Dataset.REAL,
                channel=SalesChannel.TEAM,
            )
            SalesInvoiceItem.objects.create(
                invoice=inv, product_name="رول حرارتی", quantity=1,
                amount_rial=amount, dataset=Dataset.REAL,
            )
        # Last month's sale, for the comparison.
        prev_start, _ = month_bounds(*( (jy, jm - 1) if jm > 1 else (jy - 1, 12) ))
        SalesInvoice.objects.create(
            code="g-inv-prev", number="99", customer=self.a, issued_at=prev_start,
            amount_rial=100, owner=self.mine, dataset=Dataset.REAL,
            channel=SalesChannel.TEAM,
        )

    def _window(self):
        return {
            "date_from": self.month_start.isoformat(),
            "date_to": (self.month_end - timedelta(days=1)).isoformat(),
        }

    def test_overview_places_sales_by_customer_province(self):
        self.client.force_authenticate(self.ceo)
        res = self.client.get("/api/crm/geo/", self._window())
        self.assertEqual(res.status_code, 200)
        rows = {r["label"]: r for r in res.data["rows"]}
        self.assertEqual(rows["تهران"]["amount"], 800)
        self.assertEqual(rows["فارس"]["amount"], 200)
        self.assertEqual(rows["تهران"]["share_pct"], 80)
        self.assertEqual(res.data["total"], 1000)

    def test_zoom_lists_the_whole_book_buyers_first(self):
        self.client.force_authenticate(self.ceo)
        res = self.client.get("/api/crm/geo/", {**self._window(), "province": self.tehran.id})
        self.assertEqual(res.status_code, 200)
        names = [c["label"] for c in res.data["customers"]]
        self.assertEqual(names[:2], ["مشتری تهران دیگری", "مشتری تهران من"])
        self.assertIn("مشتری بی‌خرید", names)
        self.assertNotIn("مشتری فارس", names)
        self.assertEqual(res.data["amount"], 800)
        self.assertEqual(res.data["products"][0]["amount"], 800)

    def test_rep_zooms_into_their_own_customers_only(self):
        self.client.force_authenticate(self.rep)
        res = self.client.get("/api/crm/geo/", {**self._window(), "province": self.tehran.id})
        self.assertEqual(res.status_code, 200)
        names = {c["label"] for c in res.data["customers"]}
        self.assertEqual(names, {"مشتری تهران من", "مشتری بی‌خرید"})
        self.assertEqual(res.data["amount"], 300)

    def test_unknown_province_is_404(self):
        self.client.force_authenticate(self.ceo)
        res = self.client.get("/api/crm/geo/", {"province": 99999})
        self.assertEqual(res.status_code, 404)

    def test_previous_window_is_the_month_before(self):
        f = rpt.Filters.from_query(self._window())
        pf = rpt.previous_window(f)
        from apps.crm.jalali import jalali_month_of, month_bounds
        jy, jm = jalali_month_of(f.start - timedelta(days=1))
        self.assertEqual(pf.start, month_bounds(jy, jm)[0])
        # The month is still running, so only as many days of the last one.
        elapsed = timezone.localdate() + timedelta(days=1) - f.start
        self.assertEqual(pf.end - pf.start, elapsed)

    def test_dashboard_sales_card_carries_previous_value(self):
        self.client.force_authenticate(self.ceo)
        res = self.client.get("/api/crm/dashboard/", self._window())
        sales = next(c for c in res.data["cards"] if c["key"] == "sales")
        self.assertEqual(sales["value"], 1000)
        # Running month: compared with the same number of days last month,
        # and the old sale is on day one of it.
        self.assertEqual(sales["prev"], 100)
        pipeline = next(c for c in res.data["cards"] if c["key"] == "pipeline")
        self.assertIsNone(pipeline["prev"])


class SampleSeedTests(APITestCase):
    """`seed_crm_sample` must be visible as a sample and removable without residue."""

    def setUp(self):
        from apps.sales.models import DimProvince

        for i, name in enumerate(("تهران", "اصفهان", "فارس")):
            DimProvince.objects.create(code=f"s-p{i}", name_fa=name)
        e = DimEmployee.objects.create(code="s-rep", full_name_fa="کارشناس نمونه")
        EmployeeChannel.objects.create(employee=e, channel=SalesChannel.TEAM)
        self.ceo = _user("seed-ceo", "executive")

    def test_seed_is_flagged_and_clear_removes_every_row(self):
        from django.core.management import call_command

        real = Customer.objects.create(
            code="keep-me", name_fa="مشتری واقعی", first_contact_at=timezone.now(),
        )
        call_command("seed_crm_sample", customers=15, months=3, stdout=open(__import__("os").devnull, "w"))
        self.assertTrue(Customer.objects.filter(code__startswith="seed-").exists())
        self.client.force_authenticate(self.ceo)
        self.assertTrue(self.client.get("/api/crm/options/").data["sample_data"])

        call_command("seed_crm_sample", clear=True, stdout=open(__import__("os").devnull, "w"))
        self.assertFalse(Customer.objects.filter(code__startswith="seed-").exists())
        self.assertFalse(SalesInvoice.objects.filter(code__startswith="seed-").exists())
        self.assertFalse(Deal.objects.filter(code__startswith="seed-").exists())
        self.assertTrue(Customer.objects.filter(pk=real.pk).exists())
        self.assertFalse(self.client.get("/api/crm/options/").data["sample_data"])


class ArpaUploadTests(APITestCase):
    """«ورود از آرپا»: decode, import idempotently, hold فروش سوری out."""

    HEAD = [
        "کد طرف حساب", "نام طرف حساب", "گروه طرف حساب", "نوع برگه", "تاریخ برگه",
        "شماره برگه", "مبلغ فروش", "مبلغ برگه", "مبلغ تسویه نشده", "نام بازاریاب",
        "مسوول فروش", None, "آدرس",
    ]
    SUB = [None] * 10 + ["نام", "کد", None]

    def setUp(self):
        self.rep = DimEmployee.objects.create(code="u-rep", full_name_fa="صبا موسوی")
        self.boss = _user("u-boss", "manager", "sales_team")
        self.admin = _user("u-admin", "admin")
        self.rep_user = _user("u-rep", "operator", "sales_team")

    def _xlsx(self, rows) -> bytes:
        import io
        import openpyxl

        wb = openpyxl.Workbook()
        ws = wb.active
        ws.append(self.HEAD)
        ws.append(self.SUB)
        for r in rows:
            ws.append(r)
        buf = io.BytesIO()
        wb.save(buf)
        return buf.getvalue()

    def _row(self, number, amount, responsible="گروه فروش همکار", code="400822", date="1405/07/11"):
        return [code, "شرکت نمونه", "سایر طرف حسابها", "فاکتور فروش", date, number,
                amount, amount, amount, "صبا موسوی", responsible,
                "310408" if responsible else "", "قم خیابان امام"]

    def test_sylk_escapes_decode_to_persian(self):
        from apps.crm.arpa_file import read_sylk

        # «کد طرف حساب» exactly as آرپا writes it.
        cell = '\x1b)8\x1bNHI \x1bNi\x1bNDN\x1b-= \x1bNBI\x1bNBO\x1bNKC\x1bNAE'
        data = f'ID;PWXL;N;E\r\nC;Y1;X1;K"{cell}"\r\nC;X2;K948000000\r\nE\r\n'.encode("latin-1")
        self.assertEqual(read_sylk(data), [["کد طرف حساب", 948000000]])

    def test_import_twice_reports_nothing_new(self):
        from apps.crm.arpa_import import run

        data = self._xlsx([self._row("352", 948000000), self._row("353", 100, responsible="")])
        first = run(data, "a.xlsx", "main", commit=True)
        self.assertEqual((first["created"], first["suspect"], first["customers_created"]), (2, 1, 1))
        inv = SalesInvoice.objects.get(number="352")
        self.assertEqual(inv.channel, "team")
        self.assertEqual(inv.arpa_row["مسوول فروش نام"], "گروه فروش همکار")
        self.assertEqual(inv.arpa_row["مسوول فروش کد"], "310408")
        # The province is not guessed from «قم …»: a person fills it in.
        self.assertIsNone(inv.customer.province_id)

        again = run(data, "a.xlsx", "main", commit=True)
        self.assertTrue(again["nothing_new"])
        self.assertEqual((again["created"], again["updated"], again["unchanged"]), (0, 0, 2))
        self.assertIsNotNone(again["previous"])
        self.assertEqual(SalesInvoice.objects.count(), 2)

    def test_single_channel_rep_decides_over_a_mistyped_responsible_group(self):
        """553 of the second book: a همکار کارشناس's invoice to a همکار customer
        typed «گروه فروش سازمانی» in آرپا showed up under B2B. The کارشناس's
        own channel wins — and a plain re-upload heals invoices already in."""
        from apps.crm.arpa_import import run

        data = self._xlsx([self._row("553", 272160000, responsible="گروه فروش سازمانی")])
        run(data, "a.xlsx", "main", commit=True)
        self.assertEqual(SalesInvoice.objects.get(number="553").channel, SalesChannel.B2B)  # no roster yet

        EmployeeChannel.objects.create(employee=self.rep, channel=SalesChannel.TEAM, is_active=True)
        again = run(data, "a.xlsx", "main", commit=True)
        self.assertEqual(again["updated"], 1)
        self.assertEqual(SalesInvoice.objects.get(number="553").channel, SalesChannel.TEAM)

    def test_revert_puts_the_previous_upload_back(self):
        from apps.crm.arpa_import import run
        from apps.crm.models import ImportBatch

        # First upload: 352 and 353. Second: 352 changed, 353 gone from آرپا, 354 and a new party added.
        run(self._xlsx([self._row("352", 1000), self._row("353", 2000)]), "a.xlsx", "main", commit=True)
        before_deal = SalesInvoice.objects.get(number="352").deal.amount_rial
        second = run(self._xlsx([self._row("352", 1500), self._row("354", 700, code="999001")]),
                     "b.xlsx", "main", commit=True)
        self.assertEqual((second["created"], second["updated"]), (1, 1))
        self.assertFalse(SalesInvoice.objects.filter(number="353").exists())

        self.client.force_authenticate(self.admin)
        rows = self.client.get("/api/crm/arpa-import/").data["imports"]
        self.assertEqual([r["can_revert"] for r in rows], [True, False])  # only the newest
        r = self.client.post(f"/api/crm/arpa-import/{rows[1]['id']}/revert/")
        self.assertEqual(r.status_code, 400)
        r = self.client.post(f"/api/crm/arpa-import/{rows[0]['id']}/revert/")
        self.assertEqual(r.status_code, 200, r.data)

        self.assertEqual(sorted(SalesInvoice.objects.values_list("number", flat=True)), ["352", "353"])
        inv = SalesInvoice.objects.get(number="352")
        self.assertEqual((inv.amount_rial, inv.deal.amount_rial), (1000, before_deal))
        self.assertIsNotNone(SalesInvoice.objects.get(number="353").deal_id)
        self.assertTrue(Customer.objects.filter(code="arpa-400822").exists())

        rows = self.client.get("/api/crm/arpa-import/").data["imports"]
        self.assertIsNotNone(rows[0]["reverted_at"])
        self.assertEqual([r["can_revert"] for r in rows], [False, True])  # now the first can go too
        # The same file again is a fresh upload, not «already read».
        again = run(self._xlsx([self._row("352", 1500), self._row("354", 700, code="999001")]),
                    "b.xlsx", "main", commit=False)
        self.assertIsNone(again["previous"])
        self.assertEqual(ImportBatch.objects.count(), 2)

    def test_changed_row_updates_and_preview_writes_nothing(self):
        from apps.crm.arpa_import import run

        run(self._xlsx([self._row("352", 1000)]), "a.xlsx", "main", commit=True)
        preview = run(self._xlsx([self._row("352", 1500)]), "b.xlsx", "main", commit=False)
        self.assertEqual(preview["updated"], 1)
        self.assertEqual(SalesInvoice.objects.get(number="352").amount_rial, 1000)
        run(self._xlsx([self._row("352", 1500)]), "b.xlsx", "main", commit=True)
        self.assertEqual(SalesInvoice.objects.get(number="352").amount_rial, 1500)

    def test_books_keep_their_own_numbers(self):
        from apps.crm.arpa_import import run

        run(self._xlsx([self._row("352", 1000)]), "a.xlsx", "main", commit=True)
        run(self._xlsx([self._row("352", 2000)]), "b.xlsx", "rollmarket", commit=True)
        self.assertEqual(SalesInvoice.objects.filter(number="352").count(), 2)
        # Same party code in both books is the same customer.
        self.assertEqual(Customer.objects.filter(code="arpa-400822").count(), 1)

    def test_invoice_to_the_company_itself_is_fake(self):
        """«کاغذ حساس نمابر مهر» billing itself is فروش سوری, group or no group."""
        from apps.crm.arpa_import import run

        own = self._row("556", 184500000, code="502001")
        own[1] = "کاغذ حساس نمابر مهر"
        own_too = self._row("533", 684000000, responsible="", code="121079")
        own_too[1] = "شرکت تولیدی کاغذ حساس نمابر‌مهر"
        res = run(self._xlsx([self._row("352", 1000), own, own_too]), "a.xlsx", "rollmarket", commit=True)

        self.assertEqual(res["suspect"], 0)
        for number in ("556", "533"):
            inv = SalesInvoice.objects.get(number=number)
            self.assertEqual((inv.review, inv.channel, inv.deal_id), ("fake", "", None))
        self.assertEqual(SalesInvoice.objects.counted().aggregate(s=Sum("amount_rial"))["s"], 1000)
        # A re-upload keeps them out.
        run(self._xlsx([self._row("352", 1000), own, own_too]), "b.xlsx", "rollmarket", commit=True)
        self.assertEqual(SalesInvoice.objects.get(number="556").review, "fake")

    def test_no_commission_invoice_goes_to_no_marketer(self):
        from apps.crm.arpa_import import run

        row = self._row("700", 5000, responsible="")
        row[9] = "بازاریاب بدون پورسانت"
        run(self._xlsx([row]), "a.xlsx", "main", commit=True)
        inv = SalesInvoice.objects.get(number="700")
        self.assertEqual(inv.owner.code, "no-marketer")
        self.assertEqual(inv.review, "suspect")          # still ruled by a manager
        self.assertIsNone(inv.customer.owner)            # a column manages no customer

        self.client.force_authenticate(self.admin)
        self.client.post("/api/crm/suspect-invoices/",
                         {"ids": [inv.pk], "decision": "real", "channel": "team"}, format="json")
        inv.refresh_from_db()
        self.assertEqual((inv.channel, inv.deal.owner.code), ("team", "no-marketer"))

    def test_no_commission_with_a_group_still_goes_to_review(self):
        """امید رایتی 545: «گروه فروش همکار» filled, no بازاریاب — ruled first."""
        from apps.crm.arpa_import import run

        row = self._row("545", 83520000)          # «گروه فروش همکار»
        row[9] = "بازاریاب بدون پورسانت"
        res = run(self._xlsx([row]), "a.xlsx", "main", commit=True)
        inv = SalesInvoice.objects.get(number="545")
        self.assertEqual((res["suspect"], inv.review, inv.deal_id), (1, "suspect", None))

    def test_a_ruling_survives_arpa_filling_the_column(self):
        """515 was ruled سوری; آرپا then wrote «گروه فروش همکار» on it."""
        from apps.crm.arpa_import import run

        run(self._xlsx([self._row("515", 700, responsible="")]), "a.xlsx", "main", commit=True)
        inv = SalesInvoice.objects.get(number="515")
        self.client.force_authenticate(self.admin)
        self.client.post("/api/crm/suspect-invoices/", {"ids": [inv.pk], "decision": "fake"}, format="json")

        run(self._xlsx([self._row("515", 700)]), "b.xlsx", "main", commit=True)
        inv.refresh_from_db()
        self.assertEqual((inv.review, inv.channel, inv.deal_id), ("fake", "", None))

    def test_renumbered_in_arpa_leaves_no_ghost(self):
        """10615 of 08/13 became 10603; 10615 went to another sale on 08/23."""
        from apps.crm.arpa_import import run

        others = [self._row(str(n), 100, date="1405/08/01") for n in range(20)]
        run(self._xlsx(others + [self._row("10615", 11308000000, date="1405/08/13")]),
            "old.xlsx", "main", commit=True)
        later = others + [self._row("10603", 11308000000, date="1405/08/13"),
                          self._row("10615", 2623200000, date="1405/08/23")]
        res = run(self._xlsx(later), "new.xlsx", "main", commit=True)

        self.assertEqual([r["number"] for r in res["removed"]], ["10615"])
        self.assertEqual(
            sorted(SalesInvoice.objects.filter(number__in=["10603", "10615"])
                   .values_list("number", "amount_rial")),
            [("10603", 11308000000), ("10615", 2623200000)],
        )
        self.assertFalse(Deal.objects.filter(amount_rial=11308000000).count() > 1)
        # The other book is not this file's business.
        run(self._xlsx([self._row("9", 5, date="1405/08/05")]), "roll.xlsx", "rollmarket", commit=True)
        self.assertTrue(SalesInvoice.objects.filter(number="10603", book="main").exists())

    def test_a_partial_file_removes_nothing(self):
        from apps.crm.arpa_import import run

        run(self._xlsx([self._row(str(n), 100, date="1405/08/01") for n in range(20)]),
            "full.xlsx", "main", commit=True)
        res = run(self._xlsx([self._row("0", 100, date="1405/08/01")]), "one.xlsx", "main", commit=True)
        self.assertEqual((res["removed"], res["removed_skipped"]), ([], 19))
        self.assertEqual(SalesInvoice.objects.count(), 20)

    def test_suspect_is_out_of_reports_until_ruled_real(self):
        from apps.crm.arpa_import import run

        run(self._xlsx([self._row("352", 1000), self._row("353", 500, responsible="")]),
            "a.xlsx", "main", commit=True)
        f = rpt.Filters.from_query({"date_from": "2026-01-01", "date_to": "2026-12-31"})
        self.assertEqual(f.invoices().aggregate(s=Sum("amount_rial"))["s"], 1000)

        self.client.force_authenticate(self.admin)
        sid = SalesInvoice.objects.get(number="353").pk
        bad = self.client.post("/api/crm/suspect-invoices/", {"ids": [sid], "decision": "real"}, format="json")
        self.assertEqual(bad.status_code, 400)  # «real» needs the sales group
        ok = self.client.post("/api/crm/suspect-invoices/",
                              {"ids": [sid], "decision": "real", "channel": "b2b"}, format="json")
        self.assertEqual(ok.data["updated"], 1)
        self.assertEqual(f.invoices().aggregate(s=Sum("amount_rial"))["s"], 1500)

        # A re-upload keeps the ruling.
        run(self._xlsx([self._row("353", 600, responsible="")]), "b.xlsx", "main", commit=True)
        inv = SalesInvoice.objects.get(number="353")
        self.assertEqual((inv.review, inv.channel), ("real", "b2b"))

    def test_only_the_system_admin_imports_or_rules(self):
        # A sales manager is not enough: these write the sales record.
        for user in (self.rep_user, self.boss):
            self.client.force_authenticate(user)
            self.assertEqual(self.client.get("/api/crm/arpa-import/").status_code, 403)
            self.assertEqual(self.client.get("/api/crm/suspect-invoices/").status_code, 403)
        self.client.force_authenticate(self.admin)
        self.assertEqual(self.client.get("/api/crm/arpa-import/").status_code, 200)

    def test_not_an_invoice_export_is_refused(self):
        import io
        import openpyxl

        wb = openpyxl.Workbook()
        wb.active.append(["نام", "مبلغ"])
        wb.active.append(["x", 1])
        buf = io.BytesIO()
        wb.save(buf)
        self.client.force_authenticate(self.admin)
        from django.core.files.uploadedfile import SimpleUploadedFile
        res = self.client.post("/api/crm/arpa-import/", {
            "file": SimpleUploadedFile("x.xlsx", buf.getvalue()), "book": "main",
        }, format="multipart")
        self.assertEqual(res.status_code, 400)
        self.assertIn("فاکتور فروش", res.data["detail"])


class DidarUploadTests(APITestCase):
    """«ورود از دیدار»: content decides the file, re-uploads are no-ops, no invoices."""

    def setUp(self):
        self.rep = DimEmployee.objects.create(code="d-rep", full_name_fa="هانیه منزه")
        self.admin = _user("d-admin", "admin")
        self.boss = _user("d-boss", "manager", "sales_team")

    @staticmethod
    def _book(type_, header, rows) -> bytes:
        import io
        import openpyxl

        wb = openpyxl.Workbook()
        ws = wb.active
        ws.append(["_type", *header])
        for r in rows:
            ws.append([type_, *r])
        buf = io.BytesIO()
        wb.save(buf)
        return buf.getvalue()

    def _files(self, done="انجام نشده", done_at=None):
        co = self._book("Company", ["کد دیدار شرکت", "نام شرکت", "مسئول شرکت", "شناسه ملی"],
                        [["10", "بانک نمونه", "هانیه منزه", ""]])
        pe = self._book("Contact", ["کد دیدار مشتری", "نام مشتری", "نام خانوادگی مشتری", "کد دیدار شرکت", "مسئول مشتری"],
                        [["20", "علی", "رضایی", "10", "هانیه منزه"], ["21", "سارا", "کریمی", "0", "نفر ناشناس"]])
        de = self._book("Deal", ["کد دیدار معامله", "عنوان معامله", "ارزش معامله", "وضعیت معامله",
                                 "تاریخ ایجاد معامله", "کد دیدار شخص معامله", "کد دیدار شرکت معامله", "مسئول معامله"],
                        [["30", "معامله بانک", "1000", "جاری", "1405/03/01", "0", "10", "هانیه منزه"]])
        ac = self._book("Activity", ["نوع فعالیت", "عنوان فعالیت", "متن فعالیت", "مسئول اجرا فعالیت",
                                     "تاریخ برنامه ریزی شده اجرا فعالیت", "زمان برنامه ریزی شده اجرا فعالیت",
                                     "وضعیت اجرای فعالیت", "تاریخ انجام شدن فعالیت", "زمان انجام شدن فعالیت",
                                     "کد اشخاص فعالیت", "کد شرکت های فعالیت", "کد معامله فعالیت"],
                        [["تماس پیگیری", "تماس پیگیری", "", "هانیه منزه", "1405/03/02", " 10:00",
                          done, done_at, " 10:05" if done_at else None, "20", "10", "30"],
                         ["تماس پیگیری", "تماس پیگیری", "صحبت شد", "هانیه منزه", "1405/03/01", " 09:00",
                          "انجام شده", "1405/03/01", " 09:10", "21", "", ""]])
        # Deliberately misleading names: the content says what each file is.
        return [("کارت ها.xlsx", co), ("a.xlsx", pe), ("b.xlsx", de), ("یاداشت ها.xlsx", ac)]

    def test_import_then_nothing_new_and_no_invoices(self):
        from apps.crm.didar_import import run

        employees = DimEmployee.objects.count()
        first = run(self._files(), commit=True)
        k = first["kinds"]
        self.assertEqual((k["companies"]["created"], k["contacts"]["created"], k["contacts"]["merged"]), (1, 1, 1))
        self.assertEqual(k["deals"]["created"], 1)
        self.assertEqual(Activity.objects.count(), 1)
        self.assertEqual(Task.objects.exclude(external_key="").count(), 1)
        self.assertEqual(SalesInvoice.objects.count(), 0)
        # An unknown name is reported and left blank — no employee invented.
        self.assertEqual(DimEmployee.objects.count(), employees)
        self.assertIn("نفر ناشناس", [r["name"] for r in first["unknown_reps"]])
        self.assertIsNone(Customer.objects.get(code="didar-pe-21").owner_id)

        again = run(self._files(), commit=True)
        self.assertTrue(again["nothing_new"])
        self.assertEqual(Activity.objects.count(), 1)

    def test_planned_call_done_later_becomes_an_activity(self):
        from apps.crm.didar_import import run

        run(self._files(), commit=True)
        res = run(self._files(done="انجام شده", done_at="1405/03/02"), commit=True)
        self.assertEqual(res["kinds"]["activities"]["updated"], 1)
        self.assertEqual(Activity.objects.count(), 2)
        self.assertEqual(Task.objects.exclude(external_key="").count(), 0)

    def test_existing_customer_is_filled_not_overwritten(self):
        from apps.crm.didar_import import run

        run(self._files(), commit=True)
        c = Customer.objects.get(code="didar-co-10")
        c.name_fa, c.phone = "نام دستی", "021-1"
        c.save()
        run(self._files(), commit=True)
        c.refresh_from_db()
        self.assertEqual((c.name_fa, c.phone), ("نام دستی", "021-1"))

    def test_only_the_system_admin(self):
        self.client.force_authenticate(self.boss)
        self.assertEqual(self.client.get("/api/crm/didar-import/").status_code, 403)
        self.client.force_authenticate(self.admin)
        self.assertEqual(self.client.get("/api/crm/didar-import/").status_code, 200)

    def test_not_a_didar_file_is_refused(self):
        from django.core.files.uploadedfile import SimpleUploadedFile
        import io
        import openpyxl

        wb = openpyxl.Workbook()
        wb.active.append(["نام", "مبلغ"])
        buf = io.BytesIO()
        wb.save(buf)
        self.client.force_authenticate(self.admin)
        res = self.client.post("/api/crm/didar-import/", {
            "files": [SimpleUploadedFile("x.xlsx", buf.getvalue())],
        }, format="multipart")
        self.assertEqual(res.status_code, 400)
        self.assertIn("دیدار", res.data["detail"])


class CrmWipeTests(APITestCase):
    """پاک‌سازی داده: everything an upload brings back goes; customers and products stay."""

    def setUp(self):
        from datetime import date

        self.admin = _user("w-admin", "admin")
        self.boss = _user("w-boss", "manager", "sales_team")
        now = timezone.now()
        self.customer = Customer.objects.create(
            code="w-c", name_fa="مشتری بماند", first_contact_at=now,
            last_activity_at=now, first_deal_won_at=now,
        )
        self.product = Product.objects.create(code="w-p", name_fa="کالا بماند")
        deal = Deal.objects.create(code="w-d", title="معامله", customer=self.customer, opened_at=now)
        DealItem.objects.create(deal=deal, product=self.product)
        Activity.objects.create(kind="call_out", customer=self.customer, at=now)
        Task.objects.create(title="کار", customer=self.customer, due_at=now)
        SalesInvoice.objects.create(code="w-i", number="1", customer=self.customer,
                                    issued_at=date(2026, 1, 1), amount_rial=10)

    def test_wipes_all_but_customers_and_products(self):
        self.client.force_authenticate(self.admin)
        refused = self.client.post("/api/crm/wipe/", {"confirm": "بله"}, format="json")
        self.assertEqual(refused.status_code, 400)
        self.assertEqual(Deal.objects.count(), 1)

        res = self.client.post("/api/crm/wipe/", {"confirm": "پاک شود"}, format="json")
        self.assertEqual(res.status_code, 200)
        for model in (Deal, DealItem, Activity, Task, SalesInvoice):
            self.assertEqual(model.objects.count(), 0, model.__name__)
        self.customer.refresh_from_db()
        self.assertIsNone(self.customer.last_activity_at)
        self.assertTrue(Product.objects.filter(pk=self.product.pk).exists())

    def test_only_the_system_admin(self):
        self.client.force_authenticate(self.boss)
        self.assertEqual(self.client.get("/api/crm/wipe/").status_code, 403)
        self.assertEqual(self.client.post("/api/crm/wipe/", {"confirm": "پاک شود"}, format="json").status_code, 403)
        self.assertEqual(Deal.objects.count(), 1)


class InvoiceIsTheWonDealTests(ArpaUploadTests):
    """Each counted آرپا invoice is one won deal; دیدار brings no won deals."""

    def test_counted_invoice_has_a_won_deal_suspect_has_none(self):
        from apps.crm.arpa_import import run

        run(self._xlsx([self._row("352", 1000), self._row("353", 500, responsible="")]),
            "a.xlsx", "main", commit=True)
        sale = SalesInvoice.objects.get(number="352")
        self.assertEqual((sale.deal.status, sale.deal.amount_rial), ("won", 1000))
        self.assertEqual(sale.deal.owner, self.rep)
        self.assertIsNone(SalesInvoice.objects.get(number="353").deal_id)
        self.assertIsNotNone(sale.customer.first_deal_won_at)

        # Uploading again does not add a second deal.
        run(self._xlsx([self._row("352", 1000), self._row("353", 500, responsible="")]),
            "a.xlsx", "main", commit=True)
        self.assertEqual(Deal.objects.count(), 1)

    def test_ruling_adds_and_removes_the_deal(self):
        from apps.crm.arpa_import import run

        run(self._xlsx([self._row("353", 500, responsible="")]), "a.xlsx", "main", commit=True)
        sid = SalesInvoice.objects.get(number="353").pk
        self.client.force_authenticate(self.admin)
        self.client.post("/api/crm/suspect-invoices/", {"ids": [sid], "decision": "real", "channel": "b2b"}, format="json")
        deal = SalesInvoice.objects.get(pk=sid).deal
        self.assertEqual((deal.status, deal.channel), ("won", "b2b"))
        self.client.post("/api/crm/suspect-invoices/", {"ids": [sid], "decision": "fake"}, format="json")
        self.assertEqual(Deal.objects.count(), 0)


class DidarWonDealTests(DidarUploadTests):
    def test_a_won_didar_deal_is_not_imported(self):
        from apps.crm.didar_import import run

        files = self._files()
        files[2] = ("b.xlsx", self._book(
            "Deal", ["کد دیدار معامله", "عنوان معامله", "ارزش معامله", "وضعیت معامله",
                     "تاریخ ایجاد معامله", "کد دیدار شخص معامله", "کد دیدار شرکت معامله"],
            [["30", "جاری", "1000", "جاری", "1405/03/01", "0", "10"],
             ["31", "موفق", "5000", "موفق", "1405/03/01", "0", "10"],
             ["32", "ناموفق", "700", "ناموفق", "1405/03/01", "0", "10"]],
        ))
        res = run(files, commit=True)
        self.assertEqual(res["kinds"]["deals"]["created"], 2)
        self.assertEqual(res["kinds"]["deals"]["skipped"], {"موفق — از فاکتور آرپا می‌آید": 1})
        self.assertFalse(Deal.objects.filter(status="won").exists())


class TeamyarCustomerImportTests(APITestCase):
    """ورود مشتریان: codes decide the match, never names; fill-only; idempotent."""

    HEAD = ["شناسه", "نام", "نام خانوادگی", "کد ملی", "مدیر عامل", "کد اقتصادی", "حقیقی / حقوقی",
            "شماره پاسپورت", "شماره موبایل", "فکس", "ایمیل", "وب سایت", "کشور", "استان", "شهر",
            "کدپستی", "آدرس", "تعداد پرسنل", "برچسب", "شماره پروانه کسب", "تلفن محل کار",
            "آخرین توضیحات", "تلفن منزل", "طبقه بندی"]
    CODES = ["ID", "NAME", "LAST_NAME", "NATIONAL_CODE", "TITLE", "TIN", "ACCOUNT", "KPP", "PHONE",
             "FAX", "EMAIL", "WEB", "COUNTRY", "STATE", "CITY", "ZIP", "ADDRESS", "NUMBER_PERSONNEL",
             "LABLE", "PROPERTY_CODE", "WORK_PHONE", "LAST_COMMENT", "HOME_PHONE", None]

    def setUp(self):
        from apps.sales.models import DimProvince

        DimProvince.objects.create(code="ty-teh", name_fa="تهران")
        now = timezone.now()
        self.arpa_c = Customer.objects.create(code="arpa-101003", name_fa="فرهاد خان محمدی", first_contact_at=now)
        CustomerExternalRef.objects.create(source=ExternalSource.ARPA, external_id="101003", customer=self.arpa_c)
        self.didar_c = Customer.objects.create(code="didar-pe-1132", name_fa="اقای پورمند", phone="021-1",
                                               first_contact_at=now)
        CustomerExternalRef.objects.create(source=ExternalSource.DIDAR, external_id="pe-1132", customer=self.didar_c)

    def _row(self, **kw):
        base = {c: None for c in self.CODES if c}
        base.update(ACCOUNT="حقیقی", LABLE="مشتری")
        base.update(kw)
        return [base.get(c) if c else kw.get("CLASS") for c in self.CODES]

    def _book(self, rows) -> bytes:
        import io
        import openpyxl

        wb = openpyxl.Workbook()
        ws = wb.active
        ws.title = "حقیقی"
        ws.append(self.HEAD)
        ws.append(self.CODES)
        for r in rows:
            ws.append(r)
        buf = io.BytesIO()
        wb.save(buf)
        return buf.getvalue()

    def _files(self):
        return [("Teamyar_Client12.xlsx", self._book([
            self._row(ID="101003", NAME="فرهاد", LAST_NAME="خان محمدی", PHONE="09128015754",
                      STATE="تهران", LAST_COMMENT="منبع: آرپا کد 101003 | گروه آرپا: سایر"),
            self._row(ID="9", NAME="اقای پورمند", WORK_PHONE="021-999",
                      LAST_COMMENT="منبع: دیدار کد 1132 | مسئول در دیدار: کسی"),
            self._row(ID="10", NAME="تامین‌کننده‌ای", LABLE="تامین کننده"),
            self._row(ID="11", NAME="بانک ملی شعبه الف", ACCOUNT="حقوقی", NATIONAL_CODE="10100834460"),
            self._row(ID="12", NAME="بانک ملی شعبه ب", ACCOUNT="حقوقی", NATIONAL_CODE="10100834460"),
        ]))]

    def test_codes_merge_and_only_fill_blanks(self):
        from apps.crm.teamyar_import import run

        res = run(self._files(), commit=True)
        self.assertEqual(res["matched_by"], {"کد آرپا": 1, "کد دیدار": 1})
        self.assertEqual(res["skipped"], {"تامین‌کننده است، نه مشتری": 1})
        self.arpa_c.refresh_from_db()
        self.didar_c.refresh_from_db()
        self.assertEqual((self.arpa_c.mobile, self.arpa_c.province.name_fa), ("09128015754", "تهران"))
        self.assertEqual(self.didar_c.phone, "021-1")  # typed by hand, not overwritten
        # Two branches sharing a bank's national id stay two customers.
        self.assertEqual(Customer.objects.filter(name_fa__startswith="بانک ملی").count(), 2)

        again = run(self._files(), commit=True)
        self.assertTrue(again["nothing_new"])
        self.assertEqual(Customer.objects.filter(name_fa__startswith="بانک ملی").count(), 2)

    def test_checks_find_a_deal_on_the_wrong_customer(self):
        from datetime import date
        from apps.crm import checks

        now = timezone.now()
        deal = Deal.objects.create(code="ck-d", title="معامله", customer=self.arpa_c, opened_at=now)
        SalesInvoice.objects.create(code="ck-i", number="1", customer=self.didar_c, deal=deal,
                                    issued_at=date(2026, 1, 1), amount_rial=10)
        found = {c["key"]: c for c in checks.run()["checks"]}
        self.assertEqual(found["invoice_deal_customer"]["count"], 1)
        self.assertEqual(found["invoice_deal_customer"]["rows"][0]["id"], deal.pk)


class ActivityExportTests(APITestCase):
    """The activities export: every activity, and an activity-type filter that survives."""

    def setUp(self):
        now = timezone.now()
        self.ceo = _user("ae-ceo", "executive")
        c = Customer.objects.create(code="ae-c", name_fa="مشتری", first_contact_at=now)
        Activity.objects.create(kind="call_out", customer=c, at=now)
        Activity.objects.create(kind="meeting", customer=c, at=now)

    def _count(self, params):
        import io
        import openpyxl

        res = self.client.get("/api/crm/export/drill/", params)
        self.assertEqual(res.status_code, 200)
        ws = openpyxl.load_workbook(io.BytesIO(res.content)).worksheets[0]
        return sum(1 for r in ws.iter_rows(values_only=True) if r and r[0] in ("تماس پیگیری", "جلسه حضوری"))

    def test_activities_export_is_not_empty_and_keeps_its_kind(self):
        self.client.force_authenticate(self.ceo)
        self.assertEqual(self._count({"export_kind": "activities"}), 2)
        self.assertEqual(self._count({"export_kind": "activities", "kind": "call"}), 1)


class CustomerPageMergeTests(APITestCase):
    """«ادغام با مشتری دیگر» on the customer page, and the province from the deals list."""

    def setUp(self):
        from apps.sales.models import DimProvince

        now = timezone.now()
        self.boss = _user("cm-boss", "manager", "sales_team")
        self.rep = _user("cm-rep", "operator", "sales_team")
        self.prov = DimProvince.objects.create(code="cm-fars", name_fa="فارس")
        self.a = Customer.objects.create(code="cm-a", name_fa="فروشگاه رضا موسوی", mobile="09121111111",
                                         first_contact_at=now)
        self.b = Customer.objects.create(code="cm-b", name_fa="رضا موسوی", mobile="09121111111",
                                         address="شیراز", first_contact_at=now)
        self.deal = Deal.objects.create(code="cm-d", title="معامله ب", customer=self.b, opened_at=now)
        CustomerExternalRef.objects.create(source=ExternalSource.ARPA, external_id="503051", customer=self.b)

    def test_similar_suggests_by_phone_and_name(self):
        self.client.force_authenticate(self.boss)
        rows = self.client.get(f"/api/crm/customers/{self.a.pk}/similar/").data
        self.assertEqual(rows[0]["id"], self.b.pk)
        self.assertIn("تلفن یکسان", rows[0]["why"])

    def test_merge_moves_everything_and_is_recorded(self):
        self.client.force_authenticate(self.boss)
        res = self.client.post(f"/api/crm/customers/{self.a.pk}/merge/",
                               {"other": self.b.pk, "keep": "this"}, format="json")
        self.assertEqual(res.status_code, 200, res.data)
        self.deal.refresh_from_db()
        self.b.refresh_from_db()
        self.a.refresh_from_db()
        self.assertEqual(self.deal.customer_id, self.a.pk)
        self.assertEqual(self.b.merged_into_id, self.a.pk)
        self.assertEqual(self.a.address, "شیراز")  # the blank filled from the absorbed one
        self.assertTrue(self.a.external_refs.filter(external_id="503051").exists())
        self.assertTrue(CustomerMatchCandidate.objects.filter(state="accepted").exists())

    def test_a_rep_cannot_merge(self):
        from apps.sales.models import DimEmployee

        emp = DimEmployee.objects.create(code="cm-e", full_name_fa="کارشناس", user=self.rep)
        Customer.objects.filter(pk__in=[self.a.pk, self.b.pk]).update(owner=emp)
        self.client.force_authenticate(self.rep)
        res = self.client.post(f"/api/crm/customers/{self.a.pk}/merge/", {"other": self.b.pk}, format="json")
        self.assertEqual(res.status_code, 403)

    def test_deals_without_province_and_setting_it(self):
        self.client.force_authenticate(self.boss)
        params = {"status": "open", "date_basis": "opened", "no_province": "1"}
        self.assertEqual(self.client.get("/api/crm/deals/", params).data["count"], 1)
        row = self.client.get("/api/crm/deals/", params).data["results"][0]
        self.assertIsNone(row["province_id"])
        self.client.patch(f"/api/crm/customers/{self.b.pk}/", {"province": self.prov.pk}, format="json")
        self.assertEqual(self.client.get("/api/crm/deals/", params).data["count"], 0)


class SectionExportTests(APITestCase):
    """Every CRM section answers a real workbook."""

    def setUp(self):
        from datetime import date
        from apps.sales.models import DimProvince

        now = timezone.now()
        self.ceo = _user("se-ceo", "executive")
        self.admin = _user("se-admin", "admin")
        self.prov = DimProvince.objects.create(code="se-teh", name_fa="تهران")
        c = Customer.objects.create(code="se-c", name_fa="مشتری", province=self.prov, first_contact_at=now)
        Deal.objects.create(code="se-d", title="معامله", customer=c, opened_at=now)
        Task.objects.create(title="پیگیری", customer=c, due_at=now)
        SalesInvoice.objects.create(code="se-i", number="1", customer=c, issued_at=timezone.localdate(),
                                    amount_rial=100)
        SalesInvoice.objects.create(code="se-s", number="2", customer=c, issued_at=date(2026, 1, 1),
                                    amount_rial=50, review="suspect")

    def _sheets(self, url, params, user):
        import io
        import openpyxl

        self.client.force_authenticate(user)
        res = self.client.get(url, params)
        self.assertEqual(res.status_code, 200, getattr(res, "data", res.content[:200]))
        self.assertIn("spreadsheetml", res["Content-Type"])
        return openpyxl.load_workbook(io.BytesIO(res.content)).sheetnames

    def test_dashboard_geo_tasks(self):
        self.assertIn("شاخص‌ها", self._sheets("/api/crm/dashboard/export/", {}, self.ceo))
        self.assertIn("استان‌ها", self._sheets("/api/crm/geo/", {"export": "1"}, self.ceo))
        self.assertIn("مشتریان", self._sheets("/api/crm/geo/", {"export": "1", "province": self.prov.pk}, self.ceo))
        self.assertIn("کارها و یادآوری‌ها", self._sheets("/api/crm/export/drill/", {"export_kind": "tasks"}, self.ceo))

    def test_checks_and_suspect_are_the_admins(self):
        self.assertIn("خلاصه", self._sheets("/api/crm/checks/export/", {}, self.admin))
        self.assertIn("فروش سوری", self._sheets("/api/crm/suspect-invoices/", {"export": "1"}, self.admin))
        self.client.force_authenticate(self.ceo)
        self.assertEqual(self.client.get("/api/crm/checks/export/").status_code, 403)
