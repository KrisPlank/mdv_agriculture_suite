from odoo import _, api, fields, models
from odoo.exceptions import UserError, ValidationError


class AgriAnimalSale(models.Model):
    _name = 'mdv.agri.animal.sale'
    _description = 'Animal Sale'
    _inherit = ['mail.thread', 'mail.activity.mixin']
    _order = 'date desc, id desc'
    _check_company_auto = True

    date = fields.Date(required=True, default=fields.Date.context_today, tracking=True)
    partner_id = fields.Many2one('res.partner', 'Customer', required=True, check_company=True, tracking=True)
    company_id = fields.Many2one('res.company', required=True, default=lambda self: self.env.company)
    currency_id = fields.Many2one(related='company_id.currency_id')
    income_account_id = fields.Many2one(
        'account.account', 'Income Account', required=True, check_company=True,
        domain="[('account_type', 'in', ('income', 'income_other'))]")
    state = fields.Selection([('draft', 'Draft'), ('sold', 'Sold')], default='draft', required=True, tracking=True)
    invoice_id = fields.Many2one('account.move', 'Invoice', readonly=True, copy=False, ondelete='restrict')
    line_ids = fields.One2many('mdv.agri.animal.sale.line', 'sale_id', string='Animals to Sell', copy=True)

    def write(self, vals):
        if {'state', 'invoice_id'} & vals.keys():
            raise UserError(_('Use the animal sale actions to change its state or invoice.'))
        if any(sale.state != 'draft' for sale in self) and {
                'date', 'partner_id', 'company_id', 'income_account_id', 'line_ids'} & vals.keys():
            raise UserError(_('Reset the animal sale to draft before editing it.'))
        return super().write(vals)

    def unlink(self):
        if any(sale.state != 'draft' or sale.invoice_id for sale in self):
            raise UserError(_('Only animal sales in draft without an invoice can be deleted.'))
        return super().unlink()

    def action_create_invoice(self):
        self.ensure_one()
        if self.state != 'draft':
            raise UserError(_('Only animal sales in draft can create an invoice.'))
        if self.income_account_id.account_type not in ('income', 'income_other'):
            raise UserError(_('Choose an income account for this sale.'))
        if not self.line_ids:
            raise UserError(_('Add at least one group of animals to sell.'))

        invoice_lines = []
        animal_ids = []
        for line in self.line_ids:
            if not line.description or not line.description.strip():
                raise UserError(_('Enter a description for each animal sale line.'))
            if not line.animal_ids:
                raise UserError(_('Choose at least one animal for each sale line.'))
            if line.animal_ids.filtered(
                    lambda animal: animal.company_id != self.company_id or animal.status != 'active'
                    or animal.sale_id):
                raise UserError(_('Only active animals from this company can be sold.'))
            animal_ids.extend(line.animal_ids.ids)
            invoice_lines.append((0, 0, {
                'account_id': self.income_account_id.id,
                'name': line.description,
                'quantity': line.animal_count,
                'price_unit': line.price_per_animal,
            }))
        if len(animal_ids) != len(set(animal_ids)):
            raise UserError(_('An animal can only appear once in a sale.'))

        invoice = self.env['account.move'].create({
            'move_type': 'out_invoice',
            'partner_id': self.partner_id.id,
            'company_id': self.company_id.id,
            'invoice_date': self.date,
            'invoice_line_ids': invoice_lines,
        })
        for line in self.line_ids:
            for animal in line.animal_ids:
                animal.write({
                    'status': 'sold',
                    'sale_id': self.id,
                    'sale_line_id': line.id,
                    'sale_herd_id': animal.herd_id.id,
                    'sale_farm_id': animal.farm_id.id,
                })
        super(AgriAnimalSale, self).write({'invoice_id': invoice.id, 'state': 'sold'})
        return {
            'type': 'ir.actions.act_window',
            'res_model': 'account.move',
            'res_id': invoice.id,
            'view_mode': 'form',
        }

    def action_reset_to_draft(self):
        self.ensure_one()
        if self.state != 'sold' or not self.invoice_id:
            raise UserError(_('Only a completed animal sale with an invoice can be reset.'))
        if self.invoice_id.state != 'draft':
            raise UserError(_('Only an animal sale with a draft invoice can be reset.'))
        animals = self.line_ids.mapped('animal_ids')
        if animals.filtered(lambda animal: animal.sale_id != self or animal.status != 'sold'
                            or animal.sale_line_id.sale_id != self):
            raise UserError(_('Animals in this sale have changed; the sale cannot be reset.'))

        invoice = self.invoice_id
        animals.write({
            'status': 'active',
            'sale_id': False,
            'sale_line_id': False,
            'sale_herd_id': False,
            'sale_farm_id': False,
        })
        super(AgriAnimalSale, self).write({'invoice_id': False, 'state': 'draft'})
        invoice.unlink()
        return {
            'type': 'ir.actions.act_window',
            'res_model': self._name,
            'res_id': self.id,
            'view_mode': 'form',
        }

    def action_view_invoice(self):
        self.ensure_one()
        if not self.invoice_id:
            raise UserError(_('There is no invoice for this animal sale.'))
        return {
            'type': 'ir.actions.act_window',
            'res_model': 'account.move',
            'res_id': self.invoice_id.id,
            'view_mode': 'form',
        }


class AgriAnimalSaleLine(models.Model):
    _name = 'mdv.agri.animal.sale.line'
    _description = 'Animal Sale Line'
    _check_company_auto = True

    sale_id = fields.Many2one('mdv.agri.animal.sale', required=True, ondelete='cascade', check_company=True)
    company_id = fields.Many2one(related='sale_id.company_id')
    description = fields.Char('Description', required=True)
    animal_ids = fields.Many2many('mdv.agri.animal', string='Animals',
                                  domain=[('status', '=', 'active'), ('sale_id', '=', False)])
    animal_count = fields.Integer(compute='_compute_animal_count')
    price_per_animal = fields.Monetary('Price per Animal', required=True, currency_field='currency_id')
    currency_id = fields.Many2one(related='sale_id.currency_id')

    @api.depends('animal_ids')
    def _compute_animal_count(self):
        for line in self:
            line.animal_count = len(line.animal_ids)

    @api.constrains('price_per_animal')
    def _check_price(self):
        for line in self:
            if line.price_per_animal < 0:
                raise ValidationError(_('Price per animal cannot be negative.'))

    @api.model_create_multi
    def create(self, vals_list):
        sale_ids = [vals.get('sale_id') or self.env.context.get('default_sale_id') for vals in vals_list]
        sales = self.env['mdv.agri.animal.sale'].browse([sale_id for sale_id in sale_ids if sale_id])
        if sales.filtered(lambda sale: sale.state != 'draft'):
            raise UserError(_('Reset the animal sale to draft before editing it.'))
        return super().create(vals_list)

    def write(self, vals):
        if any(line.sale_id.state != 'draft' for line in self):
            raise UserError(_('Reset the animal sale to draft before editing it.'))
        if vals.get('sale_id'):
            sale = self.env['mdv.agri.animal.sale'].browse(vals['sale_id'])
            if sale.state != 'draft':
                raise UserError(_('Reset the animal sale to draft before editing it.'))
        return super().write(vals)

    def unlink(self):
        if any(line.sale_id.state != 'draft' for line in self):
            raise UserError(_('Reset the animal sale to draft before editing it.'))
        return super().unlink()
