// BidLens 결과 페이지: 저장된 data/result.json 을 표시만 한다 (분석 실행 없음).
'use strict';

// 상태·검증 배지는 색만이 아니라 글머리 기호와 글자로도 구분한다.
const STATUS = { required: '● 필수', conditional: '◐ 조건부', recommended: '○ 권장', unclear: '? 불명확' };
const VERIF = { verified: '✓ 검증됨', failed: '✕ 검증 실패', unchecked: '– 미확인' };
const PIPE = [
  ['수집', '규칙(Python)', '공고 원문을 불러옵니다.'],
  ['파싱', '규칙(Python)', '본문을 chunk로 나눕니다.'],
  ['판단 모델 필터', '모델', '관련 chunk만 고릅니다.'],
  ['LLM 추출', '모델', '참여자격·제출서류를 뽑습니다.'],
  ['근거 검증', '규칙(Python)', '인용문이 원문에 있는지 문자열로 대조합니다.'],
  ['결과', '규칙(Python)', '검증 상태와 함께 JSON으로 저장합니다.'],
];
const $ = (id) => document.getElementById(id);

// 모든 값은 textContent 로만 넣는다 (innerHTML 사용 안 함).
function el(tag, text, cls) {
  const e = document.createElement(tag);
  if (text !== undefined && text !== null && text !== '') e.textContent = String(text);
  if (cls) e.className = cls;
  return e;
}
const has = (v) => v !== undefined && v !== null && v !== '';
const isNum = (v) => typeof v === 'number' && isFinite(v);
const num = (v, d) => (isNum(v) ? v.toFixed(d) : '-');
const list = (v) => (Array.isArray(v) ? v.filter(Boolean) : []);

function renderNotice(n) {
  const card = $('notice');
  card.replaceChildren();
  if (!n) return;
  const h2 = el('h2', has(n.title) ? n.title : '(제목 없음)');
  if (has(n.title)) h2.title = n.title;
  card.append(h2);
  const dl = el('dl');
  [['기관', n.agency], ['공고번호', n.notice_no], ['게시일', n.posted], ['마감', n.deadline]].forEach(([k, v]) => {
    if (has(v)) dl.append(el('dt', k), el('dd', v));
  });
  if (has(n.source_url)) {
    const dd = el('dd');
    if (/^https?:\/\//i.test(n.source_url)) { // http(s) 주소만 링크로 만든다.
      const a = el('a', '원문 보기');
      a.href = n.source_url; a.target = '_blank'; a.rel = 'noopener noreferrer';
      dd.append(a);
    } else dd.textContent = n.source_url;
    dl.append(el('dt', '출처'), dd);
  }
  card.append(dl);
}

function renderBanner(run) {
  if (!run || run.gold_status !== 'draft') return;
  const n = `공고 ${has(run.n_notices) ? run.n_notices : '?'}건, 정답 ${has(run.n_gold) ? run.n_gold : '?'}개 기준`;
  const b = $('banner');
  const btn = el('button', '자세히');
  const more = el('p', `정답셋이 아직 사람의 검토 전(draft)이라 정확도는 잠정치입니다. ${n}.`, 'more');
  more.id = 'banner-more';
  more.hidden = true;
  btn.type = 'button';
  btn.setAttribute('aria-expanded', 'false');
  btn.setAttribute('aria-controls', 'banner-more');
  btn.addEventListener('click', () => {
    more.hidden = !more.hidden;
    btn.setAttribute('aria-expanded', String(!more.hidden));
  });
  b.replaceChildren(el('span', `정답셋 검토 전(draft): 정확도는 잠정치입니다. ${n}.`), btn, more);
  b.hidden = false;
}

// 최고 F1 방식 (없으면 null)
function bestOf(exps) {
  const c = exps.filter((x) => isNum(x.f1));
  return c.length ? c.reduce((a, b) => (b.f1 > a.f1 ? b : a)) : null;
}

function renderMetrics(d) {
  const quals = list(d.qualifications), docs = list(d.documents);
  const all = quals.concat(docs);
  const ver = all.filter((i) => i.verification === 'verified').length;
  const best = bestOf(list(d.experiments));
  const cells = [
    [quals.length, '개', '참여자격 항목'],
    [docs.length, '개', '제출서류 항목'],
    [all.length ? Math.round((ver / all.length) * 100) : '-', all.length ? '%' : '', `검증된 비율 (${ver}/${all.length})`],
    [best && isNum(best.seconds_total) ? best.seconds_total.toFixed(1) : '-', best && isNum(best.seconds_total) ? '초' : '',
      best ? `최고 F1 방식(${best.variant || '?'}) 총 시간` : '최고 F1 방식 총 시간'],
  ];
  const box = $('metrics');
  box.replaceChildren();
  cells.forEach(([v, u, label]) => {
    const m = el('div', null, 'metric');
    const n = el('span', v, 'num');
    if (u) n.append(el('span', u, 'unit'));
    m.append(n, el('span', label, 'lbl'));
    box.append(m);
  });
}

function itemCard(it, nameKey) {
  const failed = it.verification === 'failed';
  const v = VERIF[it.verification] ? it.verification : 'unchecked';
  const card = el('article', null, 'card item' + (failed ? ' failed' : ''));
  card.append(el('h3', has(it[nameKey]) ? it[nameKey] : '(이름 없음)'));
  const badges = el('div', null, 'badges');
  const s = STATUS[it.status] ? it.status : 'unclear';
  badges.append(el('span', STATUS[s], 'badge st st-' + s), el('span', VERIF[v], 'badge v-' + v));
  if (has(it.submitted_by)) badges.append(el('span', '제출 주체: ' + it.submitted_by, 'badge st'));
  card.append(badges);
  if (failed) card.append(el('p', '경고: 원문 인용을 확인하지 못했습니다. 이 항목은 신뢰하지 마세요.', 'warn'));
  if (has(it.quote)) card.append(el('blockquote', it.quote));
  if (has(it.location)) card.append(el('p', '위치: ' + it.location, 'loc'));
  return card;
}

function renderItems(panel, items, nameKey, emptyMsg) {
  panel.replaceChildren();
  const arr = list(items);
  if (!arr.length) { panel.append(el('p', emptyMsg, 'muted')); return; }
  const nFail = arr.filter((i) => i.verification === 'failed').length;
  if (nFail) panel.append(el('p', `경고: 검증 실패 ${nFail}건이 있습니다.`, 'warn'));
  // 검증 실패 항목을 맨 위에 둔다.
  arr.sort((a, b) => (b.verification === 'failed') - (a.verification === 'failed'))
    .forEach((i) => panel.append(itemCard(i, nameKey)));
}

// 막대 그래프: 값/최대값 비율로 너비를 정한다.
function barChart(title, exps, key, max, fmt, alt) {
  const card = el('div', null, 'card');
  card.append(el('h3', title));
  const bars = el('div', null, 'bars');
  exps.forEach((x) => {
    const v = x[key];
    bars.append(el('span', x.variant || '?', 'k'));
    const track = el('div', null, 'track');
    const bar = el('div', null, 'bar' + (alt ? ' alt' : ''));
    bar.style.width = isNum(v) && max > 0 ? (v / max) * 100 + '%' : '0';
    track.append(bar, el('span', fmt(v), 'val'));
    bars.append(track);
  });
  card.append(bars);
  return card;
}

function renderExperiments(panel, exps) {
  panel.replaceChildren();
  const arr = list(exps);
  if (!arr.length) { panel.append(el('p', '실험 결과가 없습니다.', 'muted')); return; }
  const best = bestOf(arr);
  const wrap = el('div', null, 'tablewrap');
  const table = el('table');
  table.append(el('caption', '방식별 실험 비교'));
  const head = el('tr');
  ['방식', '입력 chunk', '정밀도', '재현율', 'F1', '후보 재현율', '총 시간(초)', '추정 비용(USD)']
    .forEach((h) => { const th = el('th', h); th.scope = 'col'; head.append(th); });
  const thead = el('thead');
  thead.append(head);
  const body = el('tbody');
  arr.forEach((x) => {
    const tr = el('tr', null, x === best ? 'best' : '');
    const first = el('td', [x.variant, x.label].filter(has).join(' ') || '-');
    if (x === best) first.append(el('span', '최고 F1', 'tag'));
    tr.append(first);
    [has(x.chunks_in) && has(x.chunks_total) ? `${x.chunks_in} / ${x.chunks_total}` : '-',
      num(x.precision, 2), num(x.recall, 2), num(x.f1, 2), num(x.candidate_recall, 2),
      num(x.seconds_total, 1), num(x.cost_usd, 4)].forEach((c) => tr.append(el('td', c)));
    body.append(tr);
  });
  table.append(thead, body);
  wrap.append(table);
  panel.append(wrap, el('p', '비용은 토큰 수 × 공시 단가로 계산한 추정치입니다.', 'note'));

  const maxSec = Math.max(0, ...arr.map((x) => (isNum(x.seconds_total) ? x.seconds_total : 0)));
  const charts = el('div', null, 'charts');
  charts.append(
    barChart('총 시간(초), 짧을수록 좋음', arr, 'seconds_total', maxSec, (v) => num(v, 1), true),
    barChart('F1, 높을수록 좋음', arr, 'f1', 1, (v) => num(v, 2), false));
  panel.append(charts);
}

function renderNotes(run, notes) {
  const body = $('notes-body');
  body.replaceChildren();
  const r = run || {};
  const dl = el('dl', null, 'card kv');
  [['판단 모델(필터)', r.filter_model], ['추출 모델(LLM)', r.llm_model], ['방식', r.variant_label], ['생성 시각', r.generated_at]]
    .forEach(([k, v]) => { if (has(v)) dl.append(el('dt', k), el('dd', v)); });
  if (dl.children.length) body.append(dl);
  body.append(el('h3', '한계와 메모'));
  const items = list(notes);
  if (!items.length) { body.append(el('p', '기록된 메모가 없습니다.', 'muted')); return; }
  const ul = el('ul', null, 'notes');
  items.forEach((n) => ul.append(el('li', n)));
  body.append(ul);
}

function renderPipeline() {
  const ol = document.querySelector('.pipe');
  PIPE.forEach(([name, kind, desc]) => {
    const li = el('li');
    li.append(el('b', name), el('span', kind, 'kind ' + (kind === '모델' ? 'model' : 'rules')), el('p', desc));
    ol.append(li);
  });
}

function setupTabs() {
  const tabs = Array.from(document.querySelectorAll('[role=tab]'));
  const select = (t, focus) => {
    tabs.forEach((x) => {
      const on = x === t;
      x.setAttribute('aria-selected', on);
      x.tabIndex = on ? 0 : -1;
      $(x.getAttribute('aria-controls')).hidden = !on;
    });
    if (focus) t.focus();
  };
  tabs.forEach((t, i) => {
    t.addEventListener('click', () => select(t));
    t.addEventListener('keydown', (e) => {
      const j = { ArrowRight: (i + 1) % tabs.length, ArrowLeft: (i - 1 + tabs.length) % tabs.length, Home: 0, End: tabs.length - 1 }[e.key];
      if (j !== undefined) { e.preventDefault(); select(tabs[j], true); }
    });
  });
}

async function main() {
  let data;
  try {
    const res = await fetch('data/result.json', { cache: 'no-cache' });
    if (!res.ok) throw new Error('HTTP ' + res.status);
    data = await res.json();
    if (!data || typeof data !== 'object') throw new Error('invalid');
  } catch (e) {
    $('loading').hidden = true;
    $('empty').hidden = false;
    return;
  }
  renderNotice(data.notice);
  renderBanner(data.run);
  renderMetrics(data);
  renderItems($('panel-qual'), data.qualifications, 'item', '참여자격 항목이 없습니다.');
  renderItems($('panel-docs'), data.documents, 'name', '제출서류 항목이 없습니다.');
  renderExperiments($('panel-exp'), data.experiments);
  renderNotes(data.run, data.notes);
  renderPipeline();
  setupTabs();
  $('loading').hidden = true;
  $('result').hidden = false;
}
main();
