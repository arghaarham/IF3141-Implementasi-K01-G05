import base64

from odoo.tests import HttpCase, TransactionCase, tagged
from odoo.tools import file_open, image_process

COMPANY_NAME = "Toko Maju Jaya"
LOGO_PATH = "mtj_prototype/static/description/icon.png"
REPORT = "mtj_prototype.report_mtj_order_summary"


def _expected_logo_b64():
    with file_open(LOGO_PATH, "rb") as logo:
        return base64.b64encode(image_process(logo.read(), size=(1920, 1920), verify_resolution=True))


class TestCompanyBranding(TransactionCase):

    def test_main_company_name_and_logo(self):
        company = self.env.ref("base.main_company")
        self.assertEqual(company.name, COMPANY_NAME)
        self.assertEqual(company.partner_id.name, COMPANY_NAME)
        self.assertEqual(company.logo, _expected_logo_b64())
        self.assertFalse(company.uses_default_logo)
        self.assertTrue(company.logo_web)

    def test_summary_report_shows_company(self):
        recorder = self.env.ref("mtj_prototype.account_order_recorder").user_id
        self.assertEqual(recorder.company_id, self.env.ref("base.main_company"))
        order = self.env.ref("mtj_prototype.order_seed_uji_001")
        html, _ = self.env["ir.actions.report"].with_user(recorder)._render_qweb_html(REPORT, order.ids)
        html = html.decode("utf-8")
        self.assertIn(COMPANY_NAME, html)
        self.assertIn("data:image/png;base64,%s" % order.env.ref("base.main_company").logo[:200].decode(), html)


@tagged("post_install", "-at_install")
class TestCompanyBrandingLogin(HttpCase):

    def test_login_page_shows_company(self):
        response = self.url_open("/web/login")
        self.assertEqual(response.status_code, 200)
        self.assertIn('class="mtj-login-company h5 mt-3 mb-0">%s<' % COMPANY_NAME, response.text)
        self.assertIn("/web/binary/company_logo", response.text)

        logo = self.url_open("/web/binary/company_logo")
        self.assertEqual(logo.status_code, 200)
        self.assertEqual(logo.headers["Content-Type"], "image/png")
        company = self.env.ref("base.main_company")
        self.assertEqual(logo.content, base64.b64decode(company.logo_web))
