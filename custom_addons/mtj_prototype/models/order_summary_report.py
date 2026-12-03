from datetime import datetime
from decimal import Decimal, ROUND_HALF_UP

import pytz

from odoo import _, api, models
from odoo.exceptions import AccessError

RECORDER_GROUP = "mtj_prototype.group_mtj_order_recorder"
ORDER_REVIEWER_GROUP = "mtj_prototype.group_mtj_reviewer_order"
SUMMARY_GROUPS = (RECORDER_GROUP, ORDER_REVIEWER_GROUP)
SUMMARY_REPORT = "mtj_prototype.action_report_mtj_order_summary"
REPORT_TZ = "Asia/Jakarta"


def format_rupiah(value):
    amount = Decimal(str(value or 0))
    if amount == amount.to_integral_value():
        whole = int(amount)
        return "Rp" + f"{whole:,}".replace(",", ".")
    text = f"{amount.quantize(Decimal('0.01'), rounding=ROUND_HALF_UP):,.2f}"
    return "Rp" + text.replace(",", "_").replace(".", ",").replace("_", ".")


def format_quantity(value):
    text = f"{Decimal(str(value or 0)).normalize():f}"
    return text.replace(".", ",")


def selection_label(record, field_name):
    selection = dict(record._fields[field_name]._description_selection(record.env))
    return selection.get(record[field_name], record[field_name] or "")


def now_jakarta():
    return datetime.now(pytz.timezone(REPORT_TZ))


class Order(models.Model):
    _inherit = "mtj.order"

    @api.model
    def _mtj_check_summary_access(self, orders):
        user = self.env.user
        if not any(user.has_group(group) for group in SUMMARY_GROUPS):
            raise AccessError(_(
                "Ringkasan pesanan simulasi hanya dapat dibuat oleh Pencatat Pesanan "
                "atau Koordinator/Peninjau lingkup Pesanan."
            ))
        orders = orders.with_user(user)
        orders.check_access_rights("read")
        orders.check_access_rule("read")
        return orders

    def action_print_summary(self):
        self.ensure_one()
        self._mtj_check_summary_access(self)
        return self.env.ref(SUMMARY_REPORT).sudo().report_action(self, config=False)


class OrderSummaryReport(models.AbstractModel):
    _name = "report.mtj_prototype.report_mtj_order_summary"
    _description = "Ringkasan Pesanan Simulasi"

    @api.model
    def _get_report_values(self, docids, data=None):
        docs = self.env["mtj.order"]._mtj_check_summary_access(self.env["mtj.order"].browse(docids))
        generated_at = now_jakarta()
        return {
            "doc_ids": docs.ids,
            "doc_model": "mtj.order",
            "docs": docs,
            "generated_at": generated_at.strftime("%d/%m/%Y %H:%M WIB"),
            "generated_by": self.env.user.name,
            "format_rupiah": format_rupiah,
            "format_quantity": format_quantity,
            "selection_label": selection_label,
        }
