from odoo.exceptions import AccessError, ValidationError
from odoo.tests import Form, TransactionCase, tagged
from odoo.tools.safe_eval import safe_eval


@tagged("post_install", "-at_install")
class TestOrderOperations(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.recorder = cls.env.ref("mtj_prototype.account_order_recorder").user_id
        cls.payment = cls.env.ref("mtj_prototype.account_payment_reviewer").user_id
        cls.fulfillment = cls.env.ref("mtj_prototype.account_fulfillment").user_id
        cls.reviewer = cls.env.ref("mtj_prototype.account_reviewer_order").user_id
        cls.stock = cls.env.ref("mtj_prototype.account_reviewer_stock").user_id
        cls.order = (
            cls.env["mtj.order"]
            .sudo()
            .create(
                {
                    "name": "ORD-TEST-ASHKAR",
                    "bill_total": 240000,
                    "bill_version": 1,
                    "order_state": "active",
                    "recorder_id": cls.recorder.id,
                    "payment_reviewer_id": cls.payment.id,
                    "fulfillment_user_id": cls.fulfillment.id,
                    "coordinator_id": cls.reviewer.id,
                }
            )
        )

    def _pay(self, amount=240000, result="match", reason="", version=1):
        return self.order.with_user(self.payment)._record_payment(
            "PAY-UJI-01", amount, result, version, reason
        )

    def _request(self, kind="delay"):
        return self.order.with_user(self.recorder)._request_exception(
            kind, "Alasan uji"
        )

    def _decide(self, request, approve=True, follow_up="Tinjau pembayaran manual"):
        return self.order.with_user(self.reviewer)._decide_exception(
            request.with_user(self.reviewer), approve, "Keputusan uji", follow_up
        )

    def _pending_choices(self):
        # Gunakan domain asli field agar pilihan pada form ikut teruji
        wizard = self.env["mtj.order.operation.wizard"].with_user(self.reviewer)
        domain = safe_eval(
            wizard.fields_get(["request_id"])["request_id"]["domain"],
            {"order_id": self.order.id},
        )
        return self.env["mtj.order.operation"].with_user(self.reviewer).search(domain)

    def test_reference_payment_and_correction_history(self):
        order = self.order.with_user(self.payment)
        order._record_payment("BUKTI-01", 0, "match", 1, reference_only=True)
        self.assertEqual(order.payment_state, "unverified")
        first = self._pay()
        self.assertEqual(order.payment_state, "verified")
        self.assertEqual(order.verified_bill_version, 1)
        order._record_payment("BUKTI-02", 0, "match", 1, reference_only=True)
        self.assertEqual(order.payment_state, "verified")
        with self.assertRaises(ValidationError):
            self._pay(239000, "review")
        self._pay(239000, "review", "Nominal kurang Rp1.000")
        self.assertEqual(order.payment_state, "review")
        self.assertEqual(first.amount, 240000)
        self.assertEqual(first.actor_id, self.payment)
        self.assertTrue(first.occurred_at)
        self._pay(reason="Bukti baru sesuai")
        self.assertEqual(order.payment_state, "verified")

    def test_payment_invalid_inputs_and_stale_bill(self):
        for amount, result, version in [
            (239000, "match", 1),
            (-1, "review", 1),
            (float("nan"), "review", 1),
            (240000, "match", 0),
        ]:
            with self.subTest(amount=amount, result=result, version=version):
                with self.assertRaises(ValidationError):
                    self._pay(amount, result, version=version)
        with self.assertRaises(ValidationError):
            self.order.with_user(self.payment)._record_payment("  ", 240000, "match", 1)
        self.assertFalse(self.order.operation_ids)

    def test_fulfillment_guards_and_atomic_handover(self):
        order = self.order.with_user(self.fulfillment)
        with self.assertRaises(ValidationError):
            order.action_start_preparation()
        self._pay()
        with self.assertRaises(ValidationError):
            order.action_ready()
        order.action_start_preparation()
        with self.assertRaises(ValidationError):
            order.action_start_preparation()
        order.action_check_goods()
        order.action_ready()
        with self.assertRaises(ValidationError):
            order._advance("ready", "handed_over", " ")
        self.assertEqual(order.order_state, "active")
        self.assertEqual(order.fulfillment_stage, "ready")
        order._advance("ready", "handed_over", "SERAH-UJI-01")
        self.assertEqual(
            (order.fulfillment_stage, order.order_state), ("handed_over", "done")
        )
        self.assertEqual(order.handover_reference, "SERAH-UJI-01")
        with self.assertRaises(ValidationError):
            self._request("cancel")

    def test_delay_resume_preserves_stage_and_rechecks_payment(self):
        self._pay()
        order = self.order.with_user(self.fulfillment)
        order.action_start_preparation()
        request = self._request()
        self.assertEqual(order.order_state, "active")
        self._decide(request)
        self.assertEqual(
            (order.order_state, order.fulfillment_stage), ("delayed", "prepared")
        )
        with self.assertRaises(ValidationError):
            order.action_check_goods()
        self._pay(239000, "review", "Koreksi saat tertunda")
        self._decide(self._request("resume"))
        self.assertEqual(
            (order.order_state, order.fulfillment_stage), ("active", "prepared")
        )
        with self.assertRaises(ValidationError):
            order.action_check_goods()
        self._pay(reason="Pembayaran sudah cocok")
        order.action_check_goods()

    def test_exception_reason_follow_up_rejection_and_final_state(self):
        with self.assertRaises(ValidationError):
            self.order.with_user(self.recorder)._request_exception("delay", "  ")
        self._pay()
        request = self._request("cancel")
        with self.assertRaises(ValidationError):
            self._request("delay")
        with self.assertRaises(ValidationError):
            self._decide(request, follow_up="  ")
        self.assertEqual(self.order.order_state, "active")
        self._decide(request, approve=False)
        self.assertEqual(self.order.order_state, "active")
        with self.assertRaises(ValidationError):
            self._decide(request)
        self._decide(self._request("cancel"))
        self.assertEqual(self.order.order_state, "cancelled")
        with self.assertRaises(ValidationError):
            self.order.with_user(self.fulfillment).action_start_preparation()
        with self.assertRaises(ValidationError):
            self._pay(reason="Coba setelah batal")

    def test_bill_change_invalidates_payment_and_requires_coordinator(self):
        self._pay()
        self.order.with_user(self.fulfillment).action_start_preparation()
        with self.assertRaises(AccessError):
            self.order.with_user(self.recorder)._dummy_change_bill(250000, 2, "Coba")
        with self.assertRaises(ValidationError):
            self.order.with_user(self.reviewer)._dummy_change_bill(250000, 2)
        self.order.with_user(self.reviewer)._dummy_change_bill(
            250000, 2, "Ongkir berubah"
        )
        self.assertEqual(self.order.payment_state, "review")
        self.assertEqual(self.order.fulfillment_stage, "prepared")
        with self.assertRaises(ValidationError):
            self._pay(reason="Versi lama")
        self._pay(250000, reason="Versi baru sesuai", version=2)
        self.order.with_user(self.fulfillment).action_check_goods()

    def test_role_scope_rpc_and_immutable_history(self):
        with self.assertRaises(AccessError):
            self.order.with_user(self.recorder)._record_payment(
                "PAY", 240000, "match", 1
            )
        with self.assertRaises(AccessError):
            self.order.with_user(self.payment).write({"payment_state": "verified"})
        with self.assertRaises(AccessError):
            self.order.with_user(self.fulfillment).write({"order_state": "done"})
        with self.assertRaises(AccessError):
            self.order.with_user(self.stock).read(["name"])
        self.assertFalse(
            self.env["mtj.order"]
            .with_user(self.stock)
            .search([("id", "=", self.order.id)])
        )
        request = self._request()
        with self.assertRaises(AccessError):
            self.order.with_user(self.stock)._decide_exception(
                request, True, "Coba", "Coba"
            )
        with self.assertRaises(AccessError):
            request.with_user(self.recorder).write({"reason": "Palsu"})
        with self.assertRaises(AccessError):
            request.with_user(self.recorder).unlink()
        with self.assertRaises(AccessError):
            self.env["mtj.order.operation"].with_user(self.recorder).create(
                {"order_id": self.order.id, "kind": "decision"}
            )
        outside = self.order.sudo().copy(
            {"name": "ORD-LUAR", "payment_reviewer_id": False}
        )
        with self.assertRaises(AccessError):
            outside.with_user(self.payment)._record_payment("PAY", 240000, "match", 1)
        with self.assertRaises(AccessError):
            request.with_user(self.stock).read(["reason"])

    def test_wizard_rejects_stale_version_and_wrong_role(self):
        wizard = (
            self.env["mtj.order.operation.wizard"]
            .with_user(self.payment)
            .with_context(default_order_id=self.order.id)
            .create(
                {
                    "operation": "payment",
                    "reference": "PAY-UJI-01",
                    "amount": 240000,
                }
            )
        )
        self.assertEqual(wizard.bill_version, 1)
        self.order.with_user(self.recorder)._dummy_change_bill(250000, 2)
        with self.assertRaises(ValidationError):
            wizard.action_confirm()
        with self.assertRaises(AccessError):
            wizard.with_user(self.recorder).action_confirm()

    def test_draft_cancel_and_unpaid_rejection(self):
        self.order.sudo().write({"order_state": "draft"})
        with self.assertRaises(ValidationError):
            self._pay()
        with self.assertRaises(ValidationError):
            self._request("delay")
        self._decide(self._request("cancel"), follow_up="")
        self.assertEqual(self.order.order_state, "cancelled")

    def test_wizard_flow_and_audit_actor(self):
        payment_form = Form(
            self.env["mtj.order.operation.wizard"]
            .with_user(self.payment)
            .with_context(default_order_id=self.order.id)
        )
        payment_form.operation = "payment"
        payment_form.reference = "PAY-UJI-01"
        payment_form.amount = 240000
        wizard = payment_form.save()
        wizard.action_confirm()
        request_wizard = (
            self.env["mtj.order.operation.wizard"]
            .with_user(self.recorder)
            .create(
                {
                    "order_id": self.order.id,
                    "operation": "request",
                    "request_type": "delay",
                    "reason": "Barang perlu diperiksa",
                }
            )
        )
        request_wizard.action_confirm()
        request = self.order.operation_ids.filtered(
            lambda event: event.kind == "request"
        )
        decision_wizard = (
            self.env["mtj.order.operation.wizard"]
            .with_user(self.reviewer)
            .create(
                {
                    "order_id": self.order.id,
                    "operation": "decision",
                    "request_id": request.id,
                    "reason": "Tunggu pemeriksaan barang",
                    "follow_up": "Pembayaran ditahan untuk pesanan ini",
                }
            )
        )
        decision_wizard.action_confirm()
        self.assertEqual(self.order.order_state, "delayed")
        audit = (
            self.env["mtj.audit.event"]
            .sudo()
            .search(
                [
                    ("res_model", "=", "mtj.order"),
                    ("res_id", "=", self.order.id),
                    ("action", "=", "decision"),
                ]
            )
        )
        self.assertEqual(len(audit), 1)
        self.assertEqual(audit.actor_id, self.reviewer)
        self.assertEqual(audit.old_values["order_state"], "active")
        self.assertEqual(audit.new_values["order_state"], "delayed")

    def test_bill_history_keeps_original_total_and_version(self):
        self._pay()
        self.order.with_user(self.fulfillment).action_start_preparation()
        self.order.with_user(self.reviewer)._dummy_change_bill(
            250000, 2, "Ongkir berubah"
        )
        event = self.order.operation_ids.filtered(
            lambda item: item.kind == "bill_change"
        )
        self.assertEqual(event.before_values["bill_total"], 240000)
        self.assertEqual(event.before_values["bill_version"], 1)
        self.assertEqual(event.before_values["payment_state"], "verified")
        self.assertEqual(event.after_values["bill_total"], 250000)
        self.assertEqual(event.after_values["bill_version"], 2)
        self.assertEqual(event.after_values["payment_state"], "review")
        self.assertEqual(event.after_values["fulfillment_stage"], "prepared")
        audit = (
            self.env["mtj.audit.event"]
            .sudo()
            .search(
                [
                    ("res_model", "=", "mtj.order"),
                    ("res_id", "=", self.order.id),
                    ("action", "=", "bill_change"),
                ]
            )
        )
        self.assertEqual(audit.old_values, event.before_values)
        self.assertEqual(audit.new_values, event.after_values)
        self.assertEqual(audit.actor_id, self.reviewer)
        self.assertEqual(audit.reason, "Ongkir berubah")

    def test_multiple_bill_changes_keep_separate_snapshots(self):
        # Snapshot tetap benar walaupun belum ada pembayaran yang terverifikasi
        order = self.order.with_user(self.recorder)
        order._dummy_change_bill(250000, 2)
        order._dummy_change_bill(260000, 3)
        events = order.operation_ids.filtered(
            lambda item: item.kind == "bill_change"
        ).sorted("id")
        self.assertEqual(len(events), 2)
        for event, old_total, new_total, old_version in (
            (events[0], 240000, 250000, 1),
            (events[1], 250000, 260000, 2),
        ):
            self.assertEqual(event.before_values["bill_total"], old_total)
            self.assertEqual(event.after_values["bill_total"], new_total)
            self.assertEqual(event.before_values["bill_version"], old_version)
            self.assertEqual(event.after_values["bill_version"], old_version + 1)
            self.assertEqual(event.after_values["payment_state"], "unverified")

    def test_request_names_and_pending_choices_follow_decisions(self):
        first = self._request("delay")
        self.assertEqual(self._pending_choices().ids, [first.id])
        self.assertIn("Tunda", first.display_name)
        self.assertIn(self.order.name, first.display_name)
        self.assertIn("Alasan uji", first.display_name)
        self._decide(first, approve=False, follow_up="")
        self.assertFalse(self._pending_choices())
        # Domain form tidak menggantikan penolakan keputusan ganda di server
        stale = (
            self.env["mtj.order.operation.wizard"]
            .with_user(self.reviewer)
            .create(
                {
                    "order_id": self.order.id,
                    "operation": "decision",
                    "request_id": first.id,
                    "decision": "reject",
                    "reason": "Coba ulang",
                }
            )
        )
        with self.assertRaises(ValidationError):
            stale.action_confirm()
        second = self._request("delay")
        self.assertNotEqual(first.display_name, second.display_name)
        self.assertEqual(self._pending_choices().ids, [second.id])
        self._decide(second, follow_up="")
        self.assertFalse(self._pending_choices())
        resume = self._request("resume")
        self.assertIn("Aktif kembali", resume.display_name)
        self.assertEqual(self._pending_choices().ids, [resume.id])

    def test_pending_choices_exclude_other_orders_and_allow_name_search(self):
        request = self._request("delay")
        other = self.order.sudo().copy({"name": "ORD-LAIN"})
        other.with_user(self.recorder)._request_exception(
            "delay", "Usulan pesanan lain"
        )
        self.assertEqual(self._pending_choices().ids, [request.id])
        events = self.env["mtj.order.operation"].with_user(self.reviewer)
        matches = events.name_search(
            "Tunda", args=[("id", "in", self._pending_choices().ids)]
        )
        self.assertEqual([item[0] for item in matches], [request.id])
        self.assertEqual(matches[0][1], request.display_name)

    def test_paid_approval_and_rejection_require_follow_up(self):
        self._pay()
        request = self._request("cancel")
        count_before = len(self.order.operation_ids)
        for approve in (True, False):
            for empty_note in (False, "", "  \n"):
                with self.subTest(approve=approve, note=empty_note):
                    with self.assertRaises(ValidationError):
                        self._decide(request, approve=approve, follow_up=empty_note)
                    self.assertEqual(self.order.order_state, "active")
                    self.assertEqual(len(self.order.operation_ids), count_before)
                    self.assertEqual(self._pending_choices().ids, [request.id])
        decision = self._decide(
            request, approve=False, follow_up="Pembayaran tetap untuk pesanan ini"
        )
        self.assertEqual(decision.decision, "rejected")
        self.assertEqual(decision.follow_up, "Pembayaran tetap untuk pesanan ini")
        self.assertEqual(self.order.order_state, "active")
        self.assertFalse(self._pending_choices())

    def test_rejection_wizard_requires_follow_up_for_received_payment(self):
        # Nominal positif yang masih perlu pemeriksaan juga perlu tindak lanjut
        self._pay(239000, "review")
        request = self._request()
        wizard = (
            self.env["mtj.order.operation.wizard"]
            .with_user(self.reviewer)
            .create(
                {
                    "order_id": self.order.id,
                    "operation": "decision",
                    "request_id": request.id,
                    "decision": "reject",
                    "reason": "Pesanan tetap diproses",
                }
            )
        )
        with self.assertRaises(ValidationError):
            wizard.action_confirm()
        self.assertEqual(self.order.order_state, "active")
        wizard.follow_up = "Periksa kekurangan pembayaran Rp1.000"
        wizard.action_confirm()
        self.assertEqual(self.order.order_state, "active")
        self.assertFalse(self._pending_choices())
