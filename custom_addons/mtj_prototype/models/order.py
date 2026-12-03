import hashlib
import json
import uuid
from decimal import Decimal, ROUND_HALF_UP
from math import isfinite
from psycopg2.errors import UniqueViolation

from odoo import _, api, Command, fields, models
from odoo.exceptions import AccessError, ValidationError


RECORDER_GROUP = "mtj_prototype.group_mtj_order_recorder"
ORDER_REVIEWER_GROUP = "mtj_prototype.group_mtj_reviewer_order"
ORDER_GROUPS = (RECORDER_GROUP, ORDER_REVIEWER_GROUP, "mtj_prototype.group_mtj_payment_reviewer", "mtj_prototype.group_mtj_fulfillment")
ADMIN_GROUP = "mtj_prototype.group_mtj_technical_admin"
INVOICE_FIELDS = {"customer_name", "wa_reference", "line_ids", "shipping_fee"}
ASSIGNMENT_FIELDS = {"payment_reviewer_id", "fulfillment_user_id", "coordinator_id"}


def _money(value):
    return int(Decimal(str(value or 0)).quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def _fingerprint(values):
    """Stable digest for an incoming request; excludes server generated state."""
    payload = {key: value for key, value in values.items() if key not in {
        "number", "request_fingerprint", "order_state", "payment_state",
        "fulfillment_stage", "invoice_version", "subtotal", "total",
        "create_uid", "create_date", "write_uid", "write_date",
    }}
    encoded = json.dumps(payload, sort_keys=True, ensure_ascii=False, default=str)
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


class Order(models.Model):
    _name = "mtj.order"
    _description = "Pesanan WhatsApp Uji"
    _order = "create_date desc, id desc"
    _rec_name = "number"
    _mtj_audit_scope = "order"

    number = fields.Char(string="Nomor Pesanan", required=True, readonly=True, copy=False, index=True, default="New")
    request_key = fields.Char(string="Kunci Permintaan", required=True, readonly=True, copy=False, index=True, default=lambda self: str(uuid.uuid4()))
    request_fingerprint = fields.Char(readonly=True, copy=False)
    customer_name = fields.Char(string="Pelanggan Uji")
    wa_reference = fields.Char(string="Rujukan WhatsApp", index=True)
    recorder_id = fields.Many2one("res.users", string="Pencatat", required=True, readonly=True, default=lambda self: self.env.user, index=True, ondelete="restrict")
    assignment_id = fields.Many2one("mtj.account.assignment", string="Penugasan Pencatat", readonly=True, ondelete="restrict")
    line_ids = fields.One2many("mtj.order.line", "order_id", string="Barang")
    shipping_fee = fields.Float(string="Ongkir (Rp)", required=True, default=0, digits=(16, 2))
    subtotal = fields.Float(string="Subtotal Barang (Rp)", compute="_compute_amounts", store=True, readonly=True, digits=(16, 0))
    total = fields.Float(string="Total (Rp)", compute="_compute_amounts", store=True, readonly=True, digits=(16, 0))
    invoice_version = fields.Integer(string="Versi Tagihan", required=True, default=1, readonly=True)
    order_state = fields.Selection([
        ("draft", "Draf"), ("active", "Aktif"), ("on_hold", "Tertunda"),
        ("cancelled", "Batal"), ("done", "Selesai"),
    ], string="Status Pesanan", required=True, default="draft", readonly=True, index=True)
    payment_state = fields.Selection([
        ("unverified", "Belum diverifikasi"), ("verified", "Terverifikasi"),
        ("needs_review", "Perlu pemeriksaan"),
    ], string="Status Pembayaran", required=True, default="unverified", readonly=True, index=True)
    fulfillment_stage = fields.Selection([
        ("waiting", "Menunggu"), ("prepared", "Disiapkan"), ("checked", "Diperiksa"),
        ("ready", "Siap diserahkan"), ("handed_over", "Diserahkan"),
    ], string="Tahap Pemenuhan", required=True, default="waiting", readonly=True, index=True)
    invoice_change_approved_version = fields.Integer(readonly=True, copy=False)
    invoice_change_approval_note = fields.Text(string="Catatan Koordinator Tagihan", readonly=True, copy=False)
    invoice_change_approved_by = fields.Many2one("res.users", readonly=True, copy=False, ondelete="restrict")
    invoice_change_approved_at = fields.Datetime(readonly=True, copy=False)
    
    mtj_can_edit_invoice = fields.Boolean(compute="_compute_mtj_permissions")
    mtj_can_edit_assignment = fields.Boolean(compute="_compute_mtj_permissions")
    mtj_invoice_approval_pending = fields.Boolean(compute="_compute_mtj_permissions")

    _sql_constraints = [
        ("number_unique", "UNIQUE(number)", "Nomor pesanan sudah digunakan."),
        ("request_key_unique", "UNIQUE(request_key)", "Kunci permintaan sudah digunakan."),
        ("request_key_nonempty", "CHECK(request_key <> '')", "Kunci permintaan wajib diisi."),
    ]

    @api.depends_context("uid")
    @api.depends("recorder_id", "order_state", "fulfillment_stage", "invoice_version",
                 "invoice_change_approved_version")
    def _compute_mtj_permissions(self):
        user = self.env.user
        is_recorder = user.has_group(RECORDER_GROUP)
        is_admin = user.has_group(ADMIN_GROUP)
        for order in self:
            own = is_recorder and order.recorder_id == user
            order.mtj_can_edit_invoice = own and order.order_state in ("draft", "active")
            order.mtj_can_edit_assignment = (own or is_admin) and order.order_state not in ("cancelled", "done")
            order.mtj_invoice_approval_pending = (
                order.order_state == "active"
                and order.fulfillment_stage in ("prepared", "checked", "ready")
                and order.invoice_change_approved_version != order.invoice_version
            )

    @api.depends("line_ids.quantity", "line_ids.unit_price", "shipping_fee")
    def _compute_amounts(self):
        for order in self:
            raw_subtotal = sum(Decimal(str(line.quantity or 0)) * Decimal(str(line.unit_price or 0)) for line in order.line_ids)
            order.subtotal = float(raw_subtotal)
            order.total = _money(raw_subtotal + Decimal(str(order.shipping_fee or 0)))

    @api.onchange("shipping_fee")
    def _onchange_shipping_fee(self):
        if not isfinite(self.shipping_fee or 0) or self.shipping_fee < 0:
            return {"warning": {
                "title": _("Ongkir tidak valid"),
                "message": _("Ongkir harus nol atau lebih. Perbaiki nilai sebelum menyimpan."),
                "type": "notification",
            }}

    @api.constrains("shipping_fee")
    def _check_shipping_fee(self):
        for order in self:
            if not isfinite(order.shipping_fee) or order.shipping_fee < 0:
                raise ValidationError(_("Ongkir harus nol atau lebih."))

    @api.model_create_multi
    def create(self, vals_list):
        if not self.env.is_superuser() and not self.env.user.has_group(RECORDER_GROUP):
            raise AccessError(_("Hanya Pencatat Pesanan yang dapat membuat pesanan."))
        created = self.browse()
        for incoming in vals_list:
            values = dict(incoming)
            key = (values.get("request_key") or str(uuid.uuid4())).strip()
            values["request_key"] = key
            values.setdefault("recorder_id", self.env.uid)
            values.setdefault("customer_name", "")
            values.setdefault("wa_reference", "")
            values.setdefault("shipping_fee", 0)
            values.setdefault("line_ids", [])
            if values["recorder_id"] != self.env.uid and not self.env.is_superuser():
                raise AccessError(_("Pencatat harus merupakan pengguna yang sedang masuk."))
            assignment = self.env["mtj.account.assignment"].sudo().search([("user_id", "=", values["recorder_id"])], limit=1)
            if assignment:
                values["assignment_id"] = assignment.id
            digest = _fingerprint(values)
            existing = self.search([("request_key", "=", key)], limit=1)
            if existing:
                if existing.request_fingerprint != digest:
                    raise ValidationError(_("Kunci permintaan ini sudah dipakai dengan isi berbeda."))
                created |= existing
                continue
            if values.get("number", "New") == "New":
                values["number"] = self.env["ir.sequence"].next_by_code("mtj.order") or "New"
            values["request_fingerprint"] = digest
            try:
                with self.env.cr.savepoint():
                    record = super(Order, self.with_context(mtj_invoice_write=True)).create([values])
            except UniqueViolation:
                existing = self.search([("request_key", "=", key)], limit=1)
                if not existing or existing.request_fingerprint != digest:
                    raise ValidationError(_("Nomor atau kunci permintaan bertabrakan dengan data lain."))
                created |= existing
                continue
            created |= record
            self.env["mtj.audit.event"]._record(record, "Buat draf pesanan", new_values=record._audit_values())
        return created

    def write(self, values):
        forbidden = {"number", "request_key", "request_fingerprint", "recorder_id", "assignment_id",
                     "subtotal", "total", "invoice_version", "order_state", "payment_state", "fulfillment_stage",
                     "invoice_change_approved_version", "invoice_change_approval_note",
                     "invoice_change_approved_by", "invoice_change_approved_at"}
        if forbidden & values.keys():
            raise AccessError(_("Kolom identitas, status, dan nilai hitungan dikelola oleh tindakan server."))
        if set(values) - INVOICE_FIELDS - ASSIGNMENT_FIELDS:
            raise AccessError(_("Kolom pesanan tidak dapat diubah langsung."))
        assignment_values = {key: values[key] for key in values if key in ASSIGNMENT_FIELDS}
        values = {key: values[key] for key in values if key not in ASSIGNMENT_FIELDS}
        if assignment_values:
            self._write_assignment(assignment_values)
        if not values:
            return True
        for order in self:
            order._check_recorder_or_admin()
            if order.order_state not in ("draft", "active"):
                raise ValidationError(_("Pesanan tertunda atau selesai tidak dapat diubah."))
            order._check_invoice_edit_allowed()
            before = order._invoice_snapshot()
            super(Order, order.with_context(mtj_invoice_write=True)).write(values)
            after = order._invoice_snapshot()
            if before != after:
                order._invoice_changed(before=before)
        return True

    def _write_assignment(self, values):
        for order in self:
            order._check_recorder_or_admin()
            order.check_access_rule("read")
            if order.order_state in ("cancelled", "done"):
                raise ValidationError(_("Penugasan pesanan Batal atau Selesai tidak dapat diubah."))
            old = {field: order[field].id for field in values}
            super(Order, order.sudo()).write(values)
            self.env["mtj.audit.event"]._record(
                order, "Ubah penugasan pesanan", old_values=old,
                new_values={field: order[field].id for field in values},
            )

    @api.model
    def _mtj_state_fields(self):
        return {"order_state", "payment_state", "fulfillment_stage"}

    def _mtj_apply_state(self, values):
        unexpected = set(values) - self._mtj_state_fields()
        if unexpected:
            raise AccessError(_("Kolom berikut tidak dapat ditulis sebagai status: %s") % ", ".join(sorted(unexpected)))
        if values:
            super(Order, self.sudo()).write(values)
        return True

    def _check_recorder_or_admin(self):
        self.ensure_one()
        if self.env.is_superuser() or self.env.user.has_group(ADMIN_GROUP):
            return
        if not self.env.user.has_group(RECORDER_GROUP) or self.recorder_id != self.env.user:
            raise AccessError(_("Pesanan hanya dapat diubah oleh pencatatnya atau Administrator Teknis Uji."))

    def _invoice_snapshot(self):
        self.ensure_one()
        return {
            "customer_name": self.customer_name,
            "wa_reference": self.wa_reference,
            "lines": [{"product_id": line.product_id.id, "sku": line.sku_snapshot,
                       "product_name": line.product_name_snapshot, "uom_id": line.uom_id.id,
                       "uom_name": line.uom_name_snapshot, "quantity": line.quantity,
                       "unit_price": line.unit_price, "subtotal": line.subtotal}
                      for line in self.line_ids.sorted("id")],
            "shipping_fee": self.shipping_fee,
            "subtotal": self.subtotal,
            "total": self.total,
        }

    def _audit_values(self):
        self.ensure_one()
        return {"number": self.number, "order_state": self.order_state,
                "invoice_version": self.invoice_version, "total": self.total}

    def _invoice_changed(self, before=None):
        """Integration point shared by order and line edits to the invoice."""
        for order in self:
            order._check_recorder_or_admin()
            if order.order_state not in ("draft", "active"):
                raise ValidationError(_("Tagihan pesanan tertunda atau selesai tidak dapat diubah."))
            old = before or order._invoice_snapshot()
            updates = {"invoice_version": order.invoice_version + 1,
                       "invoice_change_approved_version": False,
                       "invoice_change_approval_note": False,
                       "invoice_change_approved_by": False,
                       "invoice_change_approved_at": False}
            reason = order.invoice_change_approval_note or None
            if order.payment_state == "verified":
                updates["payment_state"] = "needs_review"
            super(Order, order).write(updates)
            self.env["mtj.audit.event"]._record(
                order, "Ubah rincian tagihan", old_values=old,
                new_values={**order._invoice_snapshot(), "invoice_version": order.invoice_version},
                reason=reason,
            )

    def _check_invoice_edit_allowed(self):
        self.ensure_one()
        if self.fulfillment_stage in ("prepared", "checked", "ready", "handed_over"):
            if self.invoice_change_approved_version != self.invoice_version or not self.invoice_change_approval_note:
                raise ValidationError(_("Perubahan tagihan setelah penyiapan dimulai memerlukan catatan Koordinator Pesanan."))

    def action_approve_invoice_change(self, note=None):
        self.ensure_one()
        if not self.env.is_superuser() and not self.env.user.has_group(ORDER_REVIEWER_GROUP):
            raise AccessError(_("Persetujuan perubahan tagihan memerlukan Koordinator atau Peninjau lingkup Pesanan."))
        self.check_access_rights("read")
        self.check_access_rule("read")
        if note is None:
            return {
                "type": "ir.actions.act_window",
                "name": _("Setujui Perubahan Tagihan"),
                "res_model": "mtj.order.invoice.approval.wizard",
                "view_mode": "form",
                "target": "new",
                "context": {"default_order_id": self.id},
            }
        note = (note or "").strip()
        if not note:
            raise ValidationError(_("Catatan Koordinator wajib diisi."))
        if self.order_state != "active" or self.fulfillment_stage not in ("prepared", "checked", "ready"):
            raise ValidationError(_("Persetujuan hanya diperlukan pada pesanan Aktif yang sudah mulai disiapkan."))
        super(Order, self.sudo()).write({
            "invoice_change_approved_version": self.invoice_version,
            "invoice_change_approval_note": note,
            "invoice_change_approved_by": self.env.uid,
            "invoice_change_approved_at": fields.Datetime.now(),
        })
        return True

    def action_activate(self):
        self.ensure_one()
        self._check_recorder_or_admin()
        if self.order_state != "draft":
            raise ValidationError(_("Hanya pesanan Draf yang dapat diaktifkan."))
        self._validate_for_activation()
        old = self._audit_values()
        super(Order, self).write({"order_state": "active", "fulfillment_stage": "waiting"})
        self.env["mtj.audit.event"]._record(self, "Aktifkan pesanan", old_values=old, new_values=self._audit_values())
        return {
            "type": "ir.actions.client",
            "tag": "display_notification",
            "params": {
                "title": _("Pesanan berhasil diaktifkan"),
                "message": _("Pesanan %s sekarang berstatus Aktif dan menunggu pemenuhan.") % self.number,
                "type": "success",
                "sticky": False,
            },
        }

    def action_open_add_line(self):
        self.ensure_one()
        self._check_recorder_or_admin()
        if self.order_state not in ("draft", "active"):
            raise ValidationError(_("Barang hanya dapat ditambahkan pada Draf atau pesanan Aktif."))
        self._check_invoice_edit_allowed()
        return {
            "type": "ir.actions.act_window",
            "name": _("Tambah Barang"),
            "res_model": "mtj.order.line.wizard",
            "view_mode": "form",
            "target": "new",
            "context": {"default_order_id": self.id},
        }

    def _validate_for_activation(self):
        self.ensure_one()
        if not (self.customer_name or "").strip() or not (self.wa_reference or "").strip():
            raise ValidationError(_("Pelanggan uji dan rujukan WhatsApp wajib diisi."))
        if not self.line_ids:
            raise ValidationError(_("Tambahkan minimal satu barang sebelum mengaktifkan pesanan."))
        if not isfinite(self.shipping_fee) or self.shipping_fee < 0:
            raise ValidationError(_("Ongkir harus berupa angka nonnegatif."))
        if not self.recorder_id or not self.recorder_id.active:
            raise ValidationError(_("Petugas pesanan wajib merupakan akun aktif."))
        for line in self.line_ids:
            line._validate_values()

    @api.model
    def _search_domain_for_user(self):
        if self.env.is_superuser() or self.env.user.has_group(ADMIN_GROUP) or any(self.env.user.has_group(group) for group in ORDER_GROUPS if group != RECORDER_GROUP):
            return []
        return [("recorder_id", "=", self.env.uid)]


class OrderLine(models.Model):
    _name = "mtj.order.line"
    _description = "Baris Pesanan Uji"
    _order = "id"

    order_id = fields.Many2one("mtj.order", required=True, ondelete="cascade", index=True)
    product_id = fields.Many2one("mtj.product", string="Produk", required=True, ondelete="restrict", domain=[("active", "=", True)])
    sku_snapshot = fields.Char(string="SKU", readonly=True)
    product_name_snapshot = fields.Char(string="Nama Produk", readonly=True)
    uom_id = fields.Many2one("uom.uom", string="Satuan", required=True, ondelete="restrict")
    uom_name_snapshot = fields.Char(string="Nama Satuan", readonly=True)
    quantity = fields.Float(string="Kuantitas", required=True, default=1, digits=(16, 3))
    unit_price = fields.Float(string="Harga Satuan (Rp)", required=True, digits=(16, 2))
    subtotal = fields.Float(string="Subtotal (Rp)", compute="_compute_subtotal", store=True, readonly=True, digits=(16, 2))

    @api.depends("quantity", "unit_price")
    def _compute_subtotal(self):
        for line in self:
            line.subtotal = line.quantity * line.unit_price

    @api.onchange("product_id")
    def _onchange_product_id(self):
        """Show the chosen product identity and a suggested catalog price immediately."""
        for line in self:
            if line.product_id:
                line.uom_id = line.product_id.uom_id
                line.sku_snapshot = line.product_id.sku
                line.product_name_snapshot = line.product_id.name
                line.uom_name_snapshot = line.product_id.uom_id.display_name
                line.unit_price = line.product_id.sample_price

    @api.onchange("quantity")
    def _onchange_quantity(self):
        if self.quantity is not None and (not isfinite(self.quantity) or self.quantity <= 0):
            return {"warning": {
                "title": _("Kuantitas tidak valid"),
                "message": _("Kuantitas harus lebih besar dari nol. Perbaiki nilai sebelum menyimpan."),
                "type": "notification",
            }}

    @api.onchange("unit_price")
    def _onchange_unit_price(self):
        if self.unit_price and (not isfinite(self.unit_price) or self.unit_price < 0):
            return {"warning": {
                "title": _("Harga satuan tidak valid"),
                "message": _("Harga satuan harus nol atau lebih. Perbaiki nilai sebelum menyimpan."),
                "type": "notification",
            }}

    @api.model_create_multi
    def create(self, vals_list):
        self._check_parent_changes(vals_list)
        parent_ids = {values.get("order_id") for values in vals_list if values.get("order_id")}
        parents = self.env["mtj.order"].browse(parent_ids)
        before = {order.id: order._invoice_snapshot() for order in parents}
        normalized = []
        for original in vals_list:
            values = dict(original)
            product = self.env["mtj.product"].browse(values.get("product_id")).exists()
            if product:
                product._check_available_for_new_transaction()
                values.update({"uom_id": product.uom_id.id, "sku_snapshot": product.sku,
                               "product_name_snapshot": product.name,
                               "uom_name_snapshot": product.uom_id.display_name})
            normalized.append(values)
        records = super().create(normalized)
        records._check_invoice_state()
        records._validate_values()
        if not self.env.context.get("mtj_invoice_write"):
            for order in records.mapped("order_id"):
                order._invoice_changed(before=before.get(order.id))
        return records

    def write(self, values):
        if set(values) - {"product_id", "quantity", "unit_price"}:
            raise AccessError(_("Rincian baris pesanan hanya dapat diubah melalui kolom produk, kuantitas, dan harga."))
        self._check_parent_changes()
        success = True
        for line in self:
            product = self.env["mtj.product"].browse(values.get("product_id", line.product_id.id)).exists()
            updates = dict(values)
            if product:
                product._check_available_for_new_transaction()
                updates.update({"uom_id": product.uom_id.id, "sku_snapshot": product.sku,
                                "product_name_snapshot": product.name,
                                "uom_name_snapshot": product.uom_id.display_name})
            before = line.order_id._invoice_snapshot()
            result = super(OrderLine, line.with_context(mtj_invoice_write=True)).write(updates)
            line._validate_values()
            if before != line.order_id._invoice_snapshot() and not self.env.context.get("mtj_invoice_write"):
                line.order_id._invoice_changed(before=before)
            success = success and result
        return success

    def unlink(self):
        if not self.env.is_superuser():
            user = self.env.user
            for order in self.mapped("order_id"):
                if not user.has_group(RECORDER_GROUP) or order.recorder_id != user:
                    raise AccessError(_("Baris pesanan hanya dapat dihapus oleh Pencatat pesanan tersebut."))
        self._check_parent_changes()
        for order in self.mapped("order_id"):
            if order.order_state == "active" and not (order.line_ids - self):
                raise ValidationError(_("Pesanan Aktif harus memiliki minimal satu barang."))
        snapshots = {order.id: order._invoice_snapshot() for order in self.mapped("order_id")}
        orders = self.mapped("order_id")
        result = super().unlink()
        if not self.env.context.get("mtj_invoice_write"):
            for order in orders:
                order._invoice_changed(before=snapshots[order.id])
        return result

    def _check_parent_changes(self, vals_list=None):
        if vals_list:
            parent_ids = {values.get("order_id") for values in vals_list if values.get("order_id")}
            orders = self.env["mtj.order"].browse(parent_ids)
        else:
            orders = self.mapped("order_id")
        for order in orders:
            order._check_recorder_or_admin()
            order._check_invoice_edit_allowed()
            if order.order_state not in ("draft", "active"):
                raise ValidationError(_("Baris pesanan hanya dapat diubah pada Draf atau pesanan Aktif."))

    def _check_invoice_state(self):
        for line in self:
            line.order_id._check_recorder_or_admin()
            if line.order_id.order_state not in ("draft", "active"):
                raise ValidationError(_("Baris pesanan hanya dapat diubah pada Draf atau pesanan Aktif."))

    def _validate_values(self):
        for line in self:
            if not line.product_id or not line.uom_id or line.uom_id != line.product_id.uom_id:
                raise ValidationError(_("Setiap barang harus memakai satuan acuan produk yang dikenali."))
            if not isfinite(line.quantity) or line.quantity <= 0:
                raise ValidationError(_("Kuantitas harus lebih besar dari nol."))
            if not isfinite(line.unit_price) or line.unit_price < 0:
                raise ValidationError(_("Harga satuan harus berupa angka nonnegatif."))


class OrderLineWizard(models.TransientModel):
    _name = "mtj.order.line.wizard"
    _description = "Tambah Barang ke Pesanan"

    order_id = fields.Many2one("mtj.order", string="Pesanan", required=True, readonly=True, ondelete="cascade")
    product_id = fields.Many2one(
        "mtj.product", string="Cari dan pilih produk", required=True,
        domain=[("active", "=", True)], ondelete="restrict",
    )
    sku = fields.Char(string="SKU", readonly=True)
    product_name = fields.Char(string="Nama Produk", readonly=True)
    uom_id = fields.Many2one("uom.uom", string="Satuan Acuan", readonly=True)
    quantity = fields.Float(string="Kuantitas", required=True, default=1, digits=(16, 3))
    unit_price = fields.Float(string="Harga Satuan (Rp)", required=True, digits=(16, 2))
    subtotal = fields.Float(string="Jumlah Baris (Rp)", compute="_compute_subtotal", digits=(16, 2))

    @api.depends("quantity", "unit_price")
    def _compute_subtotal(self):
        for wizard in self:
            wizard.subtotal = wizard.quantity * wizard.unit_price

    @api.onchange("product_id")
    def _onchange_product_id(self):
        if self.product_id:
            self.product_id._check_available_for_new_transaction()
            self.sku = self.product_id.sku
            self.product_name = self.product_id.name
            self.uom_id = self.product_id.uom_id
            self.unit_price = self.product_id.sample_price

    @api.onchange("quantity")
    def _onchange_quantity(self):
        if self.quantity is not None and (not isfinite(self.quantity) or self.quantity <= 0):
            return {"warning": {
                "title": _("Kuantitas tidak valid"),
                "message": _("Kuantitas harus lebih besar dari nol."),
                "type": "notification",
            }}

    @api.onchange("unit_price")
    def _onchange_unit_price(self):
        if self.unit_price is not None and (not isfinite(self.unit_price) or self.unit_price < 0):
            return {"warning": {
                "title": _("Harga satuan tidak valid"),
                "message": _("Harga satuan harus nol atau lebih."),
                "type": "notification",
            }}

    def action_add_line(self):
        self.ensure_one()
        order = self.order_id
        order.check_access_rights("read")
        order.check_access_rule("read")
        order._check_recorder_or_admin()
        if order.order_state not in ("draft", "active"):
            raise ValidationError(_("Barang hanya dapat ditambahkan pada Draf atau pesanan Aktif."))
        order._check_invoice_edit_allowed()
        self.product_id._check_available_for_new_transaction()
        order.write({"line_ids": [Command.create({
            "product_id": self.product_id.id,
            "quantity": self.quantity,
            "unit_price": self.unit_price,
        })]})
        return order.get_formview_action()
