import secrets

from odoo.exceptions import AccessError
from odoo.tests import HttpCase, TransactionCase, tagged

REPORT = "mtj_prototype.report_mtj_order_summary"


class TestOrderSummary(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        ref = cls.env.ref
        cls.recorder = ref("mtj_prototype.account_order_recorder").user_id
        cls.order_reviewer = ref("mtj_prototype.account_reviewer_order").user_id
        cls.stock_reviewer = ref("mtj_prototype.account_reviewer_stock").user_id
        cls.stock_operator = ref("mtj_prototype.account_stock_operator").user_id
        cls.technical_admin = ref("mtj_prototype.account_technical_admin").user_id
        cls.order_001 = ref("mtj_prototype.order_seed_uji_001")
        cls.order_003 = ref("mtj_prototype.order_seed_uji_003")

    def _render(self, user, order):
        html, report_type = self.env["ir.actions.report"].with_user(user)._render_qweb_html(REPORT, order.ids)
        self.assertEqual(report_type, "html")
        return html.decode("utf-8")

    def test_recorder_renders_order_001(self):
        html = self._render(self.recorder, self.order_001)
        self.assertIn("SIMULASI", html)
        self.assertIn("Data uji, bukan dokumen transaksi resmi", html)
        self.assertIn("ORD-UJI-001", html)
        self.assertEqual(html.count('class="mtj-summary-line"'), 3)
        for sku in ("WB-01", "BK-01", "ZP-01"):
            self.assertIn(sku, html)
        self.assertIn("Rp230.000", html)
        self.assertIn("Rp10.000", html)
        self.assertIn("Rp240.000", html)
        self.assertIn("Pelanggan Uji 001", html)
        self.assertIn("WA-UJI-001", html)
        self.assertIn("WIB", html)
        # label selection, bukan key teknis
        self.assertIn("Aktif", html)
        self.assertIn("Belum diverifikasi", html)
        self.assertIn("Menunggu", html)
        self.assertNotIn(">unverified<", html)

    def test_order_reviewer_renders(self):
        html = self._render(self.order_reviewer, self.order_001)
        self.assertIn("ORD-UJI-001", html)
        self.assertIn("Rp240.000", html)

    def test_button_returns_report_action(self):
        action = self.order_001.with_user(self.recorder).action_print_summary()
        self.assertEqual(action["type"], "ir.actions.report")
        self.assertEqual(action["report_name"], REPORT)

    def test_recorder_out_of_scope_denied(self):
        with self.assertRaises(AccessError):
            self._render(self.recorder, self.order_003)
        with self.assertRaises(AccessError):
            self.order_003.with_user(self.recorder).action_print_summary()

    def test_other_roles_denied(self):
        for user in (self.stock_operator, self.stock_reviewer, self.technical_admin):
            with self.subTest(user=user.login):
                with self.assertRaises(AccessError):
                    self._render(user, self.order_001)
                with self.assertRaises(AccessError):
                    self.order_001.with_user(user).action_print_summary()

    def test_print_menu_binding_limited_to_order_groups(self):
        report = self.env.ref("mtj_prototype.action_report_mtj_order_summary")
        self.assertEqual(
            set(report.groups_id.ids),
            {self.env.ref("mtj_prototype.group_mtj_order_recorder").id,
             self.env.ref("mtj_prototype.group_mtj_reviewer_order").id},
        )


@tagged("post_install", "-at_install")
class TestOrderSummaryUrl(HttpCase):

    def _login(self, account_xmlid):
        admin = self.env.ref("mtj_prototype.account_technical_admin").user_id
        account = self.env.ref(account_xmlid)
        password = secrets.token_urlsafe(16)
        self.env["mtj.account.password"].with_user(admin).create({
            "assignment_id": account.id, "password": password,
        })
        self.authenticate(account.login, password)

    def test_direct_url_respects_scope(self):
        order_001 = self.env.ref("mtj_prototype.order_seed_uji_001")
        order_003 = self.env.ref("mtj_prototype.order_seed_uji_003")

        self._login("mtj_prototype.account_order_recorder")
        allowed = self.url_open(f"/report/html/{REPORT}/{order_001.id}")
        self.assertEqual(allowed.status_code, 200)
        self.assertIn("ORD-UJI-001", allowed.text)
        denied = self.url_open(f"/report/html/{REPORT}/{order_003.id}")
        self.assertNotIn("ORD-UJI-003", denied.text)
        self.assertNotEqual(denied.status_code, 200)

        self._login("mtj_prototype.account_stock_operator")
        denied = self.url_open(f"/report/html/{REPORT}/{order_001.id}")
        self.assertNotIn("Pelanggan Uji 001", denied.text)
        self.assertNotEqual(denied.status_code, 200)

    def test_pdf_rendering_is_real_pdf(self):
        recorder = self.env.ref("mtj_prototype.account_order_recorder").user_id
        order_001 = self.env.ref("mtj_prototype.order_seed_uji_001")
        order_003 = self.env.ref("mtj_prototype.order_seed_uji_003")
        Report = self.env["ir.actions.report"].with_user(recorder).with_context(force_report_rendering=True)

        pdf, report_type = Report._render_qweb_pdf(REPORT, order_001.ids)
        self.assertEqual(report_type, "pdf")
        self.assertTrue(pdf.startswith(b"%PDF-"))

        with self.assertRaises(AccessError):
            Report._render_qweb_pdf(REPORT, order_003.ids)
