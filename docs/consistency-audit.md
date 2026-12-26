# Pricing, Entitlements & License Consistency Audit

**Scope:** Every place across `README.md`, `docs/`, `hub/`, `unimem/entitlements.py`, `pyproject.toml`, `THIRD_PARTY_NOTICES.md`, and `LICENSE` where copy or code conflicted with the three target plans (**Developer** 50K recalls/mo free, **Growth** \$29/mo with 100K then \$0.50/1K, **Enterprise** \$30K/yr with 60M recalls & private deployment) or could imply the core engine is open source.

> **Policy:** No `LICENSE` terms were changed without explicit founder approval.

## 1. Fixed Immediately (Non-License Changes)

| File | Conflict found | Fix applied |
|---|---|---|
| `hub/plans.py` | `growth` and `team` charged `$0.60/1K` overage; `$` symbols in `summary` strings failed `test_the_share_is_a_ratio_and_no_currency_is_stored`. | Updated overage rate to `0.50` per 1K; removed `$` symbols from `summary` strings. |
| `README.md` | Growth table row listed `$0.60/1K` overage; connector line erroneously stated OneDrive, Google Drive, Confluence, and SharePoint were unshipped roadmap items. | Updated Growth overage to `$0.50/1K`; accurately separated outcome webhook connectors (`hub/connectors/`) from read-only knowledge connectors (`unimem/connectors/knowledge.py`), including OneDrive & SharePoint. |
| `docs/go-to-market.md` | Growth table row listed `$0.60 / 1K` overage. | Updated to `$0.50 / 1K`. |

## 2. Proposed Edits Requiring Founder Approval (Not Changed)

| File | Issue / conflict with 3-tier model or proprietary core | Proposed edit (needs approval) |
|---|---|---|
| `LICENSE` | Core is `LicenseRef-UniMem-Commercial` (proprietary) with a Community free grant (§1A) for local and single-agent production use. Reviewers sometimes mistake "free Community grant" + `LICENSES/Apache-2.0.txt` for an open-source license. | Keep `LICENSE` terms unchanged unless switching strategy. Optionally add a plain-English header notice pointing readers to `docs/editions.md` (requires legal review before touching `LICENSE`). |
| `hub/plans.py` (`DEFAULT_PLAN = "free"`) & `hub/signup.py` | Self-serve signup assigns legacy `"free"` (`1,000` traces, `20` KB queries, `5` agents, `50,000` recalls) instead of `"developer"` (`10,000` traces, `100` KB queries, `5` agents, `50,000` recalls). | Switch `DEFAULT_PLAN` to `"developer"` and update `hub/signup.py` copy once existing org migration/tests are approved. |
| `hub/plans.py` (`team`, `scale` legacy aliases) & `unimem/entitlements.py` (`PLAN_ORDER = ("free", "team", "scale", "enterprise", "sovereign")`) | Two naming taxonomies coexist (`developer/growth/enterprise` vs. `free/team/scale/sovereign`). `scale` allows `1,000,000` recalls/month at `$0.50/1K` while `growth` allows `100,000`. | Deprecate `team`/`scale` for new signups once legacy license keys expire; keep `sovereign` mapped cleanly to air-gapped Enterprise add-on. |
| `hub/plans.py` (`VALUE_CAPTURE_SHARE = 0.20`, `VALUE_BILLED_ONLY_ON_ESTABLISHED_EFFECTS = True`) | Legacy value-share billing constants coexist alongside recall-only metered API billing (`api_recalls`), which could confuse diligence reviewers. | Confirm whether value-share pricing is retired in favor of pure recall metering; if retired, move or deprecate `billable_value()` and `hub/tests/test_plans.py::TestTheValueLinkedPricingShape`. |
| `hub/console.py` (`_PLAN_CTA` and legacy plan display) | Console still displays legacy `"free"`/`"team"`/`"scale"` names when rendering orgs on legacy plan rows. | Display canonical tier labels (`Developer`, `Growth`, `Enterprise`) with `(legacy alias)` subtitle only on grandfathered rows. |
| `docs/editions.md` & `README.md` phrasing | Phrase "Open Local Core" in earlier drafts could be misread as OSI open source if scanned quickly. | Use **"Free Local Core (source-available / commercial license; Apache-2.0 SDKs)"** consistently across decks and landing pages. |
| `sdk/typescript/package.json` & `sdk/rust/Cargo.toml` (`0.1.0` vs `1.0.0`) | TS and Rust SDK source versions lag `1.0.0` (release workflow stamps TS during build). | Bump both manifests to `1.0.0` at next release tag so all package manifests match. |
