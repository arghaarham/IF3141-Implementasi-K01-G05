from odoo import _, api, fields, models
from odoo.exceptions import AccessError, ValidationError

from .order_operations import REQUESTS


class OrderOperationWizard(models.TransientModel):
    _name = "mtj.order.operation.wizard"
    _description = "Tindakan Pesanan"

    order_id = fields.Many2one(
        "mtj.order", string="Pesanan", required=True, ondelete="cascade"
    )
    operation = fields.Selection(
        selection="_operation_choices",
        string="Tindakan",
        required=True,
        default=lambda self: (self._operation_choices() or [(False, "")])[0][0],
    )
    invoice_version = fields.Integer(string="Versi Tagihan yang Dibuka", readonly=True)
    total = fields.Float(related="order_id.total", string="Tagihan (Rp)")
    reference = fields.Char(string="Rujukan Bukti / Penyerahan")
    amount = fields.Float(string="Nominal Diperiksa (Rp)", digits=(16, 2))
    result = fields.Selection(
        [("match", "Sesuai"), ("review", "Perlu pemeriksaan")],
        string="Hasil Pemeriksaan",
        default="match",
    )
    reason = fields.Text(string="Alasan / Catatan")
    request_type = fields.Selection(
        selection="_request_type_choices",
        string="Jenis Usulan",
        default=lambda self: (self._request_type_choices() or [("delay", "")])[0][0],
    )
    request_id = fields.Many2one(
        "mtj.order.operation",
        string="Usulan yang Ditinjau",
        domain="[('order_id', '=', order_id), ('kind', '=', 'request'), ('decision_ids', '=', False)]",
    )
    decision = fields.Selection(
        [("approve", "Setujui"), ("reject", "Tolak")],
        string="Keputusan",
        default="approve",
    )
    follow_up = fields.Text(string="Tindak Lanjut Pembayaran")

    @api.model
    def _context_order(self):
        order_id = self.env.context.get("default_order_id")
        if not order_id:
            return self.env["mtj.order"]
        order = self.env["mtj.order"].browse(order_id).exists()
        try:
            order.check_access_rights("read")
            order.check_access_rule("read")
        except AccessError:
            return self.env["mtj.order"]
        return order

    @api.model
    def _operation_choices(self):
        # Disaring menurut peran, dan bila pesanan diketahui juga menurut status/tahap/usulan.
        return self._context_order()._mtj_operation_choices()

    @api.model
    def _request_type_choices(self):
        allowed = self._context_order()._mtj_allowed_request_types()
        return [(key, label) for key, label in REQUESTS if key in allowed]

    @api.model
    def default_get(self, field_names):
        values = super().default_get(field_names)
        if values.get("order_id"):
            order = self.env["mtj.order"].browse(values["order_id"])
            order.check_access_rights("read")
            order.check_access_rule("read")
            values["invoice_version"] = order.invoice_version
        return values

    @api.onchange("order_id")
    def _onchange_order(self):
        self.invoice_version = self.order_id.invoice_version
        self.request_id = False

    def action_confirm(self):
        self.ensure_one()
        self.check_access_rights("read")
        self.check_access_rule("read")
        order = self.order_id
        if self.operation in ("reference", "payment"):
            order._record_payment(
                reference=self.reference,
                amount=self.amount,
                result=self.result,
                version=self.invoice_version,
                reason=self.reason,
                reference_only=self.operation == "reference",
            )
        elif self.operation == "handover":
            order._advance("ready", "handed_over", self.reference)
        elif self.operation == "request":
            order._request_exception(self.request_type, self.reason)
        elif self.operation == "decision":
            if not self.request_id or self.decision not in ("approve", "reject"):
                raise ValidationError(_("Pilih usulan dan keputusan yang sah."))
            order._decide_exception(
                request=self.request_id,
                approve=self.decision == "approve",
                reason=self.reason,
                follow_up=self.follow_up,
            )
        else:
            raise ValidationError(_("Pilih tindakan yang sah."))
        return {"type": "ir.actions.act_window_close"}


class OrderInvoiceApprovalWizard(models.TransientModel):
    _name = "mtj.order.invoice.approval.wizard"
    _description = "Persetujuan Perubahan Tagihan"

    order_id = fields.Many2one(
        "mtj.order", string="Pesanan", required=True, readonly=True, ondelete="cascade"
    )
    invoice_version = fields.Integer(related="order_id.invoice_version", string="Versi Tagihan")
    fulfillment_stage = fields.Selection(related="order_id.fulfillment_stage")
    note = fields.Text(string="Catatan Koordinator", required=True)

    def action_confirm(self):
        self.ensure_one()
        self.order_id.action_approve_invoice_change(self.note or "")
        return {"type": "ir.actions.act_window_close"}
