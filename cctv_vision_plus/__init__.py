from . import models
from . import controllers


def post_init_hook(env):
    """Give incidents that existed before this addon a reference number and fill detected_at / source."""
    Incident = env['cctv.incident'].sudo()
    for rec in Incident.search([('reference', 'in', (False, 'New'))], order='id'):
        rec.reference = env['ir.sequence'].next_by_code('cctv.incident') or rec.reference
        if rec.event_id:
            rec.source = 'ai'
            rec.detected_at = rec.event_id.event_time
