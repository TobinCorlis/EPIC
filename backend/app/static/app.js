let token = localStorage.getItem('epic_token');
let currentDebate = null;
let currentUser = null;
let currentLibraryEntry = null;
let socket = null;
const $ = id => document.getElementById(id);

const ANSWERS = {yes: 'Yes', no: 'No', gap: 'Gap'};
const STATUSES = {verified: 'Verified', supported: 'Supported', disputed: 'Disputed', unresolved: 'Unresolved', stale: 'Stale'};
const RULINGS = {allowed: 'Allowed', disallowed: 'Disallowed', unverified: 'Unverified'};
const RULED_BY = {ai: 'the referee', moderator: 'the moderator'};
const CANON_STATUS = {primary_canon: 'Primary canon', secondary: 'Secondary', non_canon: 'Non-canon'};
const IMPLEMENTATION = {not_implemented: 'search was not run', 'deterministic-lore': 'deterministic lore referee'};
const RESEARCH_STATUS = {queued: 'Waiting to search', running: 'Searching public records', waiting: 'Waiting for the research assistant', completed: 'Search finished', failed: 'Search failed', cancelled: 'Search cancelled', not_implemented: 'Search was not run'};
function readableDate(value) {
  if (!value) return '';
  const raw = String(value);
  const stamped = /Z$|[+-]\d\d:\d\d$/.test(raw) ? raw : raw.replace(' ', 'T') + 'Z';
  const parsed = new Date(stamped);
  if (Number.isNaN(parsed.getTime())) return raw;
  return parsed.toLocaleString(undefined, {timeZoneName: 'short'});
}
const PARTICIPANT_ROLES = {debater: 'Debater', moderator: 'Moderator', observer: 'Observer'};
const PARTICIPANT_SIDES = {affirmative: 'Affirmative', negative: 'Negative', neutral: 'Neutral'};
const TURN_STATUSES = {completed: 'Completed', pending: 'Pending', rejected: 'Rejected', flagged: 'Flagged for review'};
const REVIEW_STATUSES = {pending: 'Waiting for a moderator', approved: 'Approved', rejected: 'Rejected'};

async function api(path, opts = {}) {
  opts.headers = {...(opts.headers || {}), 'Content-Type': 'application/json'};
  if (token) opts.headers.Authorization = 'Bearer ' + token;
  const response = await fetch(path, opts);
  if (!response.ok) {
    let data = {};
    try { data = await response.json(); } catch { /* keep the fallback message */ }
    const detail = data.detail;
    throw new Error(typeof detail === 'string' ? detail : (detail?.message || JSON.stringify(detail) || 'Request failed'));
  }
  if (response.status === 204) return null;
  return response.json();
}

function msg(id, text, ok = false) {
  $(id).textContent = text;
  $(id).className = 'notice ' + (ok ? 'ok' : 'error');
}

function esc(value) {
  return String(value ?? '').replace(/[&<>"']/g, character => ({'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#039;'}[character]));
}

function blank(value) {
  const text = value == null ? '' : String(value).trim();
  return text || 'not recorded';
}

function scoreText(value) {
  return value == null || value === '' ? 'unknown' : String(value);
}

function formatFactor(value) {
  if (value == null || value === '') return 'unknown';
  return (Math.round(Number(value) * 100) / 100).toFixed(2);
}

function formatScore(value) {
  if (value == null || value === '') return 'Unknown – not yet rated';
  const rounded = (Math.round(Number(value) * 100) / 100).toFixed(2);
  const percent = Math.round(Number(value) * 100);
  return `${rounded} on a 0–1 scale (${percent}%)`;
}

function parseUtc(value) {
  if (!value) return null;
  let text = String(value).trim();
  if (/^\d{4}-\d{2}-\d{2}T/.test(text) && !/(?:Z|[+-]\d{2}:?\d{2})$/.test(text)) text += 'Z';
  const date = new Date(text);
  return Number.isNaN(date.getTime()) ? null : date;
}

function formatWhen(value) {
  if (!value) return '';
  const date = parseUtc(value);
  if (!date) return String(value);
  try {
    const formatted = date.toLocaleString(undefined, {year: 'numeric', month: 'short', day: 'numeric', hour: 'numeric', minute: '2-digit'});
    const zone = date.toLocaleTimeString(undefined, {timeZoneName: 'short'}).split(' ').pop();
    return zone && zone !== formatted ? `${formatted} ${zone}` : date.toUTCString();
  } catch {
    return date.toUTCString();
  }
}

function formatReviewedDate(value) {
  if (!value) return 'unknown';
  const date = parseUtc(value);
  if (!date) return String(value).slice(0, 10);
  return date.toLocaleDateString(undefined, {year: 'numeric', month: 'short', day: 'numeric'});
}

function libraryNoticeText(debate) {
  const notice = debate?.library_notice || 'A library entry is attached to this debate.';
  if (debate?.library_last_reviewed_at && /Last reviewed /.test(notice)) {
    return notice.replace(/Last reviewed \d{4}-\d{2}-\d{2}/, `Last reviewed ${formatReviewedDate(debate.library_last_reviewed_at)}`);
  }
  return notice;
}

function written(map, value) {
  return map[value] || (value ? value.charAt(0).toUpperCase() + value.slice(1) : 'Not recorded');
}

const REVIEW_REASONS = {
  no_record: 'The cited source has no findable record.',
  quote_not_found: 'The quoted text was not found in the accessible source text.',
  text_not_accessible: 'The source text could not be read.',
  low_confidence: 'A title search was too weak to confirm the source.',
  check_failed: 'An automated check failed.',
  metadata_mismatch: 'The entered title, authors, year, or journal does not match the record.',
  retraction: 'A retraction is recorded for a cited source.',
  refuted: 'Stronger recorded evidence contradicts the claim.',
  scope_flag: 'A scope or wording comparison needs review.',
  moderation: 'A moderation rule flagged this claim.',
};

function reviewBadge(claim) {
  if (!claim.needs_review) return '<span class="badge good">No review flag</span>';
  const reasons = (claim.needs_review_reasons || []).map(code => REVIEW_REASONS[code] || code);
  const text = reasons.length ? reasons.join(' ') : 'Flagged for review.';
  return `<span class="badge warn">Flagged for review. ${esc(text)}</span>`;
}

function tierPhrase(item) {
  if (item.tier_basis === 'automated check') {
    return `tier ${esc(item.effective_tier)} (declared rank ${esc(item.tier_rank)} of 8, from an automated check)`;
  }
  if (item.tier_basis === 'reviewed') {
    return `tier ${esc(item.effective_tier)} (reviewed rank ${esc(item.tier_rank)} of 8)`;
  }
  return `tier unknown (unreviewed declared type ${esc(item.declared_source_type || 'unknown')})`;
}

function tierChip(summary) {
  if (!summary) return '';
  if (summary.strongest_tier_basis === 'automated check') {
    return `Strongest tier ${esc(summary.strongest_effective_tier)} (declared rank ${esc(summary.strongest_tier_rank)} of 8, from an automated check)`;
  }
  if (summary.strongest_tier_basis === 'reviewed') {
    return `Strongest tier ${esc(summary.strongest_effective_tier)} (reviewed rank ${esc(summary.strongest_tier_rank)} of 8)`;
  }
  return `Strongest tier unknown (unreviewed)`;
}

function confidenceBlock(confidence) {
  if (!confidence) return '<p><b>Confidence:</b> Unknown – not yet rated</p>';
  if (confidence.not_factually_answerable) {
    return `<p><b>Not factually answerable.</b> This question has no factual answer. ${esc(confidence.answerability_reason || '')}</p>`;
  }
  const label = confidence.label || (confidence.confidence_score == null ? 'Unknown – not yet rated' : 'Weakly supported');
  const scoreBeside = confidence.confidence_score == null ? '' : ` (${formatFactor(confidence.confidence_score)})`;
  const factors = (confidence.factors || []).map(factor =>
    `<li><b>${esc(factor.name)}</b>: ${esc(formatFactor(factor.value))}. ${esc(factor.detail || '')}</li>`
  ).join('');
  const automated = confidence.automated_source_check
    ? `<p>Automated source check: ${esc(confidence.automated_source_check)}. ${esc(confidence.automated_source_check_detail || 'No automated source check has been recorded.')}</p>`
    : '';
  const missing = confidence.cited_source_note ? `<p>${esc(confidence.cited_source_note)}</p>` : '';
  const contradictions = (confidence.contradicting_sources || []).length
    ? `<p><b>Contradicting sources:</b> ${(confidence.contradicting_sources || []).map(source => esc(source.title || ('Source #' + source.id))).join(', ')}</p>`
    : '';
  const attribution = confidence.attribution_note ? `<p><b>Attribution:</b> ${esc(confidence.attribution_note)}</p>` : '';
  return `<div class="confidence"><p><b>Confidence:</b> ${esc(formatScore(confidence.confidence_score))}. <b>${esc(label)}${scoreBeside}</b></p>${attribution}${missing}${contradictions}${factors ? `<ul>${factors}</ul>` : ''}${automated}</div>`;
}

function confidenceList(value) {
  if (!value) return confidenceBlock(null);
  if (Array.isArray(value)) {
    if (!value.length) return confidenceBlock(null);
    return value.map((item, index) => `<div><p><b>Recorded breakdown ${index + 1}</b></p>${confidenceBlock(item)}</div>`).join('');
  }
  return confidenceBlock(value);
}

function historyBlock(notes) {
  const rows = notes || [];
  if (!rows.length) return '<div class="history"><p><b>Status history:</b> none recorded</p></div>';
  return `<div class="history"><p><b>Status history</b></p><ul>${rows.map(note => `<li>${esc(note.note)}</li>`).join('')}</ul></div>`;
}

function flagBlock(flags, check) {
  const rows = flags || [];
  const items = rows.length
    ? rows.map(flag => `<li><b>${esc(flag.kind)} / ${esc(flag.dimension)}:</b> ${esc(flag.note)} Entered evidence scope: ${esc(flag.source_text)}. Claim: ${esc(flag.claim_text)}.</li>`).join('')
    : '<li>No scope, overgeneralization, or outlier flag.</li>';
  return `<div class="scope-flags"><p><b>Scope review</b></p><ul>${items}</ul>${check ? `<p>${esc(check)}</p>` : ''}</div>`;
}

function scopeLine(item) {
  return `Population ${esc(blank(item.scope_population))}; timeframe ${esc(blank(item.scope_timeframe))}; geography ${esc(blank(item.scope_geography))}; metric ${esc(blank(item.scope_metric))}; study type ${esc(blank(item.scope_study_type))}; sample size ${esc(blank(item.scope_sample_size))}.`;
}

function reevaluationForm(kind, id) {
  return `<form class="reeval" data-reeval-kind="${esc(kind)}" data-reeval-id="${esc(id)}">
    <h3>Request re-evaluation</h3>
    <textarea name="reason" placeholder="Reason for re-evaluation" required></textarea>
    <textarea name="evidence_note" placeholder="Optional evidence note"></textarea>
    <input name="new_source_id" inputmode="numeric" placeholder="Optional new source id">
    <button type="submit">Request re-evaluation</button>
    <p class="reeval-msg notice"></p>
  </form>`;
}

function decisionForms(requests) {
  if (!currentUser || !['moderator', 'administrator'].includes(currentUser.role)) return '';
  return (requests || []).filter(request => request.status === 'open').map(request => `<form class="decision" data-request-id="${request.id}">
    <h3>Decide request #${request.id}</h3>
    <p>${esc(request.reason)}</p>
    <label>Outcome<select name="outcome"><option value="upheld">Upheld</option><option value="revised">Revised</option><option value="overturned">Overturned</option></select></label>
    <textarea name="note" placeholder="Why this outcome" required></textarea>
    <div class="revise-fields" hidden>
      <p>A revised outcome needs a new answer. The previous version is kept.</p>
      <select name="direct_answer"><option value="yes">Yes</option><option value="no">No</option><option value="gap">Gap</option></select>
      <select name="status"><option value="supported">Supported</option><option value="disputed">Disputed</option><option value="unresolved">Unresolved</option><option value="verified">Verified</option></select>
      <textarea name="facts" placeholder="Facts"></textarea>
      <textarea name="interpretation" placeholder="Interpretation"></textarea>
      <textarea name="uncertainty" placeholder="Uncertainty (optional)"></textarea>
    </div>
    <button type="submit">Record decision</button>
    <p class="decision-msg notice"></p>
  </form>`).join('');
}

function requestList(requests) {
  return (requests || []).map(request => `<article class="item"><b>Request #${request.id} · ${esc(request.status === 'open' ? 're-evaluation pending' : request.status)}</b><p>Asked by ${esc(request.requested_by_display_name || 'an unnamed person')} on ${formatWhen(request.requested_at)}. ${esc(request.reason)}</p>${request.evidence_note ? `<p>Evidence note: ${esc(request.evidence_note)}</p>` : ''}${request.winning_reason ? `<p><b>Winning evidence:</b> source #${esc(request.winning_source_id)}. ${esc(request.winning_reason)}</p>` : ''}</article>`).join('');
}

function setAuth(on) {
  $('auth').hidden = on;
  $('app').hidden = !on;
  $('logout').hidden = !on;
  if (on) refresh();
}

async function register() {
  try {
    const created = await api('/auth/register', {method: 'POST', body: JSON.stringify({email: $('email').value, display_name: $('name').value, password: $('password').value})});
    token = created.access_token;
    localStorage.setItem('epic_token', token);
    setAuth(true);
  } catch (error) {
    msg('authMsg', error.message);
  }
}

async function login() {
  try {
    const created = await api('/auth/login', {method: 'POST', body: JSON.stringify({email: $('email').value, password: $('password').value})});
    token = created.access_token;
    localStorage.setItem('epic_token', token);
    setAuth(true);
  } catch (error) {
    msg('authMsg', error.message);
  }
}

$('logout').onclick = async () => {
  try { if (token) await api('/auth/logout', {method: 'POST'}); } catch { /* local logout still proceeds */ }
  localStorage.removeItem('epic_token');
  token = null;
  currentUser = null;
  closeWorkspace();
  setAuth(false);
};

async function createDebate() {
  try {
    const debate = await api('/debates', {method: 'POST', body: JSON.stringify({
      title: $('debateTitle').value,
      fixed_question: $('question').value,
      description: $('description').value || null,
      answerability: $('debateAnswerability').value,
      answerability_reason: $('debateAnswerabilityReason').value || null,
      question_population: $('questionPopulation').value || null,
      question_timeframe: $('questionTimeframe').value || null,
      question_geography: $('questionGeography').value || null,
      question_metric: $('questionMetric').value || null,
    })});
    ['debateTitle', 'question', 'description', 'questionPopulation', 'questionTimeframe', 'questionGeography', 'questionMetric'].forEach(id => { $(id).value = ''; });
    msg('createMsg', 'Debate created.', true);
    await refresh();
    openWorkspace(debate);
  } catch (error) {
    msg('createMsg', error.message);
  }
}

async function startResearch() {
  try {
    await api('/knowledge/jobs/auto', {method: 'POST', body: JSON.stringify({query: $('researchQuery').value, dossier_id: null})});
    $('researchQuery').value = '';
    setTimeout(refresh, 400);
  } catch (error) {
    alert(error.message);
  }
}

function researchStatusLabel(job) {
  if (!job) return 'No search has been queued';
  return job.status_label || RESEARCH_STATUS[job.status] || job.current_step || 'Search status unknown';
}

function renderFinding(finding) {
  const link = finding.url ? `<a href="${esc(finding.url)}" target="_blank" rel="noopener">${esc(finding.title)}</a>` : esc(finding.title);
  const said = finding.excerpt || 'No passage that addresses this point was available.';
  const point = finding.point ? `<p><b>Point:</b> ${esc(finding.point)}</p>` : '';
  return `<article class="evidence-link"><b>${link}</b><p>${esc(finding.source_kind)} · ${esc(finding.catalog)}</p>${point}<p><b>What the source says:</b> ${esc(said)}</p><p>${esc(finding.stance_label)}</p><p>Searched with: ${esc(finding.query)}</p><p>Retrieved ${esc(readableDate(finding.retrieved_at))}${finding.url ? ` · <a href="${esc(finding.url)}" target="_blank" rel="noopener">${esc(finding.url)}</a>` : ''}</p>${finding.scope_note ? `<p>${esc(finding.scope_note)}</p>` : ''}<p>A search hit is not proof. This record is not marked Verified by the search.</p></article>`;
}

function renderResearchReport(report, heading) {
  if (!report) return '';
  const latest = report.latest;
  const searches = (latest?.searches || []).map(row => `<li>${esc(row.catalog)}: ${esc(row.status_label)}. Query: ${esc(row.query)}${row.error_message ? '. ' + esc(row.error_message) : ''}</li>`).join('');
  const findings = (latest?.findings || []).map(renderFinding).join('') || '<p class="muted">No relevant records were kept for this search.</p>';
  const summary = latest?.search_summary || 'No search summary is recorded yet.';
  const reused = report.reuse_note ? `<p>${esc(report.reuse_note)}${report.reused_at ? ` Researched ${esc(readableDate(report.reused_at))}.` : ''}</p>` : '';
  return `<article class="claim research-block"><h3>${esc(heading)}</h3><p><b>Research status:</b> ${esc(report.status_label || researchStatusLabel(latest))}</p>${reused}${report.skip_reason ? `<p>${esc(report.skip_reason)}</p>` : ''}${latest?.result_summary ? `<p>${esc(latest.result_summary)}</p>` : ''}<p><b>Sources searched:</b> ${esc(summary)}</p>${searches ? `<details><summary>Show each source search</summary><ul>${searches}</ul></details>` : ''}<div>${findings}</div></article>`;
}

async function createTopic() {
  try {
    const dossier = await api('/knowledge/dossiers', {method: 'POST', body: JSON.stringify({title: $('topicTitle').value, question: $('topicQuestion').value})});
    $('topicTitle').value = '';
    $('topicQuestion').value = '';
    msg('topicMsg', 'Topic created. EPIC is searching for evidence.', true);
    await refresh();
    await showTopicResearch(dossier.id);
  } catch (error) {
    msg('topicMsg', error.message);
  }
}

async function showTopicResearch(id) {
  const report = await api('/knowledge/dossiers/' + id + '/research');
  $('topics').insertAdjacentHTML('afterbegin', renderResearchReport(report, 'Topic research'));
}

async function showJobResearch(id) {
  const report = await api('/knowledge/jobs/' + id + '/research');
  const target = $('job-research-' + id);
  if (target) target.innerHTML = renderResearchReport({latest: report, status_label: report.status_label, skip_reason: null}, 'Evidence found for this search');
}

async function refresh() {
  try {
    const [dashboard, me] = await Promise.all([api('/dashboard/summary'), api('/auth/me')]);
    currentUser = me;
    $('welcome').textContent = 'Welcome, ' + dashboard.user.display_name;
    $('counts').innerHTML = Object.entries(dashboard.counts).map(([key, value]) => `<span class="pill">${value} ${esc(key.replaceAll('_', ' '))}</span>`).join('');
    $('onboarding').hidden = dashboard.debates.length > 0;
    $('debates').innerHTML = dashboard.debates.length
      ? dashboard.debates.map(debate => `<div class="item"><b>${esc(debate.title)}</b><div>${esc(debate.fixed_question)}</div><small class="muted">${esc(debate.status)}</small><div><button type="button" data-open-debate="${debate.id}">Open workspace</button></div></div>`).join('')
      : '<p class="muted">No debates yet. Create your first debate above.</p>';
    $('jobs').innerHTML = dashboard.jobs.length
      ? dashboard.jobs.map(job => `<div class="item"><b>${esc(job.query)}</b><div class="muted">${esc(job.current_step)} · ${esc(RESEARCH_STATUS[job.status] || job.status)}</div><div class="bar"><i style="width:${job.progress_percent}%"></i></div><div><button type="button" class="secondary" data-open-job="${job.id}">Show evidence found</button></div><div id="job-research-${job.id}"></div></div>`).join('')
      : '<p class="muted">No research jobs yet.</p>';
    refreshVerifiedClaims();
    loadFactcheckQueue();
    loadTopics();
  } catch {
    localStorage.removeItem('epic_token');
    token = null;
    setAuth(false);
  }
}

async function loadTopics() {
  try {
    const dossiers = await api('/knowledge/dossiers');
    if (!$('topics')) return;
    if (!dossiers.length) {
      $('topics').innerHTML = '<p class="muted">No topics yet.</p>';
      return;
    }
    const blocks = await Promise.all(dossiers.slice(0, 6).map(async dossier => {
      let report = null;
      try { report = await api('/knowledge/dossiers/' + dossier.id + '/research'); } catch { report = null; }
      return `<div class="item"><b>${esc(dossier.title)}</b><div>${esc(dossier.question)}</div>${renderResearchReport(report, 'Evidence for this topic')}</div>`;
    }));
    $('topics').innerHTML = blocks.join('');
  } catch {
    if ($('topics')) $('topics').innerHTML = '<p class="muted">Topics could not be loaded.</p>';
  }
}

async function refreshVerifiedClaims() {
  try {
    const dossiers = await api('/knowledge/dossiers');
    const cards = [];
    for (const dossier of dossiers) {
      const claims = await api(`/knowledge/dossiers/${dossier.id}/claims`);
      claims.filter(claim => claim.status === 'verified').forEach(claim => cards.push(claim));
    }
    $('verifiedClaims').innerHTML = cards.length
      ? cards.map(claim => `<article class="claim"><div class="row spread"><b>Knowledge claim #${claim.id}</b><span class="badge good">Verified</span></div><p>${esc(claim.body)}</p>${historyBlock(claim.status_history)}<p><b>Confidence:</b> ${esc(formatScore(claim.confidence_score))}</p>${claim.reevaluation_pending ? '<p>Re-evaluation pending. The request form stays closed until this request is decided.</p>' : reevaluationForm('knowledge', claim.id)}</article>`).join('')
      : '<p class="muted">No verified knowledge claims are recorded.</p>';
  } catch (error) {
    $('verifiedClaims').innerHTML = `<p class="error">${esc(error.message)}</p>`;
  }
}

function versionArticle(version, current) {
  return `<article class="item"><b>Version ${version.version_number}${current ? ' · current' : ''}</b><p>Answer: ${esc(written(ANSWERS, version.direct_answer))}</p><p>Status: ${esc(written(STATUSES, version.status))}</p><p>Outcome: ${esc(written({}, version.outcome))}</p><p><b>Facts:</b> ${esc(version.facts)}</p><p><b>Interpretation:</b> ${esc(version.interpretation)}</p><p><b>Uncertainty:</b> ${esc(blank(version.uncertainty))}</p><p>Last reviewed ${esc(formatReviewedDate(version.last_reviewed_at))}. ${esc(version.change_log)}</p>${version.winning_reason ? `<p><b>Winning evidence:</b> source #${esc(version.winning_source_id)}. ${esc(version.winning_reason)}</p>` : ''}${confidenceList(version.confidence)}</article>`;
}

function renderEntry(entry, back = 'results') {
  const current = entry.stale ? null : entry.current_version;
  const state = entry.reevaluation_pending ? 're-evaluation pending' : (entry.stale ? 'Stale. This is not the current answer.' : (entry.needs_review ? 'Needs review' : 'Current'));
  const sources = (entry.sources || []).map(source => `<li>Source #${source.id}: ${esc(source.title)}${source.url ? ` · ${esc(source.url)}` : ''}${source.document_reference ? ` · ${esc(source.document_reference)}` : ''}</li>`).join('') || '<li>No source is linked.</li>';
  const claims = (entry.supporting_claims || []).map(claim => `<li>Claim #${claim.id}: ${esc(claim.body)}</li>`).join('') || '<li>No supporting claim is linked.</li>';
  const checks = (entry.verifications || []).map(event => `<li>Verification #${event.id}: ${esc(event.result_status)} by ${esc(event.method)}${event.mistake_reason ? ` · invalidated: ${esc(event.mistake_reason)}` : ''}</li>`).join('') || '<li>No verification event is linked.</li>';
  const history = (entry.versions || []).filter(version => !current || version.id !== current.id);
  const pending = entry.reevaluation_pending || (entry.requests || []).some(request => request.status === 'open');
  const backButton = back === 'debate'
    ? '<p><button type="button" data-library-back="debate">Back to debate</button></p>'
    : '<p><button type="button" data-library-back="results">Back to results</button></p>';
  return `<article class="claim" id="library-entry-${entry.id}">
    ${backButton}
    <div class="row spread"><b>Library entry #${entry.id}</b><span class="badge ${entry.stale || entry.reevaluation_pending || entry.needs_review ? 'warn' : 'good'}">${esc(entry.status_label || state)}</span></div>
    <p>${esc(entry.question)}</p>
    <p>Scope: population ${esc(blank(entry.question_population))}; timeframe ${esc(blank(entry.question_timeframe))}; geography ${esc(blank(entry.question_geography))}; metric ${esc(blank(entry.question_metric))}.</p>
    <p><b>${esc(state)}</b>${entry.stale ? ' The stored answer is not being served as current.' : ''}</p>
    ${current ? `<h3>Current answer</h3>${versionArticle(current, true)}` : '<p><b>Current answer:</b> none. A stale entry is not served as the current answer.</p>'}
    <h3>Linked evidence and sources</h3><ul>${claims}${sources}${checks}</ul>
    <h3>Version history</h3>${current ? `<p>Version ${current.version_number} is the current answer above and is not repeated here.</p>` : ''}${history.map(version => versionArticle(version, false)).join('') || '<p>No earlier versions.</p>'}
    ${requestList(entry.requests)}
    ${pending ? '<p>Re-evaluation pending. The request form stays closed until this request is decided.</p>' : reevaluationForm('entry', entry.id)}
    ${decisionForms(entry.requests)}
  </article>`;
}

async function openLibrary(id) {
  const entry = await api('/library/entries/' + id);
  let research = '';
  try { research = renderResearchReport(await api('/library/entries/' + id + '/research'), 'Evidence researched for this answer'); } catch { research = ''; }
  $('libraryDetail').innerHTML = renderEntry(entry, 'results') + research;
  $('libraryDetail').scrollIntoView({behavior: 'smooth', block: 'start'});
}

async function openLibraryInWorkspace(id) {
  const entry = await api('/library/entries/' + id);
  let research = '';
  try { research = renderResearchReport(await api('/library/entries/' + id + '/research'), 'Evidence researched for this answer'); } catch { research = ''; }
  $('workspaceLibrary').hidden = false;
  $('workspaceLibrary').innerHTML = renderEntry(entry, 'debate') + research;
  $('workspaceLibrary').scrollIntoView({behavior: 'smooth', block: 'start'});
}

async function searchLibrary() {
  try {
    const rows = await api('/library/search?q=' + encodeURIComponent($('libraryQuery').value));
    $('libraryResults').innerHTML = rows.length ? rows.map(entry => {
      const current = entry.stale ? null : entry.current_version;
      const answer = current ? `Answer: ${esc(written(ANSWERS, current.direct_answer))}. Status: ${esc(written(STATUSES, current.status))}. Last reviewed ${esc(formatReviewedDate(current.last_reviewed_at))}.` : 'Not shown as the current answer.';
      return `<article class="item"><b>Entry #${entry.id}</b><div>${esc(entry.question)}</div><div>${answer}${entry.status_label ? ` · ${esc(entry.status_label)}` : ''}</div><button type="button" data-open-entry="${entry.id}">Open entry</button></article>`;
    }).join('') : '<p class="muted">No library entry matches.</p>';
  } catch (error) {
    $('libraryResults').innerHTML = `<p class="error">${esc(error.message)}</p>`;
  }
}

function showPanel(id) {
  for (const panel of document.querySelectorAll('#workspace .panel')) panel.hidden = panel.id !== id;
  for (const tab of document.querySelectorAll('#workspace .tab')) {
    const selected = tab.id === 'tab-' + id;
    tab.setAttribute('aria-selected', selected ? 'true' : 'false');
  }
  if (id === 'reviewPanel') { refreshReviews(); loadFactcheckQueue(); }
  if (id === 'roomPanel') refreshRoom();
}

async function openWorkspace(debate) {
  try { currentDebate = await api('/debates/' + debate.id); } catch { currentDebate = debate; }
  $('home').hidden = true;
  $('workspace').hidden = false;
  $('workspaceTitle').textContent = currentDebate.title;
  $('workspaceQuestion').textContent = currentDebate.fixed_question;
  showPanel('claimsPanel');
  await Promise.all([refreshClaims(), refreshRoom()]);
  connectRoom();
  $('workspace').scrollIntoView({behavior: 'smooth', block: 'start'});
  window.scrollTo({top: 0, behavior: 'smooth'});
}

function closeWorkspace() {
  currentDebate = null;
  if ($('home')) $('home').hidden = false;
  $('workspace').hidden = true;
  if (socket) { socket.close(); socket = null; }
  window.scrollTo({top: 0, behavior: 'smooth'});
}

async function renderLibraryAttachment() {
  const banner = $('libraryBanner');
  const answer = $('libraryAnswer');
  banner.hidden = true;
  answer.innerHTML = '';
  currentLibraryEntry = null;
  if (currentDebate && currentDebate.answerability === 'not_factually_answerable') {
    banner.hidden = false;
    banner.innerHTML = `<p><b>Not factually answerable.</b> This question has no factual answer. ${esc(currentDebate.answerability_reason || '')} It is not reused from the factual reference library.</p>`;
    return;
  }
  if (!currentDebate || !currentDebate.library_entry_id) {
    if (currentDebate && currentDebate.library_notice) {
      banner.hidden = false;
      banner.textContent = libraryNoticeText(currentDebate);
    }
    return;
  }
  const entry = await api('/library/entries/' + currentDebate.library_entry_id);
  currentLibraryEntry = entry;
  const stale = currentDebate.library_stale || entry.stale;
  banner.hidden = false;
  banner.innerHTML = `<p>${esc(libraryNoticeText(currentDebate))}${stale ? ' This answer is not current.' : ''}</p><p><a href="#library-entry-${entry.id}" data-open-entry="${entry.id}">Open library entry #${entry.id}</a></p>`;
  if (!stale && entry.current_version) {
    const version = entry.current_version;
    const sources = (entry.sources || []).map(source => `<li>${esc(source.title)} (#${source.id})</li>`).join('') || '<li>No source is linked.</li>';
    answer.innerHTML = `<article class="claim"><h3>Attached library answer</h3><p>Answer: ${esc(written(ANSWERS, version.direct_answer))}</p><p>Status: ${esc(written(STATUSES, version.status))}</p><p>Last reviewed ${esc(formatReviewedDate(version.last_reviewed_at))}.</p><p><b>Facts:</b> ${esc(version.facts)}</p><p><b>Interpretation:</b> ${esc(version.interpretation)}</p><p><b>Uncertainty:</b> ${esc(blank(version.uncertainty))}</p><p><b>Evidence and sources</b></p><ul>${sources}</ul>${confidenceList(version.confidence)}<p><a href="#library-entry-${entry.id}" data-open-entry="${entry.id}">Open library entry #${entry.id}</a></p></article>`;
  }
}

async function addClaim() {
  if (!currentDebate) return;
  try {
    const claim = await api(`/debates/${currentDebate.id}/claims`, {method: 'POST', body: JSON.stringify({
      body: $('claimBody').value,
      claim_type: $('claimType').value,
      claim_role: $('claimRole').value,
      uncertainty: $('claimUncertainty').value || null,
      scope_population: $('claimPopulation').value || null,
      scope_timeframe: $('claimTimeframe').value || null,
      scope_geography: $('claimGeography').value || null,
      scope_metric: $('claimMetric').value || null,
      answerability: $('claimAnswerability').value,
      answerability_reason: $('claimAnswerabilityReason').value || null,
    })});
    ['claimBody', 'claimUncertainty', 'claimPopulation', 'claimTimeframe', 'claimGeography', 'claimMetric'].forEach(id => { $(id).value = ''; });
    msg('claimMsg', (claim.needs_review ? 'Claim added and flagged for review.' : 'Claim added.') + (claim.library_notice ? ' ' + claim.library_notice : ''), !claim.needs_review);
    await refreshClaims();
  } catch (error) {
    msg('claimMsg', error.message);
  }
}

async function refreshClaims() {
  if (!currentDebate) return;
  try {
    const [claims, nodes] = await Promise.all([
      api(`/debates/${currentDebate.id}/claims`),
      api(`/debates/${currentDebate.id}/arguments`),
    ]);
    await renderLibraryAttachment();
    try {
      const debateResearch = await api(`/debates/${currentDebate.id}/research`);
      const claimBlocks = (debateResearch.claims || []).map(report => renderResearchReport(report, 'Evidence researched for this claim')).join('');
      $('debateResearch').innerHTML = renderResearchReport(debateResearch.debate, 'Evidence researched for this question') + claimBlocks;
    } catch {
      $('debateResearch').innerHTML = '';
    }
    const libraryClaims = currentLibraryEntry?.supporting_claims || [];
    const linkedIds = new Set(libraryClaims.map(claim => claim.id));
    const verified = new Set(nodes.filter(node => node.verification_status === 'verified' && node.claim_id).map(node => node.claim_id));
    $('evidenceClaim').innerHTML = claims.length ? claims.map(claim => `<option value="${claim.id}">#${claim.id} ${esc(claim.body).slice(0, 90)}</option>`).join('') : '<option value="">Add a claim first</option>';
    const cards = await Promise.all(claims.map(async claim => {
      let summary = null;
      try { summary = await api(`/claims/${claim.id}/evidence-summary`); } catch { summary = null; }
      let checks = [];
      try { checks = await api(`/claims/${claim.id}/checks`); } catch { checks = []; }
      let claimResearch = '';
      try { claimResearch = renderResearchReport(await api(`/claims/${claim.id}/research`), 'Evidence researched for this claim'); } catch { claimResearch = ''; }
      const links = (summary?.items || []).map(item => {
        const flags = (summary.scope_flags || []).filter(flag => flag.claim_evidence_id === item.claim_evidence_id);
        return `<article class="evidence-link"><b>Evidence link #${item.claim_evidence_id} · ${esc(item.stance)}</b><p>${esc(item.source_title || 'Source not recorded')} · ${tierPhrase(item)}</p><p>${esc(item.claim_supported)}</p><p>${scopeLine(item)}</p>${flags.length ? flagBlock(flags, '') : ''}</article>`;
      }).join('');
      const roleLabel = claim.claim_role === 'attribution' ? 'Attribution claim' : 'Substantive claim';
      return `<article class="claim"><div class="row spread"><b>Claim #${claim.id} · ${esc(claim.claim_type)} · ${esc(roleLabel)}</b>${reviewBadge(claim)}</div><p>${esc(claim.body)}</p><p>Scope: population ${esc(blank(claim.scope_population))}; timeframe ${esc(blank(claim.scope_timeframe))}; geography ${esc(blank(claim.scope_geography))}; metric ${esc(blank(claim.scope_metric))}.</p>${claim.uncertainty ? `<p><b>Uncertainty:</b> ${esc(claim.uncertainty)}</p>` : ''}${(claim.corrections || []).map(item => `<p><b>Correction:</b> ${esc(item.original_body)} → ${esc(item.corrected_body)} (${esc(item.reason)})</p>`).join('')}${historyBlock(claim.status_notes)}<p>${esc(claim.moderation_note || 'No moderation note')}</p>${claim.library_notice ? `<p><b>Library:</b> ${esc(claim.library_notice)}</p>` : ''}${linkedIds.has(claim.id) ? `<p>Linked from library entry #${currentLibraryEntry.id}. Read-only in this record. <a href="#library-entry-${currentLibraryEntry.id}" data-open-entry="${currentLibraryEntry.id}">Open library entry #${currentLibraryEntry.id}</a></p>` : ''}${summary ? `<div class="metrics"><span>${summary.citation_count} citation(s)</span><span>${tierChip(summary)}</span><span>${summary.independent_source_count} independent source(s)</span><span>${summary.citation_requirement_met ? 'Citation requirement met' : 'Citation needed'}</span></div>${confidenceBlock(summary.confidence)}${links}${flagBlock(summary.scope_flags, summary.scope_check)}` : confidenceBlock(null)}${verificationPanel(checks, claim.id)}${claimResearch}${claim.reevaluation_pending ? '<p>Re-evaluation pending. The request form stays closed until this request is decided.</p>' : (verified.has(claim.id) ? reevaluationForm('claim', claim.id) : '')}</article>`;
    }));
    const present = new Set(claims.map(claim => claim.id));
    const extras = libraryClaims.filter(claim => !present.has(claim.id)).map(claim => `<article class="claim read-only"><b>Library claim #${claim.id}</b><p>${esc(claim.body)}</p><p>Read-only. Linked from library entry #${currentLibraryEntry.id}${currentLibraryEntry.stale ? '. Not the current answer.' : ''}.</p><p><a href="#library-entry-${currentLibraryEntry.id}" data-open-entry="${currentLibraryEntry.id}">Open library entry #${currentLibraryEntry.id}</a></p></article>`).join('');
    $('claims').innerHTML = (cards.length ? cards.join('') : '<p class="muted">No claims have been added.</p>') + extras;
    const fresh = [...claims.map(claim => ({body: claim.body, status: claim.library_point_status, notice: claim.library_notice})), ...nodes.map(node => ({body: node.body, status: node.library_point_status, notice: node.library_notice}))];
    const novel = fresh.filter(point => point.status === 'new point, not yet researched');
    $('newPoints').innerHTML = novel.length
      ? `<article class="claim"><h3>New points</h3><ul>${novel.map(point => `<li>${esc(point.body)}. EPIC is searching for evidence on this point.</li>`).join('')}</ul></article>`
      : '';
  } catch (error) {
    $('claims').innerHTML = `<p class="error">${esc(error.message)}</p>`;
  }
}

async function attachEvidence() {
  if (!currentDebate || !$('evidenceClaim').value) return;
  try {
    const scope = {
      scope_population: $('scopePopulation').value || null,
      scope_timeframe: $('scopeTimeframe').value || null,
      scope_geography: $('scopeGeography').value || null,
      scope_metric: $('scopeMetric').value || null,
      scope_study_type: $('scopeStudyType').value || null,
      scope_sample_size: $('scopeSampleSize').value ? Number($('scopeSampleSize').value) : null,
    };
    const source = await api('/sources', {method: 'POST', body: JSON.stringify({title: $('sourceTitle').value, url: $('sourceUrl').value || null, document_reference: $('documentReference').value || null, publisher: $('sourcePublisher').value || null, author: $('sourceAuthor').value || null, publication_date: null, source_type: $('sourceType').value, ...scope})});
    const citation = await api('/citations', {method: 'POST', body: JSON.stringify({source_id: source.id, locator: $('citationLocator').value || null, excerpt: $('citationExcerpt').value || null})});
    await api(`/claims/${$('evidenceClaim').value}/evidence`, {method: 'POST', body: JSON.stringify({citation_id: citation.id, stance: $('evidenceStance').value, relevance_score: 0.8, claim_supported: $('claimSupported').value, note: null, ...scope})});
    ['sourceTitle', 'sourceUrl', 'documentReference', 'sourcePublisher', 'sourceAuthor', 'citationLocator', 'citationExcerpt', 'claimSupported', 'scopePopulation', 'scopeTimeframe', 'scopeGeography', 'scopeMetric', 'scopeStudyType', 'scopeSampleSize'].forEach(id => { $(id).value = ''; });
    msg('evidenceMsg', `Evidence attached. Declared source type is ${source.source_type_reviewed ? 'reviewed' : 'unverified'}.`, true);
    await refreshClaims();
  } catch (error) {
    msg('evidenceMsg', error.message);
  }
}

async function refreshRoom() {
  if (!currentDebate) return;
  try {
    const [state, turns, participants] = await Promise.all([
      api(`/debates/${currentDebate.id}/room`),
      api(`/debates/${currentDebate.id}/turns`),
      api(`/debates/${currentDebate.id}/participants`),
    ]);
    const debaters = participants.filter(person => person.role === 'debater');
    $('turnState').textContent = state.current_participant_id
      ? `Current participant #${state.current_participant_id} · turn ${state.turn_sequence} · ${state.remaining_seconds ?? 0}s remaining`
      : 'Room waiting to be configured. Add a debater, then use Configure room.';
    $('participants').innerHTML = participants.length
      ? participants.map(person => `<div class="item">${esc(person.display_name)} · ${esc(written(PARTICIPANT_ROLES, person.role))} · ${esc(written(PARTICIPANT_SIDES, person.side))} · #${person.id}</div>`).join('')
      : '<p class="muted">No participants yet.</p>';
    $('firstDebater').innerHTML = '<option value="">First debater in the list</option>' + debaters.map(person => `<option value="${person.id}">#${person.id} ${esc(person.display_name)}</option>`).join('');
    $('turns').innerHTML = turns.length
      ? turns.map(turn => `<article class="turn"><b>Participant #${turn.participant_id}</b><small>${esc(written(TURN_STATUSES, turn.status))} · turn ${turn.sequence_number}</small><p>${esc(turn.body) || '<em>No statement</em>'}</p></article>`).join('')
      : '<p class="muted">No turns posted yet.</p>';
  } catch (error) {
    msg('roomMsg', error.message);
  }
}

async function addParticipant() {
  if (!currentDebate) return;
  try {
    await api(`/debates/${currentDebate.id}/participants`, {method: 'POST', body: JSON.stringify({display_name: $('participantName').value, role: $('participantRole').value, side: $('participantSide').value})});
    $('participantName').value = '';
    msg('roomMsg', 'Participant added.', true);
    await refreshRoom();
  } catch (error) {
    msg('roomMsg', error.message);
  }
}

async function configureRoom() {
  if (!currentDebate) return;
  try {
    await api(`/debates/${currentDebate.id}/room`, {method: 'PUT', body: JSON.stringify({turn_duration_seconds: Number($('turnSeconds').value), first_participant_id: $('firstDebater').value ? Number($('firstDebater').value) : null})});
    msg('roomMsg', 'Room configured.', true);
    await refreshRoom();
  } catch (error) {
    msg('roomMsg', error.message);
  }
}

async function previewTurn() {
  if (!currentDebate) return;
  try {
    const analysis = await api(`/debates/${currentDebate.id}/turns/preview`, {method: 'POST', body: JSON.stringify({body: $('turnBody').value})});
    msg('roomMsg', analysis.approved ? 'Preview passed: ready to submit.' : `Preview flagged: ${analysis.reasons.join(' ')}`, analysis.approved);
  } catch (error) {
    msg('roomMsg', error.message);
  }
}

async function submitTurn() {
  if (!currentDebate) return;
  try {
    await api(`/debates/${currentDebate.id}/turns`, {method: 'POST', body: JSON.stringify({body: $('turnBody').value})});
    $('turnBody').value = '';
    await refreshRoom();
  } catch (error) {
    msg('roomMsg', error.message);
  }
}

async function refreshReviews() {
  if (!currentDebate) return;
  try {
    const rows = await api(`/debates/${currentDebate.id}/moderation-reviews`);
    $('reviews').innerHTML = rows.length
      ? rows.map(review => `<article class="claim"><b>Review #${review.id}</b> · ${esc(written(REVIEW_STATUSES, review.status))}<p>${esc(review.body)}</p><p>${esc((review.analysis?.reasons || []).join(' ') || 'No review reason recorded.')}</p>${review.status === 'pending' ? `<div class="row"><button type="button" onclick="decideReview(${review.id},true)">Approve turn</button><button type="button" class="danger" onclick="decideReview(${review.id},false)">Reject turn</button></div>` : ''}</article>`).join('')
      : '<p class="muted">No turns are waiting for moderator review.</p>';
  } catch (error) {
    $('reviews').innerHTML = `<p class="error">${esc(error.message)}</p>`;
  }
}

async function decideReview(id, approve) {
  try {
    await api(`/moderation-reviews/${id}/decision`, {method: 'POST', body: JSON.stringify({approve, note: approve ? 'Approved in workspace' : 'Rejected in workspace'})});
    refreshReviews();
  } catch (error) {
    alert(error.message);
  }
}

async function downloadExport(kind) {
  if (!currentDebate) return;
  const path = kind === 'md' ? `/debates/${currentDebate.id}/export.md` : `/debates/${currentDebate.id}/export`;
  const response = await fetch(path, {headers: {Authorization: 'Bearer ' + token}});
  if (!response.ok) { alert('Export failed'); return; }
  const blob = await response.blob();
  const link = document.createElement('a');
  link.href = URL.createObjectURL(blob);
  link.download = `epic-debate-${currentDebate.id}.${kind}`;
  link.click();
  URL.revokeObjectURL(link.href);
}

function connectRoom() {
  if (!currentDebate || !token) return;
  if (socket) socket.close();
  const scheme = location.protocol === 'https:' ? 'wss' : 'ws';
  socket = new WebSocket(`${scheme}://${location.host}/ws/debates/${currentDebate.id}?token=${encodeURIComponent(token)}`);
  socket.onmessage = () => { refreshRoom(); refreshReviews(); };
  socket.onclose = () => { if (currentDebate) setTimeout(connectRoom, 2000); };
}

function showProduct(which) {
  const factual = which !== 'fable';
  $('home').hidden = !factual;
  if ($('workspace')) $('workspace').hidden = true;
  $('fablePanel').hidden = factual;
  $('tabFactual').setAttribute('aria-selected', factual ? 'true' : 'false');
  $('tabFable').setAttribute('aria-selected', factual ? 'false' : 'true');
  if (!factual) { loadFables(); loadRefereeQueue(); }
  else loadFactcheckQueue();
}

function latestCheck(rows, names) {
  const matches = rows.filter(check => names.includes(check.checker_name));
  return matches.length ? matches[matches.length - 1] : null;
}

function sourceCheckSummary(checks) {
  const grouped = new Map();
  for (const check of checks || []) {
    if (!check.source_id) continue;
    if (!grouped.has(check.source_id)) grouped.set(check.source_id, []);
    grouped.get(check.source_id).push(check);
  }
  if (!grouped.size) return '';
  return [...grouped.entries()].map(([sourceId, rows]) => {
    const existence = latestCheck(rows, ['crossref', 'pubmed', 'openalex', 'federal_register', 'govinfo', 'courtlistener']);
    const metadata = latestCheck(rows, ['metadata']);
    const retraction = latestCheck(rows, ['retraction', 'notice']);
    const url = latestCheck(rows, ['url']);
    const archive = latestCheck(rows, ['wayback', 'save_page_now']);
    const line = (label, check) => `<li><b>${label}:</b> ${check ? `${esc(check.result)}${check.http_status ? ` · HTTP ${esc(check.http_status)}` : ''}${check.evidence_url ? ` · <a href="${esc(check.evidence_url)}">Record</a>` : ''}${check.archive_url ? ` · <a href="${esc(check.archive_url)}">Archive snapshot</a>` : ''}` : 'not recorded'}</li>`;
    return `<div><p><b>Source #${esc(sourceId)} checks</b></p><ul>${line('Existence', existence)}${line('Metadata', metadata)}${line('Retraction', retraction)}${line('URL', url)}${line('Archive', archive)}</ul></div>`;
  }).join('');
}

function checkItem(check) {
  const links = [];
  if (check.evidence_url) links.push(`<a href="${esc(check.evidence_url)}">Record</a>`);
  if (check.archive_url) links.push(`<a href="${esc(check.archive_url)}">Archive snapshot</a>`);
  return `<li><b>${esc(check.checker_name)}</b> · ${esc(check.result)} · ${esc(formatWhen(check.created_at))}<div>${esc(check.detail || '')}</div>${check.matched_snippet ? `<div>Snippet: ${esc(check.matched_snippet)}</div>` : ''}<div>${links.join(' · ') || 'No external link recorded.'}</div></li>`;
}

function verificationPanel(checks, claimId) {
  const rows = checks || [];
  const current = rows.filter(check => !check.superseded);
  const earlier = rows.filter(check => check.superseded);
  const items = current.length ? current.map(checkItem).join('') : '<li>No current automated check has been recorded.</li>';
  const history = earlier.length
    ? `<details><summary>Earlier checks (${earlier.length})</summary><ul>${earlier.map(checkItem).join('')}</ul></details>`
    : '';
  const button = claimId ? `<button type="button" data-rerun-claim="${claimId}">Re-run checks</button>` : '';
  return `<div class="verification"><p><b>Verification</b></p>${sourceCheckSummary(current)}<ul>${items}</ul>${history}${button}</div>`;
}

async function loadFactcheckQueue() {
  const target = $('factcheckQueue');
  const review = $('factcheckQueueReview');
  if (!target && !review) return;
  try {
    const rows = await api('/factcheck/queue');
    const html = rows.length
      ? rows.map(check => {
        const source = check.source_title
          ? `${esc(check.source_title)}${check.source_locator ? ` · ${esc(check.source_locator)}` : ''}`
          : `source ${esc(check.source_id ?? 'none')}`;
        const claim = check.claim_id ? `claim ${esc(check.claim_id)}` : 'no claim recorded';
        return `<article class="item"><b>${esc(check.result)}</b> · ${esc(check.checker_name)} · ${source} · ${claim}<div>${esc(check.detail || '')}</div><div>${esc(formatWhen(check.created_at))}</div>${check.evidence_url ? `<div><a href="${esc(check.evidence_url)}">Record</a></div>` : ''}${check.archive_url ? `<div><a href="${esc(check.archive_url)}">Archive snapshot</a></div>` : ''}${check.source_id ? `<button type="button" data-rerun-source="${check.source_id}">Re-run checks</button>` : ''}</article>`;
      }).join('')
      : '<p class="muted">No flagged checks.</p>';
    if (target) target.innerHTML = html;
    if (review) review.innerHTML = html;
  } catch (error) {
    const html = `<p class="error">${esc(error.message)}</p>`;
    if (target) target.innerHTML = html;
    if (review) review.innerHTML = html;
  }
}

async function rerunSourceChecks(sourceId) {
  await api(`/sources/${sourceId}/checks`, {method: 'POST', body: '{}'});
  await loadFactcheckQueue();
  if (currentDebate) await refreshClaims();
}

async function rerunClaimChecks(claimId) {
  await api(`/claims/${claimId}/checks`, {method: 'POST', body: '{}'});
  if (currentDebate) await refreshClaims();
  await loadFactcheckQueue();
}

async function createFable() {
  try {
    const names = $('fableCharacters').value.split(',').map(name => name.trim()).filter(Boolean);
    const created = await api('/fable/matchups', {method: 'POST', body: JSON.stringify({title: $('fableTitle').value, question: $('fableQuestion').value, mode: $('fableMode').value, personal_knowledge_only: true, participants: names})});
    msg('fableMsg', 'Matchup created. This is fiction, not evidence.', true);
    await openFable(created.id);
  } catch (error) { msg('fableMsg', error.message); }
}

async function loadFables() {
  try {
    const rows = await api('/fable/matchups');
    $('fableList').innerHTML = rows.length ? rows.map(row => `<article class="item"><b>${esc(row.title)}</b><div>${row.mode === 'debate' ? 'Debate (personal knowledge)' : 'AI matchup'} · fiction</div><button type="button" data-open-fable="${row.id}">Open matchup</button></article>`).join('') : '<p class="muted">No fictional matchups yet.</p>';
  } catch (error) { $('fableList').innerHTML = `<p class="error">${esc(error.message)}</p>`; }
}

function rulingHeadline(item) {
  const ruling = written(RULINGS, item.ruling);
  if (item.status === 'proposed') {
    return `The referee proposed ${ruling}. A moderator has not yet accepted, overridden, or re-checked this ruling.`;
  }
  if (item.status === 'accepted' && item.ruled_by === 'moderator') {
    return `The moderator ruled ${ruling}. This ruling is accepted and in effect.`;
  }
  if (item.status === 'accepted') {
    return `The referee ruled ${ruling}. This ruling is accepted and in effect.`;
  }
  if (item.status === 'overridden') {
    return `The moderator overrode the earlier ruling and ruled ${ruling}.`;
  }
  return `${item.ruled_by === 'moderator' ? 'The moderator' : 'The referee'} ruled ${ruling}.`;
}

function rulingHistory(move) {
  const history = move.rulings || [];
  if (!history.length) return `<p>Ruling: ${esc(written(RULINGS, move.ruling) || 'not ruled')}.</p>`;
  return history.map(item => {
    const provider = item.provider_name
      ? `${esc(written(IMPLEMENTATION, item.provider_name))}${item.provider_version ? ` ${esc(item.provider_version)}` : ''}`
      : 'none';
    const lore = (item.lore_item_ids || []).length ? item.lore_item_ids.join(', ') : 'none';
    return `<article class="item"><p><b>${esc(rulingHeadline(item))}</b></p><p>Ruled by ${esc(written(RULED_BY, item.ruled_by))}. Provider: ${provider}. Confidence: ${item.confidence == null ? 'none' : esc(item.confidence)}.</p><p>Reason: ${esc(item.reason)}</p><p>Citation: ${esc(item.citation)}. Lore item IDs: ${esc(lore)}.</p>${item.override_reason ? `<p>Override reason: ${esc(item.override_reason)}</p>` : ''}</article>`;
  }).join('');
}

function fableDetail(row) {
  const lore = row.lore.map(item => `<li>#${item.id} ${esc(item.work_title)}, ${esc(item.installment)}, ${esc(item.pinpoint)} · ${esc(written(CANON_STATUS, item.canon_status))}. ${esc(item.body)}</li>`).join('') || '<li>No lore yet.</li>';
  const steps = row.steps.map(step => `<li>Step ${step.step_number} (lore ${esc(step.lore_item_ids.join(', '))}): ${esc(step.body)}</li>`).join('') || '<li>No reasoning steps yet.</li>';
  const notes = row.canon_notes.map(note => `<li>${esc(note.kind === 'silent' ? 'Canon is silent' : note.kind === 'contradicts' ? 'Canon contradicts itself' : note.kind)}: ${esc(note.note)}</li>`).join('') || '<li>None.</li>';
  const moves = row.moves.map(move => `<li><b>Move #${move.id}:</b> ${esc(move.move_text)}<div>${rulingHistory(move)}</div></li>`).join('') || '<li>No moves yet.</li>';
  const settings = `<div class="room-settings"><h3>Room settings</h3><label for="refereeMode">Referee mode</label><select id="refereeMode"><option value="ai_auto" ${row.referee_mode==='ai_auto'?'selected':''}>AI auto-rule</option><option value="ai_suggest" ${row.referee_mode==='ai_suggest'?'selected':''}>AI suggests + moderator confirms</option><option value="moderator_only" ${row.referee_mode==='moderator_only'?'selected':''}>Moderator only</option></select><label class="check" for="canonOnly"><input id="canonOnly" type="checkbox" ${row.canon_only?'checked':''}> Canon only</label><label class="check" for="personalKnowledge"><input id="personalKnowledge" type="checkbox" ${row.personal_knowledge_only?'checked':''}> Personal knowledge only</label><div class="actions"><button type="button" onclick="saveFableSettings(${row.id})">Save room settings</button></div></div>`;
  const debate = settings + (row.mode === 'debate' ? `<h3>Moves</h3><p>There is no control to ask the AI for help. The debater supplies the feat and the citation.</p><ul>${moves}</ul><label for="fableParticipant">Debater</label><select id="fableParticipant">${row.participants.map(person => `<option value="${person.id}">${esc(person.name)}</option>`).join('')}</select><label for="fableMove">Power or feat the debater claims</label><textarea id="fableMove" placeholder="Power or feat the debater claims"></textarea><label for="fableCitation">Canon citation supplied by the debater</label><input id="fableCitation" placeholder="Canon citation supplied by the debater"><button type="button" onclick="addFableMove(${row.id})">Record move</button><h3>Moderator ruling</h3><p>${esc(row.referee_scope)}</p><label for="fableMoveId">Move id</label><input id="fableMoveId" placeholder="Move id"><label for="fableRuling">Ruling for this move only</label><select id="fableRuling"><option value="allowed">Allowed</option><option value="disallowed">Disallowed</option><option value="unverified">Unverified</option></select><label for="fableRulingReason">Reason for this move only</label><textarea id="fableRulingReason" placeholder="Reason for this move only"></textarea><label for="fableRulingCitation">Citation</label><input id="fableRulingCitation" placeholder="Citation"><button type="button" onclick="ruleFableMove()">Record moderator ruling</button><h3>Debate outcome</h3><p>This records the debate outcome only. It does not write the AI matchup outcome.</p><label for="fableDebateOutcome">Outcome, or undetermined by canon</label><input id="fableDebateOutcome" placeholder="Outcome, or undetermined by canon"><label for="fableDebateNote">Based only on the moves made</label><textarea id="fableDebateNote" placeholder="Based only on the moves made"></textarea><label for="fableOutcomeMoves">Ruled move ids, comma separated</label><input id="fableOutcomeMoves" placeholder="Ruled move ids, comma separated"><button type="button" onclick="saveDebateOutcome(${row.id})">Save debate outcome</button><p><button type="button" class="secondary" onclick="runFableReferee(${row.id})">Run AI referee on submitted moves</button></p>` : `<ul>${moves}</ul><p><button type="button" class="secondary" onclick="runFableMatchup(${row.id})">Run AI matchup</button> An AI matchup run is not implemented.</p>`);
  return `<article class="claim"><p><b>Fiction.</b> ${esc(row.cheating_notice)}</p><h3>${esc(row.title)}</h3><p>${esc(row.question)}</p><p>AI matchup outcome: ${esc(row.ai_outcome || 'none')}</p><p>Debate outcome: ${esc(row.debate_outcome || 'none')}</p><p>Automated analysis: ${esc(written(IMPLEMENTATION, row.automated_analysis))}. Automated referee: ${esc(written(IMPLEMENTATION, row.automated_referee))}.</p><h3>Lore</h3><ul>${lore}</ul><label for="loreWork">Work title</label><input id="loreWork" placeholder="Work title"><label for="loreInstallment">Issue, episode, or film</label><input id="loreInstallment" placeholder="Issue, episode, or film"><label for="lorePin">Page or timestamp</label><input id="lorePin" placeholder="Page or timestamp"><label for="loreCanon">Canon status</label><select id="loreCanon"><option value="primary_canon">Primary canon</option><option value="secondary">Secondary</option><option value="non_canon">Non-canon</option></select><label for="loreBody">What the cited lore says</label><textarea id="loreBody" placeholder="What the cited lore says"></textarea><button type="button" onclick="addFableLore(${row.id})">Add lore</button><h3>Reasoning</h3><ul>${steps}</ul><label for="stepNumber">Step number</label><input id="stepNumber" type="number" min="1" value="1"><label for="stepBody">Reasoning using only cited lore</label><textarea id="stepBody" placeholder="Reasoning using only cited lore"></textarea><label for="stepLore">Lore item ids</label><input id="stepLore" placeholder="Lore item ids"><button type="button" onclick="addFableStep(${row.id})">Add step</button><h3>Canon notes</h3><ul>${notes}</ul><label for="canonKind">Canon note kind</label><select id="canonKind"><option value="silent">Canon is silent</option><option value="contradicts">Canon contradicts itself</option></select><label for="canonNote">Note</label><textarea id="canonNote" placeholder="Note"></textarea><button type="button" onclick="addFableNote(${row.id})">Add canon note</button>${debate}<p id="fableDetailMsg" class="notice"></p></article>`;
}

async function openFable(id) {
  const row = await api('/fable/matchups/' + id);
  $('fableDetail').innerHTML = fableDetail(row);
  await loadFables();
}
async function addFableLore(id) { try { await api(`/fable/matchups/${id}/lore`, {method:'POST', body: JSON.stringify({work_title:$('loreWork').value, installment:$('loreInstallment').value, pinpoint:$('lorePin').value, canon_status:$('loreCanon').value, body:$('loreBody').value})}); await openFable(id); } catch (error) { msg('fableDetailMsg', error.message); } }
async function addFableStep(id) { try { const lore = $('stepLore').value.split(',').map(value => Number(value.trim())).filter(Boolean); await api(`/fable/matchups/${id}/steps`, {method:'POST', body: JSON.stringify({step_number:Number($('stepNumber').value), body:$('stepBody').value, lore_item_ids:lore})}); await openFable(id); } catch (error) { msg('fableDetailMsg', error.message); } }
async function addFableNote(id) { try { await api(`/fable/matchups/${id}/canon-notes`, {method:'POST', body: JSON.stringify({kind:$('canonKind').value, note:$('canonNote').value})}); await openFable(id); } catch (error) { msg('fableDetailMsg', error.message); } }
async function addFableMove(id) { try { await api(`/fable/matchups/${id}/moves`, {method:'POST', body: JSON.stringify({participant_id:Number($('fableParticipant').value), move_text:$('fableMove').value, claimed_source:$('fableCitation').value})}); await openFable(id); } catch (error) { msg('fableDetailMsg', error.message); } }
async function ruleFableMove() { try { const move = await api(`/fable/moves/${$('fableMoveId').value}/ruling`, {method:'POST', body: JSON.stringify({ruling:$('fableRuling').value, reason:$('fableRulingReason').value, citation:$('fableRulingCitation').value})}); await openFable(move.matchup_id); } catch (error) { msg('fableDetailMsg', error.message); } }
async function saveDebateOutcome(id) { try { const moveIds = $('fableOutcomeMoves').value.split(',').map(value => Number(value.trim())).filter(Boolean); await api(`/fable/matchups/${id}/debate-outcome`, {method:'POST', body: JSON.stringify({outcome:$('fableDebateOutcome').value, note:$('fableDebateNote').value, move_ids:moveIds})}); await openFable(id); } catch (error) { msg('fableDetailMsg', error.message); } }
async function runFableMatchup(id) { try { const result = await api(`/fable/matchups/${id}/automated-run`, {method:'POST'}); msg('fableDetailMsg', result.detail); await openFable(id); } catch (error) { msg('fableDetailMsg', error.message); } }
async function loadEvidenceChecks() {
  if (!currentDebate) return;
  try {
    const result = await api(`/debates/${currentDebate.id}/evidence-checks`);
    $('evidenceChecks').innerHTML = result.flags.length ? result.flags.map(flag => `<p><b>${esc(flag.kind)}:</b> ${esc(flag.detail)}</p>`).join('') : '<p class="muted">No recorded citation problem.</p>';
  } catch (error) { $('evidenceChecks').innerHTML = `<p class="error">${esc(error.message)}</p>`; }
}
async function loadRefereeQueue() {
  try {
    const rows = await api('/fable/referee/queue');
    $('refereeQueue').innerHTML = rows.length ? rows.map(row => `<article class="claim"><b>The referee proposed ${esc(written(RULINGS, row.ruling))} for move #${row.move_id}.</b><p>Waiting for a moderator to accept, override, or re-check. Ruled by ${esc(written(RULED_BY, row.ruled_by))}. Provider: ${esc(written(IMPLEMENTATION, row.provider_name || 'moderator'))}${row.provider_version ? ` ${esc(row.provider_version)}` : ''}.</p><p>${esc(row.reason)}</p><p>Citation: ${esc(row.citation)}. Lore item IDs: ${esc((row.lore_item_ids || []).join(', ') || 'none')}. Confidence: ${row.confidence == null ? 'none' : row.confidence}.</p><div class="queue-actions"><button type="button" onclick="acceptRuling(${row.id})">Accept this ruling</button> <button type="button" onclick="overrideRuling(${row.id})">Override as Disallowed</button> <button type="button" class="secondary" onclick="recheckRuling(${row.id})">Re-check this move</button></div></article>`).join('') : '<p class="muted">No proposed rulings. Participants cannot ask the referee for help.</p>';
  } catch (error) { $('refereeQueue').innerHTML = `<p class="error">${esc(error.message)}</p>`; }
}
async function acceptRuling(id) { await api(`/fable/rulings/${id}/accept`, {method:'POST'}); await loadRefereeQueue(); }
async function overrideRuling(id) {
  const reason = window.prompt('Override reason (required). This records Disallowed for the submitted move only.');
  if (!reason) return;
  await api(`/fable/rulings/${id}/override`, {method:'POST', body: JSON.stringify({ruling:'disallowed', reason:'Moderator override of the recorded move only.', citation:'moderator record', override_reason:reason})});
  await loadRefereeQueue();
}
async function recheckRuling(id) { await api(`/fable/rulings/${id}/recheck`, {method:'POST'}); await loadRefereeQueue(); }
async function saveFableSettings(id) {
  try {
    await api(`/fable/matchups/${id}/settings`, {method:'PATCH', body: JSON.stringify({
      referee_mode: $('refereeMode').value,
      canon_only: $('canonOnly').checked,
      personal_knowledge_only: $('personalKnowledge').checked,
    })});
    await openFable(id);
  } catch (error) { msg('fableDetailMsg', error.message); }
}
async function runFableReferee(id) { try { const result = await api(`/fable/matchups/${id}/automated-referee`, {method:'POST'}); msg('fableDetailMsg', result.detail); await openFable(id); } catch (error) { msg('fableDetailMsg', error.message); } }

document.body.addEventListener('click', event => {
  const fableButton = event.target.closest('[data-open-fable]');
  if (fableButton) openFable(Number(fableButton.dataset.openFable));
  const rerunSource = event.target.closest('[data-rerun-source]');
  if (rerunSource) rerunSourceChecks(Number(rerunSource.dataset.rerunSource));
  const rerunClaim = event.target.closest('[data-rerun-claim]');
  if (rerunClaim) rerunClaimChecks(Number(rerunClaim.dataset.rerunClaim));
  const debateButton = event.target.closest('[data-open-debate]');
  if (debateButton) openWorkspace({id: Number(debateButton.dataset.openDebate)});
  const jobButton = event.target.closest('[data-open-job]');
  if (jobButton) showJobResearch(Number(jobButton.dataset.openJob));
  const entryButton = event.target.closest('[data-open-entry]');
  if (entryButton) {
    event.preventDefault();
    const entryId = Number(entryButton.dataset.openEntry);
    if (!$('workspace').hidden) openLibraryInWorkspace(entryId);
    else openLibrary(entryId);
  }
  if (event.target.closest('[data-library-back="results"]')) $('libraryResults').scrollIntoView({behavior: 'smooth', block: 'start'});
  if (event.target.closest('[data-library-back="debate"]')) {
    $('workspaceLibrary').hidden = true;
    $('workspaceLibrary').innerHTML = '';
    $('claimsPanel').scrollIntoView({behavior: 'smooth', block: 'start'});
  }
});

document.body.addEventListener('change', event => {
  if (event.target.name === 'outcome' && event.target.form?.classList.contains('decision')) {
    event.target.form.querySelector('.revise-fields').hidden = event.target.value !== 'revised';
  }
});

document.body.addEventListener('submit', async event => {
  const form = event.target;
  if (form.classList.contains('reeval')) {
    event.preventDefault();
    const data = new FormData(form);
    const sourceId = String(data.get('new_source_id') || '').trim();
    const body = {reason: data.get('reason'), evidence_note: data.get('evidence_note') || null, new_source_id: sourceId ? Number(sourceId) : null};
    const kind = form.dataset.reevalKind;
    const id = form.dataset.reevalId;
    const path = kind === 'entry' ? `/library/entries/${id}/reevaluations` : '/library/reevaluations';
    if (kind === 'knowledge') body.knowledge_claim_id = Number(id);
    if (kind === 'claim') body.claim_id = Number(id);
    try {
      await api(path, {method: 'POST', body: JSON.stringify(body)});
      form.querySelector('.reeval-msg').textContent = 'Re-evaluation requested. The entry shows re-evaluation pending while it is open.';
      form.querySelector('.reeval-msg').className = 'reeval-msg notice ok';
      if (kind === 'entry') openLibrary(id);
      if (kind === 'knowledge') refreshVerifiedClaims();
      if (kind === 'claim') refreshClaims();
    } catch (error) {
      form.querySelector('.reeval-msg').textContent = error.message;
      form.querySelector('.reeval-msg').className = 'reeval-msg notice error';
    }
  }
  if (form.classList.contains('decision')) {
    event.preventDefault();
    const data = new FormData(form);
    const outcome = data.get('outcome');
    const body = {outcome, note: data.get('note')};
    if (outcome === 'revised') {
      body.direct_answer = data.get('direct_answer');
      body.status = data.get('status');
      body.facts = data.get('facts');
      body.interpretation = data.get('interpretation');
      body.uncertainty = data.get('uncertainty') || null;
    }
    try {
      const decided = await api(`/library/reevaluations/${form.dataset.requestId}/decision`, {method: 'POST', body: JSON.stringify(body)});
      form.querySelector('.decision-msg').textContent = `Recorded ${decided.status}. ${decided.winning_reason || ''}`;
      form.querySelector('.decision-msg').className = 'decision-msg notice ok';
      if (decided.entry_id) openLibrary(decided.entry_id);
    } catch (error) {
      form.querySelector('.decision-msg').textContent = error.message;
      form.querySelector('.decision-msg').className = 'decision-msg notice error';
    }
  }
});

if (token) setAuth(true);
setInterval(() => { if (token && $('home') && !$('home').hidden) refresh(); if (currentDebate) refreshRoom(); }, 3000);
