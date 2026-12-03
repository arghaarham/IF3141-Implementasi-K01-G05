"""Pesanan dummy untuk pengujian lokal."""

from odoo import fields, models


class OrderDummy(models.Model):
    _name = "mtj.order"
    _description = "Pesanan Uji (Placeholder Fatih)"

    name = fields.Char(string="Nomor Pesanan", required=True)
    customer_name = fields.Char(string="Pelanggan Uji")
    recorder_id = fields.Many2one("res.users", string="Pencatat", ondelete="restrict")
    payment_reviewer_id = fields.Many2one(
        "res.users", string="Pemeriksa", ondelete="restrict"
    )
    fulfillment_user_id = fields.Many2one(
        "res.users", string="Petugas Pemenuhan", ondelete="restrict"
    )
    coordinator_id = fields.Many2one(
        "res.users", string="Peninjau Pesanan", ondelete="restrict"
    )
    bill_total = fields.Float(
        string="Total Tagihan (Rp)", digits=(16, 2), required=True
    )
    bill_version = fields.Integer(string="Versi Tagihan", default=1, required=True)
    order_state = fields.Selection(
        [
            ("draft", "Draf"),
            ("active", "Aktif"),
            ("delayed", "Tertunda"),
            ("cancelled", "Batal"),
            ("done", "Selesai"),
        ],
        string="Status Pesanan",
        default="draft",
        required=True,
    )

    def _dummy_change_bill(self, total, version, coordinator_note=""):
        self.ensure_one()
        before = self._before_bill_change(coordinator_note)
        self.sudo().write({"bill_total": total, "bill_version": version})
        self._after_bill_change(before, coordinator_note)
