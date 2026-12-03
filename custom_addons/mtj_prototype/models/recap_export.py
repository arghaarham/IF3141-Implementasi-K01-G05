import base64
import csv
import io
from datetime import datetime, time, timedelta

import pytz

from odoo import _, api, fields, models
from odoo.exceptions import AccessError, ValidationError

from .order_summary_report import REPORT_TZ, selection_label

RECORDER_GROUP = "mtj_prototype.group_mtj_order_recorder"
ORDER_REVIEWER_GROUP = "mtj_prototype.group_mtj_reviewer_order"
STOCK_REVIEWER_GROUP = "mtj_prototype.group_mtj_reviewer_stock"
RECAP_GROUPS = {
    "order": (RECORDER_GROUP, ORDER_REVIEWER_GROUP),
    "stock": (STOCK_REVIEWER_GROUP,),
}
RECAP_MODELS = {"order": "mtj.order", "stock": "mtj.stock.result"}
SIMULATION_LABEL = "SIMULASI - data uji Toko Maju Jaya"

ORDER_COLUMNS = [
    "Nomor Pesanan", "Tanggal Dicatat", "Pelanggan Uji", "Rujukan WhatsApp", "Pencatat",
    "Jumlah Baris", "Ongkir (Rp)", "Total (Rp)", "Status Pesanan", "Status Pembayaran",
    "Tahap Pemenuhan",
]
STOCK_COLUMNS = [
    "Rujukan Sesi", "Sumber A", "Sumber B", "Waktu Acuan", "SKU", "Produk", "Satuan Acuan",
    "Jumlah A", "Jumlah B", "Selisih", "Kategori", "Alasan", "Status Temuan",
]


def _selection_of(model_name, field_name):
    return lambda self: self.env[model_name]._fields[field_name].selection


def _number(value):
    value = float(value or 0)
    return str(int(value)) if value == int(value) else f"{value:g}"


class RecapWizard(models.TransientModel):
    _name = "mtj.recap.wizard"
    _description = "Rekap dan Ekspor Data Uji"

    recap_type = fields.Selection(
        [("order", "Rekap Pesanan"), ("stock", "Rekap Persediaan")],
        string="Jenis Rekap", required=True, default="order",
    )
    # Filter pesanan
    date_from = fields.Date(string="Dicatat Sejak")
    date_to = fields.Date(string="Dicatat Sampai")
    order_state = fields.Selection(_selection_of("mtj.order", "order_state"), string="Status Pesanan")
    payment_state = fields.Selection(_selection_of("mtj.order", "payment_state"), string="Status Pembayaran")
    fulfillment_stage = fields.Selection(_selection_of("mtj.order", "fulfillment_stage"), string="Tahap Pemenuhan")
    recorder_id = fields.Many2one(
        "res.users", string="Pencatat",
        domain=lambda self: [("groups_id", "in", self.env.ref(RECORDER_GROUP).ids)],
    )
    # Filter persediaan
    session_id = fields.Many2one("mtj.stock.session", string="Sesi Rekonsiliasi")
    category = fields.Selection(_selection_of("mtj.stock.result", "category"), string="Kategori")
    followup_state = fields.Selection(_selection_of("mtj.stock.followup", "state"), string="Status Temuan")

    @api.constrains("date_from", "date_to")
    def _check_dates(self):
        for wizard in self:
            if wizard.date_from and wizard.date_to and wizard.date_from > wizard.date_to:
                raise ValidationError(_("Tanggal awal tidak boleh setelah tanggal akhir."))

    # Akses dan domain bersama
    def _check_recap_access(self):
        self.ensure_one()
        groups = RECAP_GROUPS[self.recap_type]
        if not any(self.env.user.has_group(group) for group in groups):
            if self.recap_type == "order":
                raise AccessError(_(
                    "Rekap pesanan hanya tersedia untuk Pencatat Pesanan serta "
                    "Koordinator/Peninjau lingkup Pesanan."
                ))
            raise AccessError(_("Rekap persediaan hanya tersedia untuk Koordinator/Peninjau lingkup Persediaan."))

    @staticmethod
    def _local_day_start_utc(day):
        local = pytz.timezone(REPORT_TZ).localize(datetime.combine(day, time.min))
        return local.astimezone(pytz.utc).replace(tzinfo=None)

    def _recap_domain(self):
        self.ensure_one()
        domain = []
        if self.recap_type == "order":
            if self.date_from:
                domain.append(("create_date", ">=", self._local_day_start_utc(self.date_from)))
            if self.date_to:
                domain.append(("create_date", "<", self._local_day_start_utc(self.date_to + timedelta(days=1))))
            if self.order_state:
                domain.append(("order_state", "=", self.order_state))
            if self.payment_state:
                domain.append(("payment_state", "=", self.payment_state))
            if self.fulfillment_stage:
                domain.append(("fulfillment_stage", "=", self.fulfillment_stage))
            if self.recorder_id:
                domain.append(("recorder_id", "=", self.recorder_id.id))
        else:
            if self.session_id:
                domain.append(("session_id", "=", self.session_id.id))
            if self.category:
                domain.append(("category", "=", self.category))
            if self.followup_state:
                domain.append(("followup_ids.state", "=", self.followup_state))
        return domain

    def _recap_records(self):
        self.ensure_one()
        self._check_recap_access()
        model = self.env[RECAP_MODELS[self.recap_type]].with_user(self.env.user)
        return model.search(self._recap_domain())

    # Tombol
    def action_show_recap(self):
        self.ensure_one()
        self._check_recap_access()
        if self.recap_type == "order":
            views = [(self.env.ref("mtj_prototype.view_mtj_order_tree_recorder").id, "tree"),
                     (self.env.ref("mtj_prototype.view_mtj_order_form").id, "form")]
            name = _("Rekap Pesanan")
        else:
            views = [(self.env.ref("mtj_prototype.view_mtj_stock_result_tree").id, "tree"),
                     (self.env.ref("mtj_prototype.view_mtj_stock_result_form").id, "form")]
            name = _("Rekap Persediaan")
        return {
            "type": "ir.actions.act_window",
            "name": name,
            "res_model": RECAP_MODELS[self.recap_type],
            "views": views,
            "view_mode": "tree,form",
            "domain": self._recap_domain(),
            "context": {"create": False},
            "target": "current",
        }

    def action_download_csv(self):
        self.ensure_one()
        records = self._recap_records()
        content = self._build_csv(records)
        stamp = datetime.now(pytz.timezone(REPORT_TZ)).strftime("%Y%m%d_%H%M%S")
        prefix = "rekap_pesanan" if self.recap_type == "order" else "rekap_persediaan"
        # Lampiran tanpa res_model/res_id dan public=False: hanya pembuatnya (dan admin sistem)
        # yang lolos ir.attachment.check. Dibuat sebagai pengguna saat ini agar create_uid tepat.
        attachment = self.env["ir.attachment"].with_user(self.env.user).create({
            "name": f"{prefix}_{stamp}.csv",
            "type": "binary",
            "datas": base64.b64encode(content),
            "mimetype": "text/csv",
            "public": False,
        })
        return {
            "type": "ir.actions.act_url",
            "url": f"/web/content/{attachment.id}?download=true",
            "target": "self",
        }

    # Pembentukan CSV
    def _format_local(self, value):
        if not value:
            return ""
        local = pytz.utc.localize(value).astimezone(pytz.timezone(REPORT_TZ))
        return local.strftime("%d/%m/%Y %H:%M WIB")

    def _filter_summary(self):
        self.ensure_one()
        parts = []
        if self.recap_type == "order":
            if self.date_from or self.date_to:
                start = self.date_from.strftime("%d/%m/%Y") if self.date_from else "awal"
                end = self.date_to.strftime("%d/%m/%Y") if self.date_to else "akhir"
                parts.append(_("Tanggal dicatat: %s s.d. %s") % (start, end))
            for field_name in ("order_state", "payment_state", "fulfillment_stage"):
                if self[field_name]:
                    parts.append("%s: %s" % (self._fields[field_name].string, selection_label(self, field_name)))
            if self.recorder_id:
                parts.append(_("Pencatat: %s") % self.recorder_id.name)
        else:
            if self.session_id:
                parts.append(_("Sesi: %s") % self.session_id.name)
            for field_name in ("category", "followup_state"):
                if self[field_name]:
                    parts.append("%s: %s" % (self._fields[field_name].string, selection_label(self, field_name)))
        return "; ".join(parts) or _("Tanpa filter (semua data dalam lingkup akun)")

    def _build_csv(self, records):
        self.ensure_one()
        buffer = io.StringIO()
        writer = csv.writer(buffer, lineterminator="\r\n")
        writer.writerow([SIMULATION_LABEL])
        writer.writerow([_("Waktu ekspor"), datetime.now(pytz.timezone(REPORT_TZ)).strftime("%d/%m/%Y %H:%M:%S WIB")])
        writer.writerow([_("Diekspor oleh"), self.env.user.name])
        writer.writerow([_("Jenis rekap"), selection_label(self, "recap_type")])
        writer.writerow([_("Filter"), self._filter_summary()])
        writer.writerow([])
        if self.recap_type == "order":
            writer.writerow(ORDER_COLUMNS)
            for order in records:
                writer.writerow(self._order_row(order))
        else:
            writer.writerow(STOCK_COLUMNS)
            for result in records:
                writer.writerow(self._stock_row(result))
        return buffer.getvalue().encode("utf-8-sig")

    def _order_row(self, order):
        return [
            order.number,
            self._format_local(order.create_date),
            order.customer_name or "",
            order.wa_reference or "",
            order.recorder_id.name or "",
            len(order.line_ids),
            _number(order.shipping_fee),
            _number(order.total),
            selection_label(order, "order_state"),
            selection_label(order, "payment_state"),
            selection_label(order, "fulfillment_stage"),
        ]

    def _stock_quantity(self, result, side):
        factor = result["factor_%s" % side]
        line = result["line_%s_id" % side]
        if result.is_comparable or factor > 0:
            return _number(result["qty_%s_normalized" % side])
        if line:
            # Tidak dapat dinormalisasi: tampilkan nilai asli beserta satuan sumber
            return "%s %s (asli)" % (_number(line.raw_qty), line.raw_uom)
        return ""

    def _stock_row(self, result):
        session = result.session_id
        dataset_a = session.dataset_ids.filtered(lambda d: d.side == "a")[:1]
        dataset_b = session.dataset_ids.filtered(lambda d: d.side == "b")[:1]
        reference_time = self._format_local(dataset_a.reference_time)
        if dataset_b and dataset_b.reference_time != dataset_a.reference_time:
            reference_time = "A: %s; B: %s" % (reference_time, self._format_local(dataset_b.reference_time))
        followup = result.followup_ids[:1]
        return [
            session.name,
            dataset_a.source_name or "",
            dataset_b.source_name or "",
            reference_time,
            result.sku_display or result.product_id.sku or "",
            result.product_id.name or "",
            result.uom_ref_id.name or "",
            self._stock_quantity(result, "a"),
            self._stock_quantity(result, "b"),
            "" if result.category == "exception" else (result.diff_display or ""),
            selection_label(result, "category") if result.category else "",
            result.exception_reason or "",
            selection_label(followup, "state") if followup else "",
        ]
