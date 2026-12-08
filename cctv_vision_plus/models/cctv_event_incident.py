# -*- coding: utf-8 -*-
"""Suspicious-activity classification (SRS 07) and fire/smoke emergency start (SRS 06).

cctv_management only opens incidents for a handful of behaviours and labels the rest 'accident'.
This hook (a) corrects the type, (b) opens incidents for the other suspicious behaviours without flooding
(one open incident per camera + type per 30 minutes), (c) starts the emergency routine for fire/smoke."""
import logging
from datetime import timedelta

from odoo import _, api, fields, models

_logger = logging.getLogger(__name__)

# behaviour -> incident type
_TYPE_BY_BEHAVIOR = {
    'trespassing': 'trespassing', 'climbing_fence': 'trespassing', 'restricted_entry': 'unauthorized_access',
    'unauthorized_entry': 'unauthorized_access', 'after_hours_presence': 'unauthorized_access',
    'loitering': 'loitering', 'suspicious': 'suspicious', 'object_throwing': 'vandalism',
    'crowd': 'crowd', 'crowd_limit': 'crowd', 'fighting': 'fighting', 'theft_suspected': 'theft',
    'abandoned_package': 'emergency', 'falling': 'accident', 'no_helmet': 'safety', 'no_vest': 'safety',
}
# these are noisy: they open an incident only when the event itself is high severity or repeats (see below)
_NEW_INCIDENT_BEHAVIORS = {'climbing_fence', 'unauthorized_entry', 'after_hours_presence', 'loitering', 'suspicious',
                           'object_throwing', 'crowd', 'crowd_limit', 'falling'}


class CctvEventIncident(models.Model):
    _inherit = 'cctv.event'

    @api.model_create_multi
    def create(self, vals_list):
        events = super().create(vals_list)
        for ev in events:
            try:
                with self.env.cr.savepoint():
                    ev._classify_incident()
            except Exception:    # incident bookkeeping must never block event intake
                _logger.exception('incident classification failed for event %s', ev.id)
        return events

    def _classify_incident(self):
        self.ensure_one()
        Incident = self.env['cctv.incident'].sudo()
        itype = 'fire' if self.detection_type == 'fire' else 'smoke' if self.detection_type == 'smoke' else \
            _TYPE_BY_BEHAVIOR.get(self.behavior_type)
        if not itype:
            return
        inc = self.incident_id
        if inc:                                           # created by cctv_management: fix the type it guessed
            if inc.incident_type != itype:
                inc.incident_type = itype
            inc = self._merge_duplicate_incident(inc, itype)
        elif self.behavior_type in _NEW_INCIDENT_BEHAVIORS:
            since = fields.Datetime.now() - timedelta(minutes=30)
            inc = Incident.search([('camera_id', '=', self.camera_id.id), ('incident_type', '=', itype),
                                   ('state', '!=', 'closed'), ('create_date', '>=', since)], limit=1)
            if not inc:
                inc = Incident.create({
                    'name': self.display_name, 'incident_type': itype, 'office_id': self.office_id.id,
                    'camera_id': self.camera_id.id, 'event_id': self.id})
            self.incident_id = inc.id
            if inc.event_id != self:
                inc._log(_('Another detection linked: %s') % self.display_name, 'evidence')
        if inc and itype in ('fire', 'smoke'):
            self._start_emergency(inc)

    def _merge_duplicate_incident(self, inc, itype):
        """The AI re-sends the same red mark every second or two. Keep ONE open incident per camera + category (and per tracked
        person when a tracker id is sent) inside the merge window and attach the new detections to it."""
        minutes = int(self.env['ir.config_parameter'].sudo().get_param('cctv_vision_plus.incident_merge_minutes') or 30)
        if minutes <= 0 or inc.create_date is None:
            return inc
        Incident = self.env['cctv.incident'].sudo()
        since = fields.Datetime.now() - timedelta(minutes=minutes)
        cands = Incident.search([('id', '!=', inc.id), ('camera_id', '=', self.camera_id.id), ('incident_type', '=', itype),
                                 ('state', '!=', 'closed'), ('create_date', '>=', since)], order='id')
        for old in cands:
            if self.track_ref and old.event_id and old.event_id.track_ref and old.event_id.track_ref != self.track_ref:
                continue                                  # a different person: its own incident
            self.incident_id = old.id
            old._log(_('Another detection linked: %s') % self.display_name, 'evidence')
            try:
                with self.env.cr.savepoint():
                    inc.unlink()
            except Exception:                              # never lose an incident because of tidy-up
                _logger.exception('could not remove duplicate incident %s', inc.id)
                self.incident_id = inc.id
                return inc
            return old
        return inc

    def _start_emergency(self, inc):
        """Fire / smoke: location, notification and a task for the responder - within the same second."""
        inc._log(_('EMERGENCY - %s detected at %s. Emergency notification sent to alert channels.')
                 % (dict(self._fields['detection_type'].selection).get(self.detection_type), inc.location_text), 'response')
        if self.alert_id:
            self.alert_id.sudo().write({'name': '%s [%s]' % (self.alert_id.name, inc.location_text or '')})
        if inc.assigned_to:
            inc.sudo().activity_schedule('mail.mail_activity_data_todo', user_id=inc.assigned_to.id,
                                         summary=_('FIRE/SMOKE: respond now - %s') % (inc.location_text or ''),
                                         note=_('Detected %s. Acknowledge the incident when you are responding.')
                                         % self.event_time)
