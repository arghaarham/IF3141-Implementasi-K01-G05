from odoo import Command
from odoo.exceptions import AccessError, ValidationError
from odoo.tests import TransactionCase


class TestOrderLineDelete(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        ref = cls.env.ref
        cls.recorder = ref("mtj_prototype.account_order_recorder").user_id
        cls.other_recorder = ref("mtj_prototype.account_order_recorder_other").user_id
        cls.order_reviewer = ref("mtj_prototype.account_reviewer_order").user_id
        cls.technical_admin = ref("mtj_prototype.account_technical_admin").user_id
        cls.order_001 = ref("mtj_prototype.order_seed_uji_001")
        cls.order_002 = ref("mtj_prototype.order_seed_uji_002")
        cls.product_wb = ref("mtj_prototype.product_wb_01")
        cls.product_bk = ref("mtj_prototype.product_bk_01")

    def _draft_order(self):
        return self.env["mtj.order"].with_user(self.recorder).create({
            "customer_name": "Pelanggan Uji Hapus",
            "wa_reference": "WA-UJI-HAPUS",
            "shipping_fee": 10000,
            "line_ids": [
                Command.create({"product_id": self.product_wb.id, "quantity": 2, "unit_price": 100000}),
                Command.create({"product_id": self.product_bk.id, "quantity": 6, "unit_price": 2500}),
            ],
        })

    def test_recorder_deletes_line_on_own_draft(self):
        order = self._draft_order()
        self.assertEqual(order.order_state, "draft")
        self.assertEqual(order.subtotal, 215000)
        order.line_ids.filtered(lambda l: l.product_id == self.product_bk).with_user(self.recorder).unlink()
        self.assertEqual(len(order.line_ids), 1)
        self.assertEqual(order.subtotal, 200000)
        self.assertEqual(order.total, 210000)

    def test_recorder_deletes_line_via_form_command(self):
        order = self._draft_order()
        line = order.line_ids[:1]
        order.with_user(self.recorder).write({"line_ids": [Command.delete(line.id)]})
        self.assertEqual(len(order.line_ids), 1)
        self.assertFalse(line.exists())

    def test_recorder_deletes_line_on_active_order_follows_invoice_change(self):
        order = self.order_001
        self.assertEqual(order.order_state, "active")
        version = order.invoice_version
        order.line_ids[-1:].with_user(self.recorder).unlink()
        self.assertEqual(len(order.line_ids), 2)
        self.assertEqual(order.invoice_version, version + 1)
        self.assertEqual(order.total, 225000)

    def test_last_line_of_active_order_cannot_be_deleted(self):
        order = self.order_001
        order.line_ids[1:].with_user(self.recorder).unlink()
        with self.assertRaises(ValidationError):
            order.line_ids.with_user(self.recorder).unlink()
        self.assertEqual(len(order.line_ids), 1)

    def test_on_hold_order_line_cannot_be_deleted(self):
        self.assertEqual(self.order_002.order_state, "on_hold")
        with self.assertRaises(ValidationError):
            self.order_002.line_ids.with_user(self.recorder).unlink()
        self.assertFalse(self.order_002.with_user(self.recorder).mtj_can_edit_invoice)

    def test_other_accounts_cannot_delete(self):
        for user in (self.other_recorder, self.order_reviewer, self.technical_admin):
            with self.subTest(user=user.login):
                with self.assertRaises(AccessError):
                    self.order_001.line_ids[:1].with_user(user).unlink()
                # ikon hapus tersembunyi: line_ids readonly bila mtj_can_edit_invoice False
                # (sudo hanya melewati record rule; perhitungan tetap memakai pengguna ini)
                self.assertFalse(self.order_001.with_user(user).sudo().mtj_can_edit_invoice)
        self.assertEqual(len(self.order_001.line_ids), 3)
        self.assertTrue(self.order_001.with_user(self.recorder).mtj_can_edit_invoice)
