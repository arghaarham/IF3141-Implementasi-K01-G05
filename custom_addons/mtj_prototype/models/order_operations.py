import json
from math import isfinite

from odoo import _, api, fields, models
from odoo.exceptions import AccessError, ValidationError

REQUESTS = [
    ("delay", "Tunda"),
    ("resume", "Aktif kembali"),
    ("cancel", "Batal"),
]
# Status pesanan tempat setiap usulan sah (sama dengan _validate_exception)
REQUEST_STATES = {
    "delay": ("active",),
    "resume": ("on_hold",),
    "cancel": ("draft", "active", "on_hold"),
}
OPERATIONS = [
    ("reference", "Simpan rujukan bukti saja"),
    ("payment", "Simpan hasil pemeriksaan pembayaran"),
    ("handover", "Konfirmasi penyerahan"),
    ("request", "Ajukan tunda / aktif kembali / batal"),
    ("decision", "Putuskan usulan pengecualian"),
]


class OrderOperations(models.Model):
    _inherit = "mtj.order"

    # Status pesanan, pembayaran, dan pemenuhan memakai definisi asli di order.py.
    payment_reviewer_id = fields.Many2one(
        "res.users",
        string="Pemeriksa Pembayaran",
        ondelete="restrict",
        index=True,
        copy=False,
        domain=lambda self: [("groups_id", "in", self.env.ref("mtj_prototype.group_mtj_payment_reviewer").id)],
    )
    fulfillment_user_id = fields.Many2one(
        "res.users",
        string="Petugas Pemenuhan",
        ondelete="restrict",
        index=True,
        copy=False,
        domain=lambda self: [("groups_id", "in", self.env.ref("mtj_prototype.group_mtj_fulfillment").id)],
    )
    coordinator_id = fields.Many2one(
        "res.users",
        string="Koordinator Pesanan",
        ondelete="restrict",
        index=True,
        copy=False,
        domain=lambda self: [("groups_id", "in", self.env.ref("mtj_prototype.group_mtj_reviewer_order").id)],
    )
    verified_invoice_version = fields.Integer(string="Versi Terverifikasi", readonly=True)
    verified_amount = fields.Float(string="Nominal Terverifikasi (Rp)", readonly=True, copy=False)
    payment_received = fields.Boolean(string="Pernah Ada Pembayaran", readonly=True)
    handover_reference = fields.Char(string="Rujukan Penyerahan", readonly=True)
    operation_ids = fields.One2many(
        "mtj.order.operation", "order_id", string="Catatan Operasi", readonly=True
    )
    mtj_payment_current = fields.Boolean(compute="_compute_mtj_operation_flags")
    mtj_has_operation = fields.Boolean(compute="_compute_mtj_operation_flags")

    @api.depends_context("uid")
    @api.depends("order_state", "payment_state", "fulfillment_stage", "invoice_version",
                 "verified_invoice_version", "verified_amount", "total", "recorder_id",
                 "payment_reviewer_id", "fulfillment_user_id", "coordinator_id",
                 "operation_ids.decision_ids")
    def _compute_mtj_operation_flags(self):
        for order in self:
            order.mtj_payment_current = order._mtj_payment_is_current()
            order.mtj_has_operation = bool(order.id) and bool(order._mtj_operation_choices())

    def _mtj_payment_is_current(self):
        self.ensure_one()
        return (
            self.payment_state == "verified"
            and self.verified_invoice_version == self.invoice_version
            and self.verified_amount == self.total
        )

    def _mtj_pending_requests(self):
        self.ensure_one()
        return self.env["mtj.order.operation"].sudo().search([
            ("order_id", "=", self.id),
            ("kind", "=", "request"),
            ("decision_ids", "=", False),
        ])

    def _mtj_allowed_request_types(self):
        if not self:
            return [key for key, _label in REQUESTS]
        self.ensure_one()
        if self.order_state in ("cancelled", "done") or self.fulfillment_stage == "handed_over":
            return []
        return [key for key, states in REQUEST_STATES.items() if self.order_state in states]

    def _mtj_operation_choices(self):
        user = self.env.user
        order = self[:1]
        labels = dict(OPERATIONS)

        def assigned(field_name):
            return not order or order[field_name] == user

        if order and order.order_state in ("cancelled", "done"):
            return []
        keys = []
        if user.has_group("mtj_prototype.group_mtj_payment_reviewer") and assigned("payment_reviewer_id"):
            keys.append("reference")
            if not order or order.order_state != "draft":
                keys.append("payment")
        is_fulfillment = user.has_group("mtj_prototype.group_mtj_fulfillment") and assigned("fulfillment_user_id")
        if is_fulfillment and (not order or (
            order.order_state == "active"
            and order.fulfillment_stage == "ready"
            and order._mtj_payment_is_current()
        )):
            keys.append("handover")
        is_recorder = user.has_group("mtj_prototype.group_mtj_order_recorder") and assigned("recorder_id")
        if (is_recorder or is_fulfillment) and (not order or (
            order._mtj_allowed_request_types() and not order._mtj_pending_requests()
        )):
            keys.append("request")
        if user.has_group("mtj_prototype.group_mtj_reviewer_order") and assigned("coordinator_id") and (
            not order or order._mtj_pending_requests()
        ):
            keys.append("decision")
        return [(key, labels[key]) for key in keys]

    @api.constrains("payment_reviewer_id", "fulfillment_user_id", "coordinator_id")
    def _check_assignment_roles(self):
        required = {
            "payment_reviewer_id": "mtj_prototype.group_mtj_payment_reviewer",
            "fulfillment_user_id": "mtj_prototype.group_mtj_fulfillment",
            "coordinator_id": "mtj_prototype.group_mtj_reviewer_order",
        }
        for order in self:
            for field_name, group in required.items():
                user = order[field_name]
                if user and not user.has_group(group):
                    raise ValidationError(
                        _("%(user)s tidak memiliki peran yang sesuai untuk %(field)s.",
                          user=user.display_name, field=order._fields[field_name].string)
                    )

    @api.model
    def _mtj_state_fields(self):
        return super()._mtj_state_fields() | {
            "verified_invoice_version",
            "verified_amount",
            "payment_received",
            "handover_reference",
        }

    @api.model_create_multi
    def create(self, vals_list):
        if not self.env.is_superuser():
            protected_fields = self._operation_fields()
            for values in vals_list:
                changes_operation = protected_fields.intersection(values)
                starts_outside_draft = values.get("order_state", "draft") != "draft"

                if changes_operation or starts_outside_draft:
                    raise AccessError(
                        _("Status operasi hanya dapat diubah melalui tindakan pesanan.")
                    )

        return super().create(vals_list)

    @api.model
    def _operation_fields(self):
        return {
            "payment_state",
            "fulfillment_stage",
            "verified_invoice_version",
            "verified_amount",
            "payment_received",
            "handover_reference",
            "operation_ids",
        }

    def write(self, values):
        protected_fields = self._operation_fields()
        protected_fields.add("order_state")

        if not self.env.is_superuser() and protected_fields.intersection(values):
            raise AccessError(
                _("Gunakan tindakan pesanan untuk mengubah status operasi.")
            )
        return super().write(values)

    def unlink(self):
        raise AccessError(_("Pesanan dengan alur operasi tidak dapat dihapus."))

    def _check_actor(self, *roles):
        self.ensure_one()
        self.check_access_rights("read")
        self.check_access_rule("read")
        user = self.env.user
        if not user.active:
            raise AccessError(_("Akun sudah tidak aktif."))
        assignments = {
            "order_recorder": "recorder_id",
            "payment_reviewer": "payment_reviewer_id",
            "fulfillment": "fulfillment_user_id",
            "reviewer_order": "coordinator_id",
        }
        for role in roles:
            has_role = user.has_group("mtj_prototype.group_mtj_" + role)
            is_assigned = self[assignments[role]] == user
            if has_role and is_assigned:
                return
        raise AccessError(_("Peran atau penugasan pesanan tidak sesuai."))

    def _lock(self):
        # Kunci satu pesanan agar dua klik serentak tidak memakai status lama
        self.ensure_one()
        self.flush_recordset()
        self.env.cr.execute(
            "SELECT id FROM mtj_order WHERE id = %s FOR UPDATE", [self.id]
        )
        self.invalidate_recordset()

    def _snapshot(self):
        return {
            "order_state": self.order_state,
            "payment_state": self.payment_state,
            "fulfillment_stage": self.fulfillment_stage,
            "total": self.total,
            "invoice_version": self.invoice_version,
            "verified_invoice_version": self.verified_invoice_version,
            "verified_amount": self.verified_amount,
            "handover_reference": self.handover_reference,
        }

    def _save_operation(self, values, kind, *, reason="", before=None, **details):
        if before is None:
            before = self._snapshot()

        # Penulisan status dilakukan setelah peran dan aturan bisnis diperiksa
        self._mtj_apply_state(values)
        after = self._snapshot()

        event_values = {
            "order_id": self.id,
            "kind": kind,
            "reason": reason,
            "before_values": before,
            "after_values": after,
        }
        event_values.update(details)
        event = self.env["mtj.order.operation"]._append(event_values)
        self.env["mtj.audit.event"]._record(
            self,
            kind,
            old_values=before,
            new_values=after,
            reason=reason,
        )
        return event

    def _check_open(self):
        if self.order_state in ("cancelled", "done"):
            raise ValidationError(
                _("Pesanan Batal atau Selesai tidak dapat diproses lagi.")
            )

    def _check_current_payment(self):
        if not self._mtj_payment_is_current():
            raise ValidationError(
                _("Pembayaran harus terverifikasi untuk versi tagihan terkini.")
            )

    def action_start_preparation(self):
        return self._advance("waiting", "prepared")

    def action_check_goods(self):
        return self._advance("prepared", "checked")

    def action_ready(self):
        return self._advance("checked", "ready")

    def _advance(self, expected, target, reference=""):
        self._check_actor("fulfillment")
        self._lock()
        self._check_actor("fulfillment")

        if self.order_state != "active" or self.fulfillment_stage != expected:
            raise ValidationError(
                _("Pesanan harus Aktif dan perpindahan tahap harus berurutan.")
            )
        self._check_current_payment()

        values = {"fulfillment_stage": target}
        if target == "handed_over":
            if not (reference or "").strip():
                raise ValidationError(_("Rujukan penyerahan wajib diisi."))
            values.update(order_state="done", handover_reference=reference.strip())

        self._save_operation(values, "fulfillment", reference=reference)
        return True

    def _record_payment(
        self, reference, amount, result, version, reason="", reference_only=False
    ):
        self._check_actor("payment_reviewer")
        self._lock()
        self._check_actor("payment_reviewer")
        self._check_open()

        reference = (reference or "").strip()
        reason = (reason or "").strip()

        if not reference:
            raise ValidationError(_("Rujukan bukti simulasi wajib diisi."))
        if reference_only:
            return self._save_operation({}, "reference", reference=reference)

        if self.order_state == "draft":
            raise ValidationError(_("Aktifkan pesanan sebelum memeriksa pembayaran."))
        if version != self.invoice_version:
            raise ValidationError(_("Versi tagihan berubah. Buka kembali pemeriksaan."))
        if (
            not isfinite(amount)
            or amount < 0
            or not isfinite(self.total)
            or self.total < 0
            or self.invoice_version < 1
        ):
            raise ValidationError(_("Nominal dan tagihan harus sah dan nonnegatif."))
        if result not in ("match", "review"):
            raise ValidationError(_("Pilih hasil pemeriksaan yang sah."))

        operations = self.env["mtj.order.operation"].sudo()
        previous_checks = operations.search_count(
            [
                ("order_id", "=", self.id),
                ("kind", "=", "payment"),
            ]
        )
        if previous_checks and not reason:
            raise ValidationError(
                _("Alasan koreksi atau pemeriksaan ulang wajib diisi.")
            )
        if result == "match" and amount != self.total:
            raise ValidationError(
                _("Hasil Sesuai mensyaratkan nominal sama dengan tagihan.")
            )

        values = {
            "payment_state": "needs_review",
            "verified_invoice_version": 0,
            "verified_amount": 0,
            "payment_received": self.payment_received or amount > 0,
        }
        if result == "match":
            values["payment_state"] = "verified"
            values["verified_invoice_version"] = version
            values["verified_amount"] = amount

        return self._save_operation(
            values,
            "payment",
            reference=reference,
            amount=amount,
            result=result,
            invoice_version=version,
            reason=reason,
        )

    def _request_exception(self, request_type, reason):
        self._check_actor("order_recorder", "fulfillment")
        self._lock()
        self._check_actor("order_recorder", "fulfillment")
        self._validate_exception(request_type)

        if not (reason or "").strip():
            raise ValidationError(_("Alasan usulan atau hambatan wajib diisi."))
        operations = self.env["mtj.order.operation"].sudo()
        pending_requests = operations.search(
            [
                ("order_id", "=", self.id),
                ("kind", "=", "request"),
                ("decision_ids", "=", False),
            ]
        )
        if pending_requests:
            raise ValidationError(_("Masih ada usulan yang menunggu keputusan."))

        return self._save_operation(
            {}, "request", request_type=request_type, reason=reason.strip()
        )

    def _validate_exception(self, request_type):
        self._check_open()
        allowed = REQUEST_STATES
        if (
            request_type not in allowed
            or self.order_state not in allowed[request_type]
            or self.fulfillment_stage == "handed_over"
        ):
            raise ValidationError(
                _("Usulan tidak sesuai keadaan pesanan atau barang sudah diserahkan.")
            )

    def _decide_exception(self, request, approve, reason, follow_up):
        self._check_actor("reviewer_order")
        self._lock()
        self._check_actor("reviewer_order")

        if request.order_id != self or request.kind != "request":
            raise ValidationError(_("Pilih usulan dari pesanan ini."))
        operations = self.env["mtj.order.operation"].sudo()
        existing_decisions = operations.search_count(
            [
                ("request_id", "=", request.id),
                ("kind", "=", "decision"),
            ]
        )
        if existing_decisions:
            raise ValidationError(_("Usulan sudah diputuskan."))

        self._validate_exception(request.request_type)
        if not (reason or "").strip():
            raise ValidationError(_("Alasan keputusan wajib diisi."))
        if self.payment_received and not (follow_up or "").strip():
            raise ValidationError(
                _("Catatan tindak lanjut pembayaran yang diterima wajib diisi.")
            )

        states = {
            "delay": "on_hold",
            "resume": "active",
            "cancel": "cancelled",
        }
        values = {}
        decision = "rejected"
        if approve:
            values["order_state"] = states[request.request_type]
            decision = "approved"

        return self._save_operation(
            values,
            "decision",
            reason=reason.strip(),
            request_id=request.id,
            request_type=request.request_type,
            decision=decision,
            follow_up=follow_up,
        )

    def _invoice_changed(self, before=None):
        """Lanjutan alur tagihan order.py: gugurkan verifikasi dan catat perubahan."""
        states = {order.id: order._snapshot() for order in self}
        notes = {order.id: order.invoice_change_approval_note or "" for order in self}
        result = super()._invoice_changed(before=before)
        for order in self:
            previous = states[order.id]
            if before and "total" in before:
                previous["total"] = before["total"]
            previous["invoice_version"] = order.invoice_version - 1
            if order.order_state == "draft":
                continue
            if order.verified_invoice_version or order.verified_amount:
                order._mtj_apply_state({"verified_invoice_version": 0, "verified_amount": 0})
            order.env["mtj.order.operation"]._append({
                "order_id": order.id,
                "kind": "bill_change",
                "reason": notes[order.id],
                "before_values": previous,
                "after_values": order._snapshot(),
                "invoice_version": order.invoice_version,
            })
        return result

    def action_open_operation(self):
        self.ensure_one()
        self.check_access_rights("read")
        self.check_access_rule("read")
        return {
            "type": "ir.actions.act_window",
            "name": _("Tindakan Pesanan"),
            "res_model": "mtj.order.operation.wizard",
            "view_mode": "form",
            "target": "new",
            "context": {"default_order_id": self.id},
        }


class OrderOperation(models.Model):
    _name = "mtj.order.operation"
    _description = "Catatan Pemeriksaan, Pemenuhan, dan Pengecualian"
    _order = "id desc"
    _rec_name = "name"

    name = fields.Char(string="Nama Catatan", compute="_compute_name", store=True)
    order_id = fields.Many2one(
        "mtj.order", string="Pesanan", required=True, ondelete="restrict", index=True
    )
    kind = fields.Selection(
        [
            ("reference", "Rujukan Bukti"),
            ("payment", "Pemeriksaan Pembayaran"),
            ("fulfillment", "Tahap Pemenuhan"),
            ("request", "Usulan Pengecualian"),
            ("decision", "Keputusan Pengecualian"),
            ("bill_change", "Perubahan Tagihan"),
        ],
        string="Tindakan",
        required=True,
    )
    actor_id = fields.Many2one(
        "res.users", string="Pelaku", required=True, ondelete="restrict"
    )
    occurred_at = fields.Datetime(string="Waktu", required=True)
    reference = fields.Char(string="Rujukan")
    amount = fields.Float(string="Nominal Diperiksa (Rp)", digits=(16, 2))
    invoice_version = fields.Integer(string="Versi Tagihan")
    result = fields.Selection(
        [("match", "Sesuai"), ("review", "Perlu pemeriksaan")], string="Hasil"
    )
    reason = fields.Text(string="Alasan")
    request_type = fields.Selection(REQUESTS, string="Jenis Usulan")
    request_id = fields.Many2one(
        "mtj.order.operation", string="Usulan Asal", ondelete="restrict"
    )
    decision_ids = fields.One2many(
        "mtj.order.operation", "request_id", string="Keputusan Usulan", readonly=True
    )
    decision = fields.Selection(
        [("approved", "Disetujui"), ("rejected", "Ditolak")], string="Keputusan"
    )
    follow_up = fields.Text(string="Tindak Lanjut Pembayaran")
    before_values = fields.Json(string="Keadaan Sebelumnya")
    after_values = fields.Json(string="Keadaan Terbaru")
    before_values_text = fields.Text(
        string="Keadaan Sebelumnya (JSON)", compute="_compute_values_text"
    )
    after_values_text = fields.Text(
        string="Keadaan Terbaru (JSON)", compute="_compute_values_text"
    )

    @api.depends("before_values", "after_values")
    def _compute_values_text(self):
        for event in self:
            event.before_values_text = json.dumps(
                event.before_values or {}, indent=2, ensure_ascii=False, sort_keys=True
            )
            event.after_values_text = json.dumps(
                event.after_values or {}, indent=2, ensure_ascii=False, sort_keys=True
            )

    @api.depends("order_id.number", "kind", "request_type", "reason")
    def _compute_name(self):
        labels = dict(self._fields["kind"].selection)
        for event in self:
            label = labels.get(event.kind)
            if event.kind == "request":
                label = dict(REQUESTS).get(event.request_type)
            reason = (event.reason or "").strip().replace("\n", " ")[:80]
            event.name = f"{event.order_id.number} · {label} · #{event.id}"
            if reason:
                event.name += f" · {reason}"

    @api.model
    def _append(self, values):
        event_values = dict(values)
        event_values["actor_id"] = self.env.uid
        event_values["occurred_at"] = fields.Datetime.now()
        return super(OrderOperation, self.sudo()).create(event_values)

    @api.model_create_multi
    def create(self, vals_list):
        raise AccessError(_("Catatan dibuat melalui tindakan pesanan."))

    def write(self, values):
        raise AccessError(_("Catatan operasi tidak dapat diubah."))

    def unlink(self):
        raise AccessError(_("Catatan operasi tidak dapat dihapus."))
