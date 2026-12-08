# -*- coding: utf-8 -*-
from datetime import timedelta

from odoo import api, fields, models

from . import auth_primitives as ap

TICKET_TTL = {'mfa': 300, 'pwchange': 600}


class SecureGuardBrowserTicket(models.Model):
    """Short-lived, single-use proof that the *first* factor was accepted.

    A ticket is bound to one user, one installation and one purpose, is stored only as a keyed
    hash and carries an attempt counter, so a stolen or guessed ticket cannot be used to
    brute-force a verification code or a new password. No user has ACL access: only the
    service layer (sudo) touches this model.
    """

    _name = 'secure.guard.browser.ticket'
    _description = 'Secure Guard Browser Sign-in Ticket'

    purpose = fields.Selection([('mfa', 'Verification code'), ('pwchange', 'Password change')],
                               required=True)
    token_hash = fields.Char(required=True, index=True)
    user_id = fields.Many2one('secure.guard.browser.user', required=True, ondelete='cascade',
                              index=True)
    activation_id = fields.Many2one('secure.guard.license.activation', required=True,
                                    ondelete='cascade')
    company_id = fields.Many2one('res.company', required=True, ondelete='cascade')
    expires_at = fields.Datetime(required=True, index=True)
    attempts = fields.Integer(default=0)
    used = fields.Boolean(default=False)
    reason = fields.Char()

    _sql_constraints = [('token_hash_uniq', 'unique(token_hash)', 'Duplicate ticket.')]

    @api.model
    def issue(self, key, user, activation, purpose, reason=None):
        """Create a ticket, invalidating earlier unused ones for the same purpose. -> token."""
        self.env.cr.execute(
            'UPDATE secure_guard_browser_ticket SET used = TRUE WHERE user_id = %s AND '
            'activation_id = %s AND purpose = %s AND used = FALSE',
            [user.id, activation.id, purpose])
        self.invalidate_model(['used'])
        token = ap.new_token(ap.TICKET_PREFIX)
        self.sudo().create({
            'purpose': purpose, 'token_hash': ap.hash_token(key, token), 'user_id': user.id,
            'activation_id': activation.id, 'company_id': user.company_id.id,
            'expires_at': fields.Datetime.now() + timedelta(seconds=TICKET_TTL[purpose]),
            'reason': reason,
        })
        return token

    @api.model
    def find(self, key, token, purpose, activation, company):
        """-> live ticket for this installation or an empty recordset."""
        if not ap.token_well_formed(token, ap.TICKET_PREFIX):
            return self.browse()
        return self.sudo().search([
            ('token_hash', '=', ap.hash_token(key, token)), ('purpose', '=', purpose),
            ('activation_id', '=', activation.id), ('company_id', '=', company.id),
            ('used', '=', False), ('expires_at', '>', fields.Datetime.now())], limit=1)

    def _bump_attempts(self):
        """Atomically count one more try; -> the new number."""
        self.ensure_one()
        self.env.cr.execute(
            'UPDATE secure_guard_browser_ticket SET attempts = attempts + 1 WHERE id = %s '
            'RETURNING attempts', [self.id])
        self.invalidate_recordset(['attempts'])
        return self.env.cr.fetchone()[0]

    def _consume(self):
        """Mark used exactly once, even under concurrent requests. -> True for the winner."""
        self.ensure_one()
        self.env.cr.execute(
            'UPDATE secure_guard_browser_ticket SET used = TRUE WHERE id = %s AND used = FALSE '
            'RETURNING id', [self.id])
        won = bool(self.env.cr.fetchone())
        self.invalidate_recordset(['used'])
        return won

    @api.model
    def _cron_purge(self):
        self.env.cr.execute('DELETE FROM secure_guard_browser_ticket WHERE expires_at < %s',
                            [fields.Datetime.now() - timedelta(hours=1)])
