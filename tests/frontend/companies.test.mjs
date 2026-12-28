// Companies and filters in words: pure functions, no DOM.
import test from 'node:test';
import assert from 'node:assert/strict';
import {
  companyState, filterCompanies, filterSummary, groupCompanies, patternProblem, systemName,
} from '../../jobrescue/static/js/format.js';

const company = (patch) => ({ id: 1, name: 'Acme', ats: 'lever', token: 'acme', config: {}, enabled: true, source: 'seed', last_ok_at: '', last_error: '', last_job_count: 0, ...patch });
const defaults = {
  companies_include: [], companies_exclude: [], locations: [], allow_remote: true, min_base_pay: 0, pay_currency: 'INR', include_unknown_pay: true,
  title_exclude: [], allow_unlevelled: true, allow_staff: false, allow_junior: false, allow_managers: false, allow_other_disciplines: false,
  require_role_word: false, title_include_patterns: [], title_exclude_patterns: [], max_years_required: null, posted_within_days: 0, min_fit_score: 0,
};

test('each company state has plain words and a status to find it by', () => {
  const now = new Date().toISOString();
  for (const [patch, text, keys] of [
    [{}, 'Not searched yet', ['new']],
    [{ last_ok_at: now }, 'Read just now', ['working']],
    [{ last_ok_at: now, last_error: 'the job board took too long to answer' }, 'The job board took too long to answer', ['error']],
    [{ enabled: false, last_error: 'board not found' }, 'Switched off: Board not found', ['error', 'off']],
    [{ enabled: false }, 'Switched off', ['off']],
    [{ ats: 'auto', config: { discovery: { next: 4 } } }, 'Board not found yet (still looking)', ['notfound']],
    [{ ats: 'auto', last_error: 'no public board found (tried Greenhouse)' }, 'Board not found yet (still looking)', ['notfound']], // switched on again
    [{ ats: 'auto', enabled: false, last_error: 'no public board found (tried Greenhouse)' }, 'No public board found', ['notfound', 'off']],
    [{ ats: 'auto', enabled: false, last_error: 'could not check the job boards for this company' }, 'Could not check the job boards for this company', ['notfound', 'off']],
    [{ ats: 'manual' }, '', ['hand']],
  ]) {
    const state = companyState(company(patch));
    assert.deepEqual([state.text, state.keys], [text, keys]);
  }
});

test('grouping and filtering', () => {
  const list = [company({ name: 'Zed', config: { group: 'Big tech' } }), company({ name: 'Mine', source: 'user', ats: 'workday' }),
    company({ name: 'Practice', ats: 'demo', source: 'demo' }), company({ name: 'Bank', config: { group: 'Banks' }, enabled: false })];
  assert.deepEqual(groupCompanies(list).map(([name, items]) => [name, items.length]), [['Added by you', 1], ['Banks', 1], ['Big tech', 1], ['Practice board', 1]]);
  const names = (choice) => filterCompanies(list, choice).map((c) => c.name);
  assert.deepEqual(names({ q: ' ZE ' }), ['Zed']);
  assert.deepEqual(names({ system: 'workday' }), ['Mine']);
  assert.deepEqual(names({ status: 'off' }), ['Bank']);
  assert.deepEqual(names({}), ['Zed', 'Mine', 'Practice', 'Bank']);
  assert.equal(systemName('oracle'), 'Oracle Recruiting');
});

test('patterns: broken ones are explained, Python-only ones are left to the server', () => {
  for (const good of ['\\bSDE[ -]?(2|II)\\b', '(?i)backend', '(?P<a>x)', 'a{2,3}', 'a++', '(?:x|y)', '(?<!no )go']) assert.equal(patternProblem(good), '', good);
  assert.match(patternProblem('(java'), /“\(java” is not a valid pattern \(.+\)/);
  assert.match(patternProblem('[a-'), /not a valid pattern/);
});

test('the filters in one sentence', () => {
  assert.equal(filterSummary(defaults),
    'Keeps jobs anywhere. Leaves out: junior and intern, staff and above, manager and other kinds of work (frontend, mobile, QA, data).');
  const text = filterSummary({ ...defaults, locations: ['Bengaluru', 'Pune'], allow_remote: false, min_base_pay: 2800000, max_years_required: 5, posted_within_days: 1,
    allow_junior: true, allow_staff: true, allow_managers: true, allow_other_disciplines: true, require_role_word: true, title_exclude: ['java'], title_exclude_patterns: ['x', ''], title_include_patterns: ['y'] });
  assert.equal(text, 'Keeps jobs in Bengaluru or Pune, not remote; paying at least INR 28,00,000 a year or listing no pay; asking for 5 years of experience at most; '
    + 'posted in the last 1 day; whose title names backend, platform, infrastructure, SRE, DevOps or cloud work. Skips titles with java or x. '
    + 'Titles that match your “always keep” patterns skip the title rules.');
});
