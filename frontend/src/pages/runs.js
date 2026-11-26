import {cardHead, label, note, seriesOptions} from '../components/board.js';
import {measureInputs, selectedMarks} from '../components/marks.js';
import {formData, handle, inlineError} from '../form.js';
import {esc} from '../format.js';
import {client, member} from '../session.js';
import {shifts} from '../types.js';

function rows(runs, series) {
  return runs.map(row => `<tr><th scope="row">${esc(row.ref)}</th><td>${esc(row.day)}</td>
    <td>${esc(shifts[row.shift])}</td><td>${esc(series.find(s => s.id === row.series_id)?.code)}</td>
    <td>${row.marks.length}</td><td>${row.camera_review === null || row.camera_review === undefined
      ? label('结论待复看', 'omitted')
      : row.camera_review ? label('需人工复看','locked') : label('无需复看','omitted')}</td></tr>`).join('');
}

export async function runsPage(root, ctx) {
  const filter = ctx.query.get('shift') || '';
  const [data, runs, panels] = await Promise.all([
    client().catalog(), client().runs(filter), client().panels().catch(() => []),
  ]);
  const trialPanels = panels.filter(row => ['trial', 'issued'].includes(row.state));
  root.innerHTML = `${cardHead('班次记录', '双班试行登记读数时不必填结论；选当时的试行面板，自动给同一趟做裁减、全项两版预测。')}
    <div class="side-by-side">
      <section class="ledger">
        <label class="filter">切换值班<select id="shift-filter"><option value="">全部值班</option>
          ${Object.entries(shifts).map(([key,name]) => `<option value="${key}" ${key === filter ? 'selected' : ''}>${name}</option>`).join('')}</select></label>
        <table class="manifest"><thead><tr><th scope="col">回放编号</th><th scope="col">日期</th>
          <th scope="col">班次</th><th scope="col">车型</th><th scope="col">项目数</th><th scope="col">复看结论</th></tr></thead>
          <tbody>${rows(runs.slice(0,24), data.series)}</tbody></table>
        ${runs.length ? `<p class="sub">显示 ${Math.min(runs.length,24)} 笔，当前班次共 ${runs.length} 笔。</p>` : note('没有该班次的记录。')}
      </section>
      ${member().role === 'technician' ? `<aside class="entry"><h2>新纪录片段</h2><form id="run-form">
        <label>车型<select name="series_id">${seriesOptions(data.series, data.series.find(r => r.code === 'Y7')?.id)}</select></label>
        <label>回放编号<input name="ref" required pattern="[A-Z0-9\x2D]+" placeholder="Y7-WATCH-24"></label>
        <label>日期<input name="day" type="date" value="2026-11-24" required></label>
        <label>班次<select name="shift"><option value="dawn">早班</option><option value="dusk">晚班</option></select></label>
        <label>登记结论（试行可留空，由复看员后交）<select name="camera_review">
          <option value="" selected>暂不填结论</option>
          <option value="true">人工标签为需复看</option>
          <option value="false">人工标签为无需复看</option></select></label>
        <label>当时选的试行面板（用于两版预测）<select name="panel_id">
          <option value="">不指定面板 / 暂不预测</option>
          ${trialPanels.map(p => `<option value="${p.id}">${esc(p.reference)} · ${esc(panelStateText(p.state))}</option>`).join('')}
        </select></label>
        <fieldset><legend>固定登记及可选读数</legend>${measureInputs(data.measures)}</fieldset>
        <p class="sub">全项预测需要全部项目读数；缺项时该版预测会缺席，两版不齐的趟次交结论后不计分。</p>
        <button type="submit">记录空载班次</button>${inlineError}</form></aside>` : `<aside class="entry">${note('登记由空载记录岗负责。复看员可在“双班试行”页按班次提交结论并揭晓预测。')}</aside>`}
    </div>`;
  root.querySelector('#shift-filter').onchange = event => { location.hash = `runs${event.target.value ? '?shift=' + event.target.value : ''}`; };
  handle(root.querySelector('#run-form'), async form => {
    const {series_id, ref, day, shift} = formData(form, ['series_id']);
    const reviewRaw = form.elements.camera_review.value;
    const panelRaw = form.elements.panel_id.value;
    const payload = {series_id, ref, day, shift, marks:selectedMarks(form)};
    if (reviewRaw !== '') payload.camera_review = reviewRaw === 'true';
    if (panelRaw !== '') payload.panel_id = Number(panelRaw);
    const row = await client().logRun(payload);
    let toast = `已登记 ${row.ref} · ${shifts[row.shift]}。`;
    if (payload.panel_id) {
      try {
        const made = await client().predictRun(row.id, payload.panel_id);
        const versions = made.generated_versions || [];
        toast += versions.length === 2
          ? ' 裁减、全项两版预测已存，等复看员交结论后揭晓并计分。'
          : ` 仅生成 ${versions.length} 版预测；两版不齐时本趟交结论后不计分。`;
      } catch (error) {
        toast += ` 同步预测未完成（${error.message}），可稍后补存预测。`;
      }
    }
    ctx.refresh(toast);
  });
}

function panelStateText(state) {
  return {trial:'试行中', issued:'现行版', queued:'计算中', rejected:'拟合退回', archived:'已归档'}[state] || state;
}
