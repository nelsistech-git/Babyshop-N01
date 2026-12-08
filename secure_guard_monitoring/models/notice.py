# -*- coding: utf-8 -*-
from odoo import _, api, fields, models
from odoo.exceptions import AccessError, UserError

DEFAULT_BODY = """This computer belongs to the company and is monitored for security and \
operations, within the limits set out below.

What the company can see (only the categories listed on this screen are active):
- which applications are in use and for how long (the program name, never window titles or documents)
- the website domains visited in supported browsers (e.g. example.com - never the page, the search or what you typed)
- when the computer is active or idle (only whether there was keyboard or mouse input, never what was typed)
- when the computer is started, locked, unlocked or shut down, and which account signed in
- USB devices that are plugged in or removed, and the network connection status
- security alerts and the health of the computer

If the company has switched them on for THIS computer (the status window lists exactly what is active):
- pictures of your screen at the interval shown in the status window; a notification appears each time one is taken, no picture is taken while a program on the company's exclusion list is in front or the screen is locked, and the pictures are deleted after the retention period shown there
- a camera session: an authorised administrator can ASK for one. You see who is asking and why, nothing starts unless you choose Allow, a visible indicator stays on screen for as long as it runs and you can end it at any time

What the company does NOT collect: passwords, keystrokes, messages, e-mail, file contents, \
the contents of web pages, or microphone data. The camera is never switched on without your \
explicit approval of that session.

You can see what is active at any time by opening the Secure Agent status window from the \
system tray (Windows) or the menu bar (macOS)."""


class SecureGuardMonitorNotice(models.Model):
    """The monitoring notice the company shows to its employees (one numbered version at a time).

    A published notice is immutable: changing the text means publishing a new version, which
    every computer must acknowledge again. The categories that are active on a particular
    computer are NOT part of this text - the agent lists them from the signed policy, so the
    screen always says exactly what is really collected."""

    _name = 'secure.guard.monitor.notice'
    _description = 'Secure Guard Employee Monitoring Notice'
    _order = 'company_id, version desc, id desc'

    company_id = fields.Many2one('res.company', required=True, default=lambda s: s.env.company,
                                 index=True)
    version = fields.Integer(readonly=True, copy=False, help='Assigned when published.')
    title = fields.Char(required=True, default='Employee monitoring notice')
    body = fields.Text(required=True, default=DEFAULT_BODY)
    contact = fields.Char(string='Who to ask', help='Shown to the employee, e.g. "HR - hr@company.example".')
    state = fields.Selection([('draft', 'Draft'), ('published', 'Published')], default='draft',
                             required=True, readonly=True, index=True)
    published_on = fields.Datetime(readonly=True)
    published_by = fields.Many2one('res.users', readonly=True)
    ack_count = fields.Integer(compute='_compute_ack_count', string='Acknowledgements')

    _sql_constraints = [
        ('company_version_uniq', 'unique(company_id, version)', 'Notice versions are unique.'),
    ]

    def _compute_ack_count(self):
        data = self.env['secure.guard.monitor.notice.ack'].sudo()._read_group(
            [('notice_id', 'in', self.ids)], ['notice_id'], ['__count'])
        counts = {n.id: c for n, c in data}
        for rec in self:
            rec.ack_count = counts.get(rec.id, 0)

    @api.model
    def _current(self, company):
        return self.sudo().search([('company_id', '=', company.id), ('state', '=', 'published')],
                                  order='version desc', limit=1)

    def write(self, vals):
        if not self.env.su and any(r.state == 'published' for r in self):
            raise AccessError(_('A published notice cannot be changed. Publish a new version.'))
        if not self.env.su and ({'state', 'version', 'published_on', 'published_by'} & set(vals)):
            raise AccessError(_('Use the Publish button.'))
        return super().write(vals)

    def unlink(self):
        if not self.env.su and any(r.state == 'published' for r in self):
            raise AccessError(_('A published notice cannot be deleted; employees may have '
                                'acknowledged it.'))
        return super().unlink()

    def action_publish(self):
        for rec in self:
            if rec.state != 'draft':
                raise UserError(_('This notice is already published.'))
            if not self.env.su and not self.env.user.has_group(
                    'secure_guard_device.group_device_owner'):
                raise AccessError(_('Only device owners can publish a notice.'))
            # Only published notices carry a version (a draft's is NULL, which PostgreSQL sorts first in DESC).
            last = self.sudo().search([('company_id', '=', rec.company_id.id), ('state', '=', 'published')],
                                      order='version desc', limit=1)
            rec.sudo().write({'state': 'published', 'version': (last.version or 0) + 1,
                              'published_on': fields.Datetime.now(),
                              'published_by': self.env.user.id})
        return True


class SecureGuardMonitorNoticeAck(models.Model):
    """One acknowledgement of a notice version on one computer. Append-only."""

    _name = 'secure.guard.monitor.notice.ack'
    _description = 'Secure Guard Notice Acknowledgement'
    _order = 'acknowledged_at desc, id desc'

    device_id = fields.Many2one('secure.guard.device', required=True, ondelete='restrict',
                                index=True, readonly=True)
    company_id = fields.Many2one('res.company', related='device_id.company_id', store=True,
                                 index=True)
    notice_id = fields.Many2one('secure.guard.monitor.notice', required=True, readonly=True,
                                ondelete='restrict')
    notice_version = fields.Integer(readonly=True)
    acknowledged_at = fields.Datetime(required=True, readonly=True)
    account = fields.Char(string='Computer account', readonly=True,
                          help='The operating-system account that pressed "I have read this". '
                               'Identified by the operating system on the computer, then '
                               'reported by the authenticated agent.')
    employee_id = fields.Many2one('hr.employee', readonly=True,
                                  help='Employee assigned to the computer at that time.')

    def write(self, vals):
        raise AccessError(_('Acknowledgements are immutable.'))

    def unlink(self):
        raise AccessError(_('Acknowledgements cannot be deleted.'))
