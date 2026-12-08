/** @odoo-module **/

import { registry } from "@web/core/registry";
import { useService } from "@web/core/utils/hooks";
import { _t } from "@web/core/l10n/translation";
import { browser } from "@web/core/browser/browser";
import { deserializeDateTime } from "@web/core/l10n/dates";
import { ConfirmationDialog } from "@web/core/confirmation_dialog/confirmation_dialog";
import { Component, onWillStart, useState } from "@odoo/owl";

const SERVICE = "secure.guard.dashboard";
const STORE_KEY = "secure_guard_dashboard.state.v1";
const STATUS_COLORS = {
    online: "#1e9e6a",
    offline: "#8d93a8",
    pending: "#e0a100",
    suspended: "#e07a1f",
    revoked: "#d64545",
};
const ACTION_STYLE = {
    approve: "btn-primary",
    resume: "btn-primary",
    reinstate: "btn-secondary",
    reject: "btn-outline-danger",
    suspend: "btn-outline-warning",
    revoke: "btn-danger",
};
const PRESETS = [
    ["today", _t("Today")],
    ["yesterday", _t("Yesterday")],
    ["7d", _t("7 days")],
    ["30d", _t("30 days")],
    ["month", _t("This month")],
    ["custom", _t("Custom")],
];
const EXPORTS = [
    ["devices", _t("Computers"), "devices"],
    ["activity", _t("Employee activity"), "activity"],
    ["apps", _t("Application usage"), "app"],
    ["domains", _t("Website domains"), "domain"],
    ["events", _t("Computer events"), "events"],
    ["screenshots", _t("Screenshot records"), "screenshots"],
];
const CATEGORIES = [
    ["app_usage", _t("Application usage")],
    ["domain", _t("Website domains")],
    ["activity", _t("Active / idle")],
    ["session", _t("Login / logout")],
    ["usb", _t("USB")],
    ["network", _t("Network")],
    ["alert", _t("Security alerts")],
];

function defaultFilters() {
    return {
        preset: "7d",
        date_from: "",
        date_to: "",
        employee_id: false,
        department_id: false,
        office_id: false,
        device_id: false,
        app: "",
        category: false,
    };
}

function defaultTable() {
    return { page: 1, page_size: 25, sort: "last_active", desc: true, q: "", status: "" };
}

export class SecureGuardOwnerDashboard extends Component {
    static template = "secure_guard_dashboard.Dashboard";

    setup() {
        this.orm = useService("orm");
        this.action = useService("action");
        this.dialog = useService("dialog");
        this.notification = useService("notification");
        this.presets = PRESETS;
        this.categories = CATEGORIES;
        this._seq = 0;
        const saved = this.readSaved();
        this.state = useState({
            loading: true,
            error: "",
            tab: saved.tab || "overview",
            options: { employees: [], departments: [], offices: [], devices: [], caps: {} },
            filters: Object.assign(defaultFilters(), saved.filters || {}),
            table: Object.assign(defaultTable(), saved.table || {}),
            summary: null,
            devices: null,
            activity: null,
            security: null,
            detail: null,
            detailLoading: false,
        });
        onWillStart(async () => {
            await this.loadOptions();
            await this.loadAll();
        });
    }

    // ------------------------------------------------------------------ persistence
    readSaved() {
        try {
            const raw = browser.sessionStorage.getItem(STORE_KEY);
            return raw ? JSON.parse(raw) : {};
        } catch {
            return {};
        }
    }

    save() {
        try {
            browser.sessionStorage.setItem(
                STORE_KEY,
                JSON.stringify({
                    tab: this.state.tab,
                    filters: this.state.filters,
                    table: this.state.table,
                })
            );
        } catch {
            /* storage may be unavailable; the dashboard works without it */
        }
    }

    // ------------------------------------------------------------------ data
    payload() {
        const f = Object.assign({}, this.state.filters);
        for (const key of ["employee_id", "department_id", "office_id", "device_id"]) {
            f[key] = f[key] ? Number(f[key]) : false;
        }
        f.app = (f.app || "").trim();
        return f;
    }

    tablePayload() {
        const t = Object.assign({}, this.state.table);
        t.q = (t.q || "").trim();
        return t;
    }

    call(method, args = []) {
        return this.orm.call(SERVICE, method, args);
    }

    fail(error) {
        const data = error && error.data;
        this.state.error =
            (data && data.message) || (error && error.message) || _t("Something went wrong.");
    }

    async loadOptions() {
        try {
            this.state.options = await this.call("get_options");
        } catch (error) {
            this.fail(error);
        }
    }

    async loadAll() {
        const seq = ++this._seq;
        this.state.loading = true;
        this.state.error = "";
        this.save();
        try {
            const f = this.payload();
            const [summary, activity, security, devices] = await Promise.all([
                this.call("get_summary", [f]),
                this.call("get_activity", [f]),
                this.call("get_security", [f]),
                this.call("get_devices", [f, this.tablePayload()]),
            ]);
            if (seq !== this._seq) {
                return; // a newer request superseded this one
            }
            this.state.summary = summary;
            this.state.activity = activity;
            this.state.security = security;
            this.state.devices = devices;
            if (this.state.detail) {
                await this.loadDetail(this.state.detail.employee.id, true);
            }
        } catch (error) {
            if (seq === this._seq) {
                this.fail(error);
            }
        } finally {
            if (seq === this._seq) {
                this.state.loading = false;
            }
        }
    }

    async loadDevices() {
        const seq = ++this._seq;
        this.save();
        try {
            const devices = await this.call("get_devices", [this.payload(), this.tablePayload()]);
            if (seq === this._seq) {
                this.state.devices = devices;
            }
        } catch (error) {
            this.fail(error);
        }
    }

    async loadDetail(employeeId, silent = false) {
        if (!silent) {
            this.state.detailLoading = true;
        }
        try {
            this.state.detail = await this.call("get_employee_detail", [
                employeeId,
                this.payload(),
            ]);
        } catch (error) {
            this.state.detail = null;
            this.fail(error);
        } finally {
            this.state.detailLoading = false;
        }
    }

    // ------------------------------------------------------------------ getters
    get caps() {
        return (this.state.summary && this.state.summary.caps) || this.state.options.caps || {};
    }

    get scopeLabel() {
        const scope = this.caps.scope;
        if (scope === "team") {
            return _t("Team view: your departments only");
        }
        if (scope === "self") {
            return _t("Personal view: your own computers only");
        }
        return _t("Company view");
    }

    get rangeLabel() {
        const f = this.state.summary && this.state.summary.filters;
        if (!f) {
            return "";
        }
        return f.date_from === f.date_to ? f.date_from : `${f.date_from} → ${f.date_to}`;
    }

    get exportItems() {
        return EXPORTS.filter(([, , cap]) => this.caps[cap]);
    }

    get hasFilters() {
        const f = this.state.filters;
        return Boolean(
            f.employee_id || f.department_id || f.office_id || f.device_id || f.app || f.category
        );
    }

    get donut() {
        const status = (this.state.summary && this.state.summary.status) || [];
        const total = status.reduce((sum, s) => sum + s.value, 0);
        let offset = 0;
        const segments = [];
        for (const s of status) {
            if (!s.value || !total) {
                continue;
            }
            const share = (100 * s.value) / total;
            segments.push({
                key: s.key,
                color: STATUS_COLORS[s.key],
                dash: `${share} ${100 - share}`,
                offset: -offset,
            });
            offset += share;
        }
        return { total, segments };
    }

    get columns() {
        return this.columnsFor((this.state.activity && this.state.activity.buckets) || []);
    }

    get detailColumns() {
        return this.columnsFor((this.state.detail && this.state.detail.buckets) || []);
    }

    columnsFor(buckets) {
        const max = Math.max(1, ...buckets.map((b) => b.active + b.idle));
        return buckets.map((b) => ({
            label: b.label,
            short: b.label.slice(5),
            activeH: (100 * b.active) / max,
            idleH: (100 * b.idle) / max,
            title: `${b.label}: ${_t("active")} ${this.dur(b.active)}, ${_t("idle")} ${this.dur(b.idle)}`,
        }));
    }

    get officeRows() {
        return this.scaled((this.state.summary && this.state.summary.by_office) || []);
    }

    get departmentRows() {
        return this.scaled((this.state.summary && this.state.summary.by_department) || []);
    }

    scaled(rows) {
        const max = Math.max(1, ...rows.map((r) => r.devices));
        return rows.map((r) => Object.assign({}, r, { width: (100 * r.devices) / max }));
    }

    get pageText() {
        const d = this.state.devices;
        if (!d || !d.total) {
            return _t("No computers match.");
        }
        const first = (d.page - 1) * d.page_size + 1;
        const last = Math.min(d.total, d.page * d.page_size);
        return `${first}–${last} / ${d.total}`;
    }

    // ------------------------------------------------------------------ formatting
    dur(seconds) {
        seconds = Math.round(seconds || 0);
        if (seconds <= 0) {
            return "0m";
        }
        if (seconds < 60) {
            return "<1m";
        }
        const minutes = Math.floor(seconds / 60);
        const h = Math.floor(minutes / 60);
        const m = minutes % 60;
        return h ? `${h}h ${String(m).padStart(2, "0")}m` : `${m}m`;
    }

    when(value) {
        if (!value) {
            return "—";
        }
        try {
            return deserializeDateTime(value).toFormat("yyyy-MM-dd HH:mm");
        } catch {
            return value;
        }
    }

    actionClass(name) {
        return ACTION_STYLE[name] || "btn-secondary";
    }

    actionLabel(name) {
        return {
            approve: _t("Approve"),
            reject: _t("Reject"),
            suspend: _t("Suspend"),
            resume: _t("Resume"),
            revoke: _t("Revoke"),
            reinstate: _t("Allow to enrol again"),
        }[name];
    }

    severityClass(severity) {
        if (severity === "critical" || severity === "high") {
            return "sg-badge sg-badge-danger";
        }
        if (severity === "warning" || severity === "medium") {
            return "sg-badge sg-badge-warning";
        }
        return "sg-badge sg-badge-muted";
    }

    stateClass(state) {
        return (
            {
                approved: "sg-badge sg-badge-success",
                pending: "sg-badge sg-badge-warning",
                suspended: "sg-badge sg-badge-orange",
                revoked: "sg-badge sg-badge-danger",
            }[state] || "sg-badge sg-badge-muted"
        );
    }

    agentClass(key) {
        return (
            {
                online: "sg-badge sg-badge-success",
                offline: "sg-badge sg-badge-muted",
                never: "sg-badge sg-badge-muted",
                pending: "sg-badge sg-badge-warning",
                suspended: "sg-badge sg-badge-orange",
                revoked: "sg-badge sg-badge-danger",
            }[key] || "sg-badge sg-badge-muted"
        );
    }

    // ------------------------------------------------------------------ filter events
    setTab(tab) {
        this.state.tab = tab;
        this.save();
    }

    setPreset(preset) {
        this.state.filters.preset = preset;
        if (preset !== "custom") {
            this.state.filters.date_from = "";
            this.state.filters.date_to = "";
            this.state.table.page = 1;
            this.loadAll();
        }
    }

    onDate(ev) {
        this.state.filters[ev.target.dataset.key] = ev.target.value;
        const f = this.state.filters;
        if (f.date_from || f.date_to) {
            this.state.table.page = 1;
            this.loadAll();
        }
    }

    onSelect(ev) {
        const key = ev.target.dataset.key;
        const value = ev.target.value;
        this.state.filters[key] = key === "category" ? value || false : value ? Number(value) : false;
        this.state.table.page = 1;
        this.loadAll();
    }

    onApp(ev) {
        this.state.filters.app = ev.target.value;
        this.state.table.page = 1;
        this.loadAll();
    }

    onAppKey(ev) {
        if (ev.key === "Enter") {
            this.onApp(ev);
        }
    }

    resetFilters() {
        this.state.filters = defaultFilters();
        this.state.table = defaultTable();
        this.state.detail = null;
        this.loadAll();
    }

    // ------------------------------------------------------------------ table events
    onSearch(ev) {
        if (ev.type === "keydown" && ev.key !== "Enter") {
            return;
        }
        this.state.table.q = ev.target.value;
        this.state.table.page = 1;
        this.loadDevices();
    }

    onStatus(ev) {
        this.state.table.status = ev.target.value;
        this.state.table.page = 1;
        this.loadDevices();
    }

    onPageSize(ev) {
        this.state.table.page_size = Number(ev.target.value);
        this.state.table.page = 1;
        this.loadDevices();
    }

    sortBy(key) {
        const t = this.state.table;
        if (t.sort === key) {
            t.desc = !t.desc;
        } else {
            t.sort = key;
            t.desc = key === "last_active";
        }
        t.page = 1;
        this.loadDevices();
    }

    sortMark(key) {
        const t = this.state.table;
        return t.sort === key ? (t.desc ? "▼" : "▲") : "";
    }

    goPage(delta) {
        const d = this.state.devices;
        const next = this.state.table.page + delta;
        if (!d || next < 1 || next > d.pages) {
            return;
        }
        this.state.table.page = next;
        this.loadDevices();
    }

    // ------------------------------------------------------------------ navigation
    async drill(key, value) {
        try {
            const act = await this.call("get_drilldown", [key, this.payload(), value || false]);
            await this.action.doAction(act);
        } catch (error) {
            this.fail(error);
        }
    }

    openRecord(model, id) {
        return this.action.doAction({
            type: "ir.actions.act_window",
            res_model: model,
            res_id: id,
            views: [[false, "form"]],
            target: "current",
        });
    }

    openAction(xmlid) {
        return this.action.doAction(xmlid);
    }

    showEmployee(employeeId) {
        if (!employeeId) {
            return;
        }
        this.state.tab = "employees";
        this.loadDetail(employeeId);
    }

    closeDetail() {
        this.state.detail = null;
    }

    // ------------------------------------------------------------------ owner actions
    async deviceAction(row, act) {
        const run = async () => {
            const res = await this.call("device_action", [row.id, act.action]);
            if (res.action) {
                // reject / suspend / revoke: the existing form asks for the written reason
                await this.action.doAction(res.action, { onClose: () => this.loadAll() });
                return;
            }
            this.notification.add(_t("Done: %(what)s %(name)s", {
                what: this.actionLabel(act.action),
                name: row.name,
            }), { type: "success" });
            await this.loadAll();
        };
        if (act.needs_reason) {
            await run();
            return;
        }
        this.dialog.add(ConfirmationDialog, {
            title: this.actionLabel(act.action),
            body: _t("%(what)s “%(name)s”?", {
                what: this.actionLabel(act.action),
                name: row.name,
            }),
            confirmLabel: this.actionLabel(act.action),
            confirm: run,
            cancel: () => {},
        });
    }

    revokeSession(session) {
        this.dialog.add(ConfirmationDialog, {
            title: _t("Revoke browser session"),
            body: _t("Sign out %(login)s on %(device)s now?", {
                login: session.login,
                device: session.device,
            }),
            confirmLabel: _t("Revoke"),
            confirm: async () => {
                await this.call("revoke_session", [session.id]);
                this.notification.add(_t("Session revoked."), { type: "success" });
                await this.loadAll();
            },
            cancel: () => {},
        });
    }

    exportCsv(kind) {
        const url =
            `/sg/dashboard/export/${encodeURIComponent(kind)}` +
            `?filters=${encodeURIComponent(JSON.stringify(this.payload()))}` +
            `&table=${encodeURIComponent(JSON.stringify(this.tablePayload()))}`;
        window.location.assign(url);
    }
}

registry.category("actions").add("secure_guard_dashboard.main", SecureGuardOwnerDashboard);
