from odoo import _, api, fields, models
from odoo.exceptions import UserError, ValidationError
from odoo.tools import float_compare


class AgriFeedConsumeWizard(models.TransientModel):
    _name = 'mdv.agri.feed.consume.wizard'
    _description = 'Consume Purchased Feed'

    feed_purchase_line_id = fields.Many2one('mdv.agri.feed.purchase.line', required=True, readonly=True)
    herd_id = fields.Many2one(related='feed_purchase_line_id.herd_id', readonly=True)
    product_id = fields.Many2one(related='feed_purchase_line_id.product_id', readonly=True)
    uom_id = fields.Many2one(related='feed_purchase_line_id.uom_id', readonly=True)
    remaining_quantity = fields.Float(related='feed_purchase_line_id.remaining_quantity', readonly=True)
    return_to_herd_form = fields.Boolean(default=lambda self: self.env.context.get('default_return_to_herd_form', False))
    quantity = fields.Float('Quantity to Consume', required=True, digits='Product Unit')
    date = fields.Date(required=True, default=fields.Date.context_today)

    @api.constrains('feed_purchase_line_id', 'quantity')
    def _check_quantity(self):
        for wizard in self:
            line = wizard.feed_purchase_line_id
            if wizard.quantity <= 0:
                raise ValidationError(_('The quantity to consume must be positive.'))
            if float_compare(wizard.quantity, line.remaining_quantity,
                             precision_rounding=line.uom_id.rounding) > 0:
                raise ValidationError(_('The quantity exceeds the remaining amount on this feed line.'))

    def action_consume(self):
        self.ensure_one()
        line = self.feed_purchase_line_id
        if line.purchase_state != 'recorded' or line.herd_id.status != 'active':
            raise UserError(_('Only feed from a recorded purchase and an active herd can be consumed.'))
        if float_compare(self.quantity, line.remaining_quantity, precision_rounding=line.uom_id.rounding) > 0:
            raise UserError(_('The quantity exceeds the remaining amount on this feed line.'))

        log = self.env['mdv.agri.feed.log'].create({
            'feed_purchase_line_id': line.id,
            'herd_id': line.herd_id.id,
            'product_id': line.product_id.id,
            'quantity': self.quantity,
            'date': self.date,
        })
        log.action_done()
        if self.return_to_herd_form:
            next_action = {
                'type': 'ir.actions.act_window',
                'res_model': 'mdv.agri.herd',
                'res_id': line.herd_id.id,
                'view_mode': 'form',
                'views': [(self.env.ref('mdv_agriculture_suite.view_agri_herd_form').id, 'form')],
                'target': 'current',
            }
        else:
            next_action = {
                'type': 'ir.actions.act_window',
                'res_model': 'mdv.agri.feed.purchase',
                'res_id': line.purchase_id.id,
                'view_mode': 'form',
                'views': [(self.env.ref('mdv_agriculture_suite.view_agri_feed_purchase_form').id, 'form')],
                'target': 'current',
            }
        return {
            'type': 'ir.actions.client',
            'tag': 'display_notification',
            'params': {
                'title': _('Feed Consumed'),
                'message': _('%(quantity)s %(uom)s consumed for %(herd)s.',
                             quantity=self.quantity, uom=line.uom_id.name, herd=line.herd_id.display_name),
                'type': 'success',
                'next': next_action,
            },
        }