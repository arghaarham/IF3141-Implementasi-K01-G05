"""Tombol dan field yang pasti ditolak server tidak ditampilkan; server tetap menolak."""
from lxml import etree

from odoo import Command
from odoo.exceptions import AccessError, ValidationError
from odoo.tests import TransactionCase, tagged


def _arch(model, view_xmlid, view_type):
    view = model.env.ref(view_xmlid)
    return etree.fromstring(model.get_view(view.id, view_type)["arch"])


@tagged("post_install", "-at_install")
class TestStockUiGuards(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        ref = cls.env.ref
        cls.operator = ref("mtj_prototype.account_stock_operator").user_id
        cls.stock_reviewer = ref("mtj_prototype.account_reviewer_stock").user_id
        cls.session = ref("mtj_prototype.stock_session_uji_001")
        cls.wb_followup = cls.session.result_ids.filtered(lambda r: r.sku_display == "WB-01").followup_id

    def test_session_views_read_only_for_stock_reviewer(self):
        Session = self.env["mtj.stock.session"]
        for view_xmlid, view_type in (("mtj_prototype.view_mtj_stock_session_tree", "tree"),
                                      ("mtj_prototype.view_mtj_stock_session_form", "form")):
            reviewer_root = _arch(Session.with_user(self.stock_reviewer), view_xmlid, view_type)
            self.assertEqual(reviewer_root.get("create"), "False", view_xmlid)
            self.assertEqual(reviewer_root.get("edit"), "False", view_xmlid)
            operator_root = _arch(Session.with_user(self.operator), view_xmlid, view_type)
            self.assertNotEqual(operator_root.get("create"), "False", view_xmlid)
        form = _arch(Session.with_user(self.stock_reviewer), "mtj_prototype.view_mtj_stock_session_form", "form")
        datasets = form.xpath("//field[@name='dataset_ids']")[0]
        for sub in datasets.xpath("./tree | ./form | .//field[@name='line_ids']/tree"):
            for action in ("create", "edit", "delete"):
                self.assertEqual(sub.get(action), "False", (sub.tag, action))
        self.assertFalse(form.xpath("//button[@name='action_validate_comparability']"))

        draft = Session.with_user(self.operator).create({"name": "SES-UJI-UI-01"})
        with self.assertRaises(AccessError):
            Session.with_user(self.stock_reviewer).create({"name": "SES-UJI-UI-02"})
        with self.assertRaises(AccessError):
            draft.with_user(self.stock_reviewer).write({"name": "SES-UJI-UI-03"})

    def test_seed_finding_wb_01_starts_open(self):
        self.assertEqual(self.wb_followup.state, "open")
        self.assertFalse(self.wb_followup.reference_code)

    def test_followup_fields_editable_only_by_allowed_role(self):
        followup = self.wb_followup
        form = _arch(followup.with_user(self.stock_reviewer), "mtj_prototype.view_mtj_stock_followup_form", "form")
        for name in ("pic_id", "reference_code", "examination_result", "reason"):
            node = form.xpath(f"//field[@name='{name}']")[0]
            self.assertEqual(node.get("readonly"), "not mtj_can_edit_examination", name)
        self.assertEqual(form.xpath("//field[@name='review_note']")[0].get("readonly"), "not mtj_can_edit_review")

        self.assertTrue(followup.with_user(self.operator).mtj_can_edit_examination)
        self.assertFalse(followup.with_user(self.stock_reviewer).mtj_can_edit_examination)
        self.assertFalse(followup.with_user(self.operator).mtj_can_edit_review)
        self.assertFalse(followup.with_user(self.stock_reviewer).mtj_can_edit_review)
        with self.assertRaises(AccessError):
            followup.with_user(self.stock_reviewer).write({"reference_code": "STK-UJI-01"})

        followup.with_user(self.operator).write({
            "pic_id": self.operator.id,
            "examination_result": "Stok fisik 10 roll.",
            "reason": "Marketplace belum tersinkronisasi.",
            "reference_code": "STK-UJI-01",
        })
        followup.with_user(self.operator).action_mark_checked()
        followup.invalidate_recordset()

        self.assertFalse(followup.with_user(self.operator).mtj_can_edit_examination)
        self.assertFalse(followup.with_user(self.operator).mtj_can_edit_review)
        self.assertTrue(followup.with_user(self.stock_reviewer).mtj_can_edit_review)
        with self.assertRaises(AccessError):
            followup.with_user(self.operator).write({"review_note": "Catatan tidak sah"})
        with self.assertRaises(ValidationError):
            followup.with_user(self.operator).write({"reason": "Ubah setelah diperiksa"})


@tagged("post_install", "-at_install")
class TestOrderOperationUiGuards(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        ref = cls.env.ref
        cls.recorder = ref("mtj_prototype.account_order_recorder").user_id
        cls.payment = ref("mtj_prototype.account_payment_reviewer").user_id
        cls.fulfillment = ref("mtj_prototype.account_fulfillment").user_id
        cls.reviewer = ref("mtj_prototype.account_reviewer_order").user_id
        cls.products = (ref("mtj_prototype.product_wb_01"), ref("mtj_prototype.product_bk_01"))

    def _order(self, activate=True):
        order = self.env["mtj.order"].with_user(self.recorder).create({
            "customer_name": "Pelanggan Uji UI",
            "wa_reference": "WA-UJI-UI",
            "shipping_fee": 10000,
            "payment_reviewer_id": self.payment.id,
            "fulfillment_user_id": self.fulfillment.id,
            "coordinator_id": self.reviewer.id,
            "line_ids": [Command.create({"product_id": self.products[0].id, "quantity": 2, "unit_price": 100000})],
        })
        if activate:
            order.action_activate()
        return self.env["mtj.order"].browse(order.id)

    def _choices(self, user, order):
        wizard = self.env["mtj.order.operation.wizard"].with_user(user).with_context(default_order_id=order.id)
        return [key for key, _label in wizard.fields_get(["operation"])["operation"]["selection"]]

    def _request_types(self, user, order):
        wizard = self.env["mtj.order.operation.wizard"].with_user(user).with_context(default_order_id=order.id)
        return [key for key, _label in wizard.fields_get(["request_type"])["request_type"]["selection"]]

    def _flags(self, user, order):
        order.invalidate_recordset()
        record = order.with_user(user)
        return record.mtj_has_operation, record.mtj_payment_current

    def _pay(self, order):
        order.with_user(self.payment)._record_payment("PAY-UJI-01", order.total, "match", order.invoice_version)

    def test_operation_buttons_have_visibility_guards(self):
        form = _arch(self.env["mtj.order"].with_user(self.fulfillment),
                     "mtj_prototype.view_mtj_order_operations_form", "form")
        operation = form.xpath("//button[@name='action_open_operation']")[0]
        self.assertIn("order_state in ('done', 'cancelled')", operation.get("invisible"))
        self.assertIn("not mtj_has_operation", operation.get("invisible"))
        for name in ("action_start_preparation", "action_check_goods", "action_ready"):
            self.assertIn("not mtj_payment_current", form.xpath(f"//button[@name='{name}']")[0].get("invisible"))
        main = _arch(self.env["mtj.order"].with_user(self.recorder), "mtj_prototype.view_mtj_order_form", "form")
        self.assertIn("not mtj_has_operation", main.xpath("//button[@name='action_open_operation']")[0].get("invisible"))

    def test_draft_order_choices(self):
        order = self._order(activate=False)
        self.assertEqual(self._choices(self.payment, order), ["reference"])
        self.assertEqual(self._choices(self.recorder, order), ["request"])
        self.assertEqual(self._request_types(self.recorder, order), ["cancel"])
        self.assertEqual(self._choices(self.reviewer, order), [])
        self.assertFalse(self._flags(self.reviewer, order)[0])

    def test_fulfillment_choices_follow_stage_and_payment(self):
        order = self._order()
        self.assertEqual(self._choices(self.payment, order), ["reference", "payment"])
        self.assertNotIn("handover", self._choices(self.fulfillment, order))
        self.assertEqual(self._flags(self.fulfillment, order)[1], False)
        # Server tetap menolak dengan pesan yang sama
        with self.assertRaisesRegex(ValidationError, "Pembayaran harus terverifikasi untuk versi tagihan terkini"):
            order.with_user(self.fulfillment).action_start_preparation()
        wizard = self.env["mtj.order.operation.wizard"].with_user(self.fulfillment).create({
            "order_id": order.id, "operation": "handover", "reference": "SERAH-UJI-01",
        })
        with self.assertRaisesRegex(ValidationError, "perpindahan tahap harus berurutan"):
            wizard.action_confirm()

        self._pay(order)
        self.assertTrue(self._flags(self.fulfillment, order)[1])
        as_fulfillment = order.with_user(self.fulfillment)
        as_fulfillment.action_start_preparation()
        as_fulfillment.action_check_goods()
        self.assertNotIn("handover", self._choices(self.fulfillment, order))
        as_fulfillment.action_ready()
        self.assertIn("handover", self._choices(self.fulfillment, order))

        # Tagihan berubah: pembayaran tidak lagi berlaku, tombol tahap dan penyerahan hilang
        order.with_user(self.reviewer).action_approve_invoice_change("Ongkir berubah")
        order.with_user(self.recorder).write({"shipping_fee": 15000})
        self.assertFalse(self._flags(self.fulfillment, order)[1])
        self.assertNotIn("handover", self._choices(self.fulfillment, order))

    def test_decision_only_with_pending_request(self):
        order = self._order()
        self.assertEqual(self._choices(self.reviewer, order), [])
        self.assertFalse(self._flags(self.reviewer, order)[0])
        self.assertEqual(self._request_types(self.recorder, order), ["delay", "cancel"])
        self.assertTrue(self._flags(self.recorder, order)[0])

        request = order.with_user(self.recorder)._request_exception("delay", "Barang tertahan")
        self.assertEqual(self._choices(self.reviewer, order), ["decision"])
        self.assertTrue(self._flags(self.reviewer, order)[0])
        # Usulan menunggu: Pencatat tidak bisa mengajukan lagi, tombolnya disembunyikan
        self.assertEqual(self._choices(self.recorder, order), [])
        self.assertFalse(self._flags(self.recorder, order)[0])
        with self.assertRaisesRegex(ValidationError, "Masih ada usulan yang menunggu keputusan"):
            order.with_user(self.recorder)._request_exception("cancel", "Coba lagi")

        order.with_user(self.reviewer)._decide_exception(request, True, "Disetujui", "")
        self.assertEqual(order.order_state, "on_hold")
        self.assertEqual(self._choices(self.reviewer, order), [])
        self.assertEqual(self._request_types(self.recorder, order), ["resume", "cancel"])

    def test_reviewer_not_coordinator_gets_no_choices(self):
        order = self._order()
        order.with_user(self.recorder).write({"coordinator_id": False})
        order.with_user(self.recorder)._request_exception("delay", "Barang tertahan")
        self.assertEqual(self._choices(self.reviewer, order), [])
        self.assertFalse(self._flags(self.reviewer, order)[0])

    def test_no_operation_on_done_or_cancelled(self):
        cancelled = self._order()
        request = cancelled.with_user(self.recorder)._request_exception("cancel", "Pelanggan batal")
        cancelled.with_user(self.reviewer)._decide_exception(request, True, "Batal disetujui", "")
        self.assertEqual(cancelled.order_state, "cancelled")
        for user in (self.recorder, self.payment, self.fulfillment, self.reviewer):
            with self.subTest(user=user.login):
                self.assertEqual(self._choices(user, cancelled), [])
                self.assertFalse(self._flags(user, cancelled)[0])
        with self.assertRaisesRegex(ValidationError, "Pesanan Batal atau Selesai tidak dapat diproses lagi"):
            cancelled.with_user(self.payment)._record_payment("PAY-UJI-01", 0, "match", cancelled.invoice_version)

        done = self._order()
        self._pay(done)
        as_fulfillment = done.with_user(self.fulfillment)
        as_fulfillment.action_start_preparation()
        as_fulfillment.action_check_goods()
        as_fulfillment.action_ready()
        as_fulfillment._advance("ready", "handed_over", "SERAH-UJI-01")
        self.assertEqual(done.order_state, "done")
        for user in (self.recorder, self.payment, self.fulfillment, self.reviewer):
            self.assertEqual(self._choices(user, done), [])


class TestOrderSearchFilters(TransactionCase):

    def test_payment_and_fulfillment_filters_and_grouping(self):
        recorder = self.env.ref("mtj_prototype.account_order_recorder").user_id
        Order = self.env["mtj.order"].with_user(recorder)
        search = _arch(Order, "mtj_prototype.view_mtj_order_search", "search")
        filters = {node.get("name"): node for node in search.xpath("//filter")}
        expected = {
            "payment_unverified": ("payment_state", "unverified"),
            "payment_verified": ("payment_state", "verified"),
            "payment_needs_review": ("payment_state", "needs_review"),
            "stage_waiting": ("fulfillment_stage", "waiting"),
            "stage_prepared": ("fulfillment_stage", "prepared"),
            "stage_checked": ("fulfillment_stage", "checked"),
            "stage_ready": ("fulfillment_stage", "ready"),
            "stage_handed_over": ("fulfillment_stage", "handed_over"),
        }
        for name, (field_name, value) in expected.items():
            self.assertIn(name, filters)
            self.assertEqual(filters[name].get("domain"), f"[('{field_name}', '=', '{value}')]")
        self.assertIn("'group_by': 'payment_state'", filters["group_payment"].get("context"))
        self.assertIn("'group_by': 'fulfillment_stage'", filters["group_fulfillment"].get("context"))
        found = Order.search([("payment_state", "=", "unverified"), ("fulfillment_stage", "=", "waiting")])
        self.assertIn("ORD-UJI-001", found.mapped("number"))
