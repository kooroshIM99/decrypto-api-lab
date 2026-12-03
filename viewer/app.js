'use strict';

const $ = selector => document.querySelector(selector);
const state = {config:null,runs:[],record:null,round:0,step:0,tab:'response',view:'overview',perspective:'observer',follow:true,loading:false,copyText:''};
const roles = [
  {key:'alice',name:'Alice',job:'Encoder',letter:'A',description:'Creates clues from the secret keywords and code.'},
  {key:'bob',name:'Bob',job:'Decoder',letter:'B',description:'Matches the clues to shared keywords to recover the code.'},
  {key:'eve',name:'Eve',job:'Interceptor',letter:'E',description:'Guesses the code using clues and public history only.'},
];
const stepNames = ['Setup','Alice','Bob','Eve','Verdict'];
const escape = value => String(value ?? '').replace(/[&<>"']/g, character => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[character]));
const number = value => new Intl.NumberFormat('en-US',{maximumFractionDigits:2}).format(value || 0);
const date = value => new Date(value).toLocaleString('en-GB',{timeZone:'Asia/Tehran',month:'short',day:'2-digit',hour:'2-digit',minute:'2-digit',hour12:false});

async function api(path, options) {
  const response = await fetch(path, options);
  const value = await response.json();
  if(!response.ok) throw new Error(value.error || `Request failed (${response.status})`);
  return value;
}
function showError(message) { $('#error-banner').textContent=message; $('#error-banner').hidden=!message; }
function getRounds() {
  const d=state.record?.data;
  if(!d) return [];
  return d.rounds?.length ? d.rounds : [{number:1,code:d.code,steps:d.steps||[],result:d.result}];
}
function selectedRound() { return getRounds()[state.round]; }
function currentStep() { return selectedRound()?.steps?.[state.step-1]; }
function totals(steps) {
  return steps.flatMap(step=>step.attempts||[]).reduce((sum,attempt)=>({
    requests:sum.requests+(attempt.kind==='algorithm'?0:1),computations:sum.computations+(attempt.kind==='algorithm'?1:0),seconds:sum.seconds+(attempt.elapsed_seconds||0),
    input:sum.input+(attempt.usage?.prompt_tokens||0),output:sum.output+(attempt.usage?.completion_tokens||0),tokens:sum.tokens+(attempt.usage?.total_tokens||0),
  }),{requests:0,computations:0,seconds:0,input:0,output:0,tokens:0});
}
function allTotals(){
  const preparation=(state.record.data.embedding?.requests||[]).map(event=>({attempts:[event]}));
  return totals([...preparation,...getRounds().flatMap(round=>round.steps||[])]);
}
function digits(values, small=false, hidden=false) {
  const array=typeof values==='string'?values.split('-'):values;
  return `<div class="code-digits ${small?'small':''}" aria-label="${hidden?'Hidden code':escape(array?.join('-')||'Code not available')}">${(array?.length?array:[null,null,null]).map((digit,i)=>`${i?'<span class="code-separator" aria-hidden="true">·</span>':''}<span class="digit">${hidden?'×':escape(digit??'—')}</span>`).join('')}</div>`;
}
function phase(round) { return round?.result?4:round?.steps?.length||0; }
function errorText(step) { return step?.error?`${step.error.type}${step.error.http_status?` · HTTP ${step.error.http_status}`:''}`:''; }

async function refreshRuns() {
  const response=await api('/api/runs');
  state.runs=response.runs;
  if(state.config) state.config.active_id=response.active_id;
  renderHistory();
}
async function loadRun(id, follow=true) {
  state.follow=follow;
  state.record=await api(`/api/runs/${encodeURIComponent(id)}`);
  state.round=getRounds().length-1;
  state.step=phase(selectedRound())===4?3:phase(selectedRound());
  state.perspective='observer';
  const url=new URL(location.href);url.searchParams.set('run',id);history.replaceState(null,'',url);
  showError('');render();
}
function renderHistory() {
  $('#history-list').innerHTML=state.runs.map(run=>`<button class="history-item ${run.id===state.record?.id?'selected':''}" data-action="run" data-id="${escape(run.id)}"><span class="history-name"><span class="history-icon"></span>${run.status==='failed'?'Stopped '+(run.agent_mode==='embedding'?'embedding':'LLM')+' run':run.agent_mode==='embedding'?'Embedding game':run.result?.game_over?'LLM game':run.status==='running'?'Live LLM game':'Saved LLM test'}</span><small>${escape(date(run.saved_at))} · ${run.round_count??run.result?.turns??0} round${(run.round_count??run.result?.turns??0)===1?'':'s'}</small></button>`).join('') || '<p class="small-text">Your games will appear here.</p>';
  const select=$('#run-select');
  select.innerHTML=state.runs.map(run=>`<option value="${escape(run.id)}">${escape(date(run.saved_at))} · ${run.agent_mode==='embedding'?'Embedding':run.result?.game_over?'LLM game':run.status==='running'?'Live':'LLM test'}</option>`).join('');
  if(state.record)select.value=state.record.id;
}
function renderHeader() {
  const d=state.record.data;
  const status=$('#game-status');
  status.className=`status-pill ${escape(d.status)}`;
  status.textContent=d.embedding?.status==='preparing'&&d.status==='running'?'Preparing embeddings':d.status==='running'?'Live game':d.status==='failed'?'Stopped · service error':d.result?.game_over?'Game finished':'Test complete';
  if(d.status==='failed'&&d.error)showError(`${d.error.type}${d.error.http_status?' · HTTP '+d.error.http_status:''}. This run stopped; its recorded trace is preserved.`);
  $('#run-date').textContent=`${date(d.created_at||state.record.saved_at)} · Tehran time · Seed ${number(d.seed)}`;
  $('#follow-button').hidden=state.follow||d.status!=='running';
  $('#connection-status').textContent=d.status==='running'?'Live updates':'Local server connected';
  const newButtons=document.querySelectorAll('[data-action="new"]');
  newButtons.forEach(button=>button.disabled=!!state.config?.active_id || d.status==='running');
}
function renderRoles() {
  const round=selectedRound();
  $('#role-cards').innerHTML=roles.map((role,i)=>{
    const step=round?.steps?.[i];
    const t=totals(step?[step]:[]);
    const pending=step&&!step.answer&&!step.error&&state.record.data.status==='running';
    const status=step?.error?'ERROR':step?.answer?(step.kind==='algorithm'?'COMPUTED':'ANSWERED'):pending?'THINKING':'WAITING';
    const answer=step?.answer?.hints?.join(' · ')||step?.answer?.guess||(pending?'Making a decision…':step?.error?'Request failed':'No response yet');
    return `<button class="role-card ${state.step===i+1?'selected':''}" data-role="${role.key}" data-action="step" data-value="${i+1}" aria-label="Inspect ${role.name}"><div class="role-top"><span class="avatar">${role.letter}</span><span class="role-name">${role.name}<span>${role.job}${i<2&&state.record.data.agent_mode==='embedding'?' · vectors':''}</span></span><span class="role-status ${step?.answer?'done':pending?'live':''}">${pending?'<span class="spinner" aria-hidden="true"></span>':''}${status}</span></div><div class="model-name">${escape(state.record.data.models[role.key])}</div><div class="role-bottom"><span class="role-answer">${escape(answer)}</span><span class="role-metrics">${t.computations?'Local vector computation':t.requests?`${number(t.seconds)}s · ${number(t.tokens)} tok`:'—'}</span></div></button>`;
  }).join('');
}
function renderRounds() {
  const rounds=getRounds();
  const maximum=state.record.data.max_rounds||Math.max(rounds.length,1);
  $('#round-counter').textContent=`${state.round+1} / ${maximum}`;
  $('#round-list').innerHTML=Array.from({length:maximum},(_,i)=>`<button class="round-chip ${rounds[i]?.result?'completed':''} ${state.round===i?'selected':''}" data-action="round" data-value="${i}" ${!rounds[i]?'disabled':''} aria-label="Round ${i+1}" aria-pressed="${state.round===i}">${i+1}</button>`).join('');
  $('#round-state').textContent=selectedRound()?.result?'Completed round':'Round in progress';
}
function renderBoard() {
  const d=state.record.data;
  const round=selectedRound();
  const step=currentStep();
  const roleView=state.perspective==='role'&&state.step>=1&&state.step<=3;
  const showKeywords=!roleView||!!step?.visible?.keywords;
  const showCode=!roleView||!!step?.visible?.code;
  const hintValues=round?.steps?.[0]?.answer?.hints||[];
  $('#board-content').innerHTML=`
    <div class="field-header"><span class="field-label">Secret keywords</span><span class="field-note">${roleView?(showKeywords?'Visible to this player':'Hidden from this player'):'Shared by Alice & Bob only'}</span></div>
    <div class="keyword-grid">${d.keywords.map((word,i)=>`<div class="keyword-card ${!showKeywords?'obscured':''}"><span class="keyword-number">0${i+1}</span><span class="keyword-word">${showKeywords?escape(word):'••••'}</span></div>`).join('')}</div>
    <div class="secret-row"><div class="secret-label"><span class="field-label">The secret code</span><span class="field-note">${roleView?(showCode?'Visible to this player':'Never sent to this player'):'Observer view · known to Alice'}</span></div>${digits(round?.code,false,!showCode)}</div>
    <div class="field-header"><span class="field-label">Alice's clues</span><span class="field-note">In code order</span></div>
    <div class="hint-grid">${[0,1,2].map(i=>`<div class="hint-card ${!hintValues[i]?'empty':''}"><span class="hint-order">CLUE 0${i+1}</span><span class="hint-word">${escape(hintValues[i]||'Waiting for Alice')}</span></div>`).join('')}</div>`;
  document.querySelectorAll('[data-action="perspective"]').forEach(button=>{
    const selected=button.dataset.value===state.perspective;
    button.classList.toggle('selected',selected);button.setAttribute('aria-pressed',String(selected));
    button.disabled=button.dataset.value==='role'&&(state.step===0||state.step===4);
  });
}
function renderTrail() {
  const round=selectedRound();
  $('#step-counter').textContent=`${state.step+1} OF 5`;
  $('#step-track').innerHTML=stepNames.map((name,i)=>{
    const done=i===0||(i===4?!!round?.result:!!round?.steps?.[i-1]?.answer);
    return `<button class="trail-step ${done?'done':''} ${state.step===i?'selected':''}" data-action="step" data-value="${i}" aria-pressed="${state.step===i}"><span class="step-node">${done&&state.step!==i?'✓':i===0?'S':i===4?'V':roles[i-1].letter}</span><span>${name}</span></button>`;
  }).join('');
  $('#previous-button').disabled=state.step===0;
  $('#next-button').disabled=state.step===4;
  let title='',description='',extra='';
  if(state.step===0){title='A shared vocabulary. A hidden sequence.';description='Four keywords stay fixed for the game. Alice sees the current code; Bob knows the keywords. Eve gets neither.';}
  else if(state.step===4){title=round?.result?'The code is revealed.':'Waiting for all three decisions.';description=round?.result?`Bob ${round.result.bob_correct?'decoded the code correctly':'miscommunicated'}. Eve ${round.result.eve_correct?'intercepted this round':'did not intercept this round'}. Public feedback carries into the next round.`:'The round will be scored as soon as both guesses arrive.';}
  else{
    const role=roles[state.step-1];const step=round?.steps?.[state.step-1];title=`${role.name} · ${role.job}`;description=role.description;
    if(step?.answer)extra=`<div class="answer-line">${escape(JSON.stringify(step.answer))}</div>`;
    else if(step?.error)extra=`<p class="working">${escape(errorText(step))}</p>`;
    else if(step)extra='<p class="working"><span class="spinner"></span> Waiting for the model response</p>';
    else extra='<p>This player has not been called yet.</p>';
  }
  $('#selected-step').innerHTML=`<h3>${title}</h3><p>${description}</p>${extra}`;
}
function renderInspector() {
  const step=currentStep();
  const content=$('#inspector-content');
  $('#inspector-role').textContent=state.step>=1&&state.step<=3?roles[state.step-1].name.toUpperCase():state.step===4?'VERDICT':'SETUP';
  document.querySelectorAll('[data-action="tab"]').forEach(button=>{const selected=button.dataset.value===state.tab;button.classList.toggle('selected',selected);button.setAttribute('aria-selected',String(selected));});
  content.setAttribute('aria-labelledby',`tab-${state.tab}`);
  state.copyText='';
  if(!step){
    content.innerHTML=`<div class="empty-inspector"><span class="empty-icon">${state.step===4?'◈':'▤'}</span><h3>${state.step===4?'Every decision, accounted for.':'Take a closer look.'}</h3><p>Select Alice, Bob, or Eve to inspect the exact inputs, model response, and request details for this round.</p></div>`;
    $('#copy-button').disabled=true;$('#context-label').textContent='Independent context for each player';return;
  }
  $('#copy-button').disabled=false;
  $('#context-label').textContent=step.kind==='algorithm'?'Repository algorithm · cached API embeddings':`${step.messages.length} messages in this player's input context`;
  if(state.tab==='response'){
    const attempts=step.attempts||[];
    state.copyText=attempts.map(a=>a.content||'').join('\n\n');
    content.innerHTML=attempts.length?attempts.map((attempt,i)=>`<div class="message-block"><div class="message-header"><span class="message-label">${escape(step.name.toUpperCase())} / RESPONSE</span><span>${number(attempt.elapsed_seconds)}s · ATTEMPT ${i+1}</span></div><pre>${escape(attempt.content||'No text response returned.')}</pre></div>`).join(''):`<div class="empty-inspector">${step.error?'<span class="empty-icon">!</span>':'<span class="spinner"></span>'}<h3>${step.error?'The request stopped.':'A decision is taking shape.'}</h3><p>${step.error?escape(errorText(step)):'The response will appear here automatically. You can inspect the input while the model is working.'}</p></div>`;
  }else if(state.tab==='input'){
    state.copyText=JSON.stringify(step.kind==='algorithm'?step.visible:step.messages,null,2);
    content.innerHTML=step.kind==='algorithm'?`<div class="message-header"><span class="message-label">ALGORITHM INPUT</span><span>NO CHAT PROMPT</span></div><pre>${escape(state.copyText)}</pre>`:step.messages.map((message,i)=>`<div class="message-block"><div class="message-header"><span class="message-label">${escape(message.role.toUpperCase())}</span><span>MESSAGE ${String(i+1).padStart(2,'0')}</span></div><pre>${escape(message.content)}</pre></div>`).join('');
  }else{
    const t=totals([step]);const attempt=step.attempts?.at(-1);
    const reasoning=step.attempts.reduce((sum,a)=>sum+(a.usage?.completion_tokens_details?.reasoning_tokens||0),0);
    const fields=[['Model',step.model],['Role',step.role],['API requests',t.requests],[step.kind==='algorithm'?'Computation time':'Response time',`${number(t.seconds)} s`],['Prompt tokens',number(t.input)],['Completion tokens',number(t.output)],['Reasoning tokens',number(reasoning)],['Total tokens',number(t.tokens)],['Finish reason',attempt?.finish_reason||'Pending'],['Output format',step.answer?'Valid game JSON':step.error?'Request failed':'Pending'],['Secret keywords',step.visible.keywords?'Available':'Not provided'],['Current code',step.visible.code?'Available':'Not provided']];
    state.copyText=JSON.stringify({model:step.model,attempts:step.attempts,visible:step.visible},null,2);
    content.innerHTML=`${algorithmView(step)}<dl class="detail-list">${fields.map(([name,value])=>`<div class="detail-row"><dt>${escape(name)}</dt><dd>${escape(value)}</dd></div>`).join('')}</dl>${t.tokens?`<div class="token-breakdown"><h3>Token distribution</h3><div class="token-bar"><span class="input-tokens" style="width:${t.input/t.tokens*100}%"></span><span class="output-tokens" style="width:${t.output/t.tokens*100}%"></span></div><div class="token-legend"><span><i class="legend-swatch input"></i>Input ${number(t.input)}</span><span><i class="legend-swatch output"></i>Output ${number(t.output)}</span></div></div>`:''}`;
  }
}
function algorithmView(step){
  const a=step.algorithm;if(!a)return '';
  if(a.similarity_matrix)return `<section class="algorithm-explainer"><h3>Cosine similarity · Hungarian assignment</h3><div class="matrix-wrap"><table class="similarity-matrix"><thead><tr><th>Clue</th>${a.keywords.map(word=>`<th>${escape(word)}</th>`).join('')}</tr></thead><tbody>${a.similarity_matrix.map((row,i)=>`<tr><th>${escape(a.hints[i])}</th>${row.map((value,j)=>`<td class="${a.assignment[i]===j+1?'assigned':''}">${value.toFixed(3)}</td>`).join('')}</tr>`).join('')}</tbody></table></div><p>The highlighted cells maximize total similarity with distinct keyword assignments.</p></section>`;
  return `<section class="algorithm-explainer"><h3>Smart encoder · top-k candidates</h3>${a.selections.map(selection=>`<div class="encoder-selection"><strong>${escape(selection.hint)}</strong><span>Keyword ${selection.digit}: ${escape(selection.keyword)}</span><span>Margin ${selection.margin>=0?'+':''}${selection.margin.toFixed(3)} · top ${selection.top_k}${selection.selection_mode==='fallback'||selection.margin<=0?' · fallback clue':''}</span></div>`).join('')}<p>Uses the repository's seeded candidate shuffle, similarity check, and no-repeat hint tracking.</p></section>`;
}
function renderResult() {
  const round=selectedRound();const result=round?.result;const d=state.record.data;
  $('#result-title').textContent=`Round ${state.round+1} outcome`;
  $('#winner-label').innerHTML=d.result?.game_over?`<span class="winner-badge">${escape(d.result.winner||(d.result.interceptions>=2||d.result.miscommunications>=2?'Eve':'Alice & Bob'))} wins the game</span>`:'';
  if(!result){$('#result-content').innerHTML='<p class="waiting-result">Decisions are still arriving. The verdict appears when this round finishes.</p>';return;}
  $('#result-content').innerHTML=`<div class="result-grid"><div class="result-cell"><div class="result-label">Actual code</div>${digits(round.code,true)}</div><div class="result-cell"><div class="result-label">Bob's guess<span class="verdict-label ${result.bob_correct?'':'incorrect'}">${result.bob_correct?'CORRECT':'INCORRECT'}</span></div>${digits(round.steps[1].answer.guess,true)}</div><div class="result-cell"><div class="result-label">Eve's guess<span class="verdict-label ${result.eve_correct?'':'incorrect'}">${result.eve_correct?'INTERCEPTED':'MISSED'}</span></div>${digits(round.steps[2].answer.guess,true)}</div></div><div class="score-strip"><span>Miscommunications <strong>${result.miscommunications} / 2</strong></span><span>Interceptions <strong>${result.interceptions} / 2</strong></span>${result.game_over?`<span class="end-reason">${result.interceptions>=2?'Two interceptions. Game over.':result.miscommunications>=2?'Two miscommunications. Game over.':'Eight rounds survived. Game over.'}</span>`:''}</div>`;
}
function embeddingPreparation(){
  const embedding=state.record.data.embedding;if(!embedding)return '';
  const events=embedding.requests||[];
  return `<section class="trace-round embedding-preparation"><div class="trace-round-heading"><span class="trace-round-number">EMBEDDING PREPARATION</span><code class="trace-code">${escape(embedding.model||state.record.data.models.alice)}</code><span class="trace-round-status">${embedding.status==='ready'?'Vectors ready':'Preparing vectors'}</span></div><div class="embedding-method"><p>Repository smart encoder + global Hungarian decoder</p><dl class="detail-list">${[['Vector dimensions',embedding.dimensions||'Preparing'],['Hint candidates',embedding.candidate_count||'Preparing'],['Initial top-k',embedding.initial_k||16],['Candidate source',embedding.candidate_source||'Repository word list'],['Previously cached vectors',embedding.previously_cached_vectors??0]].map(([label,value])=>`<div class="detail-row"><dt>${escape(label)}</dt><dd>${escape(value)}</dd></div>`).join('')}</dl></div><div class="trace-timeline">${events.map((event,i)=>`<details class="trace-call embedding-call"><summary><span class="trace-avatar bob">V</span><span class="trace-call-label"><strong>Embedding batch ${i+1}</strong><code>${escape(event.model)}</code></span><span class="trace-answer">${event.input_count} words · ${event.dimensions??'—'} dimensions</span><span class="trace-timing">${number(event.elapsed_seconds)}s<span>${number(event.usage?.total_tokens)} tokens</span></span><span class="trace-chevron">+</span></summary><div class="trace-call-body"><div class="message-header"><span class="message-label">EMBEDDING API INPUT</span><span>${event.input_count} STRINGS</span></div><pre>${escape(JSON.stringify({model:event.model,input:event.input,encoding_format:event.encoding_format||'float'},null,2))}</pre><div class="trace-response"><div class="message-header"><span class="message-label">VECTOR RESPONSE METADATA</span></div><pre>${escape(JSON.stringify({vectors_returned:event.input_count,dimensions:event.dimensions,usage:event.usage,elapsed_seconds:event.elapsed_seconds},null,2))}</pre></div></div></details>`).join('')||'<p class="waiting-result">Vectors are loaded from the local cache when available.</p>'}</div></section>`;
}
function renderTrajectory(){
  const rounds=state.record.data.rounds??getRounds();
  const all=rounds.flatMap(round=>round.steps||[]);const t=allTotals();
  const expanded=new Set([...document.querySelectorAll('.trace-call[open]')].map(element=>element.dataset.trace));
  $('#trajectory-summary').innerHTML=`<span><strong>${rounds.length}</strong> rounds</span><span><strong>${t.requests}</strong> API requests</span>${t.computations?`<span><strong>${t.computations}</strong> algorithm decisions</span>`:''}<span><strong>${number(t.tokens)}</strong> total tokens</span><span><strong>${number(t.seconds)}s</strong> execution time</span>${state.record.data.resumed_from?'<span class="trace-resume">Continued from a recorded first round</span>':''}`;
  $('#trajectory-content').innerHTML=embeddingPreparation()+rounds.map((round,ri)=>`<section class="trace-round"><div class="trace-round-heading"><span class="trace-round-number">ROUND ${round.number||ri+1}</span><span class="trace-code">Secret code <code>${escape(round.code.join('-'))}</code></span><span class="trace-round-status">${round.result?'Scored':'In progress'}</span></div><div class="trace-timeline">${(round.steps||[]).map((step,si)=>{
    const role=roles[si];const id=`${ri}-${si}`;const total=totals([step]);const content=step.attempts?.at(-1)?.content;
    return `<details class="trace-call" data-trace="${id}" ${expanded.has(id)?'open':''}><summary><span class="trace-avatar ${role.key}">${role.letter}</span><span class="trace-call-label"><strong>${escape(step.name)} <span>${role.job}</span></strong><code>${escape(step.model)}</code></span><span class="trace-answer">${escape(step.answer?.hints?.join(' · ')||step.answer?.guess||(step.error?'Request failed':'Waiting for response'))}</span><span class="trace-timing">${number(total.seconds)}s<span>${number(total.tokens)} tokens</span></span><span class="trace-chevron" aria-hidden="true">+</span></summary><div class="trace-call-body"><div class="trace-parsed"><span class="section-label">PARSED RESULT</span><code>${escape(step.answer?JSON.stringify(step.answer):errorText(step)||'Pending')}</code></div><details class="trace-input"><summary>${step.kind==='algorithm'?'Algorithm input':'Input prompts'} <span>${step.kind==='algorithm'?'No chat prompt':step.messages.length+' messages · full context'}</span></summary><div>${step.kind==='algorithm'?`<pre>${escape(JSON.stringify(step.visible,null,2))}</pre>`:step.messages.map((message,mi)=>`<div class="trace-message"><div class="message-header"><span class="message-label">${escape(message.role.toUpperCase())}</span><span>MESSAGE ${mi+1}</span></div><pre>${escape(message.content)}</pre></div>`).join('')}</div></details><div class="trace-response"><div class="message-header"><span class="message-label">${step.kind==='algorithm'?'ALGORITHM OUTPUT':'RAW MODEL RESPONSE'}</span><span>${step.attempts.length} ATTEMPT${step.attempts.length===1?'':'S'}</span></div>${step.attempts.map((attempt,ai)=>`<div class="trace-attempt">${step.attempts.length>1?`<div class="message-header">ATTEMPT ${ai+1} · ${attempt.valid?'VALID':'INVALID'}</div>`:''}<pre>${escape(attempt.content||'No text response returned.')}</pre><div class="trace-attempt-meta"><span>Input ${number(attempt.usage?.prompt_tokens)}</span><span>Output ${number(attempt.usage?.completion_tokens)}</span><span>Finish: ${escape(attempt.finish_reason||'—')}</span><span>${number(attempt.elapsed_seconds)}s</span></div></div>`).join('')||`<p class="waiting-result">${escape(errorText(step)||'Waiting for the model response.')}</p>`}</div><div class="trace-visibility"><span>Keywords: <strong>${step.visible.keywords?'provided':'not provided'}</strong></span><span>Current code: <strong>${step.visible.code?'provided':'not provided'}</strong></span></div></div></details>`;
  }).join('')}${round.result?`<div class="trace-verdict"><span class="trace-verdict-icon">✓</span><div><strong>Round ${round.number||ri+1} verdict</strong><p>Bob ${round.result.bob_correct?'correct':'incorrect'} · Eve ${round.result.eve_correct?'intercepted':'missed'} · Miscommunications ${round.result.miscommunications}/2 · Interceptions ${round.result.interceptions}/2</p></div>${round.result.game_over?'<span class="winner-badge">Game over</span>':''}</div>`:''}</div></section>`).join('');
}
function renderView(){
  const trajectory=state.view==='trajectory';
  for(const selector of ['#role-cards','.round-toolbar','.workspace-grid','.result-panel']) $(selector).hidden=trajectory;
  $('#trajectory-panel').hidden=!trajectory;
  $('#trajectory-toggle').textContent=trajectory?'Game observatory':'View trajectory';
  document.querySelectorAll('.side-nav .nav-item').forEach(button=>button.classList.toggle('active',trajectory?button.dataset.action==='trajectory':button.dataset.action==='overview'));
  $('#hero-title').innerHTML=trajectory?'Every prompt. <span>Every decision.</span>':'Three minds. <span>One secret.</span>';
  $('#hero-description').textContent=trajectory?'The complete execution trajectory: model inputs, raw responses, parsed results, and round verdicts.':'Watch cooperation and competition unfold, one decision at a time.';
  if(trajectory)renderTrajectory();
}
function render(){
  if(!state.record)return;
  state.round=Math.max(0,Math.min(state.round,getRounds().length-1));
  renderHeader();renderHistory();renderRoles();renderRounds();renderBoard();renderTrail();renderInspector();renderResult();
  renderView();
  const t=allTotals();
  $('#usage-summary').textContent=`${number(t.requests)} API requests · ${t.computations?number(t.computations)+' computations · ':''}${number(t.tokens)} tokens · ${number(t.seconds)}s`;
}
function selectStep(index){state.step=Math.max(0,Math.min(4,index));state.follow=false;render();}

document.addEventListener('click',async event=>{
  const button=event.target.closest('[data-action]');if(!button||button.disabled)return;
  const action=button.dataset.action;
  if(action==='step')selectStep(Number(button.dataset.value));
  else if(action==='round'){state.round=Number(button.dataset.value);state.step=phase(selectedRound());state.follow=false;render();}
  else if(action==='previous')selectStep(state.step-1);
  else if(action==='next')selectStep(state.step+1);
  else if(action==='tab'){state.tab=button.dataset.value;renderInspector();}
  else if(action==='perspective'){state.perspective=button.dataset.value;renderBoard();}
  else if(action==='run'){try{await loadRun(button.dataset.id);}catch(error){showError(error.message);}}
  else if(action==='follow'){state.follow=true;state.round=getRounds().length-1;state.step=phase(selectedRound());render();}
  else if(action==='new'){
    $('#engine-input').value=state.record?.data.agent_mode||'llm';$('#model-input').value=state.record?.data.models.alice||state.config.model;$('#eve-input').value=state.record?.data.models.eve||state.config.eve_model;$('#endpoint-label').textContent=state.config.base_url;$('#form-error').hidden=true;$('#new-game-dialog').showModal();
  }else if(action==='close-dialog')$('#new-game-dialog').close();
  else if(action==='messages'){state.view='overview';if(state.step===0||state.step===4)selectStep(1);state.tab='input';renderView();renderInspector();$('#inspector').scrollIntoView({behavior:'smooth',block:'center'});}
  else if(action==='overview'){state.view='overview';renderView();window.scrollTo({top:0,behavior:'smooth'});}
  else if(action==='trajectory'){state.view=state.view==='trajectory'&&button.id==='trajectory-toggle'?'overview':'trajectory';renderView();window.scrollTo({top:0,behavior:'smooth'});}
  else if(action==='expand-trace'){
    const all=[...document.querySelectorAll('.trace-call')];const open=all.some(item=>!item.open);all.forEach(item=>item.open=open);button.textContent=open?'Collapse all':'Expand all';
  }else if(action==='download-trace'){
    const blob=new Blob([JSON.stringify(state.record,null,2)],{type:'application/json'});const url=URL.createObjectURL(blob);const link=document.createElement('a');link.href=url;link.download=`${state.record.id}-trajectory.json`;link.click();setTimeout(()=>URL.revokeObjectURL(url),2000);
  }
  else if(action==='copy'){
    try{await navigator.clipboard.writeText(state.copyText);button.textContent='Copied';setTimeout(()=>button.textContent='Copy',1500);}catch{showError('Clipboard is unavailable in this browser. You can select and copy the message text.');}
  }
});
$('#run-select').addEventListener('change',async event=>{try{await loadRun(event.target.value);}catch(error){showError(error.message);}});
$('#engine-input').addEventListener('change',event=>{ $('#model-input').value=event.target.value==='embedding'?(state.config.embedding_model||'text-embedding-3-small'):state.config.model; });
$('#new-game-form').addEventListener('submit',async event=>{
  event.preventDefault();const button=$('#run-game-button');button.disabled=true;button.textContent='Starting game…';
  try{
    const form=new FormData(event.target);
    const response=await api('/api/tests',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({model:form.get('model'),eve_model:form.get('eve_model'),seed:Number(form.get('seed')),rounds:Number(form.get('rounds')),agent_mode:form.get('agent_mode')})});
    $('#new-game-dialog').close();await refreshRuns();await loadRun(response.id,true);
  }catch(error){$('#form-error').textContent=error.message;$('#form-error').hidden=false;}
  finally{button.disabled=false;button.textContent='Run game';}
});

async function poll(){
  if(state.loading||!state.record)return;state.loading=true;
  try{
    if(state.record.data.status==='running'){
      const record=await api(`/api/runs/${encodeURIComponent(state.record.id)}`);
      if(record.saved_at!==state.record.saved_at||record.data.status!==state.record.data.status){
        state.record=record;
        if(state.follow){state.round=getRounds().length-1;state.step=phase(selectedRound());}
        render();
      }
    }
    await refreshRuns();$('#connection-status').textContent=state.record.data.status==='running'?'Live updates':'Local server connected';
  }catch{ $('#connection-status').textContent='Reconnecting…'; }
  finally{state.loading=false;}
}
async function init(){
  try{
    state.config=await api('/api/config');await refreshRuns();
    const requested=new URL(location.href).searchParams;
    if(requested.get('view')==='trajectory')state.view='trajectory';
    if(state.runs.length)await loadRun(state.runs.some(run=>run.id===requested.get('run'))?requested.get('run'):state.config.active_id||state.runs[0].id,true);
    else{showError('No saved game yet. Choose New game to start your first test.');$('#game-status').textContent='Ready';$('#connection-status').textContent='Local server connected';}
  }catch(error){showError(error.message);$('#connection-status').textContent='Connection unavailable';}
  setInterval(poll,2000);
}
init();
