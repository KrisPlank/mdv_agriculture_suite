from collections import defaultdict

from odoo import Command, _, api, fields, models
from odoo.exceptions import UserError, ValidationError


class AgriFeedPurchase(models.Model):
    _name = 'mdv.agri.feed.purchase'
    _description = 'Feed Purchase'
    _rec_name = 'invoice_number'
    _order = 'delivered_date desc, id desc'
    _check_company_auto = True

    vendor_id = fields.Many2one('res.partner', string='Vendor', required=True)
    invoice_number = fields.Char('Vendor Invoice Number', required=True, copy=False)
    billing_date = fields.Date(required=True, default=fields.Date.context_today)
    delivered_date = fields.Date(required=True, default=fields.Date.context_today, index=True)
    company_id = fields.Many2one('res.company', required=True, default=lambda self: self.env.company,
                                 index=True)
    currency_id = fields.Many2one(related='company_id.currency_id')
    tax_ids = fields.Many2many(
        'account.tax', string='Tax', check_company=True,
        domain="[('type_tax_use', '=', 'purchase'), '|', ('company_id', '=', False), ('company_id', '=', company_id)]",
    )
    line_ids = fields.One2many('mdv.agri.feed.purchase.line', 'purchase_id', string='Feed Lines', copy=False)
    bill_id = fields.Many2one('account.move', string='Vendor Bill', readonly=True, copy=False)
    purchase_order_id = fields.Many2one('purchase.order', 'Purchase Order', readonly=True, copy=False)
    state = fields.Selection([('draft', 'Draft'), ('recorded', 'Recorded')], default='draft', required=True,
                             copy=False, index=True)
    amount_total = fields.Monetary(compute='_compute_amount_total', currency_field='currency_id')

    @api.depends('line_ids.subtotal')
    def _compute_amount_total(self):
        for purchase in self:
            purchase.amount_total = sum(purchase.line_ids.mapped('subtotal'))

    def write(self, vals):
        if self.filtered(lambda purchase: purchase.state == 'recorded'):
            raise UserError(_('Recorded feed purchases are locked.'))
        if vals.get('state') not in (None, 'draft'):
            raise UserError(_('Use Record Feed and Create Bill to record a feed purchase.'))
        return super().write(vals)

    def unlink(self):
        if self.filtered(lambda purchase: purchase.state == 'recorded'):
            raise UserError(_('Recorded feed purchases cannot be deleted.'))
        return super().unlink()

    def action_record_purchase(self):
        self.ensure_one()
        if self.state != 'draft':
            raise UserError(_('This feed purchase has already been recorded.'))
        if not self.line_ids:
            raise UserError(_('Add at least one feed line before recording the purchase.'))
        if any(line.herd_id.status != 'active' for line in self.line_ids):
            raise UserError(_('Feed can only be received for active herds and flocks.'))

        warehouses = self.line_ids.mapped('herd_id.farm_id.warehouse_id')
        if len(warehouses) != 1:
            raise UserError(_('All feed lines in one purchase must use the same warehouse.'))
        warehouse = warehouses[0]
        if not warehouse.in_type_id:
            raise UserError(_('The warehouse needs an incoming shipment operation type.'))

        purchase_lines = []
        price_totals = defaultdict(lambda: [0.0, 0.0, None, None])
        for line in self.line_ids:
            product = line.product_id
            herd = line.herd_id
            company = line.company_id
            location = herd._get_feed_location()
            if not location._child_of(warehouse.lot_stock_id):
                raise UserError(_('Each herd feed bin must be inside the purchase warehouse stock location.'))
            if not product.purchase_ok:
                raise UserError(_('Product %s is not enabled for purchase.', product.display_name))
            purchase_line = {
                'name': _('%(product)s for %(herd)s', product=product.display_name, herd=herd.display_name),
                'product_id': product.id,
                'product_qty': line.quantity,
                'product_uom_id': line.uom_id.id,
                'price_unit': line.unit_price,
                'date_planned': fields.Datetime.to_datetime(self.delivered_date),
                'tax_ids': [Command.set(self.tax_ids.ids)],
                'location_final_id': location.id,
            }
            if herd.analytic_account_id:
                purchase_line['analytic_distribution'] = {str(herd.analytic_account_id.id): 100}
            purchase_lines.append(Command.create(purchase_line))

            price_key = (product.id, company.id)
            price_total = price_totals[price_key]
            price_total[0] += line.quantity * line.unit_price
            price_total[1] += line.quantity
            price_total[2] = product
            price_total[3] = company

        order = self.env['purchase.order'].create({
            'partner_id': self.vendor_id.id,
            'partner_ref': self.invoice_number,
            'company_id': self.company_id.id,
            'currency_id': self.currency_id.id,
            'origin': self.invoice_number,
            'picking_type_id': warehouse.in_type_id.id,
            'order_line': purchase_lines,
        })
        order.button_confirm()

        for total_cost, total_quantity, product, company in price_totals.values():
            product.with_company(company).sudo().standard_price = total_cost / total_quantity

        pickings = order.picking_ids.filtered(lambda picking: picking.state not in ('done', 'cancel'))
        if not pickings:
            raise UserError(_('The purchase order did not create an incoming receipt for the feed.'))
        for picking in pickings:
            moves = picking.move_ids.filtered(lambda move: move.state not in ('done', 'cancel'))
            moves._action_assign()
            for move in moves:
                move.quantity = move.product_uom_qty
                move.picked = True
            moves._action_done()

        order.action_create_invoice()
        bill = order.invoice_ids.sorted('id')[-1:]
        if not bill:
            raise UserError(_('The purchase order did not create a vendor bill.'))
        bill.write({'invoice_date': self.billing_date, 'ref': self.invoice_number})

        self.env['mdv.agri.cost.line'].create([{
            'name': _('Feed: %(product)s (%(invoice)s)', product=line.product_id.display_name,
                      invoice=self.invoice_number),
            'date': self.delivered_date,
            'cost_type': 'feed',
            'herd_id': line.herd_id.id,
            'farm_id': line.herd_id.farm_id.id,
            'company_id': line.company_id.id,
            'product_id': line.product_id.id,
            'quantity': line.quantity,
            'unit_label': line.uom_id.name,
            'unit_cost': line.unit_price,
            'amount': line.subtotal,
        } for line in self.line_ids])

        super(AgriFeedPurchase, self).write({
            'purchase_order_id': order.id,
            'bill_id': bill.id,
            'state': 'recorded',
        })
        return {
            'type': 'ir.actions.act_window',
            'name': _('Purchase Order'),
            'res_model': 'purchase.order',
            'res_id': order.id,
            'view_mode': 'form',
        }

    def action_view_purchase_order(self):
        self.ensure_one()
        if not self.purchase_order_id:
            raise UserError(_('This feed purchase has no purchase order yet.'))
        return {
            'type': 'ir.actions.act_window',
            'res_model': 'purchase.order',
            'res_id': self.purchase_order_id.id,
            'view_mode': 'form',
        }

    def action_view_bill(self):
        self.ensure_one()
        if not self.bill_id:
            raise UserError(_('This feed purchase has no vendor bill yet.'))
        return {
            'type': 'ir.actions.act_window',
            'res_model': 'account.move',
            'res_id': self.bill_id.id,
            'view_mode': 'form',
        }


class AgriFeedPurchaseLine(models.Model):
    _name = 'mdv.agri.feed.purchase.line'
    _description = 'Feed Purchase Line'
    _order = 'id'
    _check_company_auto = True

    purchase_id = fields.Many2one('mdv.agri.feed.purchase', required=True, ondelete='cascade', index=True)
    company_id = fields.Many2one(related='purchase_id.company_id', store=True, index=True)
    currency_id = fields.Many2one(related='purchase_id.currency_id')
    delivered_date = fields.Date(related='purchase_id.delivered_date', store=True, index=True)
    vendor_id = fields.Many2one(related='purchase_id.vendor_id', store=True)
    invoice_number = fields.Char(related='purchase_id.invoice_number', store=True)
    bill_id = fields.Many2one(related='purchase_id.bill_id')
    farm_id = fields.Many2one(related='herd_id.farm_id', store=True, index=True)
    herd_id = fields.Many2one('mdv.agri.herd', required=True, ondelete='restrict', check_company=True,
                              domain="[('company_id', '=', company_id)]")
    product_id = fields.Many2one('product.product', required=True, check_company=True,
                                 domain="[('is_storable', '=', True), ('purchase_ok', '=', True)]")
    quantity = fields.Float('Amount', required=True, digits='Product Unit')
    uom_id = fields.Many2one(related='product_id.uom_id')
    unit_price = fields.Monetary('Unit Price', required=True, currency_field='currency_id')
    subtotal = fields.Monetary(compute='_compute_subtotal', store=True, currency_field='currency_id')
    consumption_ids = fields.One2many('mdv.agri.feed.log', 'feed_purchase_line_id', string='Consumption')
    consumed_quantity = fields.Float(compute='_compute_consumed_quantity', digits='Product Unit')
    remaining_quantity = fields.Float(compute='_compute_consumed_quantity', digits='Product Unit')
    purchase_state = fields.Selection(related='purchase_id.state')

    @api.depends('quantity', 'consumption_ids.quantity', 'consumption_ids.state')
    def _compute_consumed_quantity(self):
        for line in self:
            line.consumed_quantity = sum(
                line.consumption_ids.filtered(lambda log: log.state == 'done').mapped('quantity'))
            line.remaining_quantity = max(0.0, line.quantity - line.consumed_quantity)

    def action_open_consumption_wizard(self):
        self.ensure_one()
        if self.purchase_state != 'recorded':
            raise UserError(_('Record the feed purchase before consuming this line.'))
        if self.herd_id.status != 'active':
            raise UserError(_('Feed can only be consumed by an active herd or flock.'))
        if self.remaining_quantity <= 0:
            raise UserError(_('This feed line has no remaining quantity to consume.'))
        return {
            'type': 'ir.actions.act_window',
            'name': _('Consume %(product)s', product=self.product_id.display_name),
            'res_model': 'mdv.agri.feed.consume.wizard',
            'view_mode': 'form',
            'target': 'new',
            'context': {
                'default_feed_purchase_line_id': self.id,
                'default_return_to_herd_form': self.env.context.get('return_to_herd_form', False),
            },
        }

    @api.depends('quantity', 'unit_price')
    def _compute_subtotal(self):
        for line in self:
            line.subtotal = line.quantity * line.unit_price

    @api.onchange('product_id')
    def _onchange_product_id(self):
        for line in self:
            if line.product_id:
                company = line.purchase_id.company_id or self.env.company
                line.unit_price = line.product_id.with_company(company).standard_price

    @api.constrains('quantity', 'unit_price')
    def _check_amounts(self):
        for line in self:
            if line.quantity <= 0 or line.unit_price < 0:
                raise ValidationError(_('Feed amount must be positive and unit price cannot be negative.'))

    @api.model_create_multi
    def create(self, vals_list):
        purchase_ids = [vals.get('purchase_id') for vals in vals_list]
        if self.env['mdv.agri.feed.purchase'].browse(purchase_ids).filtered(
                lambda purchase: purchase.state != 'draft'):
            raise UserError(_('Lines cannot be added to a recorded feed purchase.'))
        return super().create(vals_list)

    def write(self, vals):
        if self.filtered(lambda line: line.purchase_id.state == 'recorded'):
            raise UserError(_('Lines on a recorded feed purchase are locked.'))
        return super().write(vals)

    def unlink(self):
        if self.filtered(lambda line: line.purchase_id.state == 'recorded'):
            raise UserError(_('Lines on a recorded feed purchase cannot be deleted.'))
        return super().unlink()