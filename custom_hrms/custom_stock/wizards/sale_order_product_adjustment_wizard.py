from odoo import models, fields, _, api
from odoo.exceptions import AccessError


class SaleProductAdjustmentWizard(models.TransientModel):
    _name = 'sale.product.adjustment.wizard'

    pr_err_msg = fields.Text(string='Products')
    product_ids = fields.Many2many('product.product')
    location_id = fields.Many2one('stock.location')

    @api.model
    def default_get(self, fields):
        res = super(SaleProductAdjustmentWizard, self).default_get(fields)
        pr_err_msg = self.env.context.get('pr_err_msg')
        location_id = self.env.context.get('location_id')
        pro_ids = self.env.context.get('pro_ids')
        res.update({'pr_err_msg': pr_err_msg, 'location_id': location_id, 'product_ids': pro_ids})
        return res

    def action_adjustment(self):
        # Odoo 17 removed the stock.inventory model entirely, so this action can no
        # longer open a stock.inventory form. Inventory adjustments in 17 are done
        # straight on stock.quant (Inventory > Operations > Physical Inventory), so we
        # open the quant list, pre-filtered to the products/location this wizard flagged,
        # with 'inventory_mode' enabled so the "Counted Quantity" column is editable and
        # an "Apply" button appears - the same UX stock.inventory used to provide.
        pro_ids = [x.id for x in self.product_ids]
        domain = [('product_id', 'in', pro_ids)]
        if self.location_id:
            domain.append(('location_id', '=', self.location_id.id))
        action_vals = {
            'name': _('Inventory Adjustments'),
            'domain': domain,
            'res_model': 'stock.quant',
            'view_mode': 'list,form',
            'view_id': False,
            'type': 'ir.actions.act_window',
            'context': {
                'inventory_mode': True,
                'search_default_internal_loc': 1,
                'default_location_id': self.location_id.id if self.location_id else False,
            },
        }
        return action_vals


