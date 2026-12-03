from odoo import api, models


class ResCompany(models.Model):
    _inherit = "res.company"

    @api.model
    def _mtj_apply_branding(self, name, logo):
        self.env.ref("base.main_company").write({"name": name, "logo": logo})
