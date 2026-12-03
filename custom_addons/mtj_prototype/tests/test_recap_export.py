import base64
import csv
import io
import secrets

from odoo.exceptions import AccessError
from odoo.tests import HttpCase, TransactionCase, tagged

from odoo.addons.mtj_prototype.models.recap_export import ORDER_COLUMNS, STOCK_COLUMNS


def _parse_csv(raw):
    rows = list(csv.reader(io.StringIO(raw.decode("utf-8-sig"))))
    blank = rows.index([])
    return rows[:blank], rows[blank + 1], rows[blank + 2:]


class RecapMixin:

    @classmethod
    def _users(cls):
        ref = cls.env.ref
        cls.recorder = ref("mtj_prototype.account_order_recorder").user_id
        cls.payment_reviewer = ref("mtj_prototype.account_payment_reviewer").user_id
        cls.fulfillment = ref("mtj_prototype.account_fulfillment").user_id
        cls.stock_operator = ref("mtj_prototype.account_stock_operator").user_id
        cls.order_reviewer = ref("mtj_prototype.account_reviewer_order").user_id
        cls.stock_reviewer = ref("mtj_prototype.account_reviewer_stock").user_id
        cls.technical_admin = ref("mtj_prototype.account_technical_admin").user_id
        cls.stock_session = ref("mtj_prototype.stock_session_uji_001")

    def _wizard(self, user, **values):
        return self.env["mtj.recap.wizard"].with_user(user).create(values)

    def _export(self, wizard):
        action = wizard.action_download_csv()
        self.assertEqual(action["type"], "ir.actions.act_url")
        attachment_id = int(action["url"].split("/web/content/")[1].split("?")[0])
        self.assertTrue(action["url"].endswith("?download=true"))
        attachment = self.env["ir.attachment"].with_user(wizard.env.user).browse(attachment_id)
        return attachment, base64.b64decode(attachment.datas)


class TestRecapExport(RecapMixin, TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls._users()

    def test_recorder_active_order_recap_matches_csv(self):
        wizard = self._wizard(self.recorder, recap_type="order", order_state="active")
        action = wizard.action_show_recap()
        self.assertEqual(action["res_model"], "mtj.order")
        self.assertEqual(action["domain"], wizard._recap_domain())
        screen = self.env["mtj.order"].with_user(self.recorder).search(action["domain"])
        numbers = screen.mapped("number")
        self.assertIn("ORD-UJI-001", numbers)
        self.assertNotIn("ORD-UJI-003", numbers)
        self.assertTrue(all(order.order_state == "active" for order in screen))

        attachment, raw = self._export(wizard)
        self.assertTrue(raw.startswith(b"\xef\xbb\xbf"), "CSV harus memakai BOM UTF-8")
        preamble, header, rows = _parse_csv(raw)
        self.assertEqual(len(rows), len(screen))
        self.assertEqual([row[0] for row in rows], numbers)
        self.assertEqual(header, ORDER_COLUMNS)
        row_001 = rows[numbers.index("ORD-UJI-001")]
        self.assertEqual(row_001[5], "3")
        self.assertEqual(row_001[7], "240000")
        self.assertEqual(row_001[8], "Aktif")
        self.assertEqual(attachment.create_uid, self.recorder)
        self.assertFalse(attachment.public)
        self.assertFalse(attachment.res_model)

    def test_csv_preamble(self):
        wizard = self._wizard(self.recorder, recap_type="order", order_state="active")
        _attachment, raw = self._export(wizard)
        preamble, header, _rows = _parse_csv(raw)
        flat = " ".join(" ".join(row) for row in preamble)
        self.assertIn("SIMULASI", preamble[0][0])
        self.assertEqual(preamble[1][0], "Waktu ekspor")
        self.assertTrue(preamble[1][1].endswith("WIB"))
        self.assertIn(self.recorder.name, flat)
        self.assertIn("Status Pesanan: Aktif", flat)
        self.assertEqual(header, ORDER_COLUMNS)

    def test_stock_reviewer_session_recap(self):
        wizard = self._wizard(self.stock_reviewer, recap_type="stock", session_id=self.stock_session.id)
        action = wizard.action_show_recap()
        self.assertEqual(action["res_model"], "mtj.stock.result")
        screen = self.env["mtj.stock.result"].with_user(self.stock_reviewer).search(action["domain"])
        self.assertTrue(screen)

        _attachment, raw = self._export(wizard)
        preamble, header, rows = _parse_csv(raw)
        self.assertEqual(header, STOCK_COLUMNS)
        self.assertEqual(len(rows), len(screen))
        self.assertTrue(all(row[0] == "SES-UJI-001" for row in rows))
        self.assertIn("Sesi: SES-UJI-001", " ".join(" ".join(row) for row in preamble))
        by_sku = {row[4]: row for row in rows}
        self.assertEqual(by_sku["WB-01"][9], "+2")
        self.assertEqual(by_sku["WB-01"][10], "Berselisih")
        self.assertEqual(by_sku["WB-01"][1], "Ketoko sintetis")
        self.assertEqual(by_sku["WB-01"][2], "Marketplace sintetis")
        self.assertIn("08/11/2026 10:00 WIB", by_sku["WB-01"][3])
        exceptions = [row for row in rows if row[10] == "Pengecualian"]
        self.assertTrue(exceptions, "SES-UJI-001 harus memuat baris Pengecualian")
        for row in exceptions:
            self.assertEqual(row[9], "", "Selisih untuk Pengecualian harus kosong")
            self.assertTrue(row[11])

    def test_stock_category_filter(self):
        wizard = self._wizard(self.stock_reviewer, recap_type="stock",
                              session_id=self.stock_session.id, category="exception")
        _attachment, raw = self._export(wizard)
        _preamble, _header, rows = _parse_csv(raw)
        self.assertTrue(rows)
        self.assertTrue(all(row[10] == "Pengecualian" for row in rows))

    def _assert_denied(self, user, recap_type):
        wizard = self.env["mtj.recap.wizard"].sudo().create({"recap_type": recap_type}).with_user(user)
        with self.assertRaises(AccessError):
            wizard.action_show_recap()
        with self.assertRaises(AccessError):
            wizard.action_download_csv()

    def test_denials(self):
        self._assert_denied(self.recorder, "stock")
        self._assert_denied(self.stock_reviewer, "order")
        for user in (self.payment_reviewer, self.fulfillment, self.stock_operator, self.technical_admin):
            for recap_type in ("order", "stock"):
                with self.subTest(user=user.login, recap_type=recap_type):
                    self._assert_denied(user, recap_type)

    def test_order_reviewer_allowed(self):
        wizard = self._wizard(self.order_reviewer, recap_type="order")
        screen = self.env["mtj.order"].with_user(self.order_reviewer).search(wizard.action_show_recap()["domain"])
        _attachment, raw = self._export(wizard)
        _preamble, _header, rows = _parse_csv(raw)
        self.assertEqual([row[0] for row in rows], screen.mapped("number"))

    def test_attachment_private_to_exporter(self):
        wizard = self._wizard(self.recorder, recap_type="order")
        attachment, _raw = self._export(wizard)
        for other in (self.order_reviewer, self.stock_reviewer, self.technical_admin,
                      self.env.ref("mtj_prototype.account_order_recorder_other").user_id):
            with self.subTest(user=other.login):
                Attachment = self.env["ir.attachment"].with_user(other)
                self.assertFalse(Attachment.search([("id", "=", attachment.id)]))
                with self.assertRaises(AccessError):
                    Attachment.browse(attachment.id).read(["datas"])


@tagged("post_install", "-at_install")
class TestRecapDownloadUrl(RecapMixin, HttpCase):

    def _login(self, account_xmlid):
        admin = self.env.ref("mtj_prototype.account_technical_admin").user_id
        account = self.env.ref(account_xmlid)
        password = secrets.token_urlsafe(16)
        self.env["mtj.account.password"].with_user(admin).create({
            "assignment_id": account.id, "password": password,
        })
        self.authenticate(account.login, password)

    def test_download_only_by_exporter(self):
        self._users()
        wizard = self._wizard(self.recorder, recap_type="order", order_state="active")
        url = wizard.action_download_csv()["url"]

        self._login("mtj_prototype.account_order_recorder")
        own = self.url_open(url)
        self.assertEqual(own.status_code, 200)
        self.assertIn("SIMULASI", own.content.decode("utf-8-sig"))

        self._login("mtj_prototype.account_reviewer_order")
        other = self.url_open(url)
        self.assertNotEqual(other.status_code, 200)
        self.assertNotIn(b"SIMULASI", other.content)
