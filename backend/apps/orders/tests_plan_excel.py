"""The factory's Excel plan, read into the system."""
import io

import openpyxl
from django.core.files.uploadedfile import SimpleUploadedFile

from apps.orders import tests_plan
from apps.orders.models import JobOutput, ProductionJob, ProductionRun

URL = "/api/orders/plan/"
NAME = "برنامه 1405.xlsx"
HEAD = ["ردیف", "شماره سفارش", "شرح سفارش", "وضعیت"]


def book(days, sheet="آذر"):
    """days: [(weekday, day, [(block, number, text, state), …]), …]. Blocks 0-1
    are lines 1-2 by day, 2-3 the same lines by night."""
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = sheet
    ws["C1"], ws["K1"] = "روز", "شب"
    for i, line in enumerate((1, 2, 1, 2)):
        ws.cell(2, 3 + i * 4, line)
        for k, h in enumerate(HEAD):
            ws.cell(4, 3 + i * 4 + k, h)
    row = 6
    for weekday, day, cells in days:
        ws.cell(row, 1, weekday), ws.cell(row, 2, day)
        used = {}
        for block, number, text, state in cells:
            r = row + used.get(block, 0)
            used[block] = used.get(block, 0) + 1
            for k, v in enumerate((used[block], number, text, state)):
                ws.cell(r, 3 + block * 4 + k, v)
        row += 5
    out = io.BytesIO()
    wb.save(out)
    return out.getvalue()


SUNDAY = ("یکشنبه", 1, [(0, 10832, "79-35 31920 عدد", "OK"), (3, 10776, "55-20 10000 عدد", "OK")])
MONDAY = ("دوشنبه", 2, [
    (0, 10832, "79-35 31920 عدد", "OK"), (1, 10776, "55-20 10000 عدد", None),
    (0, "47 گرم", "79-36 8575 عدد", None), (2, None, "خالی", None), (3, "-", "-", "-"),
])


class ExcelTests(tests_plan.PlanTestCase):
    def setUp(self):
        super().setUp()
        self.m1.code, self.m2.code = "cut-1", "cut-2"
        self.m1.save(), self.m2.save()

    def send(self, who, data, save=True, code=200, name=NAME):
        self.as_(who)
        body = {"file": SimpleUploadedFile(name, data)}
        if save:
            body["save"] = "1"
        r = self.client.post(URL + "excel/", body, format="multipart")
        self.assertEqual(r.status_code, code, r.data)
        return r.data

    def test_cells_become_jobs_and_runs(self):
        before = self.send(self.factory, book([SUNDAY, MONDAY]), save=False)
        self.assertFalse(ProductionJob.objects.exists())
        after = self.send(self.factory, book([SUNDAY, MONDAY]))
        self.assertEqual({**before, "saved": True}, after)
        self.assertEqual((after["cells"], after["jobs"], after["runs"]), (6, 4, 6))

        done = ProductionJob.objects.get(plan_no="10832")
        self.assertEqual((done.title, done.qty, done.status), ("79×35", 31920, "done"))
        self.assertEqual([(str(r.date), r.machine_id, r.shift) for r in done.runs.all()],
                         [("2026-11-22", self.m1.id, "day"), ("2026-11-23", self.m1.id, "day")])
        # OK on an earlier day only: still going.
        half = ProductionJob.objects.get(plan_no="10776")
        self.assertEqual((half.status, half.runs.first().shift), ("running", "night"))
        self.assertEqual(ProductionJob.objects.get(title="79×36 · 47 گرم").plan_no, "")
        self.assertEqual(ProductionJob.objects.get(title="خالی").qty, 0)
        self.assertFalse(JobOutput.objects.exists())

    def test_reading_again_adds_only_what_is_new(self):
        self.send(self.factory, book([SUNDAY]))
        job = ProductionJob.objects.get(plan_no="10776")
        more = self.send(self.factory, book([SUNDAY, MONDAY]))
        self.assertEqual((more["jobs"], more["runs"], more["updated"]), (2, 4, 1))
        job.refresh_from_db()
        self.assertEqual(job.status, "running")
        again = self.send(self.factory, book([SUNDAY, MONDAY]))
        self.assertEqual((again["jobs"], again["runs"], again["updated"]), (0, 0, 0))
        self.assertEqual(ProductionRun.objects.count(), 6)

    def test_a_moved_run_does_not_come_back(self):
        self.send(self.factory, book([MONDAY]))
        run = ProductionJob.objects.get(plan_no="10776").runs.get()
        r = self.client.patch(f"{URL}runs/{run.id}/", {"date": "2026-11-25"}, format="json")
        self.assertEqual(r.status_code, 200, r.data)
        self.assertEqual(self.send(self.factory, book([MONDAY]))["runs"], 0)

    def test_what_was_recorded_here_is_not_overruled(self):
        self.send(self.factory, book([MONDAY]))
        job = ProductionJob.objects.get(plan_no="10776")
        self.client.post(f"{URL}runs/{job.runs.get().id}/output/", {"qty": 400}, format="json")
        self.send(self.factory, book([("دوشنبه", 2, [(1, 10776, "55-20 10000 عدد", "OK")])]))
        job.refresh_from_db()
        self.assertEqual(job.status, "running")

    def test_ok_without_a_figure_is_not_a_shortfall(self):
        self.send(self.factory, book([SUNDAY]))
        self.as_(self.factory)
        grid = self.client.get(URL + "runs/").data
        job = next(j for j in grid["jobs"].values() if j["plan_no"] == "10832")
        self.assertEqual((job["produced"], job["remaining"], job["unmeasured"]), (0, 0, True))
        kpi = self.client.get(URL + "dashboard/", {"from": "2026-11-20", "to": "2026-11-30"}).data["kpi"]
        self.assertEqual((kpi["done"], kpi["planned"], kpi["fulfilment_pct"]), (2, 0, None))

    def test_an_old_open_job_can_be_closed_without_a_figure(self):
        self.send(self.factory, book([MONDAY]))
        job = ProductionJob.objects.get(plan_no="10776")
        url = f"{URL}jobs/{job.id}/finish/"
        self.assertEqual(self.client.post(url, {}, format="json").status_code, 409)
        self.assertEqual(self.client.post(url, {"confirm": True, "note": "در اکسل مانده بود"}, format="json").status_code, 200)

    def test_refusals(self):
        self.send(self.support, book([SUNDAY]), code=403)
        self.send(self.factory, b"not a workbook", code=400)
        self.send(self.factory, book([("شنبه", 1, [])]), code=400)
        self.send(self.factory, book([SUNDAY]), name="1404.xlsx", code=400)
        self.assertFalse(ProductionJob.objects.exists())
