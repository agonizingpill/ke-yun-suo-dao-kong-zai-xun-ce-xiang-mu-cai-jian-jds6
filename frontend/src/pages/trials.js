import {cardHead, label, note} from '../components/board.js';
import {formData, handle, inlineError} from '../form.js';
import {esc} from '../format.js';
import {client, member} from '../session.js';
import {panelStates, shifts, trialStates} from '../types.js';

function predictionText(value) {
  if (value === null || value === undefined) return '—';
  return value ? '预测需复看' : '预测无需复看';
}

function versionLine(title, version, missed, scored) {
  if (!version) {
    return `<p class="version-line absent"><span>${esc(title)}</span> 预测未存 ${scored ? '' : '（交结论时缺席）'}</p>`;
  }
  const bad = scored && missed;
  return `<p class="version-line ${bad ? 'miss' : 'ok'}"><span>${esc(title)}</span>
    <strong>${esc(predictionText(version.predicted))}</strong>
    ${bad ? label('漏了这趟', 'locked') : scored ? label('未漏', 'kept') : label('晚到补存 · 不计分', 'omitted')}</p>`;
}

function conclusionBlock(runState) {
  if (!runState) return note('此班还没有可核对的班次读数。');
  const conclusion = runState.conclusion;
  if (!conclusion) {
    return `<div class="conclusion-box" data-conclusion-box="${runState.id}">
      <p class="sub">复看员盲核：先提交结论，之后才看得到裁减、全项两版预测。</p>
      <form data-conclusion-form="${runState.id}">
        <label>核对备注（可选）<input name="note" maxlength="300" placeholder="例如：第 3 镜头复核无异常"></label>
        <div class="two-buttons">
          <button type="submit" name="choice" value="true">结论：该复看</button>
          <button type="submit" name="choice" value="false" class="subtle">结论：无需复看</button>
        </div>${inlineError}</form></div>`;
  }
  const versions = runState.prediction_versions || {};
  const scored = !!conclusion.scored;
  return `<div class="conclusion-box done" data-conclusion-box="${runState.id}">
    <p><strong>复看结论：${conclusion.conclusion ? '该复看' : '无需复看'}</strong>
      ${label(scored ? '本趟计分' : '本趟不计分', scored ? 'kept' : 'omitted')}</p>
    <p class="sub">${esc(conclusion.reviewer)} 提交${conclusion.note ? ` · ${esc(conclusion.note)}` : ''}</p>
    ${scored ? note('交结论前两版预测已存齐，按原预测核对。') : note('两版预测没存齐也照收了结论；按规则这趟以后都不计分。')}
    <div class="versions" data-predictions="${runState.id}">
      ${versionLine('裁减版', versions.compact, conclusion.compact_missed, scored)}
      ${versionLine('全项版', versions.full, conclusion.full_missed, scored)}
    </div>
  </div>`;
}

function missCard(shift, score) {
  const data = score || {compact_misses: 0, full_misses: 0, compared: 0};
  return `<article class="miss-card" data-shift-card="${esc(shift)}">
    <h3>${esc(shifts[shift])} · 漏看核对</h3>
    <p class="miss-numbers">
      <span>裁减版漏 <strong data-stat="compact-misses" data-shift="${esc(shift)}">${data.compact_misses}</strong> 趟</span>
      <span>全项版漏 <strong data-stat="full-misses" data-shift="${esc(shift)}">${data.full_misses}</strong> 趟</span>
      <span>一起比了 <strong data-stat="compared" data-shift="${esc(shift)}">${data.compared}</strong> 趟</span>
    </p>
  </article>`;
}

function station(shift, entry, run, runState, canReview) {
  return `<article class="shift-board ${esc(shift)}">
    <h2>${esc(shifts[shift])}</h2>
    ${entry ? `<p>${label(trialStates[entry.state], entry.state)} <strong>${esc(run?.ref || ('记录#' + entry.run_id))}</strong> · ${esc(run?.day || '')}</p>
      <p>${esc(entry.notes)}</p><p class="sub">${esc(entry.filed_by)} 提交
      ${entry.reviewed_by ? ` · ${esc(entry.reviewed_by)} 复核` : ''}</p>
      ${entry.review_note ? note(entry.review_note) : ''}
      ${canReview && entry.state === 'recorded' ? `<form data-review="${entry.id}">
        <label>复核意见<input name="note" minlength="4" required></label>
        <button type="submit" value="approve">复核通过</button>
        <button type="submit" value="return" class="subtle">退回补交</button>${inlineError}</form>` : ''}` :
      note('尚未提交此班试行回执。')}
    <section class="review-zone" aria-label="复看结论与预测">${conclusionBlock(runState)}</section>
  </article>`;
}

export async function trialsPage(root, ctx) {
  const [panels, runs, board] = await Promise.all([
    client().panels(), client().runs(),
    client().reviewBoard(ctx.query.get('id') || '').catch(() => null),
  ]);
  const active = panels.find(row => row.id === Number(ctx.query.get('id'))) || panels.find(row => row.state === 'trial') || panels[0];
  const history = active ? await client().trials(active.id) : [];
  // 按当前面板所属车型取复看工作台，统计口径为同车型班次；换面板核对结果不变。
  const scopedBoard = active ? await client().reviewBoard(active.id, active.series_id).catch(() => board) : board;
  const stateById = new Map((scopedBoard?.runs || []).map(row => [row.id, row]));
  const scoreboard = scopedBoard?.scoreboard || null;
  const role = member().role;
  const eligible = active ? runs.filter(row => row.series_id === active.series_id && row.day > active.cutoff_day)
    .filter(run => !history.some(trial => trial.shift === run.shift && trial.state !== 'returned')) : [];

  function focusRun(shift, entry) {
    if (entry) {
      const linked = runs.find(run => run.id === entry.run_id);
      if (linked) return linked;
    }
    return runs.find(run => run.shift === shift && (!active || run.series_id === active.series_id));
  }

  root.innerHTML = `${cardHead('双班试行', '复看员先交结论才看得到预测。按班次显示裁减、全项两版各漏了几趟，以及两版一起比了几趟；两版在结论落库前存齐才计分。')}
    ${active ? `<label class="filter">影子版<select id="select-panel">
      ${panels.map(row => `<option value="${row.id}" ${row.id === active.id ? 'selected' : ''}>${esc(row.reference)} · ${esc(panelStates[row.state])}</option>`).join('')}
      </select></label>` : note('先递交一个候选面板。')}
    <section class="miss-grid" aria-label="按班次的漏看统计" data-role="scoreboard">
      ${Object.keys(shifts).map(shift => missCard(shift, scoreboard?.shifts?.[shift])).join('')}
    </section>
    ${scoreboard ? `<p class="sub" data-role="scoreboard-total">两班合计：裁减版漏 ${scoreboard.totals.compact_misses} 趟 · 全项版漏 ${scoreboard.totals.full_misses} 趟 · 一起比了 ${scoreboard.totals.compared} 趟。两版在结论落库前都存齐才计分。</p>` : ''}
    <div class="shift-layout">${Object.keys(shifts).map(shift => {
        const entry = history.find(row => row.shift === shift);
        const run = focusRun(shift, entry);
        return station(shift, entry, run, run ? stateById.get(run.id) : null, role === 'supervisor');
      }).join('')}</div>
    ${active?.state === 'trial' && role === 'technician' && eligible.length ? `<section class="entry trial-entry"><h2>补交或登记回执</h2>
    <form id="trial-form">
      <label>截止日后班次<select name="run_id">${eligible.map(run => `<option value="${run.id}">${esc(run.ref)} · ${shifts[run.shift]} · ${esc(run.day)}</option>`).join('')}</select></label>
      <label>说明<input name="notes" minlength="6" placeholder="按影子面板同步回看，原台账完整" required></label>
      <button type="submit">递交本班回执</button>${inlineError}</form></section>` : ''}
    ${active ? `<p><a href="#panel?id=${active.id}">返回面板去留表</a></p>` : ''}`;
  const picker = root.querySelector('#select-panel');
  if (picker) picker.onchange = event => { location.hash = `trials?id=${event.target.value}`; };
  handle(root.querySelector('#trial-form'), async form => {
    const row = await client().report({...formData(form, ['run_id']), panel_id:active.id});
    ctx.refresh(`已提交 ${shifts[row.shift]} 回执。`);
  });
  for (const form of root.querySelectorAll('[data-review]')) {
    form.addEventListener('submit', event => {
      if (event.submitter?.value) form.dataset.action = event.submitter.value;
    });
    handle(form, async fields => {
      const row = await client().review(form.dataset.review,{note:fields.elements.note.value, approve:form.dataset.action === 'approve'});
      ctx.refresh(`${shifts[row.shift]} · ${trialStates[row.state]}`);
    });
  }
  for (const form of root.querySelectorAll('[data-conclusion-form]')) {
    form.addEventListener('submit', event => {
      if (event.submitter?.value) form.dataset.choice = event.submitter.value;
    });
    handle(form, async fields => {
      const runId = form.dataset.conclusionForm;
      const choice = form.dataset.choice === 'true';
      const noteValue = fields.elements.note.value.trim();
      await client().submitConclusion(runId, {conclusion: choice, ...(noteValue ? {note: noteValue} : {})});
      ctx.refresh(choice ? '已交“该复看”结论，两版预测现已揭晓。' : '已交“无需复看”结论，两版预测现已揭晓。');
    });
  }
}
