import json
import logging

from odoo import _, api, fields, models
from odoo.exceptions import AccessError, UserError

AUDIT_SCOPES = [
    ("order", "Pesanan"),
    ("stock", "Persediaan"),
    ("technical", "Teknis"),
]
MISSING_SOURCE_NAME = "(catatan tidak ditemukan)"

_logger = logging.getLogger(__name__)


class AuditEvent(models.Model):
    _inherit = "mtj.audit.event"

    res_model = fields.Char(index=True)
    res_id = fields.Integer(index=True)
    scope = fields.Selection(
        AUDIT_SCOPES,
        string="Lingkup",
        compute="_compute_scope",
        store=True,
        readonly=False,
        index=True,
    )
    res_name = fields.Char(
        string="Catatan Sumber", compute="_compute_res_name", store=True
    )
    old_values_text = fields.Text(
        string="Nilai Sebelumnya (JSON)", compute="_compute_values_text"
    )
    new_values_text = fields.Text(
        string="Nilai Terbaru (JSON)", compute="_compute_values_text"
    )

    @api.depends("res_model")
    def _compute_scope(self):
        valid = dict(AUDIT_SCOPES)
        for event in self:
            model = self.env.registry.get(event.res_model) if event.res_model else None
            scope = getattr(model, "_mtj_audit_scope", False)
            if not scope:
                _logger.warning(
                    "Model %s tidak mendeklarasikan _mtj_audit_scope; riwayatnya tidak tampil "
                    "untuk peran mana pun.", event.res_model,
                )
            elif scope not in valid:
                _logger.warning(
                    "Model %s mendeklarasikan _mtj_audit_scope tidak valid: %r.",
                    event.res_model, scope,
                )
                scope = False
            event.scope = scope

    @api.depends("res_model", "res_id")
    def _compute_res_name(self):
        for event in self:
            source = event._source_record(sudo=True)
            event.res_name = source.display_name if source else MISSING_SOURCE_NAME

    @api.depends("old_values", "new_values")
    def _compute_values_text(self):
        for event in self:
            event.old_values_text = self._format_values(event.old_values)
            event.new_values_text = self._format_values(event.new_values)

    @api.model
    def _format_values(self, values):
        return json.dumps(values or {}, indent=2, ensure_ascii=False, sort_keys=True)

    def _source_record(self, sudo=False):
        self.ensure_one()
        if not self.res_model or self.res_model not in self.env or not self.res_id:
            return None
        model = self.env[self.res_model]
        if sudo:
            model = model.sudo()
        return model.browse(self.res_id).exists() or None

    def _raise_immutable(self):
        message = _("Riwayat perubahan tidak dapat diubah atau dihapus.")
        if self.env.su:
            raise UserError(message)
        raise AccessError(message)

    def write(self, values):
        self._raise_immutable()

    def unlink(self):
        self._raise_immutable()

    def action_open_source(self):
        self.ensure_one()
        self.check_access_rights("read")
        self.check_access_rule("read")
        source = self._source_record()
        if not source:
            raise UserError(_("Catatan sumber tidak ditemukan."))
        try:
            source.check_access_rights("read")
            source.check_access_rule("read")
        except AccessError as error:
            raise AccessError(
                _("Anda tidak memiliki akses untuk membuka catatan sumber riwayat ini.")
            ) from error
        return {
            "type": "ir.actions.act_window",
            "name": source.display_name,
            "res_model": source._name,
            "res_id": source.id,
            "view_mode": "form",
            "target": "current",
        }


class AccountAssignment(models.Model):
    _inherit = "mtj.account.assignment"
    _mtj_audit_scope = "technical"


class Product(models.Model):
    _inherit = "mtj.product"
    _mtj_audit_scope = "technical"


class UomMapping(models.Model):
    _inherit = "mtj.uom.mapping"
    _mtj_audit_scope = "technical"
