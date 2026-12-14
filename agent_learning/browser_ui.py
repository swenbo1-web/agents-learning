"""Offline browser presentation; project material is always rendered as text.

UI translations are deliberately local and finite. Automatic DOM translation
would also inspect evidence and can send unknown strings to a remote service.
Access, review and administrator tokens stay in memory, never browser storage.
"""

from .browser_admin_flow import FLOW_HTML, FLOW_JAVASCRIPT
from .browser_workload_ui import WORKLOAD_HTML, WORKLOAD_JAVASCRIPT
from .browser_reader_ui import READER_CSS, READER_JAVASCRIPT
from .browser_theme import BROWSER_THEME_CSS
from .browser_errors import ERROR_JAVASCRIPT
from .browser_admin_loading import LOADING_JAVASCRIPT
from .browser_phase_review import PHASE_HTML, PHASE_JAVASCRIPT
from .browser_candidate_references import REFERENCE_HTML, REFERENCE_JAVASCRIPT

HTML = """<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>agents-learning</title><link rel="stylesheet" href="/style.css"><script defer src="/app.js"></script></head>
<body><header><div><span class="eyebrow">AGENTS-LEARNING / LOCAL KNOWLEDGE</span><h1 data-i18n="heading">Project knowledge, ready to review</h1><p data-i18n="subtitle">Find experience, inspect its evidence, and decide what to publish.</p></div>
<div class="header-controls"><label for="language" data-i18n="language">Language</label><select id="language"><option value="en">English</option><option value="zh-CN">简体中文</option></select><span id="mode" class="badge" data-i18n="readOnly">Read only</span></div></header>
<main><section id="login" class="panel login"><h2 data-i18n="connectTitle">Connect to your local knowledge</h2><p class="muted" data-i18n="tokenNote">Access codes remain in this page's memory. Nothing is sent to a translation service.</p>
<label for="token" data-i18n="accessCode">Access code</label><input id="token" type="password" autocomplete="off" spellcheck="false">
<label for="review-token" data-i18n="reviewCode">Review code (only for a review-enabled session)</label><input id="review-token" type="password" autocomplete="off" spellcheck="false">
<label for="admin-token" data-i18n="adminCode">Administrator control code (only for a control-enabled session)</label><input id="admin-token" type="password" autocomplete="off" spellcheck="false"><button id="connect" class="primary" data-i18n="connect">Connect</button></section>
<div id="loading" role="status" hidden data-i18n="loading">Reading local data…</div><div id="error" role="alert" hidden></div>
<section id="application" hidden><div class="project-line"><div><span class="eyebrow" data-i18n="currentProject">CURRENT PROJECT</span><strong id="project"></strong><p id="project-context"></p></div><div class="button-row"><button id="refresh" data-i18n="refresh">Refresh</button><button id="disconnect" data-i18n="disconnect">Disconnect</button></div></div>
<div id="stats" class="stats"></div><p id="mode-note" class="note"></p>
<details id="knowledge-health" class="panel"><summary><span data-i18n="healthHeading">Knowledge check</span><span id="health-state" class="badge"></span></summary><p class="note" data-i18n="healthNote">A local check of active knowledge after upgrading. Hosts share its progress; viewing this report does not run models or change knowledge. Missing fields are suggestions, not proof of an incorrect conclusion.</p><div id="health-result" aria-live="polite"></div><p id="health-error" class="note" role="status" hidden></p><div class="button-row"><button id="health-refresh" data-i18n="healthRefresh">Refresh report</button><button id="health-previous" data-i18n="previous">Previous</button><button id="health-next" data-i18n="next">Next</button></div></details>
<section id="unresolved" class="panel" hidden aria-live="polite"><h2 data-i18n="unresolvedHeading">A decision is awaiting its receipt</h2><p class="note" data-i18n="unknownResult">The result is not confirmed. Retry the same decision to retrieve its receipt; do not create another one.</p><button id="resume-plan" data-i18n="recoverDecision">Retrieve the previous decision</button></section>
<nav aria-label="Views" data-i18n-aria="views"><button data-view="knowledge" class="selected" data-i18n="knowledge">Knowledge</button><button data-view="candidates" data-i18n="candidates">Candidate review</button><button data-view="events" data-i18n="events">Event timeline</button><button data-view="admin" data-i18n="admin">Administrator queue</button><button id="admin-control-tab" data-view="admin-control" data-i18n="adminControl" hidden>Administrator settings</button></nav>
<section id="admin-control-panel" class="panel" hidden aria-labelledby="admin-control-heading"><div class="page-line"><div><span class="eyebrow" data-i18n="adminControlEyebrow">PROJECT / HOST ADMINISTRATOR</span><h2 id="admin-control-heading" data-i18n="adminControl">Administrator settings</h2></div><span id="admin-state" class="badge"></span></div>
<p class="note" data-i18n="adminConsent">Enabling starts bounded knowledge review with your host model and uses its quota. Candidates still require publication approval; historical imports remain separately authorized.</p><div id="admin-scope" class="muted"></div><div id="admin-status-cards" class="stats admin-stats"></div><div id="admin-readiness" class="checks"></div>
<section id="admin-unresolved" class="checks blocked" hidden aria-live="polite"><strong data-i18n="adminUnknownTitle">A control request is awaiting its receipt</strong><p data-i18n="adminUnknown">Keep this page open. Retrieve or retry the same request before changing other settings.</p><button id="admin-retry" data-i18n="adminRecover">Retrieve or retry this request</button></section>
<div id="admin-result" class="checks ready" hidden aria-live="polite"></div><p id="admin-poll-error" class="note" role="status" hidden></p><button id="admin-read-retry" class="quiet" data-i18n="adminReadRetry" hidden>Reload basic settings</button>
<div class="admin-form-grid"><div class="admin-model"><h3 data-i18n="adminModelHeading">Choose the review model</h3><label for="admin-model-mode" data-i18n="adminModelMode">Model selection</label><select id="admin-model-mode"><option value="first" data-i18n="modelFirst">First observed project model</option><option value="default" data-i18n="modelDefault">Host CLI default</option><option value="current" data-i18n="modelCurrent">Auto-follow the source conversation</option><option value="fixed" data-i18n="modelFixed">Fixed model identifier</option></select><p id="admin-model-help" class="note"></p><p id="admin-first-binding" class="muted"></p>
<div id="admin-model-comparison" class="note" hidden><p id="admin-model-comparison-text"></p><button type="button" id="admin-follow-source" data-i18n="adminFollowSource" hidden>Choose automatic follow</button></div>
<div id="admin-fixed-fields" hidden><label for="admin-model" data-i18n="adminFixedModel">Fixed model identifier</label><input id="admin-model" type="text" maxlength="200" autocomplete="off" spellcheck="false" placeholder="model-id"><label for="admin-observed-models" data-i18n="adminObserved">Observed model identifiers</label><select id="admin-observed-models"><option value="" data-i18n="adminObservedChoose">Choose an observed model or type an identifier</option></select><p class="note" data-i18n="adminObservedNote">These identifiers came from project root conversations. Observation does not guarantee availability for the current account.</p></div><label class="admin-summary-switch"><input id="admin-summary-enabled" type="checkbox"><span data-i18n="adminSummaryEnabled">Organize conversation summaries using the project model budget</span></label><p class="note" data-i18n="adminSummaryNote">Optional. Public work records remain searchable without AI summaries. Summaries do not publish knowledge.</p><p class="note" id="admin-summary-strategy"></p><label class="admin-summary-switch"><input id="admin-auto-publish" type="checkbox"><span data-i18n="autoPublishLabel">Automatically publish future verified operation solutions</span></label><label for="admin-publication-mode" data-i18n="publicationMode">Publication policy</label><select id="admin-publication-mode"><option value="tiered" data-i18n="tiered">Tiered publication</option><option value="verified_operation_solutions" data-i18n="verified_operation_solutions">Verified operation solutions only</option></select><p class="note" data-i18n="autoPublishNote">Source references remain unverified. Disputes require review.</p></div>
<div><h3 data-i18n="adminBudgetHeading">Limit review work</h3><p class="budget-scope" data-i18n="adminGlobalBudget">Project budget: these limits apply only to the current project across hosts. Global protection is configured separately.</p><label for="admin-frequency-preset" data-i18n="adminFrequencyPreset">Review frequency preset</label><select id="admin-frequency-preset"><option value="light" data-i18n="presetLight">Light / Economical (15/day · 2/batch)</option><option value="balanced" data-i18n="presetBalanced">Balanced (Recommended · 100/day · 5/batch)</option><option value="active" data-i18n="presetActive">Active / High-Frequency (300/day · 10/batch)</option><option value="minimal" data-i18n="presetMinimal">Minimal / On-Demand (5/day · 1/batch)</option><option value="custom" data-i18n="presetCustom">Custom advanced limits</option></select><p id="admin-preset-help" class="note"></p><details id="admin-advanced-limits" class="admin-details"><summary data-i18n="adminAdvancedLimits">Advanced fine-tuning (daily cap, batch size &amp; timeouts)</summary><div class="admin-limit-grid"><div><label for="admin-daily-calls" data-i18n="adminDailyCalls">Calls per UTC day</label><input id="admin-daily-calls" type="number" min="0" max="100000" step="1"></div><div><label for="admin-batch-calls" data-i18n="adminBatchCalls">Calls per small batch</label><input id="admin-batch-calls" type="number" min="1" max="20" step="1"></div><div><label for="admin-batch-seconds" data-i18n="adminBatchSeconds">Batch time budget (seconds)</label><input id="admin-batch-seconds" type="number" min="1" max="600" step="1"></div><div><label for="admin-run-seconds" data-i18n="adminRunSeconds">Runner time budget (seconds)</label><input id="admin-run-seconds" type="number" min="1" max="3600" step="1"></div></div></details><p class="note" data-i18n="adminBudgetNote">Time allowances bound scheduling; model completion and cleanup may take longer. Unknown usage is not zero usage.</p></div></div>
__PHASE_HTML__
__REFERENCE_HTML__
<div id="admin-edit-note" class="note"></div><div class="button-row admin-command-row"><button id="admin-enable" class="primary" data-i18n="adminEnable">Save and enable review</button><button id="admin-save" data-i18n="adminSave">Save settings</button><button id="admin-wake" data-i18n="adminWake">Check and continue</button><button id="admin-disable" class="danger-quiet" data-i18n="adminDisable">Disable review</button><button id="admin-reset" class="quiet" data-i18n="adminReset">Reload saved settings</button></div><p class="note" data-i18n="adminStopNote">Disabling prevents new calls; an already started call may finish. Closing this page does not disable the saved policy.</p>
<details class="admin-details"><summary data-i18n="adminGlobalProtection">Global protection for all projects</summary><p class="note" data-i18n="adminGlobalProtectionNote">This cap applies to all projects in this knowledge directory. Saving does not enable an administrator or start reviews.</p><label for="admin-global-calls" data-i18n="adminGlobalDaily">All-project daily call cap (UTC)</label><input id="admin-global-calls" type="number" min="0" max="100000" step="1"><button id="admin-global-save" data-i18n="adminGlobalSave">Save all-project cap</button></details>
<section id="admin-recovery" class="admin-details" aria-live="polite"></section>
__ADMIN_FLOW_HTML__
<details class="admin-details"><summary data-i18n="adminStatusDetails">Queue, usage and blocked work</summary><div id="admin-queue-details"></div><div id="admin-usage-details"></div><p class="note" data-i18n="adminHistorySeparate">Historical import cases are excluded from this automatic queue. Failed or unknown calls require explicit review before retry.</p></details></section>
<section id="browser-list-panel" class="panel" aria-labelledby="view-heading"><div class="view-intro"><div><h2 id="view-heading"></h2><p id="view-description" class="muted"></p></div></div>
<div id="filters" class="filters"><div class="filter-field search-field"><label for="query" data-i18n="searchLabel">Search titles and content</label><input id="query" data-i18n-placeholder="searchPlaceholder" placeholder="Error code, tool, or keyword" maxlength="200"></div>
<div class="filter-field"><label for="state" data-i18n="publicationState">Publication state</label><select id="state" aria-label="Publication state" data-i18n-aria="publicationState"><option value="active" data-i18n="active">Active</option><option value="all" data-i18n="allStates">All states</option><option value="revoked" data-i18n="revoked">Revoked</option></select></div>
<div class="filter-field"><label for="category" data-i18n="category">Category</label><select id="category" aria-label="Category" data-i18n-aria="category"><option value="" data-i18n="allCategories">All categories</option><option value="project" data-i18n="projectCategory">Project</option><option value="operation" data-i18n="operation">Operation</option><option value="professional" data-i18n="professional">Professional</option><option value="mixed" data-i18n="mixed">Mixed</option><option value="unknown" data-i18n="unknown">Unknown</option></select></div><button id="search" class="primary" data-i18n="search">Search</button><button id="clear-filters" class="quiet" data-i18n="clearFilters">Reset filters</button></div>
__WORKLOAD_HTML__
<div id="candidate-tools" hidden><div class="page-line"><div><h2 data-i18n="reviewHeading">Turn useful candidates into knowledge</h2><p class="muted" data-i18n="reviewHint">Inspect the content and evidence. A preview fixes the exact items before you confirm.</p></div><select id="candidate-status" aria-label="Candidate state" data-i18n-aria="candidateState"><option value="pending" data-i18n="pending">Pending</option><option value="candidate" data-i18n="candidate">Candidates</option><option value="deferred" data-i18n="deferred">Deferred</option><option value="rejected" data-i18n="rejected">Rejected</option><option value="published" data-i18n="published">Published</option><option value="all" data-i18n="allStates">All states</option></select></div>
<div class="selection-bar"><label class="check-label"><input id="select-page" type="checkbox"><span data-i18n="selectPage">Select this page</span></label><strong id="selection-count"></strong><button id="clear-selection" class="quiet" data-i18n="clear">Clear</button></div>
<label for="review-reason" data-i18n="reasonLabel">Review note (optional)</label><textarea id="review-reason" maxlength="2000" rows="2" data-i18n-placeholder="reasonPlaceholder" placeholder="Reason for this decision"></textarea>
<div class="button-row review-actions"><button id="approve-selected" data-review="approve" class="primary" data-i18n="previewApprove">Preview approval</button><button id="defer-selected" data-review="defer" data-i18n="previewDefer">Preview deferral</button><button id="reject-selected" data-review="reject" class="danger-quiet" data-i18n="previewReject">Preview rejection</button></div><p id="review-access-note" class="note"></p><button id="view-receipt" data-i18n="viewReceipt" hidden>View last decision result</button></div>
<div class="page-line"><span id="page-label" class="muted" role="status" aria-live="polite"></span><div class="button-row"><button id="previous" data-i18n="previous">Previous</button><button id="next" data-i18n="next">Next</button></div></div><div id="list" tabindex="-1"></div></section>
<dialog id="receipt-dialog" aria-labelledby="receipt-heading"><section id="receipt" class="panel receipt" hidden aria-live="polite"><div class="page-line receipt-heading"><h2 id="receipt-heading" data-i18n="receipt">Decision receipt</h2><button id="close-receipt" data-i18n="close">Close</button></div><div id="receipt-error" role="alert" hidden></div><div id="receipt-summary"></div><div id="receipt-items"></div></section></dialog>
<dialog id="detail-dialog" aria-labelledby="detail-title"><section id="detail" class="panel" hidden><div class="reader-heading"><div class="page-line"><div><span id="detail-kind" class="eyebrow"></span><h2 id="detail-title" tabindex="-1"></h2></div><button id="close-detail" data-i18n="closeDetail">Close details</button></div><div id="detail-review-actions" class="button-row" hidden><button data-single-review="approve" class="primary" data-i18n="previewApprove">Preview approval</button><button data-single-review="defer" data-i18n="previewDefer">Preview deferral</button><button data-single-review="reject" class="danger-quiet" data-i18n="previewReject">Preview rejection</button></div><div id="detail-error" role="alert" hidden></div><div id="detail-receipt-host"></div></div><p class="note" data-i18n="detailReading">Read content and evidence here. Closing returns to the same list position.</p><div id="detail-meta" class="tags"></div><div id="detail-context"></div><div id="preflight"></div>

<div id="detail-tabs" class="section-tabs"><button data-section="content" data-i18n="content">Content</button><button data-section="applicability" data-i18n="applicability">Applies when</button><button data-section="limitations" data-i18n="limitations">Limitations</button></div><pre id="detail-text" translate="no"></pre>
<div class="page-line"><span id="field-label" class="muted"></span><div class="button-row"><button id="field-previous" data-i18n="previousSection">Previous section</button><button id="field-next" data-i18n="nextSection">Next section</button></div></div>
<div id="candidate-evidence" hidden><h3 data-i18n="evidence">Evidence</h3><p class="muted" data-i18n="originalNote">Knowledge, evidence, paths, and code are shown in their original language.</p><div id="evidence-items"></div><div class="page-line"><span id="evidence-label" class="muted"></span><div class="button-row"><button id="evidence-previous" data-i18n="previous">Previous</button><button id="evidence-next" data-i18n="next">Next</button></div></div></div>
<div id="knowledge-history"><h3 data-i18n="sources">Sources and health</h3><div id="sources"></div><h3 data-i18n="revisions">Content revisions</h3><div id="revisions"></div><button id="more-revisions" hidden data-i18n="more">Show more</button><h3 data-i18n="actions">Publication and governance</h3><div id="actions"></div><button id="more-actions" hidden data-i18n="more">Show more</button><h3 data-i18n="sourceEvents">Source event timeline</h3><div id="source-events"></div><button id="more-events" hidden data-i18n="more">Show more</button></div></section></dialog>
</section></main><footer><span id="footer-note" data-i18n="footer">Local SQLite · No model calls for browsing or approval · Offline interface translations</span></footer>
<dialog id="review-dialog" aria-labelledby="plan-heading"><div class="dialog-heading"><div><span class="eyebrow" data-i18n="decisionPreview">DECISION PREVIEW</span><h2 id="plan-heading"></h2></div><button id="close-plan" data-i18n="cancel">Cancel</button></div><p class="note" data-i18n="fixedPlan">This preview is a fixed selection. The server rechecks every item when you confirm; evidence levels remain unchanged.</p><p id="plan-meta" class="muted"></p><p id="plan-reason" translate="no"></p><div id="plan-items"></div><div id="plan-error" role="alert" hidden></div><div class="dialog-footer"><button id="confirm-plan" class="primary"></button><button id="cancel-plan" data-i18n="cancel">Cancel</button></div></dialog>
</body></html>"""

CSS = """.admin-form-grid .admin-summary-switch{display:flex;align-items:center;gap:8px}
.admin-form-grid .admin-summary-switch input[type=checkbox]{display:inline-block;width:17px;margin:0}
*{box-sizing:border-box}
body{margin:0;background:#f3f5f3;color:#1d3029;font:15px/1.6 system-ui,-apple-system,BlinkMacSystemFont,"Segoe UI",sans-serif}
header,main,footer{max-width:1200px;margin:auto;padding:26px 36px}
header{padding-top:36px;display:flex;align-items:flex-start;justify-content:space-between;gap:28px}
h1{font-size:34px;line-height:1.2;font-weight:650;letter-spacing:-1px;margin:12px 0}
h2{font-size:21px;line-height:1.35;margin:0 0 10px}
h3{font-size:17px;margin:26px 0 12px}
p{margin:8px 0}
.eyebrow{display:block;font-size:11px;font-weight:700;letter-spacing:1.8px;color:#697e71}
header p{color:#63766b;max-width:640px}
.header-controls{display:flex;align-items:center;gap:10px;flex-wrap:wrap;justify-content:flex-end}
.header-controls label{font-size:12px}
.badge,.tag{display:inline-block;border-radius:18px;padding:4px 11px;background:#e3ebe5;color:#3e6450;font-size:12px;white-space:nowrap}
.badge.review{background:#1d6146;color:#fff}
.panel{background:#fff;border:1px solid #dce4dd;border-radius:14px;padding:24px;margin:20px 0;box-shadow:0 3px 12px #1d302904}
.login{max-width:650px;margin:20px auto}
.login label{display:block;margin-top:18px}
.login input{display:block;width:100%;margin:6px 0 18px}
button,input,select,textarea{font:inherit;color:inherit;border:1px solid #cbd7ce;border-radius:7px;padding:9px 12px;background:#fff}
button{cursor:pointer;font-weight:550;line-height:1.4;transition:background .15s,border-color .15s}
button:hover{background:#eef4ef;border-color:#8aa694}
button:focus-visible,input:focus-visible,select:focus-visible,textarea:focus-visible{outline:3px solid #80b5a3;outline-offset:2px}
button.primary{background:#236649;border-color:#236649;color:#fff}
button.primary:hover{background:#164c35}
button.danger-quiet{color:#a64537}
button.quiet{border-color:transparent;background:transparent}
button:disabled,input:disabled,select:disabled,textarea:disabled{opacity:.45;cursor:default}
input,textarea{max-width:100%}
textarea{display:block;width:100%;resize:vertical;min-height:66px;margin:6px 0 12px}
input[type=checkbox]{width:17px;height:17px;accent-color:#236649;flex-shrink:0}
.project-line,.page-line,.button-row,.filters,.selection-bar,.dialog-heading,.dialog-footer{display:flex;gap:10px;align-items:center;flex-wrap:wrap}
.project-line,.page-line,.dialog-heading{justify-content:space-between}
.project-line strong{display:block;font-size:18px;margin-top:3px;overflow-wrap:anywhere}
.stats{display:grid;grid-template-columns:repeat(4,1fr);gap:16px;margin-top:24px}
.stat{border:1px solid #dce4dd;border-radius:12px;padding:18px;background:#fff}
.stat strong{display:block;font-size:30px;font-weight:650;line-height:1.4}
.stat span{color:#718176;font-size:13px}
.note,.muted,footer{color:#6c7b72;font-size:13px}
.note{margin:15px 0}
nav{display:flex;gap:7px;padding:5px;background:#e6ece7;border-radius:10px;max-width:100%;flex-wrap:wrap}
nav button{background:transparent;border-color:transparent;color:#566a5e;padding:10px 17px}
nav button.selected{background:#fff;color:#1d5238;box-shadow:0 1px 4px #1d302915}
.filters{gap:10px}
#query{flex:1;min-width:200px}
.page-line{margin:17px 0}
.selection-bar{background:#f2f6f3;border:1px solid #e0e9e2;border-radius:8px;padding:11px 13px;margin:16px 0}
.check-label{display:flex;align-items:center;gap:9px;cursor:pointer}
.selection-bar strong{margin-left:auto;font-size:13px}
.review-actions{margin-top:12px}
.card{padding:20px 0;border-top:1px solid #e5ebe6;overflow-wrap:anywhere}
.card:first-child{border-top:0}
.candidate-card{display:flex;align-items:flex-start;gap:12px}
.candidate-card>input{margin-top:7px}
.card-body{min-width:0;flex:1}
.card-title{font-size:17px;text-align:left;border:0;background:transparent;padding:2px 0;color:#214f39}
.card-title:hover{text-decoration:underline;background:transparent}
.tags{color:#577161;font-size:12px;margin:7px 0}
.card p{margin:8px 0}
.checks{border-left:3px solid #aabeb0;padding:12px 15px;margin:16px 0;background:#f5f8f5;border-radius:0 8px 8px 0}
.checks.ready{border-color:#438363}
.checks.blocked{border-color:#ba725d;background:#fcf6f2}
.checks ul{margin:8px 0;padding-left:22px}
.checks .warning{color:#8e6632}
.section-tabs{display:flex;gap:7px;margin-top:22px;flex-wrap:wrap}
.section-tabs button.selected{background:#e5efe8;border-color:#8cae96}
pre{white-space:pre-wrap;overflow-wrap:anywhere;font:13px/1.85 ui-monospace,SFMono-Regular,Consolas,monospace;background:#f7f9f7;border:1px solid #e1e8e2;border-radius:8px;padding:17px;max-height:70vh;overflow:auto}
.history-item{padding:13px 0;border-bottom:1px solid #e5ebe6;overflow-wrap:anywhere}
.history-item:last-child{border-bottom:0}
.evidence-item{border:1px solid #e1e8e2;border-radius:8px;padding:14px;margin:12px 0}
.evidence-item pre{margin-bottom:0;max-height:360px}
.admin-form-grid{display:grid;grid-template-columns:1fr 1fr;gap:30px;border-top:1px solid #e1e8e2;margin-top:24px}
.admin-form-grid label{display:block;margin-top:12px}
.admin-form-grid input,.admin-form-grid select{display:block;width:100%;margin-top:6px}
.admin-limit-grid{display:grid;grid-template-columns:1fr 1fr;gap:14px}
.admin-model p{max-width:460px}
.budget-scope{background:#f4efe2;border:1px solid #e6d9b6;color:#806129;padding:11px 13px;border-radius:8px;font-size:13px}
.admin-command-row{padding-top:15px;border-top:1px solid #e1e8e2}
.admin-details{margin-top:25px}
.admin-details summary{cursor:pointer;font-weight:600}
.admin-status-line{display:flex;justify-content:space-between;gap:15px;overflow-wrap:anywhere;padding:8px 0;border-bottom:1px solid #e8eee9}
.admin-stats{margin-top:20px}
.admin-stats .stat strong{font-size:26px}
@media(max-width:700px){.admin-form-grid{grid-template-columns:1fr;gap:0}
.admin-limit-grid{gap:10px}
.admin-command-row button{flex:1}
}
.receipt{border-color:#8eb49b}
.receipt-line{display:flex;gap:10px;align-items:center;flex-wrap:wrap}
.receipt-line .tag{margin-left:auto}
#error,#plan-error{background:#fff1eb;border:1px solid #e0b5a7;color:#8b3d29;padding:13px 16px;border-radius:8px;overflow-wrap:anywhere}
#loading{font-size:13px;color:#567863;padding:8px 0}
label{font-size:13px;color:#5c7163}
.sr-only{position:absolute;width:1px;height:1px;padding:0;margin:-1px;overflow:hidden;clip:rect(0,0,0,0);white-space:nowrap;border:0}
[hidden]{display:none!important}
dialog{width:min(760px,calc(100% - 32px));max-height:85vh;padding:25px;border:1px solid #c9d7cd;border-radius:16px;color:inherit;box-shadow:0 25px 90px #152a2840}
dialog::backdrop{background:#142b254d;backdrop-filter:blur(2px)}
.dialog-heading{align-items:flex-start}
.dialog-footer{justify-content:flex-end;position:sticky;bottom:-25px;background:#fff;padding:20px 0 8px;margin-top:15px;border-top:1px solid #e0e8e2}
#plan-items{max-height:42vh;overflow:auto}
footer{padding-top:7px;padding-bottom:30px;border-top:1px solid #dce4dd;margin-top:30px}
#detail{scroll-margin-top:16px}
#detail-review-actions{margin:16px 0}
@media(max-width:700px){header,main,footer{padding:21px 18px}
header{display:block;padding-top:26px}
h1{font-size:28px}
.header-controls{justify-content:flex-start;margin-top:20px}
.stats{grid-template-columns:repeat(2,1fr);gap:10px}
.stat{padding:14px}
.panel{padding:17px}
.filters>*{flex:1}
.project-line{align-items:flex-start}
nav button{padding:9px 11px;font-size:13px}
.selection-bar strong{margin-left:0}
.dialog-footer button{flex:1}
}
@media(prefers-reduced-motion:reduce){*{scroll-behavior:auto!important;transition:none!important}
}
"""

JAVASCRIPT = r"""'use strict';
// Translations cover interface strings only, never project data or evidence.
const strings={
heading:['Project knowledge, ready to review','项目经验，随时核查'],subtitle:['Find experience, inspect its evidence, and decide what to publish.','查找知识、核查证据，在这里完成审批发布。'],language:['Language','语言'],readOnly:['Read only','只读浏览'],reviewMode:['Review enabled','审批已开启'],connectTitle:['Connect to your local knowledge','连接本地知识库'],tokenNote:["Access codes remain in this page’s memory. Nothing is sent to a translation service.",'访问码仅保留在本页内存中，不向翻译服务发送内容。'],accessCode:['Access code','访问码'],reviewCode:['Review code (only for a review-enabled session)','审批码（仅在已开启审批的会话使用）'],connect:['Connect','连接'],loading:['Reading local data…','正在读取本地数据…'],currentProject:['CURRENT PROJECT','当前项目'],refresh:['Refresh','刷新'],disconnect:['Disconnect','断开'],views:['Knowledge views','知识库视图'],knowledge:['Knowledge','正式知识'],candidates:['Candidate review','候选审批'],events:['Event timeline','事件时间线'],admin:['Administrator queue','管理员待办'],searchLabel:['Search titles and content','搜索标题与正文'],searchPlaceholder:['Error code, tool, or keyword','错误码、工具名称或关键词'],publicationState:['Publication state','发布状态'],active:['Active','有效'],allStates:['All states','全部状态'],revoked:['Revoked','已撤销'],category:['Category','分类'],allCategories:['All categories','全部分类'],projectCategory:['Project','项目'],operation:['Operation','操作'],professional:['Professional','专业'],mixed:['Mixed','混合'],unknown:['Unknown','未知'],search:['Search','查询'],reviewHeading:['Turn useful candidates into knowledge','把有用的候选变成可复用知识'],reviewHint:['Inspect the content and evidence. A preview fixes the exact items before you confirm.','先核查内容和证据，再预览固定清单并确认。'],candidateState:['Candidate state','候选状态'],pending:['Pending','待处理'],candidate:['Candidate','候选'],deferred:['Deferred','已暂缓'],rejected:['Rejected','已拒绝'],published:['Published','已发布'],selectPage:['Select this page','选择本页'],clear:['Clear','清空'],reasonLabel:['Review note (optional)','审核备注（可选）'],reasonPlaceholder:['Reason for this decision','记录本次决定的原因'],previewApprove:['Preview approval','预览批准发布'],previewDefer:['Preview deferral','预览暂缓'],previewReject:['Preview rejection','预览拒绝'],previous:['Previous','上一页'],next:['Next','下一页'],receipt:['Decision receipt','审批回执'],close:['Close','关闭'],closeDetail:['Close details','关闭详情'],content:['Content','正文'],applicability:['Applies when','适用条件'],limitations:['Limitations','限制'],previousSection:['Previous section','上一段'],nextSection:['Next section','下一段'],evidence:['Evidence','来源证据'],originalNote:['Knowledge, evidence, paths, and code are shown in their original language.','知识正文、证据、路径和代码始终保留原文。'],sources:['Sources and health','来源与健康状态'],revisions:['Content revisions','正文修订'],actions:['Publication and governance','发布与治理动作'],sourceEvents:['Source event timeline','来源事件时间线'],more:['Show more','查看更多'],footer:['Local SQLite · No model calls for browsing or approval · Offline interface translations','本地 SQLite · 浏览与审批不调用模型 · 界面离线翻译'],decisionPreview:['DECISION PREVIEW','审批预览'],cancel:['Cancel','取消'],fixedPlan:['This preview is a fixed selection. The server rechecks every item when you confirm; evidence levels remain unchanged.','本次预览绑定固定清单，确认时逐条复核；发布不会提升原有证据等级。'],approve:['Approve and publish','批准并发布'],reject:['Reject','拒绝'],defer:['Defer','暂缓'],modeReadNote:['Browsing does not change knowledge. Open a review-enabled session to make decisions.','浏览不会更改知识；需要审批时，请打开已启用审批的会话。'],modeReviewNote:['Your decisions apply only to this project. Publication preserves each item’s original evidence level.','审批仅作用于当前项目；发布保留每条知识原有的证据等级。'],noReviewToken:['This session permits review, but its review code is missing. Reopen the complete launch link or reconnect with both codes.','本会话允许审批，但缺少审批码。请重新打开完整启动链接，或使用两种访问码重新连接。'],readyAccess:['Select candidates and preview your decision. No model is called by these buttons.','选中候选后预览并确认；这些按钮不调用模型。'],selection:['{count} selected · maximum {max}','已选 {count} 条 · 最多 {max} 条'],pageLabel:['{total} items · showing {from}–{to}','共 {total} 条 · 当前 {from}–{to}'],empty:['There are no records in this view.','当前视图没有记录。'],pendingProblems:['Pending cases','待处理案例'],activeKnowledge:['Active knowledge','有效知识'],revokedKnowledge:['Revoked knowledge','已撤销知识'],observations:['Observed events','观察事件'],historical:['Historical revision','历史修订'],valid:['Valid source','来源有效'],missing:['Missing source','来源缺失'],conflicted:['Conflicting source','来源冲突'],denied:['Denied','已拒绝执行'],stable:['Stable','稳定'],reported:['Reported evidence','陈述证据'],tool_success:['Tool success evidence','工具成功证据'],candidate_ready:['Candidate ready','候选就绪'],work_summary_ready:['Work summary ready','工作摘要就绪'],proposal_ready:['Proposal ready','治理建议就绪'],skipped:['Skipped','已跳过'],solution:['Solution','解法'],fact:['Fact','事实'],pattern:['Pattern','方法'],sourceChanged:['A source case has changed and needs review.','来源案例已变化，需要复核。'],notReviewed:['No review decision yet.','尚无审核决定。'],oldReview:['Review refers to an older case revision','审核对应旧案例修订'],lastCall:['Last administrator call','最近管理员调用'],caseRevision:['Case r{revision}','案例 r{revision}'],emptyField:['(Empty)','（空）'],fieldLabel:['{field} · {total} characters · from {offset}','{field} · 共 {total} 字符 · 从 {offset} 开始'],noSources:['No linked sources were recovered. Available evidence references are retained below.','未恢复关联来源；下方保留可查证据。'],toolObserved:['Tool success observed: {value}','工具成功观察：{value}'],yes:['Yes','有'],no:['No','无'],moreEvidence:['More evidence is available in the source event timeline.','更多证据可在来源事件时间线查看。'],sourceLimit:['Showing the first 20 sources of {total}.','当前显示前 20 个来源，共 {total} 个。'],publishable:['Ready for publication checks','发布检查通过'],blocked:['Publication requires attention','发布前需要处理'],budgetPaused:['Historical processing stopped at its budget. Existing candidates can still be explicitly reviewed.','历史整理因预算停止，已有候选仍可明确审批。'],noChecks:['No preflight result available.','尚无发布检查结果。'],issues:['Issues','问题'],warnings:['Notes','提示'],noEvidence:['No evidence records are available on this page.','本页没有可展示的证据。'],truncatedEvidence:['Evidence payload is bounded; consult the original source for omitted content.','证据内容受展示预算限制，省略部分请查原始来源。'],previewTitle:['{action} · {count} items','{action} · {count} 条'],expires:['Expires {time}','有效期至 {time}'],noReason:['No review note.','未填写审核备注。'],blockedPlan:['One or more items failed validation. Close this preview and refresh the candidates.','部分条目未通过检查，请关闭预览并刷新候选。'],planExpired:['This preview expired. Prepare a new preview.','预览已过期，请重新生成预览。'],confirmAction:['Confirm: {action}','确认{action}'],retryAction:['Retry the same decision','重试同一次审批'],receiptSummary:['{action} completed for {count} items.','已完成{action}，共 {count} 条。'],deduplicated:['Existing receipt reused','复用已有回执'],committed:['Committed','已完成'],failed:['Failed','失败'],selectionLimit:['You can select at most {max} candidates per decision.','每次最多选择 {max} 条候选。'],selectFirst:['Select at least one candidate.','请先选择候选。'],noAccessCode:['Enter the access code.','请输入访问码。'],disconnected:['The connection changed; an old response was discarded.','连接已改变，旧请求结果已丢弃。'],requestFailed:['The local request failed.','本地请求失败。'],invalidResponse:['The server did not return valid JSON.','服务端未返回有效 JSON。'],networkFailed:['Could not reach the local server. Keep this page open to retry the same decision.','无法连接本地服务。请保留本页，可重试同一次审批。'],unknownResult:['The result is not confirmed. Retry the same decision to retrieve its receipt; do not create another one.','结果尚未确认。请重试同一次审批以取回回执，不要另建相同审批。'],reviewUnavailable:['Review is unavailable in this session.','本会话未提供审批权限。'],candidateDetail:['CANDIDATE','候选知识'],knowledgeDetail:['PUBLISHED KNOWLEDGE','正式知识'],expectedRevision:['Expected revision {revision}','预期修订 {revision}'],rawPreflight:['Check details','检查详情'],metadata:['Metadata','元数据'],ready:['Ready','可执行'],notReady:['Not ready','不可执行'],receiptMismatch:['The receipt does not match this preview. No success is assumed.','回执与本次预览不一致，不能确认操作成功。'],unresolvedHeading:['A decision is awaiting its receipt','有一次审批尚待确认结果'],recoverDecision:['Retrieve the previous decision','取回上一次审批结果'],check_candidate_state:['This candidate was already published or rejected.','该候选已经发布或拒绝。'],check_candidate_identity:['The candidate does not match its recorded source.','候选与记录的来源身份不一致。'],check_source_invalid:['Source validation failed. Inspect the original check details.','来源校验失败，请查看原始检查详情。'],check_history_blocked:['The historical import cannot currently publish this candidate. Inspect the check details.','当前历史吸收状态不允许发布此候选，请查看检查详情。'],check_target_changed:['The target knowledge revision changed or was revoked.','目标知识修订已变化或被撤销。'],check_equivalent_active:['Equivalent active knowledge will reuse its existing record.','已有等价的有效知识，将复用现有记录。'],check_target_duplicate:['Equivalent knowledge already uses another active identifier.','等价知识已使用另一有效记录标识。'],check_reported:['Publication preserves reported evidence; it does not verify correctness.','发布保留陈述证据等级，不代表内容已经验证正确。'],check_operation_conflict:['A source operation contains a conflict or a denied action.','来源操作存在冲突或被拒绝的记录。'],originalCheck:['Original check details','原始检查详情'],publishedResult:['This candidate has been published.','此候选已发布。'],publishedNeedsReview:['Published; its sources need review.','已发布，来源仍需复核。']
};
Object.assign(strings,{
adminFrequencyPreset:['Review frequency preset','调用频率方案（简单通用档位）'],presetLight:['Light / Economical (15/day · 2/batch)','省流模式（推荐日常轻量 · 每日 15 次 / 每批 2 次）'],presetBalanced:['Balanced (Recommended · 100/day · 5/batch)','均衡模式（推荐常规开发 · 每日 100 次 / 每批 5 次）'],presetActive:['Active / High-Frequency (300/day · 10/batch)','积极模式（密集开发清理 · 每日 300 次 / 每批 10 次）'],presetMinimal:['Minimal / On-Demand (5/day · 1/batch)','按需低频（极少后台调用 · 每日 5 次 / 每批 1 次）'],presetCustom:['Custom advanced limits','自定义高级参数（展开下方细致调节）'],adminAdvancedLimits:['Advanced fine-tuning (daily cap, batch size & timeouts)','高级细致参数调试（每日上限、每批次数与时长预算）'],presetHelpLight:['Economical daily cap (15/day, 2/batch, 120s/batch, 300s runner). Ideal for light everyday assistance.','每日最多 15 次、每批 2 次（批限时 120 秒、运行器 300 秒），适合日常轻量辅助，几乎不占模型额度。'],presetHelpBalanced:['Balanced daily cap (100/day, 5/batch, 180s/batch, 600s runner). Recommended for normal development.','每日最多 100 次、每批 5 次（批限时 180 秒、运行器 600 秒），兼顾整理速度与额度消耗。'],presetHelpActive:['High-throughput cap (300/day, 10/batch, 300s/batch, 1200s runner). Best for clearing large backlogs.','每日最多 300 次、每批 10 次（批限时 300 秒、运行器 1200 秒），适合密集开发或快速消化积压案例。'],presetHelpMinimal:['Minimal cap (5/day, 1/batch, 90s/batch, 180s runner). Best when you trigger reviews manually.','每日最多 5 次、每批 1 次（批限时 90 秒、运行器 180 秒），适合主要手动点击“检查并继续”的场景。'],presetHelpCustom:['Custom fine-tuned parameters ({daily}/day, {batch}/batch, {batchSec}s/batch, {runSec}s runner).','当前使用自定义细致参数：每日 {daily} 次、每批 {batch} 次、批限时 {batchSec} 秒、运行器 {runSec} 秒。'],
adminCode:['Administrator control code (only for a control-enabled session)','管理员控制码（仅在已开启管理的会话使用）'],adminControl:['Administrator settings','管理员设置'],adminControlEyebrow:['PROJECT / HOST ADMINISTRATOR','项目 / 宿主管理员'],adminConsent:['Enabling starts bounded knowledge review with your host model and uses its quota. Candidates still require publication approval; historical imports remain separately authorized.','开启后将使用宿主模型及其额度，按有限小批整理知识。候选仍需批准发布，历史吸收仍单独授权。'],adminUnknownTitle:['A control request is awaiting its receipt','有一次管理操作尚待确认结果'],adminUnknown:['Keep this page open. Retrieve or retry the same request before changing other settings.','请保留本页，先取回或重试同一次操作，再修改其他设置。'],adminRecover:['Retrieve or retry this request','取回或重试本次操作'],adminModelHeading:['Choose the review model','选择整理知识的模型'],adminModelMode:['Model selection','模型选择方式'],modelFirst:['Keep the first project model','沿用首次绑定的模型'],modelDefault:['Host CLI default','宿主 CLI 默认模型'],modelCurrent:['Auto-follow the source conversation','自动跟随来源对话'],modelFixed:['Fixed model identifier','固定模型标识'],adminFixedModel:['Fixed model identifier','固定模型标识'],adminObserved:['Observed model identifiers','已观察到的模型标识'],adminObservedChoose:['Choose an observed model or type an identifier','选择已观察模型，或手动输入标识'],adminObservedNote:['These identifiers came from project root conversations. Observation does not guarantee availability for the current account.','这些标识来自项目根对话的模型观察，不保证当前账户仍可调用。'],adminBudgetHeading:['Limit review work','限制整理消耗'],adminDailyCalls:['Calls per UTC day','每日调用次数（UTC 日）'],adminBatchCalls:['Calls per small batch','每个小批次调用次数'],adminBatchSeconds:['Batch time budget (seconds)','每批调度时长预算（秒）'],adminRunSeconds:['Runner time budget (seconds)','后台运行时长预算（秒）'],adminBudgetNote:['Time allowances bound scheduling; model completion and cleanup may take longer. Unknown usage is not zero usage.','时长用于限制调度，模型完成和清理可能耗时更久。未知用量不代表零消耗。'],adminEnable:['Save and enable review','保存并开启整理'],adminSave:['Save settings','保存设置'],adminWake:['Check and continue','检查并继续整理'],adminDisable:['Disable review','关闭管理员'],adminReset:['Reload saved settings','重新读取已保存设置'],adminStopNote:['Disabling prevents new calls; an already started call may finish. Closing this page does not disable the saved policy.','关闭后不再启动新调用，已启动的调用仍可完成。关闭本页不会关闭已保存的管理员策略。'],adminStatusDetails:['Queue, usage and blocked work','待办、用量与阻塞详情'],adminHistorySeparate:['Historical import cases are excluded from this automatic queue. Failed or unknown calls require explicit review before retry.','历史吸收案例不进入此自动队列。失败或结果未知的调用需要明确核对后才能重试。'],adminEnabled:['Enabled','已开启'],adminDisabled:['Disabled','已关闭'],adminRunning:['Reviewing a small batch','正在整理小批次'],adminWaiting:['Waiting','等待条件满足'],adminReady:['Ready to review','可以开始整理'],adminSettingsSaved:['Saved settings are up to date.','当前显示已保存的设置。'],adminUnsaved:['You have unsaved edits. Status refreshes preserve these fields.','有未保存的修改；状态刷新不会覆盖这些字段。'],adminExternalChange:['Saved settings changed elsewhere. Your edits are kept; reload before saving.','设置已在其他页面改变，当前编辑已保留。请重新读取后再保存。'],adminModelFirstHelp:['Keep the first model observed for this project and host account, even if chats switch models.','沿用本项目当前宿主账户首次绑定的模型。切换聊天模型后，审核仍用首次绑定的模型。'],adminModelDefaultHelp:['Use the host CLI’s own default. It may differ from the model selected in the desktop conversation.','使用宿主 CLI 自己的默认模型，可能与桌面对话选择不同。'],adminModelCurrentHelp:['New reviews follow the latest model observed in each source chat. Missing observations wait. Saving does not retry failed calls.','新审核自动使用各自来源主对话最近上报的模型。缺少有效记录时等待。保存不会重试旧失败。'],adminModelFixedHelp:['Use this exact model identifier. The host account must permit access to it.','固定使用填写的模型标识，需要宿主账户具有对应模型权限。'],adminFirstBound:['First binding: {model}','首次模型绑定：{model}'],adminFirstWaiting:['No first model binding yet; waiting for a valid root conversation.','尚无首次模型绑定，等待有效根对话。'],adminScope:['Project {project} · Host {host}','项目 {project} · 宿主 {host}'],adminQueueEligible:['Eligible now','当前可整理'],adminReportedTokens:['Reported tokens','已上报 token'],adminAccountedTokens:['Accounted tokens including reservations','含预留的记账 token'],adminResetAt:['Next daily reset: {time}','每日额度下次重置：{time}'],adminNoData:['Administrator status has not loaded.','管理员状态尚未加载。'],adminPollError:['Status refresh failed: {message}','状态刷新失败：{message}'],adminNeedCapability:['Administrator control is unavailable in this session.','本会话未提供管理员控制权限。'],adminInvalidLimit:['Enter an integer between {min} and {max} for {field}.','{field}请输入 {min} 至 {max} 的整数。'],adminInvalidModel:['Enter a valid model identifier: letters, numbers, periods, underscores, colons, slashes or hyphens.','请输入有效模型标识：可使用字母、数字、点、下划线、冒号、斜线或连字符。'],adminSaveBeforeWake:['Save or reload your edits before continuing the saved policy.','请先保存或重新读取编辑，再继续运行已保存策略。'],adminQueued:['Settings saved; background review was requested.','设置已保存，已请求后台整理。'],adminConfigured:['Administrator settings saved.','管理员设置已保存。'],adminStopping:['New calls are disabled. An already started call may still finish.','已停止启动新调用，已启动的调用仍可完成。'],adminAlreadyRunning:['A background reviewer is already running.','后台整理已在运行。'],adminLaunchWaiting:['Settings saved; the reviewer is waiting for its prerequisites.','设置已保存，后台整理正在等待所需条件。'],adminReceiptMismatch:['The control receipt does not match this request.','管理操作回执与本次请求不一致。'],adminPending:['Pending cases','待处理案例'],adminAwaiting:['Awaiting evidence','待补证'],adminBlocked:['Failed or unknown calls','失败或结果未知的调用'],adminHistoryExcluded:['Historical cases excluded','已排除的历史案例'],adminGateNote:['Administrator control enabled','管理员控制已开启'],adminModeNote:['This session can manage the project administrator. Browsing and status refreshes do not start model calls.','本会话可以管理项目管理员；浏览和状态刷新不会启动模型调用。'],adminUnknownReadiness:['Readiness is unknown','准备状态未知'],adminObservedActive:['active observation','有效观察'],adminLaunch:['Background status: {status}','后台状态：{status}'],adminReason:['Reason: {reason}','原因：{reason}'],adminStateIdle:['No reviewer running','暂无后台整理'],adminAdmissionAvailable:['Budget available','预算可用'],adminAdmissionBudget:['Daily call limit reached','每日调用次数已用完'],adminAdmissionTokens:['Reported token limit reached','记账 token 限额已用完'],adminAdmissionConcurrency:['Another call occupies the shared slot','其他调用正在使用共享并发位置'],adminNoIncrement:['No new eligible work','没有新的可整理内容'],adminModelUnavailable:['Waiting for a valid model observation','等待有效模型观察'],adminCliUnavailable:['Host CLI is unavailable','宿主 CLI 不可用'],adminReadinessReason:['Readiness reason: {reason}','准备状态：{reason}'],adminStatusAccepted:['Requested','已请求'],adminStatusNotRequested:['Not requested','未请求启动'],adminStatusUnconfirmed:['Launch result needs confirmation','启动结果待核对'],adminStatusRunning:['Already running','已在运行'],adminLaunchFailed:['Background launch failed','后台启动失败'],adminNoReadyWork:['Waiting for eligible work, model readiness, or budget','等待可整理内容、可用模型或预算'],adminFooter:['Local SQLite · Host model calls only after user activation · Offline interface translations','本地 SQLite · 仅用户开启后调用宿主模型 · 界面离线翻译']
});
Object.assign(strings,{disabled:['Administrator is disabled','管理员未开启'],cli_protocol_unsupported:['The installed host runtime lacks the required review protocol','已安装的宿主运行端缺少审核所需协议'],cli_unavailable:['Host CLI is unavailable','宿主 CLI 不可用'],adminSummaryNote:['Optional. Public work records remain searchable without AI summaries. Summaries do not publish knowledge.','可选；公开工作记录无需 AI 摘要即可检索。摘要不会发布正式知识。'],worker_reserved:['Worker requested; waiting for startup','已派发，等待工作器启动'],worker_claimed:['Worker started','工作器已启动'],model_reserved:['Model call reserved','模型调用已预留'],model_launching:['Starting model process','正在启动模型进程'],model_started:['Model process started','模型进程已启动'],no_increment:['No new reviewable records','没有新的可整理记录'],model_missing:['Waiting for a valid model selection','等待有效模型选择'],awaiting_tool_completion:['Waiting for tool results','等待工具结果'],cli_shim_unsupported:['Host CLI launcher is unsupported','宿主 CLI 启动入口尚不支持'],unknown_call_requires_review:['Previous call result is unknown; confirmation required','上一调用结果未知，需先核对'],awaiting_evidence:['Waiting for evidence','等待补充依据']});
Object.assign(strings,{dsh_sdk_anchor_unsupported:['This DSH installation cannot locate its SDK','此 DSH 安装无法定位 SDK'],dsh_reviewer_unavailable:['The DSH reviewer resource is missing; update this installation','DSH 审核入口缺失，请更新安装'],dsh_sdk_unavailable:['The installed DSH SDK is unavailable or incompatible','已安装的 DSH SDK 不可用或不兼容'],worker_ack_expired:['Worker startup was not acknowledged; retry is cooling down','工作器未确认启动，重试冷却中'],background_launch_failed:['Background worker failed to start','后台工作器启动失败'],cli_help_timeout:['Host capability check timed out','宿主接口检查超时']});
Object.assign(strings,{configuration_change_required:['Model parameters are incompatible; correct the configuration before another review','模型参数不兼容，请修正配置后再审'],invalid_request_parameter:['The provider rejected a request parameter','供应商拒绝了请求参数'],unsupported_reasoning_effort:['The selected model does not support this reasoning parameter','所选模型不支持此推理参数'],run_time_exhausted:['This project reached its limit for this runner; a later event can resume it','本项目已达到本轮运行时限，后续事件可继续'],executor_backoff:['Review execution failed; retry is cooling down','审核执行失败，重试冷却中'],executor_circuit_open:['Repeated review failures; inspect the host and model configuration','审核连续失败，请检查宿主与模型配置']});
Object.assign(strings,{insufficient_call_window:['Not enough time for a full review; deferred to a later runner','剩余时间不足以完成一次审核，已延期至后续运行']});
Object.assign(strings,{protected_history_only:['Existing call protections remain; no new work is directly reviewable. Stages awaiting action are listed separately; old calls will not retry automatically.','现有调用保护仍保留，当前没有可直接送审的新工作；待处置阶段另列，旧调用不会自动重试。'],adminIdleProtected:['Administrator idle; existing call protections remain','管理员空闲，保留现有调用保护']});
Object.assign(strings,{
recoveryHeading:['Capture coverage and recovery','采集覆盖与流程恢复'],
recoveryCapture:['Recorded conversations: {conversations}; work observations: {memories}; latest event: {time}','已记录会话：{conversations}；工作观察：{memories}；最近事件：{time}'],
recoveryCaptureNote:['These totals do not verify this chat. Reload existing host conversations and check their next supported event. File imports do not include unselected chat history.','这些汇总不能证明当前聊天已接通。已有会话需重载后核对下一次受支持事件；文件归档不包含未选择的对话历史。'],
recoveryBlocked:['Blocked review attempts','被阻塞的审核尝试'],recoveryNone:['No blocked attempts in this host','当前宿主没有被阻塞的审核尝试'],
recoveryUnknownUsage:['Previous usage is incomplete or unknown; retry may use additional platform quota.','原调用用量未完整上报或未知，重试可能再次使用平台额度。'],
failed_call_requires_review:['Previous review failed; inspect recovery options before allowing a retry','旧审核已失败，请核对恢复方式后再明确允许重试'],
recoveryBlockedSummary:['This host: {failed} failed attempts; {unknown} attempts with unknown results. Showing {shown} of {total}.','当前宿主：已失败 {failed} 次，结果未知 {unknown} 次；显示 {shown}/{total} 次。'],
recoveryUnattributed:['{count} older project attempts have no confirmed host attribution. They are not included in this host count or assigned a guessed recovery action.','另有 {count} 条旧项目调用无法确认宿主归属；未计入当前宿主，也不会猜测恢复入口。'],
recoveryFailedClass:['Failed execution or local acceptance; this does not establish zero usage.','执行或本地验收失败；不代表未消耗平台额度。'],
recoveryUnknownClass:['The attempt result is unknown; inspect the recorded process and public reply before retrying.','调用结果未知；请先核对进程记录及公开答复，再决定是否重试。'],
recoveryLocalFirst:['A saved public reply can be checked locally first, without another model request. Existing evidence and publication boundaries still apply.','已有公开答复，可优先本地重新验收，无需再次调用模型；证据和发布边界仍保持。'],
recoveryRetryAlternative:['Request a new model review instead','改为申请重新调用模型'],
recoveryPhaseQueue:['Selectable stage batches: {eligible}; waiting stages: {waiting}; blocked stages: {blocked}; stages awaiting Stop: {stopping}.','当前可选阶段批次：{eligible}；待整理阶段：{waiting}；旧阻塞阶段：{blocked}；待交付回调阶段：{stopping}。'],
recoveryCaseQueue:['Selectable cases in this host: {eligible}.','当前宿主可选案例：{eligible}。'],
recoveryQueueNote:['Selectable work still requires evidence, model, budget and concurrency checks. Total pending work also includes historical batches, evidence waits and approval; it is not the number of immediately runnable calls.','可选材料仍需通过证据、模型、预算和并发检查。总待办还包含历史批次、待补证及待批准内容，不等于可立即执行的调用数。'],
executionObservation:['Protocol terminal: {terminal}; review reply collected: {response}; process exit code: {exit}','协议终态：{terminal}；审核答复已收集：{response}；进程退出码：{exit}'],
observationYes:['Yes','是'],observationNo:['No','否'],terminalNotObserved:['Not observed','未观察到'],
terminal_completed:['Completed event','完成事件'],terminal_failed:['Failed event','失败事件'],terminal_cancelled:['Cancelled event','取消事件'],terminal_conflicted:['Conflicting terminal events','终态事件冲突'],terminal_unknown:['Unknown','未知'],
recoveryRetry:['Allow one retry','允许一次重试'],
recoveryRetryConfirm:['Allow this one retry? The original attempt and usage remain recorded. A later event or explicit wake can run it and use platform quota.','确认允许本案例再审一次？原调用与用量记录保留，后续事件或明确唤醒可能启动审核并使用平台额度。'],
recoveryHistory:['Historical batches (separate approval)','历史批次（单独授权）'],
recoveryHistoryInfo:['{state}; files: {files}; pending: {pending} (unsupported: {unsupported}); selected chat sources: {chats}','{state}；已读取文件：{files}；未处理：{pending}（不支持类型：{unsupported}）；已选择对话来源：{chats}'],
recoveryHistoryNote:['Archiving does not start model review. Reconfirming access does not read files, spend a model call or publish a candidate.','归档不会自动开启模型审核。重新确认访问不读取文件、不调用模型、不批准发布候选。'],
recoveryReauthorize:['Reconfirm access only','仅重新确认访问'],
recoveryHistoryConfirm:['Reconfirm access to this frozen historical batch in the current account context? Model review remains disabled and candidates still need approval.','确认在当前账户上下文重新确认此冻结历史批次的访问权限？模型审核保持关闭，候选仍需单独批准。'],
recoveryReason:['Enter a reason for this explicit recovery decision:','请填写此次明确恢复决定的原因：'],
recoverySaved:['Recovery permission saved. No model was started or knowledge published.','恢复权限已保存；本次未启动模型、未发布知识。'],
historical_failure_details_unavailable:['This historical attempt has no retained structured failure detail','该历史调用未保留结构化失败详情'],
host_cli_unavailable:['The host-provided Codex backend is unavailable; check its installation','宿主提供的 Codex 后端不可用，请检查安装'],
configured_launcher_missing:['The configured administrator launcher no longer exists. Explicitly update its command with admin-configure; changing only the model or enabling review keeps the old command. No launcher was substituted.','已配置的管理员启动器文件不存在。请通过 admin-configure 明确更新启动命令；仅切换模型或开启审核仍会保留旧命令，插件不会自动替换。'],
cli_permission_denied:['Access to the administrator launcher was denied. Check its permissions; the launcher was not replaced.','管理员启动器访问被拒绝，请检查文件权限；插件没有替换启动器。'],
model_unavailable:['The provider reported an unavailable model','提供方报告模型不可用'],
model_backoff:['Review model unavailable. Dispatch is cooling down.','审核模型不可用，已暂缓派发。'],
model_change_required:['Repeated model rejections paused this route. Choose an available review model or switch account context.','模型多次被拒，已暂停这条审核路线。请选择可用的审核模型，或切换账号上下文。'],
model_request_failed:['The model request failed; the specific cause is unknown','模型请求失败；具体原因未知'],
provider_quota_exceeded:['The provider reported a rate or quota limit','提供方报告频率或额度限制'],
invalid_credential:['The provider reported an authentication failure','提供方报告认证失败'],
invalid_response_schema:['The review output schema was rejected','审核输出格式约定被拒绝'],
invalid_arguments:['The review launcher rejected its arguments','审核启动程序拒绝了参数']});
Object.assign(strings,{
 heading:['Project knowledge','项目知识库'],subtitle:['Find the conclusion. Check its context. Keep the evidence in reach.','先找到结论，再核对适用条件与证据。'],
 reviewMode:['Candidate review access','可审批候选'],adminGateNote:['Administrator controls available','可访问管理设置'],
 adminConsent:['Enabling review uses your host model quota. Publication follows your saved policy; historical imports remain separately authorized.','开启整理会使用宿主模型额度；发布遵循已保存的策略，历史吸收仍需单独授权。'],
 clearFilters:['Reset filters','重置筛选'],
 viewKnowledgeHint:['Search published records, then open a title to inspect content, applicability and source health.','搜索已发布记录，点击标题核对正文、适用条件与来源健康。'],
 viewCandidatesHint:['Unpublished proposals are not established knowledge. Inspect evidence before previewing a decision.','候选尚非正式知识。先查看来源证据，再预览并确认审批决定。'],
 viewEventsHint:['Observable messages and tool events, not internal model reasoning or proof of acceptance.','查看可观察消息与工具事件；这些记录不是模型内部思考，也不代表用户验收。'],
 viewAdminHint:['Reviewable cases, evidence waits and protected attempts stay separate. Historical imports need their own authorization.','待审、待补证与受保护调用分别查看；历史批次不自动续审。'],
 emptyViewTitle:['No records in this view','当前视图暂无记录'],emptyViewHint:['Try another view, or return after more work has been recorded.','可切换视图，或在产生更多工作记录后刷新。'],
 emptySearchTitle:['No matching knowledge','没有匹配的知识'],emptySearchHint:['Try a shorter keyword, another category, or reset the filters. Search does not run a model.','可缩短关键词、调整分类或重置筛选；搜索不会调用模型。'],
 healthOnDemand:['Read on demand','按需读取'],healthStale:['Snapshot out of date','体检快照已过期'],healthCurrent:['Publication snapshot matches','发布清单一致'],healthSnapshotUnknown:['Snapshot freshness unknown','快照新鲜度未知']
});
function executionObservationText(value){
 const v=value&&typeof value==='object'?value:{},flag=x=>x===true?t('observationYes'):x===false?t('observationNo'):t('unknown');
 const status=['completed','failed','cancelled','conflicted','unknown'].includes(v.protocol_terminal_status)?v.protocol_terminal_status:'unknown';
 const terminal=v.protocol_terminal_observed===true?t('terminal_'+status):v.protocol_terminal_observed===false?t('terminalNotObserved'):t('unknown');
 return t('executionObservation',{terminal,response:flag(v.response_collected),exit:Number.isInteger(v.returncode)?v.returncode:t('unknown')});
}
Object.assign(strings,{"captureRecovery":["Public delivery check","公开交付核对"],"captureRecoveryUnknown":["Confirm on the next complete invocation.","需要下一次完整调用确认。"],"captureRecovery_stop_window_unbound":["No verifiable complete conversation window was recorded for this invocation. Confirm on the next complete invocation.","本轮尚无可核对的完整对话窗口，需下一次完整调用确认。"],"captureRecovery_stop_boundary_changed":["The invocation or project boundary changed; earlier output was not recovered.","调用或项目边界已变化，未补取旧输出。"],"captureRecovery_stop_public_response_unverified":["The public response could not be matched to this termination; delivery remains unverified.","公开回复与本次终止无法一致核对，完整交付仍未确认。"],"captureRecovery_stop_input_unverified":["The current input source is unverified; complete delivery was not recovered.","当前输入来源未确认，未补取完整交付。"],"captureRecovery_stop_transcript_unavailable":["The trusted public transcript is unavailable; complete delivery was not recovered.","受信公开记录不可用，未补取完整交付。"],"captureRecovery_stop_transcript_not_terminal":["The public transcript has no verified complete terminal output. Confirm on the next complete invocation.","公开记录尚未形成可核对的完整终态，需下一次完整调用确认。"],"captureRecovery_stop_transcript_changed":["The public transcript changed during reading; this output was not adopted.","读取时公开记录发生变化，未采用该次输出。"],"captureRecovery_stop_public_output_recovered":["Complete delivery was recovered from the trusted public transcript of this invocation.","已从同一调用的受信公开记录补齐完整交付。"]});
function captureRecoveryExplanation(capture,scope){
 if(capture?.version!==1||capture.scope!=='project_recent_capture'||capture.host_scope!==scope||!Object.prototype.hasOwnProperty.call(capture,'delivery_recovery_reason'))return null;
 if(typeof capture.delivery_recovery_reason!=='string'||capture.delivery_recovery_reason.length>64)return t('captureRecoveryUnknown');
 const key='captureRecovery_'+capture.delivery_recovery_reason;
 if(capture.delivery_recovery_reason==='stop_public_output_recovered'&&(capture.state!=='observed'||capture.public_delivery!=='complete'||capture.scan_limited===true))return t('captureRecoveryUnknown');
 return Object.prototype.hasOwnProperty.call(strings,key)?t(key):t('captureRecoveryUnknown');
}
function renderAdminRecovery(data){
 const root=$('admin-recovery');if(!root)return;root.replaceChildren();
 const recovery=data.recovery||{history_separate:true};
 root.append(node('h3',t('recoveryHeading')));
 const loaded=renderAdminReadNotice(root,'recovery');
 const capture=recovery.capture||{};
 if(loaded)root.append(node('p',t('recoveryCapture',{conversations:capture.conversations??0,memories:capture.work_memories??0,time:stamp(capture.last_event_at)})),node('p',t('recoveryCaptureNote'),'note'));
 if(loaded){const explanation=captureRecoveryExplanation(recovery.host_capture,data.host_scope);if(explanation)root.append(node('p',t('captureRecovery')+': '+explanation,'note'));}
 if(state.adminResult?.recovery_action)root.append(node('p',t('recoverySaved'),'checks ready'));
 const health=data.queue?.phase_health;
 const phase=data.phase_review?{...data.phase_review,...(health?{protected_backlog:health.protected_backlog,latest_delivery_registration:health.latest_delivery_registration}:{})}:null;
 if(phase?.policy?.mode==='phase')root.append(node('p',t('recoveryPhaseQueue',{eligible:data.queue?.eligible??t('unknown'),waiting:phase.waiting_phase_count??t('unknown'),blocked:phase.blocked_phase_count??t('unknown'),stopping:phase.phases?.awaiting_stop??0})));
 else if(data.queue)root.append(node('p',t('recoveryCaseQueue',{eligible:data.queue.eligible??t('unknown')})));
 if(phase?.policy?.mode==='phase'&&phase.host_scope===data.host_scope)for(const line of phaseHealthLines(phase))root.append(node('p',line,'note'));
 root.append(node('p',t('recoveryQueueNote'),'note'));
 root.append(node('h4',t('recoveryBlocked')));
 const blocked=recovery.blocked_review_summary;
 if(loaded&&blocked){root.append(node('p',t('recoveryBlockedSummary',{failed:blocked.failed,unknown:blocked.result_unknown,shown:recovery.blocked_reviews?.length??0,total:blocked.total})));const unattributed=(blocked.unattributed?.failed??0)+(blocked.unattributed?.result_unknown??0);if(unattributed)root.append(node('p',t('recoveryUnattributed',{count:unattributed}),'note'));}
 if(loaded&&!recovery.blocked_reviews?.length)root.append(node('p',t('recoveryNone'),'muted'));
 for(const item of recovery.blocked_reviews||[]){
  const card=node('article',undefined,'history-item');card.append(node('strong',item.id),node('p',label(item.state)+' · '+label(item.reason)));
  if(item.failure_class)card.append(node('p',t(item.failure_class==='failed'?'recoveryFailedClass':'recoveryUnknownClass'),'note'));
  card.append(node('p',executionObservationText(item.execution_observations),'note'));
  if(!item.usage_known)card.append(node('p',t('recoveryUnknownUsage'),'note'));
  if(item.saved_response?.rejection)card.append(node('p',t('responseRejection',{code:label(item.saved_response.rejection.code),path:item.saved_response.rejection.path||'—'}),'note'));
  if(item.saved_response?.history_recovery)addHistoryResponseControl(card,item);
  else if(item.saved_response?.can_recheck){card.append(node('p',t('recoveryLocalFirst'),'note'));const button=node('button',t('responseRecheck'));button.disabled=state.busy||Boolean(state.adminPending)||state.adminDirty;button.addEventListener('click',()=>run(()=>recheckSavedResponse(item)));card.append(button);}
  else if(item.saved_response&&!item.saved_response.available)card.append(node('p',t('responseUnavailable'),'note'));
  else if(item.saved_response?.reason)card.append(node('p',label(item.saved_response.reason),'note'));
  if(item.can_retry){const button=node('button',t(item.saved_response?.can_recheck?'recoveryRetryAlternative':'recoveryRetry'));button.disabled=state.busy||Boolean(state.adminPending)||state.adminDirty;button.addEventListener('click',()=>run(()=>confirmAdminRecovery('retry_call',item)));card.append(button);}root.append(card);
 }
 root.append(node('h4',t('recoveryHistory')),node('p',t('recoveryHistoryNote'),'note'));
 if(recovery.history_separate&&adminHistoryError)root.append(node('p',t('flowHistoryUnavailable',{message:errorText(adminHistoryError)}),'note'));
 const historyItems=recovery.history_separate?(adminHistoryPage?.items||[]):(recovery.history_jobs||[]);
 for(const item of historyItems){
  const card=node('article',undefined,'history-item');card.append(node('strong',item.id),node('p',t('recoveryHistoryInfo',{state:label(item.state),files:item.files_read,pending:item.pending,unsupported:item.unsupported,chats:item.conversation_sources})));
  if(item.can_reauthorize){const button=node('button',t('recoveryReauthorize'));button.disabled=state.busy||Boolean(state.adminPending)||state.adminDirty;button.addEventListener('click',()=>run(()=>confirmAdminRecovery('reauthorize_history',item)));card.append(button);}addHistoryReviewControls(card,item);root.append(card);
 }
 if(recovery.history_separate){const nav=node('div',undefined,'toolbar');for(const [key,offset]of [['flowHistoryPrevious',Math.max(0,adminHistoryOffset-3)],['flowHistoryReload',adminHistoryOffset],['flowHistoryNext',adminHistoryPage?.next_offset]]){const button=node('button',t(key));button.disabled=state.busy||Boolean(state.adminPending)||offset===null||offset===undefined||key==='flowHistoryPrevious'&&adminHistoryOffset===0;button.addEventListener('click',()=>run(async()=>{adminHistoryOffset=offset;await loadAdminHistory();}));nav.append(button);}root.append(nav);}
}
async function confirmAdminRecovery(action,item){
 if(!canAdmin()||state.adminDirty||state.adminPending)throw new Error(t('adminSaveBeforeWake'));
 if(!window.confirm(t(action==='retry_call'?'recoveryRetryConfirm':action==='defer_history'?'flowHistoryDeferConfirm':'recoveryHistoryConfirm')))return;
 const reason=window.prompt(t('recoveryReason'),'');if(!reason?.trim())return;
 const base=state.adminData;
 return sendAdminRequest('admin-control/recovery',{request_id:newRequestId(),expected_policy_version:base.policy.policy_version,
  expected_session_epoch:base.session_epoch,expected_governance_epoch:base.governance_epoch,
  action,id:item.id,version:item.version,reason:reason.trim(),confirmed:true});
}
const $=id=>document.getElementById(id);
const initialLanguage=(navigator.languages||[navigator.language||'en']).map(x=>/^zh(?:-|$)/i.test(x)?'zh-CN':/^en(?:-|$)/i.test(x)?'en':null).find(Boolean)||'en';
const state={language:initialLanguage,languageChosen:false,token:'',reviewToken:'',adminToken:'',adminData:null,adminFormBase:null,adminDirty:false,adminStale:false,adminPending:null,adminResult:null,adminTimer:null,adminPollBusy:false,epoch:0,session:null,view:'knowledge',offset:0,next:null,listData:null,statsData:null,selected:new Map(),detail:null,detailData:null,section:'content',fieldOffset:0,fieldNext:null,evidenceOffset:0,evidenceNext:null,pages:{},history:{},busy:false,plan:null,planRequest:null,uncertain:false,receipt:null};
const MAX_SELECTION=20;
Object.assign(strings,{
healthHeading:['Knowledge check','知识体检'],
healthNote:['A local check of active knowledge after upgrading. Hosts share its progress; viewing this report does not run models or change knowledge. Missing fields are suggestions, not proof of an incorrect conclusion.','升级后对有效正式知识进行本地体检，三端共享进度。查看报告不调用模型、不修改知识；字段缺失是补齐建议，不代表结论错误。'],
healthRefresh:['Refresh report','刷新体检报告'],healthUnloaded:['Open this section to read the saved report.','展开后读取已保存的体检报告。'],
healthState_not_started:['Waiting for the upgraded runtime to connect to this project','等待新版运行时接入本项目'],
healthState_checking:['Checking in small batches; a later project connection can continue','正在分批体检，后续项目连接可继续'],
healthState_completed:['This pass is complete; limited checks are listed separately','本轮体检遍历完成，受限项另列'],healthState_unavailable:['The saved report is unavailable','暂时无法读取体检报告'],
healthSummary:['Checked {scanned} records; {affected} records have suggestions or risks. Rule version: {version}.','已检查 {scanned} 条；其中 {affected} 条有建议或风险。规则版本：{version}。'],
healthSnapshot:['This is an observation snapshot, not a live status or proof that the knowledge is correct. Knowledge and source changes require their current checks.','这是观测快照，不是实时状态，也不证明知识正确；知识与来源变化仍以当前检查为准。'],
healthChanged:['The project changed after this check started. Recheck the current revision before acting on a finding.','项目在本次体检开始后发生变化，请核对当前修订后再处理建议。'],
healthOldRules:['This saved report uses older rules. The upgraded runtime can continue a new check when it connects to the project.','已保存报告使用旧体检规则，新版运行时接入项目后可推进新一轮体检。'],
healthOldRevision:['The recorded revision is no longer current','记录中的修订已不是当前版本'],
healthNoFindings:['No suggestions or risks were recorded in this check. This does not establish factual correctness.','本次未记录建议或风险，不代表内容真实性已验证。'],
healthNoItems:['No findings on this page.','本页没有体检项。'],healthOther:['Additional check finding','其他体检提示'],
healthCheckedAt:['Observed: {time}','观测时间：{time}'],healthFinished:['Completed: {time}','完成时间：{time}']
});
Object.assign(strings,{
healthIssue_knowledge_record_missing:['The active record is missing; inspect storage','有效知识记录缺失，请检查存储'],
healthIssue_body_check_partial:['Content exceeds the bounded check; only part was checked','正文超过体检范围，检查不完整'],
healthIssue_body_invalid:['The stored content format needs inspection','存储的正文格式需要检查'],
healthIssue_category_missing_or_invalid:['Category is missing or unsupported','分类缺失或不受支持'],healthIssue_category_unknown:['Category remains unknown','分类仍待明确'],
healthIssue_kind_missing_or_invalid:['Knowledge kind is missing or unsupported','知识用途缺失或不受支持'],
healthIssue_validation_missing_or_invalid:['Evidence level is missing or unsupported','证据等级缺失或不受支持'],
healthIssue_applicability_unspecified:['Consider adding applicability conditions','建议补充适用条件'],healthIssue_limitations_unspecified:['Consider stating limitations','建议说明限制条件'],
healthIssue_exact_duplicate:['Equivalent active content was found; compare before merging','发现等价的有效内容，合并前需比较'],
healthIssue_unresolved_counterexample:['An unresolved counterexample requires attention','存在未处置的反例'],healthIssue_sources_missing:['No source was found for this record','未找到该记录的来源'],
healthIssue_source_check_partial:['The bounded source check is incomplete','有界来源检查未完整覆盖'],healthIssue_source_missing:['Some source evidence is missing','部分来源证据缺失'],
healthIssue_source_problem_changed:['The source case changed after publication','来源案例在发布后发生变化'],healthIssue_source_conflicted:['Conflicting source evidence was observed','观测到来源证据冲突'],
healthIssue_source_denied:['Some source evidence belongs to a denied operation','部分来源证据关联被拒绝的操作'],healthIssue_unresolved_source_failure:['A source contains an unrecovered failure','来源中存在未恢复的失败']
});
Object.assign(strings,{
healthIssue_check_budget_partial:['Some checks could not finish within this bounded pass','部分检查未在本次有界体检中完成'],
healthIssue_source_observed_failure_recovery_unknown:['A failure was observed; source coverage is insufficient to determine recovery','已观测到失败，但来源覆盖不足以判断是否恢复']
});
const t=(key,args={})=>{let text=(strings[key]||[key,key])[state.language==='zh-CN'?1:0];for(const [name,value]of Object.entries(args))text=text.replaceAll('{'+name+'}',String(value));return text;};
const label=value=>value?strings[value]?t(value):String(value):t('unknown');
const node=(tag,text,cls)=>{const e=document.createElement(tag);if(text!==undefined)e.textContent=String(text);if(cls)e.className=cls;return e;};
const stamp=value=>{if(value===null||value===undefined||value==='')return '';const date=new Date(typeof value==='number'?value*1000:value);return Number.isNaN(date.valueOf())?String(value):date.toLocaleString(state.language);};
const textOf=value=>typeof value==='string'?value:JSON.stringify(value,null,2);
const canReview=()=>Boolean(state.session&&state.session.review_enabled&&state.reviewToken);
const canAdmin=()=>Boolean(state.session&&state.session.admin_control_enabled&&state.adminToken);
const candidateId=item=>item.candidate_id||item.id;
const actionable=item=>['candidate','deferred','pending'].includes(item.status);
const healthView={data:null,offset:0,error:null};
function healthControls(){for(const button of document.querySelectorAll("[data-health-current]"))button.disabled=state.busy||button.dataset.healthCurrent==="false";const next=healthView.data?.next_offset;$('health-previous').disabled=state.busy||healthView.offset===0;$('health-next').disabled=state.busy||next===null||next===undefined;}
function renderHealth(){
 const box=$('health-result'),data=healthView.data;box.replaceChildren();
 const badge=$('health-state');badge.textContent=t(!data?'healthOnDemand':data.snapshot_current===false?'healthStale':data.snapshot_current===true?'healthCurrent':'healthSnapshotUnknown');badge.setAttribute('data-tone',data?.snapshot_current===false?'warning':'neutral');
 $('health-error').textContent=healthView.error?errorText(healthView.error):'';$('health-error').hidden=!healthView.error;
 if(!data){box.append(node('p',t('healthUnloaded'),'muted'));healthControls();return;}
 box.append(node('strong',t('healthState_'+(strings['healthState_'+data.state]?data.state:'unavailable'))));
 if(data.state!=='not_started'&&data.state!=='unavailable'){
  box.append(node('p',t('healthSummary',{scanned:data.scanned,affected:data.affected,version:data.rule_version})),node('p',t('healthSnapshot'),'note'));
  if(data.snapshot_current===false)box.append(node('p',t('healthChanged'),'health-stale'));
  if(data.rule_version<data.expected_rule_version)box.append(node('p',t('healthOldRules'),'note'));
  if(data.completed)box.append(node('p',t('healthFinished',{time:stamp(data.completed)}),'muted'));
  const counts=Object.entries(data.issue_counts||{});if(counts.length)box.append(node('p',counts.map(([code,count])=>t(strings['healthIssue_'+code]?'healthIssue_'+code:'healthOther')+': '+count).join(' · '),'muted'));
  const items=data.items||[];
  if(!items.length)box.append(node('p',t(data.affected?'healthNoItems':'healthNoFindings'),'muted'));
  for(const item of items){
   const card=node('article',undefined,'card'),title=node('button',item.title||item.knowledge_id,'card-title');
   title.dataset.healthCurrent=String(item.current!==false);title.disabled=state.busy||item.current===false;
   title.addEventListener('click',()=>run(()=>showDetail('knowledge',item.knowledge_id,item.revision,title)));
   card.append(title,node('div','r'+item.revision+' · '+item.knowledge_id,'muted'));
   if(item.current===false)card.append(node('p',t('healthOldRevision'),'note'));
   for(const issue of item.issues||[])card.append(node('p',t(strings['healthIssue_'+issue]?'healthIssue_'+issue:'healthOther')));
   card.append(node('div',t('healthCheckedAt',{time:stamp(item.checked)}),'muted'));box.append(card);
  }
 }
 healthControls();
}
async function loadHealth(offset=0){
 const epoch=state.epoch,project=state.session?.project;healthView.error=null;
 try{const data=await api('knowledge-health',{offset,limit:20});if(data.project_id!==project)throw uiFailure('invalidResponse');healthView.data=data;healthView.offset=offset;}
 catch(error){if(epoch!==state.epoch||error.uiKey==='readCancelled')return;healthView.error=error;}
 if(epoch===state.epoch)renderHealth();
}
function resetHealth(){healthView.data=null;healthView.offset=0;healthView.error=null;$('knowledge-health').open=false;renderHealth();}
$('knowledge-health').addEventListener('toggle',()=>{if($('knowledge-health').open&&state.session&&!healthView.data)run(()=>loadHealth());});
$('health-refresh').addEventListener('click',()=>run(()=>loadHealth(healthView.offset)));
$('health-previous').addEventListener('click',()=>run(()=>loadHealth(Math.max(0,healthView.offset-20))));
$('health-next').addEventListener('click',()=>run(()=>{const next=healthView.data?.next_offset;if(next!==null&&next!==undefined)return loadHealth(next);}));
function setError(error){browserErrors.page=error;const message=errorText(error);for(const id of ['error','detail-error','receipt-error']){$(id).textContent=message;$(id).hidden=!message;}}
function staticLanguage(){document.documentElement.lang=state.language;document.title='agents-learning · '+t('knowledge');$('language').value=state.language;for(const e of document.querySelectorAll('[data-i18n]'))e.textContent=t(e.dataset.i18n);for(const e of document.querySelectorAll('[data-i18n-placeholder]'))e.placeholder=t(e.dataset.i18nPlaceholder);for(const e of document.querySelectorAll('[data-i18n-aria]'))e.setAttribute('aria-label',t(e.dataset.i18nAria));renderBrowserErrors();}
const BROWSER_READ_TIMEOUT=15000,browserReads=new Set();let browserReadGeneration=0;
function cancelBrowserReads(){browserReadGeneration++;for(const read of browserReads)read.cancel();browserReads.clear();}
function changeBrowserView(view){if(state.view===view)return;cancelBrowserReads();resetAdminReads();adminHistorySerial++;adminHistoryInFlight=null;state.view=view;}
async function api(path,params={},body){
 const epoch=state.epoch,generation=browserReadGeneration,reading=body===undefined;
 const query=new URLSearchParams(params).toString(),headers={Authorization:'Bearer '+state.token};
 const options={headers,cache:'no-store',credentials:'omit',referrerPolicy:'no-referrer'};
 if(!reading){options.method='POST';headers['Content-Type']='application/json';if(path.startsWith('admin-control/'))headers['X-Admin-Token']=state.adminToken;else headers['X-Review-Token']=state.reviewToken;options.body=JSON.stringify(body);}
 let read,timer,deadline;
 if(reading){
  const controller=typeof AbortController==='function'?new AbortController():null;
  if(controller)options.signal=controller.signal;
  deadline=new Promise((_,reject)=>{const cancel=key=>{reject(uiFailure(key));controller?.abort();};read={cancel:()=>cancel('readCancelled')};timer=setTimeout(()=>cancel('readTimedOut'),BROWSER_READ_TIMEOUT);});
  browserReads.add(read);
 }
 const request=async()=>{
  let response;try{response=await fetch('/api/'+path+(query?'?'+query:''),options);}catch(_e){throw uiFailure('networkFailed');}
  let data;try{data=await response.json();}catch(_e){throw uiFailure('invalidResponse');}
  if(epoch!==state.epoch)throw uiFailure('disconnected');
  if(reading&&generation!==browserReadGeneration)throw uiFailure('readCancelled');
  if(!response.ok)throw apiFailure(data,response.status);return data;
 };
 try{return await(reading?Promise.race([request(),deadline]):request());}
 finally{if(reading){clearTimeout(timer);browserReads.delete(read);}}
}
function controls(){for(const b of document.querySelectorAll('button,input,select,textarea'))if(b.id!=='disconnect')b.disabled=state.busy;$('previous').disabled=state.busy||state.offset===0;$('next').disabled=state.busy||state.next===null;$('field-previous').disabled=state.busy||!state.detail||state.fieldOffset===0;$('field-next').disabled=state.busy||!state.detail||state.fieldNext===null;$('evidence-previous').disabled=state.busy||state.evidenceOffset===0;$('evidence-next').disabled=state.busy||state.evidenceNext===null;for(const b of document.querySelectorAll('[data-review]'))b.disabled=state.busy||!canReview()||!state.selected.size;for(const b of document.querySelectorAll('[data-single-review]'))b.disabled=state.busy||!canReview()||!state.detailData||!actionable(state.detailData);$('clear-selection').disabled=state.busy||!state.selected.size;const pageItems=(state.listData?.items||[]).filter(actionable);$('select-page').disabled=state.busy||!pageItems.length;$('select-page').checked=Boolean(pageItems.length&&pageItems.every(x=>state.selected.has(candidateId(x))));$('select-page').indeterminate=pageItems.some(x=>state.selected.has(candidateId(x)))&&!$('select-page').checked;for(const check of document.querySelectorAll('[data-candidate-check]'))check.disabled=state.busy||!actionable((state.listData?.items||[]).find(x=>candidateId(x)===check.dataset.candidateCheck)||{});const plan=state.plan;$('confirm-plan').disabled=state.busy||!plan||!plan.plan.ready||(!state.uncertain&&expired(plan));$('close-plan').disabled=state.busy;$('cancel-plan').disabled=state.busy;adminControls();healthControls();}
function busy(value){state.busy=value;$('loading').hidden=!value;document.body.setAttribute('aria-busy',String(value));controls();}
async function run(action){if(state.busy)return;busy(true);setError('');try{await action();}catch(e){if(e.uiKey!=='readCancelled')setError(e);}finally{busy(false);}}
function renderMode(){const review=canReview(),admin=canAdmin();$('footer-note').textContent=t(state.view==='admin-control'&&admin?'adminFooter':'footer');$('admin-control-tab').hidden=!admin;$('mode').textContent=t(review?'reviewMode':admin?'adminGateNote':'readOnly');$('mode').classList.toggle('review',review||admin);$('mode-note').textContent=t(review?'modeReviewNote':admin?'adminModeNote':'modeReadNote');$('review-access-note').textContent=t(review?'readyAccess':state.session?.review_enabled?'noReviewToken':'modeReadNote');if(!admin){$('admin-control-panel').hidden=true;if(state.view==='admin-control'){state.view='knowledge';$('browser-list-panel').hidden=false;}}}
function renderStats(){
 const data=state.statsData;if(!data)return;
 const pid=data.project_id||state.session?.project||'';
 $('project').textContent=data.project_name||pid;
 $('project-context').textContent=[data.project_path,pid].filter(Boolean).join(' · ');
 $('stats').replaceChildren();
 for(const [title,value]of [['activeKnowledge',data.knowledge_active],['revokedKnowledge',data.knowledge_revoked],['observations',data.events],['stage_pending_review',data.workload?.stages?.pending_review]]){
  const card=node('div',undefined,'stat');card.append(node('span',t(title)),node('strong',value??t('unknown')));$('stats').append(card);
 }
}
function renderViewIntro(){
 const key={knowledge:'viewKnowledgeHint',candidates:'viewCandidatesHint',events:'viewEventsHint',admin:'viewAdminHint'}[state.view];
 $('view-heading').textContent=t(state.view==='admin-control'?'adminControl':state.view);
 $('view-description').textContent=key?t(key):'';
}
function appendCardTags(root,values){
 const tags=node('div',undefined,'tags');for(const value of values.filter(Boolean))tags.append(node('span',value,'tag'));root.append(tags);
}
function renderPager(data){state.next=data.next_offset??null;$('page-label').textContent=t('pageLabel',{total:data.total,from:data.items.length?(data.offset??state.offset)+1:0,to:(data.offset??state.offset)+data.items.length});}
Object.assign(strings,{
 invalidated:['Marked erroneous','已标记有误'],
 eventCorrection:['Mark event as erroneous','标记事件有误'],
 eventCorrectionReason:['Reason for correction','纠错原因'],
 eventCorrectionRequired:['Enter the reason before confirming.','请填写原因后再确认。'],
 eventCorrectionWarning:['The record stays in the timeline. It will no longer count as evidence.','原记录仍会保留在时间线中，并停止作为有效证据。'],
 eventCorrectionConfirmed:['Confirm event correction','确认标记有误'],
 eventCorrectionDone:['Event marked erroneous.','已将此事件标记为有误。'],
 eventCorrectionMore:['Event marked erroneous. Refresh to update earlier loaded pages.','已将此事件标记为有误。请刷新以更新较早加载的页面。'],
 eventCorrectionUnknown:['The correction result is unknown. Retry with the same reason or refresh the event.','纠错结果尚未确认。请使用相同原因重试，或刷新事件。'],
 eventCorrectionStale:['This capture has changed. Refresh the timeline before correcting it.','事件采集已变化，请刷新时间线后再纠错。']
});
const MAX_CORRECTION_EVENTS=200,eventCardInvalidation=new WeakMap();
function eventCard(item){
 const id=item.id||item.event_id,card=node('article',undefined,'card');
 const heading=node('strong'),updateHeading=()=>{heading.textContent=(item.type||'')+' · '+label(item.outcome);};
 updateHeading();
 card.append(heading,node('div',stamp(item.created)+' '+(item.tool_name||''),'muted'),node('p',item.summary||''),node('div',id||'','muted'));
 if(!id||item.outcome==='invalidated'||!item.can_correct||!canReview()||!state.session.event_correction_enabled)return card;
 const form=node('details'),reason=node('textarea'),reasonLabel=node('label'),confirm=node('button',t('eventCorrectionConfirmed'),'danger-quiet');
 const status=node('p',undefined,'muted');
 card.dataset.eventId=id;
 const markInvalidated=()=>{item.outcome='invalidated';updateHeading();form.hidden=true;};
 eventCardInvalidation.set(card,markInvalidated);
 status.setAttribute('role','status');
 reason.maxLength=500;reason.rows=3;
 reasonLabel.append(node('span',t('eventCorrectionReason')),reason);
 form.append(node('summary',t('eventCorrection')),node('p',t('eventCorrectionWarning'),'muted'),reasonLabel,confirm);
 confirm.addEventListener('click',()=>run(async()=>{
  const text=reason.value.trim();
  if(!text){status.textContent=t('eventCorrectionRequired');reason.focus();return;}
  const body={event_id:id,reason:text,confirmed:true};
  if(item.capture_digest)body.expected_capture_digest=item.capture_digest;
  const timeline=[...(state.detail?.kind==='knowledge'?state.history.events||[]:[]),
   ...(state.view==='events'?state.listData?.items||[]:[])];
  const allIds=[...new Set(timeline.map(event=>event.id||event.event_id).filter(Boolean))];
  const first=Math.max(0,allIds.indexOf(id)-Math.floor(MAX_CORRECTION_EVENTS/2));
  const visible=allIds.slice(first,first+MAX_CORRECTION_EVENTS);
  if(visible.length)body.visible_event_ids=visible;
  let receipt;
  try{
   receipt=await api('review/invalidate-event',{},body);
   if(receipt.status!=='invalidated'||receipt.event_id!==id||receipt.project!==state.session.project)throw uiFailure('eventCorrectionUnknown');
  }catch(error){
   status.textContent=error.diagnostic?.startsWith('event capture changed;')?t('eventCorrectionStale'):
    ['networkFailed','invalidResponse','eventCorrectionUnknown'].includes(error.uiKey)?t('eventCorrectionUnknown'):errorText(error);
   return;
  }
  const confirmed=new Set([id]);
  if(Array.isArray(receipt.invalidated_event_ids)){
   const expected=new Set(visible);
   for(const changed of receipt.invalidated_event_ids)if(expected.has(changed))confirmed.add(changed);
  }
  for(const event of timeline)if(confirmed.has(event.id||event.event_id))event.outcome='invalidated';
  for(const mounted of document.querySelectorAll('[data-event-id]')){
   if(confirmed.has(mounted.dataset.eventId))eventCardInvalidation.get(mounted)?.();
  }
  markInvalidated();
  status.textContent=t(allIds.length>visible.length?'eventCorrectionMore':'eventCorrectionDone');
  if(state.detail?.kind==='knowledge')await loadField();
 }));
 card.append(form,status);
 return card;
}
function preflightNode(preflight,status){const published=status==='published';const currentIssues=(preflight?.issues||[]).filter(item=>!(published&&item.code==='candidate_state'));const healthy=Boolean(preflight&&(published?!currentIssues.length:preflight.publishable));const box=node('div',undefined,'checks '+(healthy?'ready':'blocked'));box.append(node('strong',t(!preflight?'noChecks':published?healthy?'publishedResult':'publishedNeedsReview':healthy?'publishable':'blocked')));for(const [kind,key]of [['issues','issues'],['warnings','warnings']]){const items=(kind==='issues'?currentIssues:preflight?.[kind]||[]).filter(item=>!(published&&item.code==='equivalent_active'));if(!items.length)continue;box.append(node('div',t(key),'muted'));const list=node('ul');for(const item of items){const key='check_'+item.code;const entry=node('li',strings[key]?t(key):item.message||item.code||textOf(item),kind==='warnings'?'warning':'');if(['source_invalid','history_blocked'].includes(item.code)&&item.message){const details=node('details');details.append(node('summary',t('originalCheck')),node('pre',item.message));entry.append(details);}list.append(entry);}box.append(list);}if(preflight?.history_budget_paused)box.append(node('p',t('budgetPaused'),'muted'));return box;}
function renderSelection(){$('selection-count').textContent=t('selection',{count:state.selected.size,max:MAX_SELECTION});}
function renderList(){
 renderViewIntro();
 $('workload-tools').hidden=state.view!=='admin';
 if(state.view==='admin-control'){renderAdminState();return;}
 const target=$('list');target.replaceChildren();$('filters').hidden=state.view!=='knowledge';$('candidate-tools').hidden=state.view!=='candidates';
 const data=state.listData;if(!data)return;
 if(state.view==='admin'){renderWorkload(data);return;}
 for(const item of data.items){if(state.view==='events'){target.append(eventCard(item));continue;}
const candidate=state.view==='candidates';const card=node('article',undefined,'card'+(candidate?' candidate-card':''));const body=node('div',undefined,'card-body');if(candidate){const check=node('input');check.type='checkbox';check.dataset.candidateCheck=candidateId(item);check.checked=state.selected.has(candidateId(item));check.setAttribute('aria-label',item.title||candidateId(item));check.addEventListener('change',()=>{const id=candidateId(item);if(check.checked){if(state.selected.size>=MAX_SELECTION){check.checked=false;setError(t('selectionLimit',{max:MAX_SELECTION}));return;}state.selected.set(id,{title:item.title});}else state.selected.delete(id);renderSelection();controls();});card.append(check);}
 const title=node('button',item.title||candidateId(item),'card-title');title.dataset.detailKey=(candidate?'candidate':'knowledge')+':'+(candidate?candidateId(item):item.knowledge_id);
 title.addEventListener('click',()=>run(()=>showDetail(candidate?'candidate':'knowledge',candidate?candidateId(item):item.knowledge_id,item.revision,title)));body.append(title);
 appendCardTags(body,[label(candidate?item.status:item.state),!candidate?'r'+item.revision:'',label(item.category==='project'?'projectCategory':item.category),label(item.knowledge_kind),label(item.validation_level),item.knowledge_tier?label(item.knowledge_tier):'',!candidate?label(item.source_health):'']);
 if(item.preview)body.append(node('p',item.preview,'card-preview'));
 if(!candidate)knowledgeNotice(body,item);
 if(item.problem_changed)body.append(node('p',t('sourceChanged'),'note'));
 if(candidate)body.append(preflightNode(item.preflight,item.status));
 body.append(node('div',stamp(item.created)+' · '+(candidate?candidateId(item):item.knowledge_id),'card-footer'));card.append(body);target.append(card);
 }
 if(!data.items.length){
  const filtered=state.view==='knowledge'&&($('query').value.trim()||$('category').value||$('state').value!=='active');
  const empty=node('div',undefined,'empty-state');empty.append(node('strong',t(filtered?'emptySearchTitle':'emptyViewTitle')),node('p',t(filtered?'emptySearchHint':'emptyViewHint'),'muted'));target.append(empty);
 }
 renderPager(data);renderSelection();}

async function loadStats(){state.statsData=await api('stats');renderStats();}
async function loadList(){renderMode();const managing=state.view==='admin-control'&&canAdmin();$('browser-list-panel').hidden=managing;$('admin-control-panel').hidden=!managing;if(managing){$('detail').hidden=true;$('receipt').hidden=true;await loadAdminState();scheduleAdminPoll();return;}scheduleAdminPoll();const params={offset:state.offset,limit:20};let route=state.view;if(route==='knowledge'){route='knowledge-list';Object.assign(params,{q:$('query').value,state:$('state').value,category:$('category').value});}if(route==='candidates')params.status=$('candidate-status').value;if(route==='admin'){route='admin-groups';Object.assign(params,{view:workloadGroup?'cases':$('workload-view').value||'groups',stage:$('workload-stage').value||'pending_review',group_id:workloadGroup});}state.listData=await api(route,params);renderList();}
function renderEvidence(data){const evidence=data.evidence||{items:[],total:0,offset:0,next_offset:null};const target=$('evidence-items');target.replaceChildren();for(const item of evidence.items){const box=node('article',undefined,'evidence-item');box.append(node('strong',item.type||item.event_type||item.event_id||item.id||''),node('div',[item.event_id||item.id,label(item.outcome),label(item.health),stamp(item.created)].filter(Boolean).join(' · '),'muted'));if(item.payload_text!==undefined)box.append(node('pre',item.payload_text));else if(item.payload!==undefined)box.append(node('pre',textOf(item.payload)));else box.append(node('pre',textOf(item)));if(item.truncated||item.payload_truncated)box.append(node('p',t('truncatedEvidence'),'muted'));target.append(box);}if(!evidence.items.length)target.append(node('p',t('noEvidence'),'muted'));state.evidenceNext=evidence.next_offset??null;$('evidence-label').textContent=t('pageLabel',{total:evidence.total,from:evidence.items.length?evidence.offset+1:0,to:evidence.offset+evidence.items.length});}
function renderSources(data){const target=$('sources');target.replaceChildren();for(const source of data.sources||[]){const e=node('div',undefined,'history-item');e.append(node('strong',source.problem_id+' · '+t('caseRevision',{revision:source.problem_revision})),node('p',label(source.health)+(source.problem_changed?' · '+t('sourceChanged'):'')+' · '+t('toolObserved',{value:t(source.current_tool_success?'yes':'no')})));for(const ref of source.evidence||[])e.append(node('div',ref.event_id+' · '+label(ref.health)+' · '+label(ref.outcome),'muted'));if(source.evidence_count>(source.evidence||[]).length)e.append(node('p',t('moreEvidence'),'muted'));target.append(e);}if(!(data.sources||[]).length){target.append(node('p',t('noSources'),'muted'));for(const ref of data.evidence||[])target.append(node('p',ref.event_id+' · '+label(ref.health)));}if(data.sources_truncated)target.append(node('p',t('sourceLimit',{total:data.source_count}),'muted'));}
function renderDetail(){if(state.view==='admin-control'){closeDetail();return;}const data=state.detailData;if(!state.detail||!data)return;const candidate=state.detail.kind==='candidate';$('detail').hidden=false;$('detail-kind').textContent=t(candidate?'candidateDetail':'knowledgeDetail');$('detail-title').textContent=data.title||data.body?.title||state.detail.id;$('detail-meta').textContent=[label(candidate?data.status:data.state),data.revision?'r'+data.revision:'',label(data.validation_level||data.body?.validation_level),label(data.knowledge_kind||data.body?.knowledge_kind),data.source_health?label(data.source_health):'',data.knowledge_tier?label(data.knowledge_tier):''].filter(Boolean).join(' · ');$('detail-context').replaceChildren();if(!candidate)knowledgeNotice($('detail-context'),data);if(candidate&&data.problem){$('detail-context').append(node('p',data.problem.summary||''),node('div',data.problem.id+' · '+t('caseRevision',{revision:data.problem.revision}),'muted'));}const metadata=data.body?.metadata||data.metadata;if(metadata&&Object.keys(metadata).length){const details=node('details');details.append(node('summary',t('metadata')),node('pre',textOf(metadata)));$('detail-context').append(details);}$('preflight').replaceChildren();if(candidate)$('preflight').append(preflightNode(data.preflight,data.status));$('detail-review-actions').hidden=!candidate;$('candidate-evidence').hidden=!candidate;$('knowledge-history').hidden=candidate;const field=data.field||{};$('detail-text').textContent=field.text||t('emptyField');state.fieldNext=field.next_offset??null;$('field-label').textContent=t('fieldLabel',{field:t(state.section),total:field.total_chars||0,offset:field.offset||0});for(const b of document.querySelectorAll('[data-section]'))b.classList.toggle('selected',b.dataset.section===state.section);if(candidate)renderEvidence(data);else renderSources(data);}
async function loadField(){
 const detail=state.detail;if(!detail)return;const top=$('detail-dialog').scrollTop;
 const candidate=detail.kind==='candidate';const params={section:state.section,offset:state.fieldOffset,limit:8000};
 if(candidate)Object.assign(params,{candidate_id:detail.id,evidence_offset:state.evidenceOffset,evidence_limit:10});
 else Object.assign(params,{knowledge_id:detail.id,revision:detail.revision});
 const data=await api(candidate?'candidate':'knowledge',params);if(state.detail!==detail)return;
 state.detailData=data;renderDetail();$('detail-text').scrollTop=0;
 if($('detail-dialog').open)$('detail-dialog').scrollTop=top;
}
function renderHistory(kind){const target=$(kind==='events'?'source-events':kind);target.replaceChildren();const items=state.history[kind]||[];for(const item of items){if(kind==='events'){target.append(eventCard(item));continue;}const e=node('div',undefined,'history-item');if(kind==='revisions'){const b=node('button','r'+item.revision+' · '+label(item.state)+' · '+item.title);b.addEventListener('click',()=>run(async()=>{state.detail.revision=item.revision;state.fieldOffset=0;await loadField();}));e.append(b,node('span',' '+stamp(item.created),'muted'));}else e.append(node('strong',label(item.action)+' · r'+item.revision),node('p',item.reason),node('span',stamp(item.created)+' · '+item.actor,'muted'));target.append(e);}if(!items.length)target.append(node('p',t('empty'),'muted'));$('more-'+kind).hidden=state.pages[kind]===null;}
async function loadHistory(kind,append=false){const top=$('detail-dialog').scrollTop;const data=await api(kind,{knowledge_id:state.detail.id,offset:append?(state.pages[kind]||0):0,limit:20});state.history[kind]=append?[...(state.history[kind]||[]),...data.items]:data.items;state.pages[kind]=data.next_offset;renderHistory(kind);if($('detail-dialog').open)$('detail-dialog').scrollTop=top;}
function newRequestId(){if(crypto.randomUUID)return crypto.randomUUID();return Array.from(crypto.getRandomValues(new Uint8Array(20)),x=>x.toString(16).padStart(2,'0')).join('');}
function expired(plan){const value=plan.expires_at;const time=typeof value==='number'?value*1000:Date.parse(value);return Number.isFinite(time)&&Date.now()>=time;}
function planError(error){browserErrors.plan=error;const message=errorText(error);$('plan-error').textContent=message;$('plan-error').hidden=!message;}
function renderPlan(){$('unresolved').hidden=!state.uncertain;const envelope=state.plan;if(!envelope)return;const plan=envelope.plan;$('plan-heading').textContent=t('previewTitle',{action:t(plan.action),count:plan.items.length});$('plan-meta').textContent=t('expires',{time:stamp(envelope.expires_at)});$('plan-reason').textContent=plan.reason||t('noReason');$('plan-items').replaceChildren();for(const item of plan.items){const card=node('article',undefined,'history-item');card.append(node('strong',item.title||item.candidate_id),node('div',item.candidate_id+' · '+label(item.status),'muted'));if(item.knowledge_id)card.append(node('div',item.knowledge_id+' · '+t('expectedRevision',{revision:item.expected_revision}),'muted'));card.append(preflightNode(item.preflight,item.status));$('plan-items').append(card);}if(expired(envelope)&&!state.uncertain)planError(t('planExpired'));else if(!plan.ready)planError(t('blockedPlan'));$('confirm-plan').textContent=t(state.uncertain?'retryAction':'confirmAction',{action:t(plan.action)});$('confirm-plan').classList.toggle('primary',plan.action!=='reject');$('confirm-plan').classList.toggle('danger-quiet',plan.action==='reject');}
async function prepare(ids,action,opener){if(state.uncertain&&state.plan){renderPlan();if(!$('review-dialog').open)openReadingDialog('review-dialog',opener);return;}if(!canReview())throw new Error(t('reviewUnavailable'));if(!ids.length)throw new Error(t('selectFirst'));if(ids.length>MAX_SELECTION)throw new Error(t('selectionLimit',{max:MAX_SELECTION}));const data=await api('review/prepare',{}, {candidate_ids:ids,action,reason:$('review-reason').value.trim()});state.plan=data;state.planRequest=newRequestId();state.uncertain=false;planError('');renderPlan();openReadingDialog('review-dialog',opener);}
function renderReceipt(){$('view-receipt').hidden=!state.receipt;if(state.view==='admin-control'){$('receipt').hidden=true;return;}if(!state.receipt)return;const data=state.receipt;$('receipt').hidden=false;$('receipt-summary').textContent=t('receiptSummary',{action:t(data.action),count:data.results.length});$('receipt-items').replaceChildren();for(const item of data.results){const line=node('div',undefined,'history-item');line.append(node('strong',item.title||item.candidate_id),node('span',' '+label(item.status),'tag'));if(item.title)line.append(node('div',item.candidate_id,'muted'));if(item.knowledge_id)line.append(node('div',item.knowledge_id+(item.revision?' · r'+item.revision:''),'muted'));if(item.deduplicated)line.append(node('div',t('deduplicated'),'muted'));if(item.error||item.reason)line.append(node('p',item.error||item.reason));$('receipt-items').append(line);}}
async function lookupReceipt(){const data=await api('review-receipt',{request_id:state.planRequest});if(!data.found)return null;if(data.plan_digest!==state.plan.plan.plan_digest||data.response?.request_id!==state.planRequest)throw new Error(t('receiptMismatch'));return data.response;}
async function applyReceipt(data){
 const epoch=state.epoch,titles=new Map((state.plan?.plan.items||[]).map(item=>[item.candidate_id,item.title]));
 state.receipt={...data,results:data.results.map(item=>({...item,title:titles.get(item.candidate_id)||''}))};
 state.uncertain=false;$('unresolved').hidden=true;for(const item of data.results)state.selected.delete(item.candidate_id);
 state.plan=null;state.planRequest=null;renderReceipt();renderSelection();
 try{await loadStats();await loadList();if(state.detail?.kind==='candidate')await loadField();}
 finally{if(epoch===state.epoch){closeReadingDialog('review-dialog',false);showReceipt();}}
}
async function commit(){
 if(!state.plan)return;const epoch=state.epoch;planError('');let data;
 if(state.uncertain){try{data=await lookupReceipt();}catch(e){if(epoch===state.epoch)planError(withErrorNotice(e,'unknownResult'));return;}}
 if(!data&&expired(state.plan)){planError(t('planExpired')+(state.uncertain?' '+t('unknownResult'):''));return;}
 if(!data){try{data=await api('review/commit',{}, {plan_id:state.plan.plan_id,request_id:state.planRequest});}
  catch(e){if(epoch!==state.epoch)return;state.uncertain=state.uncertain||!e.status||e.status>=500;
   if(state.uncertain){try{data=await lookupReceipt();}catch(_e){/* Preserve the original operation for an explicit retry. */}}
   if(!data){planError(state.uncertain?withErrorNotice(e,'unknownResult'):e);renderPlan();return;}
  }
 }
 if(epoch!==state.epoch)return;await applyReceipt(data);
}
Object.assign(strings,{adminGlobalProtection:['Global protection for all projects','所有项目的全局保护'],adminGlobalProtectionNote:['This cap applies to all projects in this knowledge directory. Saving does not enable an administrator or start reviews.','此上限影响本知识目录内所有项目；保存不会开启管理员或启动审核。'],adminGlobalDaily:['All-project daily call cap (UTC)','所有项目每日总调用上限（UTC）'],adminGlobalSave:['Save all-project cap','保存全局总上限'],adminGlobalConfirm:['Change the daily cap for ALL projects in this data directory to {limit}? Project limits remain separate.','将本知识目录内所有项目的每日总上限改为 {limit}？各项目限额仍独立。']});
let adminGlobalDraft=null;
Object.assign(strings,{adminGlobalBudget:['Project budget: changes apply only to this project across hosts; global protection is configured separately.','项目预算：设置仅影响当前项目的各宿主；全局保护单独配置。'],adminBudgetShared:['Project allowance is independent across projects and shared across this project’s hosts; global protection also applies.','项目额度独立计算，同项目各宿主共用；另受全局保护限制。'],adminSummaryEnabled:['Organize conversation summaries using the project model budget','整理会话摘要（使用当前项目模型预算）'],adminUsageCalls:['Project review attempts today','项目今日审核尝试'],adminUsageRemaining:['Project calls remaining today','项目今日剩余额度'],adminCompletedReviews:['Valid review results','有效审核结论'],adminFailedAttempts:['Failed attempts','失败尝试'],adminUnknownResults:['Unknown results','结果未知'],adminStartedAttempts:['Started review processes','已启动审核进程'],adminGlobalCalls:['All-project review attempts today','所有项目今日合计尝试'],adminGlobalRemaining:['Global protection remaining','全局保护剩余额度'],adminUsageUnavailable:['Project usage unavailable; update the runtime before changing settings.','项目统计暂不可用，请更新运行端后设置。'],adminBudgetScope:['Blocking scope: {scope}','当前限制范围：{scope}'],adminProjectScope:['Current project','当前项目'],adminGlobalScope:['All projects in this data directory','本数据目录下所有项目'],adminDay:['Accounting day (UTC)','统计日期（UTC）'],adminTokenUnknown:['Unknown (some attempts did not report usage)','未知（部分尝试未上报用量）']});
function projectUsage(data){return data?.project_usage?.scope==='project'&&data.project_usage.project_id===data.project_id?data.project_usage:null;}
function projectBudget(data){return data?.project_budget_policy?.scope==='project'&&data.project_budget_policy.project_id===data.project_id?data.project_budget_policy:null;}
function reportedTokens(usage,key='reported_tokens'){return !usage?null:usage.usage_unknown_attempts>0?t('adminTokenUnknown'):usage[key];}
const ADMIN_FIELDS=['admin-model-mode','admin-model','admin-frequency-preset','admin-daily-calls','admin-batch-calls','admin-batch-seconds','admin-run-seconds','admin-summary-enabled','admin-auto-publish','admin-publication-mode'];
const ADMIN_LIMITS=[['admin-daily-calls','max_calls_per_day','adminDailyCalls',0,100000],['admin-batch-calls','max_calls_per_batch','adminBatchCalls',1,20],['admin-batch-seconds','max_batch_seconds','adminBatchSeconds',1,600],['admin-run-seconds','max_run_seconds','adminRunSeconds',1,3600]];
const ADMIN_PRESETS={light:{max_calls_per_day:15,max_calls_per_batch:2,max_batch_seconds:180,max_run_seconds:300},balanced:{max_calls_per_day:100,max_calls_per_batch:5,max_batch_seconds:300,max_run_seconds:600},active:{max_calls_per_day:300,max_calls_per_batch:10,max_batch_seconds:600,max_run_seconds:1200},minimal:{max_calls_per_day:5,max_calls_per_batch:1,max_batch_seconds:150,max_run_seconds:180}};
function detectAdminPreset(){const cur={};for(const [id,key]of ADMIN_LIMITS)cur[key]=Number($(id).value);for(const [name,vals]of Object.entries(state.adminData?.presets||ADMIN_PRESETS))if(Object.keys(vals).every(k=>cur[k]===vals[k]))return name;return 'custom';}
function syncAdminPresetUI(){const matched=detectAdminPreset();if($('admin-frequency-preset'))$('admin-frequency-preset').value=matched;if(matched==='custom'&&$('admin-advanced-limits'))$('admin-advanced-limits').open=true;const helpMap={light:'presetHelpLight',balanced:'presetHelpBalanced',active:'presetHelpActive',minimal:'presetHelpMinimal'};if($('admin-preset-help'))$('admin-preset-help').textContent=helpMap[matched]?t(helpMap[matched]):t('presetHelpCustom',{daily:$('admin-daily-calls').value||0,batch:$('admin-batch-calls').value||0,batchSec:$('admin-batch-seconds').value||0,runSec:$('admin-run-seconds').value||0});}
function adminVersions(data){return [data.policy?.policy_version,data.project_budget_policy?.version,data.settings_version,data.session_epoch,data.governance_epoch];}
function adminEditing(){return state.adminDirty||ADMIN_FIELDS.some(id=>$(id)===document.activeElement);}
function hydrateAdminForm(data){state.adminFormBase=JSON.parse(JSON.stringify(data));state.adminDirty=false;state.adminStale=false;const firstSuggestion=!data.enabled&&!data.policy?.policy_version&&data.policy?.model_mode==='default';$('admin-model-mode').value=firstSuggestion?'first':data.policy?.model_mode||'first';if(firstSuggestion)state.adminDirty=true;$('admin-model').value=data.policy?.model||'';$('admin-summary-enabled').checked=Boolean(data.work_summary?.enabled);const firstPublication=Boolean(data.publication_policy?.first_enable_recommended);$('admin-auto-publish').checked=Boolean(data.publication_policy?.enabled)||firstPublication;$('admin-publication-mode').value=firstPublication?'tiered':data.publication_policy?.mode||'verified_operation_solutions';if(firstPublication)state.adminDirty=true;for(const [id,key]of ADMIN_LIMITS)$(id).value=String(projectBudget(data)?.values?.[key]??'');syncAdminPresetUI();}
function adminReason(reason){if(!reason)return '';const key=String(reason).split(':')[0];if(strings[key])return t(key);const keys={available:'adminAdmissionAvailable',budget_exhausted:'adminAdmissionBudget',token_budget_exhausted:'adminAdmissionTokens',concurrency_limited:'adminAdmissionConcurrency',no_review_increment:'adminNoIncrement',administrator_first_model_unavailable:'adminModelUnavailable',administrator_current_model_unavailable:'adminModelUnavailable',executor_not_ready:'adminModelUnavailable',cli_unavailable:'adminCliUnavailable',administrator_disabled:'adminDisabled',accepted:'adminStatusAccepted',not_requested:'adminStatusNotRequested',unconfirmed:'adminStatusUnconfirmed',already_running:'adminStatusRunning',background_launch_failed:'adminLaunchFailed',no_ready_work_or_executor_or_budget:'adminNoReadyWork'};return keys[key]?t(keys[key]):String(reason);}
function adminStatusRow(title,value){const row=node('div',undefined,'admin-status-line');row.append(node('span',t(title)),node('strong',value===null||value===undefined?t('unknown'):String(value)));return row;}
Object.assign(strings,{adminSummaryBalanced:['Balanced summary strategy: reuse complete public records directly. Stage review has priority; separate AI summaries cover only work that still needs organization.','均衡摘要策略：完整公开记录直接复用；阶段资料优先阶段审核，独立 AI 摘要仅整理仍需处理的工作。'],adminSummaryAllWindows:['All-window summary strategy: eligible windows may receive a separate AI summary, including public records. This uses the project model budget.','全部窗口摘要策略：符合条件的窗口可单独调用 AI 摘要，包括公开记录，使用项目模型预算。'],adminSummaryStrategyUnknown:['The runtime did not report a recognized summary strategy. Refresh or check the runtime version.','运行端未报告可识别的摘要策略，请刷新或核对运行版本。']});
function renderSummaryStrategy(data){const strategy=data.work_summary?.strategy;$('admin-summary-strategy').textContent=t(strategy==='balanced'?'adminSummaryBalanced':strategy==='all_windows'?'adminSummaryAllWindows':'adminSummaryStrategyUnknown');}
Object.assign(strings,{"stageProtectedBacklog":["{batches} protected failed batches cover {phases} stages awaiting action. New work can proceed; old calls will not retry automatically.","{batches} 个受保护失败批次关联 {phases} 个阶段待处理；新工作可继续，旧调用不会自动重试。"],"stageRegistration_task_missing":["The latest complete public reply did not register a stage: it had no task. Register a task first when delivering a stage.","最近完整公开回复未登记阶段：当时没有任务；若为阶段交付，请先登记任务。"],"stageRegistration_task_not_delivered":["The latest complete public reply did not register a delivery stage: the task was not delivered at that point.","最近完整公开回复未登记为交付阶段：任务当时尚未交付。"],"stageRegistration_delivery_already_registered":["The latest complete public reply added no stage: that task delivery was already registered.","最近完整公开回复未新增阶段：对应任务交付已经登记。"],"stageRegistration_delivery_not_registered":["The latest complete public reply has a delivered task but no matching stage. Check the record in Review & settings.","最近完整公开回复已有任务交付，但未找到对应阶段；请在审批与设置核对记录。"]});
Object.assign(strings,{"stageRegistration_awaiting_capture_seal": ["The latest complete public reply still awaits sealing or capture recovery; completed stage registration is not confirmed.", "最近完整公开回复仍待封存或采集恢复，尚不能确认阶段已登记完成。"]});
function phaseHealthLines(value){const lines=[],b=value?.protected_backlog,r=value?.latest_delivery_registration;if(Number.isSafeInteger(b?.batches)&&b.batches>0&&Number.isSafeInteger(b.phases)&&b.phases>=0)lines.push(t('stageProtectedBacklog',{batches:b.batches,phases:b.phases}));if(['not_registered','pending'].includes(r?.state)&&['task_missing','task_not_delivered','delivery_already_registered','delivery_not_registered','awaiting_capture_seal'].includes(r.reason))lines.push(t('stageRegistration_'+r.reason));return lines;}
Object.assign(strings,{
 adminFollowSource:['Select automatic follow and review before saving','选择自动跟随，核对后保存'],
 adminModelComparison:['Last review plan used {review}. Its source chat now reports {source}.','上次审核计划指定 {review}，该来源对话最近上报 {source}。'],
 adminModelFailureNote:['The last request failed. A difference in models alone cannot explain why.','上次请求失败。仅凭模型不同无法判断失败原因。'],
 adminPerSource:['Models selected per source chat','按来源对话分别选模型'],
 administrator_current_model_ambiguous:['Several models were observed. Each review needs a known source chat.','项目中有多种模型，审核时按已确认的来源对话选择。'],
 administrator_current_model_provider_mismatch:['Automatic follow requires the same host for capture and review.','自动跟随要求审核与采集使用同一宿主。']
});
function renderModelComparison(routing,mode){
 const comparison=routing.model_comparison;
 const show=Boolean(comparison?.different&&comparison.review_model&&comparison.source_model);
 $('admin-model-comparison').hidden=!show;
 $('admin-model-comparison-text').textContent=show?t('adminModelComparison',{review:comparison.review_model,source:comparison.source_model})+(comparison.failed?' '+t('adminModelFailureNote'):''):'';
 $('admin-follow-source').hidden=!show||mode!=='first'||routing.executor?.model!==comparison?.review_model;
}
function adminReadinessStatus(data,admitted){
 if(!data.enabled)return 'adminDisabled';
 const diagnostic=data.diagnostic||{};
 if(data.runner?.running||['worker_reserved','worker_claimed','model_reserved','model_launching','model_started'].includes(diagnostic.phase))return 'adminRunning';
 if(diagnostic.queue_blocked_by_protected_calls===true||['unknown_call_requires_review','failed_call_requires_review'].includes(diagnostic.reason))return 'adminWaiting';
 if(diagnostic.reason==='protected_history_only')return 'adminIdleProtected';
 if(admitted&&data.routing?.reason==='administrator_current_model_ambiguous'&&(!diagnostic.reason||['ready','queue_not_checked'].includes(diagnostic.reason)))return 'adminPerSource';
 return data.routing?.ready&&admitted?'adminReady':'adminWaiting';
}
function renderAdminState(){renderMode();if(!canAdmin())return;const data=state.adminData;$('admin-control-panel').hidden=state.view!=='admin-control';$('browser-list-panel').hidden=state.view==='admin-control';if(!data)return;renderSummaryStrategy(data);const usage=projectUsage(data),globalUsage=data.global_usage,admission=data.admission;$('admin-scope').textContent=t('adminScope',{project:data.project_id,host:data.host_scope});$('admin-state').textContent=t(data.enabled?data.runner?.running?'adminRunning':'adminEnabled':'adminDisabled');$('admin-state').classList.toggle('review',Boolean(data.enabled));const stats=$('admin-status-cards');stats.replaceChildren();for(const [name,value]of [['adminUsageCalls',usage?.counted_attempts],['adminCompletedReviews',(usage?.effective_completed_reviews??usage?.completed_reviews)],['adminFailedAttempts',usage?.failed_attempts],['adminUsageRemaining',usage?.remaining_calls]]){const card=node('div',undefined,'stat');card.append(node('span',t(name)),node('strong',value??t('unknown')));stats.append(card);}
const ready=$('admin-readiness');ready.replaceChildren();const routing=data.routing||{};const admitted=admission?.admission_status==='available';const status=adminReadinessStatus(data,admitted);ready.append(node('strong',t(status)));ready.className='checks '+(status==='adminReady'?'ready':'');const reason=status==='adminPerSource'?routing.reason:data.diagnostic?.reason||routing.reason||(!admitted?admission?.admission_status:null);const modelWait=data.enabled&&data.policy?.model_mode!=='current'&&['model_change_required','model_backoff'].includes(routing.reason)?routing.reason:null;for(const code of new Set([reason,modelWait]))if(code)ready.append(node('p',t('adminReadinessReason',{reason:adminReason(code)}),'muted'));if(routing.executor?.model)ready.append(node('p',routing.executor.model,'muted'));if(!usage)ready.append(node('p',t('adminUsageUnavailable'),'muted'));if(admission?.blocking_scope)ready.append(node('p',t('adminBudgetScope',{scope:t(admission.blocking_scope==='project'?'adminProjectScope':'adminGlobalScope')}),'muted'));if(usage?.next_reset_at)ready.append(node('p',t('adminResetAt',{time:stamp(usage.next_reset_at)}),'muted'));
const mode=$('admin-model-mode').value;$('admin-model-help').textContent=t({first:'adminModelFirstHelp',default:'adminModelDefaultHelp',current:'adminModelCurrentHelp',fixed:'adminModelFixedHelp'}[mode]||'adminModelFirstHelp');$('admin-fixed-fields').hidden=mode!=='fixed';renderModelComparison(routing,mode);$('admin-first-binding').hidden=mode!=='first';const first=routing.first_binding;const firstModel=typeof first==='string'?first:first?.model;$('admin-first-binding').textContent=t(firstModel?'adminFirstBound':'adminFirstWaiting',{model:firstModel||''});const observed=$('admin-observed-models'),oldChoice=observed.value;observed.replaceChildren();const blank=node('option',t('adminObservedChoose'));blank.value='';observed.append(blank);const seen=new Set();for(const entry of routing.observed_models||[]){const value=typeof entry==='string'?entry:entry.model;if(!value||seen.has(value))continue;seen.add(value);const option=node('option',value+(entry.active?' · '+t('adminObservedActive'):''));option.value=value;observed.append(option);}observed.value=seen.has(oldChoice)?oldChoice:'';
$('admin-edit-note').textContent=t(state.adminStale?'adminExternalChange':state.adminDirty?'adminUnsaved':'adminSettingsSaved');$('admin-unresolved').hidden=!state.adminPending?.uncertain;$('admin-result').hidden=!state.adminResult;if(state.adminResult){const result=state.adminResult;const localHistory=result.action==='history_response_recheck';const key=localHistory?(result.status==='rejected'?'historyResponseRejected':(result.status==='access_reconfirmed'||result.result?.mode==='reconfirm_access'||result.result?.result?.access_reconfirmation===true)?'historyResponseAccessConfirmed':'historyResponseAccepted'):result.history_review?'flowHistoryQueued':!result.settings?.enabled?'adminStopping':result.status==='already_running'||result.launch?.status==='already_running'?'adminAlreadyRunning':result.status==='waiting'||result.launch?.status==='waiting'?'adminLaunchWaiting':result.status==='accepted'?'adminQueued':'adminConfigured';$('admin-result').replaceChildren(node('strong',t(key)));if(localHistory&&result.result?.rejection)$('admin-result').append(node('p',t('responseRejection',{code:label(result.result.rejection.code),path:result.result.rejection.path||'—'}),'note'));if(result.launch?.status)$('admin-result').append(node('p',t('adminLaunch',{status:adminReason(result.launch.status)}),'muted'));if(result.launch?.reason)$('admin-result').append(node('p',t('adminReason',{reason:adminReason(result.launch.reason)}),'muted'));}
renderWorkloadQueue(data);$('admin-usage-details').replaceChildren(adminStatusRow('adminDay',usage?.utc_day),adminStatusRow('adminReportedTokens',reportedTokens(usage)),adminStatusRow('adminAccountedTokens',reportedTokens(usage,'accounted_tokens')),adminStatusRow('adminUsageCalls',usage?.counted_attempts),adminStatusRow('adminStartedAttempts',usage?.started_attempts),adminStatusRow('adminCompletedReviews',(usage?.effective_completed_reviews??usage?.completed_reviews)),adminStatusRow('adminLocallyRecovered',usage?.locally_recovered_reviews),adminStatusRow('adminFailedAttempts',usage?.failed_attempts),adminStatusRow('adminUnknownResults',usage?.result_unknown_attempts),adminStatusRow('adminUsageRemaining',usage?.remaining_calls),adminStatusRow('adminGlobalCalls',globalUsage?.counted_attempts??globalUsage?.used_calls),adminStatusRow('adminGlobalRemaining',globalUsage?.remaining_calls));const globalPolicy=data.global_budget_policy;if(!adminGlobalDraft)$('admin-global-calls').value=String(globalPolicy?.values?.max_calls_per_day??'');syncAdminPresetUI();adminControls();renderAdminRecovery(data);renderAdminFlow(data);renderAdminReadFailure();}
function adminControls(){const locked=state.busy||!canAdmin()||!state.adminData||!projectUsage(state.adminData)||!projectBudget(state.adminData)||Boolean(state.adminPending);for(const id of ADMIN_FIELDS)$(id).disabled=locked;$('admin-follow-source').disabled=locked||state.adminStale;$('admin-observed-models').disabled=locked;$('admin-model').disabled=locked||$('admin-model-mode').value!=='fixed';$('admin-enable').disabled=locked||state.adminStale;$('admin-save').disabled=locked||state.adminStale;$('admin-wake').disabled=locked||!state.adminData?.enabled||state.adminDirty;$('admin-disable').disabled=locked||!state.adminData?.enabled;$('admin-reset').disabled=state.busy||!canAdmin()||Boolean(state.adminPending);$('admin-retry').disabled=state.busy||!canAdmin()||!state.adminPending?.uncertain;const globalLocked=state.busy||!canAdmin()||!state.adminData?.global_budget_policy||Boolean(state.adminPending);$('admin-global-calls').disabled=globalLocked;$('admin-global-save').disabled=globalLocked||state.adminDirty;}
async function loadAdminState(force=false){return loadAdminCore(force);}
function scheduleAdminPoll(){clearTimeout(state.adminTimer);state.adminTimer=null;if(!canAdmin()||state.view!=='admin-control'||document.hidden||(state.adminPollFailures||0)>=3)return;const delay=Math.min(60000,5000*2**(state.adminPollFailures||0));state.adminTimer=setTimeout(async()=>{if(state.busy||state.adminPollBusy){scheduleAdminPoll();return;}state.adminPollBusy=true;try{await loadAdminState();}finally{state.adminPollBusy=false;scheduleAdminPoll();}},delay);}
function adminExpected(data){return {request_id:newRequestId(),expected_policy_version:data.policy.policy_version,expected_project_budget_version:data.project_budget_policy.version,expected_settings_version:data.settings_version,expected_session_epoch:data.session_epoch,expected_governance_epoch:data.governance_epoch};}
function adminConfiguration(action){const existing=state.adminData;const base=action==='disable'?existing:state.adminFormBase;if(!base)throw new Error(t('adminNoData'));if(!projectUsage(base)||!projectBudget(base))throw new Error(t('adminUsageUnavailable'));const mode=action==='disable'?base.policy.model_mode:$('admin-model-mode').value;const model=mode==='fixed'?(action==='disable'?base.policy.model:$('admin-model').value.trim()):'';if(mode==='fixed'&&!/^[A-Za-z0-9][A-Za-z0-9._:/-]{0,199}$/.test(model))throw new Error(t('adminInvalidModel'));const limits={};for(const [id,key,title,min,max]of ADMIN_LIMITS){const raw=action==='disable'?String(base.project_budget_policy.values[key]):$(id).value;const value=Number(raw);if(!/^\d+$/.test(raw)||!Number.isSafeInteger(value)||value<min||value>max)throw new Error(t('adminInvalidLimit',{field:t(title),min,max}));limits[key]=value;}return {...adminExpected(base),enabled:action==='enable'?true:action==='disable'?false:Boolean(base.enabled),model_mode:mode,model,project_limits:limits,summary_enabled:action==='disable'?Boolean(base.work_summary?.enabled):$('admin-summary-enabled').checked,auto_publish:action==='disable'?Boolean(base.publication_policy?.enabled):$('admin-auto-publish').checked,publication_mode:action==='disable'?base.publication_policy?.mode||'verified_operation_solutions':$('admin-publication-mode').value,start:action==='enable'};}
function adminGlobalConfiguration(){const base=state.adminData,policy=base?.global_budget_policy;if(!policy||state.adminDirty)throw new Error(t('adminSaveBeforeWake'));const raw=$('admin-global-calls').value,value=Number(raw);if(!/^\d+$/.test(raw)||!Number.isSafeInteger(value)||value<0||value>100000)throw new Error(t('adminInvalidLimit',{field:t('adminGlobalDaily'),min:0,max:100000}));const expected=adminExpected(base);delete expected.expected_project_budget_version;return {...expected,expected_budget_version:adminGlobalDraft?.version??policy.version,enabled:Boolean(base.enabled),model_mode:base.policy.model_mode,model:base.policy.model_mode==='fixed'?base.policy.model:'',limits:{max_calls_per_day:value},start:false};}
async function applyAdminResponse(data){if(!data.settings||!state.adminPending||data.request_id!==state.adminPending.payload.request_id)throw new Error(t('adminReceiptMismatch'));if(state.adminPending.payload.limits)adminGlobalDraft=null;state.adminResult=data;state.adminPending=null;adminCoreSerial++;adminCoreInFlight=null;adoptAdminState(data.settings);if(!['candidate_reference','response_recheck','history_response_recheck'].includes(data.action))hydrateAdminForm(data.settings);renderAdminState();scheduleAdminPoll();void loadAdminDetails(true);void loadAdminHistory(true);}
async function lookupAdminReceipt(){const request=state.adminPending;if(!request)return null;const data=await api('admin-control/receipt',{request_id:request.payload.request_id});if(!data.found)return null;if(data.response?.request_id!==request.payload.request_id)throw new Error(t('adminReceiptMismatch'));return data.response;}
async function sendAdminRequest(path,payload){if(!canAdmin())throw new Error(t('adminNeedCapability'));if(state.adminPending)return retryAdminRequest();state.adminPending={path,payload,uncertain:false};renderAdminState();try{const response=await api(path,{},payload);await applyAdminResponse(response);}catch(e){if(!state.adminPending)return;state.adminPending.uncertain=!e.status||e.status>=500;if(!state.adminPending.uncertain){state.adminPending=null;renderAdminState();throw e;}try{const receipt=await lookupAdminReceipt();if(receipt){await applyAdminResponse(receipt);return;}}catch(_error){/* Keep the original immutable request until an explicit retry. */}renderAdminState();throw withErrorNotice(e,'adminUnknown');}}
async function retryAdminRequest(){if(!canAdmin()||!state.adminPending)return;const request=state.adminPending;let receipt;try{receipt=await lookupAdminReceipt();}catch(e){throw withErrorNotice(e,'adminUnknown');}if(receipt)return applyAdminResponse(receipt);try{const response=await api(request.path,{},request.payload);await applyAdminResponse(response);}catch(e){if(state.adminPending){state.adminPending.uncertain=true;renderAdminState();}throw e;}}
function adminEdited(e){if(e&&e.target&&e.target.id==='admin-frequency-preset'){const chosen=$('admin-frequency-preset').value;const preset=(state.adminData?.presets||ADMIN_PRESETS)[chosen];if(preset){for(const [id,key]of ADMIN_LIMITS)$(id).value=String(preset[key]);}else if($('admin-advanced-limits')){$('admin-advanced-limits').open=true;}}syncAdminPresetUI();state.adminDirty=true;state.adminResult=null;renderAdminState();}
for(const id of ADMIN_FIELDS){$(id).addEventListener('input',adminEdited);$(id).addEventListener('change',adminEdited);}
$('admin-follow-source').addEventListener('click',()=>{
 if($('admin-follow-source').hidden||$('admin-follow-source').disabled)return;
 $('admin-model-mode').value='current';adminEdited();$('admin-model-mode').focus();
});
$('admin-observed-models').addEventListener('change',()=>{if($('admin-observed-models').value){$('admin-model-mode').value='fixed';$('admin-model').value=$('admin-observed-models').value;adminEdited();}});
$('admin-global-calls').addEventListener('input',()=>{if(!adminGlobalDraft)adminGlobalDraft={version:state.adminData?.global_budget_policy?.version};});$('admin-global-save').addEventListener('click',()=>run(()=>{const payload=adminGlobalConfiguration();if(!window.confirm(t('adminGlobalConfirm',{limit:payload.limits.max_calls_per_day})))return;return sendAdminRequest('admin-control/configure',payload);}));
$('admin-enable').addEventListener('click',()=>run(()=>saveAdminConfiguration('enable')));$('admin-save').addEventListener('click',()=>run(()=>saveAdminConfiguration('save')));$('admin-disable').addEventListener('click',()=>run(()=>saveAdminConfiguration('disable')));$('admin-wake').addEventListener('click',()=>run(()=>{if(state.adminDirty)throw new Error(t('adminSaveBeforeWake'));return sendAdminRequest('admin-control/wake',adminExpected(state.adminData));}));$('admin-reset').addEventListener('click',()=>run(()=>{adminGlobalDraft=null;return loadAdminState(true);}));$('admin-retry').addEventListener('click',()=>run(retryAdminRequest));$('admin-read-retry').addEventListener('click',()=>run(async()=>{state.adminPollFailures=0;await loadAdminState(true);}));document.addEventListener('visibilitychange',scheduleAdminPoll);
async function connect(){state.token=$('token').value.trim()||state.token;state.reviewToken=$('review-token').value.trim()||state.reviewToken;state.adminToken=$('admin-token').value.trim()||state.adminToken;if(!state.token)throw new Error(t('noAccessCode'));state.session=await api('session');if(!state.languageChosen&&['en','zh-CN'].includes(state.session.language))state.language=state.session.language;staticLanguage();renderMode();await loadStats();$('token').value='';$('review-token').value='';$('admin-token').value='';$('login').hidden=true;$('application').hidden=false;await loadList();}
function disconnect(){resetHealth();cancelBrowserReads();resetAdminReads();adminHistoryPage=null;adminHistoryError="";adminHistoryOffset=0;adminHistoryUpdated=0;adminHistoryReadOffset=null;adminHistoryInFlight=null;adminHistorySerial++;browserErrors.poll=null;resetReadingDialogs();$('view-receipt').hidden=true;workloadGroup='';historyReviewDrafts.clear();adminGlobalDraft=null;state.epoch++;clearTimeout(state.adminTimer);state.adminTimer=null;state.adminToken='';state.adminData=null;state.adminFormBase=null;state.adminDirty=false;state.adminStale=false;state.adminPending=null;state.adminResult=null;$('admin-token').value='';for(const id of ['admin-model','admin-daily-calls','admin-batch-calls','admin-batch-seconds','admin-run-seconds'])$(id).value='';$('admin-observed-models').replaceChildren();for(const id of ['admin-scope','admin-first-binding','admin-model-comparison-text','admin-model-help','admin-edit-note','admin-state','admin-poll-error'])$(id).textContent='';$('admin-control-panel').hidden=true;$('browser-list-panel').hidden=false;state.token='';state.reviewToken='';state.session=null;state.selected.clear();state.detail=null;state.detailData=null;state.plan=null;state.planRequest=null;state.receipt=null;state.statsData=null;state.listData=null;state.history={};state.pages={};state.uncertain=false;$('token').value='';$('review-token').value='';$('application').hidden=true;$('login').hidden=false;$('detail').hidden=true;$('receipt').hidden=true;$('unresolved').hidden=true;for(const id of ['list','stats','workload-counts','workload-bound','sources','revisions','actions','source-events','evidence-items','plan-items','receipt-items','admin-status-cards','admin-readiness','admin-result','admin-queue-details','admin-usage-details'])$(id).replaceChildren();for(const id of ['project','project-context','view-heading','view-description','detail-title','detail-meta','detail-text','field-label','page-label','plan-reason','plan-meta','receipt-summary'])$(id).textContent='';setError('');planError('');renderMode();controls();}
__WORKLOAD_JAVASCRIPT__
__READER_JAVASCRIPT__
$('connect').addEventListener('click',()=>run(connect));for(const id of ['token','review-token','admin-token'])$(id).addEventListener('keydown',e=>{if(e.key==='Enter')run(connect);});$('disconnect').addEventListener('click',disconnect);
$('language').addEventListener('change',()=>{state.language=$('language').value;state.languageChosen=true;staticLanguage();renderMode();renderStats();renderHealth();renderList();renderDetail();for(const kind of Object.keys(state.history))renderHistory(kind);renderPlan();renderReceipt();renderAdminState();controls();});
$('clear-filters').addEventListener('click',()=>run(async()=>{$('query').value='';$('category').value='';$('state').value='active';state.offset=0;await loadList();}));
$('refresh').addEventListener('click',()=>run(async()=>{await loadStats();await loadList();if($('knowledge-health').open)await loadHealth(healthView.offset);if(state.detail){await loadField();if(state.detail.kind==='knowledge')for(const kind of ['revisions','actions','events'])await loadHistory(kind);}}));$('search').addEventListener('click',()=>run(async()=>{state.offset=0;await loadList();}));$('query').addEventListener('keydown',e=>{if(e.key==='Enter')$('search').click();});$('candidate-status').addEventListener('change',()=>run(async()=>{state.offset=0;await loadList();}));$('previous').addEventListener('click',()=>run(async()=>{state.offset=Math.max(0,state.offset-20);await loadList();}));$('next').addEventListener('click',()=>run(async()=>{if(state.next!==null){state.offset=state.next;await loadList();}}));
for(const b of document.querySelectorAll('[data-view]'))b.addEventListener('click',()=>run(async()=>{changeBrowserView(b.dataset.view);state.offset=0;for(const x of document.querySelectorAll('[data-view]')){x.classList.toggle('selected',x===b);x.setAttribute('aria-current',x===b?'page':'false');}await loadList();}));
$('clear-selection').addEventListener('click',()=>{state.selected.clear();renderList();controls();});$('select-page').addEventListener('change',()=>{const checked=$('select-page').checked;for(const item of (state.listData?.items||[]).filter(actionable)){const id=candidateId(item);if(checked){if(!state.selected.has(id)&&state.selected.size>=MAX_SELECTION){setError(t('selectionLimit',{max:MAX_SELECTION}));break;}state.selected.set(id,{title:item.title});}else state.selected.delete(id);}renderList();controls();});
for(const b of document.querySelectorAll('[data-review]'))b.addEventListener('click',()=>run(()=>prepare(Array.from(state.selected.keys()),b.dataset.review,b)));for(const b of document.querySelectorAll('[data-single-review]'))b.addEventListener('click',()=>run(()=>prepare([state.detail.id],b.dataset.singleReview,b)));
for(const b of document.querySelectorAll('[data-section]'))b.addEventListener('click',()=>run(async()=>{state.section=b.dataset.section;state.fieldOffset=0;await loadField();}));$('field-previous').addEventListener('click',()=>run(async()=>{state.fieldOffset=Math.max(0,state.fieldOffset-8000);await loadField();}));$('field-next').addEventListener('click',()=>run(async()=>{if(state.fieldNext!==null){state.fieldOffset=state.fieldNext;await loadField();}}));$('evidence-previous').addEventListener('click',()=>run(async()=>{state.evidenceOffset=Math.max(0,state.evidenceOffset-10);await loadField();}));$('evidence-next').addEventListener('click',()=>run(async()=>{if(state.evidenceNext!==null){state.evidenceOffset=state.evidenceNext;await loadField();}}));$('close-detail').addEventListener('click',closeDetail);for(const kind of ['revisions','actions','events'])$('more-'+kind).addEventListener('click',()=>run(()=>loadHistory(kind,true)));
function closePlan(){if(state.busy)return;closeReadingDialog('review-dialog');if(!state.uncertain){state.plan=null;state.planRequest=null;planError('');}}
$('close-plan').addEventListener('click',closePlan);$('cancel-plan').addEventListener('click',closePlan);$('review-dialog').addEventListener('cancel',e=>{if(state.busy)e.preventDefault();else closePlan();});$('confirm-plan').addEventListener('click',()=>run(commit));$('resume-plan').addEventListener('click',()=>{if(state.plan){renderPlan();openReadingDialog('review-dialog');controls();}});$('close-receipt').addEventListener('click',closeReceipt);
__PHASE_JAVASCRIPT__
// Clear the fragment before the first request. Neither access code is persisted.
{const fragment=new URLSearchParams(location.hash.slice(1));state.token=fragment.get('token')||'';state.reviewToken=fragment.get('review_token')||'';state.adminToken=fragment.get('admin_token')||'';if(location.hash)history.replaceState(null,'',location.pathname+location.search);}staticLanguage();renderMode();renderSelection();controls();if(state.token)run(connect);
"""


CSS += READER_CSS + BROWSER_THEME_CSS
JAVASCRIPT = JAVASCRIPT.replace("__PHASE_JAVASCRIPT__", PHASE_JAVASCRIPT + REFERENCE_JAVASCRIPT)
HTML = HTML.replace("__PHASE_HTML__", PHASE_HTML)
HTML = HTML.replace("__REFERENCE_HTML__", REFERENCE_HTML)
HTML = HTML.replace("__ADMIN_FLOW_HTML__", FLOW_HTML).replace("__WORKLOAD_HTML__", WORKLOAD_HTML)
JAVASCRIPT = JAVASCRIPT.replace("__WORKLOAD_JAVASCRIPT__", WORKLOAD_JAVASCRIPT).replace("__READER_JAVASCRIPT__", READER_JAVASCRIPT)
JAVASCRIPT = JAVASCRIPT.replace("const $=id=>document.getElementById(id);", ERROR_JAVASCRIPT + FLOW_JAVASCRIPT + LOADING_JAVASCRIPT + "\nconst $=id=>document.getElementById(id);")
