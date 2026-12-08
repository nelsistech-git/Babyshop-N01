# Security - Phase 10

## Goal
An installed browser or agent talks to **one** Odoo deployment and never to another company's, even if its
configuration is edited, DNS is poisoned, or a database is swapped.

## Mechanism
1. **Deployment ID** - random UUIDv4 per company, generated once, not editable (even by administrators; the ORM
   refuses writes), unique in the database.
2. **Signed identity** - `/server/identity` is signed with the tenant key. Installed software pinned that key at
   activation, so a server that does not hold it cannot produce a valid identity. The client's own random nonce
   is inside the signed body: old answers cannot be replayed. A clock that is wrong does **not** lock anyone out.
3. **Installer expectation** - the exported configuration names the expected deployment ID. Before a licence
   serial leaves the computer, the client checks the server's deployment ID (unsigned, catches mistakes and
   wrong URLs); after activation it verifies the signature and stores the **binding**
   `{origin, deployment_id, allowed_origins}` in its protected store.
4. **Every start** - the configured address must equal the bound origin (offline check). A different address is
   refused *before any network call*: no credentials, serial or token is sent.
5. **Moving a server** - only to an address the old server announced: add it to *Authorised successor addresses*,
   wait until installations connect (they store the list), then change the server address. The new server must
   present the same deployment ID signed by the same tenant key. An unannounced address is never followed.
6. **Legacy installs** (before Phase 10) are *unbound* and keep working; the first verified identity binds them.
   Residual risk: until that moment they rely on the tenant check and the pinned tenant key only.

## What this does not protect against
* Theft of the tenant private key (then identities can be forged). Keys are encrypted at rest (Phase 03).
* An attacker who controls the company's own Odoo.
* TLS: certificate validation is unchanged and never bypassed (optional SPKI pinning remains as in Phase 04/06).

## Network observation
* The **public IP is whatever this server observed** on the authenticated request. Clients cannot supply it.
* **Local IPs** are device-reported, restricted to private / link-local ranges, labelled as reported, never proof of location.
* Behind a proxy the observed address is only correct with `proxy_mode = True`; diagnostics detects the common misconfiguration.
* Egress checks **compare** the observed address with a gateway's declared static addresses. Nothing is blocked,
  rewritten, tunnelled or hidden. The product contains no IP-spoofing or concealment feature.
* Connection history is immutable through the ORM, company-scoped by record rule and deleted by a retention job.

## Authorisation (reuses device roles)
| Action | Role |
|---|---|
| See deployment, gateways, connections, reassignment history | Device Viewer |
| Edit gateways, reassign a computer's office/employee | Device Manager |
| Edit deployment profile, export client config, move a device between licences | Device Owner |
Every reassignment needs a written reason and is appended to an immutable history (plus licence and device logs).
Cross-company moves are refused (tenant isolation); see MULTI-OFFICE.md for the supported procedure.
