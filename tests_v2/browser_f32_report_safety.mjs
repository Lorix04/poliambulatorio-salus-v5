// Browser-native checks: import from a same-origin HTML harness; no test library required.
import { clinicalEncounter, doctorReportDetail } from '../frontend/v2/js/clinical-pages.mjs';
export async function runReportSafetyChecks(root) {
  const results = [];
  const check = (value, message) => { if (!value) throw new Error(message); };
  const wait = async (predicate) => { for (let i = 0; i < 100; i++) { if (predicate()) return; await new Promise(resolve => setTimeout(resolve, 5)); } throw new Error('DOM condition timed out'); };
  const test = async (name, run) => { root.replaceChildren(); try { await run(); results.push({ name, pass: true }); } catch (error) { results.push({ name, pass: false, error: error.message }); } };
  const fixture = (status = 'DRAFT') => {
    const report = { public_id: 'report-a', encounter_public_id: 'encounter-a', report_type: 'VISIT_REPORT', status, versions: [{ public_id: 'version-a', version_no: 1, status, body: 'Persisted text', provenance: {} }] };
    const encounter = { public_id: 'encounter-a', patient: { public_id: 'patient-a', display_name: 'Synthetic Patient A', date_of_birth: '1980-01-02' }, appointment: { service_name: 'Synthetic visit', starts_at: '2026-09-19T10:00:00Z' }, status: 'IN_PROGRESS' };
    const calls = []; let version = 1, guard;
    const api = { getReport: async () => ({ payload: { data: structuredClone(report) }, headers: new Headers({ ETag: `"report:report-a:${version}"` }) }),
      getEncounter: async (id) => { check(id === report.encounter_public_id, 'independent patient context'); return { payload: { data: encounter }, headers: new Headers() }; },
      changeReport: async (id, action, payload, etag) => { calls.push({ id, action, payload, etag }); version++; if (action === 'draft') report.versions[0].body = payload.body; if (action === 'finalize') report.status = 'FINAL'; } };
    const mount = (amendment = false) => { const node = doctorReportDetail({ api, id: report.public_id, amendment, setLeaveGuard: (value) => { guard = value; }, navigate: () => {} }); root.replaceChildren(node); return node; };
    return { api, report, encounter, calls, mount, dirty: () => guard?.() };
  };
  const draft = () => root.querySelector('#draft-body');
  const finalize = () => [...root.querySelectorAll('button')].find(b => b.textContent === 'Finalizza');
  const input = (field, value) => { field.value = value; field.dispatchEvent(new Event('input', { bubbles: true })); };
  const submit = field => field.closest('form').dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
  await test('final report and document context have authoritative safety banner', async () => {
    const f = fixture('FINAL'); f.mount(); await wait(() => root.querySelector('.patient-safety-banner'));
    check(root.textContent.includes('Synthetic Patient A') && root.textContent.includes('Synthetic visit'), 'missing context');
    check(!draft(), 'final report editable'); check(root.textContent.includes('Documenti clinici'), 'document context absent');
  });
  await test('amendment has banner and dirty leave warning, failed mutation retains text', async () => {
    const f = fixture('FINAL'); f.api.changeReport = async () => { throw new Error('412'); }; f.mount(true);
    await wait(() => root.querySelector('#amend-body'));
    check(root.querySelector('.patient-safety-banner'), 'missing amendment banner');
    input(root.querySelector('#amend-body'), 'Corrected text'); input(root.querySelector('#amend-reason'), 'CORRECTION');
    check(f.dirty(), 'no amendment guard'); submit(root.querySelector('#amend-body'));
    await wait(() => root.textContent.includes('Correzione non completata'));
    check(root.querySelector('#amend-body').value === 'Corrected text', 'amendment lost');
  });
  await test('clean editor finalizes only after server response', async () => {
    const f = fixture(); let finish; f.api.changeReport = async () => new Promise(resolve => { finish = () => { f.report.status = 'FINAL'; resolve(); }; });
    f.mount(); await wait(draft); check(!finalize().disabled, 'clean disabled'); finalize().click();
    check(draft() && draft().disabled, 'editor remains mutable while pending'); check(!root.textContent.includes('Crea correzione'), 'optimistic FINAL');
    finish(); await wait(() => root.textContent.includes('Crea correzione')); check(!draft(), 'final still editable');
  });
  await test('dirty finalize blocked, save clears dirty, next edit becomes dirty', async () => {
    const f = fixture(); f.mount(); await wait(draft); input(draft(), 'Changed');
    check(finalize().disabled && f.dirty(), 'dirty finalize enabled'); finalize().click(); check(f.calls.length === 0, 'dirty finalized');
    submit(draft()); await wait(() => draft()?.value === 'Changed' && !draft().disabled && !f.dirty());
    check(f.calls[0].action === 'draft' && f.calls[0].etag === '"report:report-a:1"', 'save contract');
    check(!finalize().disabled, 'saved still blocked'); input(draft(), 'Again'); check(finalize().disabled && f.dirty(), 'new edit ignored');
  });
  await test('stale save retains dirty input and cannot finalize', async () => {
    const f = fixture(); f.api.changeReport = async () => { throw Object.assign(new Error('412'), { status: 412 }); }; f.mount(); await wait(draft);
    input(draft(), 'Unsaved'); submit(draft()); await wait(() => root.textContent.includes('Bozza non salvata'));
    check(draft().value === 'Unsaved' && finalize().disabled && f.dirty(), 'failed save lost state');
  });
  await test('finalize failure does not display FINAL', async () => {
    const f = fixture(); f.api.changeReport = async () => { throw new Error('412'); }; f.mount(); await wait(draft); finalize().click();
    await wait(() => root.textContent.includes('Finalizzazione non completata'));
    check(draft() && !root.textContent.includes('Crea correzione'), 'failure displayed FINAL');
  });
  await test('reload clears old banner before fetch; failure cannot retain patient', async () => {
    const f = fixture(); f.mount(); await wait(draft); input(draft(), 'Saved'); let fail;
    f.api.getReport = () => new Promise((_, reject) => { fail = reject; }); submit(draft());
    await wait(() => Boolean(fail)); check(!root.textContent.includes('Synthetic Patient A'), 'stale banner during reload');
    fail(new Error('fetch failed')); await wait(() => root.querySelector('.service-error'));
    check(!root.textContent.includes('Synthetic Patient A'), 'stale banner after failure');
  });
  await test('inconsistent encounter binding exposes neither clinical body nor patient', async () => {
    const f = fixture(); f.encounter.public_id = 'encounter-b'; f.mount(); await wait(() => root.querySelector('.service-error'));
    check(!root.textContent.includes('Persisted text') && !root.textContent.includes('Synthetic Patient A'), 'mixed context rendered');
  });
  await test('report switch removes old context before new response', async () => {
    const first = fixture('FINAL'); first.mount(); await wait(() => root.querySelector('.patient-safety-banner'));
    const second = fixture('FINAL'); let finish; second.api.getReport = () => new Promise(resolve => { finish = resolve; }); second.mount(true);
    check(!root.textContent.includes('Synthetic Patient A'), 'old context remains');
    finish({ payload: { data: second.report }, headers: new Headers() });
    await wait(() => root.querySelector('#amend-body')); check(root.querySelector('.patient-safety-banner'), 'new amendment has no banner');
  });
  await test('clinical selectors reach later catalog pages and support canonical VITAL codes', async () => {
    const f = fixture(); const pages = [];
    f.api.getDossier = async () => ({ observations: [], allergies: [], problems: [], medications: [] });
    f.api.listClinicalCodes = async (page) => { pages.push(page); return { payload: { page, page_size: 1, total: 2, items: [{ public_id: `code-${page}`, category: page === 1 ? 'ALLERGY' : 'VITAL', display: `Code ${page}` }], links: { next: page === 1 ? '/next' : null } } }; };
    root.replaceChildren(clinicalEncounter({ api: f.api, session: { active_role: { role_code: 'DOCTOR' } }, id: f.encounter.public_id, section: 'observations' }));
    await wait(() => root.querySelector('option[value="code-2"]'));
    check(pages.join(',') === '1,2', 'catalog truncated');
  });
  await test('non-present allergy declaration does not send a previously selected clinical code', async () => {
    const f = fixture(); let payload;
    f.api.getDossier = async () => ({ observations: [], allergies: [], problems: [], medications: [] });
    f.api.listClinicalCodes = async () => ({ payload: { items: [{ public_id: 'allergy', category: 'ALLERGY', display: 'Synthetic allergy' }], total: 1 } });
    f.api.createClinicalAssertion = async (_, kind, body) => { check(kind === 'allergies', 'wrong command'); payload = body; };
    root.replaceChildren(clinicalEncounter({ api: f.api, session: { active_role: { role_code: 'DOCTOR' } }, id: f.encounter.public_id, section: 'conditions' }));
    await wait(() => root.querySelector('option[value="allergy"]'));
    root.querySelector('#allergies-clinical-code').value = 'allergy'; root.querySelector('#allergy-assertion').value = 'KNOWN_ABSENT';
    submit(root.querySelector('#allergy-assertion')); await wait(() => payload);
    check(payload.clinical_code_public_id === null, 'contradictory allergy code');
  });
  root.replaceChildren(); return results;
}
