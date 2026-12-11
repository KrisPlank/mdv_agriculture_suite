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

        invoice_lines = []
        stock_groups = {}
        price_totals = defaultdict(lambda: [0.0, 0.0, None, None])
        for line in self.line_ids:
            product = line.product_id
            herd = line.herd_id
            company = line.company_id
            location = herd.farm_id._get_consumption_location()
            invoice_line = {
                'product_id': product.id,
                'name': _('%(product)s for %(herd)s', product=product.display_name, herd=herd.display_name),
                'quantity': line.quantity,
                'price_unit': line.unit_price,
                'tax_ids': [Command.set(self.tax_ids.ids)],
            }
            if herd.analytic_account_id:
                invoice_line['analytic_distribution'] = {str(herd.analytic_account_id.id): 100}
            invoice_lines.append(Command.create(invoice_line))

            stock_key = (product.id, location.id, company.id)
            if stock_key not in stock_groups:
                stock_groups[stock_key] = {
                    'product': product,
                    'location': location,
                    'company': company,
                    'quantity': 0.0,
                }
            stock_groups[stock_key]['quantity'] += line.quantity

            price_key = (product.id, company.id)
            price_total = price_totals[price_key]
            price_total[0] += line.quantity * line.unit_price
            price_total[1] += line.quantity
            price_total[2] = product
            price_total[3] = company

        bill = self.env['account.move'].create({
            'move_type': 'in_invoice',
            'partner_id': self.vendor_id.id,
            'company_id': self.company_id.id,
            'invoice_date': self.billing_date,
            'ref': self.invoice_number,
            'invoice_line_ids': invoice_lines,
        })

        stock_mixin = self.env['mdv.agri.stock.mixin']
        for total_cost, total_quantity, product, company in price_totals.values():
            product.with_company(company).sudo().standard_price = total_cost / total_quantity

        for group in stock_groups.values():
            product = group['product']
            stock_mixin._agri_receive(
                product, group['quantity'], product.uom_id, group['location'], group['company'],
                _('Feed delivery %(invoice)s on %(date)s', invoice=self.invoice_number, date=self.delivered_date))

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

        super(AgriFeedPurchase, self).write({'bill_id': bill.id, 'state': 'recorded'})
        return {
            'type': 'ir.actions.act_window',
            'name': _('Vendor Bill'),
            'res_model': 'account.move',
            'res_id': bill.id,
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
                                 domain="[('is_storable', '=', True)]")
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
            'context': {'default_feed_purchase_line_id': self.id},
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