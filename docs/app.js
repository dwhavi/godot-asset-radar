'use strict';
const $ = id => document.getElementById(id);
const fmt = new Intl.NumberFormat('ko-KR');
const euro = new Intl.NumberFormat('ko-KR', {style: 'currency',currency:'EUR'});
const kst = new Intl.DateTimeFormat('ko-KR', {dateStyle:'medium',timeStyle:'short',timeZone:'Asia/Seoul'});
const exactStoreLink = /^https:\/\/store\.godotengine\.org\/asset\/[A-Za-z0-9_-]+\/[A-Za-z0-9_-]+\/$/;
const pageSize = 24;
let assets = [], page = 0;
function el(tag, value, name) {
  const result = document.createElement(tag);
  if (value != null) result.textContent = value;
  if (name) result.className = name;
  return result;
}
function notice(message) { $('notice').textContent = message; $('notice').hidden = !message; }
function renderCard(a) {
  const li = el('li',null,'card');
  const type = a.type === 0 ? '애드온' : a.type === 1 ? '프로젝트' : '유형 미확인';
  const date = a.created_at_source?.match(/^\d{4}-\d\d-\d\d/)?.[0];
  li.append(el('p',date ? `${type} · 등록 ${date}` : type,'label'));
  const title = el('h3');
  if (exactStoreLink.test(a.store_url)) {
    const link = el('a',a.name); link.href = a.store_url;
    link.target = '_blank'; link.rel = 'noopener noreferrer';
    link.setAttribute('aria-label',`${a.name}, 공식 스토어에서 보기 (새 탭)`);
    title.append(link);
  } else { title.textContent = a.name; }
  li.append(title,el('p',a.publisher?.name || '제작자 미확인','meta'));
  const amount = a.price?.amount_minor;
  const row = el('p',null,'meta');
  row.append(el('span',amount === 0 ? '무료' : Number.isInteger(amount) ? euro.format(amount/100) : '가격 미확인','price'),document.createTextNode(` · ${a.license?.name || '라이선스 미확인'}`));
  li.append(row);
  const release = a.releases?.find(r => r.stable && (r.godot_min || r.godot_max)) || a.releases?.find(r => r.godot_min || r.godot_max);
  const range = release ? [release.godot_min && `최소 ${release.godot_min}`,release.godot_max ? `최대 ${release.godot_max}` : '최대 표기 없음'].filter(Boolean).join(' · ') : null;
  li.append(el('p',range ? `Godot ${range}${release.stable !== true ? ' (안정판 미확인)' : ''}` : 'Godot 버전 미확인','compat'));
  if (a.tags?.length) {
    const tags = el('div',null,'chips'); a.tags.slice(0,4).forEach(t => tags.append(el('span',t.label,'chip'))); li.append(tags);
  }
  return li;
}
function render() {
  const start = page*pageSize, end = Math.min(start+pageSize, assets.length), pages = Math.ceil(assets.length/pageSize);
  $('assets').replaceChildren(...assets.slice(start,end).map(renderCard));
  $('range').textContent = assets.length ? `${fmt.format(start+1)}–${fmt.format(end)} / ${fmt.format(assets.length)}` : '';
  $('prev').disabled = page === 0; $('next').disabled = page+1 >= pages;
  $('pagination').hidden = pages <= 1; $('page').textContent = `${page+1} / ${pages}`;
}
$('prev').onclick = () => { if (page > 0) { page--; render(); $('list-heading').focus(); } };
$('next').onclick = () => { if ((page+1)*pageSize < assets.length) { page++; render(); $('list-heading').focus(); } };
async function json(filename) {
  const res = await fetch(`data/${filename}.json`, {cache:'no-cache'});
  if (!res.ok) throw new Error(`Unavailable: ${filename}`);
  return res.json();
}
(async () => {
  try {
    const catalog = await json('catalog');
    if (catalog.schema_version !== 1 || !Array.isArray(catalog.assets) || !catalog.assets.length) throw new Error('Empty catalog');
    assets = catalog.assets; $('total').textContent = fmt.format(assets.length); render();
  } catch {
    notice('목록을 불러오지 못했어요. 잠시 후 다시 열거나 공식 스토어를 이용하세요.'); $('checked').textContent = '미확인'; return;
  }
  try {
    const status = await json('status'), last = new Date(status.checked_at);
    if (!Number.isFinite(+last) || status.count !== assets.length || !Number.isInteger(status.new_count) || !Number.isInteger(status.updated_count)) throw new Error('Invalid status');
    $('checked').textContent = kst.format(last);
    $('changes').textContent = status.mode === 'initial' ? '초기 적재' : `신규 ${fmt.format(status.new_count)} · 변경 ${fmt.format(status.updated_count)}`;
    if (Date.now()-last > 36*3600000) notice('마지막 갱신 확인 후 36시간이 지났어요. 최신 정보는 공식 스토어에서 확인하세요.');
  } catch { $('checked').textContent = '미확인'; notice('마지막 갱신 시각을 확인하지 못했어요. 표시된 목록은 이전 정보일 수 있습니다.'); }
})();
