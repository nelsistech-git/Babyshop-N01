# -*- coding: utf-8 -*-
import logging
from datetime import timedelta

from odoo import _, api, fields, models
from odoo.exceptions import AccessError

_logger = logging.getLogger(__name__)
MANAGER_GROUP = 'secure_guard_browser.group_browser_manager'

KINDS = [
    ('failed_logins', 'Repeated failed sign-ins'),
    ('lockout', 'Account locked'),
    ('ip_spray', 'Many failures from one address'),
    ('suspended_attempt', 'Sign-in attempt on a blocked account'),
    ('device_denied', 'Sign-in from an unassigned device'),
    ('refresh_reuse', 'Session token reuse'),
    ('reset_request', 'Password help requested'),
]
SEVERITIES = [('low', 'Low'), ('medium', 'Medium'), ('high', 'High')]


class SecureGuardBrowserAlert(models.Model):
    """A security finding for administrators.

    Alerts are de-duplicated: while an alert with the same key is still open the counter and
    "last seen" are updated instead of creating a new row, so an attack produces one alert
    that grows, not thousands of rows.
    """

    _name = 'secure.guard.browser.alert'
    _description = 'Secure Guard Browser Security Alert'
    _inherit = ['mail.thread']
    _order = 'last_at desc, id desc'

    name = fields.Char(string='Alert', required=True, readonly=True)
    kind = fields.Selection(KINDS, required=True, readonly=True, index=True)
    severity = fields.Selection(SEVERITIES, required=True, readonly=True, index=True)
    state = fields.Selection(
        [('new', 'New'), ('acknowledged', 'Acknowledged'), ('resolved', 'Resolved')],
        default='new', required=True, index=True, tracking=True, readonly=True)
    company_id = fields.Many2one('res.company', required=True, index=True, readonly=True,
                                 ondelete='cascade')
    user_id = fields.Many2one('secure.guard.browser.user', string='Browser user',
                              readonly=True, index=True, ondelete='set null')
    login_attempted = fields.Char(string='User ID entered', readonly=True)
    device_id = fields.Many2one('secure.guard.license.device', string='Device', readonly=True,
                                ondelete='set null')
    ip = fields.Char(string='IP address', readonly=True)
    count = fields.Integer(string='Occurrences', default=1, readonly=True)
    first_at = fields.Datetime(string='First seen', readonly=True)
    last_at = fields.Datetime(string='Last seen', readonly=True, index=True)
    message = fields.Text(readonly=True)
    dedupe_key = fields.Char(readonly=True, index=True)
    handled_by = fields.Many2one('res.users', readonly=True, ondelete='set null')
    handled_on = fields.Datetime(readonly=True)
    resolution_note = fields.Text(readonly=True)

    # ------------------------------------------------------------------ guards
    def write(self, vals):
        if not self.env.su and set(vals) - {'message_follower_ids'}:
            raise AccessError(_('Alerts change through their buttons only.'))
        return super().write(vals)

    @api.model_create_multi
    def create(self, vals_list):
        if not self.env.su:
            raise AccessError(_('Alerts are raised by the system only.'))
        return super().create(vals_list)

    def _check_manager(self):
        if not (self.env.su or self.env.user.has_group(MANAGER_GROUP)):
            raise AccessError(_('Only browser-user managers can do this.'))

    # ------------------------------------------------------------------ raising
    @api.model
    def raise_alert(self, company, kind, severity, title, message, user=None, ip=None,
                    device=None, login=None, key=None, window_hours=24, policy=None):
        """Create the alert, or bump the open one with the same ``key``. -> the alert."""
        env = self.sudo().with_context(tracking_disable=True)
        now = fields.Datetime.now()
        key = key or '%s:%s:%s' % (kind, user.id if user else '-', ip or '-')
        open_alert = env.search([
            ('company_id', '=', company.id), ('dedupe_key', '=', key),
            ('state', 'in', ('new', 'acknowledged')),
            ('last_at', '>=', now - timedelta(hours=window_hours))], limit=1)
        if open_alert:
            open_alert.write({'count': open_alert.count + 1, 'last_at': now, 'message': message})
            return open_alert
        alert = env.create({
            'name': title, 'kind': kind, 'severity': severity, 'company_id': company.id,
            'user_id': user.id if user else False, 'ip': ip or False,
            'login_attempted': login or (user.login if user else False) or False,
            'device_id': device.id if device else False, 'first_at': now, 'last_at': now,
            'message': message, 'dedupe_key': key,
        })
        if policy is None or policy.notify_managers:
            alert._notify_managers()
        return alert

    def _notify_managers(self):
        """Best effort: a mail problem must never break a sign-in."""
        self.ensure_one()
        try:
            group = self.env.ref(MANAGER_GROUP).sudo()
            users = group.users.filtered(lambda u: u.active and self.company_id in u.company_ids)
            partners = users.partner_id
            if not partners:
                return
            with self.env.cr.savepoint():
                self.sudo().message_post(
                    body=self.message or self.name, subject=self.name,
                    partner_ids=partners.ids, message_type='notification',
                    subtype_xmlid='mail.mt_note',
                    author_id=self.env.ref('base.partner_root').id)
        except Exception:  # noqa: BLE001 - notification is best effort
            _logger.warning('Secure Guard: could not notify managers about alert %s', self.id,
                            exc_info=True)

    # ------------------------------------------------------------------ actions
    def action_acknowledge(self):
        self._check_manager()
        for alert in self.filtered(lambda a: a.state == 'new'):
            alert.sudo().write({'state': 'acknowledged', 'handled_by': self.env.user.id,
                                'handled_on': fields.Datetime.now()})
        return True

    def action_resolve(self, note=None):
        self._check_manager()
        for alert in self.filtered(lambda a: a.state != 'resolved'):
            alert.sudo().write({'state': 'resolved', 'handled_by': self.env.user.id,
                                'handled_on': fields.Datetime.now(),
                                'resolution_note': note or alert.resolution_note})
        return True

    @api.model
    def _cron_purge(self):
        """Resolved alerts older than a year are removed (retention)."""
        self.env.cr.execute(
            "DELETE FROM secure_guard_browser_alert WHERE state = 'resolved' AND last_at < %s",
            [fields.Datetime.now() - timedelta(days=365)])
