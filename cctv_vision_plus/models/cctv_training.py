# -*- coding: utf-8 -*-
"""AI training feedback: people mark events 'correct' or 'false alarm'; the labelled snapshots are exported as a
training / re-test dataset (folders per label + labels.csv + YOLO txt files for boxes)."""
import base64
import csv
import io
import json
import zipfile

from odoo import _, api, fields, models
from odoo.exceptions import AccessError, UserError

_FLAGGED_DET = ('fire', 'smoke', 'tamper')


class CctvEventAi(models.Model):
    _inherit = 'cctv.event'

    is_flagged = fields.Boolean(compute='_compute_flagged', store=True, index=True, string='Red mark',
                                help='Red = flagged behaviour / fire / smoke / tamper. Green = tracked and normal.')
    mark = fields.Selection([('green', 'Green'), ('red', 'Red')], compute='_compute_flagged', store=True)
    training_label = fields.Selection([('unlabeled', 'Not reviewed'), ('correct', 'Correct detection'),
                                       ('false_positive', 'False alarm')], default='unlabeled', index=True, copy=False,
                                      string='Training Label')
    training_note = fields.Char(string='Training Note')
    training_by = fields.Many2one('res.users', readonly=True, copy=False)
    training_date = fields.Datetime(readonly=True, copy=False)

    @api.depends('behavior_type', 'detection_type')
    def _compute_flagged(self):
        for rec in self:
            red = bool(rec.behavior_type and rec.behavior_type != 'none') or rec.detection_type in _FLAGGED_DET
            rec.is_flagged = red
            rec.mark = 'red' if red else 'green'

    def _set_label(self, label):
        self.write({'training_label': label, 'training_by': self.env.uid, 'training_date': fields.Datetime.now()})
        return True

    def action_label_correct(self):
        return self._set_label('correct')

    def action_label_false(self):
        return self._set_label('false_positive')


class CctvTrainingExport(models.TransientModel):
    _name = 'cctv.training.export'
    _description = 'Export AI Training Dataset'

    date_from = fields.Date(default=lambda s: fields.Date.subtract(fields.Date.context_today(s), days=30))
    date_to = fields.Date(default=fields.Date.context_today)
    include_correct = fields.Boolean(default=True)
    include_false = fields.Boolean(default=True, string='Include false alarms (hard negatives)')
    include_unlabeled = fields.Boolean(default=False)
    camera_ids = fields.Many2many('cctv.camera', string='Only these cameras')
    max_images = fields.Integer(default=1000, help='Safety limit: images are packed in memory.')
    event_count = fields.Integer(compute='_compute_count')

    def _domain(self):
        self.ensure_one()
        labels = [l for l, on in (('correct', self.include_correct), ('false_positive', self.include_false),
                                  ('unlabeled', self.include_unlabeled)) if on]
        dom = [('training_label', 'in', labels), ('snapshot', '!=', False)]
        if self.date_from:
            dom.append(('event_time', '>=', fields.Datetime.to_string(fields.Datetime.to_datetime(self.date_from))))
        if self.date_to:
            dom.append(('event_time', '<=', '%s 23:59:59' % self.date_to))
        if self.camera_ids:
            dom.append(('camera_id', 'in', self.camera_ids.ids))
        return dom

    @api.depends('date_from', 'date_to', 'include_correct', 'include_false', 'include_unlabeled', 'camera_ids')
    def _compute_count(self):
        for rec in self:
            rec.event_count = self.env['cctv.event'].search_count(rec._domain())

    def action_export(self):
        self.ensure_one()
        if not self.event_count:
            raise UserError(_('No snapshots match. Label some events first (AI Training menu).'))
        return {'type': 'ir.actions.act_url', 'url': '/cctv/training/export/%s' % self.id, 'target': 'self'}

    def build_zip(self):
        """Returns bytes of the dataset zip."""
        self.ensure_one()
        events = self.env['cctv.event'].search(self._domain(), limit=max(1, self.max_images), order='event_time desc')
        det_sel = dict(self.env['cctv.event']._fields['detection_type'].selection)
        classes = sorted({self._class_name(e) for e in events})
        class_id = {c: i for i, c in enumerate(classes)}
        buf = io.BytesIO()
        rows = []
        with zipfile.ZipFile(buf, 'w', zipfile.ZIP_DEFLATED) as z:
            for ev in events:
                raw = base64.b64decode(ev.snapshot or b'')
                if not raw:
                    continue
                cls = self._class_name(ev)
                folder = 'images/%s/%s' % (ev.training_label, cls)
                z.writestr('%s/%s.jpg' % (folder, ev.id), raw)
                yolo = ''
                try:
                    box = json.loads(ev.bounding_box) if ev.bounding_box else None
                except ValueError:
                    box = None
                if box and ev.frame_width and ev.frame_height and ev.training_label == 'correct':
                    cx = (box['x'] + box['w'] / 2.0) / ev.frame_width
                    cy = (box['y'] + box['h'] / 2.0) / ev.frame_height
                    yolo = '%d %.6f %.6f %.6f %.6f\n' % (class_id[cls], cx, cy, box['w'] / ev.frame_width, box['h'] / ev.frame_height)
                    z.writestr('yolo/labels/%s.txt' % ev.id, yolo)
                    z.writestr('yolo/images/%s.jpg' % ev.id, raw)
                rows.append([ev.id, ev.event_time, ev.camera_id.camera_code, det_sel.get(ev.detection_type), ev.behavior_type,
                             ev.training_label, ev.training_note or '', round(ev.confidence or 0, 1),
                             ev.bounding_box or '', ev.frame_width, ev.frame_height, bool(yolo)])
            out = io.StringIO()
            w = csv.writer(out)
            w.writerow(['event_id', 'event_time', 'camera', 'detection', 'behavior', 'label', 'note', 'confidence',
                        'bounding_box', 'frame_w', 'frame_h', 'has_yolo_label'])
            w.writerows(rows)
            z.writestr('labels.csv', out.getvalue())
            z.writestr('yolo/classes.txt', '\n'.join(classes) + '\n')
            z.writestr('README.txt',
                       'AI training export from Odoo Smart CCTV\n'
                       'images/<label>/<class>/<event>.jpg   label = correct | false_positive | unlabeled\n'
                       'yolo/                                 boxes of CORRECT events only (class,cx,cy,w,h normalised)\n'
                       'false_positive images are hard negatives: add them as background images when re-training.\n'
                       'Snapshots can show faces / plates: store and share them under your privacy policy.\n')
        return buf.getvalue()

    @api.model
    def _class_name(self, ev):
        name = ev.behavior_type if ev.behavior_type and ev.behavior_type != 'none' else ev.detection_type
        return (name or 'unknown').replace(' ', '_')
