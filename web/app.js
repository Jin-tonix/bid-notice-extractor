// BidLens 화면: 라이브 분석(POST /api/analyze)과 저장된 결과(data/result.json)를 같은 카드 UI로 보여준다.
// 모든 서버·파일 값은 textContent 로만 넣는다 (innerHTML 사용 안 함).
'use strict';

const $ = (id) => document.getElementById(id);
const TABS = [['qual', '참여자격'], ['docs', '제출서류'], ['cond', '기타 조건'], ['contact', '문의처'], ['issues', '처리 문제'], ['rec', '저장된 결과']];
const STATUS = { required: ['●', '필수'], conditional: ['◐', '조건부'], recommended: ['○', '권장'], unclear: ['?', '불명확'] };
const VERIF = { verified: ['✓', '검증됨'], failed: ['✕', '검증 실패'], unchecked: ['–', '미확인'] };
const STAGE = { bid_submission: '입찰 제출', awardee_only: '낙찰자만/요청 시', contract_execution: '계약 단계', unclear: '불명확' };
// 서버가 실제로 끝낸 단계만 바뀐다(이름은 src/pipeline.py 의 단계 이름과 같다)
const PIPE = [['fetch', '공고 수집'], ['download', '첨부 다운로드'], ['parse', '파일 읽기·OCR'], ['filter', '판단 모델 필터'], ['extract', 'LLM 추출'], ['validate', '근거 검증']];
const WAIT_MS = 170000; // 함수 제한(180초)보다 조금 짧게 기다린다
const PDF_HINT = '공고 원문 PDF 주소를 직접 넣어 보세요.';
const OFF_MSG = '라이브 분석이 꺼져 있습니다. 아래 저장된 실제 결과를 보세요. 직접 분석하려면 로컬 앱에서 실행하세요.';

// 처리 문제 종류: [제목, 설명과 할 일, 심각도(err 결과 없음 / warn 일부 결과 / info 참고)]
const ISSUE = {
  login_required: ['로그인 필요', `로그인이 필요한 페이지입니다. 우회하지 않습니다. ${PDF_HINT}`, 'err'],
  access_blocked: ['접근 제한', `사이트가 자동 접근을 막았습니다. 우회하지 않습니다. ${PDF_HINT}`, 'err'],
  not_found: ['찾을 수 없음', '주소가 없거나 삭제된 공고입니다. URL 을 다시 확인하세요.', 'err'],
  network_error: ['네트워크 오류', '사이트에 연결하지 못했습니다. 잠시 후 다시 시도하세요.', 'err'],
  render_failed: ['JS 렌더링 필요', `본문을 브라우저 렌더링으로만 볼 수 있어 읽지 못했습니다. 첨부 PDF 주소를 직접 넣어 보세요.`, 'err'],
  no_attachments_found: ['첨부파일 없음', '첨부파일을 찾지 못했습니다. 본문만 분석됐거나 결과가 비었을 수 있습니다.', 'warn'],
  unsupported_format: ['지원하지 않는 형식', '읽을 수 없는 형식이라 건너뛰었습니다. 이 파일의 내용은 결과에 없습니다.', 'warn'],
  extension_mismatch: ['확장자 불일치', '확장자와 실제 형식이 달라 읽지 못했을 수 있습니다.', 'warn'],
  parse_failed: ['파싱 실패', '파일을 읽다가 오류가 나서 건너뛰었습니다. 이 파일의 내용은 결과에 없습니다.', 'warn'],
  no_text: ['텍스트 없음', '추출할 글자가 없습니다. 스캔본이나 이미지일 수 있습니다.', 'warn'],
  zip_failed: ['압축 해제 실패', '압축 파일을 열지 못했습니다. 안의 파일은 분석되지 않았습니다.', 'warn'],
  download_failed: ['다운로드 실패', '첨부파일을 내려받지 못했습니다. 이 파일은 분석되지 않았습니다.', 'warn'],
  invalid_content: ['내용 오류', '파일 내용이 올바르지 않아 건너뛰었습니다.', 'warn'],
  ocr_unavailable: ['OCR 사용 불가', '이 배포에서는 OCR 을 쓸 수 없어 스캔·이미지 파일을 건너뛰었습니다. 전체 기능은 로컬 앱에서 쓸 수 있습니다.', 'warn'],
  ocr_truncated: ['OCR 일부만 처리', 'OCR 상한 때문에 일부 페이지만 읽었습니다. 결과가 일부일 수 있습니다.', 'warn'],
  llm_chunks_truncated: ['처리량 상한', '처리량 상한으로 일부 chunk 를 분석하지 못했습니다. 결과가 일부입니다.', 'warn'],
  llm_failed: ['추출 호출 실패', '추출 모델 호출이 실패해 결과가 비었거나 일부입니다. 잠시 후 다시 시도하세요. 계속되면 서버의 모델 설정이나 크레딧을 확인해야 합니다.', 'err'],
  time_budget_exceeded: ['시간 상한', '시간 상한으로 일부 chunk 를 처리하지 못했습니다. 결과가 일부입니다.', 'warn'],
  unsupported_content: ['지원하지 않는 응답', '공고 주소가 HTML 이나 문서 파일이 아닌 내용을 돌려줬습니다. 공고 페이지 또는 PDF 주소를 넣어 보세요.', 'err'],
  server_error: ['사이트 응답 오류', '사이트가 오류를 돌려주었거나 응답이 너무 크거나 느려 중단했습니다. 잠시 후 다시 시도하세요.', 'err'],
  invalid_url: ['URL 을 쓸 수 없습니다', '공개된 http(s) 주소만 사용할 수 있습니다.', 'err'],
  chunks_truncated: ['처리량 상한', '처리량 상한으로 일부 chunk 를 분석하지 못했습니다. 결과가 일부입니다.', 'warn'],
  page_body_used: ['페이지 본문만 사용', '첨부 대신 페이지 본문만 분석했습니다. 첨부에만 있는 조건은 빠졌을 수 있습니다.', 'info'],
};
const PARTIAL = ['chunks_truncated', 'llm_chunks_truncated', 'time_budget_exceeded', 'llm_failed', 'ocr_truncated', 'ocr_unavailable'];
// 요청 자체의 오류 코드와 화면 쪽 오류(timeout, cancelled, network)
const ERR = {
  disabled: ['라이브 분석이 꺼져 있습니다', '이 서버에서는 분석을 쓸 수 없습니다. 저장된 결과를 보거나 로컬 앱에서 실행하세요.'],
  access_code_required: ['접근 코드가 필요합니다', '코드를 입력했다면 올바른지 확인하세요. 코드를 받은 곳에 문의할 수 있습니다.'],
  invalid_url: ['URL 을 쓸 수 없습니다', 'http:// 또는 https:// 로 시작하는 공개 공고 주소만 지원합니다. 주소를 다시 확인하세요.'],
  collection_failed: ['공고 원문을 가져오지 못했습니다', `원인은 처리 문제 탭에 있습니다. ${PDF_HINT}`],
  internal_error: ['서버 오류', '분석 중 서버에서 오류가 났습니다. 잠시 후 다시 시도하고, 반복되면 로컬 앱에서 실행하세요.'],
  rate_limited: ['요청이 너무 많습니다', '잠시(약 10분) 뒤에 다시 시도하세요.'],
  bad_request: ['요청 형식이 올바르지 않습니다', 'URL 을 다시 입력하고 시도하세요.'],
  network: ['서버에 연결하지 못했습니다', '네트워크를 확인하고 다시 시도하세요. 계속 안 되면 로컬 앱에서 실행하세요.'],
  timeout: ['90초 안에 응답이 없어 중단했습니다', `서버 쪽 작업은 계속될 수 있습니다. 첨부가 많은 공고라면 ${PDF_HINT}`],
  cancelled: ['분석을 취소했습니다', '서버 쪽 작업은 끝날 때까지 계속될 수 있습니다. 결과는 받지 않았습니다.'],
};
const S = { cfg: null, rec: null, live: null, errIssues: [], error: null, tab: 'rec', busy: false, ctrl: null, stop: null };

// 분석 진행: 서버가 보낸 사건만 반영한다. 모르는 값은 채우지 않는다.
function freshProgress() { return Object.fromEntries(PIPE.map(([k]) => [k, { state: 'wait', seconds: null, parts: {} }])); }
function detailText(name, parts) {
  const out = [];
  if (name === 'download') {
    if (parts.files) out.push(`파일 ${parts.files.done}/${parts.files.total} 받음`);
  } else if (name === 'parse') {
    if (parts.files) out.push(`파일 ${parts.files.done}/${parts.files.total} 읽음`);
    if (parts.ocr_calls) out.push(`OCR 호출 ${parts.ocr_calls.done}회`);
  } else if (parts.calls) {
    out.push(`${name === 'filter' ? '판단 모델' : '추출'} 호출 ${parts.calls.done}/${parts.calls.total} 끝남`);
  }
  return out.join(' · ');
}
function paintStages() {
  PIPE.forEach(([k]) => {
    const li = document.getElementById(`stg-${k}`); if (!li) return;
    const p = S.progress[k];
    li.dataset.state = p.state;
    li.querySelector('.stg-sym').textContent = { wait: '○', run: '●', done: '✓' }[p.state];
    const detail = detailText(k, p.parts);
    li.querySelector('.stg-txt').textContent = p.state === 'wait' ? '대기' : p.state === 'run' ? (detail || '진행 중') : `${p.seconds}초${detail ? ` · ${detail}` : ''}`;
  });
}
function applyEvent(e) {
  if (e.event === 'stage' && S.progress[e.name]) {
    const p = S.progress[e.name];
    p.state = e.state === 'start' ? 'run' : 'done';
    if (e.state === 'done') p.seconds = e.seconds;
    if (e.state === 'start') announce(`${PIPE.find(([k]) => k === e.name)[1]} 단계를 시작했습니다.`);
  } else if (e.event === 'progress' && S.progress[e.stage]) {
    const prev = S.progress[e.stage].parts[e.what];
    S.progress[e.stage].parts[e.what] = { done: Math.max(prev ? prev.done : 0, e.done), total: e.total }; // 이벤트가 뒤바뀌어 와도 줄어들지 않는다
  }
  paintStages();
}

function el(tag, text, cls) {
  const e = document.createElement(tag);
  if (text !== undefined && text !== null && text !== '') e.textContent = String(text);
  if (cls) e.className = cls;
  return e;
}
const miss = (v) => v === undefined || v === null || v === '' || v === 'not_found';
const val = (v) => (miss(v) ? '명시 없음' : v === 'unclear' ? '불명확' : String(v));
const list = (v) => (Array.isArray(v) ? v.filter((x) => x && typeof x === 'object') : []);
const announce = (t) => { $('live').textContent = t; };

// 배지는 색과 함께 기호와 글자를 쓴다.
function badge(map, key) {
  const [icon, text] = map[key] || ['?', val(key)];
  const b = el('span', null, `badge b-${map[key] ? key : 'none'}`);
  b.append(el('span', icon), document.createTextNode(text));
  b.firstChild.setAttribute('aria-hidden', 'true');
  return b;
}

// 세 종류 항목을 같은 카드 모양으로 바꾼다. 없는 필드는 만들어 내지 않고 '명시 없음'으로 보인다.
const NORM = {
  qual: (d) => list(d.qualifications).map((x) => ({ name: x.item, status: x.status, verification: x.verification, quote: x.quote, location: x.location, meta: [] })),
  docs: (d) => list(d.documents).map((x) => ({
    name: x.name, status: x.status, verification: x.verification, quote: x.quote, location: x.location,
    meta: [['stage', '단계', STAGE[x.stage] || val(x.stage)], ['submitted_by', '제출 주체', val(x.submitted_by)], ['method', '방식', val(x.method)]]
      .filter(([k]) => k in x).map(([, a, b]) => [a, b]),
  })),
  cond: (d) => list(d.other_conditions).map((x) => ({
    name: x.condition, verification: x.verification, quote: x.quote, location: x.location, meta: 'category' in x ? [['분류', val(x.category)]] : [],
  })),
  contact: (d) => list(d.contacts).map((x) => ({
    name: [x.organization, x.name].filter((v) => !miss(v)).join(' ') || '문의처', verification: x.verification, quote: x.quote, location: x.location,
    meta: [['전화', x.phone], ['이메일', x.email], ['용도', x.purpose], ['같은 연락처로 묶은 근거', x.count > 1 ? `${x.count}곳` : null]].filter(([, v]) => !miss(v)),
  })),
};

function copyButton(it, quoteEl) {
  const btn = el('button', '복사', 'btn copy');
  btn.type = 'button';
  btn.setAttribute('aria-label', `${val(it.name)} 근거 인용 복사`);
  btn.addEventListener('click', async () => {
    try {
      await navigator.clipboard.writeText(it.quote);
      btn.textContent = '복사됨'; announce('근거 인용을 복사했습니다.');
    } catch { // 클립보드 권한이 없으면 글자를 선택해 직접 복사하게 한다.
      const r = document.createRange(); r.selectNodeContents(quoteEl);
      getSelection().removeAllRanges(); getSelection().addRange(r);
      btn.textContent = '선택됨';
    }
    setTimeout(() => { btn.textContent = '복사'; }, 1800);
  });
  return btn;
}

function card(it, level = 'h3') {
  const failed = it.verification === 'failed';
  const a = el('article', null, failed ? 'item fail' : 'item');
  const head = el('div', null, 'item-h');
  head.append(el(level, val(it.name)));
  if (it.status !== undefined) head.append(badge(STATUS, it.status));
  head.append(badge(VERIF, it.verification || 'unchecked'));
  a.append(head);
  if (it.meta.length) {
    const m = el('p', null, 'meta');
    it.meta.forEach(([k, v]) => { const s = el('span', `${k} `); s.append(el('b', v)); m.append(s); });
    a.append(m);
  }
  const row = el('div', null, 'qrow');
  const q = el('blockquote', miss(it.quote) ? '원문 인용 없음' : it.quote, miss(it.quote) ? 'none' : '');
  row.append(q);
  if (!miss(it.quote)) row.append(copyButton(it, q));
  a.append(row);
  const loc = el('p', '위치 ', 'loc');
  loc.append(el('b', val(it.location)));
  a.append(loc);
  if (failed) a.append(el('p', '✕ 인용문이 원문과 일치하지 않았습니다. 사용하기 전에 원문에서 직접 확인하세요.', 'warnline'));
  return a;
}

function filterItems(items) {
  const q = $('q').value.trim().toLowerCase();
  const st = $('st').value;
  return items
    .filter((it) => !q || [it.name, it.quote, it.location, ...it.meta.map((m) => m[1])].join(' ').toLowerCase().includes(q))
    .filter((it) => !st || (st === 'failed' ? it.verification === 'failed' : it.status === st))
    .sort((a, b) => (b.verification === 'failed') - (a.verification === 'failed')); // 검증 실패를 먼저
}

function empty(title, body) {
  const d = el('div', null, 'empty');
  d.append(el('strong', title), document.createTextNode(body));
  return d;
}

function cards(items, emptyTitle, emptyBody, level) {
  const out = document.createDocumentFragment();
  const shown = filterItems(items);
  const nfail = shown.filter((it) => it.verification === 'failed').length;
  if (nfail) out.append(el('p', `검증 실패 ${nfail}건: 원문과 일치하지 않는 인용입니다. 맨 위에 먼저 표시했습니다.`, 'callout bad'));
  if (!items.length) out.append(empty(emptyTitle, emptyBody));
  else if (!shown.length) out.append(empty('조건에 맞는 항목이 없습니다', '검색어나 상태 필터를 바꿔 보세요.'));
  shown.forEach((it) => out.append(card(it, level)));
  return out;
}

function issueGroups(issues) {
  const q = $('q').value.trim().toLowerCase();
  const by = new Map();
  issues.filter((i) => !q || JSON.stringify(i).toLowerCase().includes(q)).forEach((i) => {
    const k = i.kind || 'unknown';
    by.set(k, (by.get(k) || []).concat(i));
  });
  const out = document.createDocumentFragment();
  [...by].forEach(([kind, rows]) => {
    const [title, why, sev] = ISSUE[kind] || [kind, '이 종류의 문제는 아직 설명이 없습니다. 아래 메시지를 확인하세요.', 'warn'];
    const g = el('section', null, `grp ${sev}`);
    g.append(el('h3', `${title} (${rows.length}건)`), el('p', why, 'why'));
    const ul = el('ul');
    rows.forEach((r) => {
      const li = el('li');
      li.append(el('b', miss(r.subject) ? '(파일 지정 없음)' : r.subject));
      if (!miss(r.message)) li.append(el('span', `  ${r.message}`));
      ul.append(li);
    });
    g.append(ul);
    out.append(g);
  });
  return out;
}

const pct = (v) => (typeof v === 'number' ? `${(v * 100).toFixed(1)}%` : '-');
const fix = (v, d) => (typeof v === 'number' ? v.toFixed(d) : '-');

function recorded(r) {
  const out = document.createDocumentFragment();
  const run = r.run || {};
  if (run.gold_status === 'draft') {
    out.append(el('p', '정답셋이 아직 사람의 검토 전(draft)이라 아래 정확도 숫자는 잠정치입니다.', 'callout'));
  }
  const dl = el('dl', null, 'run');
  [['변형', run.variant_label], ['LLM', run.llm_model], ['필터', run.filter_model], ['공고 수', run.n_notices], ['정답 수', run.n_gold], ['생성일', run.generated_at]].forEach(([k, v]) => {
    const d = el('div'); d.append(el('dt', k), el('dd', val(v))); dl.append(d);
  });
  out.append(dl);
  const n = r.notice || {};
  if (n.title) out.append(el('h3', `${n.title} (${val(n.agency)}, ${val(n.notice_no)})`, 'sec'));
  [['참여자격', 'qual'], ['제출서류', 'docs'], ['문의처', 'contact']].forEach(([title, key]) => {
    out.append(el('h3', title, 'sec'));
    out.append(cards(NORM[key](r), `${title}이 저장돼 있지 않습니다`, '저장된 결과에 이 항목이 없습니다.', 'h4'));
  });
  const ex = list(r.experiments);
  if (ex.length) {
    out.append(el('h3', '실험 비교', 'sec'));
    const wrap = el('div', null, 'tw'); wrap.tabIndex = 0; wrap.setAttribute('role', 'region'); wrap.setAttribute('aria-label', '실험 비교 표');
    const t = el('table');
    t.append(el('caption', `공고 ${val(run.n_notices)}건, 정답 ${val(run.n_gold)}개 기준${run.gold_status === 'draft' ? ' (잠정치)' : ''}`));
    const hr = el('tr');
    ['변형', '임계값', 'chunk', '정밀도', '재현율', 'F1', '후보 재현율', '시간(초)', '비용($)'].forEach((h) => { const c = el('th', h); c.scope = 'col'; hr.append(c); });
    const th = el('thead'); th.append(hr); t.append(th);
    const tb = el('tbody');
    ex.forEach((e) => {
      const tr = el('tr');
      [val(e.label || e.variant), fix(e.threshold, 2), `${val(e.chunks_in)}/${val(e.chunks_total)}`, pct(e.precision), pct(e.recall), fix(e.f1, 3), pct(e.candidate_recall), fix(e.seconds_total, 1), fix(e.cost_usd, 4)]
        .forEach((v) => tr.append(el('td', v)));
      tb.append(tr);
    });
    t.append(tb); wrap.append(t); out.append(wrap);
  }
  if (r.notes.length) {
    out.append(el('h3', '방법과 한계', 'sec'));
    const ul = el('ul', null, 'notes');
    r.notes.forEach((x) => ul.append(el('li', x)));
    out.append(ul);
  }
  return out;
}

// 화면 그리기
function issues() { return S.live ? list(S.live.issues) : S.errIssues; }

function renderTabs() {
  const counts = {
    qual: S.live && list(S.live.qualifications).length, docs: S.live && list(S.live.documents).length,
    cond: S.live && list(S.live.other_conditions).length, contact: S.live && list(S.live.contacts).length, issues: S.live || S.errIssues.length ? issues().length : null,
  };
  [...$('tabs').children].forEach((b) => {
    const id = b.dataset.id;
    const on = id === S.tab;
    b.setAttribute('aria-selected', on);
    b.tabIndex = on ? 0 : -1;
    const n = b.querySelector('.n');
    const c = counts[id];
    n.hidden = c === null || c === undefined || c === false;
    if (!n.hidden) { n.textContent = c; n.className = id === 'issues' && c ? 'n hot' : 'n'; }
  });
}

function renderPanel() {
  const p = $('panel');
  p.replaceChildren();
  p.setAttribute('aria-labelledby', `tab-${S.tab}`);
  $('st').hidden = !['qual', 'docs', 'rec'].includes(S.tab);
  const cur = S.tab === 'rec' || !S.live ? S.rec : S.live;
  $('dl-json').disabled = $('dl-csv').disabled = !cur;
  if (S.tab === 'rec') {
    p.append(S.rec ? recorded(S.rec) : empty('저장된 결과를 불러오지 못했습니다', 'data/result.json 을 찾을 수 없습니다.'));
  } else if (S.tab === 'issues') {
    p.append(issues().length ? issueGroups(issues()) : empty('처리 문제가 없습니다', S.live ? '건너뛰거나 실패한 파일이 보고되지 않았습니다.' : '분석을 실행하면 건너뛴 파일과 실패 원인이 여기에 나옵니다.'));
  } else if (!S.live) {
    p.append(empty('아직 분석한 결과가 없습니다', '공고 URL 을 넣고 분석 시작을 누르세요. 저장된 실제 결과는 저장된 결과 탭에서 볼 수 있습니다.'));
  } else {
    const name = TABS.find((t) => t[0] === S.tab)[1];
    const hint = issues().length ? '처리 문제 탭에서 건너뛴 파일이 있는지 확인하세요.' : '공고에 해당 내용이 없거나 추출하지 못했습니다.';
    p.append(cards(NORM[S.tab](S.live), `${name}이 추출되지 않았습니다`, hint, 'h3'));
  }
}

function renderReport() {
  const d = S.live;
  $('report').hidden = !d || S.busy;
  if (!d) return;
  const n = d.notice || {};
  const card = $('notice'), dl = el('dl');
  card.replaceChildren(el('h2', val(n.title)));
  card.firstChild.tabIndex = -1;
  const m = d.models || {};
  [['기관', n.agency], ['공고번호', n.notice_no], ['게시', n.posted], ['마감', n.deadline], ['첨부', typeof n.attachments === 'number' ? `${n.attachments}개` : undefined],
    ['분석 방식', d.adapter], ['LLM', m.llm], ['필터', m.filter]].forEach(([k, v]) => { const r = el('div'); r.append(el('dt', k), el('dd', val(v))); dl.append(r); });
  card.append(dl);
  const all = [...NORM.qual(d), ...NORM.docs(d), ...NORM.cond(d)];
  const ok = all.filter((x) => x.verification === 'verified').length;
  const c = d.counts || {};
  const chips = [[NORM.qual(d).length, '참여자격'], [NORM.docs(d).length, '제출서류'], [NORM.cond(d).length, '기타 조건'],
    [all.length ? `${ok}/${all.length}` : '-', '검증됨'], [typeof d.seconds === 'number' ? d.seconds.toFixed(1) : '-', '초'],
    [`${val(c.chunks_to_llm)}/${val(c.chunks_total)}`, 'chunk를 LLM에 전달']];
  const sum = $('sum');
  sum.replaceChildren();
  chips.forEach(([b, t]) => { const li = el('li'); li.append(el('b', b), document.createTextNode(t)); sum.append(li); });
  const partial = list(d.issues).filter((i) => PARTIAL.includes(i.kind)).length;
  if (partial) sum.append(el('li', `일부 결과일 수 있음: 건너뛴 항목 ${partial}건`, 'warn'));
}

function renderState() {
  const s = $('state');
  s.replaceChildren();
  $('bar').hidden = $('panel').hidden = S.busy;
  if (S.busy) {
    const box = el('section', null, 'state-box');
    const ind = el('div', null, 'ind'); ind.setAttribute('role', 'progressbar'); ind.setAttribute('aria-label', '분석 중, 진행률은 알 수 없음');
    const p = el('p', '경과 '); p.append(el('b', '0'), document.createTextNode('초. 공고에 따라 1~2분 걸리고 최대 3분까지 기다립니다.'));
    p.querySelector('b').id = 'elapsed';
    const ol = el('ol', null, 'stages'); ol.setAttribute('aria-label', '처리 단계');
    PIPE.forEach(([k, label]) => {
      const li = el('li', null, 'stg'); li.id = `stg-${k}`;
      li.append(el('span', '○', 'stg-sym'), el('b', label, 'stg-name'), el('span', '대기', 'stg-txt'));
      ol.append(li);
    });
    const cancel = el('button', '분석 취소', 'btn'); cancel.type = 'button'; cancel.id = 'cancel';
    cancel.addEventListener('click', () => { S.stop = 'cancel'; S.ctrl.abort(); });
    box.append(el('h2', '분석하는 중입니다'), ind, p, ol, el('p', '각 단계는 서버가 실제로 끝낸 때에만 바뀝니다. 진행률(%)은 알 수 없는 단계가 있어 표시하지 않습니다.', 'stages-note'), cancel);
    s.append(box);
    paintStages();
    return;
  }
  if (!S.error) return;
  const [title, body] = ERR[S.error.code] || ERR.internal_error;
  const box = el('section', null, S.error.code === 'cancelled' ? 'state-box' : 'state-box bad');
  box.setAttribute('role', 'alert'); box.tabIndex = -1; box.id = 'errbox';
  box.append(el('h2', title), el('p', body));
  if (!miss(S.error.message)) box.append(el('p', `서버 메시지: ${S.error.message}`, 'meta'));
  if (S.errIssues.length) box.append(el('p', `처리 문제 ${S.errIssues.length}건은 처리 문제 탭에서 확인하세요.`));
  s.append(box);
}

function render() { renderState(); renderReport(); renderTabs(); renderPanel(); }
function select(id) { S.tab = id; $('q').value = ''; $('st').value = ''; renderTabs(); renderPanel(); }

function buildTabs() {
  const tabs = $('tabs');
  TABS.forEach(([id, name]) => {
    const b = el('button', name); b.type = 'button'; b.id = `tab-${id}`; b.dataset.id = id;
    b.setAttribute('role', 'tab'); b.setAttribute('aria-controls', 'panel');
    b.append(el('span', '0', 'n'));
    b.addEventListener('click', () => select(id));
    tabs.append(b);
  });
  tabs.addEventListener('keydown', (e) => { // 화살표, Home, End 로 탭 이동
    const bs = [...tabs.children], i = bs.indexOf(document.activeElement);
    const to = { ArrowRight: (i + 1) % bs.length, ArrowLeft: (i - 1 + bs.length) % bs.length, Home: 0, End: bs.length - 1 }[e.key];
    if (i < 0 || to === undefined) return;
    e.preventDefault(); select(bs[to].dataset.id); bs[to].focus();
  });
}

// 내려받기: 현재 보는 결과를 JSON 또는 CSV(엑셀용 BOM 포함)로 저장한다.
function download(kind) {
  const d = S.tab === 'rec' || !S.live ? S.rec : S.live;
  if (!d) return;
  const safe = (v) => { const s = miss(v) ? '' : String(v); return /^[=+\-@\t\r]/.test(s) ? `'${s}` : s; }; // 엑셀 수식 실행 방지
  let body, type;
  if (kind === 'json') { body = JSON.stringify(d, null, 2); type = 'application/json'; } else {
    const rows = [['구분', '항목', '상태', '단계', '제출 주체', '방식', '분류', '검증', '근거 인용', '위치', '전화', '이메일']];
    list(d.qualifications).forEach((x) => rows.push(['참여자격', x.item, x.status, '', '', '', '', x.verification, x.quote, x.location]));
    list(d.documents).forEach((x) => rows.push(['제출서류', x.name, x.status, x.stage, x.submitted_by, x.method, '', x.verification, x.quote, x.location]));
    list(d.other_conditions).forEach((x) => rows.push(['기타 조건', x.condition, '', '', '', '', x.category, x.verification, x.quote, x.location]));
    list(d.contacts).forEach((x) => rows.push(['문의처', [x.organization, x.name].filter((v) => !miss(v)).join(' '), '', '', '', '', x.purpose, x.verification, x.quote, x.location, x.phone, x.email]));
    body = '﻿' + rows.map((r) => r.map((c) => `"${safe(c).replace(/"/g, '""')}"`).join(',')).join('\r\n');
    type = 'text/csv;charset=utf-8';
  }
  const a = el('a'); a.href = URL.createObjectURL(new Blob([body], { type }));
  a.download = `bidlens-${d === S.live ? 'live' : 'recorded'}-${new Date().toISOString().slice(0, 10)}.${kind}`;
  document.body.append(a); a.click(); a.remove();
  setTimeout(() => URL.revokeObjectURL(a.href), 1000);
}

// 분석 요청
function formMsg(text, field) {
  const m = $('msg'); m.hidden = !text; m.textContent = text || '';
  $('url').removeAttribute('aria-invalid'); $('code').removeAttribute('aria-invalid');
  if (field) { field.setAttribute('aria-invalid', 'true'); field.focus(); }
}
function validUrl(u) { try { return ['http:', 'https:'].includes(new URL(u).protocol); } catch { return false; } }

function lockForm(lock) {
  ['url', 'code', 'go'].forEach((id) => { $(id).disabled = lock; });
  document.querySelectorAll('.chip').forEach((c) => { c.disabled = lock; });
  $('go').textContent = S.busy ? '분석 중…' : '분석 시작';
}

function applyCfg() {
  const on = !!(S.cfg && S.cfg.enabled === true);
  $('codeWrap').hidden = !(on && S.cfg.needs_code);
  $('reason').hidden = on; $('reason').textContent = on ? '' : OFF_MSG;
  $('note').hidden = !on;
  lockForm(!on);
}

// 한 줄에 JSON 하나씩 오는 응답을 읽는다. 마지막 'result' 줄을 돌려주고, 그 전의 줄은 진행 상황으로 반영한다.
async function readStream(stream) {
  const reader = stream.getReader(), dec = new TextDecoder();
  let buf = '', result = null;
  const handle = (line) => {
    if (!line.trim()) return;
    let e; try { e = JSON.parse(line); } catch { return; }
    if (e.event === 'result') result = e; else applyEvent(e);
  };
  for (;;) {
    const { done, value } = await reader.read();
    if (done) break;
    buf += dec.decode(value, { stream: true });
    let i;
    while ((i = buf.indexOf('\n')) >= 0) { handle(buf.slice(0, i)); buf = buf.slice(i + 1); }
  }
  handle(buf + dec.decode());
  return result;
}

async function analyze(ev) {
  ev.preventDefault();
  if (S.busy) return;
  const url = $('url').value.trim();
  if (!validUrl(url)) return formMsg('http:// 또는 https:// 로 시작하는 공고 URL 을 입력하세요.', $('url'));
  const body = { url };
  if (S.cfg.needs_code) {
    body.code = $('code').value.trim();
    if (!body.code) return formMsg('접근 코드를 입력하세요.', $('code'));
  }
  formMsg('');
  body.stream = true; // 진행 상황을 한 줄씩 받는다(서버가 지원하지 않으면 예전처럼 한 번에 받는다)
  Object.assign(S, { busy: true, stop: null, ctrl: new AbortController(), live: null, error: null, errIssues: [], progress: freshProgress() });
  const timer = setTimeout(() => { S.stop = 'timeout'; S.ctrl.abort(); }, WAIT_MS);
  const t0 = Date.now();
  const tick = setInterval(() => { const e = $('elapsed'); if (e) e.textContent = Math.floor((Date.now() - t0) / 1000); }, 1000);
  let data = null, err = null;
  try {
    lockForm(true); render(); $('cancel').focus(); announce('분석을 시작했습니다. 공고에 따라 1~2분 걸립니다.');
    const r = await fetch('/api/analyze', { method: 'POST', headers: { 'content-type': 'application/json' }, body: JSON.stringify(body), signal: S.ctrl.signal });
    if ((r.headers.get('content-type') || '').includes('ndjson') && r.body) {
      const got = await readStream(r.body);
      data = got && got.body;
      if (!data || typeof data !== 'object') { data = null; err = { code: Date.now() - t0 >= WAIT_MS - 8000 ? 'timeout' : 'network' }; } // 결과 줄이 오기 전에 연결이 끊김
    } else {
      data = await r.json().catch(() => null);
      if (!data || typeof data !== 'object') err = { code: 'internal_error', message: `JSON 이 아닌 응답을 받았습니다 (HTTP ${r.status}).` };
    }
  } catch { err = { code: 'network' }; }
  clearTimeout(timer); clearInterval(tick);
  if (S.stop) err = { code: S.stop === 'timeout' ? 'timeout' : 'cancelled' }; // 응답 본문을 읽다 끊긴 경우도 포함
  S.busy = false; S.ctrl = null;
  if (!err && !data.ok) err = { code: data.error, message: data.message, issues: data.issues };
  if (err) {
    S.error = err; S.errIssues = list(err.issues);
    S.tab = S.errIssues.length ? 'issues' : S.tab;
    if (err.code === 'disabled') S.cfg = { ...S.cfg, enabled: false };
    if (err.code === 'access_code_required') S.cfg = { ...S.cfg, needs_code: true };
  } else {
    S.live = data;
    const found = NORM.qual(data).length + NORM.docs(data).length + NORM.cond(data).length;
    S.tab = list(data.issues).length && found < 3 ? 'issues' : 'qual'; // 결과가 적고 문제가 있으면 문제 탭부터
  }
  $('q').value = ''; $('st').value = '';
  applyCfg(); render();
  if (err && err.code === 'access_code_required') formMsg('접근 코드가 필요하거나 올바르지 않습니다.', $('code'));
  else if (err) $('errbox').focus();
  else $('notice').firstChild.focus();
  announce(err ? `${(ERR[err.code] || ERR.internal_error)[0]}.` : `분석을 마쳤습니다. 참여자격 ${NORM.qual(data).length}건, 제출서류 ${NORM.docs(data).length}건.`);
}

async function getJson(path, ms) {
  const c = new AbortController(), t = setTimeout(() => c.abort(), ms);
  try { const r = await fetch(path, { signal: c.signal }); const j = await r.json(); return r.ok ? j : null; } catch { return null; } finally { clearTimeout(t); }
}

async function init() {
  buildTabs();
  $('form').addEventListener('submit', analyze);
  $('q').addEventListener('input', renderPanel);
  $('st').addEventListener('change', renderPanel);
  $('dl-json').addEventListener('click', () => download('json'));
  $('dl-csv').addEventListener('click', () => download('csv'));
  document.querySelectorAll('.chip').forEach((c) => c.addEventListener('click', () => {
    $('url').value = c.dataset.url; formMsg('');
    $('url').focus();
    if (c.dataset.edit) $('url').setSelectionRange(c.dataset.url.length, c.dataset.url.length);
  }));
  lockForm(true); // 서버 상태를 알기 전에는 입력을 막아 둔다.
  render();
  const [cfg, rec] = await Promise.all([getJson('/api/analyze', 6000), getJson('data/result.json', 8000)]);
  S.cfg = cfg && cfg.ok ? cfg : null;
  S.rec = rec && typeof rec === 'object' ? { ...rec, notes: Array.isArray(rec.notes) ? rec.notes : [] } : null;
  applyCfg(); render();
}
init();
