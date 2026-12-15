from odoo import api, fields, models

# from odoo.addons.resource.models.resource import Intervals, HOURS_PER_DAY, float_to_time
from odoo.addons.resource.models.utils import Intervals, float_to_time

from pytz import timezone
from datetime import datetime, time
from dateutil import rrule

from datetime import datetime, timedelta, time
from odoo.addons.hr_work_entry_contract.models.hr_work_intervals import WorkIntervals
from itertools import chain
from dateutil.rrule import rrule, DAILY
from pytz import timezone, utc
from collections import defaultdict
from odoo.osv import expression
import itertools

class ResourceCalendar(models.Model):
    _inherit = 'resource.calendar'

    # active = fields.Boolean(string='Active', default=True)
    # hour_from_per_day_m = fields.Float(string='Morning Time From',
    #                                    help="Start and End time of working. A specific value of 24:00 is interpreted as 23:59:59.999999.")
    # hour_to_per_day_m = fields.Float(string='Morning Time To')
    # hour_from_per_day_e = fields.Float(string='Evening Time From',
    #                                    help="Start and End time of working. A specific value of 24:00 is interpreted as 23:59:59.999999.")
    # hour_to_per_day_e = fields.Float(string='Evening Time To')
    #
    # @api.onchange('hour_from_per_day', 'hour_to_per_day')
    # def _onchange_hours_from_to(self):
    #     # avoid negative or after midnight
    #     self.hour_from_per_day = min(self.hour_from_per_day, 23.99)
    #     self.hour_from_per_day = max(self.hour_from_per_day, 0.0)
    #     self.hour_to_per_day = min(self.hour_to_per_day, 23.99)
    #     self.hour_to_per_day = max(self.hour_to_per_day, 0.0)
    #
    #     # avoid wrong order
    #     self.hour_to_per_day = max(self.hour_to_per_day, self.hour_from_per_day)


    def _weekend_intervals(self, start_dt, end_dt, resource=None, tz=None):
        """ Return the weekend intervals in the given datetime range.
            The returned intervals are expressed in the resource's timezone.
        """
        tz = tz if tz else timezone((resource or self).tz)
        start_dt = start_dt.astimezone(tz)
        end_dt = end_dt.astimezone(tz)
        start = start_dt.date()
        until = end_dt.date()
        result = []

        weekdays = [int(attendance.dayofweek) for attendance in self.attendance_ids]
        weekends = [d for d in range(7) if d not in weekdays]
        for day in rrule.rrule(rrule.DAILY, start, until=until, byweekday=weekends):
            # weekend specified hour calculated
            hour_from_per_day_m = self.hour_from_per_day_m
            hour_to_per_day_m = self.hour_to_per_day_m
            hour_from_per_day_e = self.hour_from_per_day_e
            hour_to_per_day_e = self.hour_to_per_day_e
            result.append((datetime.combine(day, float_to_time(hour_from_per_day_m)).astimezone(tz),
                           datetime.combine(day, float_to_time(hour_to_per_day_m)).astimezone(tz), self
                           ),
                          )
            result.append((datetime.combine(day, float_to_time(hour_from_per_day_e)).astimezone(tz),
                           datetime.combine(day, float_to_time(hour_to_per_day_e)).astimezone(tz), self
                           ),
                          )
            # weekend full hour calculated
        #             result.append((datetime.combine(day,time.min).astimezone(tz),
        #                            datetime.combine(day,time.max).astimezone(tz),self
        #                            ),
        #                           )

        return Intervals(result)

    # def _attendance_intervals_batch(self, start_dt, end_dt, resources=None, tz=None, lunch=False):
    #     res = super()._attendance_intervals_batch(start_dt=start_dt,
    #                                         end_dt=end_dt,
    #                                         resources=resources, lunch=False)
    #     if self.env.context.get('from_leave_request', False) and not self.env.context.get('exclude_weekends', False):
    #         weekend = self._weekend_intervals(start_dt, end_dt, resources, tz=tz)
    #         res = res | weekend
    #     return res

    def _attendance_intervals_batch(self, start_dt, end_dt, resources=None, domain=None, tz=None, lunch=False):
        assert start_dt.tzinfo and end_dt.tzinfo
        self.ensure_one()
        if not resources:
            resources = self.env['resource.resource']
            resources_list = [resources]
        else:
            resources_list = list(resources) + [self.env['resource.resource']]
        resource_ids = [r.id for r in resources_list]
        domain = domain if domain is not None else []
        domain = expression.AND([domain, [
            ('calendar_id', '=', self.id),
            ('resource_id', 'in', resource_ids),
            ('display_type', '=', False),
            ('day_period', '!=' if not lunch else '=', 'lunch'),
        ]])

        attendances = self.env['resource.calendar.attendance'].search(domain)
        # Since we only have one calendar to take in account
        # Group resources per tz they will all have the same result
        resources_per_tz = defaultdict(list)
        for resource in resources_list:
            resources_per_tz[tz or timezone((resource or self).tz)].append(resource)
        # Resource specific attendances
        attendance_per_resource = defaultdict(lambda: self.env['resource.calendar.attendance'])
        # Calendar attendances per day of the week
        # * 7 days per week * 2 for two week calendars
        attendances_per_day = [self.env['resource.calendar.attendance']] * 7 * 2
        weekdays = set()
        for attendance in attendances:
            if attendance.resource_id:
                attendance_per_resource[attendance.resource_id] |= attendance
            weekday = int(attendance.dayofweek)
            weekdays.add(weekday)
            if self.two_weeks_calendar:
                weektype = int(attendance.week_type)
                attendances_per_day[weekday + 7 * weektype] |= attendance
            else:
                attendances_per_day[weekday] |= attendance
                attendances_per_day[weekday + 7] |= attendance

        start = start_dt.astimezone(utc)
        end = end_dt.astimezone(utc)
        bounds_per_tz = {
            tz: (start_dt.astimezone(tz), end_dt.astimezone(tz))
            for tz in resources_per_tz.keys()
        }
        # Use the outer bounds from the requested timezones
        for tz, bounds in bounds_per_tz.items():
            start = min(start, bounds[0].replace(tzinfo=utc))
            end = max(end, bounds[1].replace(tzinfo=utc))
        # Generate once with utc as timezone
        days = rrule(DAILY, start.date(), until=end.date(), byweekday=weekdays)
        ResourceCalendarAttendance = self.env['resource.calendar.attendance']
        base_result = []
        per_resource_result = defaultdict(list)
        for day in days:
            week_type = ResourceCalendarAttendance.get_week_type(day)
            attendances = attendances_per_day[day.weekday() + 7 * week_type]
            for attendance in attendances:
                if (attendance.date_from and day.date() < attendance.date_from) or\
                    (attendance.date_to and attendance.date_to < day.date()):
                    continue
                #day_from = datetime.combine(day, float_to_time(attendance.hour_from))
                #day_to = datetime.combine(day, float_to_time(attendance.hour_to))

                #----------
                base_day = datetime.combine(day, time.min)

                # hour_from
                from_days = int(attendance.hour_from // 24)
                from_hour = attendance.hour_from % 24
                day_from = base_day + timedelta(days=from_days, hours=from_hour)

                # hour_to
                to_days = int(attendance.hour_to // 24)
                to_hour = attendance.hour_to % 24
                day_to = base_day + timedelta(days=to_days, hours=to_hour)
                #-------------
                if attendance.resource_id:
                    per_resource_result[attendance.resource_id].append((day_from, day_to, attendance))
                else:
                    base_result.append((day_from, day_to, attendance))


        # Copy the result localized once per necessary timezone
        # Strictly speaking comparing start_dt < time or start_dt.astimezone(tz) < time
        # should always yield the same result. however while working with dates it is easier
        # if all dates have the same format
        result_per_tz = {
            tz: [(max(bounds_per_tz[tz][0], tz.localize(val[0])),
                min(bounds_per_tz[tz][1], tz.localize(val[1])),
                val[2])
                    for val in base_result]
            for tz in resources_per_tz.keys()
        }
        result_per_resource_id = dict()
        for tz, resources in resources_per_tz.items():
            res = result_per_tz[tz]
            res_intervals = WorkIntervals(res)
            for resource in resources:
                if resource in per_resource_result:
                    resource_specific_result = [(max(bounds_per_tz[tz][0], tz.localize(val[0])), min(bounds_per_tz[tz][1], tz.localize(val[1])), val[2])
                        for val in per_resource_result[resource]]
                    result_per_resource_id[resource.id] = WorkIntervals(itertools.chain(res, resource_specific_result))
                else:
                    result_per_resource_id[resource.id] = res_intervals

        #--------------- custom
        # if self.env.context.get('from_leave_request', False) and not self.env.context.get('exclude_weekends', False):
        #     weekend = self._weekend_intervals(start_dt, end_dt, resources, tz=tz)
        #     result_per_resource_id = res | weekend
        if self.env.context.get('from_leave_request', False) and not self.env.context.get('exclude_weekends', False):
            weekend = self._weekend_intervals(start_dt, end_dt, resources, tz=tz)

            for resource in resources_list:
                if resource.id in result_per_resource_id:
                    result_per_resource_id[resource.id] |= weekend.get(resource.id, WorkIntervals([]))

        return result_per_resource_id
