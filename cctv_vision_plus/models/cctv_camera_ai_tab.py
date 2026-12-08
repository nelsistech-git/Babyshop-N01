# -*- coding: utf-8 -*-
"""Camera form: the AI features ticked on the camera and, right below, its AI events (snapshot + clip) and tracking."""
from datetime import timedelta

from odoo import _, api, fields, models


class CctvCameraAiTab(models.Model):
    _inherit = 'cctv.camera'

    recent_event_ids = fields.Many2many('cctv.event', compute='_compute_recent_events', string='Latest AI Events')
    red_event_count = fields.Integer(compute='_compute_ai_counts', string='Red Marks (7 days)')
    clip_event_count = fields.Integer(compute='_compute_ai_counts', string='Events with Clip')
    tracked_count = fields.Integer(compute='_compute_ai_counts', string='Tracked Objects (24 h)')

    @api.depends('event_ids')
    def _compute_recent_events(self):
        Event = self.env['cctv.event']
        for rec in self:
            rec.recent_event_ids = Event.search([('camera_id', '=', rec.id)], order='event_time desc, id desc', limit=20) if rec.id else Event

    @api.depends('event_ids', 'event_ids.is_flagged', 'event_ids.has_clip')
    def _compute_ai_counts(self):
        Event = self.env['cctv.event']
        week = fields.Datetime.now() - timedelta(days=7)
        day = fields.Datetime.now() - timedelta(hours=24)
        for rec in self:
            if not rec.id:
                rec.red_event_count = rec.clip_event_count = rec.tracked_count = 0
                continue
            rec.red_event_count = Event.search_count([('camera_id', '=', rec.id), ('is_flagged', '=', True), ('event_time', '>=', week)])
            rec.clip_event_count = Event.search_count([('camera_id', '=', rec.id), ('has_clip', '=', True)])
            groups = Event.read_group([('camera_id', '=', rec.id), ('track_ref', '!=', False), ('event_time', '>=', day)],
                                      ['track_ref'], ['track_ref'])
            rec.tracked_count = len(groups)

    def _events_action(self, name, domain, group_by=None, ctx=None):
        self.ensure_one()
        context = {'search_default_camera_id': self.id}
        if group_by:
            context['group_by'] = group_by
        context.update(ctx or {})
        return {'type': 'ir.actions.act_window', 'name': '%s - %s' % (name, self.name), 'res_model': 'cctv.event',
                'view_mode': 'kanban,tree,pivot,graph,form', 'domain': [('camera_id', '=', self.id)] + domain,
                'context': {k: v for k, v in context.items() if k != 'search_default_camera_id'}}

    def action_view_events(self):
        return self._events_action(_('AI Events'), [], group_by=['behavior_type'])

    def action_view_red_events(self):
        return self._events_action(_('Red marks'), [('is_flagged', '=', True)])

    def action_view_clip_events(self):
        return self._events_action(_('Events with clip'), [('has_clip', '=', True)])

    def action_view_tracking(self):
        day = fields.Datetime.now() - timedelta(hours=24)
        return self._events_action(_('Tracking (24 h)'), [('track_ref', '!=', False), ('event_time', '>=', day)],
                                   group_by=['track_ref'])
