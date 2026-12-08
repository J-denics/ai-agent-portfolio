const $ = (id) => document.getElementById(id);
let state = { token: '', ready: false, busy: false, history: [], symbols: [], conversationId:null, conversationContext:null, symbolNames:{KOSPI:'코스피',KOSDAQ:'코스닥'}, models: [], dart: {configured:false,key_source:null}, feedbackCount:0, feedbackApprovedCount:0, comparisonData:null, documentItems:[] };
let quoteRequest = 0;
let companyRequest = 0;
let companySubmitRequest = 0;
let feedbackOffset = 0;
let feedbackLoading = false;
let feedbackEditorId = 0;
let comparisonRequest = 0;
let documentEvidenceId = 0;
const evidenceKinds=['price','company','document'];
const feedbackCategories = {factual:'수치·사실 오류',missing:'필요한 내용 누락',irrelevant:'질문과 맞지 않는 답변',other:'기타'};
const reviewStatuses = {approved:'승인됨',unreviewed:'검토 전',rejected:'반려됨'};
const reviewModes = {analysis:'자료 분석',concept:'개념 설명',unavailable:'지원 범위 안내',clarify:'종목 확인 요청'};
const financialMetrics = [['revenue','매출액'],['operating_profit','영업이익'],['net_income','당기순이익'],['assets','자산'],['liabilities','부채'],['equity','자본']];
const validCompanySymbol = symbol => /^\d{4}[0-9A-HJ-NP-TV-Z][0-9KLMN]$/.test(symbol);
function element(tag, cls, text) { const e = document.createElement(tag); if (cls) e.className = cls; if (text !== undefined) e.textContent = text; return e; }
function notice(text) { $('notice').textContent = text; $('notice').hidden = !text; }
const fmt = (n, digits = 2) => n == null ? '자료 부족' : Number(n).toLocaleString('ko-KR', {maximumFractionDigits: digits});
function formatIntegerText(value) {
  const text=String(value);
  const match=text.match(/^(\s*)([+-]?)(\d+)(\s*)$/);
  return match ? match[1]+match[2]+match[3].replace(/\B(?=(\d{3})+(?!\d))/g,',')+match[4] : text;
}
const pct = n => n == null ? '자료 부족' : `${n > 0 ? '+' : ''}${fmt(n)}%`;
async function jsonFetch(url, options) { const r = await fetch(url, options); const value = await r.json(); if (!r.ok) throw new Error(value.error || '요청에 실패했습니다.'); return value; }
function externalLink(text, url, cls = '') {
  let parsed;
  try { parsed = new URL(url); } catch { return element('span',cls,text); }
  if (!['https:','http:'].includes(parsed.protocol) || parsed.username || parsed.password) return element('span',cls,text);
  const link=element('a',cls,text); link.href=parsed.href;link.target='_blank';link.rel='noopener noreferrer';return link;
}
async function authenticatedFetch(url, options={}) {
  if(!state.token) await checkStatus();
  if(!state.token) throw new Error('앱 서버에 연결할 수 없습니다. 화면을 새로고침해 주세요.');
  return fetch(url,{...options,headers:{...options.headers,'X-Session-Token':state.token}});
}
async function authenticatedJSON(url, options={}) {
  const response=await authenticatedFetch(url,options);const value=await response.json();
  if(!response.ok)throw new Error(value.error||'요청에 실패했습니다.');return value;
}
function formStatus(id,text,isError=false) { const target=typeof id==='string'?$(id):id;target.textContent=text;target.hidden=!text;target.classList.toggle('error',isError); }
function updateFeedbackCount(count) { state.feedbackCount=Number.isFinite(Number(count))?Number(count):0;document.querySelectorAll('.feedback-count').forEach(e=>e.textContent=String(state.feedbackCount)); }
function updateApprovedCount(count) {state.feedbackApprovedCount=Number.isFinite(Number(count))?Number(count):0;renderFeedbackTotal();}
function renderFeedbackTotal() {$('feedback-total').textContent=`저장된 수정 ${state.feedbackCount}건 · 승인 ${state.feedbackApprovedCount}건`;}
async function refreshFeedbackCounts() {
  try {const status=await jsonFetch('/api/status');updateFeedbackCount(status.feedback_count||0);updateApprovedCount(status.feedback_approved_count||0);}catch{}
}
function updateDartStatus(dart) {
  state.dart=dart||{configured:false,key_source:null};
  const configured=state.dart.configured;
  $('dart-panel-status').textContent=configured?'DART 연결됨':'DART 인증키 미설정';
  $('dart-panel-status').classList.toggle('connected',configured);
  $('dart-status').textContent=configured?(state.dart.key_source==='environment'?'서버 환경변수의 인증키로 연결되어 있습니다.':'이번 서버 실행에 한해 인증키가 연결되어 있습니다.'):'아직 연결되지 않았습니다. 인증키를 발급받아 아래에서 연결해 주세요.';
  $('dart-key-clear').hidden=state.dart.key_source!=='session';
  $('dart-key-clear').disabled=state.dart.key_source!=='session';
}
async function checkStatus() {
  $('reconnect').disabled = true;
  try {
    const status = await jsonFetch('/api/status');
    state.token = status.token; state.models = status.models; state.ready = status.ollama && status.models.length > 0;
    updateDartStatus(status.dart);updateFeedbackCount(status.feedback_count||0);updateApprovedCount(status.feedback_approved_count||0);
    const previous = $('model').value;
    $('model').replaceChildren();
    for (const name of status.models) { const opt = element('option', '', name); opt.value = name; $('model').append(opt); }
    if (!status.models.length) { const opt = element('option', '', '설치된 로컬 모델 없음'); opt.value = ''; $('model').append(opt); }
    else $('model').value = status.models.includes(previous) ? previous : status.models.includes(status.default_model) ? status.default_model : status.models[0];
    $('status-dot').classList.toggle('ready', state.ready);
    $('status-label').textContent = state.ready ? '로컬 AI 연결됨' : '로컬 AI 준비 필요';
    $('status-detail').textContent = state.ready ? '답변은 이 PC에서 생성됩니다.' : status.ollama ? 'Ollama에서 모델을 내려받아 주세요.' : 'Ollama를 실행한 뒤 다시 확인해 주세요.';
    $('setup-help').open = !state.ready;
    notice(state.ready ? '' : 'Ollama가 준비되면 대화를 시작할 수 있습니다. 데이터 노트는 지금도 사용할 수 있어요.');
  } catch (error) { state.ready = false; notice(error.message); $('status-label').textContent = '서버 연결 확인 필요'; }
  finally { $('reconnect').disabled = false; }
}
function sparkline(rows, name) {
  const values = rows.map(r => r.close); const low = Math.min(...values), high = Math.max(...values); const range = high-low || 1;
  const points = values.map((n, i) => `${5+i/(values.length-1)*240},${75-(n-low)/range*65}`).join(' ');
  const svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg'); svg.classList.add('spark'); svg.setAttribute('viewBox','0 0 250 85'); svg.setAttribute('role','img'); svg.setAttribute('aria-label',`${name} 최근 ${values.length}거래일 종가 추이`);
  const path = document.createElementNS(svg.namespaceURI, 'polyline'); path.setAttribute('points', points); path.setAttribute('fill','none'); path.setAttribute('stroke','#789261'); path.setAttribute('stroke-width','2'); path.setAttribute('stroke-linejoin','round'); svg.append(path); return svg;
}
function renderEvidence(items, errors = []) {
  $('evidence').replaceChildren();
  for (const item of items) {
    const m = item.metrics; const card = element('article','stock-card');
    const top = element('div','stock-top'); top.append(element('strong','',item.name), element('small','',item.symbol)); card.append(top);
    card.append(element('div','date',`${item.as_of} 기준 · 확정 일봉`));
    const price = element('div','price',fmt(m.close)); price.append(element('small','',item.unit)); card.append(price);
    card.append(element('div',`change ${m.change_pct > 0 ? 'up' : m.change_pct < 0 ? 'down' : ''}`,`${pct(m.change_pct)} · 전 거래일 대비`));
    card.append(sparkline(item.chart,item.name));
    const dates = element('div','chart-dates'); dates.append(element('span','',item.chart[0].date),element('span','',item.as_of)); card.append(dates);
    const metrics = element('div','metrics');
    [['20일 수익률',pct(m.return_20d_pct)],['RSI · 14일',fmt(m.rsi14,1)],['20일 이동평균',fmt(m.sma20)],['60일 이동평균',fmt(m.sma60)],['거래량 / 이전 20일 평균',m.volume_ratio20 == null ? '자료 부족' : `${fmt(m.volume_ratio20)}배`],['20일 변동성 · 연율',m.volatility20_annual_pct == null ? '자료 부족' : `${fmt(m.volatility20_annual_pct)}%`]].forEach(([label, value]) => {const cell = element('div','metric'); cell.append(element('span','',label),element('b','',value)); metrics.append(cell);});
    card.append(metrics);
    if (item.stale_days > 7) card.append(element('div','stale','데이터가 7일 넘게 지났습니다. 기준일을 확인하세요.'));
    card.append(externalLink('네이버 금융에서 원본 확인 ↗',item.source_url,'source')); $('evidence').append(card);
  }
  for (const error of errors) $('evidence').append(element('p','notice',typeof error==='string'?error:error?.message||'자료 조회를 완료하지 못했습니다.'));
  if (!items.length && !errors.length) { const empty = element('div','empty-note'); empty.append(element('b','','종목을 선택해 주세요'),element('p','','종목코드 또는 코스피·코스닥을 입력하세요.')); $('evidence').append(empty); }
}
async function loadSymbol(symbol, useAsContext=true) {
  if (state.busy) return;
  setEvidenceTab('price');
  const requestId = ++quoteRequest;
  $('evidence').replaceChildren(element('p','panel-subtitle','일봉을 조회하고 있습니다…'));
  try { const item = await jsonFetch(`/api/market?symbol=${encodeURIComponent(symbol)}`); if(requestId!==quoteRequest)return;renderEvidence([item]); rememberSymbolNames([item]); if(useAsContext&&!state.conversationId)state.symbols=[symbol]; renderContext(); }
  catch (error) { if(requestId===quoteRequest)renderEvidence([], [error.message]); }
}
function rememberSymbolNames(items) {
  for(const item of items||[])if(item?.symbol&&typeof (item.company_name||item.name)==='string')state.symbolNames[item.symbol]=item.company_name||item.name;
}
function applyConversationMeta(item) {
  if(typeof item.conversation_id==='string'&&item.conversation_id.trim())state.conversationId=item.conversation_id;
  if(item.context&&typeof item.context==='object'&&!Array.isArray(item.context)) {
    // A server snapshot replaces the old context, including fields it has cleared.
    state.conversationContext={...item.context};
    if(Array.isArray(item.context.symbols))state.symbols=item.context.symbols.filter(symbol=>typeof symbol==='string');
  }
  renderContext();
}
function renderContext() {
  const target=$('context');target.replaceChildren();
  const context=state.conversationContext;const symbols=Array.isArray(context?.symbols)?context.symbols:state.symbols;
  target.hidden=!state.conversationId&&!symbols.length;if(target.hidden)return;
  const heading=element('div','context-heading');heading.append(element('strong','',state.conversationId?'이 대화의 맥락':'다음 질문의 참고 종목'),element('span','',state.conversationId?'새 대화에서 초기화':'질문에서 다른 종목을 지정할 수 있어요'));target.append(heading);
  const values=element('div','context-values');
  function field(label,value){const item=element('span','context-chip');item.append(element('span','',label),element('b','',value));values.append(item);}
  const labels=symbols.map(symbol=>state.symbolNames[symbol]?`${state.symbolNames[symbol]}${validCompanySymbol(symbol)?` (${symbol})`:''}`:String(symbol));
  field('종목',labels.join(' · ')||'아직 정하지 않음');
  if(context) {
    const goalLabels={observe:'현재 흐름',outlook:'전망·조건',values:'수치 확인',compare:'비교',explain:'근거 설명',definition:'개념 설명',method:'분석 방법',capability:'기능 안내'};
    if(context.intent?.goal)field('분석 목적',goalLabels[context.intent.goal]||context.intent.goal);
    if(context.analysis_horizon)field('전망 기간',context.analysis_horizon);
    const showFinancial=!context.intent||context.intent.needs?.some(n=>n==='financials'||n==='filing_text');
    const start=context.start_year,end=context.end_year;const year=context.year??context.report_year;
    if(showFinancial&&(start||end))field('사업연도',start&&end?start===end?`${start}년`:`${start}–${end}년`:`${start||end}년`);
    else if(showFinancial&&year)field('사업연도',`${year}년`);
    const reportLabels={'11011':'사업보고서 · 연간','11012':'반기보고서','11013':'1분기보고서','11014':'3분기보고서'};
    if(showFinancial&&context.report_code)field('보고서',reportLabels[context.report_code]||String(context.report_code));
    if(showFinancial&&context.basis)field('재무 기준',context.basis==='CFS'?'연결':context.basis==='OFS'?'별도':String(context.basis));
  }
  target.append(values,element('p','context-help',state.conversationId?'종목·기간·기준은 이어지는 질문에 사용합니다. 실제 자료의 기준일·보고 기간은 근거에서 확인하세요.':'자료 패널에서 살펴본 종목입니다. 대화를 시작하면 서버가 기억한 맥락을 여기에 표시합니다.'));
}
function message(role, text = '') {
  const wrapper = element('article',`message ${role}`); const meta = element('div','message-meta');
  meta.append(element('span','avatar','ㅈ'),element('span','',role==='user'?'나':'장마감 · 로컬 리서치'));
  const body = element('div','message-body',text); wrapper.append(meta,body); $('messages').append(wrapper); return {wrapper,body};
}
function formatAnswer(target, text, sources=[]) {
  target.replaceChildren();
  // Only trusted source URLs become links; prose always uses text nodes.
  const references=new Map(sources.map((source,index)=>[String(source.number??index+1),source]));
  function appendText(parent,value){for(const part of value.split(/(\[\d+\])/g)){const source=/^\[\d+\]$/.test(part)?references.get(part.slice(1,-1)):null;const child=source?externalLink(part,source.url,'inline-citation'):document.createTextNode(part);if(source&&child.tagName==='A')child.setAttribute('aria-label',`${part} ${source.title||'근거 자료'} 원문 열기`);parent.append(child);}}
  for(const part of text.split(/(\*\*[^*]+\*\*)/g)) {
    if(part.startsWith('**')&&part.endsWith('**')){const strong=element('strong');appendText(strong,part.slice(2,-2));target.append(strong);}else appendText(target,part);
  }
}
function scrollToLatest() { ($('messages').lastElementChild||$('chat-form')).scrollIntoView({block:'start',behavior:'smooth'}); }
function attachToolSummary(container,toolsUsed,evidenceReused) {
  if(!toolsUsed.length&&!evidenceReused)return;
  const details=element('details','answer-tools');details.append(element('summary','',evidenceReused?'이 대화에서 확인한 자료를 이어서 사용했습니다':`이번 답변의 자료 확인 ${toolsUsed.length}건`));
  const labels={market_prices:'주가·지표',company_financials:'공시·재무',compare_financials:'재무 비교',filing_search:'공시 본문'};
  if(toolsUsed.length){const list=element('ul');for(const tool of toolsUsed){if(!tool||typeof tool!=='object')continue;const status=tool.status==='partial'?'일부 자료 확인 불가':tool.status&&tool.status!=='ok'?'조회 상태 확인 필요':tool.cached?'이전 조회 활용':'조회 완료';list.append(element('li','',`${labels[tool.name]||'근거 자료'} · ${status}`));}details.append(list);}
  details.append(element('p','','자료별 기준일과 보고 기간은 출처와 데이터 노트에서 확인하세요.'));container.append(details);
}
async function sendQuestion(question) {
  if (!question.trim() || state.busy) return;
  if (!state.ready) { await checkStatus(); if (!state.ready) { notice('로컬 AI가 아직 준비되지 않았습니다. Ollama 시작 안내에 따라 설치한 뒤 연결을 다시 확인해 주세요.'); return; } }
  state.busy = true; ++quoteRequest; ++companyRequest; notice(''); $('send').disabled=true; $('new-chat').disabled=true; $('model').disabled=true;
  $('welcome').hidden=true; $('question').value=''; message('user',question);
  const reply = message('assistant'); const progress = element('div','message-progress','질문과 대화 맥락을 확인하고 있습니다…'); progress.setAttribute('role','status');progress.setAttribute('aria-live','polite');reply.wrapper.append(progress);reply.wrapper.setAttribute('aria-busy','true');
  let answer = '', completed = false, answerId = null, appliedCorrections = [], correctionMode='', answerDocuments = [], answerSources = [], documentAnalysis = null, conversationAnswer=false, responseMode='', toolsUsed=[], evidenceReused=false;
  scrollToLatest();
  try {
    const response = await fetch('/api/chat',{method:'POST',headers:{'Content-Type':'application/json','X-Session-Token':state.token},body:JSON.stringify({question,model:$('model').value,history:state.history.slice(-8),symbols:state.symbols,conversation_id:state.conversationId})});
    if (!response.ok) { const error = await response.json(); throw new Error(error.error); }
    const reader = response.body.getReader(); const decoder = new TextDecoder(); let buffer='';
    function consume(line) {
      if (!line.trim()) return;
      const item=JSON.parse(line);
      if(item.type==='meta')applyConversationMeta(item);
      if(item.type==='status'||item.type==='progress') {const text=item.message||item.text;if(typeof text==='string'&&text.trim()){progress.textContent=text;progress.hidden=false;}}
      if(item.type==='evidence') {
        if(Array.isArray(item.symbols))state.symbols=item.symbols;rememberSymbolNames(item.items);rememberSymbolNames(item.company_items);rememberSymbolNames(item.document_items);rememberSymbolNames(item.comparison_data?.companies);renderContext(); renderEvidence(item.items||[],item.errors||[]);
        renderCompanyEvidence(item.company_items||[]);
        if(item.company_items?.length)setEvidenceTab('company');
        state.comparisonData=item.comparison_data&&Array.isArray(item.comparison_data.companies)?item.comparison_data:null;
        $('comparison-evidence-open').hidden=!state.comparisonData;
        answerDocuments=Array.isArray(item.document_items)?item.document_items:[];state.documentItems=answerDocuments;
        renderDocumentEvidence(answerDocuments);if(answerDocuments.length)setEvidenceTab('document');
        const sources=element('div','message-sources');
        const unified=Array.isArray(item.sources)?item.sources:(item.items||[]).map((source,i)=>({number:i+1,title:source.name,url:source.source_url,as_of:source.as_of}));answerSources=unified;
        unified.forEach((source,i)=>sources.append(externalLink(`[${source.number??i+1}] ${source.title||'근거 자료'}${source.as_of?' · '+source.as_of:''}`,source.url)));
        reply.wrapper.querySelector('.message-sources')?.remove();if(unified.length)reply.wrapper.append(sources);
      }
      if(item.type==='token') { progress.hidden=true; answer+=item.text; reply.body.textContent=answer; }
      if(item.type==='warning') reply.wrapper.append(element('div','message-error',item.text));
      if(item.type==='error') throw new Error(item.text);
      if(item.type==='done') {completed=true;applyConversationMeta(item);conversationAnswer=item.response_kind==='conversation';responseMode=item.mode||'';toolsUsed=Array.isArray(item.tools_used)?item.tools_used:[];evidenceReused=item.evidence_reused===true;answerId=typeof item.answer_id==='string'?item.answer_id:null;correctionMode=item.correction_mode||'';appliedCorrections=['approved_selection','reviewed_evidence'].includes(correctionMode)&&Array.isArray(item.applied_corrections)?item.applied_corrections:[];documentAnalysis=item.document_analysis&&typeof item.document_analysis==='object'?item.document_analysis:null;}
      if(item.type==='done'&&(item.response_kind==='guidance'||(item.response_kind==='conversation'&&state.symbols.length&&!answerSources.length&&!toolsUsed.length))) {
        const note=element('div','empty-note');
        note.append(element('b','','추가 자료 안내'),element('p','','이번 답변은 확인할 자료와 앱의 지원 범위를 설명합니다. 새 시세를 조회하지 않았습니다. 종목 맥락은 유지됩니다.'));
        $('evidence').replaceChildren(note);setEvidenceTab('price');
      }
    }
    try {
      while(true) { const {value,done}=await reader.read(); if(done)break;buffer+=decoder.decode(value,{stream:true});let end;while((end=buffer.indexOf('\n'))>=0){consume(buffer.slice(0,end));buffer=buffer.slice(end+1);} }
      buffer+=decoder.decode(); if(buffer.trim())consume(buffer);
    } finally { reader.releaseLock(); }
    if(!completed)throw new Error('응답 연결이 끊겼습니다. 다시 질문해 주세요.');
    formatAnswer(reply.body, answer,answerSources);
    if(conversationAnswer&&['clarify','partial'].includes(responseMode))reply.wrapper.append(element('p',`answer-state ${responseMode}`,responseMode==='clarify'?'답변에 필요한 내용을 확인하고 있어요. 이어서 알려 주세요.':'확인 가능한 범위의 답변입니다. 답변에 표시된 자료의 한계를 함께 확인해 주세요.'));
    if(conversationAnswer)attachToolSummary(reply.wrapper,toolsUsed,evidenceReused);
    if(answerDocuments.length||documentAnalysis){renderDocumentEvidence(answerDocuments,documentAnalysis);setEvidenceTab('document');attachDocumentEvidence(reply.wrapper,answerDocuments,documentAnalysis);}
    if(appliedCorrections.length) {
      const applied=element('div','applied-corrections',`검토한 수정 ${appliedCorrections.length}건 참고`);
      applied.append(element('span','',correctionMode==='reviewed_evidence'?' · 승인한 근거를 우선 검토하도록 반영했습니다. 과거 문장이나 숫자를 복사한 답변은 아닙니다.':' · 승인한 근거 선택을 이번 조회 자료에 적용했습니다.'));
      reply.wrapper.append(applied);
    }
    if(answerId)attachFeedbackEditor(reply.wrapper,{answerId,originalAnswer:answer,documentAnswer:Boolean(answerDocuments.length||documentAnalysis),conversationAnswer});
    state.history.push({role:'user',content:question},{role:'assistant',content:answer}); state.history=state.history.slice(-8);
  } catch(error) {reply.wrapper.append(element('div','message-error',error.message || '응답을 완료하지 못했습니다.')); $('question').value=question;}
  finally {progress.remove();reply.wrapper.setAttribute('aria-busy','false');state.busy=false;$('send').disabled=false;$('new-chat').disabled=false;$('model').disabled=false;scrollToLatest();$('question').focus();}
}
$('chat-form').addEventListener('submit',e=>{e.preventDefault();sendQuestion($('question').value.trim());});
$('question').addEventListener('keydown',e=>{if(e.key==='Enter'&&!e.shiftKey&&!e.isComposing){e.preventDefault();sendQuestion($('question').value.trim());}});
document.querySelectorAll('[data-question]').forEach(button=>button.addEventListener('click',()=>{ $('question').value=button.dataset.question; sendQuestion(button.dataset.question); }));
document.querySelectorAll('[data-symbol]').forEach(button=>button.addEventListener('click',()=>loadSymbol(button.dataset.symbol)));
$('symbol-form').addEventListener('submit',e=>{e.preventDefault();loadSymbol($('symbol').value.trim().toUpperCase());});
$('reconnect').addEventListener('click',checkStatus);
async function resetConversation() {
  if(state.busy)return;const previousId=state.conversationId;state.busy=true;$('new-chat').disabled=true;$('send').disabled=true;
  ++quoteRequest;++companyRequest;++comparisonRequest;state.history=[];state.symbols=[];state.conversationId=null;state.conversationContext=null;state.comparisonData=null;state.documentItems=[];
  renderEvidence([]);renderCompanyEvidence([]);renderDocumentEvidence([]);$('comparison-evidence-open').hidden=true;$('messages').replaceChildren();$('welcome').hidden=false;renderContext();$('question').value='';notice('');
  try {if(previousId)await authenticatedJSON('/api/conversation/reset',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({conversation_id:previousId})});}
  catch {notice('새 대화를 시작했습니다. 이전 서버 대화의 초기화는 확인하지 못했지만, 그 대화의 맥락은 새 질문에 보내지 않습니다.');}
  finally {state.busy=false;$('new-chat').disabled=false;$('send').disabled=false;$('question').focus();}
}
$('new-chat').addEventListener('click',resetConversation);

function openDialog(id) { const dialog=$(id);if(!dialog.open)dialog.showModal(); }
function setEvidenceTab(kind, focus=false) {
  if(!evidenceKinds.includes(kind))return;
  for(const name of evidenceKinds){const active=name===kind;$(name+'-tab').setAttribute('aria-selected',String(active));$(name+'-tab').tabIndex=active?0:-1;$(name+'-panel').hidden=!active;}
  if(focus)$(kind+'-tab').focus();
}
function openCompany() {
  setEvidenceTab('company');
  if(!$('company-symbol').value) $('company-symbol').value=state.symbols.find(validCompanySymbol)||'';
  $('company-panel').scrollIntoView({block:'start',behavior:'smooth'});$('company-symbol').focus({preventScroll:true});
}
function dateTimeText(value) {
  if(!value)return '';
  const date=new Date(value);if(Number.isNaN(date.getTime()))return String(value);
  return new Intl.DateTimeFormat('ko-KR',{timeZone:'Asia/Seoul',year:'numeric',month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit'}).format(date);
}
function openDocumentQuery() {
  if(!$('document-symbols').value)$('document-symbols').value=state.symbols.filter(validCompanySymbol).slice(0,2).join(', ');
  formStatus('document-result','');openDialog('document-dialog');
}
function sendDocumentQuestion(event) {
  event.preventDefault();if(state.busy){formStatus('document-result','진행 중인 답변이 끝난 뒤 본문 질문을 보내 주세요.',true);return;}
  const symbols=$('document-symbols').value.split(',').map(value=>value.trim().toUpperCase());const year=Number($('document-year').value);const topic=$('document-topic').value.trim();
  if(!symbols.length||symbols.length>2||symbols.some(symbol=>!validCompanySymbol(symbol))||new Set(symbols).size!==symbols.length){formStatus('document-result','중복 없이 종목코드 6자리를 최대 2개 입력해 주세요.',true);return;}
  if(!Number.isInteger(year)||year<2015||year>currentKoreanYear){formStatus('document-result',`사업연도는 2015~${currentKoreanYear}년 중에서 선택해 주세요.`,true);return;}
  if(!topic){formStatus('document-result','보고서에서 확인할 주제를 입력해 주세요.',true);return;}
  const labels={'11011':'사업보고서','11012':'반기보고서','11013':'1분기보고서','11014':'3분기보고서'};
  const question=`${symbols.join('와 ')}의 ${year}년 ${labels[$('document-report').value]} 공시 본문을 근거로 설명해 줘. 확인할 주제: ${topic}. 근거 문단과 원문 출처도 보여 줘.`;
  $('question').value=question;$('document-dialog').close();sendQuestion(question);
}
function documentAnalysisNotice(analysis) {
  if(!analysis)return null;
  const labels={ok:'본문 근거를 연결한 답변',extractive:'AI 해석 대신 원문 발췌 제공',insufficient:'질문에 답할 본문 근거가 충분하지 않습니다.'};
  const note=element('div',`document-analysis-note${analysis.status==='insufficient'?' insufficient':''}`,labels[analysis.status]||'공시 본문 확인 범위');
  if(typeof analysis.message==='string'&&analysis.message.trim())note.append(element('p','',analysis.message));return note;
}
function buildDocumentEvidence(items,analysis=null) {
  const content=element('div','document-evidence-content');const notice=documentAnalysisNotice(analysis);if(notice)content.append(notice);
  const scope=element('p','document-scope','확인 범위는 아래에 표시된 문단입니다. 보고서 전체의 검토나 주가 변동 원인·미래 전망의 검증을 뜻하지 않습니다.');content.append(scope);
  const references=new Map();const cards=[];let passageNumber=0;
  for(const item of items) {
    const card=element('article','document-card');const top=element('div','stock-top');top.append(element('strong','',item.company_name||item.symbol||'기업 보고서'),element('small','',item.symbol||''));card.append(top);
    card.append(element('h3','document-title',item.title||item.report_label||'공시 본문'));
    const period=[item.year?`${item.year} 사업연도`:'',item.report_label,item.period_label].filter(Boolean);if(period.length)card.append(element('p','data-period',period.join(' · ')));
    if(item.filing_date)card.append(element('p','date',`제출일 ${item.filing_date}`));if(item.fetched_at)card.append(element('p','date',`조회 ${dateTimeText(item.fetched_at)}`));
    if(item.source_url)card.append(externalLink('보고서 원문 확인 ↗',item.source_url,'source'));
    const passages=Array.isArray(item.passages)?item.passages:[];
    if(item.status!=='ok'||!passages.length)card.append(element('p','data-unavailable',item.message||'질문에 답할 문단을 찾지 못했습니다. 보고서·사업연도·주제를 확인하거나 원문에서 직접 확인해 주세요.'));
    else {
      if(item.message)card.append(element('p','field-note',item.message));card.append(element('p','field-note',`검색한 근거 ${passages.length}개 · 제목을 눌러 정확한 발췌를 확인하세요.`));
      for(const passage of passages) {
        passageNumber++;const anchor=`document-passage-${++documentEvidenceId}`;const detail=element('details','document-passage');detail.id=anchor;
        const heading=passage.section||(Array.isArray(passage.title_path)?passage.title_path.filter(Boolean).join(' › '):'')||'본문 문단';const summary=element('summary');summary.append(element('span','passage-number',`근거 ${passageNumber}`),element('strong','',heading));detail.append(summary);
        const body=element('div','passage-content');if(Array.isArray(passage.title_path)&&passage.title_path.length)body.append(element('p','passage-path',passage.title_path.join(' › ')));
        if(passage.id!=null)body.append(element('p','passage-id',`문단 식별자: ${passage.id}`));
        body.append(element(passage.kind==='table'?'pre':'blockquote',passage.kind==='table'?'document-table':'document-quote',typeof passage.text==='string'?passage.text:'발췌 내용이 없습니다.'));
        if(passage.source_url||item.source_url)body.append(externalLink('이 근거의 공시 원문 ↗',passage.source_url||item.source_url,'source'));detail.append(body);card.append(detail);
        if(passage.id!=null){const key=String(passage.id);if(!references.has(key))references.set(key,[]);references.get(key).push({detail,anchor,label:`근거 ${passageNumber}`});}
      }
    }
    appendNotes(card,item.notes);cards.push(card);
  }
  if(Array.isArray(analysis?.claims)&&analysis.claims.length) {
    const claims=element('section','document-claims');claims.append(element('h3','','답변과 근거 연결'));const list=element('ol');
    for(const claim of analysis.claims) {
      const li=element('li');li.append(element('p','',typeof claim.text==='string'?claim.text:''));const links=element('div','claim-references');let found=false;
      const quotes=Array.isArray(claim.quotes)?claim.quotes.filter(quote=>quote&&typeof quote.text==='string'&&quote.text.trim()):[];
      if(quotes.length){const details=element('details','claim-quote-details');details.append(element('summary','',`검토에 사용한 원문 인용 ${quotes.length}개`));for(const quote of quotes){const fragment=element('div','claim-quote-fragment');const attribution=[quote.company_name||quote.company,quote.section].filter(value=>typeof value==='string'&&value.trim());if(attribution.length)fragment.append(element('p','claim-quote-attribution',attribution.join(' · ')));fragment.append(element('blockquote','claim-quote',quote.text));details.append(fragment);}li.append(details);}
      for(const id of new Set(Array.isArray(claim.evidence_ids)?claim.evidence_ids.map(String):[]))for(const reference of references.get(id)||[]){const link=element('a','',reference.label);link.href='#'+reference.anchor;link.addEventListener('click',event=>{event.preventDefault();reference.detail.open=true;reference.detail.scrollIntoView({block:'nearest',behavior:'smooth'});reference.detail.querySelector('summary')?.focus({preventScroll:true});});links.append(link);found=true;}
      if(!found)links.append(element('span','field-note','연결되는 발췌를 확인할 수 없습니다.'));li.append(links);list.append(li);
    }claims.append(list);content.append(claims);
  }
  for(const card of cards)content.append(card);
  if(!items.length)content.append(element('p','data-unavailable','질문에 답할 본문 근거가 없습니다. 사업연도·보고서·주제를 확인해 다시 질문하거나 DART 원문을 확인해 주세요.'));
  appendNotes(content,analysis?.notes);appendNotes(content,analysis?.limitations);return content;
}
function renderDocumentEvidence(items,analysis=null) {
  const target=$('document-evidence');target.replaceChildren();
  if(!items.length&&!analysis){const empty=element('div','empty-note');empty.append(element('b','','공시 본문의 근거를 확인하세요'),element('p','','보고서와 주제를 선택해 질문하면 답변에 사용한 발췌를 표시합니다.'));target.append(empty);return;}
  target.append(buildDocumentEvidence(items,analysis));
}
function attachDocumentEvidence(container,items,analysis) {
  const details=element('details','answer-document-evidence');const summary=element('summary');const count=items.reduce((total,item)=>total+(Array.isArray(item.passages)&&item.status==='ok'?item.passages.length:0),0);
  summary.textContent=count?`공시 본문 근거 ${count}개와 확인 범위 보기`:'공시 본문 조회 결과와 한계 보기';details.append(summary,buildDocumentEvidence(items,analysis));container.append(details);
}
async function checkEvaluation() {
  try{const summary=await jsonFetch('/api/evaluation');$('evaluation-status').textContent=summary.available?'저장된 품질 평가 결과를 새 창에서 확인할 수 있습니다. 기능 검사와 실제 질문의 답변 품질을 구분해 읽어 주세요.':'아직 저장된 품질 평가 결과가 없습니다. 평가 결과 페이지에서 확인 범위를 볼 수 있습니다.';}
  catch{$('evaluation-status').textContent='평가 결과 페이지에서 확인한 항목과 아직 검증하지 않은 범위를 확인하세요.';}
}
function subsectionMessage(target, section, fallback) {
  target.append(element('p','data-unavailable',section?.message||fallback));
}
function renderCompanyEvidence(items, errors=[]) {
  const target=$('company-evidence');target.replaceChildren();
  for(const company of items) {
    const card=element('article','company-card');
    const heading=element('div','stock-top');heading.append(element('strong','',company.company_name||company.symbol||'기업 자료'),element('small','',company.symbol||''));card.append(heading);
    if(company.fetched_at)card.append(element('p','date',`조회 ${dateTimeText(company.fetched_at)} · ${company.source||'금융감독원 OpenDART'}`));
    const disclosures=company.disclosures||{};
    const disclosureSection=element('section','company-subsection');disclosureSection.append(element('h3','','최근 공시'));
    if(disclosures.period_start||disclosures.period_end)disclosureSection.append(element('p','data-period',`${disclosures.period_start||''} ~ ${disclosures.period_end||''}`));
    if(disclosures.status==='ok'&&Array.isArray(disclosures.items)&&disclosures.items.length) {
      const list=element('ul','disclosure-list');
      for(const report of disclosures.items) {
        const li=element('li');li.append(element('time','',report.date||'접수일 미제공'),externalLink(report.title||'공시 원문',report.url));list.append(li);
      }
      disclosureSection.append(list);
      if(disclosures.total_count!=null)disclosureSection.append(element('p','field-note',`${disclosures.items.length}건 표시 · 조회 기간 전체 ${disclosures.total_count}건`));
    } else subsectionMessage(disclosureSection,disclosures,disclosures.status==='empty'?'조회 기간에 공시가 없습니다.':'공시를 조회할 수 없습니다. DART 연결 상태를 확인해 주세요.');
    card.append(disclosureSection);
    const financials=company.financials||{};const financeSection=element('section','company-subsection');financeSection.append(element('h3','','공시된 재무 자료'));
    if(financials.status==='ok') {
      financeSection.append(element('p','finance-title',[financials.year?`${financials.year} 사업연도`:'',financials.report_label].filter(Boolean).join(' · ')));
      const basis=financials.basis_label||(financials.basis==='CFS'?'연결재무제표':financials.basis==='OFS'?'별도재무제표':'재무제표 구분 미제공');financeSection.append(element('p','finance-basis',basis));
      if(financials.period_label)financeSection.append(element('p','data-period',financials.period_label));
      if(financials.selection==='latest_available_checked')financeSection.append(element('p','field-note','조회 범위에서 확인한 최신 자료입니다.'));
      const metrics=financials.metrics||{};const financialGrid=element('div','financial-grid');
      for(const key of ['revenue','operating_profit','net_income','assets','liabilities','equity']) {
        const metric=metrics[key];if(!metric)continue;
        const metricCard=element('section','finance-metric');metricCard.append(element('h4','',metric.label||key));
        const currency=metric.currency||financials.currency;if(currency)metricCard.append(element('span','finance-unit',`단위: ${currency==='KRW'?'원 (KRW)':currency}`));
        const values=element('dl','finance-values');
        const current=element('div');current.append(element('dt','',metric.period_label||financials.period_label||'당기'),element('dd','',metric.current_text!=null&&String(metric.current_text)!==''?formatIntegerText(metric.current_text):metric.current==null?'자료 없음':fmt(metric.current,0)));
        const previous=element('div');previous.append(element('dt','',metric.comparison_label||'비교 기간'),element('dd','',metric.previous_text!=null&&String(metric.previous_text)!==''?formatIntegerText(metric.previous_text):metric.previous==null?'자료 없음':fmt(metric.previous,0)));values.append(current,previous);metricCard.append(values);
        if(metric.source_url)metricCard.append(externalLink('공시 근거 ↗',metric.source_url,'source'));financialGrid.append(metricCard);
      }
      if(financialGrid.childElementCount)financeSection.append(financialGrid);else subsectionMessage(financeSection,financials,'제공된 재무 항목이 없습니다.');
      if(financials.source_url)financeSection.append(externalLink('재무 보고서 원문 ↗',financials.source_url,'source'));
      if(financials.message)financeSection.append(element('p','field-note',financials.message));
      for(const note of Array.isArray(financials.notes)?financials.notes:financials.notes?[financials.notes]:[])financeSection.append(element('p','field-note',String(note)));
    } else subsectionMessage(financeSection,financials,financials.status==='empty'?'선택한 기간의 재무 자료가 없습니다.':'재무 자료를 조회할 수 없습니다. DART 연결 상태를 확인해 주세요.');
    card.append(financeSection);target.append(card);
  }
  for(const error of errors)target.append(element('p','data-unavailable',error));
  if(!items.length&&!errors.length) {
    const empty=element('div','empty-note');empty.append(element('b','','기업의 공식 자료를 확인하세요'),element('p','',state.dart.configured?'종목코드를 입력해 공시·재무 자료를 조회하세요.':'DART 인증키를 연결하면 공시·재무 자료를 조회할 수 있습니다.'));
    if(!state.dart.configured){const button=element('button','text-button','DART 연결 안내');button.type='button';button.addEventListener('click',()=>openDialog('dart-dialog'));empty.append(button);}target.append(empty);
  }
}
async function loadCompany() {
  if(state.busy){renderCompanyEvidence([],['진행 중인 대화 분석이 끝난 뒤 공시·재무를 조회해 주세요.']);return;}
  const symbol=$('company-symbol').value.trim().toUpperCase();const year=$('company-year').value.trim();const report=$('company-report').value;
  if(!validCompanySymbol(symbol)){renderCompanyEvidence([],['한국 주식 종목코드 6자리를 입력해 주세요. 코스피·코스닥 지수는 기업 공시 대상이 아닙니다.']);return;}
  if(Boolean(year)!==Boolean(report)){renderCompanyEvidence([],['사업연도와 보고서를 함께 선택해 주세요. 최신 자료 조회는 두 항목을 모두 비워 두세요.']);return;}
  const requestId=++companyRequest;companySubmitRequest=requestId;const params=new URLSearchParams({symbol});if(year)params.set('year',year);if(report)params.set('report_code',report);
  $('company-submit').disabled=true;$('company-evidence').replaceChildren(element('p','panel-subtitle','공식 공시와 재무 자료를 조회하고 있습니다…'));
  try {const data=await jsonFetch('/api/company?'+params.toString());if(requestId!==companyRequest)return;renderCompanyEvidence([data]);rememberSymbolNames([data]);if(!state.conversationId)state.symbols=[symbol];renderContext();}
  catch(error){if(requestId===companyRequest)renderCompanyEvidence([],[error.message]);}
  finally{if(requestId===companySubmitRequest)$('company-submit').disabled=false;}
}
function currencyLabel(currency) {return currency==='KRW'?'원 (KRW)':currency||'통화 미제공';}
function exactMetricValue(metric) {
  if(metric?.current_text!=null&&String(metric.current_text).trim()!=='')return formatIntegerText(metric.current_text);
  return metric?.current==null?'자료 없음':fmt(metric.current,0);
}
function appendNotes(target,notes) {
  for(const note of Array.isArray(notes)?notes:notes?[notes]:[])target.append(element('p','field-note',String(note)));
}
function comparisonPeriod(company,year) {return (company.periods||[]).find(period=>Number(period.year)===Number(year));}
function graphValue(period,key,currency) {
  if(period?.status!=='ok')return null;
  const metric=period.metrics?.[key];if(!metric||(metric.currency||period.currency)!==currency)return null;
  const raw=metric.current_text!=null&&String(metric.current_text).trim()!==''?metric.current_text:metric.current;
  if(raw==null)return null;
  // Graph coordinates may be approximate; the adjacent tables preserve integer strings.
  const value=Number(String(raw).replaceAll(',',''));return Number.isFinite(value)?value:null;
}
function financialSparkline(values,years,low,high,label,currency) {
  const svg=document.createElementNS('http://www.w3.org/2000/svg','svg');svg.classList.add('financial-spark');svg.setAttribute('viewBox','0 0 320 138');svg.setAttribute('role','img');svg.setAttribute('aria-label',`${label}. ${years.join(', ')} 사업연도 순서. 빈 자료는 연결하지 않습니다. 정확한 금액은 아래 표를 확인하세요.`);
  const draw=(tag,attributes,text)=>{const node=document.createElementNS(svg.namespaceURI,tag);for(const [name,value]of Object.entries(attributes))node.setAttribute(name,String(value));if(text!==undefined)node.textContent=text;svg.append(node);return node;};
  const span=high-low||1;const x=i=>40+(years.length>1?i/(years.length-1)*264:132);const y=value=>96-(value-low)/span*74;
  const magnitude=Math.max(Math.abs(low),Math.abs(high));const divisor=magnitude>=1e12?1e12:magnitude>=1e8?1e8:magnitude>=1e4?1e4:1;const unit=divisor===1e12?'조':divisor===1e8?'억':divisor===1e4?'만':'';
  draw('text',{x:4,y:12,class:'chart-axis-label'},`축: ${unit}${currency==='KRW'?'원':currency}`);
  draw('line',{x1:40,y1:y(0),x2:304,y2:y(0),stroke:'#dbe3d3','stroke-width':1});
  draw('text',{x:3,y:27,class:'chart-axis-label'},fmt(high/divisor,1));draw('text',{x:3,y:100,class:'chart-axis-label'},fmt(low/divisor,1));
  let segment=[];const flush=()=>{if(segment.length>1)draw('polyline',{points:segment.join(' '),fill:'none',stroke:'#57784a','stroke-width':2,'stroke-linejoin':'round'});segment=[];};
  values.forEach((value,index)=>{if(value===null){flush();return;}segment.push(`${x(index)},${y(value)}`);});flush();
  values.forEach((value,index)=>{if(value!==null)draw('circle',{cx:x(index),cy:y(value),r:3,fill:'#57784a'});draw('text',{x:x(index),y:125,'text-anchor':'middle',class:'chart-axis-label'},String(years[index]));});
  return svg;
}
function renderComparisonCharts(target,data,years) {
  const currencies=new Set();for(const company of data.companies)for(const period of company.periods||[])if(period.status==='ok')for(const key of ['revenue','operating_profit','net_income']){const currency=period.metrics?.[key]?.currency||period.currency;if(currency&&graphValue(period,key,currency)!==null)currencies.add(currency);}
  if(!currencies.size)return;
  const section=element('section','comparison-charts');section.append(element('h3','','연도별 실적 추이'),element('p','field-note','동일한 지표·통화의 차트는 같은 세로축을 사용합니다. 그래프는 근삿값이며, 빠진 연도는 선으로 연결하지 않습니다. 정확한 금액과 공시 기간은 아래 표에서 확인하세요.'));
  for(const currency of currencies)for(const [key,label]of financialMetrics.slice(0,3)) {
    const series=data.companies.map(company=>({company,values:years.map(year=>graphValue(comparisonPeriod(company,year),key,currency))})).filter(item=>item.values.some(value=>value!==null));if(!series.length)continue;
    const values=series.flatMap(item=>item.values.filter(value=>value!==null));let low=Math.min(0,...values),high=Math.max(0,...values);if(low===high){low=-1;high=1;}
    const group=element('section','comparison-chart-group');group.append(element('h4','',`${label} · ${currencyLabel(currency)}`));const grid=element('div','comparison-chart-grid');
    for(const {company,values:points}of series){const figure=element('figure','comparison-chart');figure.append(element('figcaption','',company.company_name||company.symbol),financialSparkline(points,years,low,high,`${company.company_name||company.symbol} ${label}`,currency));grid.append(figure);}group.append(grid);section.append(group);
  }
  target.append(section);
}
function renderComparison(data) {
  const target=$('comparison-content');target.replaceChildren();const years=Array.isArray(data.years)?data.years:[];const companies=Array.isArray(data.companies)?data.companies:[];
  if(!companies.length||!years.length){target.append(element('p','data-unavailable','비교할 재무 자료가 없습니다. 종목과 기간, DART 연결을 확인해 주세요.'));appendNotes(target,data.notes);return;}
  target.append(element('p','comparison-summary',`${years.join(' · ')} 사업연도 / ${data.report_label||data.report_code||'보고서 미제공'} / ${data.basis_label||data.basis||'기준 미제공'}`));appendNotes(target,data.notes);
  renderComparisonCharts(target,{...data,companies},years);
  for(const company of companies) {
    const section=element('section','comparison-company');const heading=element('div','stock-top');heading.append(element('h3','',`${company.company_name||company.symbol} (${company.symbol})`));section.append(heading);
    if(company.fiscal_end_month)section.append(element('p','field-note',`결산월: ${company.fiscal_end_month}월 · 기업별 실제 보고 기간을 확인하세요.`));
    const table=element('table','comparison-table');const caption=element('caption','',`${company.company_name||company.symbol} 사업연도별 재무 비교 · 금액은 표시된 통화의 기본 단위`);table.append(caption);
    const head=element('thead');const header=element('tr');const corner=element('th','','항목');corner.scope='col';header.append(corner);
    for(const year of years){const period=comparisonPeriod(company,year);const th=element('th','',`${year} 사업연도`);th.scope='col';th.append(element('span','table-period',period?.period_label||'기간 자료 없음'),element('span','table-period',[period?.report_label||data.report_label,period?.basis_label||period?.basis||data.basis_label||data.basis].filter(Boolean).join(' · ')));if(period?.status!=='ok')th.append(element('span','table-missing','자료 없음'));header.append(th);}head.append(header);table.append(head);
    const body=element('tbody');
    for(const [key,label]of financialMetrics){const row=element('tr');const th=element('th','',label);th.scope='row';row.append(th);for(const year of years){const period=comparisonPeriod(company,year);const metric=period?.status==='ok'?period.metrics?.[key]:null;const cell=element('td','',exactMetricValue(metric));if(metric&&(metric.current!=null||metric.current_text!=null)){cell.append(element('small','table-unit',currencyLabel(metric.currency||period.currency)));if(metric.period_label&&metric.period_label!==period.period_label)cell.append(element('small','table-period',metric.period_label));if(metric.source_url)cell.append(externalLink('근거 ↗',metric.source_url,'table-source'));}row.append(cell);}body.append(row);}
    for(const [group,key,label]of [['growth','revenue_yoy_pct','매출액 전년 동기 대비'],['growth','operating_profit_yoy_pct','영업이익 전년 동기 대비'],['ratios','operating_margin_pct','영업이익률'],['ratios','net_margin_pct','순이익률'],['ratios','debt_ratio_pct','부채비율']]){const row=element('tr','ratio-row');const th=element('th','',label);th.scope='row';row.append(th);for(const year of years){const period=comparisonPeriod(company,year);const value=period?.status==='ok'?period[group]?.[key]:null;row.append(element('td','',value==null?'자료 없음':`${fmt(value)}%`));}body.append(row);}
    const sourceRow=element('tr');const sourceLabel=element('th','','공시 원문');sourceLabel.scope='row';sourceRow.append(sourceLabel);for(const year of years){const period=comparisonPeriod(company,year);const cell=element('td');cell.append(period?.source_url?externalLink('보고서 원문 ↗',period.source_url):element('span','','자료 없음'));sourceRow.append(cell);}body.append(sourceRow);table.append(body);
    const scroll=element('div','comparison-table-scroll');scroll.tabIndex=0;scroll.setAttribute('role','region');scroll.setAttribute('aria-label',`${company.company_name||company.symbol} 재무 비교표, 가로로 스크롤할 수 있습니다`);scroll.append(table);section.append(scroll);
    for(const year of years){const period=comparisonPeriod(company,year);if(!period){section.append(element('p','data-unavailable',`${year} 사업연도: 자료 없음`));continue;}if(period.message)section.append(element('p',period.status==='ok'?'field-note':'data-unavailable',`${year} 사업연도: ${period.message}`));if(period.notes?.length){const notes=element('div','period-notes');notes.append(element('strong','',`${year} 사업연도 참고`));appendNotes(notes,period.notes);section.append(notes);}}
    target.append(section);
  }
}
function populateComparisonForm(data) {
  if(data?.companies?.length)$('comparison-symbols').value=data.companies.map(company=>company.symbol).join(', ');
  if(data?.years?.length){$('comparison-start').value=Math.min(...data.years);$('comparison-end').value=Math.max(...data.years);}
  if(data?.report_code)$('comparison-report').value=data.report_code;if(data?.basis)$('comparison-basis').value=data.basis;
}
function openComparison(data=null) {
  if(data){++comparisonRequest;renderComparison(data);populateComparisonForm(data);formStatus('comparison-result','대화에서 조회한 비교 근거입니다. 새로운 자료가 필요하면 다시 조회해 주세요.');}
  else if(!$('comparison-symbols').value)$('comparison-symbols').value=state.symbols.filter(validCompanySymbol).slice(0,3).join(', ');
  openDialog('comparison-dialog');
}
async function loadComparison(event) {
  event.preventDefault();const symbols=$('comparison-symbols').value.split(',').map(value=>value.trim().toUpperCase());const start=Number($('comparison-start').value),end=Number($('comparison-end').value);
  if(!symbols.length||symbols.length>3||symbols.some(symbol=>!validCompanySymbol(symbol))||new Set(symbols).size!==symbols.length){formStatus('comparison-result','중복 없이 종목코드 6자리를 최대 3개 입력해 주세요. 예: 005930, 000660',true);return;}
  if(!Number.isInteger(start)||!Number.isInteger(end)||start<2015||end>2100||end<start||end-start>4){formStatus('comparison-result','2015~2100년 중 시작·종료 사업연도를 순서대로 선택해 주세요. 한 번에 최대 5개 연도를 조회합니다.',true);return;}
  const request=++comparisonRequest;const button=$('comparison-submit');button.disabled=true;formStatus('comparison-result','DART 재무 자료를 조회하고 있습니다. 여러 기업·연도는 시간이 걸릴 수 있습니다.');
  const params=new URLSearchParams({symbols:symbols.join(','),start_year:String(start),end_year:String(end),report_code:$('comparison-report').value,basis:$('comparison-basis').value});
  try{const data=await authenticatedJSON('/api/financials?'+params.toString());if(request!==comparisonRequest)return;renderComparison(data);formStatus('comparison-result','조회가 끝났습니다. 자료가 없는 연도와 항목은 아래 안내를 확인하세요.');}
  catch(error){if(request===comparisonRequest)formStatus('comparison-result',error.message,true);}
  finally{button.disabled=false;}
}
async function saveDartKey(event) {
  event.preventDefault();let key=$('dart-key-input').value.trim();$('dart-key-input').value='';
  if(!key){formStatus('dart-key-result','발급받은 DART 인증키를 입력해 주세요.',true);return;}
  $('dart-key-submit').disabled=true;$('dart-key-clear').disabled=true;formStatus('dart-key-result','DART에서 인증키를 확인하고 있습니다…');
  try {await authenticatedJSON('/api/dart-key',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({api_key:key})});await checkStatus();formStatus('dart-key-result','연결을 확인했습니다. 이번 서버 실행 동안 공시·재무 자료를 조회할 수 있습니다.');}
  catch(error){formStatus('dart-key-result',String(error.message||'연결에 실패했습니다.').split(key).join('[인증키 숨김]'),true);}
  finally{key='';$('dart-key-input').value='';$('dart-key-submit').disabled=false;$('dart-key-clear').disabled=state.dart.key_source!=='session';}
}
async function clearDartKey() {
  $('dart-key-clear').disabled=true;$('dart-key-submit').disabled=true;$('dart-key-input').value='';
  try {await authenticatedJSON('/api/dart-key',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({clear:true})});await checkStatus();formStatus('dart-key-result','이번 실행에 저장한 인증키를 지웠습니다.');}
  catch(error){formStatus('dart-key-result',error.message,true);}
  finally{$('dart-key-submit').disabled=false;$('dart-key-clear').disabled=state.dart.key_source!=='session';}
}

function isDocumentFeedback(record) {return Boolean(record?.snapshot?.document_analysis||(Array.isArray(record?.snapshot?.document_evidence)&&record.snapshot.document_evidence.length)||Object.keys(record?.snapshot?.fact_catalog||{}).some(key=>key.startsWith('doc:')));}
function isConversationFeedback(record) {return record?.snapshot?.response_kind==='conversation';}
function feedbackSavedText(record) {return `PC에 저장됨 · ${isDocumentFeedback(record)?'본문 답변 기록':reviewStatuses[record?.review_status]||reviewStatuses.unreviewed} · 자동 학습 아님`;}
function syncFeedbackSavedStatus(record) {
  if(!record?.answer_id)return;
  document.querySelectorAll('.feedback-editor').forEach(editor=>{if(editor.dataset.answerId===record.answer_id){const status=editor.querySelector('.saved-status');if(status)status.textContent=feedbackSavedText(record);}});
}
function attachFeedbackEditor(container,{answerId,originalAnswer,record=null,onSaved=null,documentAnswer=false,conversationAnswer=false}) {
  const editor=element('div','feedback-editor');editor.dataset.answerId=answerId;const actions=element('div','answer-actions');const button=element('button','text-button',record?'수정 내용 편집':'오답 수정');button.type='button';const savedStatus=element('span','saved-status',record?feedbackSavedText(record):'');savedStatus.setAttribute('role','status');actions.append(button,savedStatus);editor.append(actions);
  const form=element('form','correction-form');form.hidden=true;const id=++feedbackEditorId;
  const help=element('p','field-note','수정하면 질문·원래 답변·분석 근거와 함께 이 PC에 저장됩니다. 모델을 자동으로 학습시키지는 않습니다. '+(documentAnswer||isDocumentFeedback(record)?'공시 본문을 포함한 답변은 기록 저장·내보내기만 지원합니다. 다음 조회에서 문단이 달라질 수 있어 승인한 근거의 재사용은 지원하지 않습니다.':conversationAnswer||isConversationFeedback(record)?'수정 기록에서 근거를 검토·승인하면 같은 질문·종목·보고 기간·기준의 답변에서 해당 근거를 우선 검토하도록 반영합니다. 수정 문장이나 과거 숫자를 복사하지 않으며, 수정 내용을 변경해 다시 저장하면 승인이 해제됩니다.':'수정 내용을 변경해 다시 저장하면 기존 승인은 해제되며 다시 검토해야 합니다.'));
  const answerLabel=element('label','', '올바른 답변');const corrected=element('textarea');corrected.id=`correction-answer-${id}`;corrected.rows=7;corrected.maxLength=12000;corrected.required=true;corrected.value=record?.corrected_answer??originalAnswer;answerLabel.htmlFor=corrected.id;
  const categoryLabel=element('label','','오류 유형');const category=element('select');category.id=`correction-category-${id}`;categoryLabel.htmlFor=category.id;for(const [value,label] of Object.entries(feedbackCategories)){const opt=element('option','',label);opt.value=value;category.append(opt);}category.value=record?.category||'factual';
  const reasonLabel=element('label','','수정 이유 (선택)');const reason=element('textarea');reason.id=`correction-reason-${id}`;reason.rows=2;reason.maxLength=2000;reason.value=record?.reason||'';reason.placeholder='어떤 내용이 틀렸는지, 확인한 근거는 무엇인지 적어 주세요.';reasonLabel.htmlFor=reason.id;
  const formActions=element('div','form-actions');const save=element('button','primary-button','수정 저장');save.type='submit';const cancel=element('button','secondary-button','취소');cancel.type='button';formActions.append(save,cancel);const status=element('p','form-status');status.hidden=true;status.setAttribute('role','status');
  form.append(help,answerLabel,corrected,categoryLabel,category,reasonLabel,reason,formActions,status);editor.append(form);container.append(editor);
  button.setAttribute('aria-expanded','false');form.id=`correction-form-${id}`;button.setAttribute('aria-controls',form.id);
  button.addEventListener('click',()=>{form.hidden=!form.hidden;button.setAttribute('aria-expanded',String(!form.hidden));if(!form.hidden)corrected.focus();});
  cancel.addEventListener('click',()=>{form.hidden=true;button.setAttribute('aria-expanded','false');button.focus();});
  form.addEventListener('submit',async event=>{
    event.preventDefault();if(!corrected.value.trim()){formStatus(status,'올바른 답변을 입력해 주세요.',true);return;}
    save.disabled=true;cancel.disabled=true;formStatus(status,'수정 내용을 저장하고 있습니다…');
    try {
      const result=await authenticatedJSON('/api/feedback',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({answer_id:answerId,corrected_answer:corrected.value.trim(),reason:reason.value.trim(),category:category.value})});
      record=result.record||result;button.textContent='수정 내용 편집';savedStatus.textContent=feedbackSavedText(record);syncFeedbackSavedStatus(record);form.hidden=true;button.setAttribute('aria-expanded','false');formStatus(status,'');
      await refreshFeedbackCounts();
      if(onSaved)onSaved(record);button.focus();
    } catch(error){formStatus(status,error.message,true);}
    finally{save.disabled=false;cancel.disabled=false;}
  });
}
function attachReviewControls(container,record,onReviewed) {
  const section=element('section','review-controls');section.append(element('h3','','다음 답변에서 우선 검토할 근거 선택'),element('p','field-note','아래 문장은 당시 자료입니다. 최대 8개 근거의 종류를 선택해 승인하면, 같은 질문·종목·보고 기간·기준의 대화형 답변에서 현재 자료 중 해당 근거를 우선 검토하도록 반영합니다. 승인한 문장이나 과거 숫자를 복사하지 않으며, 모델 학습이나 해당 내용의 채택을 보장하지 않습니다.'));
  const id=++feedbackEditorId;const modeLabel=element('label','','답변 유형');const mode=element('select');mode.id=`review-mode-${id}`;modeLabel.htmlFor=mode.id;for(const [value,label]of Object.entries(reviewModes)){const option=element('option','',label);option.value=value;mode.append(option);}mode.value=record.approved_mode||record.snapshot?.selection?.mode||'analysis';if(!mode.value)mode.value='analysis';section.append(modeLabel,mode);
  const fieldset=element('fieldset','review-facts');fieldset.append(element('legend','','당시 분석 근거 (최대 8개)'));
  const catalog=record.snapshot?.fact_catalog;const facts=catalog&&typeof catalog==='object'&&!Array.isArray(catalog)?Object.entries(catalog):[];
  const defaults=record.review_status==='approved'&&Array.isArray(record.approved_fact_ids)?record.approved_fact_ids:record.snapshot?.selection?.fact_ids||record.snapshot?.selected_fact_ids||[];
  const selected=new Set(Array.isArray(defaults)?defaults.slice(0,8):[]);const checkboxes=[];
  for(const [key,text]of facts) {
    const item=element('label','review-fact');const checkbox=element('input');checkbox.type='checkbox';checkbox.value=key;
    const reusable=!key.startsWith('doc:')&&!/:(?:filing_\d+|[^:]*status)$/.test(key);checkbox.dataset.reusable=String(reusable);checkbox.checked=reusable&&selected.has(key);
    const copy=element('span');copy.append(element('span','fact-text',String(text)));if(!reusable)copy.append(element('small','fact-unavailable','공시 순번·조회 상태는 다음 답변에 재사용하지 않습니다.'));item.append(checkbox,copy);fieldset.append(item);checkboxes.push(checkbox);
  }
  if(!facts.length)fieldset.append(element('p','field-note','이 기록에는 당시 분석 근거 목록이 없습니다. 승인할 근거를 확인할 수 없습니다.'));
  const selectionCount=element('p','review-count');selectionCount.setAttribute('aria-live','polite');section.append(fieldset,selectionCount);
  const status=element('p','form-status');status.hidden=true;status.setAttribute('role','status');
  const actions=element('div','form-actions');const approve=element('button','primary-button',record.review_status==='approved'?'승인 내용 갱신':'선택한 근거 승인');approve.type='button';const revoke=element('button','secondary-button','승인 취소 · 검토 전');revoke.type='button';revoke.hidden=record.review_status==='unreviewed'||!record.review_status;const reject=element('button','secondary-button','반려');reject.type='button';actions.append(approve,revoke,reject);section.append(actions,status);container.append(section);
  function updateSelection() {
    const selectableMode=['analysis','concept'].includes(mode.value);
    const compatible=input=>selectableMode&&(mode.value==='concept')===input.value.startsWith('concept:');
    for(const input of checkboxes)if(!compatible(input)||input.dataset.reusable==='false')input.checked=false;
    const count=checkboxes.filter(input=>input.checked).length;
    for(const input of checkboxes)input.disabled=!compatible(input)||input.dataset.reusable==='false'||(!input.checked&&count>=8);
    selectionCount.textContent=selectableMode?`${count} / 8개 선택 · ${mode.value==='concept'?'개념 설명 근거만 선택할 수 있습니다.':'개념 설명을 제외한 분석 근거만 선택할 수 있습니다.'}`:'이 답변 유형은 근거 선택 없이 안내합니다.';
    approve.disabled=selectableMode&&!facts.length;
  }
  mode.addEventListener('change',updateSelection);for(const checkbox of checkboxes)checkbox.addEventListener('change',updateSelection);updateSelection();
  async function review(reviewStatus) {
    const preferred=['analysis','concept'].includes(mode.value)?checkboxes.filter(input=>input.checked&&input.dataset.reusable==='true').map(input=>input.value):[];
    if(reviewStatus==='approved') {
      if(['analysis','concept'].includes(mode.value)&&!preferred.length){formStatus(status,'적용할 근거를 하나 이상 선택해 주세요.',true);return;}
      if(preferred.length>8){formStatus(status,'근거는 최대 8개까지 선택할 수 있습니다.',true);return;}
      if(mode.value==='concept'&&preferred.some(key=>!key.startsWith('concept:'))||mode.value==='analysis'&&preferred.some(key=>key.startsWith('concept:'))){formStatus(status,'답변 유형에 맞는 근거를 선택해 주세요. 개념 설명에는 개념 설명 근거만, 자료 분석에는 그 외 근거를 사용합니다.',true);return;}
    }
    for(const button of [approve,revoke,reject])button.disabled=true;mode.disabled=true;fieldset.disabled=true;formStatus(status,'검토 상태를 저장하고 있습니다…');
    try{const result=await authenticatedJSON('/api/feedback/review',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({record_id:record.id,status:reviewStatus,preferred_fact_ids:preferred,mode:mode.value})});const reviewed=result.record||result;syncFeedbackSavedStatus(reviewed);await refreshFeedbackCounts();onReviewed(reviewed);}
    catch(error){formStatus(status,error.message,true);}
    finally{for(const button of [approve,revoke,reject])button.disabled=false;mode.disabled=false;fieldset.disabled=false;updateSelection();}
  }
  approve.addEventListener('click',()=>review('approved'));revoke.addEventListener('click',()=>review('unreviewed'));reject.addEventListener('click',()=>review('rejected'));
}
function renderFeedbackRecord(record,open=false) {
  const detail=element('details','feedback-record');detail.open=open;const summary=element('summary');const question=String(record.snapshot?.question||'질문 정보 없음');const reviewStatus=Object.hasOwn(reviewStatuses,record.review_status)?record.review_status:'unreviewed';
  const documentAnswer=isDocumentFeedback(record),conversationAnswer=isConversationFeedback(record);const tags=element('span','record-tags');tags.append(element('span','record-category',feedbackCategories[record.category]||'기타'),element('span',`review-badge ${documentAnswer?'unreviewed':reviewStatus}`,documentAnswer?'본문 답변 기록':reviewStatuses[reviewStatus]));summary.append(tags,element('strong','',question),element('small','',dateTimeText(record.updated_at||record.created_at)));detail.append(summary);
  const content=element('div','record-content');content.append(element('h3','','질문'),element('p','record-text',question),element('h3','','원래 답변'),element('p','record-text',record.snapshot?.answer||'원래 답변 정보 없음'),element('h3','','수정한 답변'),element('p','record-text corrected-text',record.corrected_answer||''));
  if(record.reason)content.append(element('h3','','수정 이유'),element('p','record-text',record.reason));
  if(record.snapshot?.model)content.append(element('p','field-note',`답변 모델: ${record.snapshot.model}`));
  if(record.reviewed_at)content.append(element('p','field-note',`검토 시각: ${dateTimeText(record.reviewed_at)}`));
  const replace=updated=>{const next=renderFeedbackRecord(updated,true);detail.replaceWith(next);next.querySelector('summary').focus();};
  if(documentAnswer)attachDocumentEvidence(content,Array.isArray(record.snapshot?.document_evidence)?record.snapshot.document_evidence:[],record.snapshot?.document_analysis||null);
  if(record.answer_id)attachFeedbackEditor(content,{answerId:record.answer_id,originalAnswer:record.snapshot?.answer||'',record,onSaved:replace,documentAnswer,conversationAnswer});
  if(documentAnswer)content.append(element('p','document-record-note','공시 본문을 포함한 답변의 수정은 저장·내보내기만 지원합니다. 새 조회에서는 근거 문단이 달라질 수 있어 다음 답변에 승인 내용을 재사용하지 않습니다.'));else attachReviewControls(content,record,replace);detail.append(content);return detail;
}
async function loadFeedbackHistory(reset=true) {
  if(feedbackLoading)return;feedbackLoading=true;$('feedback-more').disabled=true;
  if(reset){feedbackOffset=0;$('feedback-list').replaceChildren();formStatus('feedback-result','저장된 수정 기록을 불러오고 있습니다…');}
  try {
    const result=await authenticatedJSON(`/api/feedback?limit=50&offset=${feedbackOffset}`);const records=Array.isArray(result.items)?result.items:[];updateFeedbackCount(result.total);renderFeedbackTotal();
    for(const record of records)$('feedback-list').append(renderFeedbackRecord(record));
    feedbackOffset+=records.length;$('feedback-more').hidden=feedbackOffset>=Number(result.total||0)||!records.length;
    formStatus('feedback-result',result.total?'':'아직 저장한 수정 기록이 없습니다. 대화 답변 아래의 ‘오답 수정’으로 첫 기록을 남길 수 있습니다.');
  } catch(error){formStatus('feedback-result',error.message,true);}
  finally{feedbackLoading=false;$('feedback-more').disabled=false;}
}
async function exportFeedback() {
  $('feedback-export').disabled=true;formStatus('feedback-result','수정 기록을 JSONL 파일로 준비하고 있습니다…');
  try {
    const response=await authenticatedFetch('/api/feedback/export');if(!response.ok){const error=await response.json();throw new Error(error.error||'내보내기에 실패했습니다.');}
    const blob=await response.blob();const url=URL.createObjectURL(blob);const link=element('a');link.href=url;link.download='jangmagam-feedback.jsonl';link.hidden=true;document.body.append(link);link.click();link.remove();setTimeout(()=>URL.revokeObjectURL(url),1000);formStatus('feedback-result','JSONL 파일을 내보냈습니다. 이 파일에는 저장한 질문과 답변, 수정 내용이 포함됩니다.');
  }catch(error){formStatus('feedback-result',error.message,true);}finally{$('feedback-export').disabled=false;}
}
document.querySelectorAll('[data-open-dart]').forEach(button=>button.addEventListener('click',()=>openDialog('dart-dialog')));
document.querySelectorAll('[data-open-feedback]').forEach(button=>button.addEventListener('click',()=>{openDialog('feedback-dialog');loadFeedbackHistory(true);refreshFeedbackCounts();}));
document.querySelectorAll('[data-open-company]').forEach(button=>button.addEventListener('click',openCompany));
document.querySelectorAll('[data-open-comparison]').forEach(button=>button.addEventListener('click',()=>openComparison()));
document.querySelectorAll('[data-open-document]').forEach(button=>button.addEventListener('click',openDocumentQuery));
document.querySelectorAll('[data-close-dialog]').forEach(button=>button.addEventListener('click',()=>$(button.dataset.closeDialog).close()));
$('dart-dialog').addEventListener('close',()=>{$('dart-key-input').value='';});
$('dart-key-form').addEventListener('submit',saveDartKey);$('dart-key-clear').addEventListener('click',clearDartKey);
$('feedback-more').addEventListener('click',()=>loadFeedbackHistory(false));$('feedback-export').addEventListener('click',exportFeedback);
for(const [index,kind]of evidenceKinds.entries()){$(kind+'-tab').addEventListener('click',()=>setEvidenceTab(kind));$(kind+'-tab').addEventListener('keydown',event=>{if(['ArrowLeft','ArrowRight','Home','End'].includes(event.key)){event.preventDefault();const next=event.key==='Home'?0:event.key==='End'?evidenceKinds.length-1:(index+(event.key==='ArrowRight'?1:-1)+evidenceKinds.length)%evidenceKinds.length;setEvidenceTab(evidenceKinds[next],true);}});}
$('company-form').addEventListener('submit',event=>{event.preventDefault();loadCompany();});
$('document-form').addEventListener('submit',sendDocumentQuestion);
$('comparison-form').addEventListener('submit',loadComparison);
$('comparison-evidence-open').addEventListener('click',()=>{if(state.comparisonData)openComparison(state.comparisonData);});
const currentKoreanYear=Number(new Intl.DateTimeFormat('en',{timeZone:'Asia/Seoul',year:'numeric'}).format(new Date()));
$('comparison-start').value=currentKoreanYear-3;$('comparison-end').value=currentKoreanYear-1;
$('document-year').value=currentKoreanYear-1;$('document-year').max=currentKoreanYear;
checkStatus();loadSymbol('KOSPI',false);checkEvaluation();
