# Organisation configuration and deployment

This is the initial W1/W4 inventory for M0 discovery. It describes the application checkout and a proposed bootstrap contract. FK Cēsis is the compatibility reference. Verify the deployed profile with the operator before designing a migration. [Platform scope](superpowers/plans/2026-12-23-documentation-and-platform-scope.md)

## Current inventory

| Class and owner | Current source and behaviour | Compatibility and change boundary |
| --- | --- | --- |
| Club profile, designated club administrator | Club names and logo references are spread through staff and parent templates, admin branding and static assets. [Shared logo include](../templates/includes/site_logo.html) · [Hub](../templates/admin_hub/base_hub.html) · [Admin](../apps/core/apps.py) | Extract one validated display profile. Preserve current branding on adoption. Use a reviewed asset reference with an explicit format and size limit. |
| Club billing identity, designated finance staff with operator review | Native bills use club requisites from source. Local settings use the club account for both PDF payment instructions and FiDAViSta account binding. The invoice series is configurable and falls back to a club-specific prefix. [Club requisites](../apps/billing/club.py) · [Settings](../fk_cesis_mms/settings.py) · [Native issuance](../apps/billing/native_issuance.py) | Validate issuer fields and bank-account ownership before activation. Preserve the active series, bank source identity and numbering history. Apply changes to future issuance through an explicit transition. Saved originals and imports retain their evidence. |
| Club agreement policy, designated club administrator | New agreements select the local backend by default. Local PDFs combine a versioned template with a frozen data snapshot. Existing DocuSeal records retain their backend. The agreement number prefix has a club-specific default. [Document generation](../apps/agreements/document_generation.py) · [Template](../templates/agreements/pdf/v1_2026_11.html) · [Local PDF operations](local-agreement-pdfs.md) | Propose reviewed template versions and typed options. Keep signed bytes, generated snapshots, numbering and archival routes available. Validate changes on future agreements before activation. |
| Club membership policy, authorised staff | Training groups and membership plans are stored in the database. Plans support fee, season, installments, default selection and skip months. Family tiers and some local exclusions are enforced in code. [Groups](../apps/members/models.py) · [Plans](../apps/billing/models.py) · [Family rules](../apps/billing/services.py) · [Native issuance](../apps/billing/native_issuance.py) | Reuse existing plan records. Identify fixed assumptions and which may become club options. During adoption retain the current policy and previously confirmed installment amounts. Plan edits need an explicit effective period. |
| Club registration policy, designated club administrator | Submission requirements and supporting document checks are enforced by domain services and forms. Optional OCR uses a deployment provider. [Registration service](../apps/registrations/services.py) · [Forms](../apps/registrations/forms.py) · [Documents](../apps/documents/models.py) | Propose a finite set of supported fields and document policies. Keep existing application states and make policy version changes explicit for in-progress drafts. Minimise collection and verify impacted approvals. |
| Latvian policy and product defaults, application maintainers | Latvian copy, Riga time, personal-code validation, VZD address data, EUR native billing and Swedbank FiDAViSta support are current assumptions. Address region filtering is configurable. [Settings](../fk_cesis_mms/settings.py) · [CSV](../apps/members/import_csv.py) · [Address guide](guides/address-autocomplete.md) · [Statement imports](../apps/billing/native_statement_import.py) | Start with one reviewed Latvian profile. Classify each assumption before exposing it as a club choice. Keep time zone, currency, rounding, recognition date and bank-format changes within financial review. |
| Deployment, service operator | Environment values take precedence over the local dotenv fallback. Settings include site origin, allowed hosts, mail senders, providers, secret keys and billing gates. Docker mounts storage separately. Web and worker share a Django ORM broker through their database. [Settings](../fk_cesis_mms/settings.py) · [Runtime contract](runtime-contract.md) | Give each instance its own routes, database role, credentials, mounts, backup namespace and release history. Preserve FK Cēsis resource names and recovery keys during adoption. Version both web and worker as one deployment. |

The compatibility fixture should reproduce FK Cēsis’s current behaviour with fictional identities. Include Latvian registration, existing-member import and matching, training groups, the established agreement paths, the approved native billing and reconciliation rules and verified parent access. Pin representative agreement and invoice originals, balances and identifiers across migration and configuration changes. Confirm active deployment settings and approval state separately. [Business rules](business-rules.md) · [Local billing](local-billing.md) · [Readiness and approvals](w2-readiness.md)

## Proposed bootstrap contract

This is a candidate for joint review with the infrastructure repository. The example is logical input for provisioning and has no current application loader.

```yaml
schema_version: 1
instance_id: fictional-basketball
site_origin: https://basketball.example.invalid
organisation:
  display_name: Fictional Basketball Club
  locale_profile: lv-LV
  branding_asset: basketball-example
policy:
  agreement_profile: synthetic-lv
  registration_profile: synthetic-youth
  billing_profile: synthetic-monthly
```

- Validate the schema version, required fields and supported profiles before provisioning. Instance IDs and host routes must be unique in inventory. Treat instance identity as stable across updates.
- Resolve database, storage, backup, release, email and secret references through operator inventory. Keep secret values, personal identifiers and production bank details outside the bootstrap file. Reject operator-owned settings in club-editable fields.
- Seed supported product and locale defaults for a new instance, apply explicit authorised organisation settings, then use validated database values for routine club edits. Resolve host routing, keys, credentials and activation switches from operator configuration. Define precedence per field before adding a loader.
- Repeating bootstrap should converge without duplicating seeds or overwriting authorised club edits. Use explicit edits or migrations for changed policy. Record the actor, effective date and configuration version for changes affecting terms or documents.
- Verify with a second fictional club on the same accepted release and with independent storage, credentials, routing and backups. Compare both clubs’ records before and after reprovisioning and restoring the second club. Exercise negative access through parent and staff URLs as well as database and file boundaries. [Programme and acceptance scenarios](superpowers/specs/2026-12-10-club-mms-productisation-programme-v0.2.md)

## Discovery still to complete

Expand template, asset, email, seed and locale searches into a typed configuration map with owner, validation, precedence and effective-date rules per field. Reconcile this map against live deployment configuration through an authorised operator review. Confirm the configuration exchange, inventory ownership, migration rollback or forward recovery and isolation checks with the infrastructure repository before implementation. This inventory covers source examples and compatibility requirements. It gives no cross-club isolation or deployment evidence. [Delivery gates](superpowers/plans/2026-12-23-documentation-and-platform-scope.md#delivery-sequence)
