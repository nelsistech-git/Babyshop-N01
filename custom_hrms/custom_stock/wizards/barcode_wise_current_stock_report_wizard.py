from odoo import fields, models, _, api
from odoo.exceptions import ValidationError

import xlsxwriter

import base64
from io import BytesIO


class BarcodeWiseCurrentStockReportWizard(models.TransientModel):
    """Barcode wise Current Stock Report.

    NOTE: this file previously declared `_name = "inventory.transfer.report.wizard"`
    (a duplicate of wizards/inventory_transfer_report_wizard.py). Because both
    Python classes shared the same `_name`, Odoo silently merged them into a
    single model, while the XML views/reports for this wizard expect a model
    called `barcode.wise.current.stock.report.wizard` that never actually
    existed. That mismatch is the direct cause of the "barcode wizard shows
    no/desynchronized data" symptom described in the SRS. This class now
    defines the correct, dedicated model.
    """
    _name = "barcode.wise.current.stock.report.wizard"
    _description = "Barcode wise Current Stock Report"

    file_data = fields.Binary('Barcode wise Current Stock Report')

    report_type = fields.Selection([
        ('01', 'Location wise'),
        ('02', 'Summary (All Locations)'),
    ], string='Report Type', required=True, default='01')

    location_type = fields.Selection([
        ('all', "All"),
        ('ho', "Head Office"),
        ('branch', "Branch/Site Office"),
        ('project', "Project"),
        ('factory', "Factory"),
        ('shop', "Shop"),
        ('cdc', "CDC"),
        ('guarantee', "Guarantee"),
        ('ecommerce', "E-commerce"),
        ('corporate', "Corporate"),
        ('whole_sale', "Whole Sale"),
        ('defective_supp', "Defective Supplier"),
    ], string='Location Type', default='all')

    location_id = fields.Many2one('stock.location', string='Location',
                                  domain="[('usage', '=', 'internal')]")

    category_id = fields.Many2one('product.category', string='Product Category')
    category_ids = fields.Many2many('product.category', string='Product Categories')

    product_id = fields.Many2one('product.product', string='Product',
                                 domain="[('active', '=', True)]")
    product_ids = fields.Many2many('product.product', string='Products',
                                   domain="[('active', '=', True)]")

    vendor_id = fields.Many2one('res.partner', string='Vendor',
                                domain="[('supplier_rank', '>', 0)]")

    @api.onchange('product_id')
    def _onchange_product_id(self):
        # Keep the category filter synchronized with the selected product so the
        # report can't be run with a product/category combination that don't match.
        if self.product_id:
            self.category_id = self.product_id.categ_id

    @api.onchange('location_type')
    def _onchange_location_type(self):
        if self.location_type and self.location_type != 'all':
            return {'location_id': None, 'domain': {
                'location_id': [('type', '=', self.location_type), ('usage', '=', 'internal')]}}
        return {'location_id': None, 'domain': {'location_id': [('usage', '=', 'internal')]}}

    def _get_common_filters(self):
        """Build the product/location/category/vendor id sets used by both the
        Excel export and the QWeb report, applying the same domain to both so
        the two outputs can never drift apart.
        """
        product_domain = [('active', '=', True)]

        categ_ids = self.category_ids.ids or ([self.category_id.id] if self.category_id else [])
        if categ_ids:
            product_domain.append(('product_tmpl_id.categ_id', 'in', categ_ids))

        product_ids_filter = self.product_ids.ids or ([self.product_id.id] if self.product_id else [])
        if product_ids_filter:
            product_domain.append(('id', 'in', product_ids_filter))

        if self.vendor_id:
            product_domain.append(('product_tmpl_id.seller_ids.partner_id', '=', self.vendor_id.id))

        # Task 2 fix: a category/location/vendor combination that simply has no
        # barcoded products is a normal, expected outcome (not a bug) - it should not
        # raise and abort the wizard. We keep product_ids as an empty list here and let
        # get_report_sql() short-circuit to an empty result set, so the PDF/Excel is
        # still generated with the correct headers/filters and just shows 0 rows.
        product_ids = self.env['product.product'].search(product_domain).ids

        categ_name = self.category_id.name if self.category_id else (
            ", ".join(self.category_ids.mapped('name')) if self.category_ids else "All Categories")
        loc_name = self.location_id.name if self.location_id else "All Locations"
        vendor_name = self.vendor_id.name if self.vendor_id else "All Vendors"

        return product_ids, categ_name, loc_name, vendor_name

    def get_report_sql(self, cost_context=True, supplier_context=False):
        """Fetch synchronized barcode-wise stock data straight from stock.quant,
        strictly grouped by (product_id[, location_id]) so a row can never mix
        quantities from different products or locations.

        SECURITY: every dynamic value is bound via a %s placeholder and passed
        through cr.execute(sql, params); nothing user-controlled is ever
        concatenated into the SQL text.
        """
        product_ids, categ_name, loc_name, vendor_name = self._get_common_filters()

        if not product_ids:
            # Nothing matches the selected filters - return an empty, well-formed
            # result instead of crashing or executing a query with an empty IN/ANY list.
            return {
                'model': "barcode.wise.current.stock.report.wizard",
                'form': self.read()[0],
                'csr': [],
                'categ_name': categ_name,
                'loc_name': loc_name,
                'vendor_name': vendor_name,
                'cost_context': cost_context,
                'supplier_context': supplier_context,
            }

        params = [product_ids]
        location_filter_sql = ""
        if self.location_id:
            location_filter_sql = "AND sq.location_id = %s"
            params.append(self.location_id.id)

        location_type_filter_sql = ""
        if self.location_type and self.location_type != 'all':
            location_type_filter_sql = "AND sl.type = %s"
            params.append(self.location_type)

        if self.report_type == '01':
            group_by = "sl.id, sl.name, sq.product_id"
            select_loc = "sl.name AS loc_name,"
        else:
            group_by = "sq.product_id"
            select_loc = "'' AS loc_name,"

        query = """
            SELECT {select_loc}
                   sq.product_id AS product_id,
                   COALESCE(SUM(sq.quantity), 0) AS quantity,
                   COALESCE(SUM(sq.total_cost_rate), 0) AS total_cost_rate,
                   COALESCE(SUM(sq.net_value), 0) AS net_value
            FROM stock_quant sq
            LEFT JOIN product_product pp ON pp.id = sq.product_id
            LEFT JOIN product_template pt ON pt.id = pp.product_tmpl_id
            LEFT JOIN stock_location sl ON sl.id = sq.location_id
            WHERE sl.usage = 'internal' AND sl.active = true
                  AND pp.active = true
                  AND sq.product_id = ANY(%s)
                  {location_filter} {location_type_filter}
            GROUP BY {group_by}
            ORDER BY sq.product_id
        """.format(select_loc=select_loc, location_filter=location_filter_sql,
                  location_type_filter=location_type_filter_sql, group_by=group_by)

        self.env.cr.execute(query, params)
        quant_result = self.env.cr.dictfetchall()

        data_list = []
        for row in quant_result:
            product = self.env['product.product'].browse(row['product_id'])
            cost = product.standard_price
            other_cost = 0.0
            if row['quantity']:
                other_cost = row['total_cost_rate'] / row['quantity']

            attribute_names = ", ".join(product.product_template_attribute_value_ids.mapped('name')) or '-'

            vals = {
                'location_name': row.get('loc_name') or loc_name,
                'categ_name': product.categ_id.name,
                'barcode': product.barcode or '',
                'product_tmpl_name': product.product_tmpl_id.name,
                'product_name': attribute_names,
                'uom_name': product.uom_id.name,
                'quantity': row['quantity'],
                'cost': cost,
                'other_cost': other_cost,
                'net_value': row['net_value'],
                'sales_price': product.list_price,
                'vendor_name': ", ".join(product.product_tmpl_id.seller_ids.mapped('partner_id.name')) or '-',
            }
            data_list.append(vals)

        return {
            'model': "barcode.wise.current.stock.report.wizard",
            'form': self.read()[0],
            'csr': data_list,
            'categ_name': categ_name,
            'loc_name': loc_name,
            'vendor_name': vendor_name,
            'cost_context': cost_context,
            'supplier_context': supplier_context,
        }

    def barcode_wise_current_stock_report_pdf(self):
        cost_context = not self.env.context.get('is_without_cost', False)
        supplier_context = self.env.context.get('is_supplier_cost', False)
        data = self.get_report_sql(cost_context, supplier_context)
        report_ref = ('custom_stock.barcode_wise_current_stock_report'
                     if cost_context else
                     'custom_stock.barcode_wise_current_stock_report_without_cost')
        return self.env.ref(report_ref).with_context(landscape=True).report_action(self, data=data)

    def barcode_wise_current_stock_report_excel(self):
        cost_context = not self.env.context.get('is_without_cost', False)
        supplier_context = self.env.context.get('is_supplier_cost', False)

        data = self.get_report_sql(cost_context, supplier_context)

        file_name = "Barcode wise Current Stock Report.xlsx"
        file_pointer = BytesIO()
        workbook = xlsxwriter.Workbook(file_pointer)

        format0 = workbook.add_format({'font_size': 14, 'align': 'vcenter', 'bold': True})
        format0.set_align('center')
        format0.set_border()

        format1 = workbook.add_format({'font_size': 10, 'align': 'vcenter', 'bold': True})
        format1.set_border()
        format2 = workbook.add_format({'font_size': 10, 'align': 'vcenter', 'bold': True})
        format2.set_align('center')
        format2.set_border()

        format4 = workbook.add_format({'font_size': 10, 'align': 'vcenter'})
        format4.set_border()
        format5 = workbook.add_format({'font_size': 10, 'align': 'vcenter'})
        format5.set_align('center')
        format5.set_border()
        format6 = workbook.add_format({'font_size': 10, 'align': 'vcenter'})
        format6.set_align('right')
        format6.set_border()

        format7 = workbook.add_format({'font_size': 10, 'align': 'right', 'bold': True})
        format7.set_border()

        sheet = workbook.add_worksheet('Barcode wise Stock Report')

        headers = ['Sl. No.', 'Location', 'Category', 'Barcode', 'Product', 'Attribute(s)', 'UoM', 'Qty']
        if cost_context:
            headers += ['Cost Price', 'Other Cost', 'Total Cost']
        headers += ['Sale Price', 'Total Sale Price']
        if supplier_context:
            headers += ['Vendor']

        sheet.merge_range(0, 0, 1, len(headers) - 1, 'Barcode wise Current Stock Report', format0)
        sheet.merge_range(2, 0, 2, max(1, len(headers) // 2), 'Category: {0}'.format(data['categ_name']), format1)
        sheet.merge_range(2, max(2, len(headers) // 2) + 1, 2, len(headers) - 1,
                          'Location: {0}'.format(data['loc_name']), format1)

        header_row = 3
        for col, label in enumerate(headers):
            sheet.write(header_row, col, label, format2)

        row = header_row + 1
        sl_no = 1
        t_quantity = 0
        t_cost = 0
        t_other_cost = 0
        t_net_value = 0
        t_sales_price = 0
        t_total_sales = 0

        for rec in data['csr']:
            col = 0
            sheet.write(row, col, sl_no, format5); col += 1
            sheet.write(row, col, rec['location_name'], format4); col += 1
            sheet.write(row, col, rec['categ_name'], format4); col += 1
            sheet.write(row, col, rec['barcode'], format5); col += 1
            sheet.write(row, col, rec['product_tmpl_name'], format4); col += 1
            sheet.write(row, col, rec['product_name'], format4); col += 1
            sheet.write(row, col, rec['uom_name'], format4); col += 1
            sheet.write(row, col, round(rec['quantity'], 3), format6); col += 1
            t_quantity += rec['quantity']

            if cost_context:
                sheet.write(row, col, round(rec['cost'], 2), format6); col += 1
                t_cost += rec['cost']
                sheet.write(row, col, round(rec['other_cost'], 2), format6); col += 1
                t_other_cost += rec['other_cost']
                sheet.write(row, col, round(rec['net_value'], 2), format6); col += 1
                t_net_value += rec['net_value']

            total_sales = rec['quantity'] * rec['sales_price']
            sheet.write(row, col, round(rec['sales_price'], 2), format6); col += 1
            t_sales_price += rec['sales_price']
            sheet.write(row, col, round(total_sales, 2), format6); col += 1
            t_total_sales += total_sales

            if supplier_context:
                sheet.write(row, col, rec['vendor_name'], format4); col += 1

            sl_no += 1
            row += 1

        final_col = 0
        sheet.merge_range(row, final_col, row, final_col + 6, 'Total', format7)
        final_col += 7
        sheet.write(row, final_col, round(t_quantity, 3), format7); final_col += 1
        if cost_context:
            sheet.write(row, final_col, round(t_cost, 2), format7); final_col += 1
            sheet.write(row, final_col, round(t_other_cost, 2), format7); final_col += 1
            sheet.write(row, final_col, round(t_net_value, 2), format7); final_col += 1
        sheet.write(row, final_col, round(t_sales_price, 2), format7); final_col += 1
        sheet.write(row, final_col, round(t_total_sales, 2), format7)

        workbook.close()
        file_pointer.seek(0)
        file_data = base64.b64encode(file_pointer.read())
        self.write({'file_data': file_data})
        file_pointer.close()

        return {
            'name': 'Barcode wise Current Stock Report',
            'type': 'ir.actions.act_url',
            'url': '/web/content?model=barcode.wise.current.stock.report.wizard&field=file_data&id=%s&filename=%s' % (
                self.id, file_name),
            'target': 'self',
        }
