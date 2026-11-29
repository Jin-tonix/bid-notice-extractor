// BidLens 결과 페이지: 저장된 data/result.json 을 표시만 한다 (분석 실행 없음).
'use strict';

const STATUS = { required: '필수', conditional: '조건부', recommended: '권장', unclear: '불명확' };
const VERIF = { verified: '검증됨', failed: '검증 실패', unchecked: '미확인' };
const $ = (id) => document.getElementById(id);

// 모든 값은 textContent 로만 넣는다 (innerHTML 사용 안 함).
function el(tag, text, cls) {
  const e = document.createElement(tag);
  if (text !== undefined && text !== null && text !== '') e.textContent = String(text);
  if (cls) e.className = cls;
  return e;
}
const has = (v) => v !== undefined && v !== null && v !== '';
const num = (v, d) => (typeof v === 'number' && isFinite(v) ? v.toFixed(d) : '-');
const list = (v) => (Array.isArray(v) ? v : []);

function renderNotice(n) {
  const card = $('notice');
  card.replaceChildren();
  if (!n) return;
  card.append(el('h2', has(n.title) ? n.title : '(제목 없음)'));
  const dl = el('dl');
  [['기관', n.agency], ['공고번호', n.notice_no], ['게시일', n.posted], ['마감', n.deadline]].forEach(([k, v]) => {
    if (!has(v)) return;
    dl.append(el('dt', k), el('dd', v));
  });
  if (has(n.source_url)) {
    const dd = el('dd');
    const a = el('a', '원문 보기');
    // http(s) 주소만 링크로 만든다.
    if (/^https?:\/\//i.test(n.source_url)) {
      a.href = n.source_url; a.target = '_blank'; a.rel = 'noopener noreferrer';
      dd.append(a);
    } else dd.textContent = n.source_url;
    dl.append(el('dt', '출처'), dd);
  }
  card.append(dl);
}

function renderBanner(run) {
  const b = $('banner');
  if (!run || run.gold_status !== 'draft') return;
  b.textContent = `정답셋이 아직 사람의 검토 전(draft)이라 정확도는 잠정치입니다. 공고 ${has(run.n_notices) ? run.n_notices : '?'}건, 정답 ${has(run.n_gold) ? run.n_gold : '?'}개 기준.`;
  b.hidden = false;
}

function itemCard(it, nameKey) {
  const failed = it.verification === 'failed';
  const card = el('article', null, 'card' + (failed ? ' failed' : ''));
  card.append(el('h3', has(it[nameKey]) ? it[nameKey] : '(이름 없음)'));
  card.append(el('span', STATUS[it.status] || '불명확', 'badge st'));
  const v = VERIF[it.verification] ? it.verification : 'unchecked';
  card.append(el('span', VERIF[v], 'badge v-' + v));
  if (has(it.submitted_by)) card.append(el('span', '제출 주체: ' + it.submitted_by, 'badge st'));
  if (failed) card.append(el('p', '경고: 원문 인용을 확인하지 못했습니다. 이 항목은 신뢰하지 마세요.', 'warn'));
  if (has(it.quote)) card.append(el('blockquote', it.quote));
  if (has(it.location)) card.append(el('p', '위치: ' + it.location, 'loc'));
  return card;
}

function renderItems(panel, items, nameKey, emptyMsg) {
  panel.replaceChildren();
  const arr = list(items);
  if (!arr.length) { panel.append(el('p', emptyMsg, 'muted')); return; }
  const nFail = arr.filter((i) => i && i.verification === 'failed').length;
  if (nFail) panel.append(el('p', `경고: 검증 실패 ${nFail}건이 있습니다.`, 'warn'));
  // 검증 실패 항목을 맨 위에 둔다.
  const sorted = arr.filter(Boolean).sort((a, b) => (b.verification === 'failed') - (a.verification === 'failed'));
  sorted.forEach((i) => panel.append(itemCard(i, nameKey)));
}

function renderExperiments(panel, exps) {
  panel.replaceChildren();
  const arr = list(exps);
  if (!arr.length) { panel.append(el('p', '실험 결과가 없습니다.', 'muted')); return; }
  const wrap = el('div', null, 'tablewrap');
  const table = el('table');
  table.append(el('caption', '방식별 실험 비교', 'muted'));
  const head = el('tr');
  ['방식', '입력 chunk', '정밀도', '재현율', 'F1', '후보 재현율', '총 시간(초)', '추정 비용(USD)']
    .forEach((h) => { const th = el('th', h); th.scope = 'col'; head.append(th); });
  const thead = el('thead');
  thead.append(head);
  table.append(thead);
  const body = el('tbody');
  arr.forEach((x) => {
    const tr = el('tr');
    const label = [x.variant, x.label].filter(has).join(' ') || '-';
    const chunks = has(x.chunks_in) && has(x.chunks_total) ? `${x.chunks_in} / ${x.chunks_total}` : '-';
    [label, chunks, num(x.precision, 2), num(x.recall, 2), num(x.f1, 2),
     num(x.candidate_recall, 2), num(x.seconds_total, 1), num(x.cost_usd, 4)]
      .forEach((c) => tr.append(el('td', c)));
    body.append(tr);
  });
  table.append(body);
  wrap.append(table);
  panel.append(wrap);
  panel.append(el('p', '비용은 토큰 수 × 공시 단가로 계산한 추정치입니다.', 'muted'));

  // 총 시간 막대 (CSS 너비)
  const max = Math.max(...arr.map((x) => (typeof x.seconds_total === 'number' ? x.seconds_total : 0)), 0);
  panel.append(el('h3', '방식별 총 시간(초)'));
  const bars = el('div', null, 'bars');
  arr.forEach((x) => {
    const s = typeof x.seconds_total === 'number' ? x.seconds_total : null;
    bars.append(el('span', `${x.variant || '?'} · ${num(s, 1)}초`));
    const bar = el('div', null, 'bar');
    bar.style.width = s !== null && max > 0 ? (s / max * 100) + '%' : '2px';
    bar.setAttribute('role', 'img');
    bar.setAttribute('aria-label', `${x.variant || '?'} ${num(s, 1)}초`);
    bars.append(bar);
  });
  panel.append(bars);
}

function renderNotes(panel, run, notes) {
  panel.replaceChildren();
  const r = run || {};
  const dl = el('dl', null, 'card');
  [['사용 모델', r.llm_model], ['필터 모델', r.filter_model], ['방식', r.variant_label], ['생성 시각', r.generated_at]]
    .forEach(([k, v]) => { if (has(v)) dl.append(el('dt', k), el('dd', v)); });
  panel.append(dl);
  panel.append(el('h3', '방법·한계'));
  const ul = el('ul');
  list(notes).forEach((n) => ul.append(el('li', n)));
  panel.append(ul.children.length ? ul : el('p', '기록된 메모가 없습니다.', 'muted'));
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
      const k = e.key;
      let j = null;
      if (k === 'ArrowRight') j = (i + 1) % tabs.length;
      else if (k === 'ArrowLeft') j = (i - 1 + tabs.length) % tabs.length;
      else if (k === 'Home') j = 0;
      else if (k === 'End') j = tabs.length - 1;
      if (j !== null) { e.preventDefault(); select(tabs[j], true); }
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
  renderItems($('panel-qual'), data.qualifications, 'item', '참여자격 항목이 없습니다.');
  renderItems($('panel-docs'), data.documents, 'name', '제출서류 항목이 없습니다.');
  renderExperiments($('panel-exp'), data.experiments);
  renderNotes($('panel-notes'), data.run, data.notes);
  setupTabs();
  $('loading').hidden = true;
  $('result').hidden = false;
}
main();
