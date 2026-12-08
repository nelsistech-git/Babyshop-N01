# Administrator guide - offices, networks, servers

## Model
* **One Odoo database = one or more companies (tenants).** Each company has one *deployment profile*
  (Secure Guard > Configuration > Server & Tenant): server address, API path, Tenant ID, permanent deployment ID.
* A software company or group running **several Odoo servers** keeps one profile per server; each server only
  ever knows its own tenants. Installers are produced from the matching profile, so a browser or agent cannot be
  pointed at a different company's server by mistake - the server refuses to be bound and the client refuses to talk.

## Offices
Offices (Phase 06) hold their **public** address ranges. Phase 10 adds: egress policy, VPN gateways, the
computers and connection history of the office. Assigning a computer is always an owner/manager decision; an
address match is only a *suggestion*.

## Connection history
*Secure Guard > Network & Offices > Connection History*: one row per continuous connection from one public
address (device, product, employee, office, public IP, local IP if reported, change flag, egress, first/last
activity, online/offline). Filters: current, address changed, not through gateway, browser, agent.
Roaming laptops legitimately create many rows. Retention is configurable (default 180 days).

## Static egress IP through an approved VPN gateway (architecture)
```
 Office / remote PC --(company VPN: WireGuard / IPsec / OpenVPN)--> company gateway (static public IP) --> Internet --> Odoo
```
1. The **company** operates the gateway (cloud VM or firewall) with a static public address. This product neither
   installs nor configures VPN software and stores no VPN keys or passwords.
2. Create the record: *Configuration > VPN Gateways*: name, kind, host name, **static egress addresses** (public,
   /24 or smaller), offices that use it; *Activate*.
3. On each office set **Egress policy = expect**. Every later connection of that office's computers is compared
   with the gateway's addresses and marked *Through company gateway* or *NOT through company gateway*
   (VPN off, split tunnelling, roaming). A mismatch posts a note on the office. **Nothing is blocked.**
4. Optionally restrict the ERP at the network edge (nginx `allow` / firewall) to the gateway's addresses so the
   company enforces it where it belongs.

## Reassigning a computer
Computer form > **Reassign**: new office and/or employee + reason. Same company only. Logged in the computer's
event log, chatter and *Reassignment History*.

## Moving a licensed device to another licence (same company)
Computer form > **Move to licence** (owners): the target must be active, have a free device slot and free
browser/agent installation slots, and must not already hold the computer. Installations keep working and get a
lease from the new licence at their next refresh (lease versions only increase).

## Moving a computer to another COMPANY / tenant
Not a reassignment: the installation's keys and policies are bound to its tenant. Procedure: *Revoke* it in the
old company, uninstall (or reset) the agent/browser, install with the **new company's** client configuration and
serial, approve it there. History stays with the old company. This is deliberate tenant isolation.

## Changing the Odoo server address
See SECURITY.md item 5. In short: announce -> wait -> switch. Run diagnostics afterwards; check that
`web.base.url` agrees.

## Diagnostics
* **Server** - deployment profile > *Run diagnostics* (also daily): tenant, signing key, secrets configured,
  address, web.base.url, HTTPS enforcement, proxy / observed addresses, database latency, scheduled jobs,
  licences expiring, computers without office, gateways, offices expecting a gateway. No secrets are shown.
* **Computer** - computer form > *Connection check*: last connection, observed IP vs office ranges, gateway status,
  address changes, local IP, licence.
* **Client** - the browser's launcher exposes a read-only connection check (`sg.diagnose()`): configuration, address,
  binding, reachability, company, server identity, clock difference, licence. Certificate problems are reported, never bypassed.
