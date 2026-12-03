from odoo import api, models

SEED_ORDERS = (
    ("mtj_prototype.order_seed_uji_001", False),
    ("mtj_prototype.order_seed_uji_002", True),
    ("mtj_prototype.order_seed_uji_003", False),
)


class OrderSeed(models.Model):
    _inherit = "mtj.order"

    @api.model
    def _mtj_prepare_seed_orders(self):
        for xml_id, hold in SEED_ORDERS:
            order = self.env.ref(xml_id, raise_if_not_found=False)
            if not order or order.order_state != "draft":
                continue
            recorder = order.recorder_id
            order.with_user(recorder).action_activate()
            if hold:
                request = order.with_user(recorder)._request_exception(
                    "delay", "Data uji: barang tertahan di gudang."
                )
                order.with_user(order.coordinator_id)._decide_exception(
                    request, True, "Data uji: penundaan disetujui untuk uji penahanan.", ""
                )
        return True
