import {request} from './http.js';

export const signIn = data => request('/auth/login', {method:'POST', data});

export function withSession(token) {
  const get = path => request(path, {token});
  const post = (path, data) => request(path, {token, data, method:'POST'});
  const put = (path, data) => request(path, {token, data, method:'PUT'});
  const qs = params => {
    const search = new URLSearchParams();
    for (const [key, value] of Object.entries(params || {})) {
      if (value !== undefined && value !== null && value !== '') search.set(key, value);
    }
    const text = search.toString();
    return text ? `?${text}` : '';
  };
  return {
    catalog: () => get('/catalog'),
    runs: (shift = '') => get(`/runs${shift ? '?shift=' + encodeURIComponent(shift) : ''}`),
    run: id => get(`/runs/${id}`),
    panels: () => get('/panels'),
    trials: panel => get(`/trials${panel ? '?panel_id=' + panel : ''}`),
    reviewBoard: (panelId, seriesId) => get(`/review-board${qs({panel_id:panelId, series_id:seriesId})}`),
    scoreboard: (panelId, seriesId) => get(`/scoreboard${qs({panel_id:panelId, series_id:seriesId})}`),
    predictions: runId => get(`/runs/${runId}/predictions`),
    conclusion: runId => get(`/runs/${runId}/conclusion`),
    logRun: data => post('/runs', data),
    propose: data => post('/panels', data),
    issue: (id, confirmed) => post(`/panels/${id}/issue`, {confirm_shadow:confirmed}),
    report: data => post('/trials', data),
    review: (id, data) => post(`/trials/${id}/review`, data),
    // 复看员交结论；交完即可见两版预测。
    submitConclusion: (runId, data) => post(`/runs/${runId}/conclusion`, data),
    // 显式存入某一版预测（外部预测程序/补录用）。
    savePrediction: (runId, data) => post(`/runs/${runId}/predictions`, data),
    // 按当时面板同步拟合裁减/全项两版。
    predictRun: (runId, panelId) => post(`/runs/${runId}/predict`, {panel_id:panelId}),
    updateRun: (runId, data) => put(`/runs/${runId}`, data),
  };
}
